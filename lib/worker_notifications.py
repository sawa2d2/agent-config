"""Explicit OCP origin bindings and delivery state in the existing worker ledger."""
import os
from pathlib import Path
import re
import uuid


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


def record(data, report):
    # Repeated reports in the same state are edits, not another transition.
    if (data.get('ocp_origin') and report['state'] in ('completed', 'needs-input', 'failed')
            and (data.get('report') or {}).get('state') != report['state']):
        data.setdefault('notifications', []).append(dict(
            id=uuid.uuid4().hex, state=report['state'], summary=report['summary'],
            reported_at=report['reported_at'], delivery='pending'))


def current_report(data):
    if data.get('finalized'):
        return dict(state='finalized', summary='Verified finalization: ' + data['finalized']['commit'])
    return data.get('report')


def command(api, action, request):
    if not isinstance(request, dict) or not isinstance(request.get('origin'), str):
        raise ValueError('Notification request requires an origin file')
    if action not in ('poll', 'snapshot') and any(not re.fullmatch(r'[0-9a-f]{32}', request.get(k, '')) for k in ('worker', 'id')):
        raise ValueError('Notification request requires worker and notification IDs')
    name = origin(api, request['origin'])
    results = []
    for ref in sorted(Path(name + '.workers').glob('*.json')):
        binding = api.read(ref)
        path = Path(binding['repo']) / '.codex-tasks' / (binding['id'] + '.json')
        data = api.read(path)
        if data.get('ocp_origin') != name or data['id'] != binding['id']:
            raise ValueError('Worker origin association changed')
        if action == 'snapshot':
            results.append(dict(worker=data['id'], repo=binding['repo'], report=current_report(data), finalized=data.get('finalized')))
            continue
        if action == 'poll':
            if data.get('finalized'):
                continue
            for item in data.get('notifications', []):
                if item['delivery'] != 'delivered':
                    results.append(dict(item, worker=data['id'], repo=binding['repo']))
            continue
        if data['id'] != request['worker']:
            continue
        os.chdir(binding['repo'])
        with api.writing(*api.repository()) as state:
            path = state / (data['id'] + '.json')
            data = api.read(path)
            if action == 'claim' and data.get('finalized'):
                raise ValueError('Worker finalized; notification is historical')
            item = next((n for n in data.get('notifications', []) if n['id'] == request['id']), None)
            if item is None:
                raise ValueError('Unknown worker notification')
            expected = ('pending',) if action == 'claim' else ('pending', 'sending') if action == 'fail' else ('sending',)
            if item['delivery'] not in expected:
                raise ValueError('Notification is already claimed or processed: ' + item['delivery'])
            item['delivery'] = {'claim': 'sending', 'complete': 'delivered', 'fail': 'failed'}[action]
            api.replace(path, data)
        return {}
    if action not in ('poll', 'snapshot'):
        raise ValueError('No worker associated with this origin')
    if action == 'snapshot':
        return results
    return sorted(results, key=lambda n: (n['reported_at'], n['id']))
