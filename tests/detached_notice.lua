vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
local api = vim.api
local function run()
  local delegate = require('agent_config_delegate')
  local function connected(chat)
    assert(vim.wait(5000, function() return chat.acp_connection:is_connected() end))
  end
  local owner = assert(delegate.open())
  connected(owner)
  local origin = require('agent_config_worker_notifications').origin(owner)
  local other = assert(delegate.new())
  connected(other)
  local foreign = require('agent_config_worker_notifications').origin(other)
  assert(origin ~= foreign)
  local worker, repo = vim.env.TASK_WORKER, vim.env.TASK_REPO
  local ledger = repo .. '/.codex-tasks/' .. worker .. '.json'
  local function save(path, data)
    vim.fn.mkdir(vim.fn.fnamemodify(path, ':h'), 'p')
    vim.fn.writefile({vim.json.encode(data)}, path)
  end
  local function command(args, input)
    return vim.system(args, {cwd = repo, text = true, stdin = input and vim.json.encode(input)}):wait()
  end
  local function read()
    return vim.json.decode(table.concat(vim.fn.readfile(ledger), '\n'))
  end
  -- Substitute the verified ownership record for a live native Worker launch.
  save(ledger, {id = worker, branch = 'feat/worker', worktree = repo, ocp_origin = origin,
    execution = {owner = 'worker'}, execution_policy = 'worker'})
  save(origin .. '.workers/' .. worker .. '.json', {id = worker, repo = repo})
  local stale = string.rep('a', 32)
  save(origin .. '.workers/' .. stale .. '.json', {id = stale, repo = vim.env.TASK_BASE .. '/deleted'})
  vim.fn.writefile({'Local output ready'}, repo .. '/result.txt')
  assert(command({'git', 'add', 'result.txt'}).code == 0)
  assert(command({'git', 'commit', '-qm', 'Produce local output'}).code == 0)
  local head = vim.trim(command({'git', 'rev-parse', 'HEAD'}).stdout)
  local output = command({'git', 'show', head .. ':result.txt'})
  assert(output.code == 0 and vim.trim(output.stdout) == 'Local output ready')
  for _ = 1, 2 do
    local result = command({'codex-delegate', '--report', 'feat/worker', 'completed', '--summary',
      vim.trim(output.stdout), '--checks', 'Local-only check; deployment unavailable', '--commit', head})
    assert(result.code == 0, result.stderr)
  end
  local before = read()
  assert(#before.notifications == 1)
  local function lines()
    return api.nvim_buf_get_lines(0, 0, -1, false)
  end
  local function row(value)
    for n, line in ipairs(lines()) do if line:find(value, 1, true) then return n end end
  end
  vim.cmd('CockpitActions')
  assert(vim.wait(5000, function() return row('No action required.') end))
  api.nvim_set_current_tabpage(owner._cockpit.tab)
  vim.cmd('CockpitActions')
  assert(vim.wait(8000, function() return row('Local output ready') end), 'Missing completed report: ' .. table.concat(lines(), '\n'))
  vim.wait(3200, function() return false end)
  assert(row('feat/worker') and row('Local-only check; deployment unavailable'))
  assert(#vim.tbl_filter(function(line) return line:find('Local output ready', 1, true) end, lines()) == 1)
  api.nvim_set_current_tabpage(other._cockpit.tab)
  vim.cmd('CockpitActions')
  assert(not row('Local output ready'), 'Notice leaked across Planner tabs')
  local ack = {origin = foreign, worker = worker, id = before.notifications[1].id}
  assert(command({'codex-delegate', '--ocp', 'acknowledge-notice'}, ack).code ~= 0)
  assert(vim.deep_equal(read(), before))
  api.nvim_set_current_tabpage(owner._cockpit.tab)
  vim.cmd('CockpitActions')
  assert(vim.wait(5000, function() return row('Local output ready') end))
  api.nvim_win_set_cursor(0, {row('Local output ready'), 0})
  api.nvim_feedkeys(api.nvim_replace_termcodes('<CR>', true, false, true), 'xt', false)
  assert(vim.wait(5000, function() return row('No action required.') end))
  vim.wait(3200, function() return false end)
  assert(not row('Local output ready'))
  local after = read()
  assert(after.notifications[1].notice_acknowledged)
  after.notifications[1].notice_acknowledged = nil
  assert(vim.deep_equal(after, before), 'Acknowledgment changed worker state')
  assert(vim.trim(command({'git', 'rev-parse', 'HEAD'}).stdout) == head)
  assert(#owner._cockpit.queue == 0 and #other._cockpit.queue == 0)
  print('PASS detached completion')
end
api.nvim_create_autocmd('VimEnter', {once = true, callback = function()
  vim.defer_fn(function()
    local ok, err = xpcall(run, debug.traceback)
    if not ok then io.stderr:write(err .. '\n') end
    vim.cmd(ok and 'qa!' or 'cquit! 1')
  end, 500)
end})
