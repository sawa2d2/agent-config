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
  local function navigate(action_id)
    local result
    vim.system({ 'agent-task', 'action' }, { text = true, stdin = vim.json.encode({
      op = 'navigate', origin = origin, id = action_id,
    }) }, function(done) result = done end)
    wait(function() return result ~= nil end)
    return result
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
      op = 'set', origin = origin, worker = id, title = title, request = 'Inspect the change', category = 'manual', human_reason = 'Private device', expected = 'Visible',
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
    assert(api.nvim_buf_get_lines(buffer, row + 3, row + 4, false)[1]:find(hint, 1, true))
    assert(vim.deep_equal(record, vim.fn.readfile(path)))
    -- Invoke the external popup API while a different tmux pane and chat are active.
    api.nvim_set_current_win(other.ui.winnr)
    tmux('select-window', '-t', role == 'P' and pane or vim.env.TMUX_PANE)
    local result = navigate(item.id)
    assert(result.code == 0 and vim.json.decode(result.stdout).opened, result.stdout .. result.stderr)
    assert(active_pane() == (role == 'P' and vim.env.TMUX_PANE or pane))
    assert(api.nvim_get_current_win() == (role == 'P' and owner.ui.winnr or other.ui.winnr))
    assert(vim.deep_equal(record, vim.fn.readfile(path)))
    if role == 'W' then
      tmux('select-window', '-t', vim.env.TMUX_PANE)
      tmux('set-option', '-p', '-t', pane, '@codex_delegate_task', 'stale')
      assert(navigate(item.id).code ~= 0 and active_pane() == vim.env.TMUX_PANE)
      tmux('set-option', '-p', '-t', pane, '@codex_delegate_task', id)
    end
    api.nvim_set_current_win(window)
    if role == 'W' then
      local replies = require('agent_config_action_reply')
      local send, select, input, confirm = replies.send, vim.ui.select, vim.ui.input, vim.fn.confirm
      local received
      replies.send = function(selected, target, response)
        assert(selected.id == item.id and selected.worker == id and target == nil)
        received = response or selected.reply or true
      end
      local function enter(category, candidates, guidance)
        run({ 'agent-task', 'action' }, vim.json.encode({
          op = 'set', origin = origin, worker = id, id = item.id, title = title,
          request = category, category = category, candidates = candidates,
          human_reason = 'Private device', expected = 'Visible',
        }))
        wait(function()
          local lines = api.nvim_buf_get_lines(buffer, 0, -1, false)
          for i, line in ipairs(lines) do
            if line == title and lines[i + 1] == category then
              local help = lines[i + (category == 'manual' and 4 or 2)]
              assert(help:find(guidance, 1, true) and help:find(hint, 1, true), help)
              api.nvim_win_set_cursor(window, { i, 0 })
              return true
            end
          end
        end)
        received = nil
        keys('<CR>')
      end
      vim.fn.confirm = function(_, options) assert(options == '&Done\n&No longer needed\n&Cancel'); return 2 end
      vim.ui.input = function(_, done) done('already saved') end
      enter('manual', nil, 'No longer needed')
      assert(received == 'No longer needed: already saved')
      vim.ui.select = function(choices, _, done)
        assert(vim.deep_equal(choices, { 'CSV', 'Other (describe)', 'Cancel' }))
        done('CSV', 1)
      end
      enter('decision', { 'CSV' }, 'choose answer')
      assert(received == 'CSV')
      vim.ui.select = function(choices, _, done)
        assert(vim.deep_equal(choices, { 'It worked', 'I will do it now', 'It failed', 'Other (describe)', 'Cancel' }))
        done('It failed', 3)
      end
      vim.ui.input = function(_, done) done('missing export') end
      enter('verification', nil, 'It failed')
      assert(received == 'It failed: missing export')
      enter('permission', nil, 'no registered reply')
      assert(received == nil)
      replies.send, vim.ui.select, vim.ui.input, vim.fn.confirm = send, select, input, confirm
    end
  end
  local planner = vim.json.decode(run({ 'agent-task', 'action' }, vim.json.encode({
    op = 'set', origin = origin, title = 'Planner only', category = 'decision', request = 'Choose',
  })))
  api.nvim_set_current_win(other.ui.winnr)
  assert(navigate(planner.id).code == 0 and api.nvim_get_current_win() == owner.ui.winnr)
  run({ 'agent-task', 'action' }, vim.json.encode({
    op = 'resolve', origin = origin, id = planner.id, resolution = 'Fixture closed',
  }))
  api.nvim_set_current_win(other.ui.winnr)
  assert(navigate(planner.id).code ~= 0 and api.nvim_get_current_win() == other.ui.winnr)
  for _, chat in ipairs({ owner, other }) do
    assert(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)[1] == 'Draft ' .. chat.bufnr)
    assert(not chat.current_request and #chat._cockpit.queue == 0)
  end
end
