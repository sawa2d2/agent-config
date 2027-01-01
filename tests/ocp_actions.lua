-- Actual CodeCompanion, CLI persistence, and independent ACP conversations.
local api = vim.api
local module = require('agent_config_delegate')
local open = module.open
module.open = function(...)
  local target = open(...)
  require('agent_config_actions').watch(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, target.ui.winnr)
  if not target._cockpit.refresh_logs then require('agent_config_progress').watch(target) end
  return target
end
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
  local conversation = api.nvim_win_get_position(first.ui.winnr)
  assert(pos[2] == conversation[2] and pos[1] > conversation[1], 'Actions must be below conversation')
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
  local identity = vim.json.decode(table.concat(vim.fn.readfile(entry.origin), '\n'))
  return 'P ' .. os.date('%m:%d-%H:%M', math.floor(entry.created_at)) .. '[' .. label .. ']' .. module.origin_title(identity)
end
assert(api.nvim_buf_get_lines(buffer, 0, 1, false)[1] == heading(item, 'Permit'))
assert(api.nvim_buf_get_lines(buffer, 1, 3, false)[1] == item.title)
assert(api.nvim_buf_get_lines(buffer, 1, 3, false)[2] == item.request)
first._cockpit.label = 'Export orchestrator'
wait(function() return api.nvim_buf_get_lines(buffer, 0, 1, false)[1] == heading(item, 'Permit') end)
assert(not text(buffer):find('From:', 1, true))
assert(not text(buffer):find('Reply: codex / previous', 1, true))
assert(text(buffer):find('Enter: send registered reply to owning conversation', 1, true))
assert(item.category == 'permission')
assert(text(buffer):find('Implement CSV export.', 1, true))
assert(vim.fn.isdirectory(origin .. '.workers') == 0, 'Pre-worker item requires no worker')
vim.env.AGENT_CONFIG_ACP_PLANNER_MODEL = 'claude'
local second = assert(module.new())
wait(function() return second.acp_connection:is_connected() end)
vim.env.AGENT_CONFIG_ACP_PLANNER_MODEL = 'codex'
local other_buffer, other_window = view(second, 'agent_config_actions')
assert(vim.fn.getwininfo(other_window)[1].height == 12, 'New action pane needs 12 text rows')
assert(other_buffer == buffer, 'All tabs share one action buffer')
local other_origin = origins.origin(second)
local other = action({ op = 'set', origin = other_origin, title = 'Other decision',
  category = 'decision', request = 'Choose CSV or JSON.', candidates = { 'CSV', 'JSON' },
  reply = { target = other_origin, content = 'CSV' } })
wait(function() return text(buffer):find('Other decision', 1, true) and text(other_buffer):find('Before delegation', 1, true) end)
api.nvim_buf_set_lines(second.bufnr, second.header_line, -1, false, { 'Unsent second draft' })
api.nvim_buf_set_lines(first.bufnr, first.header_line, -1, false, { 'Unsent first draft' })
local first_history, second_history = vim.deepcopy(first.messages), vim.deepcopy(second.messages)
local function select(win, title, key, offset)
  api.nvim_set_current_win(win)
  for row, line in ipairs(api.nvim_buf_get_lines(0, 0, -1, false)) do
    if line:find(title, 1, true) then
      api.nvim_win_set_cursor(win, { row + (offset or 0), 0 })
      local mapping = vim.fn.maparg(key or '<CR>', 'n', false, true)
      assert(type(mapping.callback) == 'function')
      api.nvim_exec_autocmds('CursorMoved', { buffer = buffer })
      local marks = api.nvim_buf_get_extmarks(buffer, api.nvim_create_namespace('agent_config_actions_selection'), 0, -1, { details = true })
      assert(#marks > 2 and marks[1][4].line_hl_group == 'Visual', 'Keep whole-entry highlighting')
      mapping.callback()
      return
    end
  end
  error('Action missing: ' .. title)
end
local ui_select = vim.ui.select
local chose_decision = false
vim.ui.select = function(choices, _, callback)
  assert(vim.deep_equal(choices, { 'CSV', 'JSON', 'Other (describe)', 'Cancel' }))
  chose_decision = true
  callback('Cancel', 4)
end
api.nvim_set_current_win(other_window)
local function tabs(keys, expected, permit, decide)
  api.nvim_feedkeys(keys, 'mx', false)
  assert(vim.wo[other_window].winbar == 'Action Required  ' .. expected, vim.wo[other_window].winbar)
  assert((text(buffer):find(item.title, 1, true) ~= nil) == permit)
  assert((text(buffer):find(other.title, 1, true) ~= nil) == decide)
end
tabs('', '[All] Merge Permit Decide Verify Manual', true, true)
tabs('l', 'All [Merge] Permit Decide Verify Manual', false, false)
tabs('l', 'All Merge [Permit] Decide Verify Manual', true, false)
tabs('l', 'All Merge Permit [Decide] Verify Manual', false, true)
tabs('l', 'All Merge Permit Decide [Verify] Manual', false, false)
tabs('l', 'All Merge Permit Decide Verify [Manual]', false, false)
tabs('hh', 'All Merge Permit [Decide] Verify Manual', false, true)
api.nvim_feedkeys('j\r', 'mx', false)
assert(chose_decision, 'Enter must open the filtered decision')
assert(api.nvim_get_current_win() == second.ui.winnr)
api.nvim_set_current_win(other_window)
tabs('hhh', '[All] Merge Permit Decide Verify Manual', true, true)
assert(not second.current_request and #second._cockpit.queue == 0, 'Cancel must not submit a legacy reply')
assert(text(buffer):find('Choice: CSV', 1, true) and text(buffer):find('Enter: choose answer, Other (describe), or Cancel', 1, true))
assert(vim.deep_equal(first.messages, first_history) and vim.deep_equal(second.messages, second_history))
assert(api.nvim_buf_get_lines(first.bufnr, first.header_line, -1, false)[1] == 'Unsent first draft')
assert(api.nvim_buf_get_lines(second.bufnr, second.header_line, -1, false)[1] == 'Unsent second draft')
vim.ui.select = function(choices, _, callback)
  assert(vim.deep_equal(choices, { 'It worked', 'I will do it now', 'It failed', 'Other (describe)', 'Cancel' }))
  callback(nil, nil)
end
select(other_window, 'Before delegation')
wait(function() return not text(buffer):find('Before delegation', 1, true) end)
wait(function() return not first.current_request end)
assert(api.nvim_buf_get_lines(first.bufnr, first.header_line, -1, false)[1] == 'Unsent first draft')
assert(api.nvim_buf_get_lines(second.bufnr, second.header_line, -1, false)[1] == 'Unsent second draft')
assert(action({ op = 'list', origin = origin })[1].delivery == 'sent')
assert(text(buffer):find('Other decision', 1, true), 'Keep unanswered actions visible')
local prompts = {}
for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
  local event = vim.json.decode(line)
  if event.method == 'session/prompt' then table.insert(prompts, event.params) end
end
assert(#prompts == 1 and prompts[1].sessionId == first.acp_connection.session_id)
assert(prompts[1].prompt[1].text == 'Implement CSV export.')
-- Uncertain delivery stays visible and cannot be submitted a second time.
local pending = action({ op = 'set', origin = origin, title = 'Uncertain permission',
  category = 'permission', request = 'Inspect the uncertain reply',
  reply = { target = origin, task = 'uncertain fixture', content = 'Implement uncertain fixture.' } })
action({ op = 'claim', origin = origin, id = pending.id, reply = pending.reply })
wait(function() return text(buffer):find('Pending / inspect owning conversation', 1, true) end)
assert(not text(buffer):find('Before delegation', 1, true), 'Refresh resurrected a sent action')
local before_pending = vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')
select(window, pending.title)
assert(vim.deep_equal(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log'), before_pending))
action({ op = 'resolve', origin = origin, id = pending.id, resolution = 'Withdraw isolated uncertain fixture' })
other = action({ op = 'set', origin = other_origin, id = other.id, title = 'Other decision',
  category = 'decision', request = 'Describe your choice.' })
wait(function() return text(buffer):find('Describe your choice.', 1, true) end)
local original_input = vim.ui.input
vim.ui.select = function() error('Candidate-less Decide needs no menu') end
vim.ui.input = function(_, callback) callback(nil) end
select(other_window, 'Other decision')
vim.ui.input = original_input
vim.ui.select = function(choices, _, callback)
  assert(vim.deep_equal(choices, { 'It worked', 'I will do it now', 'It failed', 'Other (describe)', 'Cancel' }))
  callback(nil, nil)
end
assert(not second.current_request and vim.fn.pumvisible() == 0)
vim.cmd('stopinsert')

-- An unrelated message is really submitted, but neither explicit action clears.
local message = { role = 'user', content = 'Unrelated question about documentation' }
first:add_message(message); first:add_buf_message(message); first:submit({ auto_submit = true })
wait(function() return not first.current_request end)
local function listing()
  return action({ op = 'list', directory = origins.directory(), workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, adapter = 'codex' })
end
assert(#listing() == 2)
local verification = action({ op = 'set', origin = origin, id = item.id, title = 'Before delegation',
  category = 'verification', request = 'Run the real export; expect a valid CSV.',
  reply = { target = origin, content = 'Export checked successfully.' } })
wait(function() return text(buffer):find(heading(verification, 'Verify'), 1, true) end)
local history = vim.deepcopy(first.messages)
api.nvim_buf_set_lines(first.bufnr, first.header_line, -1, false, { 'Unsent verification draft' })
select(window, 'Before delegation')
assert(not first.current_request and vim.deep_equal(first.messages, history), 'Verification needs actual user input')
assert(api.nvim_get_current_win() == first.ui.winnr)
assert(api.nvim_buf_get_lines(first.bufnr, first.header_line, -1, false)[1] == 'Unsent verification draft')
assert(text(buffer):find('Enter: choose It worked, I will do it now, It failed, Other (describe), Cancel', 1, true))
assert(action({ op = 'list', origin = origin })[1].delivery == nil)
vim.cmd('stopinsert')
local manual_command = 'touch "' .. vim.env.TASK_BASE .. '/manual-must-not-run"'
local manual = action({ op = 'set', origin = origin, id = item.id, title = 'Before delegation',
  category = 'manual', human_reason = 'Only you own the editor', expected = 'Draft saved', request = 'Save the plan buffer, then report the result.\n' .. manual_command,
  reply = { target = origin, content = manual_command } })
wait(function() return text(buffer):find(heading(manual, 'Manual'), 1, true) end)
assert(not text(buffer):find('Enter: send registered reply', 1, true))
local before_manual = vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')
local original_confirm = vim.fn.confirm
vim.fn.confirm = function() return 3 end
for _, key in ipairs({ '<CR>', 'a' }) do
  select(other_window, 'Before delegation', key)
  assert(not first.current_request and #first._cockpit.queue == 0 and vim.deep_equal(first.messages, history))
  assert(api.nvim_buf_get_lines(first.bufnr, first.header_line, -1, false)[1] == 'Unsent verification draft')
  assert(action({ op = 'list', origin = origin })[1].delivery == nil)
end
vim.fn.confirm = original_confirm
assert(text(buffer):find('Enter: close request and report result', 1, true))
assert(vim.deep_equal(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log'), before_manual))
assert(vim.fn.filereadable(vim.env.TASK_BASE .. '/manual-must-not-run') == 0)
local answer = { role = 'user', content = 'The plan buffer is saved; its modified marker is gone.' }
first:add_message(answer); first:add_buf_message(answer); first:submit({ auto_submit = true })
wait(function() return not first.current_request end)
assert(#listing() == 2, 'Message delivery alone is not handling the explicit action')
-- The agent handling this answer explicitly resolves just that action ID.
action({ op = 'resolve', origin = origin, id = item.id, resolution = 'Handled user report that the plan buffer is saved' })
wait(function() return not text(buffer):find('Before delegation', 1, true) and text(buffer):find('Other decision', 1, true) end)
assert(#listing() == 1 and listing()[1].id == other.id)
-- Persisted entry with an absent tab restores its exact saved session, no new session.
local saved_identity = { workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, adapter = 'claude_code', session = 'saved-action-session' }
local saved_origin = origins.directory() .. '/' .. vim.fn.sha256(vim.json.encode({ saved_identity.workspace, saved_identity.adapter, saved_identity.session })) .. '.json'
vim.fn.writefile({ vim.json.encode(saved_identity) }, saved_origin)
local saved = action({ op = 'set', origin = saved_origin, title = 'Restored discussion', category = 'verification', request = 'Restart the UI, then report whether it reopened: A "/legacy/worktree".' })
wait(function() return text(buffer):find('Restored discussion', 1, true) end)
assert(text(buffer):find(heading(saved, 'Verify'), 1, true))
select(window, 'Restored discussion', '<Space>') -- restore without activating the request
local restored = module.open()
wait(function() return restored.acp_connection:is_connected() end)
assert(restored.acp_connection.session_id == 'saved-action-session')
assert(restored.adapter.name == 'claude_code')
assert(not restored.current_request and #restored._cockpit.queue == 0)
local restored_buffer = view(restored, 'agent_config_actions')
wait(function() return text(restored_buffer):find('Restored discussion', 1, true) end)
assert(#listing() == 2, 'Navigation/restoration must not resolve actions')
assert(#vim.fn.glob(vim.env.AGENT_APPROVAL_DIR .. '/*', false, true) == 0, 'Navigation/Decide/Verify/Manual must not grant merge approval')
-- Manual Enter closes only the selected request and reports the human result.
local confirm, ui_input = vim.fn.confirm, vim.ui.input
local before_close = {}
for _, entry in ipairs(listing()) do
  local path = entry.origin .. '.actions/' .. entry.id .. '.json'
  before_close[path] = vim.fn.readfile(path)
end
local plan_buffer = api.nvim_win_get_buf(first._cockpit.editor)
api.nvim_buf_set_lines(plan_buffer, 0, -1, false, { '# Fixture plan', '- [ ] Keep this task open' })
local plan = api.nvim_buf_get_lines(plan_buffer, 0, -1, false)
local acp_log = vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')
local drafts = {}
for _, target in ipairs({ first, second, restored }) do
  drafts[target] = api.nvim_buf_get_lines(target.bufnr, target.header_line, -1, false)
end
for index = 1, 5 do
  local owner = index == 2 and second or first
  local closing_origin = index == 2 and other_origin or origin
  local closing = action({ op = 'set', origin = closing_origin, title = 'Close fixture ' .. index,
    category = 'manual', human_reason = 'Only you own the editor', expected = 'Draft saved', request = 'First request line\nSecond request line',
    reply = { target = closing_origin, task = 'fixture', content = 'Approve fixture' } })
  wait(function() return text(buffer):find(closing.title, 1, true) end)
  assert(not text(buffer):find('x: Close request', 1, true))
  api.nvim_set_current_win(window)
  assert(vim.fn.maparg('x', 'n', false, true).buffer ~= 1, 'Retire the action x shortcut')
  local path = closing_origin .. '.actions/' .. closing.id .. '.json'
  local original = vim.fn.readfile(path)
  local selected, menus = 3, 0
  vim.fn.confirm = function(prompt, choices, default)
    menus = menus + 1
    assert(prompt == 'Close request: ' .. closing.title)
    assert(choices == '&Done\n&No longer needed\n&Cancel' and default == 3,
      'Use horizontal confirm buttons with Cancel as the default')
    return selected
  end
  vim.ui.input = function() error('Cancel must not prompt for a result') end
  -- Header, title, request and operation lines all map to this item.
  local row = 0
  for n, line in ipairs(api.nvim_buf_get_lines(buffer, 0, -1, false)) do
    if line:find(closing.title, 1, true) then row = n - 1; break end
  end
  local count = 0
  for n = row, api.nvim_buf_line_count(buffer) do
    if api.nvim_buf_get_lines(buffer, n - 1, n, false)[1] == '' then break end
    selected = 3
    local before_menu = menus
    select(window, closing.title, '<CR>', n - row - 1)
    assert(menus == before_menu + 1, 'Every mapped row must open the close menu')
    selected = 0 -- dismiss the menu
    select(window, closing.title, '<CR>', n - row - 1)
    count = count + 1
  end
  assert(count >= 5)
  assert(vim.deep_equal(vim.fn.readfile(path), original), 'Menu cancellation must not touch the record')
  selected = 1
  vim.ui.input = function(_, callback) callback(nil) end
  select(window, closing.title, '<CR>', 2) -- dismiss optional input too
  assert(vim.deep_equal(vim.fn.readfile(path), original))
  local choice = index % 2 == 1 and 'Done' or 'No longer needed'
  local detail = index <= 2 and 'Fixture result/reason\nSecond detail line' or ''
  selected = index % 2 == 1 and 1 or 2
  local finish
  vim.ui.input = function(opts, callback)
    assert(opts.prompt == (choice == 'Done' and 'Result (optional): ' or 'Reason (optional): '))
    finish = callback
  end
  select(window, closing.title, '<CR>', 2) -- second line of a multi-line request
  -- Selection/polling changes cannot redirect the captured action's result.
  api.nvim_win_set_cursor(window, { 1, 0 })
  if index == 1 then vim.wait(3100, function() return false end, 20) end
  local before = #vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')
  owner.current_request = {} -- result waits in the existing FIFO while busy
  finish(detail)
  assert(#owner._cockpit.queue == 1 and owner._cockpit.queue[1].state == 'Queued')
  assert(#vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log') == before)
  owner.current_request = nil
  wait(function() return #owner._cockpit.queue == 0 and not owner.current_request end)
  local delivered = {}
  for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
    local event = vim.json.decode(line)
    if event.method == 'session/prompt' then table.insert(delivered, event.params) end
  end
  local result = delivered[#delivered]
  assert(result.sessionId == owner.acp_connection.session_id, 'Deliver to exact owning conversation: ' .. vim.inspect({ index = index, actual = result.sessionId, expected = owner.acp_connection.session_id, first = first.acp_connection.session_id, second = second.acp_connection.session_id }))
  local parts = {}
  for _, part in ipairs(result.prompt) do table.insert(parts, part.text) end
  local content = table.concat(parts, '\n')
  assert(content:find('Origin: ' .. closing_origin, 1, true) and content:find('Action: ' .. closing.id, 1, true), vim.inspect(result))
  assert(content:find('Result: ' .. choice .. (detail ~= '' and ': ' .. detail or ''), 1, true))
  assert(not content:find('Approve fixture', 1, true) and not content:find('A "', 1, true), 'Never send registered approval')
  wait(function() return not text(buffer):find(closing.title, 1, true) end)
  local retained = vim.json.decode(table.concat(vim.fn.readfile(path), '\n'))
  assert(retained.status == 'resolved' and retained.resolution == choice .. (detail ~= '' and ': ' .. detail or ''))
  closing.status, closing.resolution = retained.status, retained.resolution
  assert(vim.deep_equal(retained, closing), 'Retain the entire action record, including its registered reply')
  assert(#listing() == 2, 'Close exactly the selected ID')
end
vim.fn.confirm, vim.ui.input = confirm, ui_input
for path, record in pairs(before_close) do
  assert(vim.deep_equal(vim.fn.readfile(path), record), 'Other actions must stay byte-for-byte unchanged')
end
assert(vim.deep_equal(api.nvim_buf_get_lines(plan_buffer, 0, -1, false), plan), 'Closing must preserve plan entries')
local result_count = 0
local after_close = vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')
for index = #acp_log + 1, #after_close do
  local event = vim.json.decode(after_close[index])
  if event.method == 'session/prompt' then result_count = result_count + 1 end
end
assert(result_count == 5, 'Each closure sends one result; cancellations send nothing')
for target, draft in pairs(drafts) do
  assert(vim.deep_equal(api.nvim_buf_get_lines(target.bufnr, target.header_line, -1, false), draft), 'Keep composer drafts')
end
assert(#vim.fn.glob(vim.env.AGENT_APPROVAL_DIR .. '/*', false, true) == 0, 'Closing must not grant approval')
local merge_path = vim.env.TASK_BASE .. '/development target'
saved = action({ op = 'set', origin = saved_origin, id = saved.id, title = 'Restored discussion', category = 'merge',
  request = 'Merge the exact development target.',
  reply = { target = saved_origin, worktree = merge_path, content = 'A "' .. merge_path .. '"' } })
wait(function() return text(buffer):find(merge_path, 1, true) end)
api.nvim_buf_set_lines(restored.bufnr, restored.header_line, -1, false, { 'Unsent merge draft' })
select(window, 'Restored discussion')
wait(function() return not text(buffer):find('Restored discussion', 1, true) end)
wait(function() return not restored.current_request end)
assert(action({ op = 'list', origin = saved_origin })[1].delivery == 'sent')
assert(api.nvim_buf_get_lines(restored.bufnr, restored.header_line, -1, false)[1] == 'Unsent merge draft')
assert(vim.fn.filereadable(vim.env.AGENT_APPROVAL_DIR .. '/' .. vim.fn.sha256(merge_path)) == 1,
  'Registered merge reply must use the existing exact-worktree approval hook')
assert(#listing() == 2, 'Submitting merge approval must not resolve the action')

action({ op = 'resolve', origin = saved_origin, id = saved.id, resolution = 'Request withdrawn' })
action({ op = 'resolve', origin = other_origin, id = other.id, resolution = 'Handled design choice' })
wait(function() return text(buffer) == 'No action required.' end)
assert(text(logs):find('no workers explicitly', 1, true), 'Preserve worker logs')

vim.ui.select = ui_select
