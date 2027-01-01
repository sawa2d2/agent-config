"""Staged ACP handoff. Origins are provenance; only recipients may change."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import time
import uuid

import cockpit_actions as files
import worker_notifications as notifications
import plan_completion as plans


def read(path):
    return files.read(Path(path))


def record(origin):
    path = Path(origin + '.actions') / '.handoff'
    return read(path) if path.exists() else None


def predecessor(origin):
    path = Path(origin + '.actions') / '.predecessor'
    return read(path) if path.exists() else None


@contextmanager
def locked(origin):
    # One routing lock also fences notification claims and continuation claims.
    path = Path(origin).parent / '.handoffs.lock'
    if path.is_symlink():
        raise ValueError('Refusing handoff lock symlink')
    with path.open('a') as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        yield


def save(origin, name, value):
    with files.locked(origin) as folder:
        files.save(folder / name, value)
        fd = os.open(str(folder), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def scopes(api, recipient, gate_actions=True):
    """An empty result fences retired and not-yet-activated conversations."""
    recipient = notifications.origin(api, recipient)
    outgoing = record(recipient)
    if outgoing and outgoing['phase'] not in ('cancelled', 'recovered'):
        return []
    incoming = predecessor(recipient)
    inherited = []
    if incoming:
        parent = record(incoming['origin'])
        if not parent or parent['id'] != incoming['id'] or parent.get('successor') != recipient:
            raise ValueError('Handoff predecessor identity changed')
        if parent['phase'] != 'active':
            return []
        inherited = parent['scopes']
        for scope in inherited:
            if {q['id'] for q in questions(api, scope)} != set(scope.get('questions', [])):
                raise ValueError('Inherited question binding missing; reconcile before continuing')
            for identity, repo in scope['coordinator_plans'].items():
                task = api.read(plans.record(identity, create=False))
                if task.get('continuation_origin') != scope['origin'] or task.get('repo') != repo:
                    raise ValueError('Inherited coordinator task ownership changed')
            assigned = workers(api, scope)
            if {b['id'] for b, _ in assigned} != set(scope['workers']):
                raise ValueError('Inherited worker binding missing; reconcile before continuing')
            for binding, worker in assigned:
                if (scope['plans'][worker['id']] != plans.worker_plan_ids(worker) or
                        scope['repos'][worker['id']] != binding['repo']):
                    raise ValueError('Inherited task/repository binding changed; reconcile before continuing')
        if gate_actions and any(open_actions(api, scope) for scope in inherited):
            return []
    return [dict(origin=recipient, workers=None)] + inherited


def workers(api, scope):
    result = []
    for ref in sorted(Path(scope['origin'] + '.workers').glob('*.json')):
        binding = api.read(ref)
        if scope['workers'] is not None and binding['id'] not in scope['workers']:
            continue
        worker = api.read(Path(binding['repo']) / '.codex-tasks' / (binding['id'] + '.json'))
        if worker['id'] != binding['id'] or worker.get('ocp_origin') != scope['origin']:
            raise ValueError('Worker origin association changed')
        import worker_execution
        if not worker_execution.transferred(worker):
            result.append((binding, worker))
    return result


def open_actions(api, scope):
    result = []
    for path in Path(scope['origin'] + '.actions').glob('*.json'):
        action = files.read_action(path)
        if action['origin'] != scope['origin']:
            raise ValueError('Action origin association changed')
        if action['status'] == 'open':
            if action.get('worker'):
                if scope['workers'] is not None and action['worker'] not in scope['workers']:
                    continue
                import cockpit_actions
                import worker_execution
                if worker_execution.transferred(cockpit_actions.worker(scope['origin'], action['worker'])):
                    continue
            result.append(action)
    return result


def coordinator_tasks(api, scope):
    import cockpit_actions
    import worker_execution
    transferred = set()
    for ref in Path(scope['origin'] + '.workers').glob('*.json'):
        worker = cockpit_actions.worker(scope['origin'], ref.stem)
        if worker_execution.transferred(worker):
            transferred.update(plans.worker_plan_ids(worker))
    return [task for path in sorted(plans.state(create=False).glob('*.json'))
            for task in [api.read(path)]
            if task.get('id') not in transferred and task.get('continuation_origin') == scope['origin'] and
            (scope.get('coordinator_plans') is None or task['id'] in scope['coordinator_plans'])]


def questions(api, scope):
    path = Path(scope['origin'] + '.actions') / '.questions'
    records = api.read(path) if path.exists() else {}
    selected = scope.get('questions', [] if scope['workers'] is not None else None)
    result = [q for q in records.values() if selected is None or q['id'] in selected]
    if any(q['origin'] != scope['origin'] for q in result):
        raise ValueError('Question origin association changed')
    return result


def check_continuation(origin):
    path = Path(origin + '.actions') / '.continuations'
    flight = read(path) if path.exists() else None
    if flight and not (isinstance(flight, dict) and not flight.get('uncertain') and (flight['state'] == 'idle' or (flight['state'] == 'queued' and flight['expires'] <= time.time()))):
        raise ValueError('Continuation reservation or uncertain delivery prevents handoff/recovery')


def fingerprint(api, scope_list):
    rows = []
    for scope in scope_list:
        check_continuation(scope['origin'])
        selected_questions = questions(api, scope)
        if any(q['delivery'] != 'delivered' for q in selected_questions):
            raise ValueError('Uncertain selected question delivery prevents handoff')
        rows.extend(dict(origin=scope['origin'], question=q) for q in selected_questions)
        rows.extend(dict(origin=scope['origin'], coordinator_task=task) for task in coordinator_tasks(api, scope))
        if open_actions(api, scope):
            raise ValueError('Open user actions prevent handoff')
        for binding, worker in workers(api, scope):
            if worker.get('finalized'):
                continue
            if any(n['delivery'] != 'delivered' for n in worker.get('notifications', [])):
                raise ValueError('Pending or uncertain notification prevents handoff')
            rows.append(dict(origin=scope['origin'], binding=binding, report=worker.get('report'),
                             coordinator_progress=worker.get('coordinator_progress'),
                             notifications=worker.get('notifications'), plans=[
                                 api.read(plans.record(identity, create=False)) for identity in plans.worker_plan_ids(worker)]))
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def backlog(cwd, *args):
    proc = subprocess.run([str(Path(__file__).resolve().parents[1] / 'bin/agent-backlog'), *args],
                          cwd=cwd, text=True, capture_output=True, timeout=15)
    if proc.returncode:
        raise ValueError('agent-backlog ' + ' '.join(args) + ': ' + proc.stderr.strip() + proc.stdout.strip())
    return proc.stdout.strip()


def task_binding(origin):
    """Resolve only an explicit origin binding or its exact staged successor."""
    incoming = predecessor(origin)
    if incoming:
        parent = record(incoming['origin'])
        if not parent or parent['id'] != incoming['id'] or parent.get('successor') != origin:
            raise ValueError('Handoff predecessor identity changed')
        return {key: parent[key] for key in ('workspace', 'task', 'path')}
    path = Path(origin + '.actions') / '.handoff-task'
    return read(path) if path.exists() else None


def note(state):
    cwd, identity = state['workspace'], state['task']
    binding = task_binding(state['origin'])
    if binding != {key: state[key] for key in ('workspace', 'task', 'path')}:
        raise ValueError('Source shared-note binding changed')
    path = Path(backlog(cwd, 'path', identity))
    if str(path) != state['path'] or path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError('Handoff note path changed or is not a regular file')
    if path.stat().st_size > 1024 * 1024:
        raise ValueError('Handoff note exceeds 1 MiB')
    data = path.read_bytes()
    return data, hashlib.sha256(data).hexdigest()


def check_note(state):
    data, digest = note(state)
    if digest != state['digest'] or ('OCP handoff: ' + state['id']).encode() not in data:
        raise ValueError('Handoff note acknowledgement is stale')
    backlog(state['workspace'], 'check', state['task'])


def read_execution(origin):
    path = Path(origin + '.actions') / '.execution'
    return read(path) if path.exists() else None


def command(api, request):
    origin = notifications.origin(api, request['origin'])
    with locked(origin):
        op = request['op']
        state = record(origin)
        lease_path = Path(origin + '.actions') / '.execution'
        lease = read(lease_path) if lease_path.exists() else None
        import work_continuation
        if op != 'cleanup-status' and work_continuation.stopped_execution(lease, request.get('editor_pid')):
            lease = lease.get('uncertain')
            save(origin, '.execution', lease)
        if op == 'bind-task':
            # Explicit caller-supplied shared-note ID, never the workspace selector
            # or a similarly shaped plan ID. Existing associations are immutable.
            identity = api.read(Path(origin))
            task = request.get('task')
            if not isinstance(task, str) or not task:
                raise ValueError('An explicit authorized shared-note task ID is required')
            path = backlog(identity['workspace'], 'path', task)
            binding = dict(workspace=identity['workspace'], task=task, path=path)
            existing = task_binding(origin)
            if predecessor(origin) or state or (existing and existing != binding):
                raise ValueError('Cannot replace or infer a conversation shared-note binding')
            save(origin, '.handoff-task', binding)
            return binding
        if op == 'rearm':
            incoming = predecessor(origin)
            if not incoming or not scopes(api, origin):
                raise ValueError('Only the active successor can rearm')
            incoming['rearmed'] = True
            save(origin, '.predecessor', incoming)
            return incoming
        if op in ('acquire', 'steer-plan-targets'):
            targets = request.get('plan_targets')
            if targets is not None and (not isinstance(targets, list) or
                    any(not isinstance(item, str) or not re.fullmatch(r'[0-9a-f]{32}', item) for item in targets)):
                raise ValueError('Invalid submitted plan targets')
        if op == 'steer-plan-targets':
            if not lease or request.get('token') != lease['token']:
                raise ValueError('Execution lease changed')
            lease['plan_targets'] = targets
            save(origin, '.execution', lease)
            return {}
        if op == 'acquire':
            if request.get('reset') and predecessor(origin):
                raise ValueError('Recover the original owner before resetting an inherited conversation')
            transition = request.get('transition')
            allowed = bool(scopes(api, origin))
            if transition:
                parent = predecessor(origin)
                current = state or (record(parent['origin']) if parent else None)
                allowed = bool(current and current['id'] == transition and current['phase'] in ('preparing', 'staged'))
            reservation_path = Path(origin + '.actions') / '.continuations'
            reservation = read(reservation_path) if reservation_path.exists() else None
            processes = work_continuation.execution_processes(request)
            inspection = bool(request.get('continuation_token') and lease and not lease.get('processes') and isinstance(reservation, dict) and
                              reservation.get('inspection') and reservation.get('state') == 'sending' and
                              request.get('continuation_token') == reservation.get('token') and
                              processes and all(reservation.get('processes', {}).get(str(request[key])) == processes.get(str(request[key]))
                                                for key in ('editor_pid', 'acp_pid')))
            if (lease and not inspection) or not allowed:
                raise ValueError('Conversation is executing or fenced')
            lease = dict(token=uuid.uuid4().hex, transition=transition, plan_targets=targets,
                         processes=processes, editor_pid=request.get('editor_pid'), acp_pid=request.get('acp_pid'),
                         uncertain=lease if inspection else None)
            save(origin, '.execution', lease)
            return lease
        if op == 'release':
            if not lease or request.get('token') != lease['token']:
                raise ValueError('Execution lease changed')
            save(origin, '.execution', lease.get('uncertain'))
            return {}
        if op == 'abandon':
            if request.get('stopped') is not True or not request.get('summary', '').strip():
                raise ValueError('Abandon requires stopped-session attestation and reconciliation summary')
            # Reconcile the old lease without dropping the active inspection's
            # duplicate-send fence. Retain the checked evidence in the existing ledger.
            with files.locked(origin) as folder:
                path = folder / '.continuations'
                flight = read(path) if path.exists() else None
                if not isinstance(flight, dict):
                    flight = dict(state='idle', uncertain=flight)
                history = flight.setdefault('history', [])
                history.append(dict(execution=(lease or {}).get('uncertain') or lease,
                                    reconciliation=dict(stopped=True, evidence=request['summary']),
                                    reconciled_at=plans.timestamp()))
                files.save(path, flight)
            if lease and lease.get('uncertain'):
                lease.pop('uncertain')
                save(origin, '.execution', lease)
            else:
                save(origin, '.execution', None)
            return dict(summary=request['summary'])
        if op == 'cleanup-status':
            # Reuse the handoff's authoritative safety checks without claiming,
            # releasing or changing ownership, approval or notification state.
            if lease:
                return dict(eligible=False)
            for path in Path(origin + '.actions').glob('*.json'):
                action = files.read_action(path)
                if action['origin'] != origin:
                    raise ValueError('Action origin association changed')
                if action['status'] == 'open':
                    return dict(eligible=False)
            if not state or state['phase'] in ('cancelled', 'recovered'):
                # Ordinary unused Planners need no synthetic handoff. Retain
                # inherited work and submitted manual conversations conservatively.
                import work_recovery
                allowed = scopes(api, origin, gate_actions=False)
                if not allowed:
                    return dict(eligible=False)
                for scope in allowed:
                    recovery = work_recovery.read(api, Path(scope['origin'] + '.actions'))
                    if recovery.get('manual'):
                        return dict(eligible=False)
                    if any((w.get('report') or {}).get('state') == 'running' or
                           any(n['delivery'] != 'delivered' for n in w.get('notifications', []))
                           for _, w in workers(api, scope)):
                        return dict(eligible=False)
                try:
                    fingerprint(api, allowed)
                except ValueError as error:
                    return dict(eligible=False, reason=str(error))
                if any(work_recovery.read(api, Path(scope['origin'] + '.actions')).get('latest_user') or
                       any(Path(scope['origin'] + '.workers').glob('*.json')) or
                       questions(api, scope) or coordinator_tasks(api, scope)
                       for scope in allowed):
                    # Use the same explicit ownership and completion evidence as
                    # continuation, without its scheduling or recovery writes.
                    parts = [work_continuation.snapshot(api, scope['origin'], scope['workers'],
                             scope.get('coordinator_plans'), None if scope['origin'] == origin
                             else scope.get('questions', [])) for scope in allowed]
                    statuses = [entry for part in parts for entry in part['status']]
                    recovery = work_recovery.read(api, Path(origin + '.actions'))
                    if (not recovery.get('latest_user') or not statuses or
                            not any(s.get('worker') or s.get('plan') for s in statuses) or
                            any(s['state'] != 'done' for s in statuses) or
                            any(part['items'] or part['missing'] or part['actions'] or part['closure_pending']
                                for part in parts)):
                        return dict(eligible=False)
                return dict(eligible=True)
            if state['phase'] != 'active':
                return dict(eligible=False)
            parent = predecessor(state['successor'])
            if not parent or parent['origin'] != origin or parent['id'] != state['id']:
                raise ValueError('Retired Planner successor identity changed')
            scope = dict(origin=origin, workers=None)
            inherited = next(s for s in state['scopes'] if s['origin'] == origin)
            # Requests/bindings created after activation were never transferred.
            if (any(b['id'] not in inherited['workers'] for b, w in workers(api, scope) if not w.get('finalized')) or
                    any(q['id'] not in inherited['questions'] for q in questions(api, scope)) or
                    any(t['id'] not in inherited['coordinator_plans'] for t in coordinator_tasks(api, scope))):
                return dict(eligible=False)
            try:
                fingerprint(api, [scope])
            except ValueError as error:
                return dict(eligible=False, reason=str(error))
            return dict(eligible=True)
        if op == 'status':
            allowed = scopes(api, origin)
            # Inherited user waits require original conversation recovery, not reply retargeting.
            blocked = any(open_actions(api, s) for s in allowed if s['origin'] != origin)
            return dict(allowed=bool(allowed) and not blocked, scopes=allowed, transition=state,
                        predecessor=predecessor(origin), execution=lease, task_binding=task_binding(origin))
        if op == 'route':
            visited = set()
            while True:
                if origin in visited:
                    raise ValueError('Cyclic successor route')
                visited.add(origin)
                incoming = predecessor(origin)
                parent = record(incoming['origin']) if incoming else None
                if parent and parent['id'] == incoming['id'] and parent['phase'] in ('cancelled', 'recovered'):
                    origin = notifications.origin(api, incoming['origin'])
                elif state and state['phase'] == 'active':
                    origin = notifications.origin(api, state['successor'])
                else:
                    break
                state = record(origin)
            return dict(origin=origin, identity=api.read(Path(origin)))
        if op == 'begin':
            incoming = predecessor(origin)
            if incoming and not incoming.get('rearmed'):
                raise ValueError('Successor requires fresh below-threshold usage before another handoff')
            if lease:
                raise ValueError('Source still has an execution lease')
            if state:
                raise ValueError('Existing handoff attempt requires explicit recovery; not retried')
            scope_list = scopes(api, origin)
            if not scope_list:
                raise ValueError('Conversation is not the active recipient')
            identity = api.read(Path(origin))
            binding = task_binding(origin)
            if not binding or binding['workspace'] != identity['workspace']:
                raise ValueError('Bind an explicitly authorized shared note to this exact origin before handoff')
            task, path = binding['task'], binding['path']
            manifest = []
            for scope in scope_list:
                assigned = [(b, w) for b, w in workers(api, scope) if not w.get('finalized')]
                manifest.append(dict(origin=scope['origin'], workers=[b['id'] for b, _ in assigned],
                                     questions=[q['id'] for q in questions(api, scope)],
                                     plans={b['id']: plans.worker_plan_ids(w) for b, w in assigned},
                                     repos={b['id']: b['repo'] for b, _ in assigned},
                                     coordinator_plans={t['id']: t.get('repo') for t in coordinator_tasks(api, scope)}))
            state = dict(id=uuid.uuid4().hex, phase='preparing', origin=origin, workspace=identity['workspace'],
                         task=task, path=path, scopes=manifest, input_revision=request.get('input_revision'), fingerprint=fingerprint(api, scope_list))
            _, state['before'] = note(state)
            save(origin, '.handoff', state)
            return state
        if not state or request.get('id') != state['id']:
            raise ValueError('Handoff transition identity changed')
        if op == 'saved':
            if state['phase'] != 'preparing':
                raise ValueError('Handoff is not preparing')
            data, digest = note(state)
            if digest == state['before'] or ('OCP handoff: ' + state['id']).encode() not in data:
                raise ValueError('Missing fresh handoff note and nonce')
            # The note writer fsyncs its file; independently acknowledge both
            # file and directory before persisting the saved transition.
            with Path(state['path']).open('rb') as stream:
                os.fsync(stream.fileno())
            directory = os.open(str(Path(state['path']).parent), os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
            state['digest'] = digest
            check_note(state)
            state['phase'] = 'saved'
        elif op == 'stage':
            if state['phase'] != 'saved':
                raise ValueError('Handoff note is not acknowledged')
            check_note(state)
            successor = notifications.origin(api, request['successor'])
            old, new = api.read(Path(origin)), api.read(Path(successor))
            if Path(successor).parent != Path(origin).parent:
                raise ValueError('Successor must share the routing lock directory')
            if successor == origin or old['session'] == new['session'] or any(old[k] != new[k] for k in ('workspace', 'adapter')):
                raise ValueError('Successor identity must be distinct in the same workspace and adapter')
            if record(successor) or predecessor(successor) or task_binding(successor):
                raise ValueError('Successor already has a handoff or shared-note binding')
            state['successor'], state['phase'] = successor, 'staged'
            # A partial pointer fails closed. Source remains frozen if the second write fails.
            save(successor, '.predecessor', dict(origin=origin, id=state['id']))
        elif op == 'acknowledge':
            if state['phase'] != 'staged' or request.get('successor') != state['successor'] or request.get('digest') != state['digest']:
                raise ValueError('Takeover acknowledgement identity/digest mismatch')
            check_note(state)
            summary = request.get('summary', '').strip()
            if not summary or summary.startswith('REPLACE'):
                raise ValueError('Takeover requires checked goal, discrepancies and next action')
            if request.get('scopes') != state['scopes']:
                raise ValueError('Takeover assignment manifest mismatch')
            state['acknowledgement'] = dict(successor=state['successor'], digest=state['digest'], summary=summary)
            state['phase'] = 'acknowledged'
        elif op == 'activate':
            if state['phase'] != 'acknowledged':
                raise ValueError('Successful takeover acknowledgement is required')
            if lease or read_execution(state['successor']):
                raise ValueError('Source or successor is still executing')
            check_note(state)
            # Compare the full original set too: workers registered during preparation cannot disappear.
            scope_list = [dict(origin=origin, workers=None)] + state['scopes'][1:]
            if fingerprint(api, scope_list) != state['fingerprint']:
                raise ValueError('Worker reports or assignments changed during handoff; reconcile in source')
            state['phase'] = 'active'
        elif op == 'cancel':
            if state['phase'] in ('active', 'recovered'):
                raise ValueError('Active successor requires explicit recovery after stopping execution')
            state['phase'], state['error'] = 'cancelled', request.get('error', 'Cancelled')
        elif op == 'recover':
            if state['phase'] != 'active' or request.get('successor_stopped') is not True:
                raise ValueError('Recovery requires active transition and explicit stopped-successor attestation')
            if not request.get('summary', '').strip():
                raise ValueError('Record reconciliation of successor, notifications and Git before recovery')
            child = record(state['successor'])
            if child and child['phase'] not in ('cancelled', 'recovered'):
                raise ValueError('Recover the downstream successor first')
            if lease or read_execution(state['successor']):
                raise ValueError('Release reconciled execution leases before recovery')
            check_continuation(origin)
            check_continuation(state['successor'])
            state['phase'], state['recovery'] = 'recovered', request['summary']
        else:
            raise ValueError('Unknown handoff operation')
        save(origin, '.handoff', state)
        return state
