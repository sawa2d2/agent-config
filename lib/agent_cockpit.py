"""Persistent tmux cockpit pairing. No session registry or automatic resend."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

from delegate_startup import agent_process, bob_prompt, launcher, tmux, verify_process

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


def selection_agent():
    agent = os.environ.get("AGENT_CONFIG_DELEGATE_AGENT", "codex")
    if agent not in ("codex", "claude", "bob"):
        raise ValueError("Agent must be codex, claude or bob")
    model = os.environ.get("AGENT_CONFIG_DELEGATE_MODEL") or ("gpt-6.1-sol" if agent == "codex" else "")
    if agent == "bob" and model:
        raise ValueError("Bob model override is unsupported")
    return agent, model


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


def pairing(request):
    pair = request.get("pair")
    if not isinstance(pair, dict):
        raise ValueError("Open this note with plan edit (agent-task edit) to pair an agent")
    pane, origin, token = (pair.get(key, "") for key in ("pane", "origin", "token"))
    if not all(isinstance(p, str) and re.fullmatch(r"%[0-9]+", p) for p in (pane, origin)):
        raise ValueError("Invalid cockpit pane identity")
    if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("Invalid cockpit pairing token")
    if pane == origin or os.environ.get("TMUX_PANE") != origin:
        raise ValueError("Cockpit pairing belongs to a different editor pane")
    actual = tmux("display-message", "-p", "-t", pane, "#{pane_id} #{window_id} #{@agent_cockpit}")
    owner = tmux("display-message", "-p", "-t", origin, "#{window_id}")
    if actual != f"{pane} {owner} {token}":
        raise ValueError("Paired agent closed or moved; reopen plan edit. No fallback.")
    agent = pair.get("agent")
    if agent not in ("codex", "claude", "bob"):
        raise ValueError("Invalid paired agent")
    if type(pair.get("pid")) is not int or agent_process(pane, agent) != pair["pid"]:
        raise ValueError("Paired agent process changed or exited; nothing sent")
    return dict(pair)


def send(task):
    # Revalidate immediately before paste; a terminal cannot prove idle state.
    pairing({"pair": task["pair"]})
    pane = task["pair"]["pane"]
    message = ("Selected plan task. Discuss or delegate according to the user's request.\n"
               "Routing (keep the specified working directory):\n" +
               json.dumps({key: task[key] for key in
                           ("path", "mode", "repo", "subdir", "session", "branch", "git_authorization")},
                          ensure_ascii=False) +
               "\n\nSelected text:\n" + task["prompt"])
    buffer = "cockpit-" + uuid.uuid4().hex
    tmux("load-buffer", "-b", buffer, "-", input=message)
    try:
        tmux("paste-buffer", "-p", "-r", "-t", pane, "-b", buffer)
        tmux("send-keys", "-t", pane, "Enter")
    finally:
        tmux("delete-buffer", "-b", buffer)
    return dict(message="Selection sent to the paired agent. Acceptance/completion is unverified.",
                stdout="", stderr="", returncode=0)


def run_agent(agent, model):
    """Own the pane until CLI exit; never leave a shell as the paste receiver."""
    if agent not in ("codex", "claude", "bob"):
        raise ValueError("Agent must be codex, claude or bob")
    command = [launcher(agent)]
    if agent == "bob":
        command += ["chat"]
    else:
        if model:
            command += ["--model", model]
        command.append(INTRO)
    return subprocess.call(command)


def edit():
    if not os.environ.get("TMUX") or not re.fullmatch(r"%[0-9]+", os.environ.get("TMUX_PANE", "")):
        raise ValueError("plan edit requires an existing tmux pane")
    agent, model = selection_agent()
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
    origin = os.environ["TMUX_PANE"]
    token = uuid.uuid4().hex
    cli = Path(__file__).resolve().parent.parent / "bin/agent-task"
    pane = "(unknown; inspect the current window)"
    try:
        pane = tmux("split-window", "-h", "-d", "-t", origin, "-c", str(home),
                    "-P", "-F", "#{pane_id}", sys.executable, str(cli), "_agent", agent, model)
        tmux("set-option", "-p", "-t", pane, "@agent_cockpit", token)
        verify_process(pane, agent)
        if agent == "bob":
            bob_prompt(pane, INTRO)
        pair = dict(pane=pane, origin=origin, token=token, agent=agent, pid=agent_process(pane, agent))
        env = dict(os.environ, AGENT_CONFIG_COCKPIT_PAIR=json.dumps(pair),
                   AGENT_CONFIG_DELEGATE_WORKSPACE=str(home),
                   AGENT_CONFIG_DELEGATE_RUNTIME=str(cli.parent.parent / "deploy/nvim"))
        # Only this editor gets the development runtime and CLI; never install
        # links from a worktree or mutate personal editor configuration.
        env["PATH"] = str(cli.parent) + os.pathsep + env.get("PATH", "")
        return subprocess.call(["nvim", "--cmd",
                                "lua vim.opt.runtimepath:prepend(vim.env.AGENT_CONFIG_DELEGATE_RUNTIME)",
                                str(note)], cwd=home, env=env)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError(f"Cockpit startup unconfirmed; inspect retained pane {pane}. No automatic retry. {error}") from error
