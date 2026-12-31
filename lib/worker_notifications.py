"""Explicit OCP origin bindings, delivery and coordinator review in the worker ledger."""
import os
from pathlib import Path
import re
from delegate_registry import valid_key
import uuid
import worker_execution


def origin(api, name):
    path = Path(name)
    if not path.is_absolute():
        raise ValueError('OCP origin must be an absolute identity file')
    record = api.read(path)
    if not isinstance(record, dict) or any(not isinstance(record.get(k), str) or not record[k]
                                          for k in ('workspace', 'adapter', 'session')):
        raise ValueError('Invalid OCP origin identity')
    return str(path.resolve())


def register(api, name, root, task_id):
    directory = Path(name + '.workers')
    api.no_symlink(directory)
    directory.mkdir(mode=0o700, exist_ok=True)
    api.replace(directory / (task_id + '.json'), dict(repo=str(root), id=task_id))


def missing_repository(binding, worker_id):
    """Only an absent repository root makes a registration skippable during discovery."""
    if binding['id'] != worker_id or not valid_key(worker_id):
        raise ValueError('Invalid worker task binding')
    repo = Path(binding['repo'])
    if not repo.is_absolute():
        raise ValueError('Worker repository must be absolute')
    try:
        repo.lstat()
    except FileNotFoundError:
        return True
    return False


def record(data, report):
    if {k: v for k, v in (data.get('report') or {}).items() if k != 'reported_at'} != {k: v for k, v in report.items() if k != 'reported_at'}:
        data.pop('coordinator_progress', None)  # A new report requires a fresh next-step attestation.
    # Preserve the last legacy report before a follow-up overwrites it.
    if data.get('notifications'):
        data['notifications'][-1].setdefault('report', review_reports(data)[-1]['report'])
    # Repeated reports in the same state are edits, not another transition.
    if (data.get('ocp_origin') and report['state'] in ('completed', 'needs-input', 'failed')
            and (data.get('report') or {}).get('state') != report['state']):
        data.setdefault('notifications', []).append(dict(
            id=uuid.uuid4().hex, state=report['state'], summary=report['summary'],
            reported_at=report['reported_at'], delivery='pending', report=report))
    elif (data.get('notifications') and report['state'] in ('completed', 'needs-input', 'failed')
          and data['notifications'][-1]['state'] == report['state']):
        # An edited report needs review again, but never another model delivery.
        previous = review_reports(data)[-1]['report']
        if {k: v for k, v in previous.items() if k != 'reported_at'} != {
                k: v for k, v in report.items() if k != 'reported_at'}:
            data['notifications'][-1]['report'] = report


def current_report(data):
    if data.get('finalized'):
        return dict(state='finalized', summary='Verified finalization: ' + data['finalized']['commit'])
    return data.get('report')


def notification_report(data, item):
    if item.get('report') is not None:
        return item['report']
    latest = data.get('report') or {}
    if item is data['notifications'][-1] and latest.get('state') == item['state']:
        return latest
    # Legacy notifications retain only summaries; never invent historical checks.
    return {key: item[key] for key in ('state', 'summary', 'reported_at')}


def review_reports(data):
    return [dict(id=item['id'], report=notification_report(data, item), delivery=item['delivery'],
                 review=item.get('review')) for item in data.get('notifications', [])]


def pending_reviews(data):
    if data.get('finalized'):
        return []
    return [item for item in review_reports(data)
            if (item['review'] or {}).get('reported_at') != item['report']['reported_at']]


def _command(api, action, request, selected=None, inspect_worker=None):
    if not isinstance(request, dict) or not isinstance(request.get('origin'), str):
        raise ValueError('Notification request requires an origin file')
    if action not in ('poll', 'snapshot', 'progress') and (
            not valid_key(request.get('worker')) or not re.fullmatch(r'[0-9a-f]{32}', request.get('id', ''))):
        raise ValueError('Notification request requires worker and notification IDs')
    name = origin(api, request['origin'])
    results = []
    folder = Path(name + '.workers')
    if action in ('poll', 'snapshot'):
        refs = sorted(folder.glob('*.json'))
    else:
        if not valid_key(request.get('worker')):
            raise ValueError('Invalid Worker address')
        refs = [folder / (request['worker'] + '.json')]
    for ref in refs:
        binding = api.read(ref)
        if selected is not None and binding['id'] not in selected:
            continue
        if action in ('poll', 'snapshot'):
            if missing_repository(binding, ref.stem):
                continue
        elif ref.stem != request['worker']:
            continue
        path = Path(binding['repo']) / '.codex-tasks' / (binding['id'] + '.json')
        data = api.read(path)
        if data.get('ocp_origin') != name or data['id'] != binding['id'] or data['id'] != ref.stem:
            raise ValueError('Worker origin association changed')
        if action == 'snapshot':
            results.append(dict(worker=data['id'], repo=binding['repo'], report=current_report(data), finalized=data.get('finalized')))
            continue
        if action == 'poll':
            if inspect_worker:
                inspect_worker(data)
            if data.get('finalized') or worker_execution.transferred(data):
                continue
            for item in data.get('notifications', []):
                if item['delivery'] != 'delivered':
                    results.append(dict(item, worker=data['id'], repo=binding['repo'], branch=data['branch']))
            continue
        os.chdir(binding['repo'])
        with api.writing(*api.repository()) as state:
            path = state / (data['id'] + '.json')
            data = api.read(path)
            if data.get('ocp_origin') != name:
                raise ValueError('Worker assignment is historical')
            if action in ('claim', 'complete', 'fail', 'progress') and worker_execution.transferred(data):
                raise ValueError('Execution belongs to the exact Worker; Planner delivery is disabled')
            if action == 'claim' and data.get('finalized'):
                raise ValueError('Worker finalized; notification is historical')
            if action == 'progress':
                if data.get('finalized') or data.get('plan_task') or data.get('plan_tasks'):
                    raise ValueError('Use existing plan progress or finalization for this worker')
                value = coordinator_progress(request['progress'])
                data['coordinator_progress'] = value
                api.replace(path, data)
                return value
            item = next((n for n in data.get('notifications', []) if n['id'] == request['id']), None)
            if item is None:
                raise ValueError('Unknown worker notification')
            if action == 'acknowledge-notice':
                if (data.get('finalized') or not worker_execution.transferred(data)
                        or data.get('ocp_origin') != name or item['state'] != 'completed'):
                    raise ValueError('Expected a completed Detached Worker notification at its origin')
                if not item.get('notice_acknowledged'):
                    item['notice_acknowledged'] = True
                    api.replace(path, data)
                return {}
            if action == 'review':
                if worker_execution.transferred(data):
                    raise ValueError('Planner review is disabled for transferred workers; optional independent review uses --ocp worker-review')
                reviewer = origin(api, request.get('reviewer', ''))
                summary = request.get('summary')
                if not isinstance(summary, str) or not summary.strip():
                    raise ValueError('Review requires a concrete outcome and next action')
                report = next(r['report'] for r in review_reports(data) if r['id'] == item['id'])
                if request.get('reported_at') != report['reported_at']:
                    raise ValueError('Report changed; inspect it again before recording review')
                review = dict(reviewer=reviewer, reported_at=report['reported_at'], summary=summary)
                progress = coordinator_progress(request['progress']) if 'progress' in request else None
                if progress is not None:
                    if data.get('finalized') or data.get('plan_task') or data.get('plan_tasks'):
                        raise ValueError('Use existing plan progress or finalization for this worker')
                    data['coordinator_progress'] = progress
                if item.get('review') != review or progress is not None:
                    item['report'] = report
                    item['review'] = review
                    api.replace(path, data)
                return {}
            expected = ('pending',) if action == 'claim' else ('pending', 'sending') if action == 'fail' else ('sending',)
            if item['delivery'] not in expected:
                raise ValueError('Notification is already claimed or processed: ' + item['delivery'])
            recipient = request.get('recipient', name)
            if action == 'claim':
                item['recipient'] = recipient
            elif item.get('recipient', recipient) != recipient:
                raise ValueError('Notification delivery recipient changed')
            item['delivery'] = {'claim': 'sending', 'complete': 'delivered', 'fail': 'failed'}[action]
            api.replace(path, data)
        return {}
    if action not in ('poll', 'snapshot'):
        raise ValueError('No worker associated with this origin')
    if action == 'snapshot':
        return results
    return sorted(results, key=lambda n: (n['reported_at'], n['id']))


def coordinator_progress(request):
    value = {key: request[key] for key in ('state', 'actor', 'next')}
    if value['state'] not in ('pending', 'running', 'blocked', 'done') or value['actor'] not in ('coordinator', 'worker', 'user', 'none'):
        raise ValueError('Invalid coordinator progress')
    if value['state'] in ('pending', 'running') and value['actor'] != 'coordinator':
        raise ValueError('Actionable progress requires coordinator')
    if (value['state'] == 'done') != (value['actor'] == 'none'):
        raise ValueError('Done progress requires no next actor')
    if not isinstance(value['next'], str) or not value['next'].strip() or any(c in value['next'] for c in '\r\n\0'):
        raise ValueError('Describe the next work or block reason on one line')
    return value


def command(api, action, request, inspect_worker=None):
    import orchestrator_handoff as handoff
    import delegate_registry
    request = delegate_registry.resolve_request(request)
    name = origin(api, request['origin'])
    recipient = origin(api, request.get('recipient', name))
    if action == 'acknowledge-notice':
        if recipient != name:
            raise ValueError('Only the originating Planner can acknowledge a completion notice')
        return _command(api, action, request)
    with handoff.locked(recipient):
        scopes = handoff.scopes(api, recipient, gate_actions=action not in ('complete', 'fail'))
        if action in ('poll', 'snapshot'):
            results = []
            for scope in scopes:
                for item in _command(api, action, dict(request, origin=scope['origin']), scope['workers'], inspect_worker):
                    results.append(dict(item, origin=scope['origin']))
            return results
        scope = next((s for s in scopes if s['origin'] == name and
                      (s['workers'] is None or request.get('worker') in s['workers'])), None)
        if scope is None:
            raise ValueError('Conversation is not the active notification recipient')
        return _command(api, action, request, scope['workers'])
