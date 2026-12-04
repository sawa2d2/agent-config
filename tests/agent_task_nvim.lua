vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
vim.cmd('runtime plugin/agent-acp.lua')
local messages = {}
vim.notify = function(s) table.insert(messages, s) end
local module = require('agent_config_delegate')
vim.keymap.set('x', 'gD', module.visual)
local function keys(s)
  vim.api.nvim_feedkeys(vim.api.nvim_replace_termcodes(s, true, false, true), 'xt', false)
end
local function wait_for(test)
  assert(vim.wait(5000, test, 10), table.concat(messages, '\n') .. '\n' .. table.concat(vim.api.nvim_buf_get_lines(0, 0, -1, false), '\n'))
end
local function preview()
  return (vim.api.nvim_buf_get_lines(0, 0, 1, false)[1] or ''):find('Send to cockpit', 1, true) ~= nil
end
local editor
local function source()
  vim.api.nvim_set_current_win(editor)
  vim.cmd('enew!')
  local lines = { '# Target', '```agent-target', 'path: ' .. vim.env.TASK_REPO, 'branch: feat/task', '```', 'before 日本語 after', 'second line' }
  vim.api.nvim_buf_set_lines(0, 0, -1, false, lines)
  return vim.api.nvim_get_current_buf(), lines
end
local function prompt(expected)
  wait_for(preview)
  local lines = vim.api.nvim_buf_get_lines(0, 0, -1, false)
  assert(table.concat(lines, '\n'):find('Git authorization:', 1, true))
  assert(table.concat({ unpack(lines, 9) }, '\n') == expected, vim.inspect(lines))
end
local chat = assert(module.open())
if vim.env.ACP_SCENARIO and vim.env.ACP_SCENARIO:find('failure', 1, true) then
  wait_for(function()
    for _, message in ipairs(messages) do
      if message:find('no fallback', 1, true) then return true end
    end
    return false
  end)
  assert(not chat.acp_connection:is_connected())
  assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
  vim.cmd('qa!')
  return
end
wait_for(function() return chat.acp_connection and chat.acp_connection:is_connected() end)
if vim.env.ACP_SCENARIO == 'new' then
  assert(chat.acp_connection.session_id == 'first')
  assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
  vim.cmd('qa!')
  return
end
assert(chat.acp_connection.session_id == 'previous')
assert(table.concat(vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n'):find('Previous workspace answer', 1, true))
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0, 'Opening must never send a prompt')
assert(module.open() == chat, 'Opening again must reuse the chat')
editor = vim.api.nvim_list_wins()[1]
for _, win in ipairs(vim.api.nvim_list_wins()) do
  if vim.api.nvim_win_get_buf(win) ~= chat.bufnr then editor = win end
end
vim.api.nvim_set_current_win(editor)
vim.fn.setreg('"', 'register stays')
vim.fn.setreg('a', 'named register stays')
local original, original_lines = source()
vim.api.nvim_win_set_cursor(0, { 6, 7 })
keys('vllgD')
prompt('日本語')
keys('n')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
assert(vim.deep_equal(vim.api.nvim_buf_get_lines(original, 0, -1, false), original_lines))
assert(vim.fn.getreg('"') == 'register stays' and vim.fn.getreg('a') == 'named register stays')
-- Reverse and exclusive selections use Neovim's region semantics.
source()
vim.o.selection = 'exclusive'
vim.api.nvim_win_set_cursor(0, { 6, 16 })
keys('vhhhgD')
prompt('日本語')
keys('<Esc>')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
vim.o.selection = 'inclusive'
source()
vim.api.nvim_buf_set_lines(0, 5, 6, false, { 'é suffix' })
vim.api.nvim_win_set_cursor(0, { 6, 0 })
keys('vgD')
prompt('é')
keys('<CR>')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
source()
vim.api.nvim_win_set_cursor(0, { 6, 0 })
keys('<C-v>jgD')
assert(messages[#messages]:find('block selection is unsupported', 1, true))
keys('<Esc>')
-- Line selection from an unsaved buffer, snapshot remains fixed after edits.
original = source()
-- No target block: use the cockpit workspace independently of :pwd.
vim.api.nvim_buf_set_lines(original, 1, 5, false, {})
vim.ui.input = function(_, callback) callback('feat/default-task') end
vim.api.nvim_buf_set_name(original, vim.env.TASK_ROOT .. '/unsaved-test-note.md')
vim.cmd('lcd ' .. vim.fn.fnameescape(vim.env.TASK_REPO))
vim.api.nvim_win_set_cursor(0, { 2, 0 })
keys('VjgD')
prompt('before 日本語 after\nsecond line')
assert(table.concat(vim.api.nvim_buf_get_lines(0, 0, -1, false), '\n'):find('Path: ' .. vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, 1, true))
vim.cmd('lcd ' .. vim.fn.fnameescape(vim.env.TASK_ROOT))
vim.api.nvim_buf_set_lines(original, 1, 3, false, { 'changed after review' })
keys('y')
wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 end)
wait_for(function() return not chat.current_request end)
local logged = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
assert(not logged:find('Previous workspace', 1, true), 'Resumed history must not be resent')
assert(logged:sub(-#'before 日本語 after\nsecond line') == 'before 日本語 after\nsecond line')
assert(logged:find(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, 1, true))
vim.fn.delete(vim.env.TASK_LOG)
-- A session-only block uses the cockpit, while retaining delegate routing.
source()
vim.cmd('lcd ' .. vim.fn.fnameescape(vim.env.TASK_REPO))
vim.api.nvim_buf_set_lines(0, 2, 4, false, { 'session: $42' })
vim.api.nvim_win_set_cursor(0, { 5, 0 })
keys('VgD')
prompt('before 日本語 after')
assert(table.concat(vim.api.nvim_buf_get_lines(0, 0, -1, false), '\n'):find('Session: $42', 1, true))
keys('y')
wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 end)
wait_for(function() return not chat.current_request end)
logged = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
assert(logged:find('"session": "$42"', 1, true))
vim.fn.delete(vim.env.TASK_LOG)
-- Missing branch is left to the orchestration conversation, never prompted here.
local asked = 0
vim.ui.input = function() asked = asked + 1 end
source()
vim.api.nvim_buf_set_lines(0, 3, 4, false, {})
vim.api.nvim_win_set_cursor(0, { 6, 0 })
keys('VgD')
prompt('second line')
assert(asked == 0)
keys('n')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
-- A busy or changed ACP session must not receive a reviewed selection.
source()
vim.api.nvim_win_set_cursor(0, { 6, 0 })
keys('VgD')
prompt('before 日本語 after')
chat.current_request = {}
keys('y')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
chat.current_request = nil
source()
vim.api.nvim_win_set_cursor(0, { 6, 0 })
keys('VgD')
prompt('before 日本語 after')
chat.acp_connection.session_id = 'changed'
keys('y')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
assert(messages[#messages]:find('session changed', 1, true))
vim.cmd('qa!')
