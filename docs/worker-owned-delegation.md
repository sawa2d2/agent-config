# Worker-owned delegation

This specification records the authorized Planner/Worker architecture. It is a
target contract, not a claim that every path is implemented or live-validated.

## Scope and authority

Enable this policy explicitly for **new OCP Codex branch launches only**. Do not
migrate existing workers. Claude, Bob, directory launches and legacy Codex keep
their current behavior. This implementation task has no plan association.

Keep immutable `ocp_origin` provenance in the existing worker ledger. Execution
responsibility is separate: persist its exact route only after verified startup
and explicit worker acknowledgment. Require the existing explicit repository,
branch, worktree and optional plan identity, exact Codex thread and tmux endpoint.
The existing launch prompt and permissions are the immutable authority snapshot.
Never infer a transfer, duplicate a worker, or expand that authority.

## Planner and Worker responsibilities

The Planner retains requirements, design, delegation, pre-delegation actions,
`###`, manual clear, context renewal and handoff. After confirmed transfer it may
close. Transferred workers do not inherit Planner continuation or handoff and
their reports do not cause Planner model requests. Durable reports, revisions,
independent review and UI visibility remain available.

Merge, Permit, Decide, Verify and Manual actions go to the exact Worker. Reuse
the durable action records, revisions, claim/sent and resolution protocol and UI;
legacy owner routes remain unchanged. Only genuine human answers are delivered.
Literal leading `/a` or `$a`, the existing exact scoped approval-hook marker and
runtime permission requirements still apply. Never synthesize or transfer a
marker. Ambiguous identity forbids sending. An unavailable Worker exposes an
exact recovery operation or an error without waking the Planner.

Actions and continuation share the same exact transport ownership guards.
Successful paste, a sent callback and turn end establish neither task outcome
nor permission. Uncertain delivery is not replayed.

## Continuation and recovery

The existing plan-loaded timer scans every 30 seconds, including when the
Planner conversation is closed and after UI restart. The whole editor must be
open; no background daemon or LLM polling is introduced. Reuse the existing
state, snapshot, claim, start and release mechanisms, not a second store.

For authorized unfinished executable work, busy waits and idle triggers the
exact Worker on that poll. A missing process is distinct from idle. Match exact
Worker process identity with the bound thread's lifecycle evidence to distinguish
busy, idle, disconnected and uncertain delivery. Recover the same session only
with sufficient evidence; otherwise expose the reason without Planner wakeup.
Preserve pause, withdrawal, human waits, send and lease protections and all
mandatory AGENTS liveness requirements. Keep the timer alive after work ends.

## Review and completion

Review is independent of report delivery, report revision and worker assertion.
Bind review to the exact commit and report revision. Software verifies Git,
binding, checks and receipt evidence where possible; an independent subagent or
short-lived Reviewer supplies judgment. Stale revisions require fresh review.

After review the Worker requests exact human merge approval and rechecks evidence
before finalization. Reuse `agent-task`/`gfinish` finish-binding, finish-record,
finish-success/complete and complete-worker as applicable. Preserve editor-owned
plan/archive protection and receipt-only retry. Reports, push and branch
disappearance never archive work. Existing success and runtime permission
requirements remain unchanged. This development branch has no merge approval.

## Accounting

Reuse aistats Codex records with explicit Planner, Worker and Reviewer session
associations. Show request counts and weighted tokens per role and totals per
task completed through receipt plus archive. Unknown attribution and incomplete
work remain visible. Ordinary Worker reports must cause zero Planner requests.

## Verification contract

Before production changes, map current flows and stop paths. Add focused
watcher-to-send E2E regressions and demonstrate failures against a pristine
baseline without discarding existing state. Explain any old-test/specification
conflict before changing expectations; preserve legacy coverage.

Run relevant focused suites and 100 successive automatic retriggers of the same
unfinished TODO with a repeatedly finishing dummy agent (shorter cadence only in
tests). Exercise idle, busy without duplicates, crash/disconnect recovery,
recoverable reservations and queues, inconsistent progress, retrigger after
claimed completion, multiple turns, exhausted work and approval waits.

Then validate an isolated real plan cockpit at full cadence with multiple
independent authorized TODOs, Planner closed, restart and approval/review/
finalization recovery where supported. Fake ACP fixtures are not live validation.
Report actual commands, baseline failures, post-change results, commits, live
results and blockers. Do not touch live plans, settings, drafts, installation or
merge while implementing this branch.

## Implemented interfaces and flow

Opt in with `codex-delegate --worker-owned --ocp-origin /exact/origin.json
[--plan-task EXPLICIT_ID] feature-branch 'authorized instructions'`. The origin
must be Codex. Directory launches reject this flag. The Worker reports from its
assigned worktree with `--report ID running --ack-worker-ownership --summary ...`.
The launch parent verifies that acknowledgment before committing `execution`.
The report must descend from the exact native Codex process in the assigned pane.
The ledger retains `ocp_origin`, `prompt`, `permissions`, `execution_policy`,
`execution_ack`, `execution.route` and explicit `role_sessions` separately.

The original flow was launch → durable report → notification claim → Planner
queue/ACP request → continuation/review → existing finalization. The original
continuation clock belonged to the conversation. Its stop paths were a closed
chat, missing/disconnected ACP, an in-flight queue/lease, a human wait, pause,
withdrawal, handoff and finalization. The new flow keeps legacy recipients on that
path, but moves the same clock to the loaded plan buffer. Transferred work uses
worker-indexed reservations in the existing origin action directory, sharing
reservation/start/release primitives with Planner continuation. Handoff and
transfer share the routing lock; transfer also holds the action/ledger locks.

`codex-delegate --ocp worker-tick` consumes JSON with `directory`, `workspace` and
`editor_pid`. The plan calls it every 30 seconds; `scan_only` only reads ownership.
`set_paused` persists pause for the transferred workers currently in that plan.
It checks exact task/binding/progress, repository registry and Git common directory,
branch, tmux server/pane tag/pane PID, native process PID/start identity, thread
metadata and terminal lifecycle. It rereads TODO revisions before sending.
Open actions wait, busy waits, expired unsent reservations can be reclaimed,
and incomplete/ambiguous lifecycle or changed identity produces a visible error.
A sent reservation releases only after the unique continuation token appears in
that thread's user message and the matching turn has ended. Ending a turn never
completes the TODO. A stopped/replaced native process is not automatically
relaunched or rebound; it remains a visible exact-identity recovery error.

Action `worker-send` reuses the existing action lock and pending/sent record.
The UI supplies genuine human text or the literal registered Merge/Permit reply,
with the exact execution route and current action revision. Both action delivery
and continuation call the same transport guard. Legacy Planner claim/sent is
rejected for transferred actions. A handled response still requires the Worker
to resolve the action; sending does not resolve it. An uncertain send is retained,
never replayed or silently cleared.

Run `codex-delegate --ocp worker-review` with JSON
`{"origin":"/exact/origin.json","worker":"EXACT_ID"}` from the assigned
repository after the completed report. A separate read-only Codex Reviewer
checks the committed change. Review records bind notification revision, HEAD,
verdict and Reviewer thread. Merge registration, delivery and finalization
recheck those bindings. Reviewer runs persist an attempt and process identities;
a retry is permitted after recorded owner/reviewer processes have died. An
uncertain startup without recorded child evidence blocks duplicate review.
Failures and changed revisions remain visible and require fresh review.

Existing `agent-task`/`gfinish` still owns receipts and editor-safe archive writes.
The timer verifies receipt plus archive before saying done. Incomplete archive
recovery exposes `agent-task complete ID` or `agent-task complete-worker ID` in
the exact repository; it never reissues merge. The implementation does not create
an approval marker. A native CLI without its trusted approval hook cannot use a
UI reply as a substitute for that hook.

`codex-delegate --ocp worker-usage` takes the same origin/worker JSON. It reports
per-role request/weighted-token measurements from aistats, explicit associated
sessions, completion status and group totals. Totals describe this delegation's
explicit plan group, not an invented division across its items. Missing records
and a Planner shared across several delegations keep attribution/totals unknown.
Failed and stale review attempts retain known Reviewer sessions; attempts without
an exact session keep Reviewer totals unknown rather than disappearing from cost.
Only a verified receipt and completed archive count as a completed task group.

## Validation record (2026-12-07)

The specification was written before production edits. Initial watcher-to-send
regressions failed on a non-destructive archive of pristine
`0ea19e538532dcd55e4f5c90242808a512431ca7` because `worker-tick` did not exist.
The focused suite uses a real isolated tmux server and real Neovim timer with a
dummy process/lifecycle writer; its timer alone produces 100 successive requests
for the same explicitly bound unfinished TODO at a shortened test interval.
These fixtures are not native Codex proof.

A separate actual native Codex 0.174.0 run used isolated HOME/XDG directories,
an isolated Git repository and tmux server, genuine credentials/model defaults,
and the actual plan cockpit without fake ACP. The launch explicitly acknowledged
ownership for Worker `718fd537cb6e4823accd0765fa7f4004`, thread
`01a25085-b8a3-7d02-ad7a-45fb5e26bdf0`. Two independent authorized plan items
created `alpha.txt` and `beta.txt` over separate turns. With the Planner closed,
the normal 30-second timer produced the first result after 35.6 seconds. After
closing/reopening the isolated editor, the same worker produced the second after
39.4 seconds. Exact-byte checks passed and the fixture committed
`b36301b80fe78505a8200c7123ed75583c8f1b73`. Independent Reviewer thread
`01a2508a-4f9c-73c3-a699-8a85f22fa1ef` approved that commit.

A further 65 seconds with a genuine open Manual action produced no model
requests: Planner/Worker/Reviewer counts stayed 1/13/3. The Planner's sole request
was the pre-launch probe; ordinary worker reports caused zero Planner requests.
Measured weighted tokens were 4,109/58,453/24,877 (87,439 total). Completion
correctly remained false: no merge or archive occurred. Actual evidence and logs
are retained under `/tmp/worker-owned-live-vj_r8pto/` (`phase1.log`, `phase2.log`,
`phase3.log`, `worker-result.json`, `usage-before.json`, `usage-after.json`). The
isolated worker's Manual action remains open; no human answer was fabricated.

The native CLI displayed a first-run hook-trust prompt. Validation chose
“continue without trusting”; it did not grant new trust. Consequently native
Merge/Permit approval-hook delivery, actual merge/finalization recovery and
native process reattachment were **not live-validated**. No merge of this
implementation branch, install, live plan/settings/editor modification or fake
human approval was performed. Fixture tests cover the corresponding software
gates and existing receipt paths; they do not erase these live-validation limits.

Legacy test instrumentation was updated to capture the timer when the plan,
rather than the chat, creates it; its behavior assertions were retained. Two
source-removal fixtures now copy the new runtime dependency. Four unrelated UI
failures (nil `_cockpit`, Bob resume and two selected-text auto-send assertions)
were reproduced against pristine HEAD and are not reported as fixed here.
The final notification/UI run also exposed the existing bound-task reselection
fixture's noncanonical binding path. The single-test pristine control reproduced
the identical `Plan repository/branch binding changed` failure; it was left
unchanged. The final run therefore has five baseline failures, not a green suite.

Focused executable checks:

- `python3 tests/test_worker_owned_delegation.py -q`: 16 tests passed (77.2 seconds).
- `python3 tests/test_work_continuation.py -q`: 39 tests passed.
- `python3 tests/test_plan_completion.py -q`: 68 tests ran, 8 skipped, no failures.
- `python3 tests/test_cockpit_actions.py -q`: 3 tests passed.
- `python3 tests/test_orchestrator_handoff.py -q`: 58 tests passed.
- `bash tests/run tests/test_codex_delegate.sh`: 1 suite passed.
- `python3 tests/test_worker_notifications.py -q`: 53 tests ran, 2 skipped,
  5 failures reproduced in pristine controls (431.7 seconds).
- Pristine control `python3 tests/test_worker_notifications.py -q
  Notifications.test_bound_task_reselection`: 1 test failed identically (5.2 seconds).

The additional Worker suite covers the two 100-retrigger checks, busy/idle and
missing process evidence, incomplete lifecycle writes, exact-route rejection,
expired leases, uncertain sends, pause persistence, human answer delivery,
withdrawal and progress reconciliation, stale review rejection, Reviewer process
recovery, and known/unknown role usage. No production Bash script changed.
