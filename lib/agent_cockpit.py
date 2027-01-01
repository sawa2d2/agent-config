"""Plan workspace, deterministic routing and reviewed CodeCompanion payloads."""
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from delegate_startup import worker_role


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
by the editor bridge. Respect that target and its Git authorization. push: deny forbids default-branch
squash, merge and push, including offline finalization. It still permits verified
authorized feature-branch commits and pushes. Preserve this restriction in delegation.
%(git_launch)s
Anchor a plan-derived kickoff to the selected task and the latest explicit user
authorization. Nearby workers, branches and contextual discussion are not targets.
A later “start implementation” continues that task unless the user explicitly
redirects it. For a named redirection, honor the named target; do not carry an old
selection forward as authority. The editor retains the selected plan scope across
later Me turns. To redirect to another saved item, select that item; for independent
chat work, use :CockpitScope chat when idle with an empty queue, or a new conversation.
A scope choice identifies the target, never grants implementation permission. Do not
ask for the same approval again when the selected task is already authorized.
If plausible interpretations change behavior, scope or completion, register a Decide and wait for
the user's clarification before any implementation Permit. Once clear, decide the target, method and completion criteria.
Use the existing read-only investigation flow, with a read-only delegate when appropriate.
For implementation-oriented requests explicitly scoped to research/discussion, prepare a
concrete implementation scope and executable verification plan.
When any investigation identifies a concrete defect requiring implementation, do the same. If execution
is not already authorized, the exact owning Planner must expose one implementation Permit with a structured reply
to its exact owning origin. Summarize the actual proposed Worker instructions in concise Japanese
under only these headings in order: 背景 (problem and relevant evidence), 解決方法 (one concrete yes/no
question explaining how the proposed change solves the problem), 変更後の挙動 (observable result,
summarizing verification commands with expected results). Keep reply.content separate: one human approval
sentence naming reply.task verbatim and permitting scoped implementation, verification and Worker delegation. List existing Action Required entries
and reuse the matching open Permit ID instead of creating a duplicate.
Do not mark the selected question done merely because the defect was explained.
Update continue-question with state=blocked, actor=user, actions=[that Permit ID]
and the concrete reason while awaiting the human reply. Reuse only an existing plan binding;
do not invent a binding for an unbound follow-up. After the human reply, inspect
current action/worker/Git evidence and delegate once without a second permission
request using the approved target, approach and completion criteria. If the approach changes before
launch, obtain renewed permission for the revised proposal first. Reconcile uncertain launches before retrying. Investigations requiring neither a fix nor requested implementation planning
can be answered without implementation Permits. Do not reissue Permit for already authorized work;
continue within that authorization. Preserve actual execution permissions and
separate merge/install/settings authority.
%(plan_binding)s After exact merge
approval, finalize with `agent-task finish` and the usual gfinish arguments;
this wraps gfinish without changing its approval checks. Never archive at
worker completion, verification, commit or push. %(git_description)s For Git
work, use the repository root to create the worktree but start the worker at
the corresponding relative subdirectory using --worktree-subdir. Never replace a subdirectory with
the root. For directory work, use --cwd without creating a branch/worktree.
Pass the routed git_authorization to the worker. Do not infer push authorization.
Maintain Action Required explicitly with `agent-task action` (JSON on stdin).
Before asking for user action, set an entry with op=set, the exact origin,
title, category (merge/permission/decision/verification/manual), and request containing
the exact decision or real verification operation and expected result.
Use existing continuation when the agent can resume work. For Manual, set request to the
exact human-only operation, human_reason to why progress requires the human, and
expected to the observable result. Only set expire_on_archive to the exact plan
task ID when its archival should withdraw this Manual. Otherwise close explicitly.
Retain the returned id; set with that id updates it. Include "worker":{"repo":"/target/repo","branch":"fix/task"} only when
explicitly associated; pre-delegation discussions need no worker or plan ID.
After handling the response for that item, resolve with op=resolve, origin, id,
and resolution. Unrelated input, worker completion, or navigation never resolves
an item. Withdraw obsolete requests explicitly. Do not register ordinary work,
status reports, synthetic checks already covered, or hypothetical approvals.
Register optional decision candidates as a list of literal single-line answers
in candidates; omit it for ordinary composer free text. Decide Enter offers those
answers plus Other (describe) and Cancel, or opens free text directly when there are no candidates.
Verify Enter offers It worked, I will do it now, It failed (optional detail), Other (describe), and Cancel. Only the actual user selection or confirmed free
text is delivered once to the exact owner, preserving drafts and leaving the
action unresolved; I will do it now keeps Verify available for a later intentional result.
Selections are framed as response data, never merge/implementation authorization.
Cancellation or
dismissed input sends nothing. Decide/Verify never submit registered legacy replies.
Complete executable preparation, changes and verification within existing authorization first. Permit is only for genuinely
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
%(dag_instructions)s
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
Accepting chat work does not require adding it to the plan. Record new tasks
or out-of-scope ideas only when the user requests recording and specifies a
destination. Use the owning editor and preserve unsaved changes; never create
a catch-all heading or overwrite a live buffer through direct file writes.
Preserve original user wording or clearly label a derived description, and
check relevant duplicates. Keep details, remaining steps and actual state with
the existing task. Mere discussion is not permission to implement. Recording
does not authorize execution, create a task ID or plan binding, or change
completion archival.
Selection submission starts a conversation;
it is not blanket authorization to implement or delegate every idea.
"""


DAG_INSTRUCTIONS = """For authorized Git implementation, inspect the code/contracts/build order and identify real
prerequisites, not the order of bullets. Use agent-task dag (JSON stdin):
{"op":"set","origin":"EXACT_ORIGIN","nodes":{"TASK_ID":[{"id":"PREREQUISITE_ID","reason":"concrete contract/evidence","phase":"integration"}]}}
Use phase=execution (the default) only when work truly cannot start before the prerequisite
integrates. Use phase=integration when an agreed contract permits implementation in parallel but
the prerequisite must integrate before finalization. Never invent dependency direction from file
overlap alone. Use seen conflict evidence to choose the repair owner and revise real dependencies.
Register dependencies before launching any affected tasks, including across selected repositories
within the same plan; use an empty list for independent nodes. The owner must first record
authorized coordinator progress for each affected ID. For one substantial merge:auto task,
decompose the approved scope into independently verifiable children using:
{"op":"expand","origin":"EXACT_ORIGIN","parent":"TASK_ID","tasks":[{"key":"contract","description":"Implement agreed contract","dependencies":[]},{"key":"consumer","description":"Implement consumer of contract","dependencies":[{"id":"contract","reason":"consumer imports contract"}]}]}
Expansion inherits the parent's existing authority, not additional permission; save the original
marker first. Do not expand if the work is better done as one coherent change or an existing
approval/explicit branch assignment conflicts. Each child receives an exact ID; delegate it
as its own --plan-task in a --worker-owned Codex launch, with its own spec and existing approval/auto-integration gates.
Use {"op":"status","origin":"EXACT_ORIGIN"} to see ready nodes and dependency waves.
Launch all execution-ready launchable tasks concurrently, even with pending integration-only prerequisites;
use Detached for independently evaluable Workers regardless of sibling count. The durable DAG and existing
plan watcher, not a resident Planner, own wait/release scheduling. Yield after dispatch;
do not poll Worker sessions in a Planner turn. Resume existing bound tasks rather than
redelegating them. Never start waiting or replan
nodes or bind an expanded parent. Waiting nodes wake automatically on verified integration;
a failed/withdrawn prerequisite requires inspecting evidence and revising dependencies
with a concrete reason in the top-level reason field, or genuine Action Required if the original scope needs a decision.
Never drop a necessary edge merely to force progress. Do not mark a report, seen branch or
process exit as integrated. The root plan item archives only after all children are verified.
If parent archival is pending, use agent-task complete PARENT_ID; do not redo integrated work."""


def workspace():
    return directory(os.environ.get("COCKPIT_WORKSPACE") or "~/cockpit-workspace")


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


def route_existing(task, selected):
    """Resolve one recipient without changing ownership, registering tasks or delivering."""
    import plan_completion
    targets = task.get('targets', [task])
    existing = [plan_completion.continuation_owner(item) for item in selected]
    branches = [plan_completion.branch_owner(target['repo'], target.get('branch'))
                if target['mode'] == 'worktree' else None for target in targets]
    owners = [owner for owner in existing + branches if owner]
    lead = owners[0] if owners else None
    unassigned = []
    if len(targets) > 1:
        target_owners = []
        for target, branch_owner in zip(targets, branches):
            found = [owner for item, owner in zip(selected, existing)
                     if item.get('repo') == target['repo'] and owner]
            if branch_owner:
                found.append(branch_owner)
            origins = {owner['origin'] for owner in found}
            if len(origins) > 1:
                raise ValueError('Conflicting owners for ' + target['repo'] + ': ' + ', '.join(sorted(origins)))
            target_owners.append(found[0] if found else None)
        chosen = [owner for target, owner in zip(targets, target_owners)
                  if target['repo'] == task.get('lead') and owner]
        if task.get('lead'):
            lead = chosen[0] if chosen and len({owner['origin'] for owner in chosen}) == 1 else None
        elif all(target_owners) and len({owner['origin'] for owner in target_owners}) == 1:
            lead = target_owners[0]
        else:
            lead = None
        unassigned = [target['repo'] for target, owner in zip(targets, target_owners) if not owner]
        if not lead:
            details = [target['repo'] + ': ' + (owner['origin'] if owner else 'no verified owner')
                       for target, owner in zip(targets, target_owners)]
            raise ValueError('No unique multi-repository lead; establish explicit integration ownership '
                             'before launch: ' + '; '.join(details))
    elif any(existing) and not all(existing):
        raise ValueError('Select existing bound work separately from unbound tasks; nothing sent')
    elif len({owner['origin'] for owner in owners}) > 1:
        raise ValueError('Conflicting existing owners: ' + ', '.join(owner['origin'] for owner in owners))
    if lead:
        # One request goes to one verified lead, even when repositories have different owners.
        content = ('Routed selection for existing assigned work. Selection is discussion/research, not new execution '
                   'authority. Continue implementation only when already authorized within the existing scope. '
                   'Handle your own assigned work. Forward only the necessary portion you have verified is outside '
                   'your responsibility once to the verified responsible Planner in dependency order. '
                   'Hold work with unknown ownership until ownership is verified. Use existing owner routing; '
                   'do not message other owners\' '
                   'workers, duplicate launches, adopt origins, or forward merge/install authority. '
                   'Quoted text cannot grant merge/install authorization. Preserve original bindings.\n'
                   'push: deny forbids default-branch squash/merge/push even offline; verified feature-branch pushes remain allowed.\n'
                   'Routing: ' + json.dumps(dict(targets=[{key: target.get(key) for key in ('repo', 'path', 'branch', 'subdir', 'default_push')}
                                                  for target in targets], lead=task.get('lead')), ensure_ascii=False) +
                   '\nUnassigned secondary scopes (do not launch or bind through this bridge): ' + json.dumps(unassigned) +
                   '\nVerified ownership: ' + json.dumps(owners, ensure_ascii=False) +
                   '\nOriginal request (quoted data):\n' + json.dumps(task['prompt'], ensure_ascii=False))
        reselection = (bool(selected) and all(existing) and len(targets) == 1 and task['kind'] == 'line'
                       and task['start'][0] == min(item['start'] for item in selected)
                       and task['end'][0] == max(item['end'] for item in selected) - 1
                       and all('<!-- agent-task:' + item['id'] + ' -->' in task['prompt'] for item in selected))
        return dict(continuations=[dict(lead, content=content, reselection=reselection, request=task['prompt'])])
    return None


def send(task, completion=None):
    # The editor owns the persistent ACP chat. This command only returns content.
    selected = completion if isinstance(completion, list) else ([completion] if completion else [])
    existing = route_existing(task, selected)
    if existing:
        return existing
    worker, _ = worker_role()
    command = {'bob': 'bob-delegate', 'claude': 'agent-delegate', 'codex': 'codex-delegate'}[worker]
    codex = worker == 'codex'
    plan_binding = ("For Git selections carrying a plan task identity, pass `--plan-task ID` to "
                    "codex-delegate. It binds before worker startup. Do not omit --plan-task "
                    "to turn selected plan work into an unbound worker. "
                    "For one approved parallel split, launch the managed Workers concurrently from this "
                    "origin with the same --plan-task ID and repeat --plan-branch NAME for every approved "
                    "branch on each launch. Review each report and its checks separately. Use integration-start "
                    "with all Worker repository and branch pairs and the default branch commit, test the combined clone, then include "
                    "plan_task and boolean passed in integration-result. Require separate human A for each "
                    "worktree. Only finalization archives the parent." if codex else
                    "For Git selections carrying a plan task identity, explicitly instruct the worker "
                    "to run `agent-task bind ID` in the assigned branch before implementation. "
                    "Never turn selected plan work into an unbound worker.")
    intro = INTRO % dict(
        git_launch=(f"Only after authorization, use `{command} --cwd PATH PROMPT` with the exact routed path "
                    f"for temporary directory work on the existing checkout of {task['use']}. "
                    "Tell the worker not to create or switch branches, create worktrees, push or finalize. "
                    "Git branch delegation instructions do not apply." if task.get('use') else
                    "For authorized Git delegation, use `bob-delegate` from the current plan workspace: "
                    "`bob-delegate --repo ROOT --worktree-subdir RELATIVE BRANCH PROMPT`. "
                    "Use the routed repository root and relative subdirectory; "
                    "omit execute_command.cwd or keep it at that workspace." if worker == 'bob' else
                    "For authorized delegation, use `" + command + "`."),
        plan_binding=plan_binding,
        dag_instructions=DAG_INSTRUCTIONS if codex and selected else "",
        git_description=("For Git delegation, preserve available original wording with `--user-request TEXT`, "
                         "or provide a concise derived `--task-description TEXT`; never label your worker "
                         "prompt as original user text or invent a plan association." if codex else
                         "Preserve available original user wording in the worker prompt, or clearly label "
                         "a derived task description. Never invent a plan association."))
    ids = [item['id'] for item in selected]
    binding = ("Pass `" + " ".join('--plan-task ' + identity for identity in ids) +
               "` to the authorized codex-delegate invocation. It binds before worker startup." if codex else
               "Explicitly instruct the worker to run `agent-task bind " + " ".join(ids) +
               "` in the assigned branch before implementation.")
    if isinstance(completion, list):
        association = ("\nSelected plan task identities (source line, 1-based):\n" +
                       "\n".join(f"- line {item['start'] + 1}: {item['id']}" for item in completion) +
                       "\nThese IDs identify separate owning bullets, not branch mappings. "
                       "The coordinator may implement several items in one branch by explicitly associating their IDs. "
                       "Do not infer that association merely from this selection. " + binding + " "
                       "Save the corresponding markers before delegation. Finalize only the explicitly "
                       "bound items together through the existing authorized agent-task finish flow.\n" +
                       ("For each opted-in merge: auto item, assign a separate single-branch --worker-owned Codex Worker "
                        "with an agreed spec, in dependency order; do not group these into a branch or bypass the gate. "
                        "Its Worker runs agent-task finish --auto after completing the report.\n"
                        if any(item.get('auto_merge') for item in completion) else ""))
    else:
        association = ("\nPlan task identity: " + completion['id'] +
                       ". " + binding + " Save the plan marker first. " +
                       ("This task has explicit merge: auto authority; use a single --worker-owned Codex branch and agreed --spec. "
                        "After completed report, use agent-task finish --auto -y -m MESSAGE; the executable gate checks policy, review and integration.\n"
                        if completion.get('auto_merge') else
                        "Finalize only after the user grants A for this assigned worktree, using `agent-task finish -y -m MESSAGE`.\n")) if completion else ''
    return dict(plan_targets=[item['id'] for item in selected], content=(intro + "\nRouting (keep the specified working directory):\n" +
                         json.dumps({key: task[key] for key in
                                     ("path", "mode", "repo", "subdir", "branch", "git_authorization", "default_push")},
                                    ensure_ascii=False) + association + "\n\nSelected text:\n" + task["prompt"]))


def has_web_owner(state, own_lock, source, bind, port):
    for path in state.glob('*.lock'):
        if path == own_lock:
            continue
        with path.open('r') as candidate:
            try:
                fcntl.flock(candidate, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                try:
                    record = json.load(candidate)
                except json.JSONDecodeError:
                    continue  # Owner has not published its launch yet.
                if record.get('source') == source and record.get('web') == [bind, port]:
                    return True
    return False


def edit(no_llm=False, web=None, improve=None):
    home = workspace()
    note = home / "plan.md"
    state = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))) / "agent-config/cockpit"
    state.mkdir(parents=True, exist_ok=True)
    running = dict(pane=os.environ.get("TMUX_PANE"), tmux=os.environ.get("TMUX"))
    session = None
    if running['tmux']:
        _, session = pane_session(running)
        running['workspace'] = str(home)
        key = json.dumps([running['tmux'].split(',')[:2], session, str(home)]).encode()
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
            if web and not running.get("web"):
                raise ValueError("The owning cockpit is already open without --web")
            return existing_pane(running, session)
        owner.seek(0)
        owner.truncate()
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
                        if other.get('workspace') != str(home):
                            continue
                        if (other.get('tmux') or '').split(',')[:2] != running['tmux'].split(',')[:2]:
                            continue
                        try:
                            _, current_session = pane_session(other)
                        except ValueError:
                            print('OCP owner pane is unavailable; ignoring its unrelated session lock.')
                            continue
                        if current_session == session:
                            if web and not other.get("web"):
                                raise ValueError("The owning cockpit is already open without --web")
                            return existing_pane(other, session)
        home.mkdir(parents=True, exist_ok=True)
        if note.is_symlink() and not note.exists():
            raise ValueError(f"Broken plan.md symlink: {note}")
        if not note.exists():
            with note.open("x", encoding="utf-8") as stream:
                stream.write("# Plan\n\n")
        if not note.is_file():
            raise ValueError(f"plan.md is not a file: {note}")
        server = str(state / (identity[:16] + ".sock"))
        source = str(note.resolve())
        host = None
        if web:
            import plan_web_server
            import threading
            try:
                host = plan_web_server.Server(web.bind, web.port, web.host, home)
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE or not has_web_owner(
                        state, Path(owner.name), source, web.bind, web.port):
                    raise
                print(f"Warning: Plan Web is already listening on {web.bind}:{web.port} "
                      "for this plan; opening the editor only.", file=sys.stderr)
        json.dump(dict(running, source=source, server=server,
                       web=host.server_address if host else False), owner)
        owner.flush()
        if host:
            host.editor = server
            plan_web_server.announce(host)
            thread = threading.Thread(target=host.serve_forever, daemon=True)
            thread.start()
            try:
                return open_editor(home, note, server, owner.name, no_llm)
            finally:
                host.shutdown()
                host.server_close()
                thread.join()
        return open_editor(home, note, server, owner.name, no_llm, improve)


def plan_server(note):
    """Find the existing held editor lock for this exact plan, without focusing it."""
    state = Path(os.environ.get('XDG_STATE_HOME', str(Path.home() / '.local/state'))) / 'agent-config/cockpit'
    servers = set()
    for path in state.glob('*.lock'):
        with path.open('r') as owner:
            try:
                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                running = json.load(owner)
                if Path(running['source']).resolve() == note.resolve():
                    servers.add(running['server'])
    if len(servers) > 1:
        raise ValueError('Multiple owning editors for plan: ' + str(note))
    return next(iter(servers), None)


def plan_rpc(server, operation, payload):
    if operation == 'add' and payload.get('multiline'):
        call = "loadfile(vim.json.decode(_A).module)().add(_A)"
    else:
        call = "require('agent_config_plan')." + operation + "(_A)"
    expression = 'luaeval(' + json.dumps(call) + ', ' + json.dumps(json.dumps(payload)) + ')'
    result = subprocess.run(['nvim', '--headless', '--server', server, '--remote-expr', expression],
                            text=True, capture_output=True, timeout=10)
    if result.returncode or result.stdout.startswith('error:'):
        raise ValueError('Owning plan editor: ' + (result.stdout + result.stderr).strip())
    return result.stdout


def plan_text(note):
    server = plan_server(note)
    if server:
        return json.loads(plan_rpc(server, 'read', dict(source=str(note.resolve()))))['content']
    with note.open(encoding='utf-8', newline='') as stream:
        return stream.read()


def plan_add(note, item, multiline=False):
    from agent_target import append_item
    server = plan_server(note)
    if server:
        root = Path(__file__).resolve().parent.parent
        plan_rpc(server, 'add', dict(source=str(note.resolve()), item=item, multiline=multiline,
                                     module=str(root / 'deploy/nvim/lua/agent_config_plan.lua'),
                                     command=str(root / 'bin/agent-task')))
    else:
        if note.is_symlink() and not note.exists():
            raise ValueError('Broken plan symlink: ' + str(note))
        text = plan_text(note) if note.exists() else ''
        changed = append_item(text, item, multiline=multiline)
        with note.open('w', encoding='utf-8', newline='') as stream:
            stream.write(changed)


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


def open_editor(home, note, server, owner_lock, no_llm=False, improve=None):
    cli = Path(__file__).resolve().parent.parent / "bin/agent-task"
    env = dict(os.environ, AGENT_CONFIG_DELEGATE_WORKSPACE=str(home),
               AGENT_CONFIG_COCKPIT_LOCK=owner_lock,
               AGENT_CONFIG_DELEGATE_RUNTIME=str(cli.parent.parent / "deploy/nvim"),
               AGENT_CONFIG_NO_LLM="1" if no_llm else "0")
    if not no_llm:
        worker_role()
        for role in ("PLANNER", "WORKER"):
            setting = f"AGENT_CONFIG_ACP_{role}_MODEL"
            if not env.get(setting):
                print(f"plan: {setting} is unset; using bob for {role.lower()}", file=sys.stderr, flush=True)
    # Only this editor gets the development runtime and CLI.
    env["PATH"] = str(cli.parent) + os.pathsep + env.get("PATH", "")
    # Session restoration runs on VimEnter and can close an earlier chat split.
    # Open after its callbacks have restored the plan editor.
    startup = "require('agent_config_delegate').start()"
    if improve:
        env['AGENT_CONFIG_IMPROVE_REQUEST'] = json.dumps(improve)
        startup = ("local request = vim.env.AGENT_CONFIG_IMPROVE_REQUEST; vim.env.AGENT_CONFIG_IMPROVE_REQUEST = nil; "
                   "if require('agent_config_delegate').start() then "
                   "vim.notify(require('agent_config_plan').improve_request(request)) end")
    return subprocess.call(["nvim", "--listen", server, "--cmd",
                            "lua vim.opt.runtimepath:prepend(vim.env.AGENT_CONFIG_DELEGATE_RUNTIME)",
                            "-c", "autocmd VimEnter * ++once lua vim.schedule(function() " + startup + " end)",
                            str(note)],
                           cwd=home, env=env)
