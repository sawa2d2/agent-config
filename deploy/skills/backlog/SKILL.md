---
name: backlog
description: Save, list, and select shared repository task notes when the user authorizes recording or consulting tasks.
---

# Shared Task Notes

Use `agent-backlog` from inside the repository. `root` resolves `.agent-tasks/`
at the original checkout Git working-tree root using common Git/worktree metadata.
Notes survive linked-worktree deletion. Never use a worktree-local fallback.

- `agent-backlog list` reads only each note's first-line title/status header.
- `agent-backlog add 'Task title'` creates a note and prints its full ID. It does
  not select or start work. Duplicate titles are allowed: identify tasks by ID.
- `agent-backlog select ID` binds this worktree to that exact task. `selected`
  prints the binding; `path ID` and `show ID` resolve/read only that task.
- `agent-backlog complete ID` marks the entire task done without deleting its
  history; use only when its full goal is achieved or the user asks to close it.
  A completed segment or branch does not complete a broader task. `reopen ID`
  reopens it. Listing includes closed tasks.

Reading or selecting does not authorize starting work. Ask which ID when intent
is ambiguous; never select the newest note or guess from a branch/worktree name.
Each worktree has a Git-metadata selector containing only an ID, not progress.
Sessions sharing a worktree should pass explicit IDs for all note operations.
Use handoff/takeover to update/resume the same note, without duplicate content.

Writes are locked and atomic. The CLI excludes `/.agent-tasks/` via common
`info/exclude` and refuses writes if any registered worktree tracks that path.
Do not change tracked `.gitignore`, untrack files, or install settings implicitly.
If a write is blocked, request normal tool approval; if unavailable or denied,
report the unsaved note. Never bypass permissions with alternate storage.

## Explicit legacy migration

Only when the user authorizes migration, run
`agent-backlog migrate /absolute/path/.backlog.md 'Legacy backlog'` or
`agent-backlog migrate /absolute/path/.agent-handoff.md 'Task title'`.
Each command imports the entire file verbatim as one note body, prints its ID,
and leaves the source untouched. Repeating an identical import returns the same
ID. Prose and unknown formatting are never parsed away; a legacy backlog may
represent several tasks, so review it with the user before splitting it. Migration
neither selects nor starts work, and imports no guessed current Git snapshot.
Do not delete legacy sources automatically. `agent-backlog` never migrates
implicitly; agents should use the explicit command after authorization.

For manual use, `backlog` lists task summaries and `handoff` displays the selected
note. Both accept `edit [ID]` to open that task in `$EDITOR` (default `vi`). Without
an ID, they use the worktree selection. If shared storage is empty, the human
commands import and select a single legacy file found at the original/current
checkout root, retaining its source verbatim. Multiple legacy files require
explicit source selection. With no legacy file, `handoff` or either `edit`
command creates and selects an empty `Untitled task`; `backlog` stays empty.
Existing shared tasks are never automatically selected. This first-use behavior
belongs to human commands; agent-facing `agent-backlog` reads remain read-only.
Only title/status and body
are editable; manual edits preserve the earlier Git snapshot and do not verify
current state. On failure or a concurrent update, the command retains a printed
recovery file instead of overwriting the note. Do not treat manual editing as
automatic handoff freshness verification or authorization to start work.
