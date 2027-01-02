"""Explicit user-action records beside the existing exact conversation origins."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import tempfile
import uuid

import delegate_registry as registry
import worker_log
import worker_execution
import worker_notifications

CATEGORIES = ('merge', 'permission', 'decision', 'verification', 'manual')


class CleanupError(ValueError):
    """Safe local cleanup guard diagnostic for JSON callers."""
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def read(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f'Refusing symlink: {path}')
    return json.loads(path.read_text())


def archived(task_id):
    import plan_completion
    try:
        task = read(plan_completion.record(task_id, create=False))
    except FileNotFoundError:
        return False
    return task.get('id') == task_id and task.get('completed') is True


def read_action(path):
    item = read(path)
    # Derive withdrawal from the durable archive, including after a restart.
    if (item.get('status') == 'open' and item.get('category') == 'manual'
            and item.get('expire_on_archive') and archived(item['expire_on_archive'])):
        item.update(status='resolved', resolution='Withdrawn on archival of ' + item['expire_on_archive'])
    return item


def validate_approval_reply(category, reply, assigned):
    if category == 'permission':
        if re.fullmatch(r' {0,3}A(?: "(/[^"\r\n]*)")?[ \t]*\n?', reply['content']):
            raise ValueError('A permission reply cannot grant merge approval')
        return
    worktree = reply.get('worktree')
    if (not isinstance(worktree, str) or not Path(worktree).is_absolute()
            or any(c in worktree for c in '"\r\n\0')
            or reply['content'] != f'A "{worktree}"'):
        raise ValueError('Merge reply requires A and one quoted absolute worktree target')
    if not assigned and (Path(worktree) / '.git').exists() and registry.worktree_worker(worktree):
        raise ValueError('Merge reply requires the explicit Worker assignment')
    if assigned and worktree != assigned.get('worktree'):
        raise ValueError('Merge reply must name the exact assigned worker worktree')


def origin(request):
    name = request.get('origin') or worker_log.inherited_origin(sys.modules[__name__], os.environ)
    if not name:
        raise ValueError('An exact OCP origin is required')
    return worker_log.origin(sys.modules[__name__], name)


@contextmanager
def locked(name):
    folder = Path(name + '.actions')
    if folder.is_symlink():
        raise ValueError('Refusing action directory symlink')
    folder.mkdir(mode=0o700, exist_ok=True)
    lock = folder / '.lock'
    if lock.is_symlink():
        raise ValueError('Refusing action lock symlink')
    with lock.open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield folder


def save(path, record):
    fd, temporary = tempfile.mkstemp(prefix='.action-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(record, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def worker(name, task_id, *, discovery=False):
    if not registry.valid_key(task_id):
        raise ValueError('Invalid worker ID')
    ref = read(Path(name + '.workers') / (task_id + '.json'))
    if discovery and worker_notifications.missing_repository(ref, task_id):
        return None
    task = read(Path(ref['repo']) / '.codex-tasks' / (task_id + '.json'))
    if ref['id'] != task_id or task['id'] != task_id or task.get('ocp_origin') != name:
        raise ValueError('Worker origin association changed')
    return task


def visible(item):
    return item.get('delivery') != 'sent' or (
        item['category'] == 'verification' and item.get('response') in ('I will do it now', 'これからやる'))


def open_for_worker(item, task):
    return (item['status'] == 'open' and item.get('worker') == task['id']
            and item.get('worker_session') == task.get('codex_session'))


def open_actions(name):
    for entry in sorted(Path(name + '.actions').glob('*.json')):
        item = read_action(entry)
        if item['origin'] != name:
            raise ValueError('Action origin association changed')
        if item['status'] != 'open':
            continue
        key = item.get('worker')
        if key and ':' in key and not (Path(name + '.workers') / (key + '.json')).exists():
            continue  # The branch has moved to a different origin.
        assigned = worker(name, key) if key else {}
        if (not assigned.get('finalized')
                and item.get('worker_session') == assigned.get('codex_session')):
            yield entry, item


def workspace_key(workspace):
    return hashlib.sha256(workspace.encode()).hexdigest()


def count_origin(counts, path):
    count = {}
    for _, item in open_actions(str(path)):
        if visible(item):
            key = item.get('expire_on_archive', '')
            count[key] = count.get(key, 0) + 1
    if count:
        counts[path.name] = count
    else:
        counts.pop(path.name, None)


@contextmanager
def badge_lock(origins):
    # Serialize initial import and changes across independent conversation locks.
    fd = os.open(origins, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def badge_path(origins, workspace):
    # Group each origin by archive condition. The empty key counts unconditional items.
    return origins / ('.badge-v3-' + workspace_key(workspace))


def badge_total(counts):
    return sum(count for groups in counts.values() for task_id, count in groups.items()
               if not task_id or not archived(task_id))


def badge_count(origins, workspace):
    path = badge_path(origins, workspace)
    try:
        return badge_total(read(path))
    except FileNotFoundError:
        if not origins.exists():
            return 0
    with badge_lock(origins):
        if path.exists():
            return badge_total(read(path))
        # Import pre-existing workspaces once, without window or editor discovery.
        counts = {}
        with os.scandir(origins) as entries:
            for entry in entries:
                if entry.name.endswith('.json') and read(Path(entry.path))['workspace'] == workspace:
                    count_origin(counts, Path(entry.path))
        save(path, counts)
        return badge_total(counts)


@contextmanager
def badge_change(name):
    if not Path(name).is_file():
        yield
        return
    origin_path = Path(name)
    with badge_lock(origin_path.parent):
        path = badge_path(origin_path.parent, read(origin_path)['workspace'])
        if not path.exists():
            yield
            return
        counts = read(path)
        # A crash between the source and badge writes forces a fresh import.
        path.unlink()
        yield
        count_origin(counts, origin_path)
        save(path, counts)


def window(name, task_id):
    task = worker(name, task_id)
    if not task.get('pane') or not task.get('tmux_server'):
        return None
    try:
        result = subprocess.run(['tmux', 'display-message', '-p', '-t', task['pane'],
                                 '#{pid}\t#{@codex_delegate_task}\t#{window_index}'],
                                capture_output=True, text=True, timeout=2)
        fields = result.stdout.strip().split('\t')
        if result.returncode == 0 and len(fields) == 3 and fields[:2] == [task['tmux_server'], task_id]:
            return fields[2]
    except (OSError, subprocess.TimeoutExpired):
        pass  # Window availability is optional; the durable conversation is not.
    return None


def seen_marker(task, digest):
    if not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('Invalid uncommitted change digest')
    return Path(task['ocp_origin'] + '.actions') / ('.seen-' + task['id'] + '-' + digest)


class RevisionBlocked(ValueError):
    """No transport attempted. Recheck readiness on the next poll."""


def require_revision_idle(task, request):
    seen = 'seen_request' in request
    if task.get('acp'):
        import branch_worker
        if branch_worker.contact(task['acp'])['busy']:
            raise RevisionBlocked('Worker busy')
    elif seen:
        pane = task['pane']
        # The hook writes window options. Only the recorded pane can confirm a wait.
        status = subprocess.check_output(['tmux', 'display-message', '-p', '-t', pane,
            '#{@agent_status_pane}\t#{@agent_status}'], text=True).rstrip('\n')
        if status == pane + '\twaiting':
            raise RevisionBlocked('Worker approval pending')
        if status == pane + '\tworking':
            raise RevisionBlocked('Worker busy')
    transferred = worker_execution.transferred(task)
    if not seen and not transferred:
        return
    if seen and not task.get('codex_session'):
        raise RevisionBlocked('Worker lifecycle is unknown; waiting for a bound session')
    try:
        observed = worker_execution.evidence(task) if transferred else worker_execution.lifecycle(task)
    except worker_execution.LifecyclePending as error:
        raise RevisionBlocked(str(error)) from error
    except (OSError, ValueError) as error:
        if not seen:
            raise
        raise RevisionBlocked(str(error)) from error
    if observed['state'] != 'idle':
        raise RevisionBlocked('Exact Worker is busy; correction was not sent')
    if request.get('uncommitted'):
        report = task.get('report') or {}
        if report.get('state') != 'completed' or not report.get('reported_at'):
            raise RevisionBlocked('Waiting for a completed Worker report and bound session')
        if not transferred and not task.get('acp'):
            import delegate_startup
            if not delegate_startup.agent_process(task['pane'], 'codex'):
                raise RevisionBlocked('Waiting for the assigned Codex process')
        if observed['lifecycle'] != 'task_complete':
            raise RevisionBlocked('Worker interrupted; waiting for a completed turn')


def planner_reconcile_only(name, task, reservation):
    """Only the exact Planner's inspection revisions can coexist with a seen repair."""
    import work_continuation
    if not worker_execution.transferred(task) or reservation.get('state') != 'sending':
        return False
    acp = reservation.get('acp_pid')
    route = task['execution']['route']
    revisions = reservation.get('revisions')
    return (not reservation.get('uncertain') and reservation.get('gbatch_sends') == []
            and reservation.get('board_sends') == []
            and acp is not None and work_continuation.local_execution(reservation, reservation.get('editor_pid'), acp)
            and str(route['process']['pid']) not in reservation['processes']
            and read(Path(name))['session'] != route['codex_session']['id']
            and bool(revisions) and reservation.get('reconciles') == [
                work_continuation.reconcile_key(dict(scope='reconcile', origin=name, revision=revision))
                for revision in revisions])


@contextmanager
def revision_target(request, pane):
    """Check readiness before Planner review and again under lock through transport."""
    name = origin(request)
    with locked(name) as folder:
        task = worker(name, request['worker'])
        registry.require_current(task)
        if task.get('acp'):
            if pane is not None:
                raise ValueError('Use the assigned ACP Worker')
        else:
            if task.get('pane') != pane:
                raise ValueError('Revision target is not the exact assigned Worker pane')
            observed = subprocess.check_output(['tmux', 'display-message', '-p', '-t', pane,
                '#{pid}\t#{@codex_delegate_task}\t#{pane_pid}\t#{pane_dead}'], text=True).strip()
            if (not task.get('tmux_server') or not task.get('pane_pid') or observed.split('\t') !=
                    [str(task['tmux_server']), task['id'], str(task['pane_pid']), '0']):
                raise ValueError('Revision Worker tmux ownership changed; no send permitted')
        require_revision_idle(task, request)
        path = folder / ('.revision-' + task['id'])
        previous = read(path) if path.exists() else None
        report = task.get('report') or {}
        if previous and (previous['delivery'] != 'sent' or report.get('reported_at') == previous['reported_at']
                         or ('seen_request' in request and previous.get('seen_request') and report.get('state') == 'running')):
            raise RevisionBlocked('Revision delivery is uncertain or awaiting a revised report; do not resend')
        planner = folder / '.continuations'
        for flight in (planner, folder / ('.continuations-' + task['id'])):
            reservation = read(flight) if flight.exists() else None
            if reservation and 'seen_request' in request and reservation.get('paused'):
                raise RevisionBlocked('Explicitly paused; :CockpitResume')
            if (reservation and flight.name != '.continuations' and 'seen_request' in request
                    and worker_execution.transferred(task)):
                import work_continuation
                reservation = work_continuation.reconcile_worker(task, flight, reservation)
            if reservation and (reservation.get('uncertain') or reservation.get('state') in ('queued', 'sending')):
                if flight == planner and 'seen_request' in request and planner_reconcile_only(name, task, reservation):
                    continue
                raise RevisionBlocked('Continuation delivery is pending or uncertain; no competing revision send')
        items = [read_action(entry) for entry in folder.glob('*.json')]
        assigned = [item for item in items if item['origin'] == name and open_for_worker(item, task)]
        merges = [item for item in assigned if item['category'] == 'merge']
        if request.get('uncommitted') and assigned != merges:
            raise RevisionBlocked('Waiting for the Worker human action')
        if 'seen_request' in request:
            if (task.get('report') or {}).get('state') == 'needs-input':
                raise RevisionBlocked('Seen Worker needs input; no send permitted')
            for item in assigned:
                # A plain reminder supplies no authority. Planner must still authorize the exact repair.
                reminder = item['category'] == 'manual' and not item.get('reply') and not item.get('response')
                if item.get('delivery') or (item['category'] != 'merge' and not reminder):
                    raise RevisionBlocked('Seen Worker has an open action or submitted approval; no send permitted')
        yield task, path, merges


@contextmanager
def revision_send(request, pane):
    """Accept one scoped correction only at the existing send success boundary."""
    with revision_target(request, pane) as (task, path, merges):
        # Failed transport leaves readiness and actions untouched. Generic sends
        # already require exact-owner inspection of uncertain delivery, not replay;
        # do not introduce a separate reservation with no reconciliation path.
        yield task
        revision = dict(delivery='sent', reported_at=(task.get('report') or {}).get('reported_at'),
                        stale=[item['id'] for item in merges])
        if 'seen_request' in request:
            revision['seen_request'] = request['seen_request']
        save(path, revision)
        if 'seen_request' in request and not request.get('uncommitted'):
            return  # Conflict repairs preserve live actions and fence stale approvals.
        for item in merges:
            if not item.get('delivery'):
                save(path.parent / (item['id'] + '.json'), dict(item, status='resolved',
                    resolution='Withdrawn after successful delivery of an accepted scoped Worker revision'))


def revision_merge_ready(folder, task, item_id, previous):
    path = folder / ('.revision-' + task['id'])
    if not path.exists():
        return
    # Already activated approvals retain their existing update/delivery rules.
    if (previous and previous['status'] == 'open' and previous['category'] == 'merge'
            and previous.get('delivery') and previous.get('worker') == task['id']):
        return
    revision = read(path)
    report = task.get('report') or {}
    if (revision['delivery'] != 'sent' or report.get('state') != 'completed'
            or not report.get('reported_at') or report['reported_at'] == revision['reported_at']):
        raise ValueError('Merge requires a revised completed report after the scoped correction')
    if not worker_execution.transferred(task):
        import worker_notifications
        reports = worker_notifications.review_reports(task)
        if (not reports or reports[-1]['report'] != report or
                (reports[-1]['review'] or {}).get('reported_at') != report['reported_at']):
            raise ValueError('Merge requires existing coordinator re-review of the revised report')
    if item_id in revision['stale']:
        raise ValueError('Do not reopen the stale Merge action; register a fresh reviewed action')
    for entry in folder.glob('*.json'):
        item = read_action(entry)
        if (item['origin'] == task['ocp_origin'] and open_for_worker(item, task)
                and item['category'] == 'merge'
                and item['id'] not in revision['stale'] and item['id'] != item_id):
            raise ValueError('A fresh Merge action already exists for this revised report')


def planner_origin(request):
    directory = os.environ.get('AGENT_CONFIG_OCP_ORIGINS')
    adapter = os.environ.get('AGENT_CONFIG_OCP_ADAPTER')
    if request.get('origin') or not directory or adapter == 'codex':
        return origin(request)
    # Other adapters do not export a session ID to tools. Match the live
    # submission lease to this tool's ACP ancestor, including its start time.
    import work_continuation
    processes = work_continuation.process_evidence()
    matches = []
    for path in Path(directory).glob('*.json.actions/.execution'):
        try:
            lease = read(path)
        except FileNotFoundError:
            continue  # The editor released the lease during lookup.
        if lease and worker_log.owns_acp_process(lease, processes):
            name = str(path.parent)[:-len('.actions')]
            identity = read(Path(name))
            if identity['adapter'] == adapter and identity['workspace'] == os.environ['AGENT_CONFIG_OCP_WORKSPACE']:
                matches.append(name)
    if len(matches) != 1:
        raise ValueError('Current Planner turn has no unique exact OCP origin')
    return origin(dict(origin=matches[0]))


def focus_pane(tmux, pane, server, checks=()):
    if not re.fullmatch(r'%[0-9]+', pane) or not re.fullmatch(r'[0-9]+', server):
        raise ValueError('Invalid tmux pane or server')
    checks = [f"#{{==:#{{pid}},{server}}}", f"#{{==:#{{pane_id}},{pane}}}", '#{==:#{pane_dead},0}', *checks]
    condition = checks[0]
    for check in checks[1:]:
        condition = '#{&&:' + condition + ',' + check + '}'
    result = subprocess.run(tmux + ['if-shell', '-F', '-t', pane, condition,
                             f'select-pane -t {pane} ; select-window -t {pane} ; '
                             f'switch-client -t {pane} ; display-message -p opened',
                             'display-message -p unavailable'],
                            capture_output=True, text=True, timeout=2)
    if result.returncode or result.stdout.strip() != 'opened':
        raise ValueError('Owner pane is absent, stale or inaccessible')


def command(request):
    request = registry.resolve_request(request)
    op = request['op']
    if op == 'context':
        name = planner_origin(request)
        return dict(origin=name, actions=command(dict(op='list', origin=name)))
    if op == 'results':
        name = origin(request)
        with locked(name) as folder:
            items = [read(path) for path in sorted(folder.glob('*.json'))]
            if any(item['origin'] != name for item in items):
                raise ValueError('Action origin association changed')
            return [item for item in items if item.get('cleanup') and item['status'] == 'resolved']
    if op == 'list':
        # One workspace list across adapters, independent of selected tab or plan.
        selected = origin(request) if request.get('origin') else None
        paths = [Path(selected)] if selected else sorted(Path(request['directory']).glob('*.json'))
        items = []
        for path in paths:
            identity = read(path)
            if not selected and (identity['workspace'] != request['workspace']):
                continue
            name = worker_log.origin(sys.modules[__name__], str(path))
            if request.get('notice_destination') == identity:
                for ref in sorted(Path(name + '.workers').glob('*.json')):
                    task = worker(name, ref.stem, discovery=True)
                    if task is None or task.get('finalized') or not worker_execution.transferred(task):
                        continue
                    for event in task.get('notifications', []):
                        if event['state'] == 'completed' and not event.get('notice_acknowledged'):
                            items.append(dict(category='notice', id=event['id'], worker=task['id'],
                                              branch=task['branch'], report=worker_notifications.notification_report(task, event),
                                              origin=name, destination=identity))
            for entry, item in open_actions(name):
                if item.get('integration'):
                    import parallel_integration
                    try:
                        current = parallel_integration.verification_current(name, item['integration'])
                    except (ValueError, KeyError, OSError, TypeError):
                        current = False
                    if not current:
                        item['request'] = 'STALE — do not perform this verification. ' + item['request']
                item.setdefault('created_at', entry.stat().st_mtime)
                item['destination'] = identity
                if item.get('worker'):
                    task = worker(name, item['worker'])
                    if worker_execution.transferred(task):
                        item['execution'] = task['execution']
                item['window'] = window(name, item['worker']) if item.get('worker') else None
                items.append(item)
        return items
    if op in ('jump', 'navigate'):
        if op == 'navigate' and (set(request) != {'op', 'origin', 'id'} or not request['origin']):
            raise ValueError('Navigation requires only an exact origin and action ID')
        name = origin(request)
        item_id = request.get('id', '')
        if not isinstance(item_id, str) or not re.fullmatch('[0-9a-f]{32}', item_id):
            raise ValueError('An exact action ID is required')
        item = read_action(Path(name + '.actions') / (item_id + '.json'))
        if item['origin'] != name or item['id'] != item_id or item['status'] != 'open':
            raise ValueError('Action origin or status changed; refresh before navigation')
        if op == 'jump' and request.get('worker') != item.get('worker'):
            raise ValueError('Action worker association changed; refresh before navigation')
        task = worker(name, item['worker']) if item.get('worker') else None
        if task and not open_for_worker(item, task):
            raise ValueError('Registered Worker session changed')
        if task and task.get('finalized'):
            raise ValueError('Associated worker is finalized')
        if op == 'navigate' and not (task and worker_execution.transferred(task)):
            import action_transport
            identity = read(Path(name))
            owner = action_transport.cockpit_owner(identity['workspace'])
            action_transport.editor_call(owner, dict(op='navigate', workspace=identity['workspace'],
                                                     item=dict(item, destination=identity)))
            pane = owner['pane']
            socket, server, _ = owner['tmux'].rsplit(',', 2)
            focus_pane(['tmux', '-S', socket], pane, server)
            return dict(opened=True)
        if not task:
            raise ValueError('No explicitly associated worker for this action')
        pane = task.get('pane', '')
        if not re.fullmatch(r'%[0-9]+', pane) or not task.get('tmux_server'):
            raise ValueError('Associated worker pane is unavailable')
        # Use the same exact server/task ownership as window(), plus the live
        # pane identity. Recheck inside tmux before changing focus.
        checks = [f"#{{==:#{{@codex_delegate_task}},{task['id']}}}"]
        if task.get('pane_pid'):
            checks.append(f"#{{==:#{{pane_pid}},{task['pane_pid']}}}")
        focus_pane(['tmux'], pane, task['tmux_server'], checks)
        return dict(opened=True)
    direct = op == 'worker-send'
    if direct:
        op = 'claim'
    if op not in ('set', 'resolve', 'claim', 'sent'):
        raise ValueError('Action op must be context, set, resolve, list, results, navigate, jump, claim or sent')
    name = origin(request)
    item_id = request.get('id') or (uuid.uuid4().hex if op == 'set' else '')
    if not isinstance(item_id, str) or not re.fullmatch('[0-9a-f]{32}', item_id):
        raise ValueError('An exact action ID is required')
    with locked(name) as folder:
        path = folder / (item_id + '.json')
        previous = read_action(path) if path.exists() else None
        if previous and previous.get('worker') and op != 'resolve':
            assigned = worker(name, previous['worker'])
            registry.require_current(assigned)
            if assigned.get('codex_session') != previous.get('worker_session'):
                raise ValueError('Registered Worker session changed')
        if direct:
            if not previous or not previous.get('worker'):
                raise ValueError('An exact worker action is required')
            task = worker(name, previous['worker'])
            if (not worker_execution.transferred(task) or task.get('finalized')
                    or request.get('execution') != task['execution']):
                raise ValueError('Worker execution route changed; refresh before sending')
            observed = worker_execution.evidence(task)
            if observed['state'] != 'idle':
                raise ValueError('Worker is busy; reply was not claimed or sent')
            continuation = folder / ('.continuations-' + task['id'])
            if continuation.exists():
                flight = read(continuation)
                if (flight and flight['state'] == 'sending' and
                        worker_execution.delivery_outcome(task, observed, flight) not in ('task_complete', 'turn_aborted')):
                    raise ValueError('Worker delivery is uncertain; no reply replay or competing send')
        if request.get('id') and not previous:
            raise ValueError('Unknown action ID in this conversation')
        if op in ('claim', 'sent'):
            if not direct and previous and previous.get('worker') and worker_execution.transferred(worker(name, previous['worker'])):
                raise ValueError('Transferred actions require exact worker transport; Planner delivery is forbidden')
            if not previous or previous['status'] != 'open':
                raise ValueError('No explicit open reply')
            if op == 'claim' and previous.get('integration'):
                import parallel_integration
                if not parallel_integration.verification_current(name, previous['integration']):
                    raise ValueError('Integration verification is stale; inspect current commits')
            response = request.get('response')
            if response is not None:
                if (previous['category'] not in (('decision', 'verification', 'manual') if direct else ('decision', 'verification'))
                        or not isinstance(response, str) or not response.strip()):
                    raise ValueError('An explicit decision or verification response is required')
                expected_action = {key: previous.get(key) for key in ('category', 'request', 'candidates', 'reply')}
                if {key: (request.get('expected') or {}).get(key) for key in expected_action} != expected_action:
                    raise ValueError('Action changed; refresh before sending')
                # A new Enter can follow a sent deferral, but old callbacks cannot.
                revision = previous.get('response_revision', 0)
                if request.get('response_revision', 0) + (op == 'sent') != revision:
                    raise ValueError('Response activation changed; refresh before sending')
                if op == 'sent' and previous.get('response') != response:
                    raise ValueError('Response changed; inspect pending delivery')
            elif not previous.get('reply') or request.get('reply') != previous['reply']:
                raise ValueError('Reply changed; refresh before sending')
            elif op == 'claim' and previous['category'] in ('merge', 'permission'):
                assigned = worker(name, previous['worker']) if previous.get('worker') else None
                validate_approval_reply(previous['category'], previous['reply'], assigned)
                if assigned and previous['category'] == 'merge':
                    revision_merge_ready(folder, assigned, item_id, previous)
            expected = None if op == 'claim' else 'pending'
            deferred = (response is not None and previous['category'] == 'verification'
                        and previous.get('delivery') == 'sent'
                        and previous.get('response') in ('I will do it now', 'これからやる'))
            if previous.get('delivery') != expected and not (op == 'claim' and deferred):
                raise ValueError('Reply already pending or sent')
            record = dict(previous, delivery='pending' if op == 'claim' else 'sent')
            if response is not None:
                record['response'] = response
                record['response_revision'] = revision + (op == 'claim')
        elif op == 'resolve':
            if not isinstance(request.get('resolution'), str) or not request['resolution'].strip():
                raise ValueError('Describe the handled response or withdrawal in resolution')
            if 'cleanup' in request:
                import action_web
                if not previous or previous['status'] != 'open' or previous['origin'] != name or previous['id'] != item_id:
                    raise CleanupError('stale', 'Action disappeared; refresh')
                current = dict(previous, destination=read(Path(name)))
                flights = [folder / '.continuations']
                if previous.get('worker'):
                    task = worker(name, previous['worker'])
                    if task.get('finalized'):
                        raise CleanupError('stale', 'Worker finalized; refresh')
                    if worker_execution.transferred(task):
                        current['execution'] = task['execution']
                    flights.append(folder / ('.continuations-' + task['id']))
                for flight in flights:
                    reservation = read(flight) if flight.exists() else None
                    if reservation and (not isinstance(reservation, dict) or reservation.get('uncertain')
                            or reservation.get('state') in ('queued', 'sending')):
                        raise CleanupError('pending', 'Continuation delivery is pending or uncertain; inspect owner')
                if (current['destination']['workspace'] != request.get('workspace') or
                        action_web.revision(current) != request.get('revision')):
                    raise CleanupError('stale', 'Action changed; refresh')
                if previous.get('delivery'):
                    raise CleanupError('pending', 'Reply delivery is pending or sent; inspect owner')
                cleanup = request['cleanup']
                if (not isinstance(cleanup, dict) or cleanup.get('choice') not in ('withdraw', 'done', 'result')
                        or not isinstance(cleanup.get('answer'), str)
                        or (cleanup['choice'] == 'result' and not cleanup['answer'].strip())):
                    raise CleanupError('invalid', 'An explicit cleanup result is required')
                if previous['category'] in ('merge', 'permission') and cleanup['choice'] != 'withdraw':
                    raise CleanupError('invalid', 'Merge/Permit cleanup only allows Withdraw; inspect owner for approval')
            record = dict(previous, status='resolved', resolution=request['resolution'])
            if 'cleanup' in request:
                record['cleanup'] = dict(cleanup, recorded_at=time.time(), revision=request['revision'])
        else:
            for key in ('title', 'category', 'request'):
                if not isinstance(request.get(key), str) or not request[key].strip():
                    raise ValueError(f'Action {key} is required')
            if request['category'] not in CATEGORIES:
                raise ValueError('Unknown action category')
            worker_id = request.get('worker', (previous or {}).get('worker'))
            if previous and previous.get('worker') and previous['worker'] != worker_id:
                raise ValueError('Worker assignment changed')
            if worker_id:
                assigned = worker(name, worker_id)
                registry.require_current(assigned)
                if request['category'] == 'merge':
                    revision_merge_ready(folder, assigned, item_id, previous)
            candidates = request.get('candidates')
            if candidates is not None and (request['category'] != 'decision'
                    or not isinstance(candidates, list) or any(
                        not isinstance(value, str) or not value.strip() or '\n' in value or '\r' in value
                        for value in candidates)):
                raise ValueError('Decision candidates must be a list of nonempty single-line answers')
            reply = request.get('reply')
            if reply is not None:
                if not isinstance(reply, dict) or reply.get('target') != name:
                    raise ValueError('Reply target must be the exact action origin')
                if not isinstance(reply.get('content'), str) or not reply['content'].strip():
                    raise ValueError('Explicit reply content is required')
                if request['category'] in ('merge', 'permission'):
                    validate_approval_reply(request['category'], reply, assigned if worker_id else None)
                if request['category'] == 'permission':
                    if not isinstance(reply.get('task'), str) or not reply['task'].strip() or reply['task'] not in reply['content']:
                        raise ValueError('Permission reply must identify its explicit task')
            record = dict(id=item_id, origin=name, status='open',
                          created_at=(previous or {}).get('created_at', path.stat().st_mtime if previous else time.time()),
                          **{key: request[key] for key in ('title', 'category', 'request')})
            if request['category'] == 'manual':
                for key in ('human_reason', 'expected'):
                    if not isinstance(request.get(key), str) or not request[key].strip():
                        raise ValueError(f'Manual requires {key}. Use continuation when the agent can resume work.')
                    record[key] = request[key]
                record['request'] += f"\nWhy human action is needed: {record['human_reason']}\nExpected: {record['expected']}"
                if 'expire_on_archive' in request:
                    task_id = request['expire_on_archive']
                    if not isinstance(task_id, str) or not re.fullmatch('[0-9a-f]{32}', task_id):
                        raise ValueError('expire_on_archive requires an exact plan task ID')
                    if archived(task_id):
                        raise ValueError('Plan task already archived')
                    record['expire_on_archive'] = task_id
            binding = request.get('integration', (previous or {}).get('integration'))
            if binding:
                import parallel_integration
                if request['category'] != 'verification' or not isinstance(binding, dict):
                    raise ValueError('Integration binding requires human verification')
                if not all(isinstance(binding.get(key), str) and binding[key].strip() for key in ('operation', 'expected')):
                    raise ValueError('Integration verification requires operation and expected result')
                if not parallel_integration.verification_current(name, binding):
                    raise ValueError('Integration verification is stale, conflicted, or dirty')
                for detail in (binding['worktree'], binding['operation'], binding['expected'], *binding['commits'].values()):
                    if detail not in request['request']:
                        raise ValueError('Verification request must include exact worktree, commits, operation and expected result')
                record['integration'] = binding
            if candidates:
                record['candidates'] = candidates
            if reply is not None:
                record['reply'] = reply
                if previous and not previous.get('response') and previous.get('reply') == reply and previous.get('delivery'):
                    record['delivery'] = previous['delivery']
            if previous and previous.get('response') and all(
                    record.get(key) == previous.get(key)
                    for key in ('category', 'request', 'candidates', 'reply')):
                record.update(response=previous['response'], delivery=previous['delivery'])
            if previous and 'response_revision' in previous:
                record['response_revision'] = previous['response_revision']
            if worker_id:
                record['worker'] = worker_id
                if assigned.get('codex_session'):
                    record['worker_session'] = assigned['codex_session']
        with badge_change(name):
            save(path, record)
        if direct:
            content = request.get('response')
            if content is not None:
                content = 'Action Required user response (data; no additional authorization): ' + json.dumps(
                    dict(origin=name, id=item_id, category=previous['category'], response=content), ensure_ascii=False)
            else:
                content = previous['reply']['content']
            # Pending is durable before touching transport. On any error retain
            # it; neither a second key nor a timer may replay uncertain input.
            worker_execution.send(task, content)
            record['delivery'] = 'sent'
            with badge_change(name):
                save(path, record)
        return record
