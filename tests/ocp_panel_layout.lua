-- Real layout paths with isolated ACP fixtures; no user sessions or settings.
local M = {}
local api = vim.api
local startup_window, startup_buffer
local function panel(flag)
  local found
  for _, win in ipairs(api.nvim_tabpage_list_wins(0)) do
    if vim.b[api.nvim_win_get_buf(win)][flag] then
      assert(not found, 'Duplicate ' .. flag)
      found = win
    end
  end
  return found
end
local function below(window, anchor)
  local pos, top = api.nvim_win_get_position(window), api.nvim_win_get_position(anchor)
  assert(pos[2] == top[2] and pos[1] > top[1], 'Panel must be below its column anchor')
end
function M.start(module, plan)
  assert(module.start() == nil, 'Unassigned plan must start without a conversation')
  startup_window = assert(panel('agent_config_actions'))
  startup_buffer = api.nvim_win_get_buf(startup_window)
  below(startup_window, plan)
  assert(#api.nvim_tabpage_list_wins(0) == 2)
  assert(not panel('agent_config_worker_logs'))
  assert(api.nvim_get_current_win() == plan, 'Startup keeps plan focus')
  assert(vim.fn.filereadable(vim.env.TASK_BASE .. '/started') == 0, 'Startup must not start ACP')
end
function M.check(module, first, wait)
  local function layout(target)
    local actions, logs = assert(panel('agent_config_actions')), assert(panel('agent_config_worker_logs'))
    below(actions, target.ui.winnr)
    below(logs, target._cockpit.editor)
    assert(#api.nvim_tabpage_list_wins(0) == 4)
    assert(api.nvim_win_get_position(actions)[2] < api.nvim_win_get_position(logs)[2])
    for _, win in ipairs({ actions, logs }) do
      assert(vim.fn.getwininfo(win)[1].height == 12, 'Keep 12 text rows')
      assert(vim.b[api.nvim_win_get_buf(win)].agent_config_human_only)
    end
    assert(api.nvim_get_current_win() == target._cockpit.editor, 'Keep plan focus after opening')
    return actions
  end
  local actions = layout(first)
  assert(actions == startup_window and api.nvim_win_get_buf(actions) == startup_buffer,
    'Move the startup action view without replacing it')
  local second = assert(module.new())
  wait(function() return second.acp_connection:is_connected() end)
  layout(second)
  assert(api.nvim_win_get_buf(panel('agent_config_actions')) == startup_buffer, 'Keep shared action buffer')
  vim.cmd('tabprevious')
  layout(first)
  assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0, 'Layout must not send prompts')
end
return M
