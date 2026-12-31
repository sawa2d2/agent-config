-- Actual isolated ACP and the unmodified 30-second cockpit watcher.
return function(chat)
  local origin = require('agent_config_worker_notifications').origin(chat)
  local repo, root = vim.env.TASK_REPO, vim.env.TASK_BASE
  local function run(args, input, cwd)
    local result = vim.system(args, { cwd = cwd or repo, text = true, stdin = input }):wait()
    assert(result.code == 0, result.stderr)
    return vim.trim(result.stdout)
  end
  local function json(path, value)
    vim.fn.mkdir(vim.fn.fnamemodify(path, ':h'), 'p')
    vim.fn.writefile({ vim.json.encode(value) }, path)
  end
  local function cli(mode, value)
    value.origin = origin
    return vim.json.decode(run({ 'codex-delegate', '--ocp', mode }, vim.json.encode(value)))
  end
  local base = run({ 'git', 'rev-parse', 'HEAD' })
  local ids = {}
  local addresses = {}
  for index = 1, 2 do
    local tree, branch = root .. '/actual-worker' .. index, 'feat/actual-' .. index
    local id = 'git:' .. vim.fn.sha256(repo .. ':' .. branch)
    ids[index] = id
    addresses[index] = { repo = repo, branch = branch }
    run({ 'git', 'worktree', 'add', '-qb', branch, tree, base })
    vim.fn.writefile({ tostring(index) }, tree .. '/file' .. index)
    run({ 'git', '-C', tree, 'add', 'file' .. index })
    run({ 'git', '-C', tree, 'commit', '-qm', 'initial' })
    json(origin .. '.workers/' .. id .. '.json', { id = id, repo = repo })
    json(repo .. '/.codex-tasks/' .. id .. '.json', { id = id, branch = branch, worktree = tree,
      ocp_origin = origin, coordinator_progress = { state = 'done', actor = 'none', next = 'Fixture worker idle' } })
  end
  local integration = cli('integration-start', { workers = addresses, base = base })
  local function checked(previous)
    return vim.wait(150000, function()
      local status = cli('integration-status', { id = integration.id })
      return status.result_current and status.worktree ~= previous and not chat.current_request
    end, 1000)
  end
  assert(checked(''), 'initial integration was not tested by real agent')
  for index, id in ipairs(ids) do
    local before = cli('integration-status', { id = integration.id })
    local tree = root .. '/actual-worker' .. index
    vim.fn.writefile({ 'update' .. index }, tree .. '/file' .. index)
    run({ 'git', '-C', tree, 'add', 'file' .. index })
    run({ 'git', '-C', tree, 'commit', '-qm', 'update' })
    run({ 'codex-delegate', '--report', addresses[index].branch, 'completed', '--summary',
      'Fixture worker committed update ' .. index, '--checks', 'git commit in isolated test repository' }, nil, tree)
    assert(checked(before.worktree), 'updated integration was not retested after worker ' .. index)
    local record = vim.json.decode(table.concat(vim.fn.readfile(repo .. '/.codex-tasks/' .. id .. '.json'), '\n'))
    assert(record.notifications and record.notifications[1].delivery == 'delivered', 'worker notification not delivered')
  end
  local result = cli('integration-status', { id = integration.id })
  assert(vim.fn.readfile(result.worktree .. '/file1')[1] == 'update1')
  assert(vim.fn.readfile(result.worktree .. '/file2')[1] == 'update2')
  json(root .. '/real-integration-result', result)
end
