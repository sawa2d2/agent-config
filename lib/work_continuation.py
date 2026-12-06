"""Read explicit assigned work and serialize in-flight continuation requests."""
import hashlib
import json
import time
from pathlib import Path

import cockpit_actions
import plan_completion as plans
import worker_notifications as notifications


def snapshot(api, name, selected=None, selected_plans=None):
    actions = []
    for path in sorted(Path(name + '.actions').glob('*.json')):
        item = api.read(path)
        if item['origin'] != name:
            raise ValueError('Action origin association changed')
        if item['status'] == 'open':
            actions.append(item)
    waiting = {a.get('worker') for a in actions if a.get('worker')}
    items, missing = [], []
    assigned = set()
    for ref in sorted(Path(name + '.workers').glob('*.json')):
        binding = api.read(ref)
        if selected is not None and binding['id'] not in selected:
            continue
        worker = api.read(Path(binding['repo']) / '.codex-tasks' / (binding['id'] + '.json'))
        identity = worker['id']
        assigned.update(plans.worker_plan_ids(worker))
        if identity != binding['id'] or worker.get('ocp_origin') != name:
            raise ValueError('Worker origin association changed')
        if (worker.get('finalized') or identity in waiting or
                (worker.get('report') or {}).get('state') == 'running'):
            continue
        tasks = []
        for task_id in plans.worker_plan_ids(worker):
            task = api.read(plans.record(task_id, create=False))
            if task.get('branch') != 'refs/heads/' + worker['branch'] or not task.get('binding'):
                raise ValueError('Plan worker binding changed')
            if not task.get('completed') and task_id not in plans.binding_ids(api.read(Path(task['binding']))):
                raise ValueError('Plan branch binding changed')
            tasks.append(task)
        def waiting_task(task):
            progress = task.get('progress') or {}
            return (task.get('completed') or task.get('merged') or
                    task.get('continuation_origin', name) != name or
                    progress.get('actor') == 'user' or progress.get('state') == 'blocked')
        if tasks and all(waiting_task(task) for task in tasks):
            continue
        if not tasks and any(not a.get('worker') for a in actions):
            missing.append(identity + ': open action has no task/worker association')
            continue
        reviews = notifications.pending_reviews(worker)
        # Existing event delivery owns pending reports. Uncertain delivery must
        # never be retried by a different automatic message.
        if any(n['delivery'] != 'delivered' for n in reviews):
            continue
        if reviews:
            items.append(dict(worker=identity, repo=binding['repo'], reviews=[
                dict(id=n['id'], reported_at=n['report']['reported_at']) for n in reviews]))
            continue
        if (worker.get('report') or {}).get('state') not in ('completed', 'failed'):
            continue
        if not tasks:
            missing.append(identity + ': no explicit plan progress binding')
        for task in tasks:
            task_id = task['id']
            if waiting_task(task):
                continue
            progress = task.get('progress')
            if not progress:
                missing.append(task_id + ': no explicit progress state')
                continue
            if progress['actor'] == 'coordinator' and progress['state'] in ('pending', 'running'):
                items.append(dict(worker=identity, repo=binding['repo'], plan=task_id, progress=progress,
                                  updated=(task.get('progress_history') or [None])[-1]))
    # Coordinator-only work has no worker registry entry. Only the explicit
    # progress attestation establishes its owner and authorized next step.
    for path in sorted(plans.state(create=False).glob('*.json')):
        task = api.read(path)
        if selected_plans is not None and task['id'] not in selected_plans:
            continue
        progress = task.get('progress') or {}
        if (task.get('continuation_origin') != name or task['id'] in assigned or
                task.get('merged') or task.get('completed') or
                progress.get('authorized') is not True or
                progress.get('actor') != 'coordinator' or
                progress.get('state') not in ('pending', 'running')):
            continue
        if task.get('binding'):
            if task['id'] not in plans.binding_ids(api.read(Path(task['binding']))):
                raise ValueError('Plan branch binding changed')
            # A branch binding alone is not a worker assignment. Check the
            # authoritative original-root ledger, including other origins,
            # without adopting or executing any of their work.
            first = plans.git('worktree', 'list', '--porcelain', '-z', cwd=task['repo']).stdout.split('\0')[0]
            if not first.startswith('worktree '):
                raise ValueError('Original repository root unavailable')
            ledger = Path(first[len('worktree '):]) / '.codex-tasks'
            if any(task['id'] in plans.worker_plan_ids(api.read(ref)) for ref in ledger.glob('*.json')):
                continue
        items.append(dict(plan=task['id'], progress=progress,
                          updated=(task.get('progress_history') or [None])[-1]))
    for item in items:
        item['revision'] = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
    return dict(items=items, missing=missing)


def command(api, action, request):
    name = notifications.origin(api, request['origin'])
    import orchestrator_handoff as handoff
    with handoff.locked(name):
        return recipient_command(api, action, request, name, handoff)


def recipient_command(api, action, request, name, handoff):
    # Queued reservations expire safely: a stale editor must successfully start
    # its exact token before submitting. Sending/uncertain requests never expire.
    with cockpit_actions.locked(name) as folder:
        path = folder / '.continuations'
        flight = api.read(path) if path.exists() else None
        # The old revision list cannot prove whether a send happened. Do not
        # silently reinterpret it as a safely abandoned queued reservation.
        if isinstance(flight, list):
            return dict(items=[], missing=['Legacy continuation attempts require inspection']) if action == 'continue' else False
        now = time.time()
        if flight and flight['state'] == 'queued' and flight['expires'] <= now:
            flight = None
        token = request.get('token')
        owns = bool(flight and token and flight['token'] == token)
        if action == 'continue-release':
            if owns:
                cockpit_actions.save(path, None)
            return owns
        result = dict(items=[], missing=[])
        for scope in handoff.scopes(api, name):
            part = snapshot(api, scope['origin'], scope['workers'], scope.get('coordinator_plans'))
            result['items'].extend(dict(item, origin=scope['origin']) for item in part['items'])
            result['missing'].extend(part['missing'])
        expected = request.get('revisions', [])
        valid = bool(owns and expected == flight['revisions'] and
                     any(i['revision'] in expected for i in result['items']))
        if action == 'continue-check':
            return owns and flight['state'] == 'queued' and valid
        if action == 'continue-start':
            if not owns or flight['state'] != 'queued' or not valid:
                return False
            flight['state'] = 'sending'
            cockpit_actions.save(path, flight)
            return True
        if action == 'continue-claim':
            current = [i['revision'] for i in result['items']]
            if flight or not token or not expected or current != expected:
                return False
            cockpit_actions.save(path, dict(token=token, state='queued', revisions=current, expires=now + 120))
            return True
        if flight:
            result['items'] = []
            if flight['state'] == 'sending':
                result['missing'].append('Continuation delivery is in flight or uncertain; inspect the owning conversation')
        return result
