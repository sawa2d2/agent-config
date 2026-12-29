"""Agreed observable requirements for one OCP branch Worker."""
from contextlib import contextmanager
import json
from pathlib import Path
import uuid

from delegate_registry import read, replace, repository, writing


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def create(source, previous=None):
    items = read(Path(source))
    if not isinstance(items, dict) or not items:
        raise ValueError('Supply requirements keyed by unique ID')
    for key, item in items.items():
        if (not nonempty(key) or not isinstance(item, dict)
                or not all(nonempty(item.get(k)) for k in ('requirement', 'expected'))):
            raise ValueError('Each ID needs a requirement and expected observable behavior')
    if previous:
        if items.keys() & previous['requirements'].keys():
            raise ValueError('Add only new requirement IDs')
        items = {**previous['requirements'], **items}
    return dict(revision=uuid.uuid4().hex, requirements=items)


def instructions(path):
    return (f'Read the current agreed spec at {path} before work and before completion. '
            'Compare actual checks with every expected observation. Repair and recheck missing or failing items '
            'within authority. Route ambiguity or integration to the Planner. For completed only, replace the '
            '--checks example with JSON {"revision":"CURRENT_SPEC_REVISION","results":{"ID":{"status":"pass",'
            '"evidence":"actual command and observed result"}}} for every ID. Re-evaluate all IDs on revision.')


def check(worker, report):
    if not worker.get('spec') or report['state'] != 'completed':
        return
    spec = read(Path(worker['spec']))
    checks = json.loads(report['checks'])
    if not isinstance(checks, dict) or checks.get('revision') != spec['revision']:
        raise ValueError('Stale spec revision; reread the current spec and verify all requirements')
    results = checks.get('results')
    if not isinstance(results, dict) or results.keys() != spec['requirements'].keys():
        raise ValueError('Report results for exactly the current requirement IDs')
    for key, item in results.items():
        if not isinstance(item, dict) or item.get('status') != 'pass' or not nonempty(item.get('evidence')):
            raise ValueError(f'Repair and verify {key} before completion')


def revision_suffix(worker):
    return ' ' + instructions(worker['spec']) if worker.get('spec') else ''


@contextmanager
def revision(worker, additions):
    if not worker.get('spec'):
        if additions:
            raise ValueError('Worker has no agreed spec')
        yield ''
        return
    # Serialize against reports from before the scoped paste until publication.
    with writing(*repository(worker['worktree'])) as folder:
        ledger = folder / (worker['id'] + '.json')
        current = read(ledger)
        if current != worker:
            raise ValueError('Worker changed before revision; inspect current status')
        path = ledger.with_suffix('.spec')
        if str(path) != current['spec']:
            raise ValueError('Unexpected Worker spec path')
        spec = read(path)
        if additions:
            spec = create(additions, spec)
        else:
            spec['revision'] = uuid.uuid4().hex
        yield revision_suffix(worker)
        replace(path, spec)
        current["report"] = None
        worker["report"] = None
        current.pop('coordinator_progress', None)
        replace(ledger, current)
