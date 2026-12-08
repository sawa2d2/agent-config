-- Run: nvim --headless -u NONE -i NONE -l tests/plan_delegate_mappings.lua
vim.opt.runtimepath:prepend((vim.env.PLAN_TEST_ROOT or '.') .. '/deploy/nvim')
local calls = {}
local action_refreshes = 0
package.loaded.agent_config_actions = { refresh = function() action_refreshes = action_refreshes + 1 end }
package.loaded.agent_config_delegate = { refresh = function() calls[#calls + 1] = 'refresh' end, visual = function(clear, current) calls[#calls + 1] = clear and 'clear' or (current and 'current' or 'general') end }
local function keys(value)
  vim.api.nvim_feedkeys(vim.api.nvim_replace_termcodes(value, true, false, true), 'xt', false)
end
-- Stand-ins for the existing general Dotfiles mappings must survive plan setup.
vim.keymap.set('x', '<Space>ad', function() calls[#calls + 1] = 'general-ad' end)
vim.keymap.set('x', '<Space>aD', function() calls[#calls + 1] = 'general-aD' end)
local general = vim.api.nvim_get_current_buf()
local plan = vim.api.nvim_create_buf(true, false)
vim.api.nvim_set_current_buf(plan)
require('agent_config_plan').setup(plan)
for _, mapping in ipairs({ { '<Space>ad', 'clear' }, { '<Space>aD', 'current' } }) do
  keys('V' .. mapping[1] .. '<Esc>')
  assert(calls[#calls] == mapping[2], mapping[1] .. ' must delegate with ' .. mapping[2] .. ' context')
end
-- Refresh reads saved disk edits only when the Plan has no unsaved changes.
local path = vim.fn.tempname()
vim.fn.writefile({ 'Saved Plan' }, path)
vim.api.nvim_buf_set_name(plan, path)
vim.cmd('edit!')
local continuation = require('agent_config_continuation')
local clock = continuation.plan_watch(plan, vim.fn.fnamemodify(path, ':h'))
clock.callbacks.keep = function() end
vim.fn.writefile({ 'Updated saved Plan with different length' }, path)
vim.uv.fs_utime(path, os.time() + 2, os.time() + 2)
keys('<Space>ar')
assert(calls[#calls] == 'refresh', 'Normal Space ar must refresh the Plan')
assert(action_refreshes == 1, 'Refresh must update the Action Required display')
assert(continuation.plan_watch(plan, '') == clock and clock.callbacks.keep, 'Refresh must preserve the running watcher and its callbacks')
assert(vim.api.nvim_buf_get_lines(plan, 0, -1, false)[1] == 'Updated saved Plan with different length', vim.inspect({ lines = vim.api.nvim_buf_get_lines(plan, 0, -1, false), modified = vim.bo[plan].modified }))
vim.api.nvim_buf_set_lines(plan, 0, -1, false, { 'Unsent Plan draft' })
vim.fn.writefile({ 'New disk edits' }, path)
keys('<Space>ar')
assert(vim.bo[plan].modified and vim.api.nvim_buf_get_lines(plan, 0, -1, false)[1] == 'Unsent Plan draft')
assert(vim.fn.readfile(path)[1] == 'New disk edits', 'Refresh must not save the draft')
vim.fn.delete(path)
vim.api.nvim_set_current_buf(general)
assert(vim.fn.maparg('<Space>ar', 'n') == '', 'Refresh mapping is Plan-local')
for _, suffix in ipairs({ 'ad', 'aD' }) do
  keys('V<Space>' .. suffix .. '<Esc>')
  assert(calls[#calls] == 'general-' .. suffix, 'Preserve general Dotfiles mapping ' .. suffix)
end
vim.cmd('qa!')
