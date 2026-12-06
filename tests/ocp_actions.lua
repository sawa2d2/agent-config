-- Actual CodeCompanion, CLI persistence, and independent ACP conversations.
local api = vim.api
local module = require('agent_config_delegate')
local origins = require('agent_config_progress')
local first = module.open()
local function wait(test) assert(vim.wait(7000, test, 20), 'Action condition timed out') end
local function text(buffer) return table.concat(api.nvim_buf_get_lines(buffer, 0, -1, false), '\n') end
local function view(target, flag)
  for _, win in ipairs(api.nvim_tabpage_list_wins(target._cockpit.tab)) do
    local buf = api.nvim_win_get_buf(win)
    if vim.b[buf][flag] then return buf, win end
  end
  error('Missing ' .. flag)
end
local buffer, window = view(first, 'agent_config_actions')
local logs, log_window = view(first, 'agent_config_worker_logs')
local function layout()
  local pos = api.nvim_win_get_position(window)
  local notes = api.nvim_win_get_position(first._cockpit.editor)
  assert(pos[2] == notes[2] and pos[1] > notes[1], 'Actions must be below notes')
end
layout()
assert(vim.fn.getwininfo(window)[1].height == 12, 'First action pane needs 12 text rows')
assert(vim.fn.getwininfo(log_window)[1].height == 12, 'First worker pane needs 12 text rows')
vim.o.columns = 60
layout()
assert(vim.wo[window].wrap and not vim.bo[buffer].modifiable and not vim.bo[buffer].buflisted)
vim.o.columns = 120
local function action(request)
  local result = vim.system({ 'agent-task', 'action' }, { text = true, stdin = vim.json.encode(request) }):wait()
  assert(result.code == 0, result.stdout .. result.stderr)
  return vim.json.decode(result.stdout)
end
local origin = origins.origin(first)
local item = action({ op = 'set', origin = origin, title = 'Before delegation',
  category = 'permission', request = 'May I implement the export?',
  reply = { target = origin, task = 'CSV export', content = 'Implement CSV export.' } })
assert(item.worker == nil and item.plan == nil)
wait(function() return text(buffer):find('May I implement', 1, true) end)
local function heading(entry, label)
  return os.date('%m:%d-%H:%M', math.floor(entry.created_at)) .. '[' .. label .. ']' .. entry.title
end
assert(api.nvim_buf_get_lines(buffer, 0, 1, false)[1] == heading(item, 'Permit'))
assert(text(buffer):find('Reply: codex / previous', 1, true))
assert(item.category == 'permission')
assert(text(buffer):find('Target: ' .. origin, 1, true) and text(buffer):find('Implement CSV export.', 1, true))
assert(vim.fn.isdirectory(origin .. '.workers') == 0, 'Pre-worker item requires no worker')
vim.env.AGENT_CONFIG_ACP_AGENT = 'claude'
local second = assert(module.new())
vim.env.AGENT_CONFIG_ACP_AGENT = 'codex'
wait(function() return second.acp_connection:is_connected() end)
local other_buffer, other_window = view(second, 'agent_config_actions')
assert(vim.fn.getwininfo(other_window)[1].height == 12, 'New action pane needs 12 text rows')
assert(other_buffer == buffer, 'All tabs share one action buffer')
local other_origin = origins.origin(second)
local other = action({ op = 'set', origin = other_origin, title = 'Other decision',
  category = 'decision', request = 'Choose CSV or JSON.' })
wait(function() return text(buffer):find('Other decision', 1, true) and text(other_buffer):find('Before delegation', 1, true) end)
api.nvim_buf_set_lines(second.bufnr, second.header_line, -1, false, { 'Unsent second draft' })
api.nvim_buf_set_lines(first.bufnr, first.header_line, -1, false, { 'Unsent first draft' })
local first_history, second_history = vim.deepcopy(first.messages), vim.deepcopy(second.messages)
local function select(win, title, key)
  api.nvim_set_current_win(win)
  for row, line in ipairs(api.nvim_buf_get_lines(0, 0, -1, false)) do
    if line:find(title, 1, true) then
      api.nvim_win_set_cursor(win, { row, 0 })
      local mapping = vim.fn.maparg(key or '<CR>', 'n', false, true)
      assert(type(mapping.callback) == 'function')
      mapping.callback()
      return
    end
  end
  error('Action missing: ' .. title)
end
select(other_window, 'Other decision')
assert(api.nvim_get_current_tabpage() == second._cockpit.tab and api.nvim_get_current_win() == second.ui.winnr)
assert(vim.deep_equal(first.messages, first_history) and vim.deep_equal(second.messages, second_history))
assert(api.nvim_buf_get_lines(first.bufnr, first.header_line, -1, false)[1] == 'Unsent first draft')
assert(api.nvim_buf_get_lines(second.bufnr, second.header_line, -1, false)[1] == 'Unsent second draft')
assert(not first.current_request and not second.current_request)
assert(text(buffer):find(heading(other, 'Decide'), 1, true))
select(other_window, 'Before delegation')
select(window, 'Before delegation', 'a') -- duplicate while pending/sent is a no-op
wait(function() return not first.current_request end)
assert(api.nvim_buf_get_lines(first.bufnr, first.header_line, -1, false)[1] == 'Unsent first draft')
assert(api.nvim_buf_get_lines(second.bufnr, second.header_line, -1, false)[1] == 'Unsent second draft')
assert(action({ op = 'list', origin = origin })[1].delivery == 'sent')
wait(function() return text(buffer):find('Sent / awaiting handling', 1, true) end)
local prompts = {}
for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
  local event = vim.json.decode(line)
  if event.method == 'session/prompt' then table.insert(prompts, event.params) end
end
assert(#prompts == 1 and prompts[1].sessionId == first.acp_connection.session_id)
assert(prompts[1].prompt[1].text == 'Implement CSV export.')
select(other_window, 'Other decision') -- no registered choice: navigation only
select(other_window, 'Other decision', 'a')
assert(not second.current_request)

-- An unrelated message is really submitted, but neither explicit action clears.
local message = { role = 'user', content = 'Unrelated question about documentation' }
first:add_message(message); first:add_buf_message(message); first:submit({ auto_submit = true })
wait(function() return not first.current_request end)
local function listing()
  return action({ op = 'list', directory = origins.directory(), workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, adapter = 'codex' })
end
assert(#listing() == 2)
local verification = action({ op = 'set', origin = origin, id = item.id, title = 'Before delegation',
  category = 'verification', request = 'Run the real export; expect a valid CSV.' })
wait(function() return text(buffer):find(heading(verification, 'Verify'), 1, true) end)
local history = vim.deepcopy(first.messages)
select(window, 'Before delegation')
assert(not first.current_request and vim.deep_equal(first.messages, history), 'Verification needs actual user input')
local answer = { role = 'user', content = 'The real export produced a valid CSV.' }
first:add_message(answer); first:add_buf_message(answer); first:submit({ auto_submit = true })
wait(function() return not first.current_request end)
assert(#listing() == 2, 'Message delivery alone is not handling the explicit action')
-- The agent handling this answer explicitly resolves just that action ID.
action({ op = 'resolve', origin = origin, id = item.id, resolution = 'Handled user verification result' })
wait(function() return not text(buffer):find('Before delegation', 1, true) and text(buffer):find('Other decision', 1, true) end)
assert(#listing() == 1 and listing()[1].id == other.id)
-- Persisted entry with an absent tab restores its exact saved session, no new session.
local saved_identity = { workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, adapter = 'claude_code', session = 'saved-action-session' }
local saved_origin = origins.directory() .. '/' .. vim.fn.sha256(vim.json.encode({ saved_identity.workspace, saved_identity.adapter, saved_identity.session })) .. '.json'
vim.fn.writefile({ vim.json.encode(saved_identity) }, saved_origin)
local saved = action({ op = 'set', origin = saved_origin, title = 'Restored discussion', category = 'merge', request = 'Review the exact target before approval: $a "/legacy/worktree".' })
wait(function() return text(buffer):find('Restored discussion', 1, true) end)
assert(text(buffer):find(heading(saved, 'Merge '), 1, true))
select(window, 'Restored discussion') -- prose is never an executable reply
local restored = module.open()
wait(function() return restored.acp_connection:is_connected() end)
assert(restored.acp_connection.session_id == 'saved-action-session')
assert(restored.adapter.name == 'claude_code')
assert(not restored.current_request and #restored._cockpit.queue == 0)
local restored_buffer = view(restored, 'agent_config_actions')
wait(function() return text(restored_buffer):find('Restored discussion', 1, true) end)
assert(#listing() == 2, 'Navigation/restoration must not resolve actions')
action({ op = 'resolve', origin = saved_origin, id = saved.id, resolution = 'Request withdrawn' })
action({ op = 'resolve', origin = other_origin, id = other.id, resolution = 'Handled design choice' })
wait(function() return text(buffer) == 'No action required.' end)
assert(text(logs):find('no workers explicitly', 1, true), 'Preserve worker logs')
