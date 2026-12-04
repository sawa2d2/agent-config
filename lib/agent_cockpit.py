"""Plan workspace, deterministic routing and reviewed CodeCompanion payloads."""
import json
import os
from pathlib import Path
import subprocess


INTRO = """You are the orchestration agent beside the user's plan.md editor.
Stay in this cockpit workspace. Wait for selected tasks; do not read the whole
plan or start work on your own. Help clarify requirements, choose meaningful
branch names, and delegate when the user requests it. Do not clear or end this
conversation automatically. Each selection includes routing metadata computed
by the editor bridge. Respect that target and its Git authorization. For Git
work, use the repository root to create the worktree but start the worker at
the corresponding relative subdirectory using --worktree-subdir. Never replace a subdirectory with
the root. For directory work, use --cwd and do not create a branch/worktree or
infer commit/push authorization. Selection submission starts a conversation;
it is not blanket authorization to implement or delegate every idea.
"""


def workspace():
    return directory(os.environ.get("AGENT_CONFIG_DELEGATE_WORKSPACE", "~/cockpit-workspace"))


def directory(raw):
    if not isinstance(raw, str) or not (raw.startswith("/") or raw.startswith("~/")):
        raise ValueError("path must be absolute or ~/")
    if any(c in raw for c in ("$", "`", "\0", "\n", "\r")):
        raise ValueError("path does not support environment expansion or control characters")
    return Path(raw).expanduser().resolve()


def routing(path):
    if not path.is_dir():
        raise ValueError(f"Target is not an existing directory: {path}")
    def git(*args):
        return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True,
                              env=dict(os.environ, LC_ALL="C"))
    result = git("rev-parse", "--show-toplevel")
    if result.returncode:
        # rev-parse also fails on unsafe repositories, permissions and corrupt
        # metadata. Those must not silently change the launch policy.
        if "not a git repository" not in result.stderr.lower():
            raise ValueError(result.stderr.strip() or "Git repository detection failed")
        return dict(mode="directory", repo=None, subdir=None)
    root = Path(result.stdout.strip()).resolve()
    relative = path.relative_to(root).as_posix()
    ignored = git("check-ignore", "-q", "--", str(path) + "/") if path != root else None
    if ignored and ignored.returncode not in (0, 1):
        raise ValueError(ignored.stderr.strip() or "Git ignore detection failed")
    if ignored is not None and ignored.returncode == 0:
        return dict(mode="directory", repo=None, subdir=None)
    return dict(mode="worktree", repo=str(root), subdir=relative)


def send(task):
    # The editor owns the persistent ACP chat. This command only revalidates
    # routing and returns content; it never launches an agent or delivers input.
    return dict(content=(INTRO + "\nRouting (keep the specified working directory):\n" +
                         json.dumps({key: task[key] for key in
                                     ("path", "mode", "repo", "subdir", "session", "branch", "git_authorization")},
                                    ensure_ascii=False) + "\n\nSelected text:\n" + task["prompt"]))


def edit():
    home = workspace()
    home.mkdir(parents=True, exist_ok=True)
    note = home / "plan.md"
    if note.is_symlink() and not note.exists():
        raise ValueError(f"Broken plan.md symlink: {note}")
    if not note.exists():
        with note.open("x", encoding="utf-8") as stream:
            stream.write("# Plan\n\n")
    if not note.is_file():
        raise ValueError(f"plan.md is not a file: {note}")
    cli = Path(__file__).resolve().parent.parent / "bin/agent-task"
    env = dict(os.environ, AGENT_CONFIG_DELEGATE_WORKSPACE=str(home),
               AGENT_CONFIG_DELEGATE_RUNTIME=str(cli.parent.parent / "deploy/nvim"))
    # Only this editor gets the development runtime and CLI.
    env["PATH"] = str(cli.parent) + os.pathsep + env.get("PATH", "")
    return subprocess.call(["nvim", "--cmd",
                            "lua vim.opt.runtimepath:prepend(vim.env.AGENT_CONFIG_DELEGATE_RUNTIME)",
                            "-c", "lua require('agent_config_delegate').open()", str(note)],
                           cwd=home, env=env)
