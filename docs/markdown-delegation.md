# Plan cockpit

New Codex OCP branch delegates use the existing Planner's requirements-based
[Managed/Detached policy](worker-owned-delegation.md). Evaluation responsibility
and its reason are recorded per delegation; confirmed Worker execution remains a
separate verified acknowledgment. Legacy and other-agent/directory routes,
agent-target and plan markup retain their existing behavior. Both modes reuse
the loaded-plan 30-second watcher, exact owner routing and existing completion
receipts; a failed Worker scan cannot suppress unrelated Managed restoration.

`plan` opens the existing CodeCompanion.nvim ACP client on the left
and the workspace’s `plan.md` buffer on the right. The ACP chat hides line numbers
and uses Ctrl+C in Normal, Insert and Visual mode to cancel a queued submission
or current response and return to Normal mode without closing the chat or
session. While idle it only returns to Normal mode; typed text is kept.
Ctrl+S submits a nonempty message normally. With an empty or whitespace-only Me input, Ctrl+S invokes `:CockpitQueueSendNow` for the oldest pending message; with no pending entry it does nothing. Submission immediately shows `Thinking...`, the first
ACP update changes this to `Processing...`, and completion, error or cancellation
clears activity. Submission and every incoming output update show the latest
output at the bottom, even after scrolling up to inspect earlier messages.
Closing either the plan window or the ACP chat also closes its companion and
exits Neovim when no other windows remain. The initial default conversation resumes
its saved default ACP session when that exact workspace and adapter association is
active in the Planner ledger. Otherwise it creates a new empty Default session.
A newer unrelated session cannot redirect worker notifications after restart.
Opening itself sends **no prompt**; pending worker notifications can submit through the existing FIFO.
Loading a saved session requires ACP `session/load`; a loading failure stops
explicitly rather than falling back to a fresh session. Startup does not discover
sessions through ACP `session/list`.

Select a sentence with `V` (or characters with `v`) and press `<Space>aD` in the plan buffer to
show `Delegate to current Planner? [Y/n]` on one command-line row. Enter or a
single lowercase `y` submits the selection to the currently open Planner's existing
FIFO; selection from another subsection does not switch conversations. If no Planner
is open, confirmation lazily opens the selection's section conversation through the
existing route. Cancellation leaves it closed; `--no-llm` still disables delegation. Existing bound
tasks still route to their exact owning conversation, retaining explicit task IDs.
Unsent drafts are preserved. `n`, Escape, Ctrl+C, `q` and other unrecognized keys
cancel without changing tasks or conversations.
Plan-buffer visual-mode `<Space>ad` asks `Clear context and delegate? [Y/n]` on one command-line
row without opening a split. Enter or a single lowercase `y`
starts an empty Planner ACP session, then submits the preserved selection through
the same delegation flow after session creation and configuration succeed. The
previous conversation stays live with its numeric conversation index suffix (for
example, `(1)`) for its existing Workers and exact notification
route; no handoff or old context is sent. A failed clear stops submission; `n`,
Escape, Ctrl+C, `q` and other unrecognized keys cancel without changing tasks,
section markers, or conversations. These buffer-local mappings preserve general Dotfiles mappings
outside the plan. Accepting the clear confirmation skips the optional full send
review even with `AGENT_CONFIG_DELEGATE_CONFIRM=1`; Plan `<Space>aD` also bypasses
it after its one-key confirmation. General mappings outside Plan retain their
existing routing and optional preview behavior.
Reselecting an already bound plan task checks its explicitly associated work in
its owning conversation through the existing continuation queue. Stalled work
requests reconciliation; active workers, explicit pauses, human waits and uncertain
delivery retain the existing protections. A task marker alone does not establish
a worker binding. Select bound work separately from new, unbound tasks.
Normal-mode `<Space>aa` toggles the chat; `<Space>a` is only a key prefix.
Native Neovim tabs show conversation names, a running `*`, and `+` for a fresh
independent conversation (`:CockpitNew`). Default, subsection and manual tabs all
keep OCP on the left and notes on the right. All tabs share the same notes buffer;
each retains its own ACP connection, history and unsent draft. New conversations
always create a new ACP session, including while another response is running.
Manual tabs do not create or register headings.

The left chat's sticky winbar shows the latest ACP session usage alongside activity:
`Ctx: used/size tok | Cost: amount unit`. Context is the provider's current-context
snapshot, not total session token consumption. Cost is the provider-reported
cumulative session cost, not a bill or remaining balance; its currency/credit unit
is preserved. Missing data stays `unavailable`, including before the first update
and after a session reset. Each conversation owns its own snapshot; updates do not
switch tabs, move editor focus, or enter chat history. No extra polling or model
requests are made for ACP usage.

Provider inspection: installed codex-acp 2.8.0 emits context used/size without cost;
claude-agent-acp 0.84.0 emits context and USD cost when available. The inspected Bob
2.1.0 ACP implementation does not emit usage updates (its schema recognizes them).
For Bob only, the existing connection/turn-completion boundaries also read
`~/.bob/db/bob.db` in SQLite read-only mode (`dev-db` for `NODE_ENV=development`).
`agent-task bob-usage` accepts JSON with the exact ACP `session` and `workspace`;
it requires `tasks.id = session`, a null `parent_id`, and matching `project_id`.
There is no newest-task search or cross-session fallback. The latest root assistant
message's `_meta.spend.contextTokens` appears as
`Ctx: N tok (last request; limit unavailable)` and `tasks.costs.cost` appears as
`Cost: N Bobcoins`. The latter is cumulative spend including subagents, not a balance.
Context is the last root request's measurement, not current occupancy, and can fall
after compaction. Missing/invalid measurements remain unavailable. These historical
DB snapshots do not participate in automatic context handoff. Separate tabs own
separate snapshots; late reads from a reset session are discarded. ACP updates,
when supplied, retain priority. No timer or extra model request is introduced.

Installed-source evidence (Bob 2.1.0, commit `8afc0007b`, npm `@ibm/bob/dist/bob.js`):
`newSession` returns `sessionId: t.runContext.taskState.rootTaskId`; `loadSession`
passes the supplied ID to `createSession`. `onSpend` persists task `costs`;
`spend` adds costs while replacing contextTokens, and records request spend on the
assistant message. `getRemainingCostBudget` subtracts `costs.cost` from `maxCost`.
The max-cost error labels these unconverted values as Bobcoins; `Jg` only formats
decimal places. Neither these fields nor the ACP schema verifies an account balance
or a context capacity, so `Coins: unavailable` remains and no limit is inferred.
For other adapters, resumed usage still depends on the provider replaying updates.
See the [ACP usage-update contract](https://github.com/agentclientprotocol/agent-client-protocol/blob/main/docs/protocol/v1/prompt-turn.mdx#session-usage-updates).

Focused regression: `python3 tests/test_agent_task.py -q Tasks.test_ocp_session_usage`.
Optional real-provider verification:
`python3 tests/check_bob_usage_live.py /absolute/path/to/installed/bob`.
The latter uses the installed Bob executable (not the settings-installing wrapper),
temporary HOME/XDG/workspace state and a copy of existing auth/license consent;
it submits one tool-free plan turn and compares the displayed usage with that exact
root task's DB rows. It requires working Bob authentication and provider access,
uses a real model request, and does not change live editors, drafts or settings.

A selection under a Markdown `###` heading opens/reuses that section's conversation
and visibly switches to it. A later heading of level 1–3 ends the section;
level 4–6 headings stay inside it, and fenced-code headings are ignored. Outside
such a section, selections go to the default conversation. Selections crossing
section boundaries are rejected. The selected text alone is sent.

On first selection, an unmarked heading gains `<!-- ocp:STABLE_ID -->`. Identity
is this ID plus the canonical notes document, independent of heading name or
position. Rename/move and select again to reuse the session/draft and update its
label. A short ID suffix distinguishes identical titles. Copied duplicate IDs
produce an error: remove the copied marker before selecting again. A clean
buffer saves the marker; existing unsaved changes stay unsaved. These identities
are separate from `agent-task` completion IDs; ordinary prose needs no task ID.
Section/session associations persist in the editor's state directory, scoped by
canonical document, OCP ID and adapter. After restarting, selecting a section
loads its exact existing ACP session and history, including after a heading
rename or move. It never substitutes the latest workspace session on a failed
section load. The original session workspace is retained. Tabs reopen on selection;
unsent drafts remain editor-lifetime only. Manual `+` chats have no section identity
and are not restored by section selection.

All sent and current Me sections have a dedicated light-gray background. The
current heading has a small input indicator; only its body is editable. Message
roles come from renderer boundaries, so Markdown headings/code in a message
cannot become history boundaries. Sending an idea is not blanket implementation permission.

In Insert mode, Up on the first line of the editable Me body recalls older sent
user messages in this conversation; Down on its last line moves toward newer
messages and restores the exact unsent draft and cursor after the newest item.
Other lines retain ordinary Up/Down movement. Recall stays editable and never
sends; use the existing submit key to send an edited recall. Edits to recalled
items are temporary while browsing; the original draft is retained until returning
to it or submitting/clearing input. Normal/Visual mode navigation is unchanged.
History comes from the current rendered conversation, including resumed ACP
sessions and FIFO messages after delivery; pending queue entries are not sent history.

The orchestration/delegation instructions accompany a submitted selection only.
No tmux pane is created to open the editor/chat. tmux is still needed for actual
downstream delegation.

Inside tmux, each workspace can open its own plan editor in each session, with
a separate lock and Neovim socket. From two panes in the same directory, run
`COCKPIT_WORKSPACE="$PWD/a" plan` in one and `COCKPIT_WORKSPACE="$PWD/b" plan`
in the other. Relaunching either workspace in that session focuses its live pane
without a prompt. Workspace directory symlinks resolve to the same cockpit.
Distinct workspaces can share a `plan.md` symlink target and still open separate editors.
After a pane moves to another session, launching its workspace in the destination
session focuses it. A launch in the original session reports the move. Outside
tmux, the resolved plan file identifies the singleton editor. Each editor still
supports independent conversation tabs.

## Run one improvement experiment

In the `plan.md` pane, place the cursor anywhere in a repository section
and press `Ctrl+s` in Normal mode. For example, in a section with an
`agent-target` path pointing at the agent-config checkout, the heading,
configuration block, blank lines and task lines all request `improve agent-config`.
No selection or typing is needed. Me keeps its ordinary chat submission.

From a shell, run `improve agent-config` with this checkout's `bin/` on
`PATH`, or run `bin/improve agent-config` from the checkout. The directory
name must match exactly one visible `agent-target` path in the plan.
The command uses the open editor's unsaved plan or opens the cockpit if
closed. A queue confirmation only indicates submission to the Planner.

The current buffer supplies the inherited target path. A missing path,
non-Git directory or temporary `use` target cannot start a cycle. The usual
section Planner routing (including section ID registration), branch ownership
and push restrictions apply. This sends no task text, creates no task binding
and grants no implementation permission.

The Planner investigates one problem in how agents discover, implement or
evaluate improvements. Before changing anything it records the comparison
and acceptance criteria in chat and measures the baseline on the original and
an independent task. Normal Worker permissions apply. Review the conversation
and any Worker reports for both comparisons, quality, human corrections,
required approvals and available token usage. No candidate or a failed comparison
ends the cycle with evidence. A supported proposal still needs human review.
Success in later cycles remains unknown on the first run.

`python3 tests/test_agent_task.py Tasks.test_improve Tasks.test_improve_cli -q`
checks Ctrl+s and shell delivery
with headless Neovim, CodeCompanion and a fake ACP peer. It does not run a
candidate or evaluate model adherence.

## Start with a small note

See [the short sample](markdown-delegation-sample.md). No configuration block
is needed for a conversation. Optional `path` sets the eventual worker's
working directory; the orchestration agent stays in the cockpit.

Set `COCKPIT_WORKSPACE` to select the workspace. When it is unset or empty,
the workspace defaults to `~/cockpit-workspace`. Use an absolute path or a path
beginning with `~/`. Export the variable in shells running
`plan` and `agent-task` to use the same plan, completion history and Action Required status.
For example, to use an existing cloud note in a custom workspace:

```bash
export COCKPIT_WORKSPACE="$HOME/my-plans"
mkdir -p "$COCKPIT_WORKSPACE"
ln -s "/absolute/cloud/path/my-plan.md" "$COCKPIT_WORKSPACE/plan.md"
plan
```

Run the symlink command only when `plan.md` does not already exist. Existing
notes are preserved; a broken symlink fails explicitly. Without a note,
`agent-task edit` creates a minimal `plan.md`. The `plan` CLI now belongs to
agent-config, alongside editor/chat startup and selection delivery. `plan show` and `plan path` keep their existing behavior.
`plan read` prints a view excluding each heading subtree whose `agent-target`
block contains a bare `ignore` directive and the literal
`Inbox` section, without editing the source. `plan inventory` emits JSON
with each visible explicit target `path`/`lead`, original source line, existence and directory status;
missing paths remain visible. Both use the shared selection parser and prefer the
owning editor's current buffer. Inventory applies the same subtree exclusions
before emitting findings; the inventory skill consumes `plan read` instead of
raw plan text so excluded scopes do not reach the AI. Retained headings and source
content are unchanged. `plan show` still prints the exact saved file.
`plan add "task text"` appends a plain bullet under `Inbox` (creates that
heading if absent). Existing `Uncategorized` sections remain excluded and accept
additions; having both headings is ambiguous and prevents adding. With an owning
editor it preserves dirty buffers without saving; clean buffers save through that editor. An inaccessible owner is an error,
never permission to overwrite its file. `PLAN_FILE` overrides these operations;
editing rejects an override pointing at a different note.

`plan add` without an argument opens terminal input: Ctrl-J inserts a newline,
Enter submits, and the entered text is printed to stdout after a successful add.
Continuation lines are indented under the new bullet.

Git selections touching a top-level plain `- task` or unchecked `- [ ] task` plan item carry an explicit plan
task identity. On submission the editor appends `<!-- agent-task:ID -->` to that
item, preserving its text and children. A previously clean plan buffer saves
the marker; existing unsaved edits remain unsaved. Save those edits to retain
the identity after editor exit. Continuation text, nested bullets and partial selections
retain the owning top-level item's ID and whole subtree boundaries; only the selected
text is sent. Adjacent top-level bullets remain separate tasks. Arbitrary prose
and directory work are not automatically associated with a task. A selection crossing
eligible bullets carries a separate ID for each owning bullet, in source order.
The `completion` metadata remains an object for one owner and is an array for
multiple owners; the selected text and its boundaries stay unchanged. IDs do
not establish branch mappings: explicitly associate a task with its authorized
worker before delegation. The coordinator may implement several items together
and explicitly associate their IDs with one branch. Sending items together never
creates that association; finalization cannot archive unassociated items. The selected item's originating
canonical plan path, `DONE_FILE` destination (or `done.md` in the workspace), repository and
editor address are retained under the existing XDG state directory. No whole
plan snapshot is stored. IDs distinguish even identical task text.

When delegation is authorized, use the exact ID delivered with that selection:

```bash
codex-delegate --repo /target/repo --plan-task ID --worktree-subdir . fix/task "Explicit authorized prompt"
```

Keep other target subdirectories in `--worktree-subdir RELATIVE`. Save the plan
marker before launching; an unsaved/missing marker is rejected before worktree
creation. The delegate binds the ID to the created branch before worker startup,
and includes it in its durable task report. Explicit prompts do not disable this
option. No latest-selection lookup or prose matching is performed. Directory
mode rejects `--plan-task`; it grants no Git authorization. Other delegate types
still require explicit `agent-task bind ID` in the assigned branch. This
explicit association is stored in the repository's shared Git metadata and
survives worktree deletion. Repeat `--plan-task ID` to delegate multiple explicitly
chosen IDs to one branch, or run `agent-task bind ID1 ID2` in the assigned branch.
Binding adds only the supplied IDs to the existing association; retries reuse
them. Binding an item to a different repository/branch fails. This does not grant
merge permission. The worker ledger retains `plan_task` as the first ID for
compatibility and `plan_tasks` as the full explicit list.

For a headless launch, inspect `codex-delegate --repo /target/repo --status BRANCH`.
Only `failed_stage: before_prompt` proves the Worker failed before the initial
prompt was released. Fix the cause and run
`codex-delegate --repo /target/repo --retry BRANCH` outside tmux. Concurrent
attempts cannot consume the same failure twice. See [Codex Remote](../README.md#codex-remote)
for noninteractive progress, follow-up and permission commands.

If tmux session or server lookup failed after binding and before pane creation,
inspect the Worker with `codex-delegate --repo /target/repo --status BRANCH`.
Retry from the original tmux server with
`codex-delegate --repo /target/repo --retry BRANCH`. For a split, use the
original pane. Retry reuses the worktree, binding, origin, spec and saved launch
options. For older records without options, confirm the original launch used
a new window, worktree root and default model before retrying. Only exact
five-second session ID or server PID lookup timeouts qualify. Run from the
coordinator pane in the intended session after a restart. Old pane IDs can
be reused. For a PID timeout the current server PID must match TMUX and the
coordinator session ID must match the recorded target.
Sent, already claimed and ambiguous attempts cannot be retried.

When the user explicitly corrects an unbound task's target repository, preserve
its ID and source with `agent-task retarget ID /correct/repo`, then launch
`codex-delegate --repo /correct/repo --plan-task ID fix/task "Authorized prompt"`.
Inspect `agent-task list` first to confirm the explicit ID. Retarget rejects bound
or merged tasks. Re-selection never silently changes the stored repository;
update the plan's routing block explicitly if future selections should use it.

After the user sends a worktree-scoped `A` grant, the finalizer uses normal
`gfinish -y -m "branch summary"`, with its usual return to the primary worktree.
The integrated dotfiles gfinish asks `agent-task finish-binding` for the explicit
anchor ID before merging, preserving the installed gfinish interface. Its
callbacks resolve all explicitly associated IDs through durable records. After
the default-branch push succeeds (or local merge succeeds
in explicitly authorized offline mode), it calls
`agent-task finish-record ID refs/heads/DEFAULT MERGE_SHA` before any feature
cleanup. This durably records the actual squash commit, its parent and feature
commit after checking repository/binding identity, default-branch reachability,
and the squash result tree against Git's merge of the parent and feature.
Recording does not archive or remove the binding. Recording errors stop cleanup
and print a command to retry recording. `agent-task finish-success ID` archives
only after full success. If later cleanup fails, `agent-task complete ID` can
recover archival using the receipt without rerunning the merge. Every associated
item must have the same verified receipt before archival starts. If archival
stops partway, completed items and receipts remain durable; retrying with any
associated ID completes the group without duplicating history. The binding and
worker finalization remain pending until all associated items are complete.
Approval-marker validation remains in gfinish. Cancellation, failed merge/push,
worker completion, checks, commits and pushes do not archive anything. Without
agent-task installed, or without a binding, gfinish continues normally; a present
helper's errors are not treated as absence.

Land agent-config before dotfiles; deployment is a separate authorized operation.
During staged deployment, use `agent-task finish` with older gfinish (including
the older post-success-only callback). The wrapper captures the feature commit
and local refs before invoking gfinish and verifies the resulting squash before
recording/archiving. Direct older gfinish cannot supply this evidence and fails
with guidance to use the wrapper. Older gfinish cannot record before cleanup,
so cleanup-failure recovery requires the matching new dotfiles implementation.
With the new implementation the wrapper is also idempotent. Never manufacture
approval markers or infer a merge from branch disappearance alone.

Completion uses the owning cockpit editor when it is open, including after
reopening the cockpit. It preserves unrelated content and unsaved edits in both
plan and done buffers, saving their existing edits automatically during completion.
Before changing or writing either file, it preserves both disk and buffer content
in a private `before.json` under
`$XDG_STATE_HOME/agent-config/plan-tasks/editor-snapshots/` (default
`~/.local/state/agent-config/plan-tasks/editor-snapshots/`). Disk conflicts and
write failures stop completion visibly without forced overwrites; errors include
the recovery snapshot path. Reconcile disk conflicts in the owning editor before
retrying. A partial save retains the merge receipt and can be retried without
merging or appending the task twice. When the
editor is closed, completion uses the saved task marker. A missing or duplicated
marker fails safely. If archival fails after a successful merge, the error prints
`agent-task complete ID` for an archival-only retry; never merge again just to
retry archival. The task ID in done prevents a repeated append, and conflicting
content from a partial move is retained for explicit reconciliation. Existing
branches without an association cannot be recovered from similar text or branch
names; select and bind the intended item before finalizing. `agent-task finish`
also permits unbound branches without moving any plan item. `agent-task list` lists persisted IDs, original plan/done
paths, branch bindings and receipts after chat clear or restart. Inspect the
explicit ID; listing does not select a task or authorize any operation. A normal
cockpit restart reuses the plan's socket path, so completion still reaches live
unsaved buffers. No conversation memory is required. `DONE_FILE` is captured at
selection time and defaults to `done.md` in the selected workspace, even when `plan.md` links elsewhere.


Completion timestamps include the local UTC offset. To migrate pending registrations using the
former `~/e/done.md` default (including its resolved Cryptomator location), run
`agent-task migrate-history`. For a specifically configured former history, run
`agent-task migrate-history /absolute/old/done.md`. Set `DONE_FILE` only when
intentionally migrating to an alternate destination. Migration copies existing
history before retargeting pending records, retains each source, and backs up an
existing target before appending. Repeating migration does not copy the same
history twice. Unrelated explicit destinations remain unchanged.

For delegated work without a plan ID, finalize with `agent-task finish` after
explicit `A` approval. Its explicit launch association and verified squash
receipt produce a worker history entry after successful gfinish, without reading
or removing a plan item. Direct gfinish's plan-only hooks cannot record unbound
workers. Reports, commits and pushes never append completion history. If history
writing fails after finalization, retry `agent-task complete-worker BRANCH`
from that repository. This also recovers an explicitly finalized unbound worker;
recovery entries carry the current recording timestamp and state that the
historical completion time is unknown. Worker identity prevents duplicate entries.

Plan-origin entries retain the selected item's wording and `agent-task:ID`.
Unbound worker entries explicitly say `delegated work (no plan linkage)` and use
`agent-worker:ID`; their receipts do not prove completion of a plan item.
At branch launch, pass `--user-request "Original user wording"` only when that
wording is actually available, or `--task-description "Concise task summary"`
for a coordinator-written summary. These mutually exclusive options persist in
the launch ledger; neither creates a plan association. Summaries are labeled
`delegation summary`, never presented as original user text. Without either
option, history uses a labeled `delegation prompt excerpt` from the stored prompt;
old records without a prompt explicitly say the description is unavailable.
History descriptions occupy one line, capped at 200 characters with truncation
explicitly labeled. Receipt evidence and timestamps remain separate and intact.

## Optional target fields

| Field | When omitted |
| --- | --- |
| `path` | Cockpit workspace, independent of Neovim's `:pwd` |
| `branch` | Orchestration agent chooses when delegating new Git work |
| `use` | Follow normal path routing |

For temporary work in an existing checkout, select the task under the heading below.

````markdown
# Documentation
```agent-target
path: ~/src/project/docs
use: feat/review
```

## Notes
Check the links in the draft.
````

The preview shows the checked-out branch and the resolved `docs` directory
in that repository's `feat/review` worktree. After authorization the Planner
uses directory delegation (`--cwd`) there. For authorized implementation, the
worker may commit the verified assigned change on that checked-out development
branch without separate commit permission. This grants no commit authority on
the default branch or for read-only investigations or reviews. The worker must
not create or switch branches, create worktrees, push or finalize. Select one
such scope at a time. Combining `branch` and `use`, missing or ambiguous checkouts, and
missing target directories fail before delegation.

Unknown fields, including `session`, `repo`, `cwd`, and `mode`, are rejected.
Paths must be absolute or start with `~/`; no environment or command expansion. Symlinks resolve to the canonical path shown in the preview.

A path recognized by Git is branch/worktree work, including repository
subdirectories, unless the directory itself is ignored by Git. Outside Git
and in ignored directories, use existing-directory work with no delegated
commit/push. Git errors other than “not a repository” fail explicitly.
Branch/worktree workers start at the corresponding subdirectory in the new
worktree, not the repository root. A missing subdirectory fails without
falling back. Branch names are not generated by Vim; explicit names are
validated, and delegate branch conflicts fail without automatic renaming.

Plan delegates to the current tmux session.

## Selection and section scope

- The actual unsaved buffer supplies both configuration and selected text.
  UTF-8 character selections honor inclusive/exclusive semantics; line selections
  join selected lines without adding a trailing newline. Block and virtual-column
  selections are rejected. Registers, clipboard and checkbox state stay intact;
  eligible Git tasks receive only their identity marker on submission.
- A block belongs to its enclosing ATX heading. Nested unconfigured headings
  inherit the nearest configured ancestor. Siblings do not inherit each other's
  settings. A child block replaces the whole parent block; fields do not merge.
  With no configured ancestor, use the cockpit defaults.
- Single-target selections cannot include configuration lines. Explicit multi-repository
  selections may cross configured target scopes (including their intervening blocks),
  within one cockpit section. Every scope must name a Git path.
  Duplicate blocks in one scope, unknown/duplicate fields and malformed blocks
  are errors. The full selection and configuration are frozen before review;
  edits made afterward cannot redirect the send.

Existing plan bindings and exact `branch` targets route to their verified Planner,
not directly to a worker. The branch ledger, worker record and origin back-reference
must agree. Delivery reuses the exact-origin handoff route and cockpit FIFO, preserving
both conversations' drafts and all bindings. The original selection is included as
quoted data with its existing scope; selection alone grants no execution, merge or
installation authority. Line-select the entire bound task including its ID and delegate from any tab
to check for unfinished work in the owning Planner. A closed tab reopens and
loads the exact session before checking progress. This uses the normal continuation
checks for that conversation, including pauses, busy state and approval waits.
It neither resends the selected text nor registers a new question. Partial selections
still deliver the selected follow-up once. An ID alone does not establish ownership.
The receiving Planner handles its own assigned work. It forwards only the
necessary portion it has verified is outside its responsibility once to the verified
responsible Planner through existing owner routing, in dependency order. Work
with unknown ownership stays on hold until ownership is verified. Do not message
other owners' workers, duplicate launches, adopt origins or forward merge/install authority.

For explicit multi-repository work, `lead: /absolute/repository/root` in an
`agent-target` block records an explicitly established integration lead. For example,
inside one `## Integration` section, `#### A` can name A's `path`, assigned `branch`,
and `lead: /repo/A`; `#### B` names B's `path` and assigned `branch`. Selecting both
scopes sends one request only to A's verified Planner, even when B has a different
owner. This declaration records the user's known upstream/dependency or integration
ownership decision; paths and prose never infer that decision. Conflicting lead fields,
an unselected/unverified lead, stale assignments or differing owners without a lead stop
before delivery and expose the exact ambiguity. If all targets already share one
verified owner, that owner is the unique lead without an extra field. With an explicit
verified lead, genuinely unassigned secondary scopes are reported as unassigned and
included in the one request. Without such a lead they remain ambiguous. This bridge does not
launch workers, reassign bindings or schedule work. The receiving lead follows the
same responsibility checks above; implementation requires existing authorization.

This small line parser supports ATX headings (`#`–`######` followed by whitespace
or end of line) and backtick/tilde fences with up to three leading spaces.
Fences have at least three identical characters; closing fences use the same
character and at least the opening length. Headings inside fences are ignored.
The complete trimmed info string must be `agent-target`; the body contains
unquoted `key: value` lines, allowing surrounding field whitespace and blank lines.
The bare directive `ignore` (also allowing surrounding whitespace) excludes the
owning heading subtree from read/inventory views. It can appear alone or alongside
target fields; repeated directives are errors. A heading named `ignore` has no
special meaning. The directive does not change execution authority.
Unknown/duplicate fields, comments, empty values, empty blocks, blocks
before a heading and unclosed target blocks are errors. Setext headings,
list/blockquote nesting, HTML and indented-code semantics are not interpreted.

`push: deny` is an optional inherited restriction: Planner routing retains
it and selected task records persist it. It forbids default-branch squash/merge/push,
including offline finalization, while allowing authorized verified feature-branch
pushes. `agent-task finish` checks the existing `finish-binding` hook before invoking
external `gfinish`; direct `gfinish` protection depends on that implementation's
hook placement (older versions may synchronize the default ref before the hook).
The restriction does not replace Git server permissions or protect arbitrary Git commands.

### Automatic integration (explicit opt-in)

For single-branch, detached Codex Worker tasks, put a verification command in the
human-owned target configuration before confirming a new plan selection:

```agent-target
path: /absolute/repo
merge: auto
verify: make check
```

`verify` is an argument vector parsed like shell words (not an implicit shell
script), run from an isolated checkout of the exact candidate squash commit.
It must exit successfully and leave the checkout clean. Use a meaningful project
check, not a worker-authored success flag. The command is frozen in the confirmed
task, must still match the saved plan, and is not inherited from another target.
`merge: manual` or no merge field uses the existing `A` flow. `push: deny` overrides
automatic integration. Changing the saved policy revokes the existing automatic grant;
select a new task to establish a new grant. Multi-branch tasks and other worker modes
retain manual integration.

The Worker reports the agreed spec, then calls `agent-task finish --auto -y -m MESSAGE`.
The gate reuses the independent reviewer, validates the exact squash, and waits for
the repository finalization lock. It never merges seen. With
`AGENT_CONFIG_AUTO_CONTINUE=1`, the existing watcher resumes opted-in completed tasks
until a real receipt or genuine human wait exists. Failed verification or conflicts
return to the Worker for repair; no new A is generated. The existing receipt and
cleanup path remains authoritative. An interrupted holder may leave `gfinish.lock`:
inspect the finalization and receipt before removing a stale lock. This is a
workflow control, not isolation against arbitrary Git commands by same-user processes.
Keep harness/permissions/deployment changes manual. Install matching versions of
both repositories before using this opt-in; older gfinish rejects the flag.

## Settings, installation and development testing

The cockpit requires Python 3.9+, Git, Neovim with `vim.system`, `getregion`
and `getregionpos`, CodeCompanion with its dependencies, and the selected ACP
agent. Export the two role selectors before launching `plan`. For example:

```bash
export AGENT_CONFIG_ACP_PLANNER_MODEL=codex
export AGENT_CONFIG_ACP_WORKER_MODEL=claude:sonnet
```

Each selector accepts `bob`, `claude`, or `codex` alone to use the provider's
default model. To request a specific model, use `agent:model`, for example
`codex:gpt-6.2-sol`. The `claude_code` alias is also accepted. An unset or
empty selector uses Bob for that role and prints a warning at plan startup.
`AGENT_CONFIG_ACP_AGENT` is retired. Migrate its value to the Planner selector
and set the Worker selector independently.

The Planner uses CodeCompanion and the selected ACP adapter (Codex uses
`codex-acp`). On session creation, load, and reset it applies any explicit
model through ACP. For a Claude Planner, export
`AGENT_CONFIG_ACP_PLANNER_EFFORT=xhigh` to apply effort after model selection.
An unset or empty value leaves Claude's effort unchanged. With Opus,
`claude-agent-acp` 0.84.0 accepts `default`, `low`, `medium`, `high`, `xhigh`,
and `max`. Codex also sets medium reasoning. An unsupported explicit setting
produces a configuration error. Restored conversations keep their
original adapter.

For new branch and directory Workers, the Worker selector chooses
`bob-delegate`, `agent-delegate` (Claude), or `codex-delegate`. Calling a
named delegate directly selects that provider. For Claude and Codex the model
precedence is explicit `-m` / `--model`, the matching Worker selector's model,
then the CLI default. Bob's Worker CLI supports bare `bob` only. Existing
Workers retain their launch configuration.

The integration was verified against installed CodeCompanion **19.27.0**. It
uses `chat`, chat message/submit APIs, and a per-connection establishment hook
because that version's stock `load_session` silently creates a new session on
load failure. The hook keeps workspace resume strict, pins the process/session
cwd, and restores history using CodeCompanion's ACP renderer. No global plugin
methods or personal settings are replaced. Version upgrades require rerunning
the real-plugin test below.

In the ACP chat buffer, normal-mode `<Space>ac` starts a new conversation with
`session/new`, then clears local messages and context. It keeps the cockpit
workspace even after `:lcd` changes, and bypasses automatic workspace resume.
An explicit reset also updates the saved default/section association; workers
from the old conversation keep their original notification origin.
The old session remains available in the agent's history. Use `<Space>ax` to
clear local messages and context while keeping the agent's conversation.
Neovim's `gx` and the right-click **Open in web browser** menu item open the
URL under the cursor without clearing the chat.

`<Space>al` uses authentication advertised by the selected ACP agent:

- Bob: `authenticate` with `methodId=sso`. Installed Bob Shell **2.1.0** syncs
  stored credentials and starts browser SSO only when unauthenticated.
- Codex: `authenticate` with `methodId=chat-gpt`. Installed codex-acp **2.8.0**
  keeps a working ChatGPT login or opens browser login. API-key and device-code
  login are not selected by this mapping.
- Claude: installed claude-agent-acp **0.84.0** advertises terminal authentication
  when the client declares support. Choose Claude Subscription or Anthropic
  Console, then complete the advertised CLI flow in the new terminal split.
  In an SSH/remote environment, the agent instead advertises its interactive
  Claude CLI; run `/login` there. Close the terminal split to return to chat.
  Claude's `authenticate` RPC does not implement these terminal methods, so the
  mapping runs the adapter command with the advertised arguments instead.

An already authenticated account is kept by Bob/Codex. Missing supported
methods and authentication failures are reported without sending prompt text.
Both mappings reject operations while ACP is busy or starting. General
slash-command support is not added.

Tests use installed CodeCompanion **19.27.0** with fake ACP agents and terminal
commands, covering reset failure, new-session prompt routing, authentication
success/failure/unavailable cases, and Claude selection cancellation and remote
arguments. Bob's actual `initialize` response was also checked with an isolated
HOME; Codex and Claude behavior was inspected in their installed source. Live
authentication and user settings were not changed; browser login itself has not
been exercised.

After the relevant branches are merged, install from the persistent checkout:

```bash
cd /path/to/persistent/agent-config && ./install
```

Never install a development worktree into real HOME. The installer manages
`~/.local/bin/plan`, `~/.local/bin/agent-task` and `~/.local/share/agent-config/nvim` → `deploy/nvim`.
The dotfiles Visual callback loads that runtime only on invocation and calls
`require('agent_config_delegate').visual()` while Visual mode is active.
A missing module, CodeCompanion, or ACP adapter is reported; there is no terminal-agent fallback.

Before merge, run `./bin/agent-task edit` from this development checkout. It supplies its own CLI and `AGENT_CONFIG_DELEGATE_RUNTIME` to that editor
process. The plan buffer supplies `<Space>ad` (clear and delegate) and
`<Space>aD` (delegate). Outside the plan, the corresponding dotfiles
runtime-override change is required for the general `<Space>ad` mapping.
For a manual mapping outside the plan buffer in that editor, use:

```vim
:lua vim.keymap.set('x', '<Space>ad', require('agent_config_delegate').visual)
```

No installation or merge is required for this direct development test.
The managed `plan` is installed from the persistent agent-config checkout.
An existing external `~/bin/plan` (from private.d/dotfiles) can precede
`~/.local/bin/plan` on PATH: replace that external launcher with a thin forwarder
to the managed command, or adjust its ownership/PATH separately. This branch
does not edit external repositories or settings. The installer refuses to
replace an existing unmanaged `~/.local/bin/plan`; resolve that conflict explicitly.
Use `command -v plan` to check the active entry point.

## Delivery and verification limits

For normal delegation with `AGENT_CONFIG_DELEGATE_CONFIRM=1`, the preview shows the entire selected
text, conversation label, adapter, ACP session ID, CodeCompanion buffer,
canonical path, Git routing/authorization, branch and
source lines. Submission (automatic by default, or Enter/`y`/`yes` with confirmation enabled)
revalidates routing and submits routing metadata plus exactly
the selected text, never surrounding prose. JSON is passed to the CLI on stdin;
Neovim adds the resulting content directly to chat history and submits it without
reparsing Markdown as CodeCompanion context tokens. Busy conversations retain
additional selections in submission order. Eligible plan selections register their
existing/new task identity and add the marker on acceptance, before waiting for ACP.
The tab shows only its title and an optional active spinner; `:CockpitQueue`
shows pending text and failures. Delivery resumes in the selected conversation after the
current turn finishes, even if another tab is active. No worker is launched by
queueing: the existing conversation still decides delegation under the usual rules.

`:CockpitQueueSendNow` (also Ctrl+S with empty Me input) sends **one oldest pending user message in the current
tab** into the active turn, without cancelling it. Repeat after acceptance to
send the next message. It uses the existing FIFO; notifications, approval/control
replies, preparing/failed/uncertain entries and handoff barriers cannot be skipped.
Only ordinary Me editor submissions are eligible; tracked plan selections keep
their normal claim/completion lifecycle and remain queued. The command keeps
Me's draft/cursor and the original prompt's completion/usage ownership. Accepted
input enters sent history; if completion raced the reply, confirmation is shown
without rendering over the newly opened draft.

The connection must advertise `_meta.steering.supported` and identify a verified
host-owned idle contract: codex-acp >= 2.8.0 or claude-agent-acp >= 0.84.0 (stable
versions). Unknown/older agents retain the queue with an explanation. The command
uses `_session/steering` with `idleBehavior: "promptRequired"`; if the turn ended,
input stays queued until normal `session/prompt` delivery can own its completion.
No detached turn, automatic cancellation, installation or settings change is used.
RPC errors, a 30-second response timeout, or unexpected outcomes retain a failed
entry for inspection rather than retrying potentially consumed input. A second
command while steering is pending does nothing. Normal queued delivery remains
unchanged on unsupported connections when the current turn completes.

Compatibility was checked against installed CodeCompanion 19.27.0, codex-acp
2.8.0 and claude-agent-acp 0.84.0 using initialize-only capability inspection,
tagged Codex documentation and installed Claude source. CodeCompanion has no
native steering command; the integration routes only its own RPC response IDs
separately because that version otherwise forwards unrelated RPC errors to the
active prompt. Behavioral checks use a fake ACP server with the real plugin;
real model steering is not verified. See the
[Codex 2.8.0 steering contract](https://github.com/agentclientprotocol/codex-acp/blob/v2.8.0/docs/steering.md).

CLI, submission, ACP and changed-session failures remain visible and stop that
conversation's queue. Requests are not retried automatically: inspect the chat and
`:CockpitQueue` before resubmitting to avoid duplicate work. Ctrl+C cancels the
current request and marks pending selections cancelled. The queue is editor-local
and is not restored after closing Neovim; task identity records/markers persist
under the existing save rules (unsaved plan edits remain unsaved).

`agent-task prepare` accepts `{"request": ...}` on stdin: `lines`, `kind`
(`line`/`character`), `start`/`end` (`[zero-based line, UTF-8 byte column]`,
half-open character range), and optional `source`. Line mode includes both
endpoint lines. `agent-task send` accepts the immutable request, `reviewed`
prepare result and `confirmed: true`. It revalidates and returns `content` to
the editor; it does not deliver anything itself. Missing/false confirmation
cancels before any subprocess. Changed resolution is rejected. This local UI
protocol is not an authentication boundary.

Delivery is not proof of agent acceptance or task completion. Inspect the chat
after errors before retrying; there is no automatic resend. Closing Neovim
ends its ACP client process. Reopening resumes the previous workspace session
from the agent's stored sessions. This restores provider-persisted history,
not an interrupted inference or tool execution. No interrupted prompt, tool
operation, or unsaved user queue is automatically replayed. Provider support
for `session/load` and the history it actually persisted bound what can be
restored; unsupported/failed loads stop rather than silently starting over.

When authorized, orchestration uses `codex-delegate --repo ROOT
--worktree-subdir RELATIVE BRANCH PROMPT`, or `bob-delegate --repo ROOT
--worktree-subdir RELATIVE BRANCH PROMPT`. Bob Planner invokes the command through
PATH from its current plan workspace; omit `execute_command.cwd` or keep it at
that workspace. Keep the exact selected `agent-task bind ID` instruction and
existing approval rules. Claude uses `agent-delegate` from ROOT with
`--worktree-subdir`. Directory work uses `--cwd PATH`. Standalone delegate commands can select
a tmux session with `--session ID`. Existing delegate prompt-argv limits still apply.

Record new tasks or out-of-scope ideas only when the user requests recording
and specifies a destination. Use the owning editor, preserve unsaved changes,
and check relevant duplicates. Do not create a catch-all heading or overwrite
a live buffer through direct file writes. Recording does not authorize execution
or change completion archival. Keep details, remaining steps and actual state with the
existing task.

After bound plan completion, the worker ledger is reconciled from the explicit
plan association and verified squash receipt. Recover older stale workers with
`agent-task reconcile-worker BRANCH` from the matching repository. This does
not merge, archive or clean panes. Historical reports remain available;
`codex-delegate --status` exposes `current_report`, and notification snapshots
and Action Required omit obsolete requests after finalization. A missing pane
or worktree, or a `completed` worker report, never proves finalization.

Focused tests use isolated HOME/XDG directories, real Git and headless Neovim,
and the installed CodeCompanion with a fake ACP server (no paid agent calls):

```bash
python3 tests/test_agent_task.py -q
python3 tests/test_plan_cli.py -q
python3 tests/test_plan_completion.py -q
```

The real-plugin test defaults to `~/.local/share/agent-config/nix/codecompanion-nvim`
and sibling `plenary-nvim`; set `CODECOMPANION_RUNTIME` to override the plugin path.
If unavailable, that integration test reports a skip. It covers rejection of
unset/empty/invalid agent selections, all explicit selections, the side-by-side
layout, response cancellation with Ctrl+C, chat cleanup when closing either
cockpit window, startup without prompts, workspace resume, empty history, strict list/load failure, persistent
selection delivery, cancellation, changed-session rejection, busy FIFO queueing,
rapid submissions, persisted markers, background-tab delivery and visible failures. Section tests cover
registration, rename/move, duplicate IDs, scope/fences, same-name separation,
concurrent distinct sessions and drafts, destination review, and renderer-based
history highlighting/edit rejection. Live agent
authentication, capability support and acceptance remain unverified.

For a default-submission check, leave `AGENT_CONFIG_DELEGATE_CONFIRM` unset: a
selection submits without a preview. The following separate preview/cancellation
check deliberately opts in to confirmation.

For an authorized live manual check with `AGENT_CONFIG_DELEGATE_CONFIRM=1`, open
the sample, confirm no startup prompt
and the previous workspace history, cancel a selection, then submit a read-only
question with `y`. Close and reopen to verify the same workspace conversation.

Dotfiles only needs a thin `plan` forwarder and the Visual callback. Its optional
runtime fallback should continue to honor `AGENT_CONFIG_DELEGATE_RUNTIME`, load
`agent_config_delegate` on demand, and call `visual()` with Visual mode active.
Dotfiles documentation/tests should describe the CodeCompanion side chat and
workspace resume, not pane pairing/paste or `AGENT_CONFIG_DELEGATE_AGENT` settings.

## Action Required

Plan Web lists **Action Required** across all exact origins in its configured
workspace. The default cockpit layout hides the Action Required and Worker logs panes.
Recorded actions, origin creation, worker history, notifications, the existing
continuation watcher and user drafts are retained. The opt-in legacy editor
renderer opens with `:CockpitActions` in an OCP chat tab. The list starts on **All**.
Press lowercase `l` or `h` to move
right or left through **All**, **Merge**, **Permit**, **Decide**, **Verify**, and
**Manual**. Brackets mark the active category. Enter acts on the visible entry
under the cursor. Prompts, notices and blocked Worker messages appear only on
**All**. The **P [Prompt]** rows
show live CodeCompanion permission requests and questions. Select a row and
press Enter or `a` to choose from that prompt. Dismissing the picker leaves the
request open. Choosing Cancel, Skip, View or a custom answer uses the chat's
own handler. These editor-local prompts expire with the request or chat.

Persisted entries cover merge approval, genuinely additional
permission, specification/design decisions, real user verification, and human-only
manual operations. In the editor, each entry starts with `P` (Planner) or `W` (Worker), followed by
`MM:DD-HH:mm[category]from` showing local registration time,
short display category (`Merge`, `Permit`, `Decide`, `Verify`, `Manual`, right-padded to width 6),
and the owning Planner title or Worker branch. The second line is the task title, followed by the
request text. The stored category for Manual is `manual`. No worker or branch is
needed for a pre-delegation discussion. No plan association is created. Worker
reports and logs are not action state.

Enter (or `a`) on any line of an entry acts on its exact owning conversation,
loading its saved ACP session if necessary:

- **Decide:** with registered `candidates`, offer those literal answers plus
  **Other (describe)** and **Cancel**. With no candidates, open free-text input directly.
  Send only a selected candidate or confirmed nonblank free text to the exact
  owning conversation, preserving drafts. Cancel, dismissed input
  and blank text send nothing.
- **Verify:** offer **It worked**, **I will do it now**, **It failed**, **Other (describe)** and **Cancel**.
  **It failed** accepts optional detail.
  Send only the actual selected answer or confirmed free text to the exact owning
  conversation, preserving drafts. Cancel, dismissed input and blank **Other**
  responses send nothing. Delivery uses the existing durable claim/sent boundary and never resolves
  the action. A sent **I will do it now** keeps that Verify visible for a later intentional
  Enter/result. Each activation atomically claims its persisted response revision;
  stale callbacks and uncertain pending deliveries cannot claim another send.
  Decide/Verify selections are JSON response data in the existing FIFO, including
  their exact origin/action and unchanged answer. They never invoke the editor
  approval hook or turn an answer beginning with `A` into approval authority.
- **Manual:** offer **Done**, **No longer needed**, and **Cancel** for the displayed
  human-only operation. Done accepts an optional result; No longer needed accepts
  an optional reason. Never execute shell commands or submit a registered reply.
- **Merge / Permit:** submit only the displayed registered `reply`, through the
  existing human submission/approval hook. Without a reply, Enter opens the Planner conversation.
  For a Worker, Enter reports the missing reply and Space opens its window.

Complete executable preparation, changes and verification within existing authorization
before exposing the remaining human-only operation. Permit is only for genuinely
additional authorization, never a repeat of permission already granted. Manual adds
no automatic command execution. Preserve live buffers; do not use disk-write
fallbacks to bypass editor ownership or socket/permission boundaries.

Implementation-oriented selections initially limited to research/discussion use the
existing read-only investigation flow, including a read-only delegate when appropriate.
When interpretations change behavior, scope or completion, the Planner asks via
Decide and waits for the answer. Once clear, it chooses the target, method and
completion criteria. For work needing permission, the owning Planner lists its
actions and registers or updates one Permit. Its request summarizes the proposed
Worker instructions in concise Japanese under 背景, 解決方法 and 変更後の挙動.
解決方法 asks one concrete yes/no question explaining how the change solves the
problem. The separate registered reply names the exact task and authorizes its
scoped implementation, verification and Worker delegation in one sentence. Keep the selected question blocked on that action ID until the human
reply; pure research answers do not require an implementation Permit. On receipt,
recheck action/worker/Git evidence, resolve the handled action and delegate once
using the approved approach. A changed approach requires renewed permission before
launch. Reconcile uncertain launches before retrying.
Retain only explicit existing plan bindings; unbound follow-ups remain unbound.
This adds no merge, install or settings authority and changes no runtime permissions.

Existing drafts are preserved, including edits made while a connection loads.
One Enter activation retains the exact registered Merge/Permit reply until its owning
connection is ready. Changes to the reply, category or destination, withdrawal, or
an existing pending/sent claim cancel that waiting activation. Pending/sent replies
cannot be sent again; sending and
navigation never resolve actions. “Sent” means submitted or queued, not successful
model handling. Successful registered replies disappear immediately from the
pane, including after refresh or restart, while their open records remain available
to the owning coordinator until it handles and resolves them. Opening a composer
alone leaves the request visible. Uncertain failures remain pending for inspection.

Worker Manual Enter sends the selected result to the exact Worker for handling.
Planner Manual Enter closes only the selected request through the existing action resolution
API, retaining its record and resolution, and queues the user's result to its exact
owning conversation. Cancel or dismissing either prompt leaves it untouched. The
former `x` shortcut is removed. Closing a request does not send registered approval,
complete or archive a plan task, or merge a branch.

Space on any line of a **P** entry focuses the owning Neovim conversation tab,
including when the request mentions an associated Worker. A saved conversation
can reopen by its exact workspace, adapter and session. Space on a **W** entry
opens its Worker tmux window and selects the recorded pane after checking the
origin, Worker, server and pane identity. Space preserves drafts and leaves
the request open.

Register decision `candidates` as an optional list of nonempty single-line literal
answers, for example `"candidates":["CSV","JSON","Both formats"]` on a `decision`
`set` request. Only the actual user-selected candidate or confirmed nonblank free
text is sent; candidates are not executable registered replies.
Omit them when free text is appropriate; Enter still offers **Other (describe)**
and **Cancel**. Omitting them on update removes old choices.
Decide, Verify and Manual never auto-submit legacy structured replies. Omit `reply`
for Manual. Use existing continuation if the agent can resume work.
Every Manual registration or update requires three nonblank strings. Give the
human-only operation in `request`, why progress depends on a person in
`human_reason`, and the observable result in `expected`.

By default the Manual remains until explicitly closed. To withdraw it when
one specific plan task is archived, include `expire_on_archive` with that exact
32-character lowercase hexadecimal task ID on each set. No task is inferred.
Lists and badges derive withdrawal from the matching completed record without
a model call or changes to the original action file. A merge receipt alone
does not count. Existing Manuals without this field keep their previous lifecycle.

In ordinary Planner chat, `agent-task action` accepts `{"op":"context"}` on stdin.
It returns the current conversation's exact origin and open actions, including when
the list is empty. Before asking for permission, register the actionable Permit at
that origin. Keep its ID when revising the request and reply. Resolve that ID when
the proposal is withdrawn or its response has been handled.

For Merge/Permit, register `reply` as structured data; never infer a command from `request` prose:

```json
{"op":"set","origin":"/exact/origin.json","title":"Export implementation","category":"permission","request":"背景\nCSV 出力でカンマを含むセルが列に分かれる。\n解決方法\n出力処理で各セルを CSV ライターに渡し、カンマを含む値も一つのセルに収めてよいか？\n変更後の挙動\nカンマを含む値を出力して読み戻し、元のセルと一致することを確認する。","reply":{"target":"/exact/origin.json","task":"CSV 出力のセル修正","content":"CSV 出力のセル修正について、提示された範囲での実装・検証と Worker への委譲を許可する。"}}
{"op":"set","origin":"/exact/origin.json","title":"Merge export","category":"merge","request":"Merge the reviewed export worktree?","reply":{"target":"/exact/origin.json","worktree":"/worktrees/export task","content":"A \"/worktrees/export task\""}}
```

`reply.target` must equal the exact action origin. Merge replies must be exactly `A "/absolute/worktree"`
with the quoted path equal to `reply.worktree`. Permission replies
identify `reply.task` in the content. Decisions expose actual alternatives in the
request and may register `candidates`; verification exposes actual operations
and expected results for the user to check. Do not register blanket
approval, invent a user result, or choose on their behalf. Omit `reply` when freeform
input is needed. Agents must not use the internal `claim`/`sent` delivery operations
to simulate user activation. These atomically compare the displayed reply and
record pending/sent without granting permission or resolving it. Re-registering
the same reply retains its delivery state; changed/omitted replies replace it.
Inspect uncertain delivery before explicitly replacing a reply for another attempt.

Agents own this lifecycle through `agent-task action`, JSON on stdin. List the
origin first on resumption to recover IDs and avoid duplicate requests:

```sh
printf '%s\n' '{"op":"list","origin":"/exact/origin.json"}' | agent-task action
printf '%s\n' '{"op":"set","origin":"/exact/origin.json","title":"Export behavior","category":"decision","request":"Choose CSV or JSON as the default export.","candidates":["CSV","JSON"]}' | agent-task action
printf '%s\n' '{"op":"set","origin":"/exact/origin.json","id":"RETURNED_ACTION_ID","title":"Export behavior","category":"decision","request":"Choose JSON only, or both formats."}' | agent-task action
printf '%s\n' '{"op":"set","origin":"/exact/origin.json","title":"Save prepared plan","category":"manual","request":"Save the prepared plan buffer with :write","human_reason":"Only your editor has the unsaved changes","expected":"The modified marker disappears."}' | agent-task action
printf '%s\n' '{"op":"resolve","origin":"/exact/origin.json","id":"RETURNED_ACTION_ID","resolution":"Handled the user decision: support both formats."}' | agent-task action
```

For Bob Shell 2.1.0, use a quoted here-document for literal JSON stdin:

```sh
agent-task action <<'OCP_JSON'
{"op":"list","origin":"/exact/origin.json"}
OCP_JSON
agent-task action <<'OCP_JSON'
{"op":"set","origin":"/exact/origin.json","title":"Export behavior","category":"decision","request":"Choose CSV or JSON as the default export.","candidates":["CSV","JSON"]}
OCP_JSON
```

Use this form for updates and resolution too. Keep `execute_command.cwd` at
the current workspace (or omit it), and invoke `agent-task` through PATH.
Keep the delimiter quoted and place its terminator alone on a new line, so
apostrophes, JSON backslashes and shell syntax in the body remain literal.
Do not change to the origin/delegate directory, wrap the command in a shell,
or use an echo/printf pipe. The generated settings add only `agent-task action`,
without allowing general producer commands, arbitrary shells, other `agent-task`
commands, or workspace-external execution. Existing user approvals and explicit
command denials remain intact. Registering a Permit/Merge request still requires
the actual human response; it neither grants approval nor authorizes agents to
call `claim`/`sent`.

On receiving an Action Required response, lightly check current action/task/worker/Git
state when relevant before acting. If the request is already completed, cancelled,
or superseded, explain why and resolve/withdraw only that action; do not execute it
again or reinterpret approval for a different target. If necessity is unclear,
name the specific uncertainty. Preserve approval checks and duplicate-send guards.
This is a targeted necessity check, not a mandatory heavy audit or extra model call.

Use category `merge`, `permission`, `decision`, `verification`, or `manual`. `set` without
an ID creates one. Retain the returned ID for updates and resolution. Use
`"worker":{"repo":"/target/repo","branch":"fix/task"}` only for an explicit
assignment. It must match the origin's existing worker index. Omitted `origin`
uses the existing exact Codex ACP origin environment; other clients must pass
it explicitly. Workers get their preserved `ocp_origin` via `codex-delegate
--status BRANCH`; they must not substitute their own worker session for it. Include
open action IDs in worker reports; the originating agent handles replies there and updates/resolves the same IDs.

Register before asking; update when the requested decision changes; resolve
after handling that specific response (or explicitly withdrawing the request).
An unrelated message must leave it open. Verification requests name the actual
operation and expected result, not synthetic checks already automated. These
responsibilities are included in cockpit selection context, worker prompts,
and agent instructions; status/turn-end events deliberately do not manage them.

Records persist as private atomic JSON files under the existing origin's
`.actions/` directory, with a per-origin write lock. Resolved records remain for
ID-specific updates but disappear from the pane. There is no TTL or automatic
record deletion; finalized worker actions are filtered from listings without
rewriting their records. Storage remains under Neovim's `stdpath('state')` at
`agent-config/cockpit/origins/<identity>.json.actions/`. New records store epoch
`created_at` at registration and retain it across updates and resolution. Legacy
records use file modification time as an approximate fallback, without writes on
listing; their original registration time was not stored. The UI formats that
instant in the editor's local timezone. Timestamp support does not change lifetime. Polling is read-only every
three seconds and makes no model calls. Restart restores pending entries from
these records and uses the exact saved session route, never the newest session.
Missing sessions fail visibly without replacement or resend. Existing approval
markers and merge authorization remain unchanged.

Focused verification (isolated fixtures, no live worker/model or settings):

```sh
python3 tests/test_cockpit_actions.py -q
python3 tests/test_plan_progress.py -q
python3 tests/test_agent_task.py Tasks.test_action_required -q
```

### Action Required interface

Use the [Plan Web HTTP UI](#standalone-plan-web-http-ui) or its local
`agent-task action-web --workspace ABSOLUTE_WORKSPACE` JSON interface.
The legacy `agent-task actions-status` command prints a tmux badge with the
total visible Action Required count for the workspaces listed in
`AGENT_CONFIG_ACTIONS_WORKSPACES`. Set it in the badge command's environment
to colon-separated absolute paths, for example
`AGENT_CONFIG_ACTIONS_WORKSPACES=/work/a:/work/b`. Each workspace counts once,
including durable entries and live prompts from its connected cockpit.
The first badge read imports existing actions once per workspace. Subsequent
reads use saved counts updated by action writes, Worker session changes and
Worker finalization. The first read after this upgrade rebuilds counts saved
before session changes triggered updates.
The editor publishes native prompt counts while it owns the cockpit lock.
Restart an already running editor after upgrading to enable prompt publication.
An unset or empty list, or a total count of zero, produces no output.
The interactive `actions` command has been removed.
Existing user tmux configuration is not modified automatically.

The dotfiles tmux **prefix+a** entry point opens its Action Required fzf picker.
Press **x** on the selected row to open the cleanup menu for **Withdraw**,
**Report done**, or **Free-form result**; Cancel closes the menu without writing. This entry
point calls the local `action-web` cleanup API and is owned by dotfiles;
agent-config does not install or reload tmux bindings.
A popup can navigate to an open durable action by passing its exact pair
from the action listing to `agent-task action` on stdin:

```json
{"op":"navigate","origin":"/absolute/path/to/origin.json","id":"0123456789abcdef0123456789abcdef"}
```

The CLI rereads the action and its current owner. A Planner-owned action
(including one with an associated Worker) opens its exact conversation in
the owning Nvim pane. A Worker-owned action selects its verified tmux pane.
Navigation preserves drafts and sends no response. Success returns
`{"opened":true}` with exit 0. A stale action or unavailable owner returns
`{"error":"..."}` with exit 1.

The legacy interactive curses `action-popup` launcher is retired. Calling it
without `--json` returns a usage error and never opens tmux.

Cleanup reuses durable `resolve`, checking the exact origin, ID, selected revision,
open status and workspace under the existing per-origin lock. It retains the
original request, reply, response and audit fields, adding the resolution and
`cleanup` result (choice, answer, timestamp and selected revision). Only that
resolved row disappears. Undelivered Merge/Permit requests allow only explicit
Withdraw, with or without a registered reply; Report done and Free-form result
remain forbidden for approvals. Any pending/sent delivery is rejected, including
sent verification deferrals; pending or uncertain owner/worker
continuation reservations are also rejected. The owner must inspect those cases through the
existing workflow. Cleanup never activates a registered reply, sends input,
retries delivery, expands authorization, completes/archives tasks, or merges.

Results are available for **pull-based review by the exact owner**, including
explicit worker associations, through:

```sh
printf '%s\n' '{"op":"results","origin":"/exact/origin.json"}' | agent-task action
```

This returns retained resolved cleanup records for that origin only. It does not
wake or notify a conversation; the owner must read and evaluate the result.
“Reported done” records a user report, not verified completion or approval. The
CLI equivalent for fixtures/automation is
`agent-task action-popup --workspace /absolute/workspace --json`: send
`{"op":"list"}` to obtain rows with origin,
ID and revision, then `{"op":"resolve","origin":"...","id":"...",
"revision":"...","choice":"withdraw","answer":"..."}`.
Choices are `withdraw`, `done`, `result`, `cancel`; Cancel performs no write.

Focused checks (fixture records only):

```sh
python3 tests/test_action_cleanup.py -q
```

## Durable Codex progress

Worker logs are not opened automatically. The persisted renderer and
`plan worker-log [BRANCH]` provide on-demand plain-text inspection: by default it shows all recorded Workers in the current Git repository. A branch selects its current assignment. It prints a snapshot, without opening an editor,
polling, or calling a model. Use `plan worker-log BRANCH | less` for paging.
It uses the same saved-log renderer as the former pane. The existing
`codex-delegate --log BRANCH` / `--logs ORIGIN` remain available. Reading logs makes
no model calls and does not add them to ACP messages or claim notifications.

Codex orchestration subprocesses inherit the exact workspace/adapter origin
namespace; their runtime `CODEX_THREAD_ID` selects the explicit conversation
identity. `codex-delegate` records `ocp_origin` and an origin `.workers` index.
For launchers outside that Codex process (including other ACP agents), pass
`--ocp-origin /absolute/path/to/origin.json` explicitly. Without an exact binding,
logs show unavailable; no newest-session or cwd heuristic is used. This uses the
same identity/index format as completion notifications, whose model delivery
remains separate. Log polling never claims or delivers a notification.

The worker's first report with runtime `CODEX_THREAD_ID` binds its persisted
Codex session and `CODEX_HOME`; later reports do not replace it. The reader
verifies session metadata and assigned worktree, and reads only that rollout
from sessions or archived_sessions. Only saved user/assistant messages and tool
activity appear; internal reasoning and system/developer messages are excluded.
Missing bindings/logs, incomplete records and the last-2-MiB truncation limit
are indicated. Codex may already truncate tool output; unpersisted terminal
activity is unavailable. `--log BRANCH` reads a single task and `--logs ORIGIN` reads
the explicitly associated conversation, without writing task records.

Durable task reports remain available with `codex-delegate --repo PATH --list`
and `--status BRANCH`. A report or turn-end alone does not establish completion.

For Bob, Claude and Codex, a completed response can prefill an empty `## Me`
input with a concrete next message. The shared editor recognizes explicit
`Next user message:` / `Next message:` and Japanese equivalents (inline text
or a following fenced block), plus quoted `Reply with` / `Respond with` and
Japanese reply requests. Ambiguous alternatives leave the input empty. Existing
input and the suggested wording are preserved. Review or edit the draft, then
explicitly submit with the normal chat keymap. Inserting a draft neither submits
nor queues it and cannot create a merge marker.

After explicit `A` authorization, the cockpit uses `agent-task finish`
for finalization. Only a successful full `gfinish` return, verified squash evidence,
and successful bound-plan completion qualify the corresponding worker for cleanup.
The wrapper matches the launch ledger's explicit worktree and branch (and plan ID
when bound); absent/ambiguous association leaves workers alone. It records durable
finalization evidence, then cleans only that worker. Sending approval, a completed
worker report, commit/push, cancellation or failed finalization cannot trigger it.
The wrapper preserves `gfinish` approval checks and the durable finish-record
protocol; direct `finish-success`/PR reconciliation do not trigger pane cleanup.

The one-shot CLI `codex-delegate --repo PATH --cleanup-completed` retries
cleanup. Only durable `finalized` evidence from the successful wrapper qualifies;
worker reports alone never qualify. Log refresh never invokes cleanup.
Cleanup checks the original tmux server, pane task token, original pane process, window ID and sole-pane
condition inside tmux, then kills only that pane. Split delegations, legacy records
without window identity, reused/moved panes and windows with extra panes are
retained. Reports, worktrees and branches are never removed. No daemon or database is installed.

The cockpit spinner replaces the title-adjacent `%m` marker in the installed
`DotfilesStatusline()` (normally `[-]` on the chat buffer), only in the chat window
while a request is active. It restores the original statusline on finish/error/Stop.
Conversation tabs display the same spinner frame during the request, including
background tabs and hidden chat windows, using the existing presentation timer.
Other expression-based statuslines are left intact; external Vim configuration is
not modified.

Run the isolated persistence, cleanup and headless progress/spinner checks with
`python3 tests/test_codex_progress.py -q`. Automatic display, conversation isolation,
refresh, layout and prompt exclusion are covered by
`python3 tests/test_agent_task.py Tasks.test_automatic_worker_logs -q` with the
installed CodeCompanion and persisted JSONL fixtures. These checks never call a
live model or use the live tmux server.


For a PR merged in the GitHub Web UI, first register its explicit URL against the
bound plan ID (this does not merge or complete it):

```sh
agent-task bind-pr TASK_ID https://github.com/OWNER/REPO/pull/NUMBER
agent-task reconcile
```

`bind-pr` requires the PR to belong to this repository's origin and its head
branch and commit to match the current explicit task binding, with the head
repository equal to the origin/base repository. The PR must still be open and
unmerged when associated. Same-named fork branches and already merged PRs are
rejected. Reconcile requires the recorded head identity as well as merge evidence.
After adding commits, explicitly rerun `bind-pr` for the same open PR to refresh
the verified head; older URL/ID-only associations also require this refresh.
If an unregistered head has already merged, stop for explicit investigation;
do not bind an old merged PR merely by branch name. GitHub.com HTTPS and SSH origin URLs
are supported. `gh api` must be installed and authenticated with read access.
`reconcile` checks only registered PRs for the current repository; no association
is guessed from deleted branches, text, or the latest selection. The GitHub
[pull request response](https://docs.github.com/en/rest/pulls/pulls#get-a-pull-request)
must confirm `merged`, a merge timestamp and a merge commit. Open PRs and closed
unmerged PRs are left alone. API failures return nonzero without completing that
item. Already verified receipts can retry archival without another API request.

The dotfiles shell `git fetch`/`git pull` wrapper runs reconciliation after a
successful synchronization and before pruning. Helper absence is optional;
helper failure is returned to the caller. Direct `command git`, `gf`, and other
clients do not use that shell wrapper; run `agent-task reconcile` explicitly.
A verified Web UI merge needs no new `A` command: reconcile reads GitHub
state and archives the bound item, but never merges, pushes or deletes branches.
The usual scoped approval-marker gate still applies when gfinish performs a merge.
The durable receipt includes PR identity, URL, merge timestamp and commit, and
survives linked-worktree deletion. Missing markers or editor errors preserve the
receipt and print `agent-task complete ID` for an archival-only retry.

### OCP worker completion notifications

OCP selected requests carry an explicit `--ocp-origin FILE` instruction for
`codex-delegate` branch launches. The file pins the workspace, adapter and ACP
session identity; section sessions and other tabs keep separate origins. Only
workers launched with that exact option are associated. Direct chat launches
without the option and historical/unassociated workers are not inferred from
panes, branches or current tabs. The coordinator remains in the cockpit.

While the originating conversation is open, OCP polls its registered workers
every three seconds. Explicit transitions to `completed`, `needs-input` (blocked)
or `failed` append a small notification to the existing worker ledger under its
lock. Repeated reports in the same state update the report without producing
another notification. Launch failures, pane liveness and turn-end events do not
substitute for explicit worker reports. Notifications contain worker ID, state, a summary capped
at 1000 characters and repository, plus an instruction to review report/checks
and Git evidence and give a concrete next action. They are model input; the
persisted worker transcript is never read or injected. Notifications never
approve merge, archive or cleanup; explicit `A` approval still applies.

Delivery uses the same pinned-conversation FIFO as selected requests. A busy
conversation queues the notification behind existing entries, independent of
the foreground tab. Pending records survive restart and wait for that exact
ACP session to reopen, including notifications queued when the chat was closed;
delivered records are not replayed. Explicit cancellation records failure. Failed queue heads
remain visible in `:CockpitQueue` and block subsequent requests as before.

Delivery is marked `sending` durably before submission and `delivered` only on
successful ACP completion. ACP errors/cancellation persist `failed`. A crash
between the claim and completion acknowledgement leaves `sending`: restart
shows an uncertain failed queue entry and does not automatically resend it.
This is not exactly-once delivery: a crash after claim but before submission
can leave an unsent notification, and a crash after model response but before
acknowledgement can leave an already received notification uncertain. Inspect
the conversation and explicit worker/Git evidence before manually deciding the
next action. Poll/identity/persistence errors are visible and stop that watcher;
reopening the conversation retries polling after the cause is resolved. No
automatic cleanup or transcript fallback is performed.

On restoring a conversation, `codex-delegate --ocp snapshot` reads only its
explicit origin index and worker ledger. OCP shows the count of non-finalized
workers and a recovery summary in `:CockpitQueue`, without individual historical
notifications. Retained failed or uncertain deliveries keep their report and error
details in that queue;
`codex-delegate --status BRANCH` still exposes the worker ledger and current report.
`running` is a last report, not proof of current process progress.
This inspection neither submits model input nor
changes notification delivery state. The existing poll/claim/complete/fail
path then resumes pending completion delivery. Independent tmux workers are
not stopped, restarted or duplicated when the plan editor exits. No pane
existence or disappearance is used to infer completion. If work has no new
terminal report, no extra model turn is started just to ask whether it finished.

Normal-mode `<Space>ar` in the Plan buffer refreshes the Plan in place with
Neovim's `checktime` reload and updates Action Required, worker logs and the
screen. Unsaved Plan edits are retained without a disk reload; composer drafts
are retained too. The Plan's 30-second watcher and conversation callbacks remain
running. Disk reload uses Neovim's file timestamp detection.

If unused idle Planner tabs exist, refresh offers an explicit tab selection;
cancel keeps all tabs, and one selection closes only that tab. Anonymous and
removed-section tabs can qualify without a handoff, including the current tab.
Default and existing Plan routes remain open. Drafts, disconnected/uncertain or
live execution, queues, pending delivery/reservations, open approvals/actions,
submitted conversation recovery evidence and outstanding work prevent cleanup.
Activated handoff sources retain their existing transferred-work checks. State
and live routes are checked again after selection. Cleanup uses the existing
chat close lifecycle without the editor-wide quit path; it does not delete
history, archive tasks, touch external Workers or alter session ownership.

Startup opens Default, restores saved sections on demand and advertises
`:CockpitRestore` regardless of assigned tasks in the Plan. This explicit picker
lists exact existing workspace origins that cannot be proven unused, including
anonymous and removed-section conversations and inspection failures. Selection
revalidates the identity and uses existing exact-session navigation; live tabs
are reused. No interrupted prompt is replayed. Recovery evidence is conservative:
submitted manual conversations remain available without inferring completion
from an assistant answer. Editor-local drafts and queues still require preserving
before an intentional restart; they cannot be reconstructed from origin records.
A deliberate conversation reset likewise leaves old workers bound to
the old session. The initial association cannot retroactively identify an older
Planner if unrelated sessions were already newer before this version first
saved its default route. These cases are not repaired by guessing worker owners.

`:CockpitPlanners` lists recorded conversations in the workspace with their
explicit `active` or `done` state. Select one to change its state or open its
exact session for review. In the OCP chat buffer, Normal mode `<Space>af` marks
that exact Planner done and closes its layout after saving the state. If the chat
has a draft, active work, queued items, or additional views, its layout is retained
and a notification explains why. A save failure also leaves it open. New conversations
are recorded as active. A done conversation is not automatically reopened on startup,
but can be opened explicitly. Changing state through the list does not close a tab;
neither operation deletes history, stops workers, finishes tasks, or alters approval
and handoff records.

States are held in `planner-ledger.json` in the cockpit workspace. Each entry has an exact
adapter and session ID and an editable `active` or `done` state. Ledger entries
may also include an editable `_comment` with the section title at creation;
it is descriptive only and does not determine routing or session identity. Existing origin
records remain the authority for conversation identity. Startup opens Default and active owners of live running Workers,
executable work or pending notifications. Saved sections alone do not open tabs.
Missing or invalid origins are reported. The 30-second watcher can load a closed
owner before continuing work when enabled. Worker notification delivery remains
independent of that opt-in.

Use `<Space>ao` in the plan or chat to select an open or closed Planner by title,
state, Worker and exact session. Tabs and the picker prefer the Worker task title
over section and ledger names. Default keeps its identity. A number in parentheses
distinguishes open Planners sharing a category without a task title.
A #number denotes a verified current tmux window
and is only a display hint. Selection focuses or loads the conversation without
sending a request. Re-selecting bound work follows its existing owner.
The periodic check releases the ACP connection and layout of a finished background
Planner when no local input, queue, other view, human wait or work needs it.
Default and the current tab stay open. This leaves ledger state and history intact.
Section associations route only active
ledger entries. The ledger is initialized
from the previous state-directory ledger when present, otherwise from recorded
origins; retained `.planner-state` files are not read. The previous ledger is left
intact and is not consulted after the workspace ledger exists. An absent or
duplicate recorded entry, invalid JSON, or a missing initialized ledger fails
closed. Concurrent cockpit updates use the adjacent `.lock` directory.

For manual editing, acquire that same lock before opening the file and release it
after saving, so cockpit updates cannot overwrite an editor buffer. For example,
in a shell with `ledger` set to the exact JSON path, run
`mkdir "$ledger.lock" && { trap 'rmdir "$ledger.lock"' EXIT; "${EDITOR:-vi}" "$ledger"; }`.
Use a separate shell for this command. If an editor or shell crashes with the lock
held, verify no editor is still using it before removing the empty lock directory.
Only edit the state; preserve workspace, adapter and session identities.

`plan planners` audits active ledger entries read-only and reports each as a
cleanup candidate or deferred, with its evidence and the live editor state it
cannot observe. To clean up, run `:CockpitPlannerCleanup` (or Normal `<Space>aF`
in an OCP chat buffer) in the owning cockpit editor. It takes that report and adds the `<Space>af` live checks for each entry
with an open tab (current request, tool execution, sending, execution,
handoff staging, recovery, queued or cancelled items, drafts, composer input and
additional views). Candidates and deferred entries are listed with their
reasons; nothing is preselected. Selecting a candidate rechecks both disk and
live state, marks it done through the locked ledger update and closes its layout
like `<Space>af`; an entry without an open tab is only marked done. With more
than one candidate, the first item `all N listed candidates` asks for
confirmation and then does the same for every listed candidate after one
recheck; entries that changed are retained with their reasons. The picker then
reopens with rechecked entries. Selecting a deferred entry only shows its
reasons. Cancel to stop. `plan planner-done ADAPTER SESSION` applies only the disk recheck and
cannot observe or close live tabs.

Review reconciliation is independent of that delivery path. At coordinator resume
and work boundaries, inspect `pending_reviews` in
`codex-delegate --repo /exact/assigned/repo --list` (also exposed by `--status BRANCH`).
This repository-scoped read includes workers with older origins, delivered reports,
and failed follow-ups; it neither adopts their conversations nor submits prompts.
Review only explicitly assigned workers. Record the exact report revision with
`--ocp review` as specified in `deploy/operations/delegation.md`, using the original
owner origin and the explicit reviewing coordinator origin. Review acknowledgements
survive restart and are idempotent; changed reports need another review without
another delivery. Future terminal reports retain checks and commits in the existing
notification ledger. Legacy historical entries may have only summaries; missing
checks are not reconstructed. Same-state edits retain the latest revision, not a
full revision history. Unassociated workers have no notification review entries.
No automatic service, origin transfer, resend, Action Required item, plan binding,
archive or merge is introduced. Delivery success still does not attest review;
only the coordinator's explicit evidence-based acknowledgement does.

After review, execute the next authorized coordinator step or send a necessary
scoped follow-up to the assigned worker using the delegation procedure. For an
accepted correction superseding Merge readiness, send through
`agent-send --window @ID --origin /exact/original-origin.json --repo /target/repo --revise-worker BRANCH -- "message"`.
Only confirmed tmux delivery withdraws the exact origin/Worker's unsubmitted Merge;
pending/sent approvals and unrelated actions remain. Delivery errors preserve
actions and the last successful revision record without adding an uncertainty
reservation. Only provably unsent failures may be submitted
after correcting their cause. Never replay uncertain delivery; inspect the exact
Worker and authoritative outcome through the existing report/review path before
a next request. The command does not retry transport. After the revised completed report,
record the existing Managed coordinator review before registering one fresh Merge.
Worker-owned execution keeps its existing optional independent review policy.
Generic `agent-send` invocations do not change actions. Resume
actionable assigned pending work at these existing boundaries without repeated
permission. Genuine external blockers, required user decisions/approval and
explicit pauses stop affected work; unrelated backlog ideas remain unapproved.
Exact merge approval, installation/settings permissions, origin ownership, task
binding and finalization-only archival remain unchanged. User inputs, existing
terminal-report notifications, and the running plan continuation checker below
can trigger turns. Recovery snapshots and running reports alone do not.

For a read-only incident integration check from this development worktree, run:

```bash
bin/codex-delegate --repo /home/dev/agent-config --list | jq '.[] | select(.id == "227a5daef69e49eb9cb3e4bdc5070bd9")'
bin/codex-delegate --repo /home/dev/dotfiles --list | jq '.[] | select(.id == "9ae199704eaa45ab9d080d5e1a5c5620")'
```

For non-finalized workers before explicit reconciliation, expect pending reviews
under each worker's original
`5354...` origin regardless of the active `74ab...` coordinator origin: the first
has a pending completed report; the second retains delivered and failed-delivery
reports, including the latest failed follow-up. Both incident workers acquired
authoritative finalization receipts during this investigation; they now correctly show empty pending reviews while retaining their
notification history. No live review acknowledgements are written by this check.
For still-unfinalized assigned workers, the coordinator must inspect the evidence
and record each reviewed revision explicitly after integration; it must not infer
heading failure from the unrelated tab-gap report. Automated fake ACP checks cover
busy/restart routing and duplicate suppression, not a real model's review quality.
The change is source-only until separately authorized integration/deployment.

Integration with `fix/ocp-me-message-queue`: land queue first, then recovery.
Recovery changes the `attach` call in `agent_config_delegate.lua` to identify
the default route. Its existing queue timer callback also returns immediately
if the timer is already closing, because scheduled callbacks can outlive timer
shutdown. This one-line lifecycle guard overlaps the queue owner's code; input
capture and FIFO delivery remain unchanged.
`agent_config_worker_notifications.watch(target, watch_queue)` still uses queue
entries with `adapter`, `session`, `claim`, `complete`, and `fail`; the queue must
claim before submission, acknowledge only successful completion, and retain
unsent notifications on close. Review overlaps in that watcher, the attach call,
`agent-acp.lua` reset hook, and shared fixture/docs files when integrating. The
new read-only `snapshot` CLI action does not replace any delivery API.

The active-shutdown fixture uses a separate real tmux socket and a scripted
worker, closes the plan while fake ACP is waiting for a response, restarts with
a newer unrelated provider session, observes an explicit running report, then
lets the independent worker report completion while OCP is down. It verifies
notification delivery to the original session once and no interrupted prompt
replay. No paid provider or user configuration is used.

`python3 tests/test_worker_notifications.py Notifications -q` exercises real
worker reports, Neovim and CodeCompanion with an isolated fake ACP server,
including busy FIFO, another active tab, restart recovery, duplicate suppression
and uncertain delivery. The fake server's next-action response verifies response
routing/rendering only, not an actual model's evidence review or judgment.
`OCP_REAL_MODEL=1 python3 tests/test_worker_notifications.py Notifications.test_real_model -q`
is the opt-in real Codex ACP check: it copies authentication into a disposable
CODEX_HOME, opens a new conversation, limits the model to read-only fixture
inspection, and checks the response and persisted tool calls. It never submits
to existing conversations or changes the user's notes/settings.


## Plan progress projection

For an explicitly identified plan task, the Planner records meaningful
transitions with `agent-task progress` (JSON on stdin), for example:

```sh
printf '%s\n' '{"id":"EXPLICIT_PLAN_ID","state":"running","actor":"coordinator","summary":"Worker checks passed","next":"Review diff and reported checks"}' | agent-task progress
```

The existing plan-task record owns `progress`; no additional state store exists.
`pending`, `running`, and coordinator/worker-owned `blocked` require a concrete
`next` action and do not request user input. `blocked` is transient bookkeeping,
not a third terminal state: execute authorized remedies or register the specific
human requirement as Action Required; only live worker evidence supports dependency
tracking without reconciliation. A completed worker report, ended
turn, absent pane, or pushed branch never implies done or a merge request.
Only existing authorized finalization owns task completion and archival.

For real user input, set/update an existing Action Required item first, retain
its returned ID, then submit `actor: "user"`, exact `origin`, and
`actions: ["ACTION_ID"]` instead of `next`. `needs-decision` requires decision
items; `needs-verification` requires verification items. User-owned `blocked`
can reference any real actionable category, including `manual` for a human-only
operation or an already warranted permission or merge request. The displayed next
action is the exact current
Action Required request, including verification commands and expected results.
A worker-associated action must belong to this exact plan ID. No progress update
creates, resolves, or grants an action/approval. Resolve only the handled action,
then update progress to the actual next actor. Coordinator review remains
coordinator work. Never manufacture checks or approval requests to fill a state.

The original trailing `<!-- agent-task:ID -->` stays unchanged. One indented
`Progress: STATE — SUMMARY; Next: ACTOR — ACTION` line carries a separate
`<!-- agent-progress:{...} -->` JSON comment with `id`, `state`, `actor`,
`actions`, and a `text` digest protecting edits to generated prose. The digest
is a conflict check, not task state. Projected comments never drive lifecycle.
`agent-task project` accepts `{ "id": "ID", "plan": "current buffer text" }`
and returns transformed text from authoritative records without writing files.
It preserves neighboring bullets and user details; an edited or duplicate
projection fails instead of overwriting user content. Legacy ID-only items
remain unchanged until their actual progress is explicitly recorded.

`progress` records the state, then asks the registered owning Neovim server to
project into its current buffer. Dirty buffers stay unsaved; clean buffers save
the projection. Disk conflicts block writes. If the editor is unavailable or a
projection conflicts, the command reports that state was recorded but projection
failed; reopen/reselect the same task and retry after reconciling edits. It never
falls back to overwriting disk behind a live editor. Action updates/resolutions
require the Planner to refresh progress; there is no background watcher.
No selected plan ID means no binding or progress update, including follow-ups.
These operations add no merge permission and never automatically finalize.

Focused checks: `python3 tests/test_plan_progress.py -q` exercises identity,
state/action correspondence, action updates/resolution, legacy tasks, edited
projection conflicts, neighboring content, and live unsaved Neovim buffers.

`agent-task timing PLAN_ID` prints a read-only JSON report of recorded progress
intervals, referenced Action Required ages, and explicitly linked workers.
`agent-task timing --worker BRANCH` reports a worker in the current repository,
including workers without a plan binding. Neither command projects, writes,
archives, or changes actions. Reports do not require a running editor or pane.

Meaningful progress changes (state, actor, summary, next action, or action
references) append timestamped snapshots to `progress_history` in the existing
task record. Identical retries retain the original timestamp. Previous legacy
progress is retained with an unknown start; timestamps are never backdated.
The report measures wall seconds between recorded transitions, with the final
interval ending at report time for unfinished tasks. Merged/completed tasks
have no known final interval end. State intervals can be stale until progress
is refreshed; they are not measurements of process activity or actual user
waiting. Open action age reuses its stored `created_at`; it is age since creation,
not cumulative waiting, and resolved actions have no inferred duration.
Worker wall time uses `created_at` to the latest explicit `report.reported_at`,
which may be a running or blocked report rather than completion. Missing or
invalid timestamps and reversed clocks yield JSON `null` (unknown), never zero.
Real active work and history before timestamped observations remain unknown.
There is no watcher, new event store, or change to completion/approval rules.

Focused timing checks: `python3 tests/test_task_timing.py -q`.


### Accepted chat work and notes-only editing

Accepting chat work does not require adding it to the plan. When the user
requests recording, retain original wording or a clearly labeled derived
description and use their explicit destination in the owning editor. Preserve
unsaved changes and existing identities, and check relevant entries for
semantic duplicates. Do not create a catch-all heading or overwrite a live
buffer through direct file writes. Details and routine remaining steps stay
with the existing task. Recording does not bind a task or complete branch work.
Existing authorized `agent-task finish` history/archival rules remain unchanged.

`plan --no-llm` opens the plan and common Action
Required list without CodeCompanion, ACP or a Planner. The normal `plan`
default remains unchanged and both modes share existing editor coordination.
In notes-only mode, action selection reports its exact reply adapter/session;
it does not start a model. Reopen without `--no-llm` to reply. The common list
uses one watcher per editor, not one per conversation, and retains the same
explicit action IDs and resolve semantics.

OCP records an `A` grant only when the user explicitly submits the
editor input, through the installed `agent-approval-marker` hook. Draft insertion,
history loading and programmatic notification submission do not record approval.
The cockpit passes the same approval directory to the hook and ACP process;
Codex ACP can launch app-server directly without the CLI wrapper. A non-Git
cockpit requires the exact form `A "/absolute/worktree"`. The existing target isolation, marker expiry and finalization protocol
remain unchanged. Source updates require separately authorized installation and
a fresh cockpit process before this path can be verified in a live session.


For opt-in context-pressure handoff, retained source recovery and scoped successor
notification ownership, see [Planner context handoff](orchestrator-context-handoff.md).
The completion boundary and existing continuation timer check eligibility; enabling
the policy or installing these changes remains a separate operation.

### Continuation polling

Start `AGENT_CONFIG_AUTO_CONTINUE=1 plan` to enable unattended continuation for
all Planner conversations and transferred Workers. With any other value, including
unset and `0`, the watcher sends zero continuation turns. Manual submissions,
explicit reselection of existing work and Worker completion notifications retain
their usual behavior. `:CockpitResume` clears a pause within the launch policy.

When enabled, each open conversation checks its exact origin every 30 seconds.
Closing a conversation removes its callback. The plan timer continues checking
Workers until the plan buffer unloads. Normal polling is state-only. It reads workers registered to that
origin, their existing report/review state, explicit plan bindings and progress,
open Action Required records, selected requests awaiting an answer, and explicitly owned coordinator progress records.
It does not read plan prose or select legacy items. Existing event notifications retain priority and their delivery protocol.

After a normal continuation completes transport but the same work remains, the
user-authorized stall exception queues a content-analysis turn through the same
ACP session and reservation lifecycle. It supplies the latest submitted user turn,
recent submitted conversation, assistant answers, and current task/action evidence.
The model must compare unanswered corrections/questions against the response,
identify stale blockers and unrelated approval disclaimers, and give the owning
coordinator a concrete authorized operation or diagnostic to carry out. Analysis
is advice, never new authority, approval, substantive progress, or completion.

Analysis is deduplicated by work/report identity and latest submitted user turn;
wording-only progress changes and automatic turns do not reset it. Subsequent
continuations carry the analysis answer as a restart foothold, without a retry
exhaustion state. Unfinished work must proceed to authorized action/diagnostics,
a tracked dependency with resumption, or an exact genuine human Action Required.
Unchanged genuine action waits stay quiet; a submitted correction after an open
action receives one inspection after a state-only observation. The action remains
open until its owning coordinator handles the response through the existing API.
Pauses, withdrawals, origin/recipient/handoff fences and send-time checks still apply.

Conversation capture observes actual ACP submissions and terminal answers, never
unsent Me buffers. It retains six recent turns and pins the latest user turn;
inputs/answers are bounded to 12,000 characters. Pre-existing conversation before
capture is enabled is not reconstructed. Capture failures remain diagnostic
context for the owning coordinator, not silent evidence of completion.

An exhausted orchestration remains open and idle. Its watcher continues polling for newly assigned authorized work. Ctrl+C cancels the current turn; `:CockpitPause` explicitly pauses automatic continuation and `:CockpitResume` resumes it immediately.

Fake ACP regressions check submitted evidence, deterministic analysis-answer
forwarding, deduplication, continued scheduling, wait/draft fences and persistent
watcher operation. They do not establish a real model's comprehension, useful diagnostics,
correct action reconciliation, or successful task execution. No paid/live model,
live conversation mutation, installation or live tab closure is part of these checks.

A delivered but unreviewed report, or a bound task explicitly naming the
coordinator as the next actor in `pending`/`running` state after a terminal worker
report, can request continuation. For coordinator work without a worker, record the already authorized next step using the existing progress API:

```bash
printf '%s\n' '{"id":"EXPLICIT_PLAN_ID","state":"pending","actor":"coordinator","summary":"Checks remain","next":"Run the authorized checks","origin":"/exact/origin.json","authorized":true}' | agent-task progress
```

This explicitly records `continuation_origin` in the existing task record and
`authorized: true` in its progress. It creates no plan ID or branch binding and
does not confer merge/install permission. Only use it for an existing explicit
plan ID and actual user authorization. Ownership cannot be transferred by a
progress update. Subsequent progress updates must explicitly attest authorization
for the next coordinator execution step again; omitted authorization permits only owning-coordinator inspection, never task execution.
Other origins and legacy prose/records cannot supply ownership. A branch binding
alone does not imply a worker: its original repository ledger is checked for an
explicit worker association. Worker-associated work keeps its report gates, and
another origin’s worker is never adopted.

Unfinished legacy records are also accounted for. Records with no continuation
owner are visible in the workspace containing their recorded plan source; a truly
ID-only record with no source is reported as unscoped reconciliation in any active
checker. This visibility is not assignment: these records never enter the execution
queue without an explicit reconciliation assignment. An explicitly different continuation owner is excluded. Missing ownership,
missing next-step authorization, and stale/closed user-action references appear as
coordinator reconciliation in `:CockpitQueue`. When exact ownership is already
established, they also enter the existing FIFO as inspection-only reconciliation.
Ownerless records remain visible but cannot be assigned by proximity. Independent
authorized items can still run. To assign already authorized inspection
of an exact existing record to one coordinator, use the existing progress API.
Use this registration only after the updated progress API, checker and queue prompt
are active together: older versions do not enforce the reconciliation scope.
Do not write scoped live records during a partial deployment.

```bash
printf '%s\n' '{"id":"EXPLICIT_PLAN_ID","state":"pending","actor":"coordinator","summary":"Reconciliation assigned","next":"Inspect original conversation ownership and authorization evidence","origin":"/exact/coordinator-origin.json","authorized":true,"scope":"reconcile"}' | agent-task progress
```

This explicitly assigns `continuation_origin` for inspection, not execution of the
original task. The prior progress remains in `progress_history`. It creates no
plan/branch association and cannot transfer an existing owner. Workspace/server
co-location never supplies this assignment. Only the assigned origin's existing
FIFO receives the `scope: reconcile` item, with the usual idle, reservation,
send-time and uncertain-delivery gates. Reconciliation may run alongside unrelated
user waits and independent authorized work. This command is an attestation of
already granted inspection authority, not a way to manufacture that authority.

The inspecting coordinator must then record the outcome through `agent-task
progress`: continue executable authorized remedies, reference a concrete existing
Action Required for human input, or record verified
original task authority with explicit `scope: execute`, `authorized: true`, and
the same exact origin. Scope survives blocked/wait updates; omitting it never
upgrades inspection into execution. If evidence establishes a different owner,
record that concrete blocker; progress cannot transfer ownership. Explicitly
withdrawn records cannot be reopened by reconciliation registration. Inspection
completion is not task completion, merge approval, or archival. The queue prompts
for this outcome; fake ACP tests verify transport and scope, not model compliance.

Legacy repair uses the existing editor-owned API, one verified task at a time:

1. Read the exact task JSON and its recorded conversation/worker evidence. Confirm
   the user-authorized next operation and exact origin from that evidence. A plan
   heading, shared workspace/server, or coordinator actor alone proves neither.
   If evidence is absent, keep reconciliation visible and have the coordinator
   establish ownership from the original conversation; do not bulk assign origins.
   An explicitly authorized reconciliation assignment above can wake that exact
   coordinator to inspect evidence without authorizing the original operation.
2. In the owning live editor, select the existing task if its server registration
   needs refreshing. Preserve unsaved plan edits and drafts. Use `agent-task progress`
   with the existing ID, concrete summary/next action, verified origin, and literal
   `authorized: true` as above only for already authorized runnable coordinator work.
   This does not bind a branch. A projection conflict/unavailable editor must be
   resolved through that editor; never overwrite plan.md or patch JSON as a fallback.
3. Track live worker dependencies and continue independent work. A `blocked` label
   alone is not a resting state: reconcile its concrete cause and run authorized
   remedies. For a genuine human requirement first register the precise Action
   Required and reference its open IDs with `actor: user`. Resolving those actions
   does not end the task: update progress to the actual next state afterwards.
4. For an explicit user withdrawal, record `state: withdrawn`, `actor: none`, a
   summary of the withdrawal and its reason in `next`, with no authorization or
   action IDs. This retains the record and plan item; it neither completes nor
   archives anything. Legacy blocked withdrawal records remain blocked until this
   explicit repair; the checker never interprets their prose as permission to resume.
5. Read `codex-delegate --ocp continue` with JSON stdin `{"origin":"/exact/origin.json"}`
   to verify classification. The next existing timer tick sees repaired authorized
   work; queue reservation and send-time checks still apply. Completion/merge evidence
   overrides stale progress, and only the existing finalization path archives work.

Selected requests enter the existing FIFO with an exact-origin question ID.
The origin-local `.actions/.questions` record retains the original selected text
and answer/investigation-only scope, without creating a plan binding. Initial
submission is `sending` until its successful transport callback; uncertain sends
are not replayed. A successful turn leaves the question pending unless the
coordinator explicitly records the answer outcome. The payload supplies the
origin and ID for `codex-delegate --ocp continue-question` (JSON stdin):
`op=update`, `state=done`, `actor=none`, and `reason` describing the supplied
answer. A human wait requires `state=blocked`, `actor=user`, a concrete `reason`,
and `actions` containing valid open Action Required IDs. A blocked question without
those references returns to answer/investigation reconciliation. Resolved or stale
actions are re-evaluated; closing an action never answers the question. Loading the approval skill
must not displace the substantive question; question tracking grants no authority
to implement, delegate or merge. These records track the response obligation
for any selection; interpretation of an implementation request still requires
its own user authorization.

Context handoff captures these exact question IDs in the acknowledged scope and
retains their original origin and answer-only authorization. Late source questions
are not adopted. Inherited question or unbound-worker progress updates pass the
original `origin` plus the active successor's `recipient`; retired sources cannot
update them. Uncertain question delivery prevents handoff, and changes to question
state or unbound-worker progress during staging invalidate activation. Scoped
continuation responses retain origin-tagged status as well as actionable items.
Report reviews also require the active recipient and inherited worker scope;
`reviewer` records who inspected the report, without changing its original owner.

For a reviewed worker without a plan ID, include `progress` in the existing
`--ocp review` request, or update it later through the same worker ledger:

```bash
printf '%s\n' '{"origin":"/exact/origin.json","worker":{"repo":"/target/repo","branch":"fix/task"},"progress":{"state":"pending","actor":"coordinator","next":"Recover the completion record within existing authorization"}}' | codex-delegate --ocp progress
```

Allowed states are `pending`/`running` (coordinator), `blocked` (the actual actor
and block reason in `next`), or `done`/`none` (no coordinator work remains).
This does not finalize or archive the worker. A changed worker report clears
that next-step attestation; review the new evidence before recording it again.
Plan-bound work continues to use plan progress. Existing reviewed legacy workers
are not retroactively attested or adopted.

`:CockpitQueue` shows each conversation's continuation classification,
last check time, next actor, and work/wait/block reasons. Background
checks update this presentation without changing tabs, cursor, drafts or
transcript history. Authoritative finalized receipts replace stale worker-wait
presentation on the next check; they never replay or finalize work.

Finalized/merged/completed work does not resume. A running report plus matching
tmux server, pane ownership, live Codex process and an active lifecycle event in
the explicitly bound Codex rollout remains tracked as a dependency, as does a worker
with matching live evidence that has not yet written a terminal report. A surviving
process after turn completion is not busy. Missing or ambiguous lifecycle evidence requires
coordinator inspection before any follow-up. Valid user waits and worker-associated
open actions pause the affected work. A blocked label, stale action, malformed
progress or missing report alone cannot silently exclude owned unfinished work. An unrelated action does not
suppress independent work. Pending notifications remain with event delivery;
`sending`/`failed` delivery is never retried through continuation.

The checker scans records even while conversations are busy or queued; only idle
owners can receive continuation. Malformed records produce path-specific repair
diagnostics without suppressing other records. Only missing IDs are repaired from authoritative record filenames under the task
lock with prior JSON retained in a `.before-id-repair` sibling. Conflicting IDs or
backups require inspection; all other ambiguous schema repairs remain coordinator work.
No ownership, task content, approval, completion or binding is reconstructed.
It rereads state immediately
before enqueueing and again before sending through the existing FIFO, preserving
Me drafts and the exact ACP session. A locked origin-local
`.actions/.continuations` ledger holds one tokenized in-flight reservation per
origin, shared by competing editors. A queued reservation expires after 120 seconds;
the exact token must still be current at the final send-time state check. Known
unsent cancellation, enqueue failure and successful turn completion release it.
The next 30-second tick reevaluates remaining work. Authorized coordinator
pending/running work is resent even when its revision did not change. An
inspection-only reconcile item is delivered once per evidence revision: after a
completed delivery the owner's `.actions/.reconciled` ledger fences that exact
revision, and only changed evidence (or a failed delivery) sends it again. The
owning coordinator must execute the concrete repair or record a valid human requirement
through Action Required; an unchanged blocked note is not an outcome. A draft or
active typing (Insert mode) in the owning composer defers the continuation to a later
poll; an unsent automatic prompt left by a pre-transport failure is not a draft. This is state reevaluation, not replay of an operation or authority to
execute stale instructions. Drafts and the existing queue remain authoritative.

Once submission starts, time alone cannot expire the reservation. Known pre-transport
failures release it; observed ACP terminal responses release stale local queue entries.
New reservations record exact editor/ACP process start identities and observed children;
when the recorded ACP execution and its children have stopped (even if the editor survives), the watcher retains the old reservation as
recovery evidence and rechecks current TODOs. This starts a fresh reconciliation turn,
not a replay of the previous operation. Exact-session ACP reconnect preserves ownership.
Legacy revision lists and sending reservations without process evidence are retained
verbatim as `uncertain` in the same ledger. If owned unfinished work needs attention,
the existing snapshot/claim/start path can reserve a fresh **inspection-only** turn;
claim requires live editor/ACP identities. It does not resend the old operation or
establish that it was unsent. Current inspection reservations still serialize editors.
No actionable TODO (including valid human waits or all work done) means no new turn
merely to clean up a historical reservation.

The coordinator compares actual session, process, delivery and result evidence.
When the original outcome is proved, use `codex-delegate --ocp continue-release`
with JSON `origin` and `reconciliation` containing the snapshot's `uncertainty_digest`
as `digest`, `outcome` (`not-sent` or `finished`), and concrete nonempty `evidence`.
The exact digest prevents reconciling a replaced record; the old record and outcome
are retained in `history`. This is an explicit owning-coordinator attestation, not
automatic semantic verification of that evidence or task completion. An active
inspection reservation stays fenced until its ordinary release. The next tick can
resume ordinary authorized work after reconciliation.

A legacy execution lease similarly permits only the exact claimed inspection token
and matching editor/ACP identities. Normal inspection release restores the old lease.
After independently verifying the old session stopped and reconciling its effects,
the existing `handoff` operation `abandon` (`stopped: true`, concrete `summary`) archives
its evidence in continuation history and clears the old lease while preserving any
active inspection lease. Irreducible uncertainty remains retained; it never expires,
and still prevents handoff/ownership transfer. The coordinator must expose a concrete
human-only requirement when evidence cannot be obtained through authorized inspection.
Unreviewed uncertain worker reports enter reconciliation without retrying or changing
their notification delivery. An explicit review of the exact report revision and its
next progress closes that inspection obligation; independent work can then proceed.

Polling performs no merge, action resolution, archival, installation or settings change.
Deterministic recovery identifies metadata/process evidence and reserves the inspection;
judging external effects and supplying truthful reconciliation evidence remains the
coordinator's responsibility. Fake ACP regressions cover recovery fault paths; the
separate opt-in real cockpit test establishes actual model continuation for multiple
independent TODOs and inconsistent progress, not real-provider fault injection.

Limits: apart from selected answer obligations and explicitly assigned unbound
worker progress, coordinator work requires an explicit existing plan ID and its
owner/authorization attestation. Terminal workers lacking explicit progress are reported as missing
state instead of inferring a next action. Dependency release requires the
coordinator to update the existing blocked progress; there is no dependency graph
or prose-based authorization inference. Worker-associated actions apply to that
worker; unassociated actions cannot be mapped to a task by their text. When an
unbound worker and an unassociated action coexist, classification is reported as
missing and routed to inspection-only reconciliation; explicitly bound independent
progress remains eligible. Unfinished owned inspections are delivered once per evidence revision until a concrete outcome or valid wait is recorded. This does
not infer ownership for arbitrary accepted chat tasks or revive historical work.

Isolated checks (no provider/model calls):

```bash
python3 tests/test_work_continuation.py -q
python3 tests/test_worker_notifications.py Notifications.test_continuation_queue -q
```

Read-only research with an existing exact owner and coordinator authorization can
record its explicit answer without a question delivery or implementation finalization:
`agent-task answer-outcome` accepts JSON stdin with `id`, `origin`,
`research_only: true`, `answer`, and `evidence`. Bound/merged/completed tasks are
rejected. The coordinator attests the research scope and actual answer; the checker
cannot infer those from prose. Answer history remains in the task record, the plan
is not archived, and resuming research requires explicit authorization.

After the user explicitly concludes that no development is needed and closes that
exact selected task, the owning coordinator may run `agent-task close-research`
with JSON stdin: `id` (the single explicit plan ID), `origin` (its existing exact
owner), `question` (the exact selected question ID), `no_development: true`, and
`user_request` (the actual closure instruction).
This is a separate attestation of the user's closure, never inferred from an answer,
question delivery, worker completion, or a turn ending. Clarify ambiguous targets;
do not supply this attestation without that explicit instruction. Normal selection
records the prepared plan IDs on the question at `continue-question start`; later
updates cannot add or replace that association. Mark that question answered with
`continue-question update` (`state: done`, `actor: none`, substantive `reason`).
Closing checks the delivered, answered question's exact origin and selected plan
ID. This path does not require or create plan progress, continuation ownership,
or implementation authorization. Marking the question answered alone never
archives. Old questions without recorded plan IDs cannot retroactively acquire a
link; reselect the exact task and answer the new question. The existing
`answer-outcome` path remains available for research that already has explicit
coordinator authorization and exact ownership; omit `question` for that path.

Closure rejects Git bindings, branch groups, PR/merge receipts, missing answers,
and mismatched ownership. It requires the owning editor and never falls back to
direct file writes. The existing editor archive moves only that ID's bullet and
children to its recorded `done.md`. Research closure declines before mutation
if either live plan/done buffer is dirty, reporting a pending close. Explicitly
save those edits normally, then retry; it never silently saves unrelated edits.
The existing Git archive behavior is unchanged. Editor conflicts also stop
closure. Retry the same `close-research` request after resolving the reported
failure; existing archive identity checks prevent duplicate entries, including
a partial done write. Successful closure records `research_closure` and completed
state without a merge receipt or branch. Existing Git finalization gates remain
unchanged for implementation tasks, including the task implementing this feature.

In `plan.md`, Visual `<Space>af` manually completes exactly one selected
top-level task and its children after choosing Success or Ended unresolved.
Cancel is the default; Enter and Esc cancel. Selecting a child selects its owning task.
Multiple tasks and dirty live plan/done buffers are rejected without editing them.
For a Git-bound item, the same selection archives only its subtree, preserves
branch bindings and existing receipts, and requires no PR lookup. This direct
human operation does not require a research answer or grant Git finalization approval. It uses the owning editor's existing
archive, snapshots and identity-based retry protocol; no disk-only fallback is
available. On a write failure, preserve/reconcile the reported editor state,
explicitly save any intended edits, then retry the same ID with
`printf '%s\n' '{"id":"TASK_ID","confirmed":true}' | agent-task manual-complete`.
Alternatively, if the original item remains in the clean plan, reselect it with
`<Space>af`. Retrying cannot append a second copy to done; conflicting archived
content remains blocked. The chosen outcome is saved in the task record before
archival and included in done; retry with the same outcome. An ID retry of a
legacy record without an outcome preserves that absence rather than guessing.
A successful manual completion
records `manual_completion` and `completed`. It creates no Git receipt.

Opt-in real provider check (isolated homes, credentials copied privately, production
30-second timer, two independent research TODOs including inconsistent progress
reconciled from retained authorization history, no live plan/settings writes):

```bash
OCP_REAL_MODEL=1 python3 tests/test_worker_notifications.py Notifications.test_real_continuation -q
```

### Selected-plan kickoff preflight

A plan-derived kickoff must retain the selected task and latest explicit user
authorization. Discussion of another worker or branch is context, not a target
change. A later “start implementation” refers to that task unless the user
explicitly redirects it; clarify an ambiguous referent before launching. Pass the
selected saved ID with `codex-delegate --plan-task ID`. Named redirection must
follow the newly authorized target, not an older selection.

The editor keeps a human-selected scope in the live conversation, bounded by its
ACP session identity. Saved selections change scope in FIFO delivery order. Later
Me submissions, direct or queued, carry that scope into their execution lease;
ordinary worker discussion and branch questions do not change it. `:CockpitScope`
shows the current scope (also shown in `:CockpitQueue`). To redirect, select another
saved item, or use `:CockpitScope chat` for independent chat work when idle with an
empty queue. A new/reset conversation starts without this scope. These choices
identify a target; they neither grant permission nor require repeating an approval
already given for that target. Named redirection must use the corresponding scope
choice before launch; do not bypass the guard by omitting the plan ID.

Before creating task state, a worktree or a tmux window, the Codex branch launcher
checks that its process descends from the lease's ACP process with the same
process start identity. A scoped launch must specify a nonempty subset of the
selected IDs. Steering Me into an active request updates the lease to the same
human scope using its exact token before transport, including when steering into
a system continuation. Existing saved-marker/repository validation and exact
merge approval still apply. This checks target correspondence, not the meaning
of authorization text; keyword matching cannot establish permission.

This is not an origin-wide selection lock. System continuations/notifications,
other owners and direct CLI/non-plan workflows do not inherit the human scope.
No scope is persisted across editor restart, recovery or session replacement.
Legacy editors, absent owner/process evidence and launches outside the owning ACP
process tree remain governed by the prompt rule, not mechanically prevented. The
minimal evidence needed is the human-selected IDs (or explicit chat scope), their
editor/session identity and delivery order, attached to the live turn lease.
Restoring that scope across recovery would require an explicit editor-owned scope
restoration protocol; this change does not claim that protection.

### Mobile Action Required companion bridge

`agent-task action-web --workspace ABSOLUTE_WORKSPACE` reads one JSON object from
stdin and writes one JSON response. The trusted caller configures the workspace;
request bodies cannot select origins, runtime paths, commands or reply content.
The JSON command remains a local companion transport. The standalone HTTP host
below proxies only `list` and `submit`; local cleanup is never exposed over HTTP.

`{"op":"list"}` returns `{"items":[...]}` from durable origin records, without requiring an editor. Sent replies are hidden
except deferred Verify responses; pending replies remain visible.
Rows contain `id`, opaque `revision`, `owner` (a display string), `category`, `title`,
`request`, and optional `candidates`, `reply: {"content":"..."}`, `delivery` and
`response`. Internal origins and routing metadata are omitted. Without a saved
name, missing owning conversations show unavailable. Merge/Permit without a registered reply omit
`reply` and cannot send.

`owner` uses the authoritative task `branch` for transferred Workers (fallback
`Worker`). Planner names are persisted beside the immutable origin as
`ORIGIN.json.display`, with `{"name":"..."}` from the existing cockpit label,
chat title, or `Chat N`. The origin publisher refreshes this display snapshot;
listing reads it without Neovim. Existing origins without that snapshot retain
the optional editor title lookup and unavailable fallback. Display names are not
routing identity or approval/revision authority, and a saved name does not prove
the conversation is connected. Planner submission still has the runtime
limitation below. Enter submissions use the same `submit` operation.

Submit `{"op":"submit","id":"...","revision":"...","choice":"...","answer":"..."}`.
Decide accepts `candidate` (an exact registered literal) or nonempty `other` text.
For native prompts, `accepts_custom` indicates whether a custom-answer mapping is available.
Verify accepts `verify-worked`, `verify-failed` with optional detail in `answer`,
`verify-defer`, or nonempty `other` text. Manual accepts `manual-done` or `manual-unneeded`, with optional detail in `answer`.
Merge/Permit accept only `registered`, with no answer, using the stored reply.
Cancel stays browser-local. Success is `{"ok":true}`; expected errors return
`{"error":"...","code":"stale|pending|unavailable|invalid"}` and exit nonzero.
Refresh after stale results; uncertain pending delivery must not be retried blindly.

Local callers may also send
`{"op":"cleanup","id":"...","revision":"...","choice":"withdraw","answer":"..."}`.
Required fields are `op`, `id`, `revision`, and `choice` (strings); `answer` is
optional text, defaulting to empty. Choices are `withdraw`, `done`, and `result`;
`result` requires nonempty text. No other request fields are accepted. The ID must
identify exactly one open record in the configured workspace, including sent rows
that normal `list` hides. Resolution uses the same cleanup guards and audit as
`action-popup --json`, under the existing per-origin lock. Success returns
`{"ok":true,"item":RESOLVED_RECORD}` with the full retained record for local owner
review; safe cleanup guard errors use the JSON error envelope above with specific
reasons (`stale`, `pending`, or `invalid`), without editor access. The popup JSON
list/resolve interface remains available, including its no-write `cancel` choice. Browser HTTP
requests with `op=cleanup` are rejected before invoking the local command.

The fingerprint includes exact origin, execution route, and all reply revalidation
fields. IDs must be unique in the configured workspace. Transferred Worker actions
use the existing `worker-send` path directly, with no Neovim process or socket:
immutable worker/session/pane identity, idle evidence, continuation reservations,
and durable pending-before-transport guards remain enforced. Decide/Verify/Manual
are framed as user data; Merge/Permit send only their displayed registered literal.
Manual results sent to a Worker stay open until the Worker handles them.

**Planner runtime limitation:** the existing Planner ACP stdio connection, FIFO,
execution lease and editor submission approval hook reside in CodeCompanion.
No standalone reconnectable Planner endpoint exists. Planner replies therefore
still use the optional existing editor bridge, requiring one connected exact
workspace owner. An absent/ambiguous owner fails unavailable before claiming,
resolving or approving anything. No new session, competing owner or daemon is
started. With that owner available, the existing queue, drafts, exact-session
checks, explicit Merge hook and Manual closure behavior are retained. This change
does not establish headless Planner delivery; that requires a separately designed
extraction of the live ACP owner/queue/permission lifecycle.

Run `python3 tests/test_action_web_headless.py -q` for editor-free Worker reply
paths and explicit unavailable Planner behavior, and `python3 tests/test_action_web.py -q`
for isolated legacy Planner queue/session/draft/approval regressions. The tests
use deterministic transports, not a live model or browser deployment.


### Standalone Plan Web HTTP UI

To open the cockpit and host its task request form for the lifetime of the editor,
run `plan --web`. The default URL is `http://127.0.0.1:8765`. For a phone on
the same trusted LAN, specify the address the phone will open. For example:

```bash
plan --web --bind 0.0.0.0 --host 192.168.1.20 --port 8765
```

Connect with the printed owner token or the configured token described below.
Choose a plan section, enter the request, and press **Submit task**. This
authorizes delegation of that request within the section's routing and Git
permissions. The owning editor saves the task marker and queues the request for
the section's Planner. **Check task** checks the same submission. If the plan has
an unsaved draft, save it in the editor when ready and press **Retry task**.
After a partial failure, keep the section and text unchanged and retry in the
same browser page. The marker identifies the saved item across retries.
An uncertain Planner delivery requires inspection in the owning cockpit.
A queued submission does not confirm Worker startup. The standalone command
below serves the existing Action Required interface.

The host and minimal searchable UI live entirely in agent-config. They use only
the Python standard library and require no separate application or installation.
Run from the development checkout (replace the workspace and LAN address with the
exact workspace used by your running plan cockpit and this machine's LAN IPv4):

```bash
./bin/agent-task plan-web --workspace /absolute/plan/workspace --bind 0.0.0.0 --host 192.168.1.20 --port 8765
```

The workspace must be an existing absolute directory owned by the launching user
and not writable by group/others. Run as the cockpit owner, using its normal state
environment. Discovery uses existing ownership records and does not need `TMUX`.
The host checks the same exact-workspace cockpit through the companion bridge;
missing, disconnected or ambiguous owners cannot receive replies.

For a local-only check, use `--bind 127.0.0.1 --host 127.0.0.1` instead. The command
prints the exact HTTP URL and a new ephemeral owner token. On a phone on the same
trusted LAN, open that URL (including the port), enter the token and press Connect.
Use Search requests to filter, select a request, review its full text and any
registered approval preview, and explicitly choose a response. Refresh fetches new
revisions and retains answer drafts in memory; a full page reload clears drafts.
Successful sends clear the sent draft. Cancel only closes the local detail view.
Verify Defer remains actionable after Refresh. Merge/Permit without a registered
reply show send unavailable; the browser never composes approval content.

HTTP is plaintext: tokens, requests and answers can be observed or modified by
anyone able to intercept the connection. Use only a trusted LAN for testing, not
public exposure or an untrusted network. The token grants access to this owner's
configured workspace. Keep it private. It is sent in an Authorization header,
never in the URL, and retained in browser session storage until Forget token and
drafts or tab closure. Ctrl+C stops hosting; restarting rotates an automatically
generated token. A configured token remains the same until you change it. The
public HTML/CSS/JS shell contains no action data; all data access requires the token.
No TLS flags, adapters, proxy integration or deployment setup are provided.

To reuse a token, set `AGENT_CONFIG_PLAN_WEB_TOKEN` before launching. When unset,
the server generates and prints a fresh token as before. A configured token is not
printed. An empty value, spaces, control characters or non-ASCII text are rejected
rather than silently replaced. Use a long randomly generated token (for example,
`python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`) stored in 1Password.

After configuring/authenticating the 1Password CLI, replace the secret reference
below with the reference copied from your token field. This subshell stops if
`op read` fails and does not export the token to your parent shell:

```bash
(
  AGENT_CONFIG_PLAN_WEB_TOKEN="$(op read 'op://Private/Plan Web/password')" || exit 1
  export AGENT_CONFIG_PLAN_WEB_TOKEN
  exec ./bin/agent-task plan-web --workspace /absolute/plan/workspace --bind 0.0.0.0 --host 192.168.1.20 --port 8765
)
```

Use the same saved token in the browser Owner token field. This is bearer-token
authentication; 1Password stores/provides the token, not an SSO integration. Existing
running servers keep their current token until stopped and relaunched.

The server accepts only its configured exact Host and API Origin, JSON POSTs with
bounded bodies, and the existing bridge request fields. It provides no CORS access,
path selector, executable selector or shell command endpoint. An async subprocess
invokes the fixed companion CLI with a 20-second timeout and no shell. HTTP errors
retain stale/pending/unavailable/invalid distinctions. After any send attempt,
refresh and review before retrying; a timeout may follow an already delivered reply.
Concurrent sends for the same action are rejected and durable editor claims remain
the final duplicate barrier. Hosting does not change the watcher or resolve actions
merely because a response was sent.

Focused checks (from the repository root):

```bash
python3 tests/test_plan_web_server.py -q
python3 tests/test_action_web.py -q
python3 tests/test_action_web_headless.py -q
python3 tests/test_cockpit_actions.py -q
```

`test_action_web.py` runs both CLI and authenticated standalone HTTP delivery into
an isolated real Neovim/CodeCompanion cockpit with a deterministic ACP fixture and
held ownership record. It verifies owning session, draft preservation, registered
approval markers, stale/duplicate refusal and Verify defer followed by a result.
It does not establish live-model behavior or a real phone/network deployment.

For the optional browser regression, install Playwright independently in a temporary
directory; no application runtime package dependency is needed:

```bash
npm install --prefix /tmp/agent-config-action-browser --no-audit --no-fund playwright
PLAYWRIGHT_BROWSERS_PATH=/tmp/agent-config-action-browser/browsers /tmp/agent-config-action-browser/node_modules/.bin/playwright install chromium --only-shell
PLAYWRIGHT_BROWSERS_PATH=/tmp/agent-config-action-browser/browsers PLAYWRIGHT_MODULE=/tmp/agent-config-action-browser/node_modules/playwright node tests/plan_web_browser.cjs
```

The browser check authenticates against the real standalone server, then uses
fixture action responses to exercise forms at 390px and 1280px widths. The separate
HTTP cockpit test covers real editor delivery. Browser fixtures do not establish
live worker integration. The LAN procedure above is for optional real-phone testing,
not a required repeat of the automated synthetic checks.

## Explicit parallel integration

For a single saved selection split across branches, obtain one scoped delegation
approval covering the named branches, assignments and integration checks.
The original Planner starts one managed Worker per branch concurrently. For
example, with the selected ID, exact origin and authorized prompts in variables,

```bash
scope=(--ocp-origin "$origin" --plan-task "$id" --plan-branch one --plan-branch two --plan-branch three)
codex-delegate "${scope[@]}" one "$first" &
codex-delegate "${scope[@]}" two "$second" &
codex-delegate "${scope[@]}" three "$third" &
wait
```

Check each launch and report separately. The first binding fixes membership
and the Planner. Reselecting the saved item routes to that Planner. Keep one
progress entry and review each Worker's checks and current commit separately
with `--ocp review`. Start the integration below with all Worker repository and branch pairs and the
current default branch commit. Run the agreed checks in the returned clone.
Include `"plan_task":"ID"` and boolean `"passed":true` or `"passed":false` in
the integration-result request with the exact commits, worktree and outcome.
Only a passing clean snapshot with all reviews allows finalization.

Each worktree still requires its own exact human `A` and normal
`agent-task finish --worktree` procedure. The finish hooks carry an opaque
`ID:WORKER_ID` receipt key. Keep the reviewed heads unchanged during
finalization. Only the last successful cleanup can archive the parent, once
all individual squash receipts verify and the final tree matches the tested
tree. A mismatch retains the evidence and leaves the item open.

When the user explicitly asks to test named workers together, the owning
conversation can start an integration with the exact origin, Worker repository and branch pairs and
base commit. It must first identify the intended workers and their common
repository; this command never discovers or selects workers by itself.

```bash
printf '%s\n' '{"origin":"/absolute/origin.json","workers":[{"repo":"/target/repo","branch":"fix/one"},{"repo":"/target/repo","branch":"fix/two"}],"base":"FULL_BASE_COMMIT"}' | codex-delegate --ocp integration-start
```

The result records the exact committed heads and an isolated temporary clone.
The existing continuation watcher assigns integration testing to the owning
conversation; it does not start another process or change the workers. The
tester inspects conflicts and dirty worktrees and runs the checks appropriate
to the request. On a later worker commit the watcher dispatches another
continuation. Use `integration-status` or `integration-refresh` with
`{"origin":"/absolute/origin.json","id":"INTEGRATION_ID"}` on stdin. A refresh
builds a new clone and retains the previous one, including local edits. Source
worktrees and their uncommitted changes are never integrated or removed.

Record each concrete outcome with `integration-result`, passing the exact
`origin`, `id`, `worktree`, `commits` mapping from status and a nonempty
`result`. Status identifies outdated results with `result_current: false`.
If a real operation needs human verification, set an Action Required Verify with
an `integration` object containing the same `id`, `worktree`, and `commits`
plus `operation` and `expected`; the request must include the path, each
commit, operation and expected result. A changed head or dirty worker or
integration worktree marks that Verify stale and prevents submission as current. Do not create a Verify
for automated checks. No temporary integration branch is pushed or merged.

For continuous publication to `origin/seen`, see the [integration watch skill](../deploy/skills/gbatch-watch-skill/SKILL.md).

## Task DAG and autonomous dependency resolution

The Codex Planner analyzes real code/contracts, required outputs, build order,
and integration evidence within the approved task scope. It registers exact
Plan IDs and prerequisite reasons using `agent-task dag` (JSON on stdin).
The DAG shares the existing Plan ledger and its lock. No additional daemon,
polling loop, model service, or change to the 30-second watcher is required.

For multiple already selected and authorized tasks:

```json
{"op":"set","origin":"/absolute/existing-origin.json","nodes":{
  "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa":[],
  "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb":[
    {"id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","reason":"Consumer imports the interface defined by A"}
  ]
}}
```

When an approved `merge: auto` task benefits from separate independently
verifiable branches, the Planner can expand it into internal task IDs:

```json
{"op":"expand","origin":"/absolute/existing-origin.json","parent":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","tasks":[
  {"key":"contract","description":"Implement the agreed API contract"},
  {"key":"consumer","description":"Implement and test the consumer","dependencies":[
    {"id":"contract","reason":"Consumer needs the contract in main"}
  ]}
]}
```

Children inherit the confirmed root's repository, origin, plan marker and
verification policy, not new execution or merge authority. Each child has its
own exact `--plan-task`, Worker spec, branch, review and receipt. No synthetic
Markdown bullets are inserted. A stable child key yields a deterministic ID;
retrying the same expansion cannot create duplicate children. Expansion is
limited to a saved, unbound, explicitly authorized auto-merge Git task without
a fixed branch. The parent cannot be delegated or manually completed while
expanded. Only the root bullet is moved to done once all child integrations
and receipt completions are verified. `agent-task complete PARENT_ID` retries
root archival without redoing implementation.

Inspect the graph using:

```json
{"op":"status","origin":"/absolute/existing-origin.json"}
```

The output lists execution and integration waves, dependencies, exact IDs, current branches,
launchable nodes and derived states (ready, waiting, replan, aggregate,
satisfied). Launch independent launchable nodes concurrently. A bound node is
not a new launch. Binding, Codex delegation, continuation and finalization
consult the DAG. An edge defaults to `"phase":"execution"`: both launch and
integration require its prerequisite. Use `"phase":"integration"` only when
an agreed interface or other evidence permits independent development. That
edge does not block launch, but still gates the final merge. Same-repository
prerequisites must actually be ancestors of the assigned feature at the
applicable bind/finalization gate; a later discovered prerequisite
requires merging the verified default into the feature, rechecking the work
and reporting the new revision, not rebasing or rewriting history.

Dependencies resolve from a verified squash receipt on the recorded default,
individual finalized parallel receipts, a reconciled PR with locally available
base-branch ancestry, or explicit successful manual/read-only outcomes.
A completed Worker report, a branch in seen, a missing worktree, withdrawal
or an unresolved archive is not success. A missing/invalid prerequisite or
withdrawal routes inspection back to the original Planner. Revision of existing
edges uses `op: set` with a nonempty top-level `reason`; cycles are rejected
without partially applying the graph, and revisions are recorded. A bound
single-branch task can acquire a discovered dependency under the same
repository integration lock as gfinish; an active turn is not killed, but
continuation and finalization are gated. PR-bound, finalized and legacy parallel
tasks cannot have their dependencies rewritten. Cross-repository/other-origin
prerequisites may be referenced within the same plan/history, without granting
authority to their owner or Worker. Old PR receipts without a recorded base are
not assumed valid dependencies.

The existing watcher automatically reconsiders a waiting node at its next
normal poll when a prerequisite integrates; it does not generate extra turns
just to check waiting tasks. A dependency conflict that changes the approved
scope still needs the existing real human decision/approval. Semantic discovery
is the Planner's task analysis (not a heuristic inferred from branch names or
file-overlap alone); the DAG supplies deterministic validation, gating and
receipt-driven scheduling. The DAG is optional for simple tasks and does not
replace seen or the existing integration/approval policies.

### Seen feedback and shared verification

Seen remains the speculative integration branch. Its existing watcher records
the exact main/source tips and attempted prefix when a textual conflict occurs.
Current conflict paths, overlapping branches, bound plan IDs and downstream
dependencies are evidence for the owning Planner(s), independent of which
Planner started the watch. A collision does not establish a directed dependency.
The [standalone seen Planner](../deploy/skills/gbatch-watch-skill/SKILL.md)
resolves text conflicts in a disposable index for seen alone. It can request
essential clarification under existing Worker delivery gates. A local seen
resolution grants no authority to revise source branches or finalize work. A failed single-feature verification can instead
route directly to its already authorized Worker, while a failed composite
prefix goes to the owning Planner for interaction analysis.

Opt-in automatic integration tasks may additionally set
`verify-cache: ./scripts/verification-fingerprint` in the saved agent-target
block. See [merge approval](../deploy/operations/merge-approval.md) for the
contract. The existing seen watcher speculatively checks matching immutable
prefixes outside its lock; successful exact-tree receipts can be used by
automatic finalization. No new daemon or fixed Planner-to-Worker cardinality
is introduced.
