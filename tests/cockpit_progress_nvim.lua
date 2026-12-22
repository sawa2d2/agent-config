vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
-- Exercise the actual expression-statusline integration without user config.
vim.cmd([[
function! DotfilesStatusline() abort
  return '%f %m%r %= %l:%c'
endfunction
]])
vim.o.statusline = '%!DotfilesStatusline()'
local callbacks = {}
package.loaded['codecompanion.acp'] = { new = function() return { methods = { job = vim.system } } end }
local chat = { bufnr = vim.api.nvim_get_current_buf(), ui = { winnr = vim.api.nvim_get_current_win() },
  _cockpit = {}, adapter = { name = 'codex' },
  add_callback = function(_, name, fn)
    local previous = callbacks[name]
    callbacks[name] = function() if previous then previous() end; fn() end
  end,
  add_buf_message = function() end, update_buf_line = function() end }
vim.bo.modifiable = false
require('agent_config_cockpit').attach(chat, vim.env.TASK_REPO)
-- Probe the child environment at the cockpit ACP launch boundary.
local function arena(adapter, override)
  chat.adapter.name = adapter
  local result = chat.acp_connection.methods.job(
    { 'sh', '-c', 'printf %s "${MALLOC_ARENA_MAX-unset}"' },
    { env = { MALLOC_ARENA_MAX = override } }):wait()
  assert(result.code == 0, result.stderr)
  return result.stdout
end
vim.env.MALLOC_ARENA_MAX = nil
assert(arena('codex') == (vim.uv.os_uname().sysname == 'Linux' and '2' or 'unset'))
assert(vim.env.MALLOC_ARENA_MAX == nil)
assert(arena('claude_code') == 'unset' and arena('bob') == 'unset')
vim.env.MALLOC_ARENA_MAX = '4'
assert(arena('codex') == '4')
assert(arena('codex', '6') == '6')

local function rendered()
  return vim.api.nvim_eval_statusline(vim.wo.statusline, { winid = chat.ui.winnr }).str
end
assert(rendered():find('[-]', 1, true))
callbacks.on_submitted()
assert(chat._cockpit.session_state == 'Working')
local initial = rendered()
assert(vim.wait(1000, function() return rendered() ~= initial end, 10))
-- Another chat's stop must not change this chat.
vim.api.nvim_exec_autocmds('User', { pattern = 'CodeCompanionChatStopped', data = { bufnr = chat.bufnr + 1 } })
assert(vim.wo.statusline ~= '%!DotfilesStatusline()')
vim.api.nvim_exec_autocmds('User', { pattern = 'CodeCompanionChatStopped', data = { bufnr = chat.bufnr } })
assert(vim.wo.statusline == '%!DotfilesStatusline()' and rendered():find('[-]', 1, true))
assert(chat._cockpit.session_state == 'Done')
assert(chat._cockpit.session_attention, 'Stop requires attention')
vim.api.nvim_exec_autocmds('User', { pattern = 'CodeCompanionRequestStreaming', data = { bufnr = chat.bufnr } })
assert(chat._cockpit.session_attention, 'Resumed work retains attention')
chat._cockpit.explicit_prompt = true
callbacks.on_submitted()
assert(chat._cockpit.session_state == 'Working', 'A new prompt clears the previous stop state')
assert(not chat._cockpit.session_attention, 'A new user prompt clears attention')
vim.cmd('qa!')
