---
name: handoff
description: Update a shared task note so another session can continue without the transcript; use on request and before stopping with unfinished work.
---

# Handoff

Use the backlog skill's shared `.agent-tasks/` storage and `agent-backlog` CLI.
A handoff records an actual pause or session boundary; it is not a substitute for
continuing actionable authorized work. Keep routine next steps in existing task
progress, not new plan TODOs. Preserve explicit bindings and archival boundaries.

1. Resolve the intended task with `agent-backlog selected` or the user-provided
   full ID. If unbound, list summaries and clarify ambiguous intent. For a new
   active task whose recording is authorized, `add 'Title'` then `select ID`.
   Never guess from a worktree/branch or overwrite another task's note.
2. Commit and push completed changes when authorized and possible. A Git failure
   must not prevent note saving: record the exact failure and unfinished state.
3. Read `agent-backlog show ID`, then update the same note with
   `agent-backlog save ID < /path/to/prepared-note`. Input is the complete body,
   without the managed first-line header. Preserve relevant previous decisions
   and user prose; no separate progress file. Prefer about 60 lines, as practical:
   - Goal: full objective and constraints, including any broader unfinished work.
   - State: completed segment, branch/commit/worktree hints, uncommitted work,
     commit/push results and blockers. Never claim a push was verified if blocked.
   - Decisions: choices and reasons.
   - Checks: exact commands, actual results, unrun checks.
   - Open problems and next steps: concrete ordered actions.
   Include an automatic freshness marker verbatim when requested.
4. `save` records the actual current worktree, branch, HEAD and Git status in the
   same note's header; it does not commit, push, or mark the task complete. Save
   from the worktree whose Git state you describe. Branch/worktree paths are
   hints; the original-root note is durable storage.
5. Report the task ID and `takeover` invocation for a new session. Keep the note
   after finishing a segment. Close it only when the whole goal is complete or
   explicitly requested, using `agent-backlog complete ID`, never by deleting it.

Use explicit IDs once resolved, including across concurrent worktrees. If shared
storage is denied, follow normal approval and report the blocker; no local fallback.

For manual use, `backlog` lists task summaries and `handoff` displays the selected
note. Both accept `edit [ID]` to open that task in `$EDITOR` (default `vi`). Without
an ID, they use the worktree selection. Human commands initialize empty storage:
import/select a single legacy source (keeping it intact), or create/select an
empty note for `handoff`/`edit` when none exists. Multiple legacy sources or
existing unselected tasks require choosing explicitly. This convenience does
not apply to agent-facing `agent-backlog` reads. Only title/status and body
are editable; manual edits preserve the earlier Git snapshot and do not verify
current state. On failure or a concurrent update, the command retains a printed
recovery file instead of overwriting the note. Do not treat manual editing as
automatic handoff freshness verification or authorization to start work.

For an OCP staged preparation request, use only its explicit shared-note ID for
`show`/`save`/`check`; do not resolve or change the worktree selector. The controller
requires an explicit origin/note binding before beginning; never create that binding
from selection or infer a plan mapping. Save the supplied transition marker and
explicit assignment manifest in this same note, including immutable worker/action
origins and pending reviews. End after saving; do not reset, clear or start the
next step. The controller independently reads the note and checks its Git snapshot
before creating a successor. Saving alone does not transfer execution ownership.
