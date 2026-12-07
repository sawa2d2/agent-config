---
name: inventory-ideas
description: List unfinished top-level ideas without task IDs in the exact saved plan.md file without changing anything.
---

# Inventory Ideas

Produce a read-only list of ideas in the exact saved `plan.md` file. Listing an
idea does not authorize assigning an ID, recording, executing or archiving it.
Preserve editor buffers, drafts, queues, approvals and settings. Do not send
messages, update progress/actions, register origins or start/pause watchers.

## Read the exact plan

Resolve the exact plan path from supplied context or existing editor/origin/task
metadata (`source`). If ambiguous, ask which plan; never search other plans,
history, backlog or global task lists.
Read metadata only to establish this scope; do not audit assigned workers.

Read only that exact saved file from disk. If it is unreadable, report the limit
without substituting another file.

## Select and report ideas

Follow the plan's existing entry convention: an unindented `- ` bullet is a
top-level entry; plain bullets and unchecked `- [ ] ` entries are unfinished.
Exclude checked `- [x] ` and `- [X] ` entries. Indented bullets and continuation
lines belong to their top-level entry, not separate ideas.

Ignore fenced code examples (backticks or tildes, including longer fences) before
selecting entries or interpreting markers. Exclude entries with an actual
`<!-- agent-task:ID -->` marker, where ID is 32 lowercase hexadecimal characters.
A marker in a nested entry does not assign its parent; an `agent-progress`
comment alone does not assign an ID. Do not infer assignment from wording,
nearby entries, worker presence or records outside this plan.

Report observation time, exact plan path and source (**saved file**). List
matching ideas in plan order with their original wording and 1-based line
numbers. Use continuation text only as needed for context. Explicitly state when
there are no matching ideas; do not suggest, register or start additional work.
