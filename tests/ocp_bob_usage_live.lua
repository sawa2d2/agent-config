-- Opt-in real Bob test. The Python runner supplies isolated HOME and XDG state.
vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
local notices = {}
vim.notify = function(text) table.insert(notices, text) end
vim.cmd('runtime plugin/agent-acp.lua')
vim.cmd('edit ' .. vim.fn.fnameescape(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md'))
local module = require('agent_config_delegate')
local chat = assert(module.start())
local function wait(test, description)
  assert(vim.wait(45000, test, 50), description .. ': ' .. table.concat(notices, '\n'))
end
wait(function() return chat.acp_connection:is_connected() end, 'Real Bob session failed')
local session = chat.acp_connection.session_id
vim.fn.writefile({ session }, vim.env.TASK_BASE .. '/session-id')
local outcome
chat:add_callback('on_completed', function(_, result) outcome = result end)
vim.api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false,
  { 'Reply with exactly OK. Do not call tools or change any files.' })
chat:submit()
wait(function() return outcome ~= nil end, 'Real Bob turn timed out')
assert(outcome.status == 'success' and not outcome.error, 'Real Bob turn failed: ' .. vim.inspect(outcome))
wait(function() return chat._cockpit.bob_usage and chat._cockpit.bob_usage.used end,
  'Real Bob request usage not displayed')
local usage = chat._cockpit.bob_usage
local expected = string.format('Ctx: %g tok (last request; limit unavailable) | Cost: %g Bobcoins | Coins: unavailable',
  usage.used, usage.cost.amount)
local displayed = vim.wo[chat.ui.winnr].winbar
assert(displayed:find(expected, 1, true), displayed)
vim.fn.writefile({ vim.json.encode({ session = session, usage = usage, displayed = displayed }) },
  vim.env.TASK_BASE .. '/result.json')
vim.cmd('qa!')
