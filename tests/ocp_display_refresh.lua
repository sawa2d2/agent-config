-- Run: nvim --headless -u NONE -i NONE -l tests/ocp_display_refresh.lua
-- OCP_DISPLAY_LUA selects old/control modules; OCP_DISPLAY_MEMORY=1 uses 3.5 MB logs.
local api = vim.api
local root = vim.fn.getcwd()
package.path = (vim.env.OCP_DISPLAY_LUA or root .. '/deploy/nvim/lua') .. '/?.lua;' .. package.path
local timers = {}
vim.uv.new_timer = function()
  local timer = { stop = function() end, close = function() end }
  function timer:start(initial, interval, callback)
    assert(initial == 0 and interval == 3000, 'Preserve polling interval')
    self.refresh = callback
  end
  timers[#timers + 1] = timer
  return timer
end
local lines = { 'Worker reply', 'Tool output' }
if vim.env.OCP_DISPLAY_MEMORY == '1' then
  lines = {}
  for i = 1, 3500 do lines[i] = string.rep('x', 1000) end
end
local item = { id = 'review', origin = '/origin.json', title = 'Review', category = 'decision', request = 'Choose format\nCSV or JSON',
  destination = { adapter = 'codex', session = 'reply' },
  reply = { target = '/origin.json', content = 'Choose CSV\nKeep headers' } }
local other = { id = 'verify', origin = '/origin.json', title = 'Verify', category = 'verification', request = 'Check export\nExpect headers',
  destination = { adapter = 'codex', session = 'other' } }
local items = { item, other }
local requests = 0
vim.system = function(command, _, callback)
  requests = requests + 1
  callback({ code = 0, stderr = '', stdout = vim.json.encode(command[1] == 'codex-delegate' and lines or items) })
end
local progress = require('agent_config_progress')
progress.origin = function() return '/unused-origin.json' end
local notes, editor = api.nvim_get_current_buf(), api.nvim_get_current_win()
api.nvim_buf_set_lines(notes, 0, -1, false, { 'Plan draft' })
vim.cmd('leftabove vsplit')
local composer = api.nvim_create_buf(false, true)
api.nvim_win_set_buf(0, composer)
api.nvim_buf_set_lines(composer, 0, -1, false, { 'Unsent composer draft' })
local undo = { vim.bo[notes].undolevels, vim.bo[composer].undolevels }
local close
progress.watch({ bufnr = composer, ui = { winnr = api.nvim_get_current_win() },
  _cockpit = { editor = editor },
  adapter = { name = 'codex' }, acp_connection = { session_id = 'test' },
  add_callback = function(_, event, callback) assert(event == 'on_closed'); close = callback end })
require('agent_config_actions').watch('/workspace', editor)
local logs, actions, log_window, action_window
for _, win in ipairs(api.nvim_list_wins()) do
  local buf = api.nvim_win_get_buf(win)
  if vim.b[buf].agent_config_worker_logs then logs, log_window = buf, win end
  if vim.b[buf].agent_config_actions then actions, action_window = buf, win end
end
assert(logs and actions and #timers == 2)
local function refresh()
  local done = false
  for _, timer in ipairs(timers) do timer.refresh() end
  vim.schedule(function() done = true end)
  assert(vim.wait(1000, function() return done end, 1))
end
local function rss()
  if vim.fn.filereadable('/proc/self/status') == 0 then return 'unavailable' end
  for _, line in ipairs(vim.fn.readfile('/proc/self/status')) do
    if line:match('^VmRSS:') then return line end
  end
end
refresh()
local ticks = { api.nvim_buf_get_changedtick(logs), api.nvim_buf_get_changedtick(actions) }
local selection = api.nvim_get_namespaces().agent_config_actions_selection
local function highlighted(first, last)
  local marks = api.nvim_buf_get_extmarks(actions, selection or -1, 0, -1, { details = true })
  assert(#marks == (first and last - first + 1 or 0), 'Highlight every selected content row only')
  for i, mark in ipairs(marks) do
    assert(mark[2] == first + i - 2 and mark[3] == 0, 'Highlight contiguous entry rows')
    assert(mark[4].line_hl_group == 'Visual', 'Highlight full line width, including wrapped content')
  end
end
highlighted(1, 5)
api.nvim_set_current_win(action_window)
local function move(row)
  api.nvim_win_set_cursor(action_window, { row, 0 })
  api.nvim_exec_autocmds('CursorMoved', { buffer = actions })
end
for row = 1, 5 do move(row); highlighted(1, 5) end
move(6); highlighted() -- separator belongs to neither entry
for row = 7, 11 do move(row); highlighted(7, 11) end
move(3); highlighted(1, 5)
assert(api.nvim_buf_get_changedtick(actions) == ticks[2], 'Movement must not rewrite actions')
-- Refresh must follow the current cursor even before a CursorMoved event runs.
api.nvim_win_set_cursor(action_window, { 10, 0 })
refresh(); highlighted(7, 11)
api.nvim_set_current_win(editor)
api.nvim_win_set_cursor(log_window, { 1, 0 })
print('before 150 refreshes: ' .. rss())
for i = 1, 150 do
  if vim.env.OCP_DISPLAY_CHANGING == '1' then lines[1] = tostring(i) end
  refresh()
end
print('after 150 refreshes: ' .. rss())
assert(requests == 304, 'Every refresh must still poll both sources')
assert(vim.bo[logs].undolevels == -1 and vim.bo[actions].undolevels == -1, 'Display buffers must disable undo')
if vim.env.OCP_DISPLAY_CHANGING ~= '1' then
  assert(api.nvim_buf_get_changedtick(logs) == ticks[1], 'Unchanged logs must not be rewritten')
  assert(api.nvim_win_get_cursor(log_window)[1] == 1, 'Unchanged logs must preserve reading position')
end
assert(api.nvim_buf_get_changedtick(actions) == ticks[2], 'Unchanged actions must not be rewritten')
-- Identical rendered actions can carry a new destination object/metadata.
package.loaded.agent_config_delegate = {
  origin_title = require('agent_config_delegate').origin_title,
  focus_origin = function(destination) assert(vim.deep_equal(destination, item.destination)) end,
}
item = vim.deepcopy(item)
item.destination.metadata = 'Updated without changing the rendered text'
items = { item, other }
refresh()
highlighted(7, 11)
api.nvim_set_current_win(action_window)
api.nvim_win_set_cursor(action_window, { 1, 0 })
vim.fn.maparg('<CR>', 'n', false, true).callback()
assert(api.nvim_buf_get_changedtick(actions) == ticks[2])
item.request = 'Choose format'
refresh(); highlighted(1, 4)
lines = { 'New worker output', 'Next line' }
items = {}
refresh()
assert(vim.deep_equal(api.nvim_buf_get_lines(logs, 0, -1, false), lines))
assert(api.nvim_win_get_cursor(log_window)[1] == #lines)
assert(api.nvim_buf_get_lines(actions, 0, -1, false)[1] == 'No action required.')
highlighted()
for _, buffer in ipairs({ logs, actions }) do
  assert(not vim.bo[buffer].modifiable)
  api.nvim_buf_call(buffer, function() assert(#vim.fn.undotree().entries == 0, 'No display undo history') end)
end
assert(vim.bo[notes].undolevels == undo[1] and vim.bo[composer].undolevels == undo[2])
assert(api.nvim_buf_get_lines(notes, 0, -1, false)[1] == 'Plan draft')
assert(api.nvim_buf_get_lines(composer, 0, -1, false)[1] == 'Unsent composer draft')
assert(api.nvim_win_get_buf(editor) == notes)
for _, buffer in ipairs({ notes, composer }) do
  local draft = api.nvim_buf_get_lines(buffer, 0, -1, false)
  api.nvim_buf_call(buffer, function() vim.cmd('silent undo') end)
  assert(api.nvim_buf_get_lines(buffer, 0, -1, false)[1] == '', 'Draft editing must retain undo')
  api.nvim_buf_call(buffer, function() vim.cmd('silent redo') end)
  assert(vim.deep_equal(api.nvim_buf_get_lines(buffer, 0, -1, false), draft))
end
close()
assert(not api.nvim_buf_is_valid(logs))
print('PASS: display refresh, action mapping, polling, undo isolation')
