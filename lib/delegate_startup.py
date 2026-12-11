"""Bounded tmux submission through the user's interactive Bash/Zsh shell."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid


# Linux MAX_ARG_STRLEN: the kernel refuses any single argument above this.
MAX_ARG_STRLEN = 131072
# tmux 3.7c rejects a send-keys command above about 16KB ("command too long").
SEND_KEYS_CHUNK_BYTES = 8192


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


def directory_prompt(prompt):
    return ("Directory delegation: work directly in the existing working directory. "
            "No branch/worktree is assigned; do not create one for this delegation. "
            "Git commits/pushes require authorization in the task.\n\n" + prompt)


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


def shell_command(arguments):
    # Real line breaks/control bytes sent as keys can execute shell bindings,
    # even inside quotes. ANSI-C quoting preserves bytes in Bash and Zsh while
    # keeping the submitted command on one physical line. ';' is escaped too:
    # tmux treats an argument ending in ';' as a command separator, which
    # would corrupt a send-keys chunk boundary.
    def quote(value):
        escaped = ""
        for char in value:
            if char in "\\'":
                escaped += "\\" + char
            elif ord(char) < 32 or ord(char) == 127 or char == ";":
                escaped += f"\\{ord(char):03o}"
            else:
                escaped += char
        return "$'" + escaped + "'"
    return " ".join(quote(arg) for arg in arguments)


def check_length(arguments):
    size = len(shell_command(arguments).encode())
    if size > MAX_ARG_STRLEN:
        raise StartupError(f"prompt too long: escaped launch command is {size} bytes, above the "
                           f"{MAX_ARG_STRLEN}-byte Linux MAX_ARG_STRLEN limit; shorten the prompt "
                           "or put the details in the selected shared task note")


def launch_lines(arguments):
    # Keep each physical terminal line below the canonical input limit. Shell
    # continuations concatenate separately quoted fragments into one argument.
    command = shell_command(arguments)
    if len(command.encode()) <= 2000:
        return [command]
    fragments = []
    for argument in arguments:
        pieces = [argument[i:i + 500] for i in range(0, len(argument), 500)] or [""]
        for index, piece in enumerate(pieces):
            prefix = " " if fragments and index == 0 else ""
            fragments.append(prefix + shell_command([piece]))
    return [fragment + "\\" for fragment in fragments[:-1]] + fragments[-1:]


def send_literal(pane, text):
    # Split on characters so UTF-8 sequences stay whole; '--' keeps a chunk
    # starting with '-' from being parsed as a flag.
    chunk, size = "", 0
    for char in text:
        length = len(char.encode())
        if chunk and size + length > SEND_KEYS_CHUNK_BYTES:
            tmux("send-keys", "-t", pane, "-l", "--", chunk)
            chunk, size = "", 0
        chunk += char
        size += length
    if chunk:
        tmux("send-keys", "-t", pane, "-l", "--", chunk)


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


def submit(pane, arguments):
    # A shell acknowledgement proves startup files have finished and the pane
    # consumes commands. Never resend after a timeout: delivery is ambiguous.
    token = uuid.uuid4().hex
    probe = shell_command(["tmux", "set-option", "-p", "-t", pane,
                           "@delegate_ready", token])
    send_literal(pane, probe)
    tmux("send-keys", "-t", pane, "Enter")

    def ready():
        pane_alive(pane)
        return tmux("display-message", "-p", "-t", pane, "#{@delegate_ready}") == token
    wait_for(ready, 10, "interactive shell acknowledgement")
    lines = launch_lines(arguments)
    if len(lines) == 1:
        send_literal(pane, lines[0])
        tmux("send-keys", "-t", pane, "Enter")
        return
    # Typed continuation Enters are unsafe: a line editor still consuming
    # queued input may briefly restore cooked tty mode, and the kernel's ICRNL
    # turns CRs arriving then into LFs that accept a partial command. tmux
    # brackets the paste only when the shell requested it, so the editor
    # inserts the lines literally; other shells receive the same CR-terminated
    # lines as typed input. C-j accepts the multiline command in Bash/Zsh
    # editors (where Enter after a pasted continuation may insert a newline)
    # and terminates the last line in canonical mode.
    paste(pane, "\n".join(lines))
    tmux("send-keys", "-t", pane, "C-j")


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
                        help="only validate the launch command length; the pane is unused")
    parser.add_argument("pane")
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
        submit(args.pane, command)
        print(f"{label}: launch input sent (pane {args.pane}); verifying startup", flush=True)
        verify_process(args.pane, args.agent)
        if args.agent == "bob":
            bob_prompt(args.pane, args.prompt)
        print(f"{label}: verified agent process startup (pane {args.pane}); "
              "prompt submitted, task acceptance/progress unverified")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"{label}: startup unconfirmed: {error}; retained pane {args.pane} and working directory. "
              "No automatic retry; inspect the pane before retrying to avoid duplicate agents.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
