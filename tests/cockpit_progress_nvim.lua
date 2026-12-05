vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
-- Exercise the actual expression-statusline integration without user config.
vim.cmd([[
function! DotfilesStatusline() abort
  return '%f %m%r %= %l:%c'
endfunction
]])
vim.o.statusline = '%!DotfilesStatusline()'
local callbacks = {}
package.loaded['codecompanion.acp'] = { new = function() return { methods = { job = function() end } } end }
local chat = { bufnr = vim.api.nvim_get_current_buf(), ui = { winnr = vim.api.nvim_get_current_win() },
  add_callback = function(_, name, fn) callbacks[name] = fn end,
  add_buf_message = function() end, update_buf_line = function() end }
vim.bo.modifiable = false
require('agent_config_cockpit').attach(chat, vim.env.TASK_REPO)
local function rendered()
  return vim.api.nvim_eval_statusline(vim.wo.statusline, { winid = chat.ui.winnr }).str
end
assert(rendered():find('[-]', 1, true))
callbacks.on_submitted()
assert(rendered():find('[|]', 1, true))
assert(vim.wait(1000, function() return rendered():find('[/]', 1, true) end, 10))
-- Another chat's stop must not change this chat.
vim.api.nvim_exec_autocmds('User', { pattern = 'CodeCompanionChatStopped', data = { bufnr = chat.bufnr + 1 } })
assert(vim.wo.statusline ~= '%!DotfilesStatusline()')
vim.api.nvim_exec_autocmds('User', { pattern = 'CodeCompanionChatStopped', data = { bufnr = chat.bufnr } })
assert(vim.wo.statusline == '%!DotfilesStatusline()' and rendered():find('[-]', 1, true))
vim.cmd('qa!')
