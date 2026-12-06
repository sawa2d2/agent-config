"""Read-only wall-time observations from existing task and worker records."""
from datetime import datetime
import json
from pathlib import Path
import re
import runpy

import cockpit_actions
import plan_completion as plans


def seconds(start, end):
    def epoch(value):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
        return parsed.timestamp() if parsed.tzinfo else None

    first, last = epoch(start), epoch(end)
    return round(last - first, 3) if first is not None and last is not None and last >= first else None


def worker_timing(worker):
    report = worker.get('report') or {}
    return dict(id=worker['id'], state=report.get('state'), created_at=worker.get('created_at'),
                reported_at=report.get('reported_at'),
                launch_to_report_wall_seconds=seconds(worker.get('created_at'), report.get('reported_at')))


def report(task_id, as_of=None):
    data = json.loads(plans.record(task_id, create=False).read_text())
    now = as_of or plans.timestamp()
    history = data.get('progress_history') or (
        [dict(at=None, progress=data['progress'])] if data.get('progress') else [])
    intervals, actions = [], {}
    for index, entry in enumerate(history):
        value = entry['progress']
        # Completion has no authoritative completion timestamp. Never extend a
        # finalized task's last state up to the time this report is requested.
        end = history[index + 1]['at'] if index + 1 < len(history) else (
            None if data.get('completed') or data.get('merged') else now)
        intervals.append(dict(start=entry['at'], end=end, state=value['state'], actor=value['actor'],
                              summary=value['summary'], wall_seconds=seconds(entry['at'], end)))
        for identity in value.get('actions', []):
            origin = value['origin']
            key = (origin, identity)
            if key in actions:
                continue
            path = Path(origin + '.actions') / (identity + '.json')
            try:
                action = cockpit_actions.read(path)
            except FileNotFoundError:
                actions[key] = dict(id=identity, origin=origin, available=False)
                continue
            if action['id'] != identity or action['origin'] != origin:
                raise ValueError('Action origin association changed')
            actions[key] = dict(id=identity, origin=origin, available=True, status=action['status'],
                                created_at=action.get('created_at'),
                                open_age_wall_seconds=seconds(action.get('created_at'), now)
                                if action['status'] == 'open' else None)
    workers = []
    if data.get('repo'):
        git_args = ['--git-dir', str(Path(data['binding']).parent)] if data.get('binding') else []
        listing = plans.git(*git_args, 'worktree', 'list', '--porcelain', '-z',
                            cwd=None if git_args else data['repo']).stdout
        primary = Path(listing.split('\0')[0].removeprefix('worktree '))
        for path in sorted((primary / '.codex-tasks').glob('*.json')):
            worker = cockpit_actions.read(path)
            if task_id in plans.worker_plan_ids(worker):
                workers.append(worker_timing(worker))
    return dict(id=task_id, as_of=now, completed=bool(data.get('completed')),
                note='Wall time only, not active work. State intervals reflect recorded progress, '
                     'not process activity. Null means unknown; history before the first timestamp '
                     'is unknown. Open action age is since creation, not cumulative waiting. '
                     'Workers use their latest explicit report, not necessarily completion.',
                active_work_seconds=None, progress_intervals=intervals,
                actions=list(actions.values()), workers=workers)


def report_worker(worker_id):
    if not re.fullmatch('[0-9a-f]{32}', worker_id):
        raise ValueError('Invalid worker ID')
    delegate = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'bin/codex-delegate'))
    primary, _, _ = delegate['repository']()
    worker = delegate['read'](primary / '.codex-tasks' / (worker_id + '.json'))
    return dict(note='Launch to latest explicit report is wall time, not active work or necessarily '
                'completion. Null means unknown.', active_work_seconds=None, worker=worker_timing(worker))
