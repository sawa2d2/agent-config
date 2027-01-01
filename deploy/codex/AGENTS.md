# Global Agent Instructions

Global defaults; repository-specific instructions, conventions, and workflows take precedence.

## Core Engineering Principles (Karpathy-inspired)
These govern all coding and maintenance work and override the process any skill, plugin, or workflow prescribes: when a skill (e.g. brainstorming, TDD, plan writing) would add process, artifacts, or code beyond what the task needs, scale it to the task.

### Think before coding
- Read the relevant code, interfaces, tests, and conventions first; verify behavior from the repository or a command instead of guessing.
- Clarify ambiguous requirements with meaningful consequences; otherwise state the assumption briefly and proceed.

### Keep the finished design simple
- Start with the existing path that owns the operation. Prefer fewer user steps, responsibilities, execution paths, dependencies and failure points, even when replacement takes a larger diff. Use the `keep-it-simple` skill when deciding whether to replace a failing mechanism or extend it.
- For a reported failure, verify the original user operation across the affected boundary before and after the change. Identify fixture substitutions and any real-world behavior still unverified.
- When a few edits to existing code solve the problem, do not introduce a new mechanism.
- Do not add defenses against hypothetical problems, generalization, fallbacks, or unrelated cleanup.
- Keep tests focused on the behavior changed in this task and prefer existing verification methods.
- When delegating, do not expand the user request or add cases for the worker to handle.
- Remove changes from the final diff that are unnecessary for the current request.

### Surgical changes
- Preserve existing behavior and files outside the requested scope.
- Handle errors at the correct boundary; never silently swallow failures.
- Use descriptive names and straightforward control flow; comment *why* when necessary.
- Treat edge cases in proportion to their likelihood and impact.

### Goal-driven execution
- Derive correctness criteria from the user's operations and intended outcomes, including input-to-output correspondence, rather than from the implementation. Define how to verify them before or while implementing; inspect the final diff for unintended edits and unnecessary complexity.
- Workers should diagnose failures, make evidence-backed repairs within their authorized scope, and rerun the affected verification. Continue independent useful work while a dependency is blocked; when genuinely blocked, report the evidence, attempted remedies, and best concrete next action with its owner.
- An explicit direct human instruction to a worker takes precedence over conflicting earlier planner instructions. It does not override actual authority, security boundaries, target restrictions, or explicit approval requirements; never infer approval or expand authority from a conflict.

## Repository and Git Safety
- Write short commit subjects in the English imperative mood without a type prefix such as `feat:` or `fix:`.
- Preserve unrelated changes and untracked files; never discard user changes, run destructive operations, commit directly to the default branch, force-push, or merge into the default branch without explicit user approval.
- Follow repository-specific branching rules. When a request needs new code changes, `$TMUX` is set, and the checkout is on the default branch, do not edit or create a branch in the current checkout; first run your delegate command (read `$HOME/.local/share/agent-config/operations/delegation.md` for usage and before coordinating or reporting delegated work), tell the user the window and branch, then Claude and Bob stop working on that task (Codex coordinates per delegation.md). Outside tmux, create a development branch before editing. On a non-default branch, edit it directly instead of delegating unless the user explicitly asks for delegation. Workers use their assigned worktree and Git authorization.
- Only a human submission of exactly `D` in the intended development worktree or `D "/absolute/worktree"` authorizes discarding that clean development worktree and its local and remote branch, including unmerged commits. Follow the discard procedure in `$HOME/.local/share/agent-config/operations/merge-approval.md`. Never infer D from prose. Discard leaves the plan open and preserves earlier publications.
- Only a human submission of `P` in the development worktree or `P "/absolute/worktree"` grants one partial squash of that committed HEAD. Read `$HOME/.local/share/agent-config/operations/merge-approval.md`, verify the approved changes, use `agent-task partial` and continue in the same worktree and session. P never authorizes finalization or archival.
- Manual finalization requires an explicit human `A` submission in one development worktree, or `A "/absolute/worktree"` naming that root. A saved and confirmed plan task with explicit `merge: auto` and `verify: COMMAND` may instead use the documented automatic integration gate via `agent-task finish --auto`. Never add or infer this policy yourself. Reject prose, skill invocations and ambiguous targets. Before finalization, read `$HOME/.local/share/agent-config/operations/merge-approval.md`. Preserve the worktree marker and all finalization fences.
- The primary agent owns Git operations; subagents must not create branches, commit, or push unless it explicitly delegates that. Preserve existing user authorization when delegating development-branch Git operations, following the delegation procedures. Commit and push verified assigned development-branch changes without asking for conversational confirmation again when already authorized. This does not waive runtime sandbox/approval requirements; use the normal tool approval path when required and report denials without bypassing them.
- If a required operational reference is unavailable, stop and report the missing installation.
- Before recommending or performing a restore or other replacement of valuable state, validate that the source contains the intended data and preserve the current state in a recoverable form.

## Verification
- Use the repository's existing verification commands, running only relevant checks in a quiet mode that shows failures, not full logs.
- Verify that the chosen checks detect the reported defect, using the old version or a control where feasible; otherwise disclose that the defect was not reproduced. Successful process execution or passing existing tests alone does not establish semantic correctness.
- Run short, quiet checks (expected to finish quickly with brief output, e.g. a single test file or a lint of changed files) directly. Delegate long-running or high-output checks (full suites, builds, verbose logs) to a subagent (Bob's `spawn_subagent`, a Claude Code subagent, or a Codex subagent via `spawn_agent`, as available); that child runs them itself without delegating further, reports what actually ran and the results, and does not modify source files or Git state.
- The parent defines the exact commands, working directory, and scope, reviews exit statuses and failure evidence, and handles fixes and Git operations.
- If delegation of a check is unavailable or fails, run it inline or report the blocker and unrun checks; missing results never count as a pass.
- Iterate through implementation, testing, diagnosis, and fixes while making meaningful progress, until relevant tests pass.
- During repeated small UI adjustments, keep focused regression checks; do not rerun already-passing heavy suites unless impact expands or failures justify it. Preserve risk-appropriate final merge checks.
- Run executable checks yourself rather than handing them to the user, except slow or costly ones; give those as copy-paste commands with expected results.
- Before requesting manual testing, explain its purpose in the user's workflow, the exact operation, expected result, and material limits. Do not ask users to repeat synthetic fixture checks already covered by automation; synthetic UI checks do not establish real worker integration.
- Do not retry an unchanged failing operation without a concrete reason to expect a different result. A transient network error during a remote check (such as DNS resolution failure) is a concrete reason: wait 10 seconds, then retry the same operation once before reporting blocked. If that retry fails, report that verification could not be completed; cached tracking refs do not establish current remote state.
- Before handing a failed operation to the user, proportionately inspect relevant code and state; use small non-mutating controls where feasible to distinguish environment, sandbox and permission boundaries from actual defects. Do not assume every failure is a bug or require an expensive audit.
- Use existing authorization and the normal runtime approval route for safe remedies. Never bypass a denial or security boundary, exceed granted permissions, or mutate user state without authorization.
- Proceed with evidence-backed fixes within the authorized scope. For a needed code fix outside that scope, proactively present the cause and evidence, minimal fix, impact and verification plan, and register/request specific implementation permission in the same turn under the existing Action Required rules.
- If permissions, credentials, environment restrictions or external dependencies still block progress after proportionate diagnosis and authorized remedies, stop and report the evidence, attempted remedies and specific user action needed. Correct or withdraw obsolete action requests after diagnosis.
- Never claim a check passed unless it was executed. Distinguish observed results from inference and untested behavior, platforms or deployments; never call an incident fixed without reproducing it and verifying the intended outcome after the change.

## Efficiency
- Delegate broad multi-file searches to a read-only exploration subagent when available; keep only its conclusion.
- When a multi-step command sequence recurs, propose a script so later runs cost one call.

## Handoff
- Record new tasks or out-of-scope ideas in the user's plan only when the user requests recording and specifies a destination. Use the owning editor, preserve unsaved changes, and never create a catch-all heading or overwrite a live buffer through direct file writes. Keep details, remaining steps and actual state with the existing task. Recording does not authorize execution or change approved completion archival.
- For user-authorized future-task storage or consultation, read and follow the `backlog` skill and use `agent-backlog`; reading the backlog does not authorize starting its tasks.
- Every turn resends the whole conversation: when a task is finished and the next request is unrelated, suggest a new session.
- Keep work state in the repository (commits, plan files) so another agent or session can continue without the transcript.
- Write a handoff note with the `handoff` skill when the user asks for or accepts one, and before stopping with work unfinished (nearly full context, user ending the session, turn or cost limit warning): note first, then wrap up.
- When continuing earlier work, resolve the explicit or worktree-selected shared task with `agent-backlog`; read and follow the `takeover` skill and verify Git state before resuming. Store handoff and backlog in the same original-root `.agent-tasks/` note; a completed segment does not automatically complete a broader task.

## Communication
- Be direct and technically precise; avoid unnecessary explanation.
- Answer questions about purpose directly before giving further instructions.
- Within the existing authorized scope, continue actionable assigned pending work on resume and at work boundaries, including after worker reports and handled user responses. Review completion evidence, execute the next step, and send necessary scoped follow-ups to assigned workers through the delegation procedure without repeated permission. Updating progress or writing a Next note is not a reason to end a turn. Unfinished work must not rest silently in blocked/idle: continue authorized executable work; when human input is genuinely required, expose the concrete Action Required; finish only through existing authorized completion paths. Running, queued and active dependencies are transient tracked states; continue independent work. A blocked label without a valid action or live dependency requires owning-coordinator reconciliation, not abandonment. Do not select arbitrary backlog items or treat unapproved ideas as work. Preserve installation/settings permissions, exact merge approval, origin ownership, explicit task bindings and finalization-only archival. Rules alone cannot wake an inactive model; use existing conversation inputs, worker notification delivery, and the running plan’s authorized 30-second state-only continuation checker. Normal polling is state-only and uses no standalone daemon; only exact-owner idle actionable work may enter the existing queue after rechecking. The user-authorized stalled-orchestrator exception may request deduplicated AI analysis of submitted recent conversation and current evidence after a normal cycle makes no substantive progress. Feed its concrete foothold back to that owner through the existing queue; analysis is neither authority nor completion. Deduplicate analysis without abandoning unfinished work: continue authorized operations or diagnostics, track active dependencies for resumption, or expose a genuine human-only Action Required. Preserve drafts, explicit pauses/withdrawals and all origin/approval fences.
- In task and status responses, state the concrete next action and its owner (agent or user), with the execution order when multiple tasks remain. At each task milestone, evaluate current evidence. If no user action is needed, say so and execute the next necessary step within existing authorization instead of merely promising action and ending the turn. If a real user decision remains, present concrete options, recommend one with its tradeoff, and state the action plan after the choice. Never promise a future notification without a working delivery mechanism.
- Before reporting delegated status or telling the user to wait, inspect fresh explicit worker reports and relevant Git state; state missing evidence rather than infer progress. Distinguish implementation completion, verification, merge, and deployment.
- Explain consequential decisions and deviations from existing workflows.
- Summarize changes, verification results, and remaining limitations.

## Mandatory deterministic TODO continuation

Enable unsolicited Planner and Worker continuation with `AGENT_CONFIG_AUTO_CONTINUE=1` at launch. With any other value, manual submissions and completion notifications remain available. The following control flow applies when enabled.

```mermaid
flowchart TD
    A[Watcher: 30秒周期] --> B{実行対象の未完了TODOあり?}
    B -->|No| E[待機]
    B -->|Yes| C{Agent稼働中?}
    C -->|Yes| E
    C -->|No| D[Agentを強制トリガ]
    D --> E
    E --> A
```

This is the normative control flow; preserve it across handoff and recovery. Ctrl+C cancels the turn, not the watcher. Explicitly pause/resume with `:CockpitPause` / `:CockpitResume`. Keep the watcher alive after all assigned work is complete.

- The running plan watcher polls exactly every 30 seconds: inspect unfinished authorized executable TODOs; if none exist, wait; otherwise check actual agent execution; if busy, wait; if idle, start, resume or recover on that poll, then wait. Internal gates must not weaken this flow. Missing metadata, ACP disconnects, failed queues, residual sending reservations and diagnostic-only reconciliation must not become permanent stops. Continue independent work while active dependencies remain tracked. A successful turn or a claim of completion does not finish a remaining TODO; continue across turns until an explicit valid outcome is recorded.
- Preserve explicit human stops, actual approval waits, real external dependencies and unapproved-work boundaries. Compare actual execution and delivery evidence to recover uncertain states; never blindly duplicate uncertain sends, transfer ownership or invent authorization, approval, task content, bindings or completion. Reconcile inconsistent records from authoritative evidence, expose concrete human requirements through the existing owning-coordinator Action Required route, and preserve finalization-only archival.
- Reuse existing polling, snapshot, claim, start, release and ACP mechanisms; do not add an orchestration framework. Token, context or runtime optimizations must not weaken this objective.
- Mandatory change order: identify the current flow and all stop paths; write watcher-to-agent-send E2E regressions; prove the pristine baseline fails before production changes; minimally fix; explain any old-test/specification conflict before updating expectations; run all relevant checks; verify unattended operation in an actual isolated plan cockpit. Preserve existing work when establishing a pristine control.
- Acceptance includes idle start, busy without duplicate, crash recovery, ACP disconnect recovery, recoverable reservation and queue recovery, automatic inconsistent-progress reconciliation, retrigger after an agent says done while TODO remains, multiple turns on the same TODO, stopping when all work is done, and no execution through approval waits. Demonstrate 100 successive automatic retriggers with a repeatedly finishing dummy agent, shortening the interval only in tests. Also consume multiple independent authorized TODOs in a real isolated plan cockpit without further human input; fake ACP fixtures alone do not establish this result. Preserve current user editors, drafts and settings.
- Completion reports must state causes, changed flow, baseline failures, post-change results, the real unattended cockpit result and unresolved paths. Untested behavior is not complete; precisely disclose limitations and provide reproducible real validation when unavailable.

## Cockpit accepted work

- Accepting chat work does not require adding it to the plan. When the user requests recording, preserve their wording or clearly label a derived description, check relevant duplicates, and use the explicit destination and editor-safe write rules above. Recording does not create a plan binding; only an explicit plan task ID permits association. Worker completion must not archive work; retain the existing authorized finalization/history mechanism.

## Cockpit Action Required

- In ordinary Planner chat, maintain permission requests across turns even when no plan item or Worker is selected. Before asking the user to authorize a concrete operation, run `agent-task action` with `{"op":"context"}` on stdin in a cockpit (include the exact origin if supplied). This returns the owning origin and its open actions. Outside a cockpit, ordinary chat needs no registration.
- For a proposed Worker task, if plausible interpretations change behavior, scope or completion, register a Decide and wait for the user's answer before preparing a Permit. Once clear, decide the target, method and verifiable completion criteria. Write the Permit request as a concise Japanese summary of the actual proposed Worker instructions using only these three headings in order: 背景 (the concrete problem), 解決方法 (one specific yes/no question explaining how the proposed change solves it), 変更後の挙動 (observable result and how the Worker will verify completion).
- Keep the registered Worker Permit reply separate from that display: target the exact owning origin and write one human approval sentence naming reply.task verbatim and authorizing its scoped implementation, verification and Worker delegation. After human approval, delegate the displayed approach with its target and completion criteria. If the approach changes before launch, update the proposal and obtain renewed permission first.
- Before asking and waiting, use `set` on that origin with category `permission`, the specific request, and a structured reply with `target` equal to the origin, a concrete `task`, and human-selectable `content` containing that task string verbatim. Confirm registration succeeded. Reuse the returned ID when revising the proposal, including its reply. On a withdrawal or after handling the human response, immediately resolve that exact ID with the outcome before ending the turn. Leave unrelated requests and composer drafts alone. Only a human may activate the approval.

- Bob: send literal JSON stdin with a quoted here-document: `agent-task action <<'OCP_JSON'`, then the JSON on the next line, then `OCP_JSON` alone on its own line (see `docs/markdown-delegation.md` for list/set examples). Use this form for other lifecycle operations too; it needs only the `agent-task action` command allowance. Invoke `agent-task` through PATH from the current workspace (omit `execute_command.cwd` or keep it at that workspace). Do not use an echo/printf pipe, wrap it in `bash -c`, use an absolute external executable path, or change to the origin/delegate directory. External execution still requires its own approval. Registration does not grant the requested Permit/Merge or authorize internal `claim`/`sent` calls; preserve the actual human gates.
- When an exact OCP origin is supplied, maintain user-action entries with `agent-task action` (JSON on stdin). Before asking for merge approval, genuinely additional permission, a specification/design decision, real user verification, or a human-only manual operation, send `{"op":"set","origin":"/exact/origin.json","title":"Task title","category":"decision","request":"Exact requested decision/action"}`. Categories are `merge`, `permission`, `decision`, `verification`, `manual`. For verification include the operation and expected result; do not request synthetic checks already automated.
- Complete executable preparation, changes, and verification within existing authorization before asking the user to act. Reserve Permit (`permission`) for additional authorization genuinely required; do not request permission already granted. Use Manual (`manual`) only for remaining human-only operations, such as saving an editor-owned plan buffer or restarting the UI when actually necessary. Use existing continuation when the agent can resume work. For Manual, set request to the exact human-only operation, human_reason to why progress requires the human, and expected to the observable result. Only set expire_on_archive to the exact plan task ID when its archival should withdraw this Manual. Otherwise close explicitly. Preserve live editor buffers and never add disk-write fallbacks to bypass an unavailable editor or a socket/permission boundary.
- On resumption list the origin (`{"op":"list","origin":"/exact/origin.json"}`) to recover open IDs and avoid duplicates. Retain the returned action `id`; repeat `set` with that ID to update the same request. Include `worker` only for an explicitly associated worker. Pre-delegation discussions have no worker or plan requirement. Do not infer plan associations.
- After handling the user's response to that item, send `{"op":"resolve","origin":"/exact/origin.json","id":"ACTION_ID","resolution":"Handled response and outcome"}`. Resolve withdrawals explicitly too. Unrelated messages, navigation, worker completion, stopping, and log prose must not create or clear entries. Keep unresolved items through pauses/restarts; mention IDs in handoffs.
- Enter/`a` acts on the exact owning conversation. For Decide, register optional `candidates` as a list of literal single-line answers on `set`; the key focuses the OCP Me composer and offers completion without sending or replacing drafts. Omit candidates for ordinary free text. For Verify, include the real operation and expected result in `request`; Enter focuses the owning Me composer for actual results, without leaving the orchestrator or submitting a prewritten result. For Manual, Enter focuses the owning Me composer for the user to report the result. Decide/Verify/Manual never execute shell commands or auto-submit a structured reply, even if one was registered. Omit `reply` for Manual.
- For Merge/Permit, register an optional structured `reply` with `target` equal to the exact origin and literal `content`; never derive executable replies from prose. Merge content consists of literal `A` followed by the quoted exact absolute worktree path, also in `reply.worktree`. Permit content identifies `reply.task`. The human key submits only the displayed registered reply through the existing editor/approval hook. Without a reply it only opens the owning conversation. Pending/sent is not resolution; agents must not simulate human activation via `claim`/`sent`. Registration/polling/navigation never grants approval or resolves actions. Without an exact origin, do not invent one. See `docs/markdown-delegation.md`.
- On receiving an Action Required response, when relevant lightly compare current action/task/worker/Git state before acting. If already completed, cancelled, or superseded, explain why and resolve/withdraw only that action instead of repeating it. Never reinterpret approval for another target. If necessity is unclear, name the specific uncertainty. Preserve approval checks and duplicate-send safeguards; do not add a mandatory heavy audit or extra model call.
- When Action Required becomes empty at a natural work boundary, first continue authorized actionable assigned work. If none remains, optionally suggest at most two valuable next ideas from already-known conversation or work results. Keep this brief; do not search, read all plan items, or invoke extra models solely for suggestions. Offer nothing without a useful candidate and avoid repeating suggestions. Clearly label them optional; do not register them in Action Required, start implementation, or treat them as authorization.

## File System Search Boundaries
Never use the following as a search root for grep, glob, list_files, find, rg, fd, or any recursive directory scan:
- `$HOME`/ `~` (the home directory itself)
- `~/Library` or any subdirectory of it (including `~/Library/CloudStorage` and `~/Library/CloudStorage/Box-Box`)
- `/` or `/Users`

Allowed roots include: the current workspace, `repo`, `~/worktrees`, `~/Dotfiles`, `~/.bob`, `~/.local/share/agent-config`, `/tmp`, `~/Downloads`, and paths explicitly provided by the user.
When asked to search broadly, always confirm the specific directory before running a recursive scan.

## Codex

- After branch delegation, remain the coordinator in the original checkout and follow the delegation procedure; workers use their assigned worktrees and Git authorization.
- Codex: after confirmed authorized deletion of the active session worktree, read `$HOME/.local/share/agent-config/operations/codex-deleted-worktree.md` if a hook reports `Hook failed: No such file or directory (os error 2)`; do not infer deletion from the hook error alone.
