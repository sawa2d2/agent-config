"""Shared Git and ledger operations for branch launches, reports and revisions."""
from contextlib import contextmanager
import fcntl
import hashlib
import re
import json
import os
from pathlib import Path
import subprocess
import tempfile


def run(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, stderr=subprocess.PIPE, text=True,
                                   timeout=5 if args[0] == "tmux" else None).rstrip("\n")


def git(*args, cwd=None):
    return run("git", *args, cwd=cwd)


def repository(cwd=None):
    # Same original-root validation as agent-backlog; never guess a local fallback.
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=cwd)).resolve()
    records = subprocess.check_output(["git", "worktree", "list", "--porcelain", "-z"], cwd=cwd).split(b"\0\0")
    fields = records[0].split(b"\0")
    if b"bare" in fields:
        raise ValueError("a bare repository has no original working-tree root")
    root = Path(os.fsdecode(fields[0].removeprefix(b"worktree ")))
    if not root.is_dir():
        raise ValueError(f"original working tree is unavailable: {root}")
    top = Path(git("rev-parse", "--show-toplevel", cwd=root)).resolve()
    actual = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=root)).resolve()
    if actual != common or top != root.resolve():
        raise ValueError("Git metadata does not identify the original checkout; refusing to guess its root")
    worktrees = [Path(os.fsdecode(r.split(b"\0")[0][9:])) for r in records if r]
    return root, common, worktrees


def no_symlink(path):
    if path.is_symlink():
        raise ValueError(f"refusing symlink: {path}")


def read(path):
    no_symlink(path.parent)
    no_symlink(path)
    return json.loads(path.read_text())


def replace(path, data):
    no_symlink(path)
    fd, temporary = tempfile.mkstemp(prefix=".task-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if data.get('ocp_origin') and (data.get('finalized') or (
                path.exists() and read(path).get('codex_session') != data.get('codex_session'))):
            from cockpit_actions import badge_change
            with badge_change(data['ocp_origin']):
                os.replace(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def writing(root, common, worktrees):
    lock_path = common / "codex-delegate.lock"
    no_symlink(lock_path)
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = root / ".codex-tasks"
        no_symlink(state)
        # Unavailable stale worktree entries cannot contain newly tracked files.
        for worktree in worktrees:
            if worktree.is_dir() and git("ls-files", "--", ".codex-tasks", cwd=worktree):
                raise ValueError(f".codex-tasks is tracked in {worktree}; resolve explicitly before writing")
        exclude = common / "info" / "exclude"
        no_symlink(exclude)
        data = exclude.read_bytes() if exclude.exists() else b""
        if data.splitlines()[-1:] != [b"/.codex-tasks/"]:
            exclude.parent.mkdir(exist_ok=True)
            with exclude.open("ab") as stream:
                stream.write((b"\n" if data and not data.endswith(b"\n") else b"") + b"/.codex-tasks/\n")
        state.mkdir(mode=0o700, exist_ok=True)
        yield state


def branch_key(root, branch):
    # Bound every derived filename, including archived sidecars. Git refs cannot
    # contain ':' so the pair is unambiguous. Keep the standalone approval hook in sync.
    return 'git:' + hashlib.sha256(os.fsencode(f'{root}:{branch}')).hexdigest()


def valid_key(key):
    # Existing historical references remain readable.
    return isinstance(key, str) and re.fullmatch(r'(?:git:[0-9a-f]{64}|[0-9a-f]{32})', key)


def current(root, branch):
    key = branch_key(root, branch)
    path = root / '.codex-tasks' / (key + '.json')
    no_symlink(path)
    if not path.exists():
        return None
    data = read(path)
    if (data.get('repo', str(root)), data.get('branch'), data.get('id')) != (str(root), branch, key):
        raise ValueError('Worker repository or branch changed')
    return data


def by_branch(root, branch):
    task = current(root, branch)
    if not task:
        raise ValueError(f'No registered Worker for {root} branch {branch}')
    return task


def worktree_worker(directory):
    root = repository(directory)[0]
    branch = git('symbolic-ref', '--short', 'HEAD', cwd=directory)
    task = current(root, branch)
    if task and not task.get('finalized'):
        if task.get('worktree') != str(Path(directory).resolve()):
            raise ValueError('Worker worktree changed')
        return task


def require_current(task):
    if task.get('finalized'):
        raise ValueError('Worker assignment is historical')
    if task.get('repo'):
        directory = task['worktree']
        active = directory and worktree_worker(directory)
        if (not active or active['id'] != task['id'] or active['repo'] != task['repo'] or active['branch'] != task['branch']
                or (active.get('codex_session') and active['codex_session'] != task.get('codex_session'))):
            raise ValueError('Worker worktree assignment changed')


def archive(state, previous):
    # Only explicit history readers visit this directory. Keep the spec with the report.
    history = state / 'history'
    no_symlink(history)
    history.mkdir(mode=0o700, exist_ok=True)
    path = history / (previous['id'] + '@' + previous['created_at'] + '.json')
    if previous.get('spec'):
        spec = state / (previous['id'] + '.spec')
        replace(path.with_suffix('.spec'), read(spec))
        previous = dict(previous, spec=str(path.with_suffix('.spec')))
    replace(path, previous)
    if previous.get('ocp_origin'):
        folder = Path(previous['ocp_origin'] + '.actions')
        no_symlink(folder)
        for prefix in ('.continuations-', '.revision-'):
            source = folder / (prefix + previous['id'])
            if source.exists():
                replace(history / (prefix + path.stem), read(source))
                source.unlink()


def addressed_worker(address):
    if not isinstance(address, dict) or not address.get('repo') or not address.get('branch'):
        raise ValueError('Supply the Worker repository and branch')
    task = by_branch(repository(address['repo'])[0], address['branch'])
    require_current(task)
    return task


def resolve_request(request, *, pinned=True):
    address = request.get('worker')
    if address is None or (pinned and isinstance(address, str)):
        return request
    task = addressed_worker(address)
    if task.get('worktree') and Path.cwd().is_relative_to(task['worktree']):
        import worker_log
        if not task.get('codex_session') or worker_log.binding(os.environ) != task['codex_session']:
            raise ValueError('Registered Worker session changed')
    if task.get('ocp_origin') != request['origin']:
        raise ValueError('Worker origin association changed')
    return dict(request, worker=task['id'])
