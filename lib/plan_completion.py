"""Explicit selection identity and post-gfinish plan archival.

The editor owns live buffers. Persistent task markers permit completion after
editor exit without identifying tasks by their prose or a generated branch name.
"""
from contextlib import contextmanager
from datetime import date
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import uuid

MARKER = re.compile(r" <!-- agent-task:([0-9a-f]{32}) -->$")


def subtree(lines, start):
    end, cursor = start + 1, start + 1
    while cursor < len(lines):
        if not lines[cursor].strip():
            cursor += 1
            continue
        if not lines[cursor].startswith((' ', '\t')):
            break
        cursor += 1
        end = cursor
    return end


def selection(request, workspace, fenced_lines):
    source = request.get('source', '')
    if not source.startswith('/') or Path(source).resolve() != (workspace / 'plan.md').resolve():
        return None
    lines = request['lines']
    first, last = request['start'][0], request['end'][0]
    if request['kind'] == 'character' and last > first and request['end'][1] == 0:
        last -= 1
    roots = [i for i in range(first + 1) if i not in fenced_lines and lines[i].startswith('- [ ] ')]
    if not roots:
        return None
    start = roots[-1]
    end = subtree(lines, start)
    if not start <= first <= last < end:
        return None
    match = MARKER.search(lines[start])
    return dict(source=str(Path(source).resolve()), start=start, end=end,
                id=match[1] if match else None,
                server=request.get('server'))


def state():
    path = Path(os.environ.get('XDG_STATE_HOME', str(Path.home() / '.local/state'))) / 'agent-config/plan-tasks'
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def record(task_id):
    if not re.fullmatch('[0-9a-f]{32}', task_id):
        raise ValueError('invalid plan task identity')
    return state() / (task_id + '.json')


def write(path, data):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False) + '\n')
    os.replace(temporary, path)


@contextmanager
def locked():
    with (state() / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def register(task):
    data = dict(task['completion'])
    data['id'] = data['id'] or uuid.uuid4().hex
    data.update(repo=task['repo'], done=str(Path(os.environ.get('DONE_FILE', str(Path.home() / 'e/done.md'))).resolve()))
    with locked():
        path = record(data['id'])
        if path.exists():
            previous = json.loads(path.read_text())
            if any(previous[key] != data[key] for key in ('source', 'done', 'repo')):
                raise ValueError('task identity already belongs to a different source, done file or repository')
            # Keep the merge receipt/binding on repeated selection.
            previous.update({key: data[key] for key in ('server', 'start', 'end')})
            data = previous
        write(path, data)
    return data


def git(*args, cwd=None, check=True):
    return subprocess.run(['git', *args], cwd=cwd, text=True, capture_output=True, check=check)


def context():
    common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip())
    branch = git('symbolic-ref', '--quiet', 'HEAD').stdout.strip()
    key = hashlib.sha256(branch.encode()).hexdigest()
    return common, branch, common / ('plan-task-' + key + '.json')


def bind(task_id):
    common, branch, binding = context()
    with locked():
        path = record(task_id)
        data = json.loads(path.read_text())
        expected = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=data['repo']).stdout.strip())
        if common != expected:
            raise ValueError('selected task targets a different repository')
        if data.get('binding') and data['binding'] != str(binding):
            raise ValueError('selected task is already bound to another branch')
        if binding.exists() and json.loads(binding.read_text())['id'] != task_id:
            raise ValueError('branch is already bound to another selected task')
        if data.get('merged'):
            raise ValueError('selected task was already merged')
        data.update(binding=str(binding), branch=branch)
        write(path, data)
        write(binding, dict(id=task_id))
    print('Bound plan task ' + task_id + ' to ' + branch)


def move(plan, done, task_id):
    """Transform only the marked subtree; exact identity is required on both sides."""
    marker = ' <!-- agent-task:' + task_id + ' -->'
    lines = plan.splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if line.rstrip('\r\n').endswith(marker)]
    archived = [line for line in done.splitlines() if line.endswith(marker)]
    if len(matches) > 1 or len(archived) > 1:
        raise ValueError('duplicate task identity; nothing moved')
    if not matches:
        if archived:
            return plan, done
        raise ValueError('selected task marker is missing; save the originating plan or restore its identity')
    start = matches[0]
    if not lines[start].startswith('- [ ] '):
        raise ValueError('selected task is no longer an unchecked top-level item')
    end = subtree(lines, start)
    text = lines[start].rstrip('\r\n')[6:]
    entry = '- [x] ' + date.today().isoformat() + ': ' + text + '\n' + ''.join(lines[start + 1:end])
    if not entry.endswith('\n'):
        entry += '\n'
    if archived:
        old_lines = done.splitlines(keepends=True)
        old_start = next(i for i, line in enumerate(old_lines) if line.rstrip('\r\n').endswith(marker))
        old_entry = ''.join(old_lines[old_start:subtree(old_lines, old_start)])
        # A prior partial completion may have appended done before the plan was
        # saved. Never remove subsequently edited work just because IDs agree.
        if old_entry.split(': ', 1)[-1].splitlines() != entry.split(': ', 1)[-1].splitlines():
            raise ValueError('archived task differs from the plan; preserve both and reconcile explicitly')
    else:
        done += ('\n' if done and not done.endswith('\n') else '') + entry
    return ''.join(lines[:start] + lines[end:]), done


def read_text(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return stream.read()


def write_text(path, content):
    with path.open('w', encoding='utf-8', newline='') as stream:
        stream.write(content)


def complete(task_id):
    with locked():
        path = record(task_id)
        data = json.loads(path.read_text())
        if not data.get('merged'):
            raise ValueError('completion requires a successful agent-task finish receipt')
        if data.get('completed'):
            print('Plan task already completed: ' + task_id)
            return
        if data.get('server') and Path(data['server']).exists():
            expression = "luaeval(\"require('agent_config_plan').complete(_A)\", " + json.dumps(json.dumps(data)) + ')'
            result = subprocess.run(['nvim', '--server', data['server'], '--remote-expr', expression],
                                    capture_output=True, text=True, timeout=15)
            if result.returncode or result.stdout.strip() not in ('ok', 'pending'):
                raise ValueError('editor completion failed; merge succeeded, retain receipt and retry: ' + result.stdout + result.stderr)
            if result.stdout.strip() == 'pending':
                print('Plan task updated in editor buffers; save plan/done to persist unsaved edits. Receipt retained: ' + task_id)
                return
        else:
            plan, done = Path(data['source']), Path(data['done'])
            if plan.resolve() == done.resolve():
                raise ValueError('plan and done must be different files')
            original_plan = read_text(plan)
            original_done = read_text(done) if done.exists() else ''
            new_plan, new_done = move(original_plan, original_done, task_id)
            done.parent.mkdir(parents=True, exist_ok=True)
            # Done first: a retry recognizes the ID and cannot append twice.
            write_text(done, new_done)
            write_text(plan, new_plan)
        data['completed'] = True
        write(path, data)
    print('Completed plan task ' + task_id)


def finish(args):
    # gfinish owns exact-approval validation, merging and worktree deletion.
    # Capture the binding before it can delete our cwd and branch.
    _, branch, binding = context()
    with locked():
        task_id = json.loads(binding.read_text())['id'] if binding.exists() else None
        if task_id:
            data = json.loads(record(task_id).read_text())
            if data.get('binding') != str(binding) or data.get('branch') != branch or data.get('merged'):
                raise ValueError('plan task/branch association disagrees; refusing finalization')
    primary = git('worktree', 'list', '--porcelain').stdout.splitlines()[0][9:]
    status = subprocess.run(['gfinish', *args]).returncode
    os.chdir(primary)
    if status:
        return status
    # gfinish also returns zero when its interactive confirmation is cancelled.
    if git('show-ref', '--verify', '--quiet', branch, cwd=primary, check=False).returncode == 0:
        print('Branch remains; no plan completion recorded.')
        return 0
    if not task_id:
        print('No selected plan task is bound; no plan item moved.')
        return 0
    with locked():
        path = record(task_id)
        data = json.loads(path.read_text())
        data['merged'] = True
        write(path, data)
        binding.unlink()
    try:
        complete(task_id)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError('merge succeeded; plan completion pending. Retry `agent-task complete ' + task_id + '`: ' + str(error)) from error
    return 0


def command(action, args):
    if action == 'finish':
        return finish(args)
    if len(args) != 1:
        raise ValueError('Usage: agent-task ' + action + ' TASK_ID')
    if action == 'bind':
        bind(args[0])
    else:
        complete(args[0])
    return 0
