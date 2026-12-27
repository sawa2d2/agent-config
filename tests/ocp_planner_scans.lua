-- Hold the real routing lock while the plan clock and notification watcher compete.
return function(chat, origin, tick, startup)
  local delegate = require('agent_config_delegate')
  local function poll() delegate.scan('notify', chat) end
  local system, scans, fail = vim.system, {}, true
  vim.system = function(args, opts, callback)
    if args[1] ~= 'codex-delegate' or args[3] ~= 'planners' then return system(args, opts, callback) end
    local request = vim.json.decode(opts.stdin)
    if fail then opts.stdin = '{}'; fail = false end
    if startup and request.mode == 'tick' then
      -- Supply running evidence without a live tmux Worker or a model rollout.
      local receive = callback
      callback = vim.schedule_wrap(function(result)
        local rows = vim.json.decode(result.stdout)
        for _, row in ipairs(rows) do
          if row.origin ~= origin then row.running = true end
        end
        result.stdout = vim.json.encode(rows)
        receive(result)
      end)
    end
    request.process = system(args, opts, callback)
    scans[#scans + 1] = request
    return request.process
  end

  -- A failed startup inspection must still drain a pending notification.
  delegate.scan('start')
  poll()
  local startup_count = #scans
  assert(vim.wait(5000, function() return chat._cockpit.task_name == 'Current title' end))
  assert(#scans == 2 and scans[1].process:wait().code ~= 0 and scans[2].mode == 'notify')
  scans = {}

  local ready = false
  local lock = vim.system({ 'python3', '-c', [[
import fcntl, sys
with open(sys.argv[1], 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    print('ready', flush=True)
    sys.stdin.read()
]], vim.fn.fnamemodify(origin, ':h') .. '/.handoffs.lock' }, {
    stdin = true, stdout = function(_, data) if data then ready = true end end,
  })
  assert(vim.wait(5000, function() return ready end))
  chat._cockpit.draft = { 'Keep draft' }
  poll()
  if startup then delegate.scan('start') end
  tick()
  for _ = 1, 5 do poll() end
  vim.wait(150, function() return false end)
  return function(new_origin)
    local live, launched = 0, #scans
    for _, scan in ipairs(scans) do
      if vim.uv.kill(scan.process.pid, 0) then live = live + 1 end
    end
    lock:write(nil)
    assert(lock:wait().code == 0)
    for i = 1, launched do assert(scans[i].process:wait(5000).code == 0) end
    assert(live == 1 and launched == 1, 'live planner children: ' .. live .. ', launched: ' .. launched)
    assert(startup_count == 1, 'overlapping startup scans: ' .. startup_count)
    assert(vim.wait(5000, function() return #scans >= 2 end))
    assert(scans[1].mode == 'notify' and scans[2].mode == 'tick')
    assert(vim.tbl_contains(scans[2].origins, new_origin), 'reused stale origins')
    assert(chat.acp_connection:is_connected() and chat._cockpit.draft[1] == 'Keep draft')
    vim.system = system
  end
end
