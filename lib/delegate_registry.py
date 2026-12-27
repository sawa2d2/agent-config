"""Shared Git and ledger operations for branch launches, reports and revisions."""
from contextlib import contextmanager
import fcntl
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
        if data.get('finalized') and data.get('ocp_origin'):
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
