-- Real cockpit and CodeCompanion; only the external ACP agent is a fixture.
vim.opt.rtp:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
vim.opt.rtp:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.rtp:prepend(vim.env.PLENARY_RUNTIME)
vim.cmd('runtime plugin/agent-acp.lua')
vim.api.nvim_buf_set_name(0, vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md')
local delegate = require('agent_config_delegate')
local first = assert(delegate.open())
assert(vim.wait(7000, function() return first.acp_connection:is_connected() end, 20))
first._cockpit.label = 'Mobile owner'
local second = assert(delegate.new())
assert(vim.wait(7000, function() return second.acp_connection:is_connected() end, 20))
second._cockpit.label = 'Other conversation'
vim.api.nvim_buf_set_lines(first.bufnr, first.header_line, -1, false, { 'Owner unsent draft' })
vim.api.nvim_buf_set_lines(second.bufnr, second.header_line, -1, false, { 'Other unsent draft' })
_G.action_web_targets = { first, second }
vim.fn.writefile({ vim.json.encode({ origin = require('agent_config_progress').origin(first),
  session = first.acp_connection.session_id, other = second.acp_connection.session_id }) }, vim.env.TASK_BASE .. '/ready')
