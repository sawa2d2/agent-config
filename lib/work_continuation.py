"""Read only assigned work; claim each actionable revision at most once."""
import hashlib
import json
from pathlib import Path

import cockpit_actions
import plan_completion as plans
import worker_notifications as notifications


def snapshot(api, name):
    actions = []
    for path in sorted(Path(name + '.actions').glob('*.json')):
        item = api.read(path)
        if item['origin'] != name:
            raise ValueError('Action origin association changed')
        if item['status'] == 'open':
            actions.append(item)
    waiting = {a.get('worker') for a in actions if a.get('worker')}
    items, missing = [], []
    for ref in sorted(Path(name + '.workers').glob('*.json')):
        binding = api.read(ref)
        worker = api.read(Path(binding['repo']) / '.codex-tasks' / (binding['id'] + '.json'))
        identity = worker['id']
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
    for item in items:
        item['revision'] = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
    return dict(items=items, missing=missing)


def command(api, action, request):
    name = notifications.origin(api, request['origin'])
    # Serialize competing editor instances and retain attempts across restarts.
    # An attempt is not delivery, review, authorization, or completion.
    with cockpit_actions.locked(name) as folder:
        path = folder / '.continuations'
        attempted = api.read(path) if path.exists() else []
        result = snapshot(api, name)
        if action == 'continue-check':
            expected = request.get('revisions', [])
            return any(i['revision'] in expected for i in result['items'])
        result['items'] = [i for i in result['items'] if i['revision'] not in attempted]
        if action == 'continue-claim':
            expected = request.get('revisions', [])
            current = [i['revision'] for i in result['items']]
            if not expected or current != expected:
                return False
            cockpit_actions.save(path, attempted + current)
            return True
        return result
