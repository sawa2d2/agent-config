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

ITEM = re.compile(r"^- (?:\[ \] |(?!\[[xX]\] ))")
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
    roots = [i for i in range(first + 1) if i not in fenced_lines and ITEM.match(lines[i])]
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


def context(cwd=None):
    common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=cwd).stdout.strip())
    branch = git('symbolic-ref', '--quiet', 'HEAD', cwd=cwd).stdout.strip()
    key = hashlib.sha256(branch.encode()).hexdigest()
    return common, branch, common / ('plan-task-' + key + '.json')


def validate_delegation(task_id, cwd=None):
    data = json.loads(record(task_id).read_text())
    common, _, _ = context(cwd)
    expected = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=data['repo']).stdout.strip())
    if common != expected:
        raise ValueError('selected task targets a different repository')
    if data.get('merged') or data.get('binding'):
        raise ValueError('selected task is already bound or merged; inspect agent-task list')
    # Do not launch a worker whose identity exists only in an unsaved buffer.
    marker = ' <!-- agent-task:' + task_id + ' -->'
    if sum(line.endswith(marker) for line in read_text(Path(data['source'])).splitlines()) != 1:
        raise ValueError('save the selected plan marker before delegation; inspect agent-task list')


def bind(task_id, cwd=None):
    common, branch, binding = context(cwd)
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
    item = ITEM.match(lines[start])
    if not item:
        raise ValueError('selected task is no longer a plain or unchecked top-level item')
    end = subtree(lines, start)
    text = lines[start].rstrip('\r\n')[item.end():]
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
            raise ValueError('completion requires a verified merge receipt')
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
                raise ValueError('save plan/done editor buffers, then retry agent-task complete ' + task_id)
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


def finish_binding():
    # An absent binding is ordinary non-plan work, not an error.
    _, branch, binding = context()
    if not binding.exists():
        return None
    with locked():
        task_id = json.loads(binding.read_text())['id']
        data = json.loads(record(task_id).read_text())
        if data.get('binding') != str(binding) or data.get('branch') != branch or data.get('merged'):
            raise ValueError('plan task/branch association disagrees; refusing finalization')
    return task_id


def finish_success(task_id):
    # Called only after gfinish's entire operation succeeds, never on exit traps.
    with locked():
        path = record(task_id)
        data = json.loads(path.read_text())
        binding = Path(data['binding'])
        if not data.get('merged'):
            common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip())
            if binding.parent != common or json.loads(binding.read_text())['id'] != task_id:
                raise ValueError('plan task/branch association disagrees')
            result = git('show-ref', '--verify', '--quiet', data['branch'], check=False)
            if result.returncode != 1:
                raise ValueError('feature branch remains or branch removal could not be verified')
            data['merged'] = True
            write(path, data)
            binding.unlink()
    try:
        complete(task_id)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError('merge succeeded; plan completion pending. Retry `agent-task complete ' + task_id + '`: ' + str(error)) from error
    return 0


def finish(args):
    # Keep compatibility with gfinish versions without the direct success hook.
    task_id = finish_binding()
    primary = git('worktree', 'list', '--porcelain').stdout.splitlines()[0][9:]
    branch = git('symbolic-ref', '--quiet', 'HEAD').stdout.strip()
    status = subprocess.run(['gfinish', *args]).returncode
    os.chdir(primary)
    if status or not task_id:
        return status
    if git('show-ref', '--verify', '--quiet', branch, check=False).returncode == 0:
        print('Branch remains; no plan completion recorded.')
        return 0
    return finish_success(task_id)


def pull_request(url):
    match = re.fullmatch(r'https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)', url)
    if not match:
        raise ValueError('use an explicit https://github.com/OWNER/REPO/pull/NUMBER URL')
    result = subprocess.run(['gh', 'api', '--hostname', 'github.com', 'repos/' + match[1] + '/pulls/' + match[2]],
                            capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise ValueError('could not verify PR; nothing archived: ' + result.stderr.strip())
    pr = json.loads(result.stdout)
    if (pr['html_url'] != url or pr['number'] != int(match[2])
            or pr['base']['repo']['full_name'].lower() != match[1].lower()):
        raise ValueError('PR response identity disagrees with the explicit URL')
    return pr


def bind_pr(task_id, url):
    common, _, _ = context()
    # Require this repository's origin, not a similarly named branch elsewhere.
    origin = git('remote', 'get-url', 'origin').stdout.strip().removesuffix('.git')
    origin = re.sub(r'^git@github\.com:', 'https://github.com/', origin)
    origin = re.sub(r'^ssh://git@github\.com/', 'https://github.com/', origin)
    if not url.startswith(origin + '/pull/'):
        raise ValueError('PR must belong to this repository origin')
    pr = pull_request(url)
    with locked():
        path = record(task_id)
        data = json.loads(path.read_text())
        binding = Path(data['binding'])
        if binding.parent != common or json.loads(binding.read_text())['id'] != task_id:
            raise ValueError('plan task is not bound to this repository')
        if data.get('merged') or pr['head']['ref'] != data['branch'].removeprefix('refs/heads/'):
            raise ValueError('task is already merged or PR head differs from its bound branch')
        association = dict(url=url, id=pr['id'])
        if data.get('pr') and data['pr'] != association:
            raise ValueError('task already has a different explicit PR association')
        data['pr'] = association
        write(path, data)
    print('Bound plan task ' + task_id + ' to ' + url)
    return 0


def reconcile():
    # Work from durable records even after an external tool deletes the branch
    # or worktree. Neither deletion nor a latest selection proves a merge.
    common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip())
    with locked():
        tasks = [json.loads(path.read_text()) for path in sorted(state().glob('*.json'))]
    for task in tasks:
        if (not task.get('pr') or task.get('completed')
                or Path(task['binding']).parent != common):
            continue
        if not task.get('merged'):
            pr = pull_request(task['pr']['url'])
            if pr['id'] != task['pr']['id']:
                raise ValueError('PR identity changed; nothing archived')
            if pr['merged'] is False:
                continue
            if (pr['merged'] is not True or pr['state'] != 'closed' or not pr['merged_at']
                    or not re.fullmatch('[0-9a-f]{40}', pr['merge_commit_sha'] or '')):
                raise ValueError('PR merge evidence is incomplete; nothing archived')
            with locked():
                path = record(task['id'])
                data = json.loads(path.read_text())
                if data.get('pr') != task['pr']:
                    raise ValueError('PR association changed during verification')
                binding = Path(data['binding'])
                if binding.exists() and json.loads(binding.read_text())['id'] != task['id']:
                    raise ValueError('branch binding changed; preserve both tasks')
                data.update(merged=True, receipt=dict(kind='github-pr', url=pr['html_url'],
                            id=pr['id'], merged_at=pr['merged_at'], commit=pr['merge_commit_sha']))
                write(path, data)
                if binding.exists():
                    binding.unlink()
        try:
            complete(task['id'])
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise ValueError('PR merge verified; plan completion pending. Retry `agent-task complete '
                             + task['id'] + '`: ' + str(error)) from error
    return 0


def command(action, args):
    if action == 'bind-pr' and len(args) == 2:
        return bind_pr(*args)
    if action == 'reconcile' and not args:
        return reconcile()
    if action == 'list' and not args:
        with locked():
            print(json.dumps([json.loads(path.read_text()) for path in sorted(state().glob('*.json'))], ensure_ascii=False))
        return 0
    if action == 'finish-binding' and not args:
        print(finish_binding() or '')
        return 0
    if action == 'finish-success' and len(args) == 1:
        return finish_success(args[0])
    if action == 'finish':
        return finish(args)
    if len(args) != 1:
        raise ValueError('Usage: agent-task ' + action + ' TASK_ID')
    if action == 'bind':
        bind(args[0])
    else:
        complete(args[0])
    return 0
