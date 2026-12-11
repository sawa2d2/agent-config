---
name: inventory
description: Audit the current plan's assigned agent-task IDs by owning orchestrator, inspect their live cockpit state without changing it, and list Planner ledger cleanup candidates; mark only individually selected candidates done.
---

# Inventory

Produce a read-only audit of the current `plan.md` and its owning cockpit.
Inventory is observation, not authorization to resume, repair, reconcile, merge,
or archive anything. Preserve plan buffers, queues, drafts, approvals and settings.
Do not send messages, switch tabs, reconnect ACP, register origins, claim work,
update progress/actions, or start/pause watchers. Report discrepancies only.

## Establish the scope

- Resolve the current cockpit workspace and exact `plan.md` from the supplied
  context and existing editor/origin/task metadata. Do not choose a different
  plan from a global task list. If ambiguous, report that limit and ask which
  cockpit to inspect.
- Read plan content only with `PLAN_FILE=/exact/plan.md plan read`. It prefers
  the held owning editor's buffer, including unsaved edits, and otherwise reads
  disk. An inaccessible owner fails; do not bypass that failure with raw reads.
  The view omits heading subtrees marked by bare `ignore` inside `agent-target`
  and the literal `Inbox` and legacy `Uncategorized` sections before content reaches
  the AI. A heading named `ignore` alone remains visible. Never use `plan show`, raw file reads or `nvim_buf_get_lines` to obtain
  plan content for inventory. Read-only RPC may inspect exact buffer identity
  and its modified flag, but must not return excluded content. Do not load,
  save or replace buffers. Label the observed live/disk source explicitly.
- Build the visible task set from actual `<!-- agent-task:ID -->` markers on
  plan task entries, where ID is 32 lowercase hexadecimal characters. Include
  marked terminal, checked, withdrawn and pending entries still in this plan;
  their state is an audit result, not a scope filter. Ignore examples in fenced
  code, ID-less ideas, `agent-progress` comments without task markers, history,
  other plans and workers without an explicit binding to these IDs. Deduplicate
  repeated IDs and flag duplicate placement. An ID-less idea creates no task.

## Check configured paths mechanically

Run `PLAN_FILE=/exact/plan.md plan inventory` for a machine-readable path audit.
It uses the shared agent-target parser, tolerates surrounding field whitespace and
blank lines, and applies the same exclusions as `plan read` programmatically
before returning findings to the AI. It reports visible explicit `path`/`lead`
with its original source line (not the filtered view's line number),
`exists` and `directory` flags, including nonexistent paths. It prefers the held
owning-editor buffer; an inaccessible owner fails rather than silently using disk.
Report missing paths and non-directory targets explicitly, even when no marked
IDs exist. Do not create paths or repair configuration. This path audit supplements
the task/owner audit below; it does not select tasks or grant execution authority.

## Resolve exact ownership and evidence

Read only the identified records under
`${XDG_STATE_HOME:-$HOME/.local/state}/agent-config/plan-tasks/ID.json`.
Compare their `id` and `source` to the marker and current plan. Missing or
conflicting records remain visible as unknown; never invent an owner or binding.

Group by exact owning orchestrator origin and its workspace/adapter/ACP session,
not by task title, nearby pane, selected tab or the inventory caller. For unbound
plan tasks, inspect `continuation_origin`. For branch-bound tasks, verify the
recorded repository/branch binding and explicit worker `plan_task`/`plan_tasks`
association and `ocp_origin`, including the origin's `.workers` reference.
Cross-check `continuation_origin` when present. Use the existing installed
`operations/delegation.md` and repository `lib/plan_completion.py`
(`continuation_owner`) to understand the current schema if needed; do not call
mutation/reconciliation helpers. Follow explicit handoff evidence when present;
disclose conflicting or unresolved ownership rather than transferring it.

For each identified task, compare authoritative `progress` (state, actor,
summary, next, authorization/scope and action references when present) with its
plan projection and explicit worker reports/finalization evidence. Inspect only
the exact referenced Action Required records for category, open/resolved state,
request and owner. A worker report or process exit is not merge evidence. Flag,
for example, a finalized worker with stale running/blocked progress, a terminal
task still projected as pending, or a user wait whose referenced action is absent
or resolved. Report the evidence without fixing it or granting approval.

## Inspect the live cockpit

Enumerate the current owning editor's open cockpit conversations/tabs, including
idle tabs, and match their exact ACP identities to the owners above. Keep tabs
with no scoped task as brief cockpit context, never as additional task inventory.
Use read-only editor RPC and already loaded chat objects; inspect the installed
cockpit/CodeCompanion APIs if necessary. Do not call origin helpers that create
files or notification/continuation operations merely because they sound like
snapshots. Read existing state files directly when side effects are uncertain.

Distinguish these observations for each owner:

- **Orchestrator execution:** current request/tool execution versus idle, closed
  or unavailable. A live ACP process, open tab or last `running` report alone
  does not prove active execution or substantive progress.
- **Continuation transport:** observed watcher status/last check or pause,
  ACP connection/session, queue counts/states and any sending reservation/error.
  Existing `_cockpit.continuation`, `continuation_paused`, `sending`, `queue`,
  `current_request` and `acp_connection` can supply observations. Read queue
  metadata only; leave unsent drafts/private content untouched. A recent watcher
  observation is not proof the timer is still running. Mark inaccessible timer
  or transport evidence unknown rather than inferring health from task progress.
- **Workers:** exact associated report timestamp/status, finalized receipt and
  live process/pane evidence when available. Separate worker activity from its
  orchestrator's activity; pane presence alone proves neither progress nor done.

Report observation time and plan source (live buffer with modified flag, or disk
fallback). Present each owning orchestrator's live state followed by its exact
task IDs, recorded states/next actors and evidenced mismatches. Separate observed
facts from stale records, unavailable checks and uncertainty. State explicitly
when no visible marked IDs exist. Do not broaden the audit to excluded scopes
or suggest unrelated work.

## Planner cleanup candidates

Run `plan planners` for a read-only JSON audit of active entries in the exact
cockpit workspace's `planner-ledger.json`. Each entry reports its exact
adapter/session, origin, `_comment`, display name, finished-work `evidence`,
`deferred` reasons and `unknown` checks. `candidate` is true only when no reason
defers it. Unresolved actions, unfinished owned tasks or workers, execution
leases, continuation reservations, unfinished questions, handoff records,
unreadable records and conflicting ownership all defer. Done entries are omitted.

Disk evidence cannot show a live tab's current request or editor-local queue.
Inspect them read-only as above and defer an entry whose conversation is
executing, queued or unobservable. Present candidates and deferred entries with
their evidence and unknowns. Do not mark anything during the audit.

Only after the user individually selects an exact candidate, run
`plan planner-done ADAPTER SESSION` for that entry alone. It rechecks the same
evidence and refuses deferred or unknown entries, then updates only that entry's
state through the existing locked Planner ledger path. It does not close tabs,
delete history, change tasks, workers, actions, drafts or queues. Never select
candidates in bulk on the user's behalf.
