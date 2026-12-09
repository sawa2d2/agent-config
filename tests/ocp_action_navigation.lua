return function(owner, module, keys, wait)
  local api = vim.api
  local origin = require('agent_config_progress').origin(owner)
  local other = module.new()
  wait(function() return other.acp_connection:is_connected() end)
  vim.cmd('CockpitActions')
  local window = api.nvim_get_current_win()
  local buffer = api.nvim_win_get_buf(window)
  local function run(argv, input)
    local result = vim.system(argv, { text = true, stdin = input }):wait()
    assert(result.code == 0, result.stderr .. result.stdout)
    return vim.trim(result.stdout)
  end
  local function tmux(...)
    return run({ 'tmux', ... })
  end
  local function save(path, obj)
    vim.fn.mkdir(vim.fs.dirname(path), 'p')
    vim.fn.writefile({ vim.json.encode(obj) }, path)
  end
  local function active_pane()
    return tmux('list-clients', '-F', '#{pane_id}')
  end
  for _, chat in ipairs({ owner, other }) do
    api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { 'Draft ' .. chat.bufnr })
  end
  for _, role in ipairs({ 'P', 'W' }) do
    local id = string.rep(role == 'P' and 'a' or 'b', 32)
    local pane = tmux('new-window', '-d', '-P', '-F', '#{pane_id}', '-n', role)
    tmux('set-option', '-p', '-t', pane, '@codex_delegate_task', id)
    save(origin .. '.workers/' .. id .. '.json', { id = id, repo = vim.env.TASK_REPO })
    save(vim.env.TASK_REPO .. '/.codex-tasks/' .. id .. '.json', {
      id = id, ocp_origin = origin, pane = pane, tmux_server = tmux('display-message', '-p', '-t', pane, '#{pid}'),
      pane_pid = tmux('display-message', '-p', '-t', pane, '#{pane_pid}'),
      execution = role == 'W' and { owner = 'worker', route = { branch = 'feature' } } or nil,
    })
    local title = role .. ' associated request'
    local item = vim.json.decode(run({ 'agent-task', 'action' }, vim.json.encode({
      op = 'set', origin = origin, worker = id, title = title, request = 'Inspect the change', category = 'manual',
    })))
    local path = origin .. '.actions/' .. item.id .. '.json'
    local record = vim.fn.readfile(path)
    local row
    wait(function()
      for index, line in ipairs(api.nvim_buf_get_lines(buffer, 0, -1, false)) do
        if line == title then row = index; return true end
      end
    end)
    api.nvim_set_current_win(window)
    api.nvim_win_set_cursor(window, { row, 0 })
    keys('<Space>')
    if role == 'P' then
      assert(api.nvim_get_current_win() == owner.ui.winnr, 'Associated Planner action must open its exact tab')
      assert(active_pane() == vim.env.TMUX_PANE, 'Planner navigation changed the tmux window')
    else
      assert(active_pane() == pane, 'Worker action must open its exact tmux window')
      assert(api.nvim_get_current_win() == window)
    end
    local header = api.nvim_buf_get_lines(buffer, row - 2, row - 1, false)[1]
    assert(header:sub(1, 2) == role .. ' ', header)
    local hint = role == 'W' and 'Space: open Worker window' or 'Space: open Planner tab'
    assert(api.nvim_buf_get_lines(buffer, row + 1, row + 2, false)[1]:find(hint, 1, true))
    assert(vim.deep_equal(record, vim.fn.readfile(path)))
  end
  for _, chat in ipairs({ owner, other }) do
    assert(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)[1] == 'Draft ' .. chat.bufnr)
    assert(not chat.current_request and #chat._cockpit.queue == 0)
  end
end
