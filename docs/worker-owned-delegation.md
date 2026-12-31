# Worker-owned delegation

This specification records the authorized Planner/Worker architecture. It is a
target contract, not a claim that every path is implemented or live-validated.

## Scope and authority

For **new OCP Codex branch launches only**, the existing Planner automatically
chooses `--evaluation-owner worker` (Detached) when the Worker can evaluate and
iterate internally, or `--evaluation-owner planner` (Managed) when the Planner
must evaluate evidence, replan or coordinate multiple Workers. Supply a concrete
requirements-based `--orchestration-reason`. Difficulty alone does not select
Managed. This is judgment in the existing delegation turn, not another model
call or a keyword classifier. The launcher records `orchestration.mode`,
`evaluation_owner` and `reason` separately from confirmed `execution` ownership.
`--worker-owned` remains an explicit Detached compatibility option. Launches
without the new options retain legacy behavior. Do not migrate existing workers.
Claude, Bob, directory launches, agent-target and plan format remain unchanged.
This implementation task has no plan association.

Keep immutable `ocp_origin` provenance in the existing worker ledger. Execution
responsibility is separate: persist its exact route only after verified startup
and explicit worker acknowledgment. Require the existing explicit repository,
branch, worktree and optional plan identity, exact Codex thread and tmux endpoint.
The existing launch prompt and permissions are the immutable authority snapshot.
Never infer a transfer, duplicate a worker, or expand that authority.

## Planner and Worker responsibilities

In Managed mode the Planner retains existing scoped notifications/continuation,
requests reasoning only for actionable assigned work, and records a positive
goal outcome using the existing progress/answer-outcome/receipt paths. A finished
turn alone is not an outcome. No new monitoring model or state store is added.

The Planner retains requirements, design, delegation, pre-delegation actions,
`###`, manual clear, context renewal and handoff. After confirmed transfer it may
close. Transferred workers do not inherit Planner continuation or handoff and
their reports do not cause Planner model requests. Durable reports, revisions,
independent review and UI visibility remain available.

Merge, Permit, Decide, Verify and Manual actions go to the exact Worker. Reuse
the durable action records, revisions, claim/sent and resolution protocol and UI;
legacy owner routes remain unchanged. Only genuine human answers are delivered.
An explicit `A` grant, the existing exact scoped approval-hook marker and
runtime permission requirements still apply. Never synthesize or transfer a
marker. Ambiguous identity forbids sending. An unavailable Worker exposes an
exact recovery operation or an error without waking the Planner.

Actions and continuation share the same exact transport ownership guards.
Successful paste, a sent callback and turn end establish neither task outcome
nor permission. Uncertain delivery is not replayed.

## Continuation and recovery

Launch `AGENT_CONFIG_AUTO_CONTINUE=1 plan` for unattended Planner and Worker turns.
With any other value, the watcher sends zero turns, including after a Worker
reports completion. Manual action replies and completion notices still work.
When enabled, the existing plan-loaded timer scans every 30 seconds, including when the
Planner conversation is closed and after UI restart. The whole editor must be
open; no background daemon or LLM polling is introduced. Reuse the existing
state, snapshot, claim, start and release mechanisms, not a second store.

A single Planner origin can own any number of independently bound Workers.
Choose Detached per independently evaluable task, regardless of sibling count.
For dependent work use the existing task DAG rather than keeping Planner
turns running to poll Workers. The editor parks an idle resumable Planner ACP
connection (including Default) when the snapshot has no actionable coordinator
work, pending managed notification, uncertain delivery or reserved turn.
Its tab, exact session association, origin and 30-second plan timer remain;
active Workers, human actions and seen continue independently. Existing
drafts, queued input and active requests prevent parking. Explicit input or
navigation, an actionable coordinator/DAG item, or a managed notification
resumes the same ACP session, never a new one or replayed prompt. A transferred
task with a concrete authorized coordinator reconciliation step wakes its
owning Planner for that step without transferring Worker execution back.
The plan editor must remain open; this is not service supervision after
editor exit or machine reboot. Non-resumable ACP adapters stay connected.


For authorized unfinished executable work, busy waits and idle triggers the
exact Worker on that poll. A missing process is distinct from idle. Match exact
Worker process identity with the bound thread's lifecycle evidence to distinguish
busy, idle, disconnected and uncertain delivery. Recover the same session only
with sufficient evidence; otherwise expose the reason without Planner wakeup.
Preserve pause, withdrawal, human waits, send and lease protections and all
mandatory AGENTS liveness requirements. Keep the timer alive after work ends.

An unrelated malformed Worker registry entry reports its own diagnostic without
suppressing Managed plan restoration. Only positively identified transferred
plan IDs are excluded from that restoration. A successor sees only the Workers
in its committed handoff manifest; later source Workers' actions do not block it.

When a recorded process is gone, the diagnostic names the exact worktree, pane,
Codex home and `codex resume THREAD` command, including the recorded permission
flags when available. It does not launch a replacement
blindly. A resumed Worker may submit its running report with
`--ack-worker-ownership`. Recovery requires the old process to be absent, the
same immutable route, a report descended from the native process, matching
thread lifecycle metadata, and that process's independent exact `resume THREAD`
arguments. Only the process identity is replaced under the existing send lock.
Pending/uncertain delivery reservations remain intact; the watcher still needs
the submitted token and terminal turn evidence before releasing them. Changed
panes, ambiguous identity and unverifiable recovery remain actionable errors.

## Review and completion

Independent Reviewer judgment is optional for transferred Detached Workers.
When requested, review binds to the exact commit and report revision; stale
judgments remain historical. Software verifies Git, binding, checks and receipt
evidence where applicable. Managed Planner review remains unchanged.

Unless the confirmed saved plan explicitly opts into the automatic integration gate (see the merge approval documentation), the Worker requests exact human merge approval and rechecks evidence
before finalization. Reuse `agent-task`/`gfinish` finish-binding, finish-record,
finish-success/complete and complete-worker as applicable. Preserve editor-owned
plan/archive protection and receipt-only retry. Reports, push and branch
disappearance never archive work. Existing success and runtime permission
requirements remain unchanged. This development branch has no merge approval.

## Accounting

Reuse aistats Codex records with explicit Planner, Worker and Reviewer session
associations. Show request counts and weighted tokens per role and totals per
task completed through receipt plus archive. Unknown attribution and incomplete
work remain visible. Running reports cause zero Planner requests; confirmed
Detached reports also bypass Planner model delivery. In the originating Planner
tab, Action Required shows each Detached completion once with the branch, summary
and reported checks or constraints. Enter or `a` acknowledges that notice.
Acknowledgment changes only its read status. Managed terminal reports retain
the existing evidence-review obligation and scoped delivery.
`worker-usage` reports mode/policy and `completed_groups`, with
`per_completed_group` counts only after the existing receipt verifier and all
bound archives (or the unbound Worker archive) succeed. One delegation containing
multiple plan IDs is one completion group. Zero completed groups has a null
denominator result, never zero cost. Shared Planner attribution remains unknown;
per-role observed totals remain visible. This accounting does not claim a cost
improvement from incomplete or differently scoped runs.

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

Agree on each requirement and its observable outcome in the existing approval
flow. Both evaluation modes and explicit `--worker-owned` require `--spec FILE`.
See [spec format and scoped additions](../deploy/operations/delegation.md).
The Planner launches with `codex-delegate --spec FILE --evaluation-owner worker
--orchestration-reason 'Concrete internal evaluation requirement'
--ocp-origin /exact/origin.json [--plan-task EXPLICIT_ID] feature-branch
'authorized instructions'` for Detached (use `planner` for Managed).
The explicit compatibility flag `--worker-owned` also selects Detached. The origin
must be Codex. Directory launches reject orchestration options. The Worker reports from its
assigned worktree with `--report BRANCH running --ack-worker-ownership --summary ...`.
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
`editor_pid`. The enabled plan calls it every 30 seconds; `scan_only` only reads ownership.
`set_paused` persists pause for the transferred workers currently in that plan.
It checks exact task/binding/progress, repository registry and Git common directory,
branch, tmux server/pane tag/pane PID, native process PID/start identity, thread
metadata and terminal lifecycle. It rereads TODO revisions before sending.
Open actions wait, busy waits, expired unsent reservations can be reclaimed,
and incomplete/ambiguous lifecycle or changed identity produces a visible error.
A sent reservation releases only after the unique continuation token appears in
that thread's user message and the matching turn has ended. Ending a turn never
completes the TODO. A stopped/replaced native process is not automatically
relaunched or rebound; it exposes the exact recovery operation above, requiring
an independently verified resumed Worker acknowledgment.

Action `worker-send` reuses the existing action lock and pending/sent record.
The UI supplies genuine human text or the literal registered Merge/Permit reply,
with the exact execution route and current action revision. Both action delivery
and continuation call the same transport guard. Legacy Planner claim/sent is
rejected for transferred actions. A handled response still requires the Worker
to resolve the action; sending does not resolve it. An uncertain send is retained,
never replayed or silently cleared.

Optionally run `codex-delegate --ocp worker-review` with JSON
`{"origin":"/exact/origin.json","worker":{"repo":"/target/repo","branch":"fix/task"}}` from the assigned
repository after the completed report. A separate read-only Codex Reviewer
checks the committed change. Review records bind notification revision, HEAD,
verdict and Reviewer thread. Merge registration, delivery and finalization do
not require a current independent verdict, including when the human supplies
direct explicit approval without a Merge action. Exact approval syntax, the
trusted approval hook and marker, routing and duplicate-delivery guards remain
required. Reviewer runs persist an attempt and process identities;
a retry is permitted after recorded owner/reviewer processes have died. An
uncertain startup without recorded child evidence blocks duplicate review.
Failures and changed revisions remain visible; a new optional judgment requires
fresh review. Existing Reviewer/report history is retained.

Existing `agent-task`/`gfinish` still owns receipts and editor-safe archive writes.
The timer verifies receipt plus archive before saying done. Incomplete archive
recovery exposes `agent-task complete ID` or `agent-task complete-worker BRANCH` in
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


## Adaptive revision validation (2026-12-08)

The assigned baseline is `0403b368edef38b145ee3dcdcc37d686cba89472`, which
already includes opt-in Worker ownership. A pristine archive at
`/tmp/adaptive-baseline-x7qajxvy` reproduces the Managed scan suppression and
late out-of-scope action failures before production edits. The focused commands
are `python3 tests/test_worker_owned_delegation.py
WorkerOwned.test_scan_error_does_not_suppress_managed_watcher -q` and
`python3 tests/test_orchestrator_handoff.py
Handoff.test_late_uninherited_action_does_not_block_managed_send -q`.
Both pass after this revision. The missing-process recovery diagnostic also
failed on that baseline before its production fix (`baseline-recovery.log`).
The subsequent exact-resume watcher-to-send regression fails on baseline
(`baseline-reack.log`) and passes here, preserving an uncertain reservation
until independently observed delivery and terminal evidence permit continuation.
This last reproduction was made after the recovery implementation.

The existing real-model check,
`OCP_REAL_MODEL=1 python3 tests/test_worker_notifications.py
Notifications.test_real_continuation -q`, passed in 141.980 seconds: two independent
authorized research TODOs were answered in two automatic turns at the production
30-second cadence, inconsistent progress was reconciled, and a further 65 seconds
produced no request after positive outcomes. No task was archived. The captured
stdout still says 60 seconds because that process loaded the old description;
the timer and Lua fixture already use 30 seconds. The stale description is fixed.

A separate new native Detached launch retained at `/tmp/adaptive-live-pqx6iv69`
reached the genuine Hooks need review prompt and timed out waiting for startup.
No trust or human reply was manufactured; execution ownership is unconfirmed.
Manual action `929c3a8588de40f7aef514c305305da2` on the original owning OCP
requests human hook review in the isolated fixture. After any genuine trust
response, inspect the late startup evidence before further action; do not duplicate
the launch or infer confirmed ownership. This blocks native Detached post-change
continuation, mixed-mode renewal/restart, native resumed-process recovery and
human approval-hook delivery validation. Unit and dummy-process proofs do not
establish those live results. Merge/finalization was not authorized for this branch.

Recomputing prior native usage with this revision preserves 1/13/3 requests and
4,109/58,453/24,877 weighted tokens (87,439 total). The new hook-blocked run has
unknown role counts, not zero usage. Both have zero completed groups and null
completion-normalized cost. The retained `adaptive-usage.json` in each fixture
records this comparison; it does not demonstrate a cost improvement.

Focused post-change checks:

| Command | Observed result |
| --- | --- |
| `python3 tests/test_worker_owned_delegation.py -q` | 19 passed, including 100 consecutive timer-driven sends and exact resumed-process delivery fencing |
| `python3 tests/test_work_continuation.py -q` | 39 passed |
| `python3 tests/test_orchestrator_handoff.py Handoff -q` | 21 passed, including mixed-mode manifest/action isolation |
| `python3 tests/test_plan_completion.py -q` | 70 run, 8 skipped, success |
| `python3 tests/test_cockpit_actions.py -q` | 3 passed |
| `python3 tests/test_orchestration_policy.py -q` | 3 passed |
| `bash tests/run tests/test_codex_delegate.sh` | 1 passed after fixture correction |
| `/tmp/agent-config-bash32/install/bin/bash tests/test_codex_delegate.sh` | PASS with actual Bash 3.2 |

The Codex CLI fixture initially failed with `KeyError: completion` on both this
revision and pristine baseline. It relied on a removed workspace environment
override; the existing product uses `~/cockpit-workspace`. The fixture now uses
that directory under its disposable HOME. No product routing, plan format or
expected completion behavior changed. Independent read-only production review
found no concrete correctness defect. Python compilation and `git diff --check`
also passed. Detailed check logs are in `/tmp/adaptive-checks-20261208-075650`.

The supplemental `python3 tests/test_worker_notifications.py Notifications -q`
ran 12 tests: 2 skipped and 1 pre-existing reselection-fixture failure (9 passed).
The exact failing `Notifications.test_bound_task_reselection` also failed on
pristine baseline. Its arbitrary binding filename violated the existing
branch-derived binding check; after correcting that path it exposed older
expectations that another conversation would poll continuation rather than
forward the original request. The fixture now follows the existing routing
specification: owning reselection respects pause/human waits/busy, another
conversation forwards once to the verified owner, and the resulting question
is answer/investigate-only with the original plan/Worker association preserved.
The corrected exact test passed in 2.563 seconds. No product routing changed;
the other passing tests were not rerun after this fixture-only correction.
An earlier unqualified notifications run accidentally discovered the imported
TaskFixture suite and was interrupted (exit 130); it is not a passing check.
The real Managed test cleans its disposable sessions at teardown, so its usage
records were not retained and are not included in the cost comparison.
