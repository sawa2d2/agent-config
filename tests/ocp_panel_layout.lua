-- Default layouts hide action/log displays; ownership and drafts remain intact.
local M = {}
local api = vim.api
local function hidden()
  for _, win in ipairs(api.nvim_tabpage_list_wins(0)) do
    local buffer = api.nvim_win_get_buf(win)
    assert(not vim.b[buffer].agent_config_actions and not vim.b[buffer].agent_config_worker_logs)
  end
end
function M.start(module, plan)
  assert(module.start() == nil)
  hidden()
  assert(#api.nvim_tabpage_list_wins(0) == 1)
  assert(api.nvim_get_current_win() == plan)
  assert(vim.fn.filereadable(vim.env.TASK_BASE .. '/started') == 0)
end
function M.check(module, first, wait)
  local function layout(target)
    hidden()
    assert(#api.nvim_tabpage_list_wins(0) == 2)
    assert(api.nvim_get_current_win() == target._cockpit.editor)
    local connection = target.acp_connection
    local key = vim.fn.sha256(vim.json.encode({ connection._agent_config_workspace,
      target.adapter.name, connection.session_id }))
    local path = vim.fn.stdpath('state') .. '/agent-config/cockpit/origins/' .. key .. '.json'
    wait(function() return vim.fn.filereadable(path) == 1 end)
  end
  layout(first)
  local notes = api.nvim_win_get_buf(first._cockpit.editor)
  local before = api.nvim_buf_get_lines(notes, 0, -1, false)
  local second = assert(module.new())
  wait(function() return second.acp_connection:is_connected() end)
  layout(second)
  vim.cmd('tabprevious')
  layout(first)
  assert(vim.deep_equal(before, api.nvim_buf_get_lines(notes, 0, -1, false)))
  assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
end
return M
