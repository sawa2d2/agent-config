"""Explicit, origin-scoped integration snapshots in isolated Git clones."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import uuid

import cockpit_actions
import delegate_registry
import worker_notifications


def git(repo, *args, check=True):
    result = subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', '-c', 'rerere.enabled=false',
                             '-C', str(repo), *args], text=True, capture_output=True)
    if check and result.returncode:
        raise ValueError('git ' + args[0] + ': ' + result.stderr.strip())
    return result


def directory(name):
    path = Path(name + '.integrations')
    if path.is_symlink():
        raise ValueError('Refusing integration registry symlink')
    return path


def workers(name, ids, sessions=None):
    if (not isinstance(ids, list) or len(ids) < 2 or any(not isinstance(identity, str) for identity in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('Select at least two distinct exact workers')
    records = [cockpit_actions.worker(name, identity) for identity in ids]
    if sessions is not None and sessions != [record.get('codex_session') for record in records]:
        raise ValueError('Integration Worker session changed')
    roots = []
    for record in records:
        delegate_registry.require_current(record)
        ref = cockpit_actions.read(Path(name + '.workers') / (record['id'] + '.json'))
        repo = Path(ref['repo']).resolve()
        common = git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip()
        worktree = Path(record.get('worktree') or '')
        if not worktree.is_dir():
            raise ValueError('Worker worktree is unavailable: ' + str(worktree))
        actual = git(worktree, 'rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip()
        branch = git(worktree, 'symbolic-ref', '--quiet', '--short', 'HEAD').stdout.strip()
        if actual != common or branch != record['branch']:
            raise ValueError('Worker worktree repository or branch changed: ' + str(worktree))
        roots.append((repo, common))
    if len({common for _, common in roots}) != 1:
        raise ValueError('Workers must belong to the same repository')
    return roots[0][0], records


def heads(repo, records):
    return {record['id']: git(repo, 'rev-parse', '--verify', 'refs/heads/' + record['branch'] + '^{commit}').stdout.strip()
            for record in records}


def dirty(records):
    result = {}
    for record in records:
        status = git(record['worktree'], 'status', '--porcelain', '--untracked-files=all').stdout.strip()
        if status:
            result[record['id']] = status
    return result


def build(repo, base, commits):
    path = Path(tempfile.mkdtemp(prefix='agent-integration-'))
    clone = path / 'worktree'
    result = subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', 'clone', '--no-local', '--no-checkout',
                             '--', str(repo), str(clone)], text=True, capture_output=True)
    if result.returncode:
        raise ValueError('Integration clone failed: ' + result.stderr.strip() + '; retained ' + str(path))
    git(clone, 'checkout', '--detach', base)
    for worker, commit in commits.items():
        merged = git(clone, '-c', 'user.name=Integration Tester', '-c', 'user.email=integration@localhost',
                     'merge', '--no-ff', '--no-edit', commit, check=False)
        if merged.returncode:
            if not git(clone, 'ls-files', '-u').stdout:
                raise ValueError('Integration merge failed: ' + (merged.stdout + merged.stderr).strip() +
                                 '; retained ' + str(clone))
            return str(clone), dict(worker=worker, commit=commit, details=(merged.stdout + merged.stderr).strip())
    return str(clone), None


def command(api, action, request):
    name = worker_notifications.origin(api, request['origin'])
    with cockpit_actions.locked(name):
        folder = directory(name)
        if action == 'integration-start':
            ids = [delegate_registry.resolve_request(dict(origin=name, worker=address), pinned=False)['worker']
                   for address in request.get('workers', [])]
            repo, records = workers(name, ids)
            base = request.get('base', '')
            if not isinstance(base, str) or not re.fullmatch('[0-9a-f]{40,64}', base):
                raise ValueError('Integration requires an exact base commit')
            base = git(repo, 'rev-parse', '--verify', base + '^{commit}').stdout.strip()
            commits = heads(repo, records)
            changes = dirty(records)
            path, conflict = build(repo, base, commits)
            folder.mkdir(mode=0o700, exist_ok=True)
            identity = uuid.uuid4().hex
            value = dict(id=identity, origin=name, repo=str(repo), workers=ids, base=base,
                         sessions=[record.get('codex_session') for record in records],
                         commits=commits, worktree=path, conflict=conflict, dirty=changes)
            value['snapshot'] = git(path, 'rev-parse', 'HEAD').stdout.strip()
            cockpit_actions.save(folder / (identity + '.json'), value)
            return dict(value, stale=heads(repo, records) != commits)
        identity = request.get('id', '')
        if not isinstance(identity, str) or not re.fullmatch('[0-9a-f]{32}', identity):
            raise ValueError('Integration requires an exact ID')
        path = folder / (identity + '.json')
        value = cockpit_actions.read(path)
        if value['id'] != identity or value['origin'] != name:
            raise ValueError('Integration origin changed')
        repo, records = workers(name, value['workers'], value['sessions'])
        if str(repo) != value['repo']:
            raise ValueError('Integration repository changed')
        current = heads(repo, records)
        value['stale'] = current != value['commits']
        value['current_commits'] = current
        value['dirty'] = dirty(records)
        value['integration_dirty'] = git(value['worktree'], 'status', '--porcelain', '--untracked-files=all').stdout.strip()
        value['result_current'] = bool(value.get('result') and not value['stale']
                                       and not value['integration_dirty'] and not value['dirty'])
        if action == 'integration-refresh' and value['stale']:
            value['worktree'], value['conflict'] = build(repo, value['base'], current)
            value['snapshot'] = git(value['worktree'], 'rev-parse', 'HEAD').stdout.strip()
            value['commits'] = current
            value['current_commits'] = heads(repo, records)
            value['stale'] = value['current_commits'] != current
            value['integration_dirty'] = git(value['worktree'], 'status', '--porcelain', '--untracked-files=all').stdout.strip()
            value.pop('result', None)
            value['result_current'] = False
            cockpit_actions.save(path, value)
        if action == 'integration-result':
            result = request.get('result')
            if (not isinstance(result, str) or not result.strip() or request.get('commits') != value['commits']
                    or request.get('worktree') != value['worktree'] or value['stale']):
                raise ValueError('Result requires the exact current worktree, commits and concrete outcome')
            value['result'] = result.strip()
            value['result_current'] = not bool(value['integration_dirty'] or value['dirty'])
            if 'plan_task' in request or 'plan_task' in value:
                import plan_completion
                if not isinstance(request.get('passed'), bool) or request.get('plan_task') != value.get('plan_task', request.get('plan_task')):
                    raise ValueError('Expected the original plan task and an explicit boolean check outcome')
                value.update(plan_task=request['plan_task'], passed=request['passed'])
                plan_completion.record_integration(value['plan_task'], value)
            cockpit_actions.save(path, value)
        return value


def verification_current(name, binding):
    identity = binding.get('id', '')
    if not isinstance(identity, str) or not re.fullmatch('[0-9a-f]{32}', identity):
        raise ValueError('Verification requires an exact integration ID')
    value = cockpit_actions.read(directory(name) / (identity + '.json'))
    repo, records = workers(name, value['workers'], value['sessions'])
    return (value['origin'] == name and value['id'] == identity and value['worktree'] == binding.get('worktree')
            and value['commits'] == binding.get('commits') and heads(repo, records) == value['commits']
            and not value['conflict'] and not dirty(records)
            and not git(value['worktree'], 'status', '--porcelain', '--untracked-files=all').stdout.strip())


def pending(api, name, selected=None):
    items = []
    for path in sorted(directory(name).glob('*.json')):
        try:
            value = api.read(path)
            if value.get('origin') != name or (selected is not None and not set(value['workers']).issubset(selected)):
                continue
            if value.get('plan_task') and any(cockpit_actions.worker(name, worker).get('finalized')
                                              for worker in value['workers']):
                continue
            repo, records = workers(name, value['workers'], value['sessions'])
            current = heads(repo, records)
            changes = dirty(records)
            integration_dirty = git(value['worktree'], 'status', '--porcelain', '--untracked-files=all').stdout.strip()
            if (current == value['commits'] and value.get('result')
                    and changes == value.get('dirty') and integration_dirty == value.get('integration_dirty')):
                continue
            item = dict(integration=value['id'], repo=str(repo), commits=value['commits'], current_commits=current,
                        worktree=value['worktree'], conflict=value['conflict'], dirty=changes, integration_dirty=integration_dirty,
                        reason=('Act as the explicitly requested integration tester. '
                                'Use codex-delegate --ocp integration-refresh with this origin and integration ID '
                                'if the commits changed, then inspect the exact worktree, conflicts and dirty workers. '
                                'Run applicable checks; record the concrete result with --ocp integration-result '
                                'and its exact worktree and commits. Report conflicts and dirty worktrees. '
                                'Use Verify only for a genuine human operation: agent-task action set must include '
                                'integration={id,worktree,commits,operation,expected}, and its request must name '
                                'the exact worktree, every commit, operation and expected result. '
                                'Never push or merge the temporary integration.'))
        except (ValueError, KeyError, TypeError, OSError) as error:
            item = dict(record=str(path), scope='reconcile', reason='Inspect integration record: ' + str(error))
        item['revision'] = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
        items.append(item)
    return items
