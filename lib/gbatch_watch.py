"""Start the existing watcher and expose its conflict to the launching Planner."""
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
    os.execvp(command[0], command)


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
            for line in stream:
                failure = re.fullmatch(r'Cannot merge (.+) into the candidate:', line.rstrip())
                if failure:
                    return dict(gbatch=path.name, origin=origin, worktree=watch['worktree'], branch='seen',
                                failed_branch=failure[1], log=watch['log'],
                                next='Inspect the failed candidate and current primary .seen-branches.txt. '
                                     'Keep source branches and the published seen tip intact. '
                                     'After the conflict is addressed within existing authority, restart '
                                     'codex-delegate --ocp seen-watch with the same origin and worktree.')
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
