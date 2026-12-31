"""Handle scoped partial publication, discard and cleanup after the last increment."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import signal
import subprocess
import time
import uuid

import agent_target
import auto_integration
from delegate_registry import worktree_worker, git, no_symlink, read, replace, repository
import plan_completion as plans
import task_dag


def binding():
    identity = plans.finish_binding()
    if not identity:
        return None
    for task in plans.bound_tasks(identity.split(':')[0]):
        root = task_dag.marker_task(task)
        target = auto_integration.saved_target(root)
        if not target or task.get('completed'):
            raise ValueError('Cannot verify the current bound plan target')
        if root.get('default_push') == 'deny' or agent_target.default_push(*target) == 'deny':
            raise ValueError('push: deny forbids partial publication')
    return identity


def interrupt(signum, frame):
    raise SystemExit(128 + signum)


def run(action, args):
    parser = argparse.ArgumentParser(prog='agent-task ' + action, allow_abbrev=False)
    parser.add_argument('--worktree', required=True)
    if action == 'partial':
        parser.add_argument('-m', required=True)
    options = parser.parse_args(args)
    primary, common, roots = repository()
    if options.worktree not in map(str, roots[1:]):
        raise ValueError('Specify the exact development worktree root')
    if action == 'partial' and not options.m.strip():
        raise ValueError('Specify a publication message')
    os.chdir(options.worktree)
    with finish_lock(common):
        if action == 'partial':
            publish(primary, options.m)
        else:
            discard(primary)


@contextmanager
def finish_lock(common):
    lock = common / 'gfinish.lock'
    signal.signal(signal.SIGTERM, interrupt)
    lock.mkdir()
    try:
        yield
    except subprocess.CalledProcessError as error:
        raise ValueError(error.stderr or str(error)) from error
    finally:
        lock.rmdir()


def marker_path():
    key = hashlib.sha256(os.fsencode(Path.cwd())).hexdigest()
    if not os.environ.get('AGENT_APPROVAL_DIR'):
        raise ValueError('Missing approval directory')
    return Path(os.environ['AGENT_APPROVAL_DIR']) / key


def check_assignment(marker):
    worker = worktree_worker('.')
    expected = worker and worker.get('codex_session')
    if worker and worker.get('launch') and not expected:
        raise ValueError('Worker has no registered session')
    if expected and not marker.exists():
        raise ValueError('Missing human approval: submit exactly A for this worktree')
    grant = read(marker) if marker.is_file() and marker.stat().st_size else {}
    if grant.get('assignment') != expected:
        raise ValueError('Human approval belongs to a different Worker assignment')


def approval(marker, kind, branch, head, plan):
    if not marker.exists():
        raise ValueError(f'Missing human {kind} approval')
    check_assignment(marker)
    grant = read(marker)
    if ((grant['root'], grant['branch'], grant['head']) != (str(Path.cwd()), branch, head)
            or grant['binding'] != (plan.read_text() if plan.exists() else None)
            or time.time() - grant['issued'] >= 3600):
        raise ValueError(f'{kind} approval expired or target changed')
    return grant


def default_ref(primary, branch):
    if branch.startswith('refs/heads/batch/') or branch in ('refs/heads/main', 'refs/heads/master'):
        raise ValueError('Expected a development branch')
    default = git('ls-remote', '--symref', 'origin', 'HEAD').partition('\n')[0]
    if not default.startswith('ref: refs/heads/') or not default.endswith('\tHEAD'):
        raise ValueError('Cannot identify origin default branch')
    ref = default[5:].split('\t')[0]
    if branch == ref or git('symbolic-ref', 'HEAD', cwd=primary) != ref:
        raise ValueError('Expected the default branch in the primary checkout')
    return ref


def fetch_default(ref):
    tracking = 'refs/remotes/origin/' + ref.removeprefix('refs/heads/')
    git('fetch', 'origin', ref + ':' + tracking)
    return tracking


def publish(primary, message):
    _, branch, plan = plans.context()
    marker = marker_path().with_suffix('.partial')
    pending = Path(git('rev-parse', '--absolute-git-dir')) / 'partial-publication.json'
    if not marker.exists() and not pending.exists():
        raise ValueError('Missing human P approval')
    if git('status', '--porcelain'):
        raise ValueError('Commit changes before partial publication')
    task = binding()
    ref = default_ref(primary, branch)
    tracking = fetch_default(ref)
    base = git('rev-parse', tracking)
    head = git('rev-parse', 'HEAD')
    state = read(pending) if pending.exists() else None
    if state and (state['branch'], state['ref'], state['task']) != (branch, ref, task):
        raise ValueError('Interrupted publication target changed')
    # Save both exact commits before the first push. A lost push response
    # must never cause a second squash or include a later development commit.
    if state and git('merge-base', state['candidate'], base) == state['candidate']:
        if head not in (state['head'], state['sync']):
            raise ValueError('Development HEAD changed during recovery')
    else:
        grant = approval(marker, 'P', branch, head, plan)
        if git('status', '--porcelain', cwd=primary):
            raise ValueError('Default checkout is dirty')
        git('merge-base', '--is-ancestor', ref, base)
        remote = git('ls-remote', '--heads', 'origin', branch)
        if remote:
            git('fetch', 'origin', branch)
            git('merge-base', '--is-ancestor', 'FETCH_HEAD', head)
        tree = git('merge-tree', '--write-tree', base, head).splitlines()[0]
        if tree == git('rev-parse', base + '^{tree}'):
            raise ValueError('No unpublished changes')
        candidate = git('commit-tree', tree, '-p', base, '-m', message)
        sync = git('commit-tree', tree, '-p', head, '-p', candidate, '-m', 'Merge published increment into development')
        state = dict(branch=branch, ref=ref, head=head, task=task, candidate=candidate, sync=sync)
        if binding() != task or git('symbolic-ref', 'HEAD') != branch or read(marker) != grant:
            raise ValueError('Partial approval or binding changed')
        auto_integration.evidence(tracking, base, head, candidate)
        replace(pending, state)
        git('push', 'origin', candidate + ':' + ref)
    candidate = state['candidate']
    if git('symbolic-ref', 'HEAD', cwd=primary) != ref or git('status', '--porcelain', cwd=primary):
        raise ValueError('Check default checkout before resuming synchronization')
    git('merge', '--ff-only', candidate, cwd=primary)
    if git('symbolic-ref', 'HEAD') != branch or git('rev-parse', 'HEAD') != head or git('status', '--porcelain'):
        raise ValueError('Check development checkout before resuming synchronization')
    git('merge', '--ff-only', state['sync'])
    git('push', 'origin', state['sync'] + ':' + branch)
    marker.unlink(missing_ok=True)
    pending.replace(pending.with_name('partial-integrated.json'))
    print(f'Published {candidate} and synchronized {branch}; worktree retained')


def check_target(branch, head):
    if git('symbolic-ref', 'HEAD') != branch or git('rev-parse', 'HEAD') != head:
        raise ValueError('Development target changed')
    if git('status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none'):
        raise ValueError('Development worktree is dirty')
    if (Path(git('rev-parse', '--absolute-git-dir')) / 'partial-publication.json').exists():
        raise ValueError('Recover interrupted partial publication first')


def cleanup(primary, branch, head, marker, record):
    root = Path.cwd()
    name = branch.removeprefix('refs/heads/')
    seen = primary / '.seen-branches.txt'
    no_symlink(seen)
    remote = git('ls-remote', '--heads', 'origin', branch)
    if remote:
        tip = remote.split()[0]
        git('fetch', 'origin', branch)
        git('merge-base', '--is-ancestor', tip, head)
    check_target(branch, head)
    record()
    marker.unlink()
    if remote:
        git('push', '--force-with-lease=' + branch + ':' + tip, 'origin', '--delete', branch)
    os.chdir(primary)
    git('worktree', 'remove', str(root))
    if git('rev-parse', branch) != head:
        raise ValueError('Development branch changed during cleanup')
    git('branch', '-D', '--', name)
    if seen.exists():
        with seen.open('r+b') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            lines = [line for line in stream if line.strip() != os.fsencode(name)]
            stream.seek(0)
            stream.writelines(lines)
            stream.truncate()


def discard(primary):
    common, branch, plan = plans.context()
    marker = marker_path().with_suffix('.discard')
    head = git('rev-parse', 'HEAD')
    grant = approval(marker, 'D', branch, head, plan)
    check_target(branch, head)
    default_ref(primary, branch)
    ids = plans.binding_ids(read(plan)) if plan.exists() else []
    worker = plans.worker_association(primary, branch, ids[0] if ids else None)
    evidence = dict(worktree=str(Path.cwd()), branch=branch, feature=head, tasks=ids)

    def recheck():
        if approval(marker, 'D', branch, head, plan) != grant:
            raise ValueError('Discard approval changed')

    cleanup(primary, branch, head, marker, recheck)
    if worker:
        delegate, context, worker_id, session = worker
        delegate['update'](context, worker_id, expected_session=session, discarded=evidence)
    else:
        replace(common / ('discard-' + uuid.uuid4().hex + '.json'), evidence)
    print(f'Discarded {branch} at {head}')


def finish_integrated(primary, task, state):
    common, branch, _ = plans.context()
    with finish_lock(common):
        head, candidate = state['sync'], state['candidate']
        marker = marker_path()
        no_symlink(marker)
        if not marker.is_file() or time.time() - marker.stat().st_mtime >= 3600:
            raise ValueError('Missing or expired human A approval')
        check_target(branch, head)
        ref = default_ref(primary, branch)
        if (branch, ref, task) != (state['branch'], state['ref'], state['task']):
            raise ValueError('Partial publication target changed')
        if (git('rev-list', '--parents', '-n', '1', head).split() != [head, state['head'], candidate]
                or git('rev-parse', head + '^{tree}') != git('rev-parse', candidate + '^{tree}')):
            raise ValueError('Cannot verify synchronized development HEAD')
        tracking = fetch_default(ref)
        git('merge-base', '--is-ancestor', candidate, tracking)
        git('merge-base', '--is-ancestor', ref, tracking)
        receipt = dict(kind='git-squash', default_ref=ref, commit=candidate,
                       parent=git('rev-parse', candidate + '^'), feature=state['head'])
        plans.verify_worker_receipt(receipt)

        def record():
            if binding() != task or git('status', '--porcelain', cwd=primary):
                raise ValueError('Plan binding changed or default checkout dirty')
            if task:
                plans.finish_record(task, ref, candidate, feature_sha=state['head'])

        cleanup(primary, branch, head, marker, record)
        return receipt
