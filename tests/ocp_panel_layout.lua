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
  local chat = assert(module.start(), 'Startup opens the Default conversation')
  hidden()
  assert(#api.nvim_tabpage_list_wins(0) == 2)
  assert(api.nvim_get_current_win() == plan)
  assert(chat._cockpit.editor == plan)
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
  api.nvim_win_set_width(second.ui.winnr, 31)
  local resized = api.nvim_win_get_width(second.ui.winnr)
  assert(resized == 31)
  vim.cmd('tabprevious')
  layout(first)
  assert(api.nvim_win_get_width(first.ui.winnr) == resized,
    'Returning to an existing OCP tab must share the resized width: expected ' .. resized ..
      ', got ' .. api.nvim_win_get_width(first.ui.winnr))
  local third = assert(module.new())
  wait(function() return third.acp_connection:is_connected() end)
  layout(third)
  assert(api.nvim_win_get_width(third.ui.winnr) == resized,
    'New OCP tabs must inherit the shared pane ratio')
  api.nvim_win_set_width(third.ui.winnr, 45)
  vim.cmd('tabprevious')
  layout(first)
  assert(api.nvim_win_get_width(first.ui.winnr) == 45,
    'The most recently resized OCP tab must update the shared ratio')
  vim.cmd('tablast')
  layout(second)
  assert(api.nvim_win_get_width(second.ui.winnr) == 45,
    'Every existing OCP tab must adopt the shared ratio')
  local ratio = 45 / (45 + api.nvim_win_get_width(second._cockpit.editor))
  vim.cmd('tabnew')
  vim.o.columns = 120
  vim.cmd('tabprevious')
  layout(second)
  local left, right = api.nvim_win_get_width(second.ui.winnr), api.nvim_win_get_width(second._cockpit.editor)
  assert(left == math.floor((left + right) * ratio + 0.5),
    'Share the pane ratio across editor sizes, rather than a fixed column count')
  assert(vim.deep_equal(before, api.nvim_buf_get_lines(notes, 0, -1, false)))
  assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
end
return M
