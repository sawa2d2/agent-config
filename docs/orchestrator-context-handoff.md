# Planner context handoff

Status: implemented on the development branch after explicit implementation approval,
including scoped notification inheritance. Coordinator review and merge/deployment
remain separate. No live session, installed configuration or provider was changed.
Compatibility baseline includes main `f590160` (cockpit spinner), `0fdfaa2`
(continuation reservations and explicit coordinator ownership), and `02da605`.
See [cockpit behavior](markdown-delegation.md) and [CLI handoff](automatic-handoff.md).

New Codex OCP branch delegation uses the requirements-based Managed/Detached
choice in [worker-owned delegation](worker-owned-delegation.md). Only confirmed
Detached execution is excluded from Planner renewal, actions and continuation;
policy selection alone is not a transfer. Mixed-mode successors inherit the
committed Managed scope, never later source Workers or their action waits.

## Measurement and trigger

[agent_config_usage.lua](../deploy/nvim/lua/agent_config_usage.lua) displays ACP
`usage_update.used / size` and optional cumulative cost. Handoff uses only finite,
nonnegative context values with positive capacity, from the current session and
latest successfully completed turn. Restored/out-of-turn updates, missing usage,
failed/cancelled turns and a newer turn without usage cannot trigger rotation.
ACP supplies no request ID on usage updates: association is by receipt during the
active turn. A provider delivering an old update during a later turn cannot be
distinguished; no stronger freshness guarantee is claimed.

Automatic nomination is opt-in with both `AGENT_CONFIG_AUTO_CONTINUE=1` and `AGENT_CONFIG_OCP_HANDOFF=1` at editor launch.
No installation or settings change is part of this implementation. The provisional
threshold is 80%; it is not a measured reserve. Handoff itself consumes context and
native compaction/exhaustion can happen first. Bob without usage stays disabled;
there is no transcript scraping, cost estimate, database fallback for handoff, or model polling.
Bob's separate winbar-only local DB snapshot is historical request usage and cannot
trigger handoff or supply a context limit.
The existing completion callback and loaded-plan 30-second checker reconsider
eligibility. A successor must observe fresh usage below 80% before another rotation;
this rearming is persisted across editor restarts.

## Gates and staged transition

[agent_config_handoff.lua](../deploy/nvim/lua/agent_config_handoff.lua) coordinates
[orchestrator_handoff.py](../lib/orchestrator_handoff.py) through
`codex-delegate --ocp handoff` JSON on stdin. Before beginning it requires a connected,
idle chat, loaded plan, empty visible/saved draft and empty queue. Requests, tool
orchestration (including permission waits), failed queue entries, open actions and
pending/sending/failed notifications block rotation. Active external workers may
continue. An explicit source-origin/shared-note binding is required. With user-authorized
association of that exact conversation and an existing shared note, submit
`{"op":"bind-task","origin":"/exact/origin.json","task":"FULL_SHARED_NOTE_ID"}`
to `codex-delegate --ocp handoff`. It validates the note through `agent-backlog path ID`
and persists its workspace/ID/path in `.actions/.handoff-task`. Existing bindings
cannot be replaced; no binding is inferred from worktree selection, tabs, workers
or plan IDs. An unbound origin fails closed, even when a global note is selected.
Plan IDs and shared-note IDs remain separate. The controller never creates/selects
a task or auto-binds another existing conversation. Only the exact newly staged
successor derives the same binding from its validated predecessor transition.

1. **preparing:** Freeze ordinary source submissions, notification claims and
   continuation. Enqueue only note preparation through the existing pinned FIFO.
   The [handoff skill](../deploy/skills/handoff/SKILL.md) saves the full goal,
   limits, evidence, assignment manifest and random transition marker in the
   existing original-root `.agent-tasks/` note.
2. **saved:** After successful completion, independently read back the regular,
   non-symlink note (maximum 1 MiB). Require changed bytes, exact nonce, unchanged
   origin binding/path and successful `agent-backlog check ID`; fsync the note and its
   directory before persisting its SHA-256.
   The Git check compares local recorded state, not remote push status. A prose
   assertion or file mtime is insufficient. Saving still works after a failed push;
   the skill must record that failure.
3. **staged:** Create a separate ACP chat using `session/new` in the same
   workspace/adapter. Require a distinct session ID and origin in the same routing
   directory. Retain source identity, buffer, history, route and drafts. This never
   invokes source `chat:clear()`, `<Space>ax` or the `<Space>ac` reset path. The new buffer's
   constructor-generated context labels are cleared synchronously before user input
   can occur; subsequent drafts are preserved and block takeover.
4. **acknowledged:** The [takeover skill](../deploy/skills/takeover/SKILL.md) performs
   inspection only: exact note, Git, assigned reports/reviews/actions, full goal,
   discrepancies and next actor/action. It submits the supplied structured JSON
   acknowledgement with exact transition/source/successor/digest/manifest and an
   actual summary, then ends its turn. Missing acknowledgement, changed note/Git,
   failed completion or changed source input prevents activation. The nonce/hash
   and summary establish protocol acknowledgement, not semantic proof of model review.
5. **active:** Recheck idle/input state, execution leases, actions, worker assignments,
   report/notification revisions and explicit plan records. Commit the active
   recipient before updating default/section routes or enqueuing continuation.
   Source remains retained and fenced. On restart saved routes resolve through
   the durable transition, including a crash before route projection.

Records live beside immutable origins in `.actions/.handoff`, `.predecessor` and
`.execution`. Writes use atomic replace, file fsync and parent-directory fsync;
creation of the parent directories follows existing state-storage conventions.
A routing-directory flock serializes transitions, notification/continuation claims
and execution leases. Every cockpit submission acquires a durable session lease;
completion releases it. Another editor cannot begin handoff or execute the same
session while leased. A crash leaves an uncertain lease, never an automatic resend.
This fences this client implementation, not arbitrary external ACP clients.

Changes to the shared worktree selector neither redirect nor invalidate this exact
note: preparation and takeover use explicit IDs for show/save/check. Binding/path
changes fail closed. Source, successor and later handoffs retain the same note.

Input revisions and drafts are rechecked before queued handoff sends and transitions.
Cancellation, plan unload or source closure cancels preparation. A draft entered
while a turn runs is retained; cancellation waits for completion/inspection before
execution leases can be discarded. A timeout or partial write fails closed. One
attempt per origin is retained, including failure; automatic retry is intentionally
absent. The existing manual reset is fenced during transition/retirement; ordinary
manual reset holds an execution lease across the RPC, remains separate and does
not acquire handoff acknowledgement. An inherited successor cannot be manually
reset until its original owner is explicitly recovered; reset would otherwise
strand the inherited notification recipient.

## Ownership and notification inheritance

The manifest enumerates each original origin, worker ID, repository and explicit
plan IDs, plus explicitly origin-owned coordinator plan tasks. Its fingerprint also
covers reports, delivery/review revisions and plan
records. No worker `ocp_origin`, `.workers`, `.actions`, task binding, approval marker
or finalization record is moved or rewritten. New independent work belongs to the
successor; inherited work retains its original owner.

[worker_notifications.py](../lib/worker_notifications.py) polls only the committed
recipient's own workers plus the enumerated inherited scope. Original source polls
and claims are fenced; foreign or newly added source workers are excluded. Claims
carry both original `origin` and active `recipient`, and record the delivery recipient.
Completion uses the same original worker/notification ID. A report arriving during
preparation either prevents activation or is delivered to the committed successor;
it is not removed. Sending/failed deliveries remain uncertain and are not retried.
Review still records the explicit reviewer separately from immutable provenance.

[work_continuation.py](../lib/work_continuation.py) applies the same scope, task binding
checks and recipient fence, preserving main's token-owned queued/sending reservation
protocol and successful-completion release. Handoff and recovery refuse pending or
uncertain continuation reservations; a queued reservation may expire under the
existing exact-token start check, while a sending reservation never expires. Preserved `uncertain` history still fences
handoff even after its separate inspection turn releases. The exact owner can use
the existing continuation claim/start path for inspection without transferring or
replaying the original operation; see [continuation recovery](markdown-delegation.md).
Coordinator-only work is limited to the enumerated explicit original owner/task
bindings; later source tasks are excluded. Changed inherited bindings stop automatic
work for reconciliation. Safe later ticks may continue unfinished work after a
successful completion; overlapping/uncertain sends are fenced, not silently replayed.
No exactly-once model/tool execution guarantee is claimed.

Open source actions prevent activation. Later inherited actions suspend successor
submission/polling; an already claimed notification may still record completion.
Actions and literal replies keep their original origin. To handle an inherited
human response, explicitly recover that source after stopping/reconciling the
successor; seamless action retargeting is not implemented. No merge authority is
transferred. Only the existing exact human command and marker workflow can authorize
merge; no automated prompt creates it. Worker completion never archives plan work.

## Recovery

Inspect the exact source ledger first. These operations accept JSON on stdin through
`codex-delegate --ocp handoff`; use actual origins/IDs, never derive them from tabs.

| Operation | Required fields and effect |
| --- | --- |
| `bind-task` | `origin`, explicit shared-note `task`: associate only this authorized unbound conversation with an existing note; no selector fallback or plan mapping. |
| `status` | `origin`: returns transition, predecessor, exact note binding, scopes, execution lease and allowed state. |
| `route` | `origin`: resolves committed successor, or recovered source, for saved-route restoration. Explicit action navigation still opens its exact original session. |
| `cancel` | `origin`, transition `id`, `error`: cancels a pre-active attempt. Source becomes eligible; staged successor stays fenced. It does not stop remote execution or discard its lease. |
| `abandon` | `origin`, `stopped: true`, concrete `summary`: clear an uncertain execution lease **only after** independently confirming that session stopped and reconciling effects/Git/delivery. Never use timeout alone as proof. During a separately claimed inspection this clears only the retained old lease, preserves the active inspection fence, and retains reconciliation evidence in continuation history. |
| `recover` | source `origin`, transition `id`, `successor_stopped: true`, concrete `summary`: after stopping/reconciling successor and releasing execution/continuation leases, fence it and restore source eligibility. Recover downstream transitions first. |

No recovery operation automatically stops a model, retries delivery, resolves an
action or mutates Git. Failed queue entries remain visible for existing explicit
queue cancellation/inspection. Source history is retained in-process and ACP
session storage; unsaved UI drafts after editor/process loss are not guaranteed.
An acknowledgement followed by failure never activates automatically. Activation
followed by projection/send failure remains authoritative and inspectable; do not
replay work blindly. Ordinary resume checks the durable route without creating a
replacement session on load failure.

## Verification and limits

Focused suites use disposable repositories/homes and fake ACP only:

```sh
python3 tests/test_orchestrator_handoff.py Handoff -q
python3 tests/check_handoff_controls.py
python3 tests/test_ocp_handoff.py Integration -q
python3 tests/test_work_continuation.py -q
python3 tests/test_worker_notifications.py Notifications.test_transition_and_delivery_errors Notifications.test_review_independent_of_delivery_and_origin Notifications.test_continuation_queue -q
python3 tests/test_agent_task.py Tasks.test_ocp_session_usage Tasks.test_saved_default_reset Tasks.test_ocp_tab_spinner -q
```

The filesystem suite covers durable note/digest/ack requirements, report/action/plan
races, scoped old/new exclusion, lease contention, partial-write failure, continuation
recovery, nested recovery/rearming, two-origin/shared-workspace note isolation,
coordinator-only scopes, missing inherited
bindings and unchanged provenance. The Neovim suite covers fresh versus missing/stale
usage, saved and live drafts, success, report arrival, missing acknowledgement,
`session/new` failure, retained source history and restart route recovery. These do
not establish provider persistence, actual model compliance, power-loss behavior,
macOS filesystem durability or a sufficient 80% reserve. Live provider checks,
installation and enabling policy require separately authorized follow-up.

Isolated mutation controls replaced recipient scopes with the old own-origin-only
behavior: both retired-source continuation and notification exclusion assertions
failed as expected. No production files were changed by these controls.

The note-scope old control loads `orchestrator_handoff.py` from `0a25ca9` in an
isolated fixture: it reproduces adoption of another selected task, while the
current implementation retains the explicit origin binding. No live origin/note
associations were created or migrated. Existing sessions require an explicitly
authorized binding before automatic handoff can begin.
