"""Reusable verification of immutable integration trees, with explicit opt-in.

A successful check never grants merge permission. Cache use is safe only for
tree-pure checks and a caller-supplied fingerprint of all external inputs.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile

import plan_completion as plans


def git(repo, *args):
    return plans.git(*args, cwd=repo).stdout.strip()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def fingerprint(checkout, command):
    if not command:
        return None
    try:
        result = subprocess.run(command, cwd=checkout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode or not result.stdout.strip():
        return None
    return hashlib.sha256(result.stdout).hexdigest()


def clean(checkout, commit):
    if git(checkout, 'rev-parse', 'HEAD') != commit or git(checkout, 'status', '--porcelain'):
        raise ValueError('Verification changed the candidate checkout; use non-mutating checks')


def verify(repo, commit, command, cache_command=None):
    tree = git(repo, 'rev-parse', commit + '^{tree}')
    common = Path(git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    # Both paths execute in an independent, immutable checkout, not a mutable seen worktree.
    with tempfile.TemporaryDirectory(prefix='agent-integration-check-') as temporary:
        checkout = Path(temporary) / 'candidate'
        git(repo, 'worktree', 'add', '--detach', str(checkout), commit)
        try:
            external = fingerprint(checkout, cache_command)
            clean(checkout, commit)
            key = dict(tree=tree, command=command, fingerprint_command=cache_command, external=external,
                       # Fingerprint command must cover changing tools/dependencies;
                       # avoid cross-machine reuse even with identical output.
                       machine=platform.node(), platform=platform.platform(), path=os.environ.get('PATH', ''),
                       home=os.environ.get('HOME', ''))
            directory = common / 'agent-verification-cache'
            entry = directory / (digest(key) + '.json')
            # Cache files are immutable successful receipts, never failure records.
            if external and entry.is_file():
                try:
                    cached = json.loads(entry.read_text())
                    if cached.get('key') == key and cached.get('passed') is True:
                        print('Reused verified tree ' + tree, flush=True)
                        return True
                except (ValueError, OSError):
                    pass  # Cache is an optimization, not required for correct execution.
            result = subprocess.run(command, cwd=checkout, check=False, timeout=1800)
            if result.returncode:
                raise ValueError(f'Integration verification failed (exit {result.returncode}); repair the feature and report again')
            clean(checkout, commit)
            after = fingerprint(checkout, cache_command) if external else None
            clean(checkout, commit)
            if external and after == external:
                try:
                    directory.mkdir(mode=0o700, exist_ok=True)
                    # Unique temporary avoids collisions between independent
                    # successful verifiers. No partial receipt can be observed.
                    with tempfile.NamedTemporaryFile(mode='w', dir=directory, delete=False) as stream:
                        tmp = Path(stream.name)
                        json.dump(dict(key=key, passed=True, commit=commit), stream)
                        stream.flush()
                        os.fsync(stream.fileno())
                    try:
                        os.replace(tmp, entry)
                    finally:
                        tmp.unlink(missing_ok=True)
                except OSError as error:
                    print('Verification succeeded; cache unavailable: ' + str(error), flush=True)
            return False
        finally:
            git(repo, 'worktree', 'remove', '--force', str(checkout))


def seen_verify(origin, base, sources):
    """Check the actual prefix commits supplied by the owning seen watcher.

    Do not execute arbitrary commands from unrelated plans or source branches.
    A stale prefix can only produce a receipt for its own immutable tree.
    """
    import auto_integration
    import cockpit_actions
    origin = cockpit_actions.origin(dict(origin=origin))
    if len(sources) % 3:
        raise ValueError('Expected exact seen branch, tip, prefix triples')
    repo = git('.', 'rev-parse', '--show-toplevel')
    common = git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if not re.fullmatch('[0-9a-f]{40,64}', base) or git(repo, 'rev-parse', 'refs/heads/main') != base:
        return
    jobs = {}
    prefix_sources = {}
    accumulated = {'main': base}
    for branch, tip, candidate in zip(sources[::3], sources[1::3], sources[2::3]):
        accumulated[branch] = tip
        prefix_sources[candidate] = dict(accumulated)
    # Verify repository-wide, including independently owned Planner tasks.
    # Each command must independently opt into speculative verification in
    # its confirmed saved policy and have an exact active Worker binding.
    for path in plans.state(create=False).glob('*.json'):
        try:
            task = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not task.get('continuation_origin') or not task.get('binding') or not task.get('verify_cache'):
            continue
        if str(Path(task['binding']).parent) != common or (task.get('progress') or {}).get('state') == 'withdrawn':
            continue
        if (task.get('progress') or {}).get('actor') == 'user':
            continue
        for branch, tip, candidate in zip(sources[::3], sources[1::3], sources[2::3]):
            if task.get('branch') != 'refs/heads/' + branch:
                continue
            if (not all(re.fullmatch('[0-9a-f]{40,64}', sha) for sha in (tip, candidate))
                    or git(repo, 'rev-parse', task['branch']) != tip
                    or any(plans.git('merge-base', '--is-ancestor', sha, candidate, cwd=repo, check=False).returncode
                           for sha in (base, tip))):
                continue
            cache = auto_integration.cache_policy(task)
            if cache:
                try:
                    owner = plans.continuation_owner(task)
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                    continue
                if not owner or owner['origin'] != task['continuation_origin']:
                    continue
                tree = git(repo, 'rev-parse', candidate + '^{tree}')
                jobs[(tree, tuple(task['auto_merge']), tuple(cache), task['id'])] = (candidate, task['auto_merge'], cache, task['id'])
    def check(job):
        commit, command, cache, identity = job
        event = dict(commit=commit, task=identity, sources=prefix_sources[commit], command=command,
                     fingerprint_command=cache)
        directory = Path(common) / 'agent-seen-checks'
        path = directory / (identity + '.failure')
        try:
            verify(repo, commit, command, cache)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            event['reason'] = str(error)
            directory.mkdir(mode=0o700, exist_ok=True)
            # One watcher can coexist with a manually started one; a unique
            # temporary file prevents partial or mixed observations.
            with tempfile.NamedTemporaryFile(mode='w', dir=directory, delete=False) as stream:
                tmp = Path(stream.name)
                json.dump(event, stream)
            os.replace(tmp, path)
            print('Seen verification: ' + json.dumps(event, ensure_ascii=False), flush=True)
        else:
            if path.exists():
                try:
                    old = json.loads(path.read_text())
                    if all(old.get(k) == v for k, v in event.items()):
                        path.unlink(missing_ok=True)
                except (OSError, ValueError):
                    pass
    if jobs:
        # Bound speculative CPU cost; the existing watcher remains responsive.
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(check, jobs.values()))

def current_failure(task, worker):
    """Evidence for the exact current reported revision, not an instruction to change scope."""
    if not task.get('binding') or not task.get('verify_cache') or task.get('merged') or task.get('completed'):
        return None
    report = worker.get('report') or {}
    if report.get('state') != 'completed':
        return None
    path = Path(task['binding']).parent / 'agent-seen-checks' / (task['id'] + '.failure')
    try:
        event = json.loads(path.read_text())
        sources = event['sources']
        branch = task['branch'].removeprefix('refs/heads/')
        if (event['task'] != task['id'] or worker.get('branch') != branch
                or event['command'] != task.get('auto_merge') or event['fingerprint_command'] != task.get('verify_cache')
                or sources.get(branch) not in report.get('commits', [])
                or any(git(task['repo'], 'rev-parse', '--verify', 'refs/heads/' + name) != sha
                       for name, sha in sources.items())):
            return None
        import auto_integration
        return event if auto_integration.cache_policy(task) else None
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        return None
