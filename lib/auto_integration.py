"""Opt-in finalization of an exact, independently reviewed integration candidate."""
import json
import os
from pathlib import Path
import subprocess

import agent_target
import cockpit_actions
import delegate_registry
import plan_completion as plans
import task_spec
import worker_execution
import worker_review


def saved_target(root):
    """Locate the unique current plan item for a recorded task."""
    lines = plans.read_text(Path(root['source'])).splitlines()
    marker = ' <!-- agent-task:' + root['id'] + ' -->'
    matches = [i for i, line in enumerate(lines) if line.endswith(marker) and plans.ITEM.match(line)]
    if len(matches) != 1:
        return None
    nodes, owners, _, fenced = agent_target.scopes(lines)
    index = matches[0]
    return None if index in fenced else (nodes, owners[index])


def policy(task):
    """Both the confirmed selection and current saved plan must authorize this command."""
    command = task.get('auto_merge')
    if (not isinstance(command, list) or not command or not all(isinstance(arg, str) for arg in command)
            or task.get('default_push') == 'deny' or task.get('branches') or task.get('merged')
            or task.get('completed')):
        return None
    import task_dag
    root = task_dag.marker_task(task)
    if root.get('default_push') == 'deny' or root.get('auto_merge') != command:
        return None
    target = saved_target(root)
    if not target:
        return None
    nodes, owner = target
    if agent_target.auto_merge(nodes, owner) != command:
        return None
    fields = nodes[owner]['config'] or {}
    if 'path' not in fields or 'use' in fields:
        return None
    source = Path(fields['path']).expanduser()
    if not source.is_absolute():
        return None
    if Path(delegate_registry.git('rev-parse', '--show-toplevel', cwd=source)).resolve() != Path(task['repo']).resolve():
        return None
    return command


def cache_policy(task):
    """Tree reuse is an explicit, frozen assertion about the verification command."""
    command = task.get('verify_cache')
    if not command or not policy(task):
        return None
    import task_dag
    root = task_dag.marker_task(task)
    if root.get('verify_cache') != command:
        return None
    lines = plans.read_text(Path(root['source'])).splitlines()
    nodes, owners, _, _ = agent_target.scopes(lines)
    marker = ' <!-- agent-task:' + root['id'] + ' -->'
    index = next(i for i, line in enumerate(lines) if line.endswith(marker) and plans.ITEM.match(line))
    return command if agent_target.verification_cache(nodes, owners[index]) == command else None


def assignment(worker):
    ids = plans.worker_plan_ids(worker)
    if len(ids) != 1 or worker['branch'] == 'seen' or not worker_execution.transferred(worker) or not worker.get('spec'):
        return None
    task = delegate_registry.read(plans.record(ids[0], create=False))
    if task.get('branch') != 'refs/heads/' + worker['branch'] or not task.get('binding'):
        return None
    command = policy(task)
    if not command:
        return None
    return task, command


def current(worker):
    expected = worker_review.revision(worker)
    item = next(n for n in worker['notifications'] if n['id'] == expected['notification'])
    review = item.get('review') or {}
    if all(review.get(key) == value for key, value in expected.items()):
        if review.get('verdict') == 'changes-required':
            raise ValueError('Independent review requires changes: ' + review['summary'])
        return worker_review.require_current(worker)
    return None


def evidence(default_ref, base, feature, candidate):
    """Validate the exact candidate constructed by gfinish, not a mutable preview."""
    git = delegate_registry.git
    if git('rev-parse', default_ref) != base or git('rev-parse', 'HEAD') != feature:
        raise ValueError('Base or feature moved before auto integration')
    if git('status', '--porcelain'):
        raise ValueError('Feature worktree changed before auto integration')
    if git('rev-list', '--parents', '-n', '1', candidate).split() != [candidate, base]:
        raise ValueError('Candidate is not the exact single-parent squash')
    tree = git('merge-tree', '--write-tree', base, feature).splitlines()[0]
    if git('rev-parse', candidate + '^{tree}') != tree:
        raise ValueError('Candidate tree differs from the exact integration')
    return tree


def prepared(feature):
    root, _, _ = delegate_registry.repository()
    task_id = plans.finish_binding()
    if not task_id or ':' in task_id or len(plans.bound_tasks(task_id)) != 1:
        raise ValueError('Auto integration requires exactly one bound plan task and branch')
    task = delegate_registry.read(plans.record(task_id, create=False))
    if not policy(task):
        raise ValueError('Auto integration requires confirmed merge: auto and the current saved verify command')
    owner = plans.continuation_owner(task)
    if not owner:
        raise ValueError('Auto integration requires an exact Worker origin')
    association = plans.worker_association(str(root), task['branch'].removeprefix('refs/heads/'), task_id)
    if not association:
        raise ValueError('Auto integration requires an exact assigned Worker')
    _, _, worker_id, session = association
    origin = owner['origin']

    def eligible():
        worker = cockpit_actions.worker(origin, worker_id)
        if worker.get('codex_session') != session:
            raise ValueError('Worker session changed')
        import task_dag
        task_dag.gate(delegate_registry.read(plans.record(task_id, create=False)), cwd=Path.cwd())
        authorized = assignment(worker)
        if not authorized or authorized[0]['id'] != task_id or authorized[0]['auto_merge'] != task['auto_merge']:
            raise ValueError('Auto integration policy or worker assignment changed')
        if Path(worker['worktree']).resolve() != Path.cwd().resolve():
            raise ValueError('Auto integration requires the exact feature worktree')
        # Only the owning Worker can publish while its turn is running; do not
        # race an active checkout from another agent or editor process.
        identity = worker['execution']['route']['process']
        processes = worker_execution.processes()
        pid = identity['pid']
        ancestor = os.getpid()
        while ancestor in processes and ancestor != pid:
            ancestor = processes[ancestor][0]
        if ancestor != pid or processes.get(pid, (None, None))[1] != identity['started']:
            raise ValueError('Auto integration must run inside the exact owning Worker process')
        # Never bypass outstanding human decisions, permissions, or verification.
        actions = Path(origin + '.actions')
        if any(cockpit_actions.open_for_worker(action, worker)
               for action in (cockpit_actions.read_action(p) for p in actions.glob('*.json'))):
            raise ValueError('Resolve the existing Worker Action Required before auto integration')
        progress = authorized[0].get('progress') or {}
        if progress.get('actor') in ('user', 'coordinator') or progress.get('state') == 'withdrawn':
            raise ValueError('Auto integration cannot take over a human/coordinator or withdrawn task')
        task_spec.check(worker, worker['report'])
        if worker_review.revision(worker)['commit'] != feature:
            raise ValueError('Worker report does not match the candidate feature')
        return worker

    worker = eligible()
    review = current(worker)
    if not review:
        # Reuse the existing independent review, its durable reservation and ledger.
        subprocess.run(['codex-delegate', '--ocp', 'worker-review'], cwd=root,
                       input=json.dumps(dict(origin=origin, worker=worker_id)), text=True, check=True)
        review = current(eligible())
    if not review:
        raise ValueError('Independent review did not approve this revision')
    return task, eligible, review


def preflight():
    """Review can run concurrently per worker, before taking the finalization lock."""
    prepared(delegate_registry.git('rev-parse', 'HEAD'))


def check(default_ref, base, feature, candidate):
    tree = evidence(default_ref, base, feature, candidate)
    task, eligible, review = prepared(feature)

    import verification_cache
    cache = cache_policy(task)
    reused = verification_cache.verify(str(Path.cwd()), candidate, task['auto_merge'], cache)
    if (current(eligible()) != review or evidence(default_ref, base, feature, candidate) != tree
            or (reused and cache_policy(json.loads(plans.record(task['id']).read_text())) != cache)):
        raise ValueError('Review or integrated state changed during verification; retry')
    print('Auto integration verified exact squash ' + candidate)
