-- Planner state is indexed by exact origin; session ownership remains elsewhere.
local M = {}
local function directory() return vim.fn.stdpath('state') .. '/agent-config/cockpit' end
local function origin(identity)
  assert(type(identity.workspace) == 'string' and type(identity.adapter) == 'string' and
    type(identity.session) == 'string' and identity.session ~= '', 'Invalid Planner identity')
  return directory() .. '/origins/' .. vim.fn.sha256(vim.json.encode({
    identity.workspace, identity.adapter, identity.session })) .. '.json'
end
local function ledger(workspace)
  return workspace .. '/planner-ledger.json'
end
local function read(path, workspace)
  local value = vim.json.decode(table.concat(vim.fn.readfile(path), '\n'))
  assert(type(value) == 'table' and value.workspace == workspace and type(value.planners) == 'table' and
    vim.islist(value.planners),
    'Invalid Planner ledger: ' .. path)
  local seen = {}
  for _, item in ipairs(value.planners) do
    assert(type(item) == 'table' and type(item.adapter) == 'string' and type(item.session) == 'string' and
      item.session ~= '' and (item.state == 'active' or item.state == 'done'), 'Invalid Planner ledger entry: ' .. path)
    local key = vim.json.encode({ item.adapter, item.session })
    assert(not seen[key], 'Duplicate Planner ledger entry: ' .. path)
    seen[key] = true
  end
  return value
end
local function write(path, value, expected)
  local lines = { '{', '  "workspace": ' .. vim.json.encode(value.workspace) .. ',', '  "planners": [' }
  for i, item in ipairs(value.planners) do
    lines[#lines + 1] = '    ' .. vim.json.encode(item) .. (i < #value.planners and ',' or '')
  end
  vim.list_extend(lines, { '  ]', '}' })
  local temporary = path .. '.tmp-' .. vim.fn.getpid()
  assert(vim.fn.writefile(lines, temporary) == 0, 'Cannot write Planner ledger')
  assert(vim.fn.setfperm(temporary, 'rw-------') == 1, 'Cannot protect Planner ledger')
  if expected then
    assert(table.concat(vim.fn.readfile(path), '\n') == expected, 'Planner ledger changed during update')
  end
  local ok, err = vim.uv.fs_rename(temporary, path)
  assert(ok, err)
end
local function locked(workspace, operation)
  local path = ledger(workspace)
  local lock = path .. '.lock'
  local acquired, err
  vim.wait(5000, function()
    acquired, err = vim.uv.fs_mkdir(lock, 448)
    return acquired or not tostring(err):find('EEXIST', 1, true)
  end, 20)
  assert(acquired, 'Planner ledger is locked: ' .. tostring(err))
  local ok, result = xpcall(function()
    local value
    if vim.uv.fs_stat(path) then
      value = read(path, workspace)
    else
      assert(not vim.uv.fs_stat(path .. '.initialized'), 'Planner ledger is missing: ' .. path)
      local previous = directory() .. '/planner-ledgers/' .. vim.fn.sha256(workspace) .. '.json'
      if vim.uv.fs_stat(previous) then
        local snapshot = table.concat(vim.fn.readfile(previous), '\n')
        value = read(previous, workspace)
        assert(table.concat(vim.fn.readfile(previous), '\n') == snapshot, 'Previous Planner ledger changed during migration')
      else
        assert(not vim.uv.fs_stat(previous .. '.initialized'), 'Previous Planner ledger is missing: ' .. previous)
        -- Only recorded origins are imported. Legacy state migration is explicit.
        value = { workspace = workspace, planners = {} }
        for _, file in ipairs(vim.fn.glob(directory() .. '/origins/*.json', false, true)) do
          local identity = vim.json.decode(table.concat(vim.fn.readfile(file), '\n'))
          if identity.workspace == workspace then
            assert(origin(identity) == file, 'Invalid saved Planner identity: ' .. file)
            value.planners[#value.planners + 1] = { adapter = identity.adapter, session = identity.session, state = 'active' }
          end
        end
      end
      write(path, value)
    end
    if not vim.uv.fs_stat(path .. '.initialized') then
      local fd, marker_error = vim.uv.fs_open(path .. '.initialized', 'wx', 384)
      assert(fd, marker_error)
      vim.uv.fs_close(fd)
    end
    local snapshot = table.concat(vim.fn.readfile(path), '\n')
    return operation(value, path, snapshot)
  end, debug.traceback)
  local released, release_error = vim.uv.fs_rmdir(lock)
  assert(released, 'Cannot release Planner ledger lock: ' .. tostring(release_error))
  if not ok then error(result) end
  return result
end
local function find(value, identity)
  for _, item in ipairs(value.planners) do
    if item.adapter == identity.adapter and item.session == identity.session then return item end
  end
end
function M.lookup(identity)
  return locked(identity.workspace, function(value)
    local item = find(value, identity)
    return item and item.state or nil
  end)
end
function M.title(target)
  local cockpit = target._cockpit or {}
  local connection = target.acp_connection or {}
  local session = connection.session_id or connection._agent_config_last_session
  return cockpit.task_name or cockpit.label or cockpit.section_title or cockpit.ledger_name or target.title
    or (session and (target.adapter.name .. ' / ' .. session))
    or (cockpit.number and ('New Planner ' .. cockpit.number))
end
function M.entries(workspace)
  return locked(workspace, function(value)
    return vim.tbl_map(function(item)
      local identity = { workspace = workspace, adapter = item.adapter, session = item.session }
      return { identity = identity, state = item.state, name = item._comment, origin = origin(identity) }
    end, value.planners)
  end)
end
function M.get(identity)
  local file = origin(identity)
  return locked(identity.workspace, function(value)
    local item = find(value, identity)
    if item then return item.state end
    assert(not vim.uv.fs_stat(file), 'Recorded Planner is missing from ledger: ' .. file)
    return 'active'
  end)
end
function M.register(identity, section_title)
  local file = origin(identity)
  assert(vim.uv.fs_stat(file), 'Planner origin does not exist')
  return locked(identity.workspace, function(value, path, snapshot)
    if not find(value, identity) then
      value.planners[#value.planners + 1] = { adapter = identity.adapter, session = identity.session,
        state = 'active', _comment = section_title }
      write(path, value, snapshot)
    end
  end)
end
function M.set(identity, state)
  assert(state == 'active' or state == 'done', 'Invalid Planner state')
  assert(vim.uv.fs_stat(origin(identity)), 'Planner origin does not exist')
  return locked(identity.workspace, function(value, path, snapshot)
    local item = assert(find(value, identity), 'Recorded Planner is missing from ledger')
    item.state = state
    write(path, value, snapshot)
  end)
end
return M
