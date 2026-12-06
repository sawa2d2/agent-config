"""Plan workspace, deterministic routing and reviewed CodeCompanion payloads."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess


INTRO = """You are the orchestration agent beside the user's plan.md editor.
Stay in this cockpit workspace. Wait for authorization before starting new work;
do not read the whole plan or execute arbitrary backlog items. On resume and at
work boundaries, continue actionable assigned pending work within existing scope.
Review worker reports/checks and Git evidence, execute coordinator steps and send
necessary scoped follow-ups to assigned workers per the delegation procedure
without repeated permission. Update existing task progress rather than append
Next notes and end the turn. Stop affected work for genuine external blockers,
required user decisions/approval or explicit pause; continue other assigned
unblocked work. Preserve installation/settings permissions, exact merge approval,
origin ownership, task binding and archival boundaries. Rules cannot wake an
inactive model: existing user inputs and OCP terminal-report notification delivery
can trigger turns; recovery snapshots alone do not. Do not add a daemon, scheduler
or periodic model calls. Help clarify requirements, choose meaningful
branch names, and delegate when the user requests it. Do not clear or end this
conversation automatically. Each selection includes routing metadata computed
by the editor bridge. Respect that target and its Git authorization. For Git
selections carrying a plan task identity, pass `--plan-task ID` to codex-delegate
when Codex delegation is authorized. It binds before worker startup. For other
agents, explicitly instruct the worker to run `agent-task bind ID`. After exact merge
approval, finalize with `agent-task finish` and the usual gfinish arguments;
this wraps gfinish without changing its approval checks. Never archive at
worker completion, verification, commit or push. For Git
delegation, preserve available original wording with `--user-request TEXT`, or
provide a concise derived `--task-description TEXT`; never label your worker
prompt as original user text or invent a plan association. For Git
work, use the repository root to create the worktree but start the worker at
the corresponding relative subdirectory using --worktree-subdir. Never replace a subdirectory with
the root. For directory work, use --cwd and do not create a branch/worktree or
infer commit/push authorization. Maintain Action Required explicitly with `agent-task action` (JSON on stdin).
Before asking for user action, set an entry with op=set, the exact origin,
title, category (merge/permission/decision/verification/manual), and request containing
the exact decision or real verification/manual operation and expected result. Retain
the returned id; set with that id updates it. Include a worker id only when
explicitly associated; pre-delegation discussions need no worker or plan ID.
After handling the response for that item, resolve with op=resolve, origin, id,
and resolution. Unrelated input, worker completion, or navigation never resolves
an item. Withdraw obsolete requests explicitly. Do not register ordinary work,
status reports, synthetic checks already covered, or hypothetical approvals.
Register optional decision candidates as a list of literal single-line answers
in candidates; omit it for free text. Decide Enter focuses the owning OCP Me
composer and offers completion without sending or replacing drafts. Verify Enter
focuses the same composer for actual check results; it never moves to a worker
window or submits a prewritten result. Complete executable preparation, changes
and verification within existing authorization first. Permit is only for genuinely
additional permission. Manual exposes only remaining human-only operations (such as
saving an editor-owned plan buffer or restarting UI when necessary) and focuses
the owning composer for results, never executes shell commands or submits
fabricated replies. Only Merge/Permit submit a registered
reply through the existing human approval path. Never infer replies from prose.
On receiving an Action Required response, when relevant lightly compare current
action/task/worker/Git state before acting. If already completed, cancelled, or
superseded, explain why and resolve/withdraw only that action instead of repeating
it. Never reinterpret approval for another target. Name specific uncertainty if
necessity is unclear. Keep approval and duplicate-send safeguards; no mandatory
heavy audit or extra model call is needed.
These records grant no authorization; preserve the existing merge checks.
For an explicitly selected plan ID, maintain progress and next actor using
`agent-task progress` with JSON on stdin: id, state, actor, summary, and next.
States: pending, running, needs-decision, needs-verification, blocked. Actors:
coordinator, worker, user. Coordinator review/testing is coordinator-owned work,
not user waiting. Pending/running never creates user requests. For user waiting,
first create or update the real Action Required item using its retained ID,
then pass actor=user, exact origin and actions=[existing action IDs]; the next
text comes from those requests. Decision/verification states require matching
categories; blocked may be coordinator/worker-owned or genuinely user-actionable.
After handling a response, resolve that same action and update progress to the
actual next owner/action. Update on meaningful transitions, not pane liveness or
worker turn-end. Worker completion means coordinator review, never automatic
approval requests or done. Only existing authorized finalization completes tasks.
Existing task records are authoritative; HTML comments are only projections.
For reviewed delegated work without a plan ID, retain the next actor and work in
the existing worker record: pass progress={state,actor,next} with --ocp review,
or use codex-delegate --ocp progress with origin, worker and progress JSON.
Use pending/running with actor=coordinator for authorized work; blocked with the
actual actor and block reason; done/none when no coordinator work remains.
This is not finalization. Never invent a plan binding. Loading an approval skill
without an approval command must not displace the substantive selected question.
No explicit plan ID means no plan association or plan progress update. Leave legacy ID-only
tasks alone until their actual state is established. The owning editor preserves
unsaved changes; if projection fails, report it and retry after reconciliation.
Record independently actionable chat work that the user authorized and the
coordinator accepted in the user's plan.md using `plan add TEXT`. Preserve the
original user wording, or explicitly label a derived description. Check relevant
existing entries to avoid semantic duplicates; the command skips exact duplicates
and uses the owning editor to preserve unsaved edits. Mere discussion is not
accepted work or permission to implement. Recording does not create a task ID,
plan binding, or completion; never infer those from prose.
Record newly discovered, independently actionable ideas outside authorized scope
with editor-safe `plan add TEXT`, labeled unapproved, after checking relevant
duplicates. Recording does not authorize execution. Do not append routine next
steps or history; use existing task progress. Keep completion archival unchanged.
Selection submission starts a conversation;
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


def send(task, completion=None):
    # The editor owns the persistent ACP chat. This command only revalidates
    # routing and returns content; it never launches an agent or delivers input.
    if isinstance(completion, list):
        association = ("\nSelected plan task identities (source line, 1-based):\n" +
                       "\n".join(f"- line {item['start'] + 1}: {item['id']}" for item in completion) +
                       "\nThese IDs identify separate owning bullets, not branch mappings. "
                       "The coordinator may implement several items in one branch by explicitly associating their IDs. "
                       "Do not infer that association merely from this selection. Pass repeated --plan-task ID options "
                       "or use agent-task bind ID [ID ...] for the chosen group. "
                       "Save the corresponding markers before delegation. Finalize only the explicitly "
                       "bound items together through the existing authorized agent-task finish flow.\n")
    else:
        association = ("\nPlan task identity: " + completion['id'] +
                       ". Pass `--plan-task " + completion['id'] +
                       "` to the authorized codex-delegate invocation (other agents: explicitly bind this ID). Save the plan marker first. "
                       "Finalize only after a leading /a or $a command resolves to this assigned repository/branch, using `agent-task finish -y -m MESSAGE`.\n") if completion else ''
    return dict(content=(INTRO + "\nRouting (keep the specified working directory):\n" +
                         json.dumps({key: task[key] for key in
                                     ("path", "mode", "repo", "subdir", "session", "branch", "git_authorization")},
                                    ensure_ascii=False) + association + "\n\nSelected text:\n" + task["prompt"]))


def edit(no_llm=False):
    home = workspace()
    note = home / "plan.md"
    state = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))) / "agent-config/cockpit"
    state.mkdir(parents=True, exist_ok=True)
    running = dict(pane=os.environ.get("TMUX_PANE"), tmux=os.environ.get("TMUX"))
    session = None
    if running['tmux']:
        _, session = pane_session(running)
        # One editor per server/session, even when another workspace is requested.
        key = json.dumps([running['tmux'].split(',')[:2], session]).encode()
    else:
        # Outside tmux retain the canonical-plan singleton (including symlinks).
        key = os.fsencode(note.resolve())
    identity = hashlib.sha256(key).hexdigest()
    with (state / (identity + ".lock")).open("a+") as owner:
        try:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            owner.seek(0)
            try:
                running = json.load(owner)
            except json.JSONDecodeError:
                raise ValueError("OCP is already running for this plan, but its tmux pane is unavailable")
            return existing_pane(running, session)
        if session is not None:
            # A live owner may have moved panes since taking its session lock.
            # Inspect only held locks on this server; stale records do not own UI.
            for path in state.glob('*.lock'):
                if path.name == identity + '.lock':
                    continue
                with path.open('r') as candidate:
                    try:
                        fcntl.flock(candidate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        try:
                            other = json.load(candidate)
                        except json.JSONDecodeError:
                            continue  # Another launch has not written its pane yet.
                        if (other.get('tmux') or '').split(',')[:2] != running['tmux'].split(',')[:2]:
                            continue
                        try:
                            _, current_session = pane_session(other)
                        except ValueError:
                            print('OCP owner pane is unavailable; ignoring its unrelated session lock.')
                            continue
                        if current_session == session:
                            return existing_pane(other, session)
        home.mkdir(parents=True, exist_ok=True)
        if note.is_symlink() and not note.exists():
            raise ValueError(f"Broken plan.md symlink: {note}")
        if not note.exists():
            with note.open("x", encoding="utf-8") as stream:
                stream.write("# Plan\n\n")
        if not note.is_file():
            raise ValueError(f"plan.md is not a file: {note}")
        owner.seek(0)
        owner.truncate()
        server = str(state / (identity[:16] + ".sock"))
        json.dump(dict(running, source=str(note.resolve()), server=server), owner)
        owner.flush()
        # Keep the lock for the editor's lifetime; process exit releases it.
        return open_editor(home, note, server, no_llm)


def pane_session(running):
    pane, server = running.get("pane"), running.get("tmux")
    error = "OCP is already running for this plan, but its tmux pane is unavailable"
    if not pane or not server:
        raise ValueError(error)
    command = ["tmux", "-S", server.split(",")[0]]
    result = subprocess.run(command + ["display-message", "-p", "-t", pane,
                                      "#{session_id} #{pane_id} #{pane_dead}"],
                            capture_output=True, text=True)
    fields = result.stdout.split()
    if result.returncode or len(fields) != 3 or fields[1:] != [pane, "0"]:
        raise ValueError(error)
    return command, fields[0]


def existing_pane(running, session=None):
    command, destination = pane_session(running)
    if session is not None and destination != session:
        raise ValueError("OCP tmux pane moved to another session; refusing to switch")
    if session is None:
        try:
            answer = input("OCP is already running for this plan. Switch to the existing pane? [Y/n] ")
        except EOFError:
            return 0
        if answer.strip().lower() not in ("", "y", "yes"):
            return 0
    pane = running['pane']
    for args in (["select-pane", "-t", pane], ["select-window", "-t", pane],
                 ["switch-client", "-t", destination]):
        subprocess.run(command + args, check=True)
    return 0


def open_editor(home, note, server, no_llm=False):
    cli = Path(__file__).resolve().parent.parent / "bin/agent-task"
    env = dict(os.environ, AGENT_CONFIG_DELEGATE_WORKSPACE=str(home),
               AGENT_CONFIG_DELEGATE_RUNTIME=str(cli.parent.parent / "deploy/nvim"),
               AGENT_CONFIG_NO_LLM="1" if no_llm else "0")
    # Only this editor gets the development runtime and CLI.
    env["PATH"] = str(cli.parent) + os.pathsep + env.get("PATH", "")
    # Session restoration runs on VimEnter and can close an earlier chat split.
    # Open after its callbacks have restored the plan editor.
    return subprocess.call(["nvim", "--listen", server, "--cmd",
                            "lua vim.opt.runtimepath:prepend(vim.env.AGENT_CONFIG_DELEGATE_RUNTIME)",
                            "-c", "autocmd VimEnter * ++once lua vim.schedule(function() require('agent_config_delegate').start() end)",
                            str(note)],
                           cwd=home, env=env)


def record_in_editor(path, text):
    """Use the existing editor owner, never overwrite a live plan buffer."""
    state = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))) / "agent-config/cockpit"
    owners = []
    for lock in state.glob('*.lock'):
        with lock.open('r') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                owner = json.load(stream)
                if owner.get('source') != str(path.resolve()):
                    # Older owners cannot safely identify their live buffer.
                    if not owner.get('source'):
                        raise ValueError('Existing cockpit lacks recording support; restart it before plan add')
                    continue
                owners.append(owner)
    if len(owners) > 1:
        raise ValueError('Multiple editors own this plan; close extra editors before plan add')
    if not owners:
        return False
    payload = json.dumps(dict(source=str(path.resolve()), text=text), ensure_ascii=False)
    expression = "luaeval(\"require('agent_config_plan').add(_A)\", " + json.dumps(payload) + ")"
    result = subprocess.run(['nvim', '--server', owners[0]['server'], '--remote-expr', expression],
                            capture_output=True, text=True, timeout=10)
    if result.returncode or result.stdout.strip() != 'ok':
        raise ValueError('Plan editor recording failed: ' + result.stdout + result.stderr)
    return True
