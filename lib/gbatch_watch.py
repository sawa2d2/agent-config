"""Start the existing watcher and expose its conflict to the launching Planner."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

import cockpit_actions
import orchestrator_handoff
import worker_notifications


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).rstrip('\n')


def seen_lock(git_dir):
    # Git releases git-seen.lock between polls. Keep a separate lease across
    # those gaps and decision waits, including exec of the OCP watcher.
    lease = (git_dir / 'agent-seen-watch.lock').open('a')
    try:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lease.close()
        raise ValueError(f'Another watcher owns publication via {git_dir / "git-seen.lock"}')
    return lease


def launch(api, request, mode):
    origin = worker_notifications.origin(api, request['origin'])
    root = Path(request['worktree'])
    if not root.is_absolute() or root.resolve() != Path(git(root, 'rev-parse', '--show-toplevel')):
        raise ValueError('Supply the exact absolute worktree root')
    if mode == 'seen-watch':
        primary = git(root, 'worktree', 'list', '--porcelain', '-z').split('\0', 1)[0]
        root = Path(primary[len('worktree '):])
        command = ['git', 'seen', 'watch']
        lock = 'git-seen.lock'
        target = dict(branch='seen', mode=mode)
    else:
        branch = git(root, 'symbolic-ref', '--short', 'HEAD')
        if not branch.startswith('batch/'):
            raise ValueError('Expected a disposable batch/* worktree')
        sources = root / '.seen-branches.txt'
        if not sources.exists() and (root / '.gbatch-branches.txt').exists():
            sources = root / '.gbatch-branches.txt'
        branches = list(dict.fromkeys(['main', *sources.read_text().splitlines()]))
        command = ['gbatch-watch', *branches]
        lock = 'gbatch-watch.lock'
        target = dict(branch=branch, branches=branches)
    git_dir = Path(git(root, 'rev-parse', '--absolute-git-dir'))
    if mode == 'seen-watch':
        lease = seen_lock(git_dir)
        os.set_inheritable(lease.fileno(), True)
    with orchestrator_handoff.locked(origin), cockpit_actions.locked(origin) as folder:
        if not orchestrator_handoff.scopes(api, origin):
            raise ValueError('Planner is not an active owner')
        if (git_dir / lock).exists():
            raise ValueError(f'Inspect the existing watcher lock: {git_dir / lock}')
        with tempfile.NamedTemporaryFile(dir=git_dir, prefix=mode + '-', suffix='.log', delete=False) as log:
            record = dict(origin=origin, worktree=str(root), **target,
                          log=log.name, pid=os.getpid(), delivery='watching')
            key = hashlib.sha256(log.name.encode()).hexdigest()
            # Existing claims and pending deliveries use this key for both watcher types.
            cockpit_actions.save(folder / ('.gbatch-' + key), record)
            print(json.dumps(record), flush=True)
            os.dup2(log.fileno(), 1)
            os.dup2(log.fileno(), 2)
    os.chdir(root)
    if mode == 'seen-watch':
        os.environ['AGENT_CONFIG_SEEN_ORIGIN'] = origin
    os.execvp(command[0], command)


def seen_evidence(root, origin, lines, failed_branch):
    """Reproduce a reported conflict from its exact tips and attribute evidence.

    Inspect only overlapping prefix branches, not every possible combination.
    Text conflicts are not evidence of a directed task dependency.
    """
    import plan_completion as plans
    import task_dag
    snapshots = [re.fullmatch(r'Seen conflict: ([0-9a-f]{40,64}) (\S+) ([0-9a-f]{40,64})', line)
                 for line in lines]
    failure = next((m for m in reversed(snapshots) if m and (failed_branch is None or m[2] == failed_branch)), None)
    if not failure:
        return None
    candidate, failed_branch, failed_tip = failure.groups()
    sources = {}
    for line in lines:
        match = re.fullmatch(r'Seen source: (\S+) ([0-9a-f]{40,64})', line)
        if match:
            sources[match[1]] = match[2]
    if sources.get(failed_branch) != failed_tip or 'main' not in sources:
        return None
    base = sources['main']
    evidence = dict(base=base, candidate=candidate, failed=dict(branch=failed_branch, commit=failed_tip),
                    sources=sources, current=False, overlaps=[], tasks=[])
    # A changed branch may have already solved the conflict; never act on stale evidence.
    if any(plans.git('rev-parse', '--verify', 'refs/heads/' + branch, cwd=root, check=False).stdout.strip() != sha
           for branch, sha in sources.items()):
        return evidence
    merge = plans.git('merge-tree', '--write-tree', '--name-only', candidate, failed_tip, cwd=root, check=False)
    if merge.returncode != 1:
        return evidence
    evidence['current'] = True
    conflict_paths = []
    for line in merge.stdout.splitlines()[1:]:
        if not line:
            break
        conflict_paths.append(line)
    evidence['paths'] = conflict_paths
    affected = {failed_branch}
    for branch, tip in sources.items():
        if branch == failed_branch:
            break  # later branches were not yet part of the conflicting prefix
        if branch == 'main':
            continue
        changed = plans.git('diff', '--name-only', base + '...' + tip, cwd=root, check=False).stdout.splitlines()
        overlap = sorted(set(changed).intersection(conflict_paths))
        if overlap:
            evidence['overlaps'].append(dict(branch=branch, commit=tip, paths=overlap))
            affected.add(branch)
    graph = task_dag.Graph()
    common = git(root, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    for path in plans.state(create=False).glob('*.json'):
        try:
            task = task_dag.load_task(path.stem)
            branch = (task.get('branch') or '').removeprefix('refs/heads/')
            if (branch not in affected or task.get('completed') or task.get('merged')
                    or not task.get('binding') or str(Path(task['binding']).parent) != common):
                continue
            evidence['tasks'].append(dict(id=task['id'], branch=branch,
                                          same_owner=task.get('continuation_origin') == origin,
                                          dependencies=graph.nodes.get(task['id'], []),
                                          downstream=sorted(i for i in graph.members()
                                                            if task['id'] in graph.prerequisites(i))))
        except (ValueError, OSError, KeyError, TypeError):
            continue
    return evidence


def repository_conflict(repo, origin):
    path = Path(git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir')) / 'git-seen-conflict'
    if not path.is_file():
        return None
    evidence = seen_evidence(repo, origin, path.read_text().splitlines(), None)
    if evidence and evidence['current'] and any(task['same_owner'] for task in evidence['tasks']):
        return evidence
    return None


def conflict(api, path, origin):
    watch = api.read(path)
    if watch['origin'] != origin:
        raise ValueError('Batch watcher origin changed')
    if watch['delivery'] != 'watching':
        return
    log = Path(watch['log'])
    if watch.get('mode') == 'seen-watch':
        if not log.is_file() or (log.parent / 'git-seen.lock').exists():
            return
        if git(watch['worktree'], 'rev-parse', '--absolute-git-dir') != str(log.parent):
            return
        with log.open(errors='replace') as stream:
            lines = stream.read().splitlines()
        for line in lines:
            failure = re.fullmatch(r'Cannot merge (.+) into the candidate:', line)
            if failure:
                evidence = seen_evidence(watch['worktree'], origin, lines, failure[1])
                return dict(gbatch=path.name, origin=origin, worktree=watch['worktree'], branch='seen',
                            failed_branch=failure[1], log=watch['log'], seen_evidence=evidence,
                            next='Recheck exact tips in seen_evidence; if stale, restart the watcher and re-evaluate. '
                                 'Inspect conflicting paths, overlapping branches, exact task IDs and downstream impact. '
                                 'Select the least disruptive authorized repair owner, not automatically the last branch. '
                                 'If the evidence establishes a real dependency, revise the owning task DAG using '
                                 'agent-task dag op=set with the concrete reason and phase=execution or integration; '
                                 'retain original execution authority and restore the actual next actor. '
                                 'A textual collision alone does not establish direction: repair without adding a fake edge. '
                                 'Do not edit another origin or adopt new work. Keep source branches and published seen intact. '
                                 'Restart codex-delegate --ocp seen-watch with the same origin and worktree after addressing the conflict.')
        return
    merge_head = log.parent / 'MERGE_HEAD'
    if not log.is_file() or (log.parent / 'gbatch-watch.lock').exists() or not merge_head.is_file():
        return
    # A later manual merge must never be attributed to this stopped watcher.
    if merge_head.stat().st_mtime_ns > log.stat().st_mtime_ns:
        return
    with log.open('rb') as stream:
        stream.seek(max(0, log.stat().st_size - 8192))
        lines = stream.read().decode(errors='replace').splitlines()
    for branch in watch['branches']:
        if lines and lines[-1] == f'Merge of {branch} failed; resolve the merge and commit, then restart gbatch-watch.':
            break
    else:
        return
    root = Path(watch['worktree'])
    if (git(root, 'rev-parse', '--absolute-git-dir') != str(log.parent)
            or git(root, 'symbolic-ref', '--short', 'HEAD') != watch['branch']
            or not git(root, 'ls-files', '--unmerged')):
        return
    return dict(gbatch=path.name, origin=origin, worktree=watch['worktree'], branch=watch['branch'],
                failed_branch=branch, log=watch['log'], merge_head=merge_head.read_text().strip(),
                next='Verify the worktree, branch and MERGE_HEAD still match this watcher failure. '
                     'Within existing authority, resolve and commit only in this disposable batch. '
                     'Run gbatch-merge to finish all recorded merges, resolving further conflicts there. '
                     'Verify all recorded branches were included. Preserve source branches. Only with '
                     'prior explicit authorization, fast-forward push the exact batch ref to the authorized '
                     'remote (no force). Restart with codex-delegate --ocp gbatch-watch and JSON '
                     '{origin, worktree} in a persistent foreground execution session. Yield while it runs. '
                     'Verify the lock and log.')


def pending(api, folder, origin, missing):
    for path in folder.glob('.gbatch-*'):
        try:
            item = conflict(api, path, origin)
            if item:
                yield item
        except (KeyError, ValueError, OSError, subprocess.CalledProcessError) as error:
            missing.append(f'{path}: cannot verify batch watch: {error}')


def delivery(api, folder, key, state):
    path = folder / key
    record = api.read(path)
    record['delivery'] = state
    cockpit_actions.save(path, record)
