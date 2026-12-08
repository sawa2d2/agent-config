"""Explicit role accounting using aistats' existing Codex response records."""
from pathlib import Path

from ai_stats import codex
import cockpit_actions
import plan_completion as plans


def usage(api, request):
    worker = cockpit_actions.worker(request['origin'], request['worker'])
    bindings = worker.get('role_sessions', {})
    reviewers = [n['review']['session'] for n in worker.get('notifications', [])
                 if n.get('review', {}).get('session')]
    sessions = dict(planner=[bindings.get('planner')], worker=[bindings.get('worker')], reviewer=reviewers + bindings.get('reviewers', []))
    cache, roles = {}, {}
    for role, values in sessions.items():
        unique = {(s['home'], s['id']) for s in values if s}
        rows = []
        for home, identity in unique:
            if home not in cache:
                cache[home] = {row['id']: row for row in codex.read_sessions(home)}
            rows.append(cache[home].get(identity))
        roles[role] = dict(sessions=[dict(home=h, id=i) for h, i in sorted(unique)],
            requests=codex.total(row['requests'] if row else None for row in rows) if unique else None,
            weighted=codex.total(row['weighted'] if row else None for row in rows) if unique else None)
    unknown_attempts = sum(not row.get('session') for row in bindings.get('review_attempts', []))
    if unknown_attempts:
        roles['reviewer'].update(requests=None, weighted=None, unknown_attempts=unknown_attempts)
    archived = False
    receipt = worker.get('finalized')
    if receipt:
        plans.verify_worker_receipt(receipt, cwd=worker.get('execution', {}).get('route', {}).get('repo') or
                                   cockpit_actions.read(Path(request['origin'] + '.workers') / (worker['id'] + '.json'))['repo'])
        ids = plans.worker_plan_ids(worker)
        if ids:
            archived = all(api.read(plans.record(identity, create=False)).get('completed') is True for identity in ids)
        else:
            done = plans.done_path()
            archived = done.exists() and any(line.endswith(' <!-- agent-worker:' + worker['id'] + ' -->')
                                             for line in done.read_text().splitlines())
    # A Planner session can contain several delegations. Session totals remain
    # visible, but never charge the whole shared session to each task.
    refs = list(Path(request['origin'] + '.workers').glob('*.json'))
    shared = len(refs) > 1
    completed = bool(receipt and archived)
    requests = None if shared else codex.total(role['requests'] for role in roles.values())
    weighted = None if shared else codex.total(role['weighted'] for role in roles.values())
    return dict(worker=worker['id'], plans=plans.worker_plan_ids(worker), roles=roles,
        mode=(worker.get('orchestration') or {}).get('mode', 'detached' if worker.get('execution_policy') == 'worker' else 'legacy'),
        policy=worker.get('orchestration'), completion_unit='delegation group with verified receipt and archive',
        completed_groups=int(completed),
        per_completed_group=dict(requests=requests if completed else None, weighted=weighted if completed else None),
        completed=bool(receipt and archived), attribution=('unknown: shared Planner session' if shared else
            'unknown: missing role records' if any(r['requests'] is None for r in roles.values()) else 'explicit sessions'),
        requests=requests, weighted=weighted)
