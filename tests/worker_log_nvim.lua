vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
local function text(buffer)
  return table.concat(vim.api.nvim_buf_get_lines(buffer, 0, -1, false), '\n')
end
local progress = require('agent_config_progress')
local tasks = progress.open(vim.env.TASK_REPO, false)
assert(vim.wait(5000, function() return text(tasks):find('feat/log', 1, true) end))
for row, line in ipairs(vim.api.nvim_buf_get_lines(tasks, 0, -1, false)) do
  if line:find('feat/log', 1, true) then vim.api.nvim_win_set_cursor(0, { row, 0 }); break end
end
for _, map in ipairs(vim.api.nvim_buf_get_keymap(tasks, 'n')) do
  if map.lhs == '<CR>' then map.callback() end
end
local buffer = vim.api.nvim_get_current_buf()
assert(buffer ~= tasks and vim.b[buffer].agent_config_human_only)
assert(not vim.bo[buffer].buflisted and vim.bo[buffer].buftype == 'nofile')
assert(vim.wait(5000, function() return text(buffer):find('first reply', 1, true) end))
assert(not vim.bo[buffer].modifiable)
-- The viewer must never invoke a process other than the read-only ledger commands.
local system = vim.system
vim.system = function(args, ...)
  assert(args[1] == 'codex-delegate' and (args[4] == '--log' or args[4] == '--list'))
  return system(args, ...)
end
local notified = ''
vim.notify = function(message) notified = message end
require('agent_config_delegate').visual()
assert(notified:find('human-only', 1, true))
local file = assert(io.open(vim.env.LOG_PATH, 'a'))
file:write(vim.json.encode({ type = 'response_item', payload = {
  type = 'message', role = 'assistant', content = { { type = 'output_text', text = 'live reply' } }
} }) .. '\n')
file:close()
assert(vim.wait(5000, function() return text(buffer):find('live reply', 1, true) end))
assert(text(buffer):find('first reply', 1, true))
vim.api.nvim_buf_delete(buffer, { force = true })
vim.api.nvim_buf_delete(tasks, { force = true })
vim.cmd('qa!')
