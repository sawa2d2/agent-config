---
name: inventory-ideas
description: List unfinished top-level ideas without task IDs in the exact current plan, preferring its live editor buffer, without changing anything.
---

# Inventory Ideas

Produce a read-only list of ideas in the exact current `plan.md`. Listing an
idea does not authorize assigning an ID, recording, executing or archiving it.
Preserve editor buffers, drafts, queues, approvals and settings. Do not send
messages, update progress/actions, register origins or start/pause watchers.

## Read the exact plan

Resolve the exact plan path and owning Neovim server from supplied context or
existing editor/origin/task metadata (`source` and `server`). If ambiguous, ask
which plan; never search other plans, history, backlog or global task lists.
Read metadata only to establish this scope; do not audit assigned workers.

Prefer the owning server's already loaded buffer, including unsaved edits. Use
read-only `nvim --server SERVER --remote-expr` RPC to enumerate buffers, match
the exact absolute path, and read lines with `nvim_buf_get_lines`. Do not load,
switch, save or replace buffers. For example, pass the absolute path as `_A`
to `luaeval` with this function body. Wrap it in an immediately called function
and serialize its result with `vim.json.encode` so remote output contains the
snapshot rather than a Lua table reference:

```lua
local path = _A
for _, buf in ipairs(vim.api.nvim_list_bufs()) do
  if vim.api.nvim_buf_is_loaded(buf) and vim.api.nvim_buf_get_name(buf) == path then
    return { source = 'live buffer', path = path,
      modified = vim.bo[buf].modified,
      lines = vim.api.nvim_buf_get_lines(buf, 0, -1, false) }
  end
end
return { source = 'unavailable', path = path, reason = 'Exact plan buffer is not loaded' }
```

Quote RPC arguments as data, not shell or Lua code. If the server is unavailable,
RPC fails or the exact buffer is not loaded, report that observation and read
only the exact plan from disk. Label it **disk fallback**; its contents may omit
unsaved ideas. If disk is also unreadable, report the limit without substituting
another file.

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

Report observation time, exact plan path and source (**live buffer**, including
its modified flag, or **disk fallback**, with the live-read limitation). List
matching ideas in plan order with their original wording and 1-based line
numbers. Use continuation text only as needed for context. Explicitly state when
there are no matching ideas; do not suggest, register or start additional work.
