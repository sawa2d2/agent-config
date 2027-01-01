"""Read-only Planner ledger cleanup candidates for the exact cockpit workspace.

Evidence comes from existing origin, action, worker and plan-task records. Any
unfinished work, unresolved action, unreadable evidence or ownership conflict
defers the Planner. Marking done reuses the locked Lua ledger path.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from delegate_registry import valid_key
import subprocess
import tempfile
import types

from agent_cockpit import workspace as cockpit_workspace
import cockpit_actions
import plan_completion as plans
import plan_progress
import work_continuation
import worker_execution
import worker_notifications as notifications

LIVE_UNKNOWN = ('Live cockpit tab, current request and editor-local queue are not observable from disk; '
                'run :CockpitPlannerCleanup in the owning editor to check them and clean up.')
API = types.SimpleNamespace(read=cockpit_actions.read)


def origins_directory():
    state = Path(os.environ.get('XDG_STATE_HOME', str(Path.home() / '.local/state')))
    return state / 'nvim/agent-config/cockpit/origins'


def origin_path(identity):
    key = json.dumps([identity['workspace'], identity['adapter'], identity['session']], ensure_ascii=False, separators=(',', ':'))
    return origins_directory() / (hashlib.sha256(key.encode()).hexdigest() + '.json')


def read_ledger(workspace):
    path = workspace / 'planner-ledger.json'
    value = cockpit_actions.read(path)
    if (not isinstance(value, dict) or value.get('workspace') != str(workspace)
            or not isinstance(value.get('planners'), list)):
        raise ValueError(f'Invalid Planner ledger: {path}')
    seen = set()
    for item in value['planners']:
        if (not isinstance(item, dict) or not isinstance(item.get('adapter'), str)
                or not isinstance(item.get('session'), str) or not item['session']
                or item.get('state') not in ('active', 'done')):
            raise ValueError(f'Invalid Planner ledger entry: {path}')
        key = (item['adapter'], item['session'])
        if key in seen:
            raise ValueError(f'Duplicate Planner ledger entry: {path}')
        seen.add(key)
    return path, value


def task_finished(task):
    progress = work_continuation.checked_progress(task)
    return bool(task.get('completed') or task.get('merged') or progress.get('state') == 'withdrawn'
                or plan_progress.answered(task))


def load_tasks():
    """Every task record is potential ownership evidence; unreadable ones are reported."""
    tasks, errors = [], []
    folder = plans.state(create=False)
    for path in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        try:
            task = cockpit_actions.read(path)
            if not isinstance(task, dict) or task.get('id', path.stem) != path.stem:
                raise ValueError('task identity differs from record filename')
            tasks.append(dict(task, id=path.stem))
        except (ValueError, OSError) as error:
            errors.append(f'{path}: {error}')
    return tasks, errors


def associated_worker(origin, ref):
    binding = cockpit_actions.read(ref)
    if binding.get('id') != ref.stem or not binding.get('repo'):
        raise ValueError('worker reference identity changed')
    worker = cockpit_actions.read(Path(binding['repo']) / '.codex-tasks' / (ref.stem + '.json'))
    if worker.get('id') != ref.stem or worker.get('ocp_origin') != origin:
        raise ValueError('worker origin association conflicts with this Planner')
    return worker, binding['repo']


def worker_state(origin, ref):
    worker, repo = associated_worker(origin, ref)
    report = (worker.get('report') or {}).get('state', 'unreported')
    if worker.get('finalized'):
        return True, 'finalized ' + str(worker['finalized'].get('commit'))
    if worker_execution.transferred(worker):
        return False, 'execution transferred to worker; not finalized'
    if notifications.pending_reviews(worker):
        return False, f'report {report} awaits coordinator review'
    progress = worker.get('coordinator_progress')
    if progress and notifications.coordinator_progress(progress)['state'] == 'done':
        return True, 'coordinator progress done: ' + progress['next']
    successor = work_continuation.superseded_launch(API, worker, repo, origin, None)
    if successor:
        return True, 'failed launch superseded by completed worker ' + successor
    return False, f'report {report}; not finalized'


def historical_merge(action, path, origin):
    worker_id = action.get('worker')
    if (action.get('category') != 'merge' or action['status'] != 'open'
            or action.get('delivery') not in (None, 'sent') or action.get('origin') != origin
            or action['id'] != path.stem or not isinstance(worker_id, str)
            or not valid_key(worker_id)):
        return False
    ref = Path(origin + '.workers') / (worker_id + '.json')
    worker, repo = associated_worker(origin, ref)
    if not cockpit_actions.open_for_worker(action, worker):
        return False
    receipt = worker.get('finalized')
    if not receipt or receipt.get('kind') != 'git-squash':
        return False
    if 'reply' in action:
        reply = action['reply']
        if reply['target'] != origin:
            return False
        cockpit_actions.validate_approval_reply('merge', reply, worker)
    # merge-tree can write objects even during verification. Keep them out of the audited repo.
    objects = plans.git('rev-parse', '--path-format=absolute', '--git-path', 'objects', cwd=repo).stdout.strip()
    with tempfile.TemporaryDirectory() as scratch:
        info = Path(scratch) / 'info'
        info.mkdir()
        (info / 'alternates').write_text(objects + '\n')
        plans.verify_worker_receipt(receipt, cwd=repo, object_env=dict(os.environ, GIT_OBJECT_DIRECTORY=scratch))
    return True


def inspect(identity, tasks, task_errors):
    origin = str(origin_path(identity))
    evidence, deferred = [], []
    row = dict(adapter=identity['adapter'], session=identity['session'], origin=origin,
               evidence=evidence, deferred=deferred, unknown=[LIVE_UNKNOWN])
    try:
        if cockpit_actions.read(Path(origin)) != identity:
            raise ValueError('origin identity differs from ledger entry')
        display = Path(origin + '.display')
        if display.exists():
            row['name'] = cockpit_actions.read(display).get('name')
    except (ValueError, OSError, AttributeError) as error:
        deferred.append(f'origin evidence unavailable: {error}')
        return row
    actions = Path(origin + '.actions')
    for path in sorted(actions.glob('*.json')):
        try:
            action = cockpit_actions.read_action(path)
            if historical_merge(action, path, origin):
                evidence.append(f"historical merge action {action['id']} for finalized worker {action['worker']}")
            elif action['status'] != 'resolved':
                deferred.append(f"unresolved {action.get('category')} action {action['id']} ({action['status']})")
        except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
            deferred.append(f'action evidence unavailable: {path}: {error}')
    for name, test in (('.execution', lambda v: v is not None),
                       ('.continuations', lambda v: v is not None and not (
                           isinstance(v, dict) and v.get('state') == 'idle' and not v.get('uncertain'))),
                       ('.questions', lambda v: any(q.get('state') != 'done' for q in v.values())),
                       ('.handoff', lambda v: v.get('phase') not in ('cancelled', 'recovered')),
                       ('.predecessor', lambda v: True)):
        path = actions / name
        try:
            if path.exists() and test(cockpit_actions.read(path)):
                reason = {'.execution': 'execution lease held (request running or not released)',
                          '.continuations': 'continuation reservation in flight or uncertain',
                          '.questions': 'unfinished selected question',
                          '.handoff': 'handoff not cancelled or recovered; ownership may have moved',
                          '.predecessor': 'inherits handoff scopes from a predecessor Planner'}[name]
                deferred.append(f'{reason}: {path}')
        except (ValueError, OSError, AttributeError, TypeError) as error:
            deferred.append(f'evidence unavailable: {path}: {error}')
    for ref in sorted(Path(origin + '.workers').glob('*.json')):
        try:
            finished, description = worker_state(origin, ref)
        except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
            deferred.append(f'worker {ref.stem} evidence unavailable or conflicting: {error}')
            continue
        (evidence if finished else deferred).append(f'worker {ref.stem}: {description}')
    for task in tasks:
        owner = task.get('continuation_origin')
        waiting = (task.get('progress') or {}).get('origin') if isinstance(task.get('progress'), dict) else None
        if origin not in (owner, waiting):
            continue
        try:
            finished = task_finished(task)
        except (ValueError, TypeError) as error:
            deferred.append(f"task {task['id']} evidence unavailable: {error}")
            continue
        if finished:
            evidence.append(f"task {task['id']}: finished")
        elif owner != origin:
            deferred.append(f"task {task['id']}: conflicting ownership (continuation owner {owner})")
        else:
            progress = task.get('progress') or {}
            deferred.append(f"task {task['id']}: {progress.get('state', 'no progress')} "
                                   f"({progress.get('actor', 'unknown')})")
    deferred.extend('plan task evidence unavailable: ' + error for error in task_errors)
    return row


def inventory():
    workspace = cockpit_workspace()
    ledger, value = read_ledger(workspace)
    tasks, task_errors = load_tasks()
    rows = []
    for item in value['planners']:
        if item['state'] != 'active':
            continue
        row = inspect(dict(workspace=str(workspace), adapter=item['adapter'], session=item['session']),
                      tasks, task_errors)
        row['comment'] = item.get('_comment')
        row['candidate'] = not row['deferred']
        rows.append(row)
    return dict(workspace=str(workspace), ledger=str(ledger),
                observed_at=datetime.now(timezone.utc).isoformat(timespec='seconds'), planners=rows)


def mark_done(adapter, session):
    """Recheck the exact selected entry, then use the locked Lua ledger update."""
    report = inventory()
    row = next((r for r in report['planners'] if r['adapter'] == adapter and r['session'] == session), None)
    if row is None:
        raise ValueError('Planner is not an active entry in this workspace ledger')
    if not row['candidate']:
        raise ValueError('Planner is deferred: ' + '; '.join(row['deferred']))
    script = ("vim.opt.runtimepath:prepend(vim.env.AGENT_CONFIG_NVIM)\n"
              "require('agent_config_planner_state').set({workspace=vim.env.PLANNER_WORKSPACE, "
              "adapter=vim.env.PLANNER_ADAPTER, session=vim.env.PLANNER_SESSION}, 'done')\n"
              "vim.cmd('qa!')\n")
    env = dict(os.environ, AGENT_CONFIG_NVIM=str(Path(__file__).resolve().parents[1] / 'deploy/nvim'),
               PLANNER_WORKSPACE=report['workspace'], PLANNER_ADAPTER=adapter, PLANNER_SESSION=session)
    result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l', '-'], input=script,
                            env=env, capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise ValueError('Planner state update failed: ' + (result.stderr or result.stdout).strip())
    return dict(row, state='done')
