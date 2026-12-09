-- Real terminal input/notifications; only the ACP provider is a fixture.
vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
vim.g.mapleader = ' '
vim.cmd('runtime plugin/agent-acp.lua')
local api = vim.api
local module = require('agent_config_delegate')
local plan = api.nvim_get_current_buf()
api.nvim_buf_set_name(plan, vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md')
local selection = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_BASE .. '/selection'), '\n'))
local lines = { '# Target', '```agent-target', 'path: ' .. vim.env.TASK_REPO, '```' }
vim.list_extend(lines, selection)
api.nvim_buf_set_lines(plan, 0, -1, false, lines)
vim.cmd('write')
require('agent_config_plan').setup(plan)
local chat = assert(module.open())
local timer = vim.uv.new_timer()
timer:start(20, 20, vim.schedule_wrap(function()
  local ok, err = pcall(function()
    if not chat.acp_connection or not chat.acp_connection:is_connected() then return end
    -- Exercise Sending with a label wider than the actual terminal too.
    if vim.env.TASK_TERMINAL_SHAPE == 'label' then chat._cockpit.label = string.rep('長い送信先', 40) end
    api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { 'Unsent Planner draft' })
    api.nvim_set_current_win(chat._cockpit.editor)
    api.nvim_win_set_cursor(0, { 5, 0 })
    vim.fn.writefile({ 'ready' }, vim.env.TASK_BASE .. '/ready')
    timer:stop()
  end)
  if not ok then
    vim.fn.writefile({ tostring(err) }, vim.env.TASK_BASE .. '/error')
    timer:stop()
  end
end))
