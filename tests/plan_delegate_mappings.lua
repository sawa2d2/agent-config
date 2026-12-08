-- Run: nvim --headless -u NONE -i NONE -l tests/plan_delegate_mappings.lua
vim.opt.runtimepath:prepend((vim.env.PLAN_TEST_ROOT or '.') .. '/deploy/nvim')
local calls = {}
package.loaded.agent_config_delegate = { visual = function(clear, current) calls[#calls + 1] = clear and 'clear' or (current and 'current' or 'general') end }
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
vim.api.nvim_set_current_buf(general)
for _, suffix in ipairs({ 'ad', 'aD' }) do
  keys('V<Space>' .. suffix .. '<Esc>')
  assert(calls[#calls] == 'general-' .. suffix, 'Preserve general Dotfiles mapping ' .. suffix)
end
vim.cmd('qa!')
