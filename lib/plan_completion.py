"""Explicit selection identity and post-gfinish plan archival.

The editor owns live buffers. Persistent task markers permit completion after
editor exit without identifying tasks by their prose or a generated branch name.
"""
from contextlib import contextmanager
from datetime import datetime
import fcntl
import hashlib
import json
import os
import runpy
from pathlib import Path
import re
import subprocess
import uuid

from agent_cockpit import workspace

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
    selected = []
    for start, line in enumerate(lines[:last + 1]):
        if start in fenced_lines or not ITEM.match(line):
            continue
        end = subtree(lines, start)
        # Continuations and nested bullets belong to their top-level owner.
        if end <= first:
            continue
        match = MARKER.search(line)
        selected.append(dict(source=str(Path(source).resolve()), start=start, end=end,
                             id=match[1] if match else None,
                             server=request.get('server')))
    # Preserve the single-selection protocol for existing callers.
    return selected[0] if len(selected) == 1 else selected or None


def state(create=True):
    path = Path(os.environ.get('XDG_STATE_HOME', str(Path.home() / '.local/state'))) / 'agent-config/plan-tasks'
    if create:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def record(task_id, create=True):
    if not re.fullmatch('[0-9a-f]{32}', task_id):
        raise ValueError('invalid plan task identity')
    return state(create=create) / (task_id + '.json')


def write(path, data):
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w') as stream:
        stream.write(json.dumps(data, ensure_ascii=False) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    descriptor = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@contextmanager
def locked():
    with (state() / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def timestamp():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def done_path():
    # DONE_FILE remains an explicit override, including isolated test notes.
    path = Path(os.environ['DONE_FILE']) if 'DONE_FILE' in os.environ else workspace() / 'done.md'
    return path.resolve()


def manual_prepare(request):
    from agent_target import scopes
    task = selection(request, workspace(), scopes(request['lines'])[3])
    if not isinstance(task, dict):
        raise ValueError('Manual completion requires exactly one plan task')
    task['id'] = task['id'] or uuid.uuid4().hex
    path = record(task['id'], create=False)
    if path.exists():
        previous = json.loads(path.read_text())
        if previous['source'] != task['source'] or previous['done'] != str(done_path()):
            raise ValueError('Manual completion identity belongs to another plan/done')
        if previous.get('completed'):
            raise ValueError('Task already completed')
    task['done'] = str(done_path())
    return task


def manual_complete(request):
    if request.get('confirmed') is not True:
        raise ValueError('Manual completion requires explicit confirmation')
    with locked():
        task = request.get('task')
        legacy_retry = task is None
        if task is None:
            task = json.loads(record(request['id'], create=False).read_text())
        path = record(task['id'])
        data = json.loads(path.read_text()) if path.exists() else dict(task)
        if any(data.get(key) != task.get(key) for key in ('id', 'source', 'done')):
            raise ValueError('Manual completion identity changed')
        import task_dag
        if data.get('dag_parent') or data['id'] in task_dag.Graph().children:
            raise ValueError('Expanded DAG tasks require verified child finalization')
        if data.get('branches'):
            raise ValueError('Parallel plans require individual branch finalization')
        if legacy_retry and 'outcome' not in data and any(
                data.get(key) for key in ('binding', 'branch', 'bound_ids', 'merged', 'receipt', 'pr')):
            raise ValueError('Select the Git-bound task in plan.md and confirm its outcome first')
        outcome = request.get('outcome', data.get('outcome'))
        if outcome not in ('success', 'ended_unresolved') and not (
                legacy_retry and outcome is None and 'outcome' not in data):
            raise ValueError('Manual completion requires a valid outcome')
        if data.get('outcome') and data['outcome'] != outcome:
            raise ValueError('Manual completion outcome changed; retry with the original outcome')
        if data.get('completed'):
            if not data.get('manual_completion'):
                raise ValueError('Task already completed by another path')
            return dict(id=data['id'], completed=True)
        if not task.get('server') or not Path(task['server']).exists():
            raise ValueError('Manual completion: owning editor unavailable; reselect and retry')
        data['server'] = task['server']
        if outcome is not None:
            data['outcome'] = outcome
        write(path, data)
        expression = "luaeval(\"require('agent_config_plan').manual_archive(_A)\", " + json.dumps(json.dumps(data)) + ')'
        result = subprocess.run(['nvim', '--server', data['server'], '--remote-expr', expression],
                                capture_output=True, text=True, timeout=15)
        if result.returncode or result.stdout.strip() != 'ok':
            raise ValueError('Manual completion pending; resolve editor failure and reselect/retry: ' + result.stdout + result.stderr)
        data.update(manual_completion=True, completed=True)
        write(path, data)
        return dict(id=data['id'], completed=True)


def migrate_history(source=None):
    """Copy before retargeting pending records; never move or delete history."""
    target = done_path()
    sources = {Path.home() / 'e/done.md',
               Path.home() / '.local/share/Cryptomator/mnt/valut-e/done.md'}
    if source:
        sources.add(Path(source))
    sources = {p.resolve() for p in sources} - {target}
    with locked():
        records = [(p, json.loads(p.read_text())) for p in state().glob('*.json')]
        target.parent.mkdir(parents=True, exist_ok=True)
        for old in sorted(sources):
            if not old.exists():
                continue
            content = read_text(old)
            previous = read_text(target) if target.exists() else ''
            if not content or content in previous:
                continue
            # Preserve both files before combining existing histories. The
            # source itself is untouched; exclusive backups cannot be replaced.
            if target.exists():
                backup = target.with_name(target.name + '.before-migration-' + uuid.uuid4().hex)
                with backup.open('xb') as stream:
                    stream.write(target.read_bytes())
            with target.open('a', encoding='utf-8', newline='') as stream:
                stream.write(('\n' if previous and not previous.endswith('\n') else '') + content)
                stream.flush()
                os.fsync(stream.fileno())
            print('Copied history from ' + str(old) + ' to ' + str(target))
        for path, data in records:
            if not data.get('completed') and Path(data['done']).resolve() in sources:
                data['done'] = str(target)
                write(path, data)
                print('Retargeted completion history for ' + data['id'])
    return 0


def register(task):
    if isinstance(task['completion'], list):
        return [register(dict(task, completion=item)) for item in task['completion']]
    data = dict(task['completion'])
    data['id'] = data['id'] or uuid.uuid4().hex
    data.update(repo=task['repo'], done=str(done_path()))
    with locked():
        path = record(data['id'])
        if path.exists():
            previous = json.loads(path.read_text())
            if any(previous[key] != data[key] for key in ('source', 'done', 'repo')):
                raise ValueError('task identity already belongs to a different source, done file or repository')
            # Keep the merge receipt/binding on repeated selection.
            previous.update({key: data[key] for key in ('server', 'start', 'end')})
            if data.get('default_push') == 'deny':
                previous['default_push'] = 'deny'
            data = previous
        write(path, data)
    return data


def git(*args, cwd=None, check=True, env=None):
    return subprocess.run(['git', *args], cwd=cwd, text=True, capture_output=True, check=check, env=env)


def context(cwd=None):
    common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=cwd).stdout.strip())
    branch = git('symbolic-ref', '--quiet', 'HEAD', cwd=cwd).stdout.strip()
    key = hashlib.sha256(branch.encode()).hexdigest()
    return common, branch, common / ('plan-task-' + key + '.json')


def validate_scope(data, scope):
    if data.get('branches'):
        if not scope or sorted(data['branches']) != scope['branches']:
            raise ValueError('Approved branch membership changed')
        if data['branches'][scope['branch']]:
            raise ValueError('Plan branch already assigned')
    if scope and data.get('continuation_origin', scope['origin']) != scope['origin']:
        raise ValueError('Parallel plan belongs to another Planner')


def validate_delegation(task_id, cwd=None, scope=None, origin=None):
    data = json.loads(record(task_id).read_text())
    common, _, _ = context(cwd)
    expected = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=data['repo']).stdout.strip())
    if common != expected:
        raise ValueError('selected task targets a different repository')
    if data.get('merged') or data.get('binding') or data.get('completed'):
        raise ValueError('selected task is already bound, merged or completed; inspect agent-task list')
    validate_scope(data, scope)
    import task_dag
    graph = task_dag.Graph()
    if data.get('dag_parent') and data.get('continuation_origin') != origin:
        raise ValueError('DAG child requires its exact authorized Planner origin')
    graph.gate(data, phase='execution')
    if scope and data.get('dag_parent'):
        raise ValueError('DAG children require individual branch binding')
    # Do not launch a worker whose identity exists only in an unsaved buffer.
    marker = ' <!-- agent-task:' + graph.marker_task(data)['id'] + ' -->'
    if sum(line.endswith(marker) for line in read_text(Path(data['source'])).splitlines()) != 1:
        raise ValueError('save the selected plan marker before delegation; inspect agent-task list')


def binding_ids(data):
    return data.get('ids', [data['id']])


def worker_plan_ids(worker):
    return worker.get('plan_tasks') or ([worker['plan_task']] if worker.get('plan_task') else [])


def worker_task(task, worker):
    if not task.get('branches'):
        return task
    member = task['branches'].get(worker['branch'])
    if (not member or member['worker'] != worker['id'] or member['worktree'] != worker['worktree']
            or task['continuation_origin'] != worker['ocp_origin'] or worker_plan_ids(worker) != [task['id']]):
        raise ValueError('Parallel plan worker binding changed')
    return {**task, **member}


def continuation_owner(task):
    """Resolve existing work from explicit bindings, never from a selected ID alone."""
    if task.get('branches'):
        import cockpit_actions
        owner = task['continuation_origin']
        primary = git('worktree', 'list', '--porcelain', '-z', cwd=task['repo']).stdout.split('\0')[0]
        for branch, member in task['branches'].items():
            if member and not member.get('finalized'):
                ref = cockpit_actions.read(Path(owner + '.workers') / (member['worker'] + '.json'))
                if primary != 'worktree ' + ref['repo']:
                    raise ValueError('Worker origin repository changed')
                worker = cockpit_actions.worker(owner, member['worker'])
                worker_task(task, worker)
                if worker['branch'] != branch or json.loads(Path(member['binding']).read_text()) != dict(id=task['id']):
                    raise ValueError('Parallel branch binding changed')
        return dict(plan=task['id'], origin=owner, identity=json.loads(Path(owner).read_text()))
    if not task.get('binding'):
        owner = task.get('continuation_origin')
        if not owner:
            return None
        return dict(plan=task['id'], origin=owner, identity=json.loads(Path(owner).read_text()))
    common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=task['repo']).stdout.strip())
    expected = common / ('plan-task-' + hashlib.sha256(task['branch'].encode()).hexdigest() + '.json')
    if Path(task['binding']) != expected:
        raise ValueError('Plan repository/branch binding changed')
    if task['id'] not in binding_ids(json.loads(Path(task['binding']).read_text())):
        raise ValueError('Plan branch binding changed')
    primary = git('worktree', 'list', '--porcelain', '-z', cwd=task['repo']).stdout.split('\0')[0]
    if not primary.startswith('worktree '):
        raise ValueError('Original repository root unavailable')
    workers = []
    for path in (Path(primary[len('worktree '):]) / '.codex-tasks').glob('*.json'):
        worker = json.loads(path.read_text())
        if task['id'] in worker_plan_ids(worker):
            if worker.get('id') != path.stem or task['branch'] != 'refs/heads/' + worker['branch']:
                raise ValueError('Plan worker binding changed')
            workers.append(worker)
    if len(workers) > 1:
        raise ValueError('No unique explicit worker association; inspect existing work')
    owner = workers[0].get('ocp_origin') if workers else task.get('continuation_origin')
    if not owner or (task.get('continuation_origin') and task['continuation_origin'] != owner):
        raise ValueError('Existing work has no matching continuation owner; inspect original ownership')
    identity = json.loads(Path(owner).read_text())
    if workers:
        reference = json.loads(Path(owner + '.workers', workers[0]['id'] + '.json').read_text())
        if reference != dict(id=workers[0]['id'], repo=primary[len('worktree '):]):
            raise ValueError('Worker origin association changed')
    return dict(plan=task['id'], origin=owner, identity=identity)


def branch_owner(repo, branch):
    """Resolve an exact branch, including delegated work without a plan ID."""
    if not branch:
        return None
    primary = git('worktree', 'list', '--porcelain', '-z', cwd=repo).stdout.split('\0')[0]
    if not primary.startswith('worktree '):
        raise ValueError('Original repository root unavailable')
    root = Path(primary[len('worktree '):])
    common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=repo).stdout.strip())
    ref = 'refs/heads/' + branch
    binding = common / ('plan-task-' + hashlib.sha256(ref.encode()).hexdigest() + '.json')
    if binding.exists():
        owners = []
        for task_id in binding_ids(json.loads(binding.read_text())):
            task = json.loads(record(task_id).read_text())
            member = task.get('branches', {}).get(branch, task)
            if member.get('binding') != str(binding) or member.get('branch') != ref:
                raise ValueError('Plan branch binding changed')
            owners.append(continuation_owner(task))
        if len({owner['origin'] for owner in owners}) != 1:
            raise ValueError('Branch has conflicting plan owners: ' + ref)
        return owners[0]
    workers = []
    for path in (root / '.codex-tasks').glob('*.json'):
        worker = json.loads(path.read_text())
        if worker.get('branch') == branch and not worker.get('finalized'):
            if worker.get('id') != path.stem:
                raise ValueError('Worker ledger identity changed')
            workers.append(worker)
    if not workers:
        return None
    if len(workers) != 1:
        raise ValueError('No unique owner for ' + str(root) + ' / ' + branch)
    worker = workers[0]
    if worker_plan_ids(worker):
        raise ValueError('Assigned plan branch binding is missing: ' + str(binding))
    owner = worker.get('ocp_origin')
    if not owner:
        raise ValueError('Existing branch has no verified Planner: ' + str(root) + ' / ' + branch)
    reference = json.loads(Path(owner + '.workers', worker['id'] + '.json').read_text())
    if reference != dict(id=worker['id'], repo=str(root)):
        raise ValueError('Worker origin association changed')
    identity = json.loads(Path(owner).read_text())
    return dict(worker=worker['id'], origin=owner, identity=identity)


def bound_tasks(task_id):
    data = json.loads(record(task_id).read_text())
    ids = data.get('bound_ids', [task_id])
    tasks = [json.loads(record(identity).read_text()) for identity in ids]
    if task_id not in ids or any(
            task.get('bound_ids', [task['id']]) != ids or
            task.get('binding') != data.get('binding') or task.get('branch') != data.get('branch')
            for task in tasks):
        raise ValueError('plan task/branch association disagrees')
    return tasks


def bind(task_id, cwd=None, scope=None, worker=None, origin=None):
    requested = [task_id] if isinstance(task_id, str) else task_id
    common, branch, binding = context(cwd)
    with locked():
        ids = binding_ids(json.loads(binding.read_text())) if binding.exists() else []
        ids = list(dict.fromkeys(ids + requested))
        tasks = [json.loads(record(identity).read_text()) for identity in ids]
        import task_dag
        graph = task_dag.Graph()
        for data in tasks:
            graph.gate(data, cwd=cwd, phase='execution')
            if data.get('dag_parent') and (scope or len(ids) != 1 or not worker
                                           or origin != data.get('continuation_origin')):
                raise ValueError('DAG children require a single branch and exact owning Codex Worker launch')
            validate_scope(data, scope)
            expected = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=data['repo']).stdout.strip())
            if common != expected:
                raise ValueError('selected task targets a different repository')
            if data.get('binding') and data['binding'] != str(binding):
                raise ValueError('selected task is already bound to another branch')
            if data.get('merged') or data.get('completed'):
                raise ValueError('selected task was already merged or completed')
        if scope:
            if len(ids) != 1 or binding.exists() or data.get('binding') or branch != 'refs/heads/' + scope['branch']:
                raise ValueError('Parallel plan requires an unassigned branch')
            data['continuation_origin'] = scope['origin']
            members = data.setdefault('branches', {key: {} for key in scope['branches']})
            members[scope['branch']] = dict(worker=worker, binding=str(binding), branch=branch,
                                             worktree=git('rev-parse', '--show-toplevel', cwd=cwd).stdout.strip())
            write(record(data['id']), data)
        else:
            for data in tasks:
                data.update(binding=str(binding), branch=branch)
                if len(ids) > 1:
                    data['bound_ids'] = ids
                write(record(data['id']), data)
        write(binding, dict(id=ids[0], ids=ids) if len(ids) > 1 else dict(id=ids[0]))
    print('Bound plan tasks ' + ', '.join(requested) + ' to ' + branch)


def move(plan, done, task_id, outcome=None):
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
    entry = '- [x] ' + timestamp() + ': ' + text + '\n'
    if outcome:
        if outcome not in ('success', 'ended_unresolved'):
            raise ValueError('invalid manual completion outcome')
        entry += '  - Outcome: ' + outcome.replace('_', ' ') + '\n'
    entry += ''.join(lines[start + 1:end])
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


def reviewed_member(task, member):
    import cockpit_actions
    import worker_notifications
    worker = cockpit_actions.worker(task['continuation_origin'], member['worker'])
    worker_task(task, worker)
    report = worker.get('report') or {}
    reviews = worker_notifications.review_reports(worker)
    commit = git('rev-parse', member['branch'], cwd=task['repo']).stdout.strip()
    common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=task['repo']).stdout.strip())
    if (worker['branch'] != member['branch'].removeprefix('refs/heads/')
            or context(member['worktree']) != (common, member['branch'], Path(member['binding']))
            or json.loads(Path(member['binding']).read_text()) != dict(id=task['id'])
            or git('status', '--porcelain', cwd=member['worktree']).stdout
            or report.get('state') != 'completed' or not report.get('checks')
            or commit not in report.get('commits', []) or not reviews or reviews[-1]['report'] != report
            or worker_notifications.pending_reviews(worker)
            or reviews[-1]['review'].get('reviewer') != task['continuation_origin']):
        raise ValueError('Parallel branch needs a clean reviewed completed report at its current commit')
    return dict(commit=commit, report=report, review=reviews[-1]['review'])


def record_integration(task_id, value):
    with locked():
        path = record(task_id)
        task = json.loads(path.read_text())
        members = list(task.get('branches', {}).values())
        if (task.get('continuation_origin') != value['origin'] or not members or not all(members)
                or any(m.get('receipt') for m in members)
                or {m['worker'] for m in members} != set(value['workers'])
                or value['conflict'] or not value['result_current']
                or git('rev-parse', 'HEAD', cwd=value['worktree']).stdout.strip() != value['snapshot']):
            raise ValueError('Expected the clean combined snapshot of all authorized workers')
        for member in members:
            evidence = reviewed_member(task, member)
            if evidence['commit'] != value['commits'][member['worker']]:
                raise ValueError('Reviewed branch changed during integration')
            member['evidence'] = evidence
        task['integration'] = dict(id=value['id'], base=value['base'], result=value['result'], passed=value['passed'],
                                   tree=git('rev-parse', 'HEAD^{tree}', cwd=value['worktree']).stdout.strip())
        write(path, task)


def finish_member(task, worker):
    if not worker:
        if task.get('branches'):
            raise ValueError('Parallel finalization requires the specific worker from finish-binding')
        return task
    matches = [m for m in task.get('branches', {}).values() if m.get('worker') == worker]
    if len(matches) != 1 or not task.get('integration', {}).get('passed'):
        raise ValueError('Expected one authorized worker with passing integration evidence')
    return matches[0]


def project_receipt(task, worker, receipt, delegate, repo):
    verify_worker_receipt(receipt)
    with delegate['writing'](*repo) as ledger:
        path = ledger / (worker + '.json')
        current = delegate['read'](path)
        worker_task(task, current)
        if current['id'] != worker or current.get('finalized', receipt) != receipt:
            raise ValueError('Worker finalization evidence changed')
        if not current.get('finalized'):
            current.update(finalized=receipt, updated_at=delegate['now']())
            delegate['replace'](path, current)


def complete_parallel(task_id, worker, delegate):
    if delegate is None:
        delegate = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'bin/codex-delegate'))
    repo = delegate['repository']()
    with locked():
        path = record(task_id)
        task = json.loads(path.read_text())
        member = finish_member(task, worker)
        receipt = member.get('receipt')
        binding = Path(member['binding'])
        if (not receipt or binding.parent != repo[1] or
                git('show-ref', '--verify', '--quiet', member['branch'], check=False).returncode != 1):
            raise ValueError('Parallel completion requires a squash receipt and successful branch cleanup')
        if binding.exists() and json.loads(binding.read_text()) != dict(id=task_id):
            raise ValueError('Parallel branch binding changed')
        if not member.get('finalized'):
            project_receipt(task, worker, receipt, delegate, repo)
            member['finalized'] = True
            write(path, task)
        binding.unlink(missing_ok=True)
        ready = all(m.get('finalized') for m in task['branches'].values())
        if ready and not task.get('merged'):
            for item in task['branches'].values():
                verify_worker_receipt(item['receipt'])
                if item['receipt']['default_ref'] != receipt['default_ref']:
                    raise ValueError('Parallel branches landed on different refs')
            if git('rev-parse', receipt['default_ref'] + '^{tree}').stdout.strip() != task['integration']['tree']:
                raise ValueError('Final tree differs from the verified integration')
            task['merged'] = True
            write(path, task)
    if ready:
        complete_one(task_id)
    for result in delegate['cleanup_completed'](repo, worker):
        print('Worker cleanup: ' + json.dumps(result))
    return 0


def complete_one(task_id):
    with locked():
        path = record(task_id)
        data = json.loads(path.read_text())
        import task_dag
        graph = task_dag.Graph()
        aggregate = task_id in graph.children
        if aggregate:
            status = graph.status(task_id)
            if status['state'] not in ('aggregate', 'satisfied') or not all(
                    graph.task(child).get('completed') is True for child in graph.children[task_id]):
                raise ValueError('DAG parent completion requires all verified and completed children')
            data['dag_receipts'] = {child: graph.task(child)['receipt'] for child in graph.children[task_id]}
        elif not data.get('merged'):
            raise ValueError('completion requires a verified merge receipt')
        if data.get('completed'):
            print('Plan task already completed: ' + task_id)
            return
        if data.get('dag_parent'):
            graph.marker_task(data)
            if graph.receipt(data) is None:
                raise ValueError('DAG child completion requires verified receipt')
            data['completed'] = True
            write(path, data)
            print('Completed internal DAG child ' + task_id)
            return
        binding = Path(data['binding']) if not (data.get('branches') or aggregate) else None
        if binding and binding.exists() and task_id not in binding_ids(json.loads(binding.read_text())):
            raise ValueError('branch binding changed; preserve both tasks')
        if data.get('branches') and data.get('server') and not Path(data['server']).exists():
            raise ValueError('Owning editor unavailable; retain receipts and retry completion')
        if data.get('server') and Path(data['server']).exists():
            expression = "luaeval(\"require('agent_config_plan').complete(_A)\", " + json.dumps(json.dumps(data)) + ')'
            result = subprocess.run(['nvim', '--server', data['server'], '--remote-expr', expression],
                                    capture_output=True, text=True, timeout=15)
            if result.returncode or result.stdout.strip() not in ('ok', 'pending'):
                raise ValueError('editor completion failed; merge succeeded, retain receipt and retry: ' + result.stdout + result.stderr)
            if result.stdout.strip() == 'pending':
                raise ValueError('editor completion is still pending; update the editor completion module and retry agent-task complete ' + task_id)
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


def complete(task_id, delegate=None):
    if ':' in task_id:
        return complete_parallel(*task_id.split(':', 1), delegate)
    import task_dag
    if task_id in task_dag.Graph().children:
        return complete_one(task_id)
    # Validate the whole explicit group before moving anything. Each member's
    # receipt and completion remain durable if a later archive needs recovery.
    with locked():
        tasks = bound_tasks(task_id)
        receipt = tasks[0].get('receipt')
        if any(not task.get('merged') or not receipt or task.get('receipt') != receipt for task in tasks):
            raise ValueError('completion requires a verified merge receipt for every associated task')
        binding = Path(tasks[0]['binding'])
        if binding.exists() and binding_ids(json.loads(binding.read_text())) != [task['id'] for task in tasks]:
            raise ValueError('branch binding changed; preserve associated tasks')
    for task in tasks:
        complete_one(task['id'])
    with locked():
        tasks = bound_tasks(task_id)
        binding = Path(tasks[0]['binding'])
        if binding.exists():
            if binding_ids(json.loads(binding.read_text())) != [task['id'] for task in tasks]:
                raise ValueError('branch binding changed; preserve associated tasks')
            binding.unlink()
    # Only the root bullet is archived; retry through the normal Planner watcher
    # if the owning editor is temporarily unavailable.
    for parent in {task.get('dag_parent') for task in tasks} - {None}:
        graph = task_dag.Graph()
        if graph.status(parent)['state'] == 'aggregate' and all(
                graph.task(child).get('completed') for child in graph.children[parent]):
            try:
                complete_one(parent)
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                print('DAG parent archive pending: ' + str(error))
    if delegate is None:
        delegate = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'bin/codex-delegate'))
    for task in tasks:
        for worker_id in reconcile_plan_workers(task, delegate=delegate):
            for result in delegate['cleanup_completed'](delegate['repository'](), worker_id):
                print('Worker cleanup: ' + json.dumps(result))


def finish_binding():
    # An absent binding is ordinary non-plan work, not an error.
    _, branch, binding = context()
    if not binding.exists():
        return None
    with locked():
        ids = binding_ids(json.loads(binding.read_text()))
        task_id = ids[0]
        tasks = bound_tasks(task_id)
        if tasks[0].get('branches'):
            task = tasks[0]
            member = task['branches'].get(branch.removeprefix('refs/heads/'))
            if not member or member['worktree'] != git('rev-parse', '--show-toplevel').stdout.strip():
                raise ValueError('Parallel worktree changed')
            if not task.get('integration', {}).get('passed'):
                raise ValueError('Parallel plan requires passing integrated checks before finalization')
            for item in task['branches'].values():
                if not item.get('merged') and reviewed_member(task, item) != item['evidence']:
                    raise ValueError('Parallel integration is stale')
            task_id += ':' + member['worker']
            tasks = [{**task, **member}]
        if [task['id'] for task in tasks] != ids or any(
                task.get('binding') != str(binding) or task.get('branch') != branch or task.get('merged')
                for task in tasks):
            raise ValueError('plan task/branch association disagrees; refusing finalization')
        import task_dag
        for task in tasks:
            task_dag.gate(task, cwd=Path.cwd())
        if any(task.get('default_push') == 'deny' for task in tasks):
            raise ValueError('push: deny forbids default-branch squash/merge/push, including offline finalization; verified feature-branch pushes remain allowed')
    return task_id


def finish_record_one(task_id, default_ref, merge_sha, feature_sha=None):
    """Persist squash evidence before cleanup; never archive or release binding."""
    with locked():
        task_id, _, worker = task_id.partition(':')
        path = record(task_id)
        parent_task = json.loads(path.read_text())
        data = finish_member(parent_task, worker)
        common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip())
        binding = Path(data['binding'])
        if binding.parent != common:
            raise ValueError('plan task is not bound to this repository')
        if not re.fullmatch(r'refs/heads/.+', default_ref) or default_ref == data['branch']:
            raise ValueError('default ref must identify a different local branch')
        if not re.fullmatch('[0-9a-f]{40,64}', merge_sha):
            raise ValueError('merge must be an actual full commit ID')
        receipt = data.get('receipt')
        if data.get('merged'):
            if receipt and receipt.get('kind') == 'git-squash' and receipt['commit'] == merge_sha and receipt['default_ref'] == default_ref:
                return 0
            raise ValueError('task already has different merge evidence')
        if task_id not in binding_ids(json.loads(binding.read_text())):
            raise ValueError('plan task/branch association disagrees')
        feature_sha = feature_sha or git('rev-parse', data['branch'] + '^{commit}').stdout.strip()
        if worker and (feature_sha != data['evidence']['commit'] or any(
                item.get('receipt', {}).get('commit') == merge_sha for item in parent_task['branches'].values())):
            raise ValueError('Squash does not match distinct reviewed branch evidence')
        parents = git('rev-list', '--parents', '-n', '1', merge_sha).stdout.split()
        if len(parents) != 2 or git('merge-base', '--is-ancestor', merge_sha, default_ref, check=False).returncode:
            raise ValueError('merge commit must be a single-parent commit on the default branch')
        parent = parents[1]
        expected = git('merge-tree', '--write-tree', parent, feature_sha).stdout.splitlines()[0]
        actual = git('rev-parse', merge_sha + '^{tree}').stdout.strip()
        if actual != expected or actual == git('rev-parse', parent + '^{tree}').stdout.strip():
            raise ValueError('squash tree does not integrate the bound feature work')
        data.update(merged=True, receipt=dict(kind='git-squash', default_ref=default_ref,
                    commit=merge_sha, parent=parent, feature=feature_sha))
        write(path, parent_task)
    return 0


def finish_record(task_id, default_ref, merge_sha, feature_sha=None):
    if ':' in task_id:
        return finish_record_one(task_id, default_ref, merge_sha, feature_sha)
    tasks = bound_tasks(task_id)
    for task in tasks:
        finish_record_one(task['id'], default_ref, merge_sha, feature_sha)
    return 0


def squash_receipt(evidence):
    """Verify the wrapper's successful result, including older gfinish versions."""
    if git('show-ref', '--verify', '--quiet', evidence['branch'], check=False).returncode != 1:
        raise ValueError('feature branch remains or its removal could not be verified')
    changed = []
    for line in evidence['refs']:
        ref, old = line.split()
        current = git('rev-parse', '--verify', ref, check=False)
        if ref != evidence['branch'] and current.returncode == 0 and current.stdout.strip() != old:
            changed.append((ref, current.stdout.strip()))
    if len(changed) != 1:
        raise ValueError('cannot identify the successful squash; no receipt recorded')
    default_ref, merge_sha = changed[0]
    parents = git('rev-list', '--parents', '-n', '1', merge_sha).stdout.split()
    if len(parents) != 2:
        raise ValueError('successful finalization requires a single-parent squash')
    expected = git('merge-tree', '--write-tree', parents[1], evidence['feature']).stdout.splitlines()[0]
    actual = git('rev-parse', merge_sha + '^{tree}').stdout.strip()
    if actual != expected or actual == git('rev-parse', parents[1] + '^{tree}').stdout.strip():
        raise ValueError('squash tree does not integrate the finalized feature work')
    return dict(kind='git-squash', default_ref=default_ref, commit=merge_sha, feature=evidence['feature'])


def finish_data(token):
    task_id, _, worker = token.partition(':')
    return finish_member(json.loads(record(task_id).read_text()), worker)


def legacy_receipt(task_id, evidence):
    data = finish_data(task_id)
    if evidence['id'] != task_id or evidence['branch'] != data['branch']:
        raise ValueError('wrapper task identity disagrees')
    receipt = squash_receipt(evidence)
    finish_record(task_id, receipt['default_ref'], receipt['commit'], feature_sha=evidence['feature'])


def worker_association(primary, branch, task_id):
    # The launch ledger explicitly records both worktree and branch. Never use
    # the latest worker, selection text, or branch disappearance as association.
    ledger = Path(primary) / '.codex-tasks'
    if not ledger.exists():
        return None
    delegate = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'bin/codex-delegate'))
    delegate['no_symlink'](ledger)
    worktree = git('rev-parse', '--show-toplevel').stdout.strip()
    matches = []
    for path in ledger.glob('*.json'):
        data = delegate['read'](path)
        if data.get('worktree') == worktree and data.get('branch') == branch.removeprefix('refs/heads/'):
            if task_id and task_id not in worker_plan_ids(data):
                continue
            matches.append(data['id'])
    if len(matches) != 1:
        print('No unique explicit worker association; worker cleanup skipped.')
        return None
    return delegate, delegate['repository'](), matches[0]


def finish_success(task_id, delegate=None):
    # Called after full success; only a previously verified receipt can archive.
    data = finish_data(task_id)
    if not data.get('merged') or not data.get('receipt'):
        evidence = os.environ.get('AGENT_TASK_FINISH_CONTEXT')
        if not evidence:
            raise ValueError('completion requires finish-record TASK_ID DEFAULT_REF MERGE_SHA before cleanup; use agent-task finish with older gfinish')
        legacy_receipt(task_id, json.loads(evidence))
    common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip())
    if Path(data['binding']).parent != common:
        raise ValueError('plan task is not bound to this repository')
    try:
        complete(task_id, delegate=delegate)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError('merge succeeded; plan completion pending. Retry `agent-task complete ' + task_id + '`: ' + str(error)) from error
    return 0


def worker_description(data):
    """Keep provenance explicit: a launch prompt is not a user quotation."""
    for field, label in (('user_request', 'user request'),
                         ('task_description', 'delegation summary'),
                         ('prompt', 'delegation prompt excerpt')):
        text = data.get(field)
        if text and text.strip():
            # One short line, even for older ledgers containing technical prompts.
            text = ' '.join(text.split())
            text = text.replace('<!--', '&lt;!--')
            if len(text) > 200:
                label += ' (truncated)'
                text = text[:197] + '…'
            return label + ': ' + text
    return 'description unavailable; branch: ' + data['branch']


def verify_worker_receipt(receipt, cwd=None, *, object_env=None):
    commit, feature, default_ref = (receipt[k] for k in ('commit', 'feature', 'default_ref'))
    if (not re.fullmatch('[0-9a-f]{40,64}', commit)
            or not re.fullmatch('[0-9a-f]{40,64}', feature)
            or not re.fullmatch(r'refs/heads/.+', default_ref)
            or git('merge-base', '--is-ancestor', commit, default_ref, cwd=cwd, check=False).returncode):
        raise ValueError('worker receipt is not on the recorded default branch')
    parents = git('rev-list', '--parents', '-n', '1', commit, cwd=cwd).stdout.split()
    if len(parents) != 2:
        raise ValueError('worker receipt requires a single-parent squash')
    expected = git('merge-tree', '--write-tree', parents[1], feature, cwd=cwd, env=object_env).stdout.splitlines()[0]
    actual = git('rev-parse', commit + '^{tree}', cwd=cwd).stdout.strip()
    if actual != expected or actual == git('rev-parse', parents[1] + '^{tree}', cwd=cwd).stdout.strip():
        raise ValueError('worker receipt does not integrate the recorded feature')


def reconcile_plan_workers(task, worker_id=None, delegate=None):
    """Project verified plan evidence and return only newly finalized worker IDs."""
    if not task.get('completed') or not task.get('merged'):
        raise ValueError('worker reconciliation requires completed plan evidence')
    if any(not member.get('completed') or member.get('receipt') != task.get('receipt')
           for member in bound_tasks(task['id'])):
        raise ValueError('worker reconciliation requires all associated tasks completed')
    if delegate is None:
        delegate = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'bin/codex-delegate'))
    context = delegate['repository']()
    primary, common, _ = context
    if worker_id is None and not (primary / '.codex-tasks').exists():
        return []
    # A deleted linked worktree cannot be reopened; the persisted binding
    # still identifies its repository, independently of pane/worktree presence.
    if (Path(task['binding']).parent != common
            or (Path(task['repo']).is_dir() and Path(git(
                'rev-parse', '--path-format=absolute', '--git-common-dir',
                cwd=task['repo']).stdout.strip()) != common)):
        raise ValueError('plan completion belongs to a different repository')
    receipt = task.get('receipt') or {}
    if receipt.get('kind') != 'git-squash':
        if worker_id:
            raise ValueError('worker reconciliation requires a git-squash receipt')
        return []
    finalized = []
    with delegate['writing'](*context) as ledger:
        paths = [ledger / (worker_id + '.json')] if worker_id else sorted(ledger.glob('*.json'))
        for path in paths:
            worker = delegate['read'](path)
            if not set(worker_plan_ids(worker)).intersection(task.get('bound_ids', [task['id']])) or 'refs/heads/' + worker['branch'] != task['branch']:
                if worker_id:
                    raise ValueError('worker and completed plan association disagree')
                continue
            if worker['id'] != path.stem:
                raise ValueError('worker identity changed')
            verify_worker_receipt(receipt)
            if worker.get('finalized'):
                if any(worker['finalized'].get(k) != receipt.get(k)
                       for k in ('kind', 'default_ref', 'commit', 'feature')):
                    raise ValueError('worker already has different finalization evidence')
                continue
            worker.update(finalized=receipt, updated_at=delegate['now']())
            delegate['replace'](path, worker)
            finalized.append(worker['id'])
    return finalized


def reconcile_worker(worker_id):
    if not re.fullmatch('[0-9a-f]{32}', worker_id):
        raise ValueError('invalid worker identity')
    delegate = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'bin/codex-delegate'))
    primary, _, _ = delegate['repository']()
    worker = delegate['read'](primary / '.codex-tasks' / (worker_id + '.json'))
    if worker['id'] != worker_id or not worker.get('plan_task'):
        raise ValueError('worker reconciliation requires an explicit plan association')
    with locked():
        task = json.loads(record(worker['plan_task']).read_text())
        if task['id'] != worker['plan_task']:
            raise ValueError('plan identity changed')
        if task.get('branches'):
            member = finish_member(task, worker_id)
            if not member.get('finalized'):
                raise ValueError('Parallel branch finalization is incomplete')
            project_receipt(task, worker_id, member['receipt'], delegate, delegate['repository']())
        else:
            reconcile_plan_workers(task, worker_id, delegate=delegate)
    print('Reconciled finalized worker ' + worker_id)
    return 0


def complete_worker(worker_id, recovery=True, delegate=None):
    """Record only an explicitly finalized, unbound worker; never read a plan."""
    if not re.fullmatch('[0-9a-f]{32}', worker_id):
        raise ValueError('invalid worker identity')
    if delegate is None:
        delegate = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'bin/codex-delegate'))
    primary, _, _ = delegate['repository']()
    data = delegate['read'](primary / '.codex-tasks' / (worker_id + '.json'))
    receipt = data.get('finalized') or {}
    if data['id'] != worker_id or data.get('plan_task') or receipt.get('kind') != 'git-squash':
        raise ValueError('requires an explicitly finalized worker without a plan task')
    verify_worker_receipt(receipt)
    commit, feature = receipt['commit'], receipt['feature']
    marker = ' <!-- agent-worker:' + worker_id + ' -->'
    with locked():
        done = done_path()
        previous = read_text(done) if done.exists() else ''
        if any(line.endswith(marker) for line in previous.splitlines()):
            return 0
        label = ('recovered delegated work (no plan linkage; historical completion time unknown): ' if recovery
                 else 'delegated work (no plan linkage): ')
        entry = ('- [x] ' + timestamp() + ': ' + label + worker_description(data) + marker + '\n'
                 + '  - Worker: ' + worker_id + '; squash: ' + commit + '; feature: ' + feature + '\n')
        done.parent.mkdir(parents=True, exist_ok=True)
        with done.open('a', encoding='utf-8', newline='') as stream:
            stream.write(('\n' if previous and not previous.endswith('\n') else '') + entry)
            stream.flush()
            os.fsync(stream.fileno())
    return 0


def finish(args):
    # Older gfinish has no pre-cleanup hook. Capture feature identity in advance
    # and verify the resulting squash only after its successful return.
    caller = Path.cwd()
    records = git('worktree', 'list', '--porcelain', '-z').stdout.split('\0\0')
    roots = [entry.split('\0', 1)[0][len('worktree '):] for entry in records if entry]
    primary = roots[0]
    # Keep -m's value and everything after -- literal, as in gfinish.
    options = iter(args)
    target = None
    automatic = False
    for option in options:
        if option == '--':
            break
        if option == '-m':
            next(options, None)
        if option == '--auto':
            automatic = True
        if option == '--worktree':
            value = next(options, None)
            if target is not None or value not in roots:
                raise ValueError('--worktree requires one exact absolute worktree root in this repository')
            target = value
    if target is not None:
        os.chdir(target)
    task_id = finish_binding()
    if automatic:
        import auto_integration
        auto_integration.preflight()
    branch = git('symbolic-ref', '--quiet', 'HEAD').stdout.strip()
    feature = git('rev-parse', 'HEAD').stdout.strip()
    before = git('for-each-ref', '--format=%(refname) %(objectname)', 'refs/heads/').stdout.splitlines()
    worker = worker_association(primary, branch, task_id.split(':')[0] if task_id else None)
    # Retain executable helpers before gfinish can delete this source worktree.
    delegate = worker[0] if worker else (runpy.run_path(
        str(Path(__file__).resolve().parents[1] / 'bin/codex-delegate')) if task_id else None)
    evidence = dict(id=task_id, branch=branch, feature=feature, refs=before)
    environment = dict(os.environ, AGENT_TASK_FINISH_CONTEXT=json.dumps(evidence))
    prior = None
    integrated = Path(git('rev-parse', '--absolute-git-dir').stdout.strip()) / 'partial-integrated.json'
    if target in roots[1:] and not automatic and integrated.exists():
        state = json.loads(integrated.read_text())
        if state['sync'] == feature:
            import argparse
            import partial_approval
            parser = argparse.ArgumentParser(prog='agent-task finish', allow_abbrev=False)
            parser.add_argument('--worktree', required=True)
            parser.add_argument('-y', '--yes', action='store_true', required=True)
            parser.add_argument('-m', required=True)
            parser.parse_args(args)
            prior = partial_approval.finish_integrated(Path(primary), task_id, state)
    if not prior:
        status = subprocess.run(['gfinish', *args], cwd=caller, env=environment).returncode
        if status:
            return status
    os.chdir(primary)
    # gfinish cancellation can return zero. A retained branch is not success.
    if git('show-ref', '--verify', '--quiet', branch, check=False).returncode == 0:
        print('Branch remains; no completion or worker cleanup recorded.')
        return 0
    if task_id:
        data = finish_data(task_id)
        if not data.get('merged'):
            legacy_receipt(task_id, evidence)
        finish_success(task_id, delegate=delegate)
    if worker and not task_id:
        receipt = prior or squash_receipt(evidence)
        delegate, context, worker_id = worker
        delegate['update'](context, worker_id, finalized=receipt)
        # gfinish may have removed the worktree containing this source.
        complete_worker(worker_id, recovery=False, delegate=delegate)
        for result in delegate['cleanup_completed'](context, worker_id):
            print('Worker cleanup: ' + json.dumps(result))
    return 0


def retarget(task_id, repo):
    target = Path(git('rev-parse', '--show-toplevel', cwd=repo).stdout.strip()).resolve()
    with locked():
        path = record(task_id)
        data = json.loads(path.read_text())
        import task_dag
        if task_id in task_dag.Graph().members() or data.get('dag_parent'):
            raise ValueError('Cannot retarget a task with DAG dependencies')
        if data.get('branches') or data.get('binding') or data.get('merged'):
            raise ValueError('cannot retarget a bound or merged task')
        data['repo'] = str(target)
        write(path, data)
    print('Retargeted plan task ' + task_id + ' to ' + str(target))
    return 0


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


def bind_pr_one(task_id, url):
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
        import task_dag
        task_dag.gate(data)
        if data.get('dag_parent'):
            raise ValueError('Internal DAG children require verified automatic squash')
        if data.get('branches'):
            raise ValueError('Parallel plans require individual branch finalization')
        binding = Path(data['binding'])
        if binding.parent != common or task_id not in binding_ids(json.loads(binding.read_text())):
            raise ValueError('plan task is not bound to this repository')
        if data.get('merged') or pr['head']['ref'] != data['branch'].removeprefix('refs/heads/'):
            raise ValueError('task is already merged or PR head differs from its bound branch')
        head = pr['head']
        if (not head.get('repo') or head['repo']['full_name'].lower() != pr['base']['repo']['full_name'].lower()
                or pr['state'] != 'open' or pr['merged'] is not False
                or head['sha'] != git('rev-parse', data['branch'] + '^{commit}').stdout.strip()):
            raise ValueError('PR must be open and its head repository/commit must match current bound work')
        association = dict(url=url, id=pr['id'], head=head['sha'], repository=head['repo']['full_name'].lower(), branch=head['ref'])
        if data.get('pr') and any(data['pr'][key] != association[key] for key in ('url', 'id')):
            raise ValueError('task already has a different explicit PR association')
        data['pr'] = association
        write(path, data)
    print('Bound plan task ' + task_id + ' to ' + url)
    return 0


def bind_pr(task_id, url):
    for task in bound_tasks(task_id):
        bind_pr_one(task['id'], url)
    return 0


def reconcile():
    # Work from durable records even after an external tool deletes the branch
    # or worktree. Neither deletion nor a latest selection proves a merge.
    common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip())
    with locked():
        tasks = [json.loads(path.read_text()) for path in sorted(state().glob('*.json'))]
    for task in tasks:
        task = json.loads(record(task['id']).read_text())
        if (not task.get('pr') or task.get('completed')
                or Path(task['binding']).parent != common):
            continue
        if any(not member.get('merged') for member in bound_tasks(task['id'])):
            pr = pull_request(task['pr']['url'])
            association = task['pr']
            if not all(key in association for key in ('repository', 'branch', 'head')):
                raise ValueError('PR association lacks head evidence; while the PR is open, refresh with agent-task bind-pr ' + task['id'] + ' ' + association['url'])
            if (pr['id'] != association['id'] or not pr['head'].get('repo')
                    or pr['head']['repo']['full_name'].lower() != association['repository']
                    or pr['head']['ref'] != association['branch']
                    or pr['head']['sha'] != association['head']):
                raise ValueError('PR identity/head changed; nothing archived. While open, refresh with agent-task bind-pr ' + task['id'] + ' ' + association['url'])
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
                tasks_in_branch = bound_tasks(task['id'])
                binding = Path(data['binding'])
                if binding.exists() and binding_ids(json.loads(binding.read_text())) != [item['id'] for item in tasks_in_branch]:
                    raise ValueError('branch binding changed; preserve associated tasks')
                if any(item.get('pr') != task['pr'] for item in tasks_in_branch):
                    raise ValueError('associated tasks have different PR evidence')
                for item in tasks_in_branch:
                    item.update(merged=True, receipt=dict(kind='github-pr', url=pr['html_url'],
                                id=pr['id'], merged_at=pr['merged_at'], commit=pr['merge_commit_sha']))
                    if pr['base'].get('ref'):
                        item['receipt']['default_ref'] = 'refs/heads/' + pr['base']['ref']
                    write(record(item['id']), item)
        try:
            complete(task['id'])
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise ValueError('PR merge verified; plan completion pending. Retry `agent-task complete '
                             + task['id'] + '`: ' + str(error)) from error
    return 0


def command(action, args):
    if action == 'migrate-history' and len(args) <= 1:
        return migrate_history(*args)
    if action == 'reconcile-worker' and len(args) == 1:
        return reconcile_worker(args[0])
    if action == 'complete-worker' and len(args) == 1:
        return complete_worker(args[0])
    if action == 'retarget' and len(args) == 2:
        return retarget(*args)
    if action == 'finish-record' and len(args) == 3:
        return finish_record(*args)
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
    if action == 'bind' and args:
        bind(args)
        return 0
    if len(args) != 1:
        raise ValueError('Usage: agent-task ' + action + ' TASK_ID')
    complete(args[0])
    return 0
