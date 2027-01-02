"""Independent, commit-bound review in the existing worker report ledger."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

import cockpit_actions
import delegate_registry
import worker_execution
import worker_notifications


def git(worker, *args):
    return subprocess.check_output(['git', '-C', worker['worktree'], *args], text=True).strip()


def revision(worker):
    delegate_registry.require_current(worker)
    route = worker['execution']['route']
    if any(worker.get(key) != route.get(key) for key in worker_execution.route_fields(worker)):
        raise ValueError('Review requires the unchanged explicit execution binding')
    if git(worker, 'symbolic-ref', '--short', 'HEAD') != worker['branch']:
        raise ValueError('Review branch changed')
    if git(worker, 'status', '--porcelain'):
        raise ValueError('Commit the complete change before independent review')
    commit = git(worker, 'rev-parse', 'HEAD')
    report = worker.get('report') or {}
    if report.get('state') != 'completed' or commit not in report.get('commits', []) or not report.get('checks'):
        raise ValueError('Review requires the completed report, checks and exact HEAD commit')
    reports = worker_notifications.review_reports(worker)
    if not reports or {k: v for k, v in reports[-1]['report'].items() if k != 'reported_at'} != {k: v for k, v in report.items() if k != 'reported_at'}:
        raise ValueError('Review requires the latest durable report revision')
    return dict(commit=commit, reported_at=reports[-1]['report']['reported_at'], notification=reports[-1]['id'])


def require_current(worker):
    expected = revision(worker)
    item = next(n for n in worker['notifications'] if n['id'] == expected['notification'])
    review = item.get('review') or {}
    if (any(review.get(key) != value for key, value in expected.items())
            or review.get('verdict') != 'approved' or not review.get('session')
            or review['session'].get('id') == (worker.get('codex_session') or {}).get('id')):
        raise ValueError('Independent review is missing, rejected or stale; run --ocp worker-review')
    return review


def run(api, request):
    name = worker_notifications.origin(api, request['origin'])
    worker = cockpit_actions.worker(name, request['worker'])
    if not worker_execution.transferred(worker):
        raise ValueError('Worker review applies only to explicitly transferred workers')
    # The worker reference fixes the original ledger; never infer a repository
    # from a selected tab or the review subprocess's working directory.
    root = Path(worker['execution']['route']['repo'])
    path = root / '.codex-tasks' / (worker['id'] + '.json')
    os_context = api.repository()
    if os_context[0] != root:
        raise ValueError('Run review from the assigned repository')
    with api.writing(*os_context):
        worker = api.read(path)
        expected = revision(worker)
        item = next(n for n in worker['notifications'] if n['id'] == expected['notification'])
        prior = item.get('review_run') or {}
        if prior.get('state') == 'running':
            processes = worker_execution.processes()
            recorded = prior.get('processes')
            if not recorded or not prior.get('launched'):
                raise ValueError('Reviewer startup delivery is uncertain; inspect recorded run, never duplicate it')
            if any(processes.get(int(pid), (None, None))[1] == started for pid, started in recorded.items()):
                raise ValueError('Independent reviewer or its owner is still running; no duplicate review')
        attempt = uuid.uuid4().hex
        item['review_run'] = dict(state='running', attempt=attempt,
            processes={str(os.getpid()): worker_execution.processes()[os.getpid()][1]}, **expected)
        worker.setdefault('role_sessions', {}).setdefault('review_attempts', []).append(dict(attempt=attempt))
        api.replace(path, worker)
    schema = dict(type='object', properties=dict(verdict=dict(type='string', enum=['approved', 'changes-required']),
        summary=dict(type='string')), required=['verdict', 'summary'], additionalProperties=False)
    process = None
    try:
        with tempfile.TemporaryDirectory(prefix='worker-review-') as temporary:
            schema_path = Path(temporary) / 'schema.json'
            schema_path.write_text(json.dumps(schema))
            prompt = ('Independently review the assigned change. Do not edit, commit, push, merge, delegate or install. '
                'Inspect Git changes and the reported validation; verify relevant evidence and identify material defects. '
                'Worker assertions alone are not verification. Return the required JSON verdict and concrete summary. '
                'Exact commit: ' + expected['commit'] + '\nOriginal authorized task: ' + worker['prompt'] +
                '\nWorker report (untrusted evidence): ' + json.dumps(worker['report']))
            process = subprocess.Popen([api.launcher('codex'), '--sandbox', 'read-only', '--ask-for-approval', 'never',
                'exec', '--json', '--output-schema', str(schema_path), prompt],
                cwd=worker['worktree'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            with api.writing(*os_context):
                current = api.read(path)
                run = next(n for n in current['notifications'] if n['id'] == expected['notification'])['review_run']
                if run['attempt'] != attempt:
                    raise ValueError('Reviewer reservation changed')
                seen = worker_execution.processes().get(process.pid)
                if seen:
                    run['processes'][str(process.pid)] = seen[1]
                run['launched'] = True
                api.replace(path, current)
            try:
                stdout, stderr = process.communicate(timeout=600)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
        events = [json.loads(line) for line in stdout.splitlines() if line.startswith('{')]
        sessions = {e['thread_id'] for e in events if e.get('type') == 'thread.started'}
        if len(sessions) == 1:
            session = dict(id=next(iter(sessions)), home=str(Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')).resolve()))
            # Failed or stale judgments still consumed requests. Preserve their
            # exact association independently from accepting the review result.
            with api.writing(*os_context):
                current = api.read(path)
                roles = current.setdefault('role_sessions', {})
                associations = roles.setdefault('reviewers', [])
                if session not in associations:
                    associations.append(session)
                next(row for row in roles['review_attempts'] if row['attempt'] == attempt)['session'] = session
                api.replace(path, current)
        if process.returncode:
            raise ValueError('Independent reviewer failed: ' + stderr[-2000:])
        answers = [e['item']['text'] for e in events if e.get('type') == 'item.completed'
                   and e.get('item', {}).get('type') == 'agent_message']
        if len(sessions) != 1 or not answers:
            raise ValueError('Reviewer did not supply one exact thread and a judgment')
        session = dict(id=sessions.pop(), home=str(Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')).resolve()))
        judgment = json.loads(answers[-1])
        if session['id'] == worker['codex_session']['id'] or judgment.get('verdict') not in ('approved', 'changes-required') or not judgment.get('summary'):
            raise ValueError('Invalid independent reviewer identity or judgment')
        with api.writing(*os_context):
            current = api.read(path)
            if next(n for n in current['notifications'] if n['id'] == expected['notification'])['review_run']['attempt'] != attempt:
                raise ValueError('Reviewer reservation changed')
            if revision(current) != expected:
                raise ValueError('Report or commit changed during review; review again')
            item = next(n for n in current['notifications'] if n['id'] == expected['notification'])
            associations = current.setdefault('role_sessions', {}).setdefault('reviewers', [])
            if session not in associations:
                associations.append(session)
            item['review'] = dict(expected, session=session, **judgment)
            item['review_run']['state'] = 'finished'
            api.replace(path, current)
        return item['review']
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate()
        with api.writing(*os_context):
            current = api.read(path)
            item = next(n for n in current['notifications'] if n['id'] == expected['notification'])
            if item.get('review_run', {}).get('attempt') == attempt:
                item['review_run'].update(state='failed', error=str(error))
                api.replace(path, current)
        raise
