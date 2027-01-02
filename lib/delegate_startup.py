"""Start workers in tmux using the user's interactive login shell."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid


# Linux MAX_ARG_STRLEN: the kernel refuses any single argument above this.
MAX_ARG_STRLEN = 131072


class StartupError(ValueError):
    pass


def worker_role():
    value = os.environ.get("AGENT_CONFIG_ACP_WORKER_MODEL") or "bob"
    agent, separator, model = value.partition(":")
    if agent == "claude_code":
        agent = "claude"
    if agent not in ("bob", "claude", "codex") or (separator and not model):
        raise ValueError("set AGENT_CONFIG_ACP_WORKER_MODEL={codex|claude|bob}[:model]")
    if agent == "bob" and model:
        raise ValueError("Bob Worker CLI has no model option; set AGENT_CONFIG_ACP_WORKER_MODEL=bob")
    return agent, model


def worker_model(agent, explicit):
    if explicit:
        return explicit
    selected, model = worker_role()
    return model if selected == agent else None


CHECKOUT_COMMIT = (
    "For authorized implementation, the worker may commit the verified assigned change on the "
    "checked-out development branch without separate commit permission. "
    "This grants no commit authority on the default branch or for read-only investigations or reviews."
)


def directory_prompt(prompt):
    return ("Directory delegation: work directly in the existing working directory. "
            "No branch/worktree is assigned; do not create one for this delegation. "
            f"{CHECKOUT_COMMIT} Git pushes require authorization in the task.\n\n" + prompt)


def launcher(agent):
    # Delegates need wrapper semantics (e.g. Codex's automatic review default), even when only
    # aliases select our launchers and PATH resolves the upstream CLI.
    return str(Path(__file__).resolve().parent.parent / "bin" / agent)


def tmux(*args, input=None):
    try:
        return subprocess.run(["tmux", *args], input=input, text=True,
                              capture_output=True, check=True, timeout=5).stdout.rstrip("\n")
    except (OSError, subprocess.SubprocessError) as error:
        detail = getattr(error, "stderr", None) or str(error)
        raise StartupError(f"tmux inaccessible or command failed ({args[0]}): {detail.strip()}") from error


def check_length(arguments):
    if any(len(os.fsencode(arg)) >= MAX_ARG_STRLEN for arg in arguments):
        raise StartupError(f"prompt too long: a launch argument exceeds the {MAX_ARG_STRLEN}-byte "
                           "Linux MAX_ARG_STRLEN limit including its terminator")


def pane_options(split, session, name):
    if split:
        target = os.environ.get("TMUX_PANE")
        if not target:
            raise StartupError("--pane requires TMUX_PANE")
        return ["split-window", "-d", "-b", "-t", target]
    if not session:
        session = tmux("display-message", "-p", "-t", os.environ.get("TMUX_PANE", ""), "#{session_id}")
    return ["new-window", "-d", "-t", session, "-n", name]


def attach_pane(options, directory, identity):
    executable = Path(__file__).resolve().parents[1] / 'bin/agent-attach'
    return tmux(*options, "-c", directory, "-P", "-F", "#{pane_id}",
                str(executable), "--socket", identity["socket"], identity["branch"])


@contextmanager
def launch_pane(options, directory, arguments):
    # tmux commands have a smaller size limit than exec argv. Keep the payload
    # private and off the terminal.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as payload:
        fcntl.flock(payload, fcntl.LOCK_EX)
        # tmux sets SHELL to the pane's default-shell. Pass paths as argv to
        # the login shell and leave an interactive prompt after worker exit.
        command = '''exec "$SHELL" -ilc 'python3 "$1" --exec-file "$2"; exec "$SHELL" -l' delegate "$@"'''
        pane = tmux(*options, "-c", directory, "-P", "-F", "#{pane_id}",
                    "/bin/sh", "-c", command, "delegate", str(Path(__file__).resolve()), payload.name)
        json.dump(arguments, payload)
        payload.flush()
        fcntl.flock(payload, fcntl.LOCK_UN)
        yield pane


def exec_file(path):
    with open(path, encoding="utf-8") as payload:
        fcntl.flock(payload, fcntl.LOCK_SH)
        arguments = json.load(payload)
    os.execvp(arguments[0], arguments)


def paste(pane, text):
    # Bracketed when the pane's application requested it. A named buffer
    # preserves the user's paste buffer.
    buffer = "delegate-" + uuid.uuid4().hex
    tmux("load-buffer", "-b", buffer, "-", input=text)
    try:
        tmux("paste-buffer", "-p", "-t", pane, "-b", buffer)
    finally:
        tmux("delete-buffer", "-b", buffer)


def wait_for(check, seconds, description):
    deadline = time.monotonic() + seconds
    while True:
        if check():
            return
        if time.monotonic() >= deadline:
            raise StartupError(f"timed out after {seconds}s waiting for {description}")
        time.sleep(0.25)


def pane_alive(pane):
    dead = tmux("display-message", "-p", "-t", pane, "#{pane_dead}")
    if dead != "0":
        raise StartupError(f"pane {pane} exited or is unavailable")


def agent_process(pane, agent):
    pane_alive(pane)
    pid = int(tmux("display-message", "-p", "-t", pane, "#{pane_pid}"))
    result = subprocess.run(["ps", "-eo", "pid=,ppid=,comm=,args="],
                            text=True, capture_output=True, check=True, timeout=5)
    rows = [line.split(None, 3) for line in result.stdout.splitlines()]
    descendants = {pid}
    while True:
        children = {int(row[0]) for row in rows if len(row) == 4 and int(row[1]) in descendants}
        if children <= descendants:
            break
        descendants |= children
    for row in rows:
        if len(row) != 4 or int(row[0]) not in descendants:
            continue
        # Exclude shell wrappers and prompt arguments that happen to name an
        # agent. Native binaries and node/python CLI entrypoints are supported.
        if row[2] in ("bash", "zsh", "sh", "fish", "dash"):
            continue
        # ps does not shell-quote argv; prompt quotes must not affect parsing.
        argv = row[3].split(None, 2)
        names = [Path(argv[0]).name] if argv else []
        if len(argv) > 1 and names[0] in ("node", "nodejs", "python", "python3"):
            names.append(Path(argv[1]).name)
        if row[2] == agent or any(name in (agent, agent + ".js") for name in names):
            return int(row[0])
    return None


def verify_process(pane, agent):
    observed = None
    since = 0

    def started():
        nonlocal observed, since
        pid = agent_process(pane, agent)
        if pid != observed:
            observed, since = pid, time.monotonic()
        return pid is not None and time.monotonic() - since >= 1
    wait_for(started, 30, f"a stable {agent} process in pane {pane}")


def bob_prompt(pane, prompt):
    def ready():
        pane_alive(pane)
        return agent_process(pane, "bob") is not None and "❯" in tmux("capture-pane", "-p", "-t", pane)
    wait_for(ready, 30, "Bob's input box")
    # Bracketed paste protects multiline content from being submitted as
    # separate messages.
    paste(pane, prompt)
    tmux("send-keys", "-t", pane, "Enter")
    pane_alive(pane)


def primary_worktree(directory):
    entries = subprocess.check_output(
        ['git', 'worktree', 'list', '--porcelain', '-z'], cwd=directory)
    return Path(os.fsdecode(entries.split(b'\0', 1)[0][len(b'worktree '):]))


def register_seen_branch(primary, branch):
    name = os.fsencode(branch)
    record = primary / '.seen-branches.txt'
    if record.is_symlink():
        raise OSError(f'refusing symlink: {record}')
    with record.open('a+b') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.seek(0)
        contents = stream.read()
        if name not in contents.split(b'\n'):
            separator = b'\n' if contents and not contents.endswith(b'\n') else b''
            stream.write(separator + name + b'\n')
            stream.flush()


def worktree_directory(root, subdir):
    relative = Path(subdir)
    if relative.is_absolute() or ".." in relative.parts:
        raise StartupError("--worktree-subdir must be a relative path without '..'")
    base = Path(root).resolve()
    target = (base / relative).resolve(strict=True)
    if not target.is_dir() or not target.is_relative_to(base):
        raise StartupError("Worktree subdirectory is missing or outside the new worktree")
    return str(target)


def main():
    if sys.argv[1:2] == ["--exec-file"]:
        exec_file(sys.argv[2])
    if sys.argv[1:2] == ["--worktree-directory"]:
        try:
            if len(sys.argv) != 4:
                raise ValueError("Expected worktree root and relative subdirectory")
            print(worktree_directory(sys.argv[2], sys.argv[3]))
            return 0
        except (ValueError, OSError) as error:
            print(str(error), file=sys.stderr)
            return 1
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", action="store_true", help="use directory worker instructions")
    parser.add_argument("--no-limit", action="store_true", help="disable Bob's turn limit")
    parser.add_argument("--check", action="store_true",
                        help="only validate launch argument lengths")
    parser.add_argument("--split", action="store_true")
    parser.add_argument("--session")
    parser.add_argument("--name")
    parser.add_argument("cwd")
    parser.add_argument("agent", choices=("claude", "bob"))
    parser.add_argument("prompt")
    parser.add_argument("model", nargs="?")
    args = parser.parse_args()
    if args.directory:
        args.prompt = directory_prompt(args.prompt)
    label = "agent-delegate" if args.agent == "claude" else "bob-delegate"
    command = [launcher(args.agent)]
    try:
        args.model = worker_model(args.agent, args.model)
    except ValueError as error:
        parser.error(str(error))
    if args.agent == "claude":
        if args.model:
            command += ["--model", args.model]
        command.append(args.prompt)
    else:
        command.append("chat")
        if args.no_limit:
            command.append("--no-limit")
        command.append("--auto-approve")
    if args.check:
        try:
            check_length(command)
        except StartupError as error:
            print(f"{label}: {error}", file=sys.stderr)
            return 1
        return 0
    try:
        if not args.directory:
            import branch_worker
            identity = branch_worker.start(args.cwd, args.name, args.agent, args.prompt, args.model)
            if os.environ.get('TMUX'):
                options = pane_options(args.split, args.session, args.name)
                attach_pane(options, args.cwd, identity)
            register_seen_branch(primary_worktree(args.cwd), args.name)
            print(f"{label}: ACP prompt submitted; agent-attach {args.name}")
            return 0
        options = pane_options(args.split, args.session, args.name)
        with launch_pane(options, args.cwd, command) as pane:
            print(f"{label}: target {args.name} (pane {pane}) at {args.cwd}; verifying startup", flush=True)
            verify_process(pane, args.agent)
            if args.agent == "bob":
                bob_prompt(pane, args.prompt)
            print(f"{label}: verified agent process startup (pane {pane}); "
                  "prompt submitted, task acceptance/progress unverified")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"{label}: startup unconfirmed: {error}; inspect the target pane and working directory. "
              "No automatic retry; inspect the pane before retrying to avoid duplicate agents.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
