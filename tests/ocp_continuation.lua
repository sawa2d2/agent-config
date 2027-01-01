-- Real queue, fake ACP, real isolated ledger; drive only the 30-second timer.
local api = vim.api
local continuation = require('agent_config_continuation')
local original_watch = continuation.watch
local original_plan_watch = continuation.plan_watch
local ticks, stops = {}, {}
local fail_enqueue, hold_enqueue = false, false
local queues = {}
continuation.plan_watch = function(plan, workspace)
  local new_timer = vim.uv.new_timer
  vim.uv.new_timer = function()
    local index = #ticks + 1
    return { start = function(_, delay, interval, callback)
      assert(delay == 30000 and interval == 30000)
      ticks[index] = callback
    end, stop = function() stops[index] = true end, close = function() end }
  end
  local ok, result = pcall(original_plan_watch, plan, workspace)
  vim.uv.new_timer = new_timer
  assert(ok, result)
  return result
end
continuation.watch = function(target, plan, watch_queue)
  queues[target] = watch_queue
  original_watch(target, plan, function(chat)
    if fail_enqueue then fail_enqueue = false; error('fixture enqueue failure') end
    if not hold_enqueue then watch_queue(chat) end
  end)
end

return function(chat, native_notify)
  local notices = require('agent_config_worker_notifications')
  local origin = notices.origin(chat)
  local worker = vim.env.TASK_WORKER
  local path = vim.env.TASK_REPO .. '/.codex-tasks/' .. worker .. '.json'
  local data = { id = worker, branch = 'feat/worker', ocp_origin = origin,
    report = { state = 'completed', reported_at = 'one' }, notifications = {
      { id = string.rep('b', 32), state = 'completed', summary = 'Checked', reported_at = 'one', delivery = 'delivered' } } }
  local function json(file, value)
    vim.fn.mkdir(vim.fn.fnamemodify(file, ':h'), 'p')
    vim.fn.writefile({ vim.json.encode(value) }, file)
  end
  local function save() json(path, data) end
  json(origin .. '.workers/' .. worker .. '.json', { id = worker, repo = vim.env.TASK_REPO })
  save()
  local function wait(test) assert(vim.wait(5000, test, 10), 'continuation timeout') end
  local function tick()
    if not ticks[1] then return end
    if vim.env.CONTINUATION_CASE and vim.env.CONTINUATION_CASE ~= 'park-planner' then return ticks[1]() end
    -- Keep injected races and drafts in place through the last deferred launch.
    local launches, ready, yielded = {}, true, true
    local system, pending = vim.system, 0
    vim.system = function(args, opts, callback)
      local action = args[3]
      local scan = action == 'planners' and vim.json.decode(opts.stdin).mode == 'tick'
      if action ~= 'continue' and action ~= 'worker-tick' and not scan then
        return system(args, opts, callback)
      end
      yielded = yielded and ready
      ready = false
      vim.schedule(function() ready = true end)
      table.insert(launches, action == 'continue' and vim.json.decode(opts.stdin).origin or action)
      pending = pending + 1
      return system(args, opts, function(result)
        callback(result)
        vim.schedule(function() pending = pending - 1 end)
      end)
    end
    ticks[1]()
    wait(function() return (stops[1] or vim.tbl_contains(launches, 'worker-tick')) and pending == 0 end)
    vim.system = system
    assert(yielded, 'Watcher launched consecutive checks without servicing scheduled input')
    return launches
  end
  local function settle()
    if vim.env.CONTINUATION_CASE then vim.wait(250, function() return false end, 10); return end
    wait(function() return not chat._cockpit.queue_timer end)
  end
  local original_session = chat.acp_connection.session_id
  local function prompts()
    local count = 0
    for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
      local event = vim.json.decode(line)
      if event.method == 'session/prompt' then
        assert(event.params.sessionId == original_session, 'wrong owner woke')
        count = count + 1
      end
    end
    return count
  end
  if vim.env.CONTINUATION_CASE then
    if vim.env.CONTINUATION_CASE == 'park-planner' then
      -- Detached reports are human-only; even multiple attached Workers do
      -- not require a resident Planner model process. Keep the plan timer.
      data.execution = { owner = 'worker' }
      data.report.state = 'running'
      save()
      local other = vim.deepcopy(data)
      other.id = string.rep('e', 32)
      json(origin .. '.workers/' .. other.id .. '.json', { id = other.id, repo = vim.env.TASK_REPO })
      json(vim.env.TASK_REPO .. '/.codex-tasks/' .. other.id .. '.json', other)
      chat._cockpit.draft = { 'Keep draft' }
      tick(); settle()
      assert(chat.acp_connection:is_connected(), 'parked with a draft')
      chat._cockpit.draft = {}
      tick()
      wait(function() return chat._cockpit.parked and not chat.acp_connection:is_connected() end)
      assert(api.nvim_buf_is_valid(chat.bufnr) and not stops[1], 'park destroyed the plan/session')
      assert(prompts() == 0, 'worker activity woke Planner')
      local id = string.rep('d', 32)
      json(origin .. '.actions/.questions', { [id] = { id = id, origin = origin, text = 'Replan',
        actor = 'coordinator', state = 'pending', reason = 'Replan required', delivery = 'delivered' } })
      tick()
      wait(function() return prompts() == 1 end)
      assert(chat.acp_connection.session_id == original_session, 'wake created another session')
      assert(not chat._cockpit.parked, 'wake failed to clear parking state')
      return
    end
    if vim.env.CONTINUATION_CASE:match('^closed') then
      local release
      local startup = vim.env.CONTINUATION_CASE == 'closed-start'
      if startup or vim.env.CONTINUATION_CASE == 'closed-scan' then
        data.task_description = 'Current title'
        save()
        release = dofile(vim.env.TASK_ROOT .. '/tests/ocp_planner_scans.lua')(chat, origin, tick, startup)
      end
      data.finalized = { commit = string.rep('f', 40) }; save()
      local identity = vim.json.decode(vim.fn.readfile(origin)[1])
      identity.session = 'previous'
      original_session = identity.session
      local file = vim.fn.fnamemodify(origin, ':h') .. '/' ..
        vim.fn.sha256(vim.json.encode({ identity.workspace, identity.adapter, identity.session })) .. '.json'
      json(file, identity)
      require('agent_config_planner_state').register(identity, 'Closed task')
      local id = string.rep('d', 32)
      local wid = string.rep('e', 32)
      local record = vim.env.TASK_REPO .. '/.codex-tasks/' .. wid .. '.json'
      json(file .. '.workers/' .. wid .. '.json', { id = wid, repo = vim.env.TASK_REPO })
      local other = vim.deepcopy(data)
      other.id, other.ocp_origin = wid, file
      if vim.env.CONTINUATION_CASE == 'closed-notify' then
        other.finalized = nil
        other.notifications[1].delivery = 'pending'
        json(record, other)
        assert(vim.wait(12000, function() return prompts() == 1 end, 10), 'notification timeout')
        assert(api.nvim_get_current_tabpage() == chat._cockpit.tab)
        return
      end
      other.notifications = {}
      json(record, other)
      if not startup then
        json(file .. '.actions/.questions', { [id] = { id = id, origin = file, text = 'Check',
          actor = 'coordinator', state = 'pending', reason = 'Unanswered', delivery = 'delivered' } })
      end
      if release then release(file) else tick() end
      if startup then
        wait(function()
          for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
            local event = vim.json.decode(line)
            if event.method == 'session/load' and event.params.sessionId == identity.session then return true end
          end
        end)
        assert(prompts() == 0 and api.nvim_get_current_tabpage() == chat._cockpit.tab)
        return
      end
      wait(function() return prompts() == 1 end)
      assert(api.nvim_get_current_tabpage() == chat._cockpit.tab)
      local owner = require('agent_config_delegate').focus_origin(identity)
      local connection = owner.acp_connection
      wait(function() return not owner.current_request and #owner._cockpit.queue == 0 end)
      json(file .. '.actions/.questions', vim.empty_dict())
      json(file .. '.actions/.recovery', { latest_user = { id = 'closed' } })
      tick(); settle()
      assert(api.nvim_buf_is_valid(owner.bufnr), 'current tab closed')
      api.nvim_set_current_win(chat._cockpit.editor)
      owner._cockpit.draft = { 'Keep' }
      tick(); settle()
      assert(api.nvim_buf_is_valid(owner.bufnr), 'draft lost')
      owner._cockpit.draft = {}
      tick()
      wait(function() return not api.nvim_buf_is_valid(owner.bufnr) and not connection:is_connected() end)
      assert(require('agent_config_planner_state').lookup(identity) == 'active')
      return
    end
    if vim.env.CONTINUATION_CASE == 'integration' then
      data.finalized = { commit = string.rep('f', 40) }; save()
      local function run(args, input)
        local result = vim.system(args, { cwd = vim.env.TASK_REPO, text = true, stdin = input }):wait()
        assert(result.code == 0, result.stderr)
        return vim.trim(result.stdout)
      end
      local base = run({ 'git', 'rev-parse', 'HEAD' })
      local addresses = {}
      for index = 1, 2 do
        local tree, branch = vim.env.TASK_BASE .. '/integration-worker' .. index, 'feat/integration-' .. index
        local id = 'git:' .. vim.fn.sha256(vim.env.TASK_REPO .. ':' .. branch)
        run({ 'git', 'worktree', 'add', '-qb', branch, tree, base })
        vim.fn.writefile({ tostring(index) }, tree .. '/file' .. index)
        run({ 'git', '-C', tree, 'add', 'file' .. index })
        run({ 'git', '-C', tree, 'commit', '-qm', 'worker' })
        json(origin .. '.workers/' .. id .. '.json', { id = id, repo = vim.env.TASK_REPO })
        json(vim.env.TASK_REPO .. '/.codex-tasks/' .. id .. '.json', { id = id, branch = branch,
          worktree = tree, ocp_origin = origin })
        addresses[index] = { repo = vim.env.TASK_REPO, branch = branch }
      end
      local function cli(mode, payload)
        payload.origin = origin
        return vim.json.decode(run({ 'codex-delegate', '--ocp', mode }, vim.json.encode(payload)))
      end
      local integration = cli('integration-start', { workers = addresses, base = base })
      for index = 1, 2 do
        local tree = vim.env.TASK_BASE .. '/integration-worker' .. index
        vim.fn.writefile({ 'update' .. index }, tree .. '/file' .. index)
        run({ 'git', '-C', tree, 'add', 'file' .. index })
        run({ 'git', '-C', tree, 'commit', '-qm', 'update' })
        tick()
        wait(function() return prompts() == index and not chat.current_request and #chat._cockpit.queue == 0 end)
        local last
        for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
          local event = vim.json.decode(line)
          if event.method == 'session/prompt' then last = event.params.prompt[1].text end
        end
        assert(last:find(integration.id, 1, true), 'integration update missing from continuation')
        integration = cli('integration-refresh', { id = integration.id })
        assert(not integration.stale)
      end
      return
    end
    if vim.env.CONTINUATION_CASE == 'superseded' then
      data.finalized = { commit = string.rep('f', 40) }; save()
      local old, uncertain, add_uncertain, successor = dofile(vim.env.TASK_ROOT .. '/tests/ocp_superseded_launch.lua')({ origin = origin, json = json })
      local successor_path = vim.env.TASK_REPO .. '/.codex-tasks/' .. successor .. '.json'
      local completed = vim.json.decode(vim.fn.readfile(successor_path)[1])
      for key, value in pairs({ ocp_origin = origin .. '.other', plan_tasks = { string.rep('f', 32) },
        created_at = '2025-12-31T00:00:00+00:00', finalized = { commit = 'conflicting-receipt' } }) do
        local changed = vim.deepcopy(completed)
        changed[key] = value
        json(successor_path, changed)
        local snapshot = vim.system({ 'codex-delegate', '--ocp', 'continue' }, {
          text = true, stdin = vim.json.encode({ origin = origin }),
        }):wait()
        assert(snapshot.code == 0, snapshot.stderr)
        local tracked = vim.tbl_filter(function(item) return item.worker == old and item.scope == 'reconcile' end,
          vim.json.decode(snapshot.stdout).items)
        assert(#tracked == 1, 'Suppressed uncertain successor evidence: ' .. key)
      end
      json(successor_path, completed)
      add_uncertain()
      tick()
      wait(function() return prompts() == 1 and not chat.current_request and #chat._cockpit.queue == 0 end)
      tick(); settle(); tick(); settle()
      assert(prompts() == 1, 'unchanged never-started worker evidence was resent')
      local obsolete, tracked = 0, 0
      for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
        local event = vim.json.decode(line)
        if event.method == 'session/prompt' then
          local work = assert(event.params.prompt[1].text:match('Evidence to recheck: ([^\n]+)'))
          for _, item in ipairs(vim.json.decode(work)) do
            if item.worker == old then obsolete = obsolete + 1 end
            if item.worker == uncertain and item.scope == 'reconcile' then tracked = tracked + 1 end
          end
        end
      end
      -- The never-started worker surfaces once; later polls do not resend unchanged evidence.
      assert(obsolete == 0 and tracked == 1, ('three polls: obsolete=%d uncertain=%d'):format(obsolete, tracked))
      return
    end
    if vim.env.CONTINUATION_CASE == 'reselect' then
      return dofile(vim.env.TASK_ROOT .. '/tests/ocp_reselect.lua')({ chat = chat, origin = origin,
        worker = worker, data = data, save = save, json = json, wait = wait, settle = settle, prompts = prompts,
        notify = native_notify })
    end
    local script = (vim.env.CONTINUATION_CASE:match('^stall') or vim.env.CONTINUATION_CASE:match('^close')) and 'ocp_stall_analysis.lua' or 'ocp_continuation_recovery.lua'
    return dofile(vim.env.TASK_ROOT .. '/tests/' .. script)({
      chat = chat, origin = origin, worker = data, save_worker = save,
      json = json, tick = tick, settle = settle, prompts = prompts, wait = wait,
    })
  end
  local plan = api.nvim_win_get_buf(chat._cockpit.editor)
  chat.current_request = { fixture = true }
  tick(); settle()
  assert(#chat._cockpit.queue == 0 and prompts() == 0, 'busy woke')
  chat.current_request = nil
  chat._cockpit.queue = { { state = 'Queued', prompt = 'Existing unsent request' } }
  tick(); settle()
  assert(#chat._cockpit.queue == 1 and prompts() == 0, 'queued woke')
  chat._cockpit.queue = {}
  -- A response beginning during the async read must prevent enqueue/claim.
  local system = vim.system
  vim.system = function(args, opts, callback)
    if args[3] == 'continue' then
      return system(args, opts, function(result)
        vim.schedule(function() chat.current_request = { fixture = true }; callback(result) end)
      end)
    end
    return system(args, opts, callback)
  end
  tick(); settle()
  vim.system = system
  assert(#chat._cockpit.queue == 0 and prompts() == 0, 'read race woke')
  chat.current_request = nil
  -- Unrelated action cannot suppress this worker's review.
  local other = string.rep('d', 32)
  json(origin .. '.workers/' .. other .. '.json', { id = other, repo = vim.env.TASK_REPO })
  json(vim.env.TASK_REPO .. '/.codex-tasks/' .. other .. '.json', {
    id = other, branch = 'feat/other', ocp_origin = origin, report = { state = 'needs-input', summary = 'Waiting' } })
  json(origin .. '.actions/' .. string.rep('e', 32) .. '.json', {
    id = string.rep('e', 32), origin = origin, status = 'open', worker = other,
    title = 'Other task', category = 'decision', request = 'Choose the other task option' })
  -- A composer draft or active typing defers the continuation to a later poll.
  chat.ui:unlock_buf()
  api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { 'KEEP DRAFT' })
  tick(); settle(); tick(); settle()
  assert(prompts() == 0 and #chat._cockpit.queue == 0, 'continuation interrupted a composer draft')
  assert(table.concat(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false), '\n'):find('KEEP DRAFT', 1, true))
  api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { '' })
  local typing_tab, typing_win = api.nvim_get_current_tabpage(), api.nvim_get_current_win()
  local composer = vim.fn.win_findbuf(chat.bufnr)[1]
  assert(composer, 'composer window missing')
  api.nvim_set_current_win(composer)
  -- Headless -l cannot stay in Insert mode across polls; only the mode report is a fixture.
  local get_mode = api.nvim_get_mode
  api.nvim_get_mode = function() return { mode = 'i', blocking = false } end
  tick(); settle()
  assert(prompts() == 0 and #chat._cockpit.queue == 0, 'continuation interrupted typing')
  api.nvim_get_mode = get_mode
  api.nvim_set_current_tabpage(typing_tab); api.nvim_set_current_win(typing_win)
  tick()
  wait(function() return prompts() == 1 and not chat.current_request and #chat._cockpit.queue == 0 end)
  tick()
  wait(function() return prompts() == 2 and not chat.current_request and #chat._cockpit.queue == 0 end)
  assert(prompts() == 2, 'no-progress turn stranded unchanged work')
  -- A new revision queues, then an approval wait appearing before drain cancels.
  data.report.reported_at = 'two'; save()
  local action = origin .. '.actions/' .. string.rep('f', 32) .. '.json'
  vim.system = function(args, opts, callback)
    local result = system(args, opts, callback)
    if args[3] == 'continue-claim' then
      return { wait = function(_, timeout)
        local response = result:wait(timeout)
        json(action, { id = string.rep('f', 32), origin = origin, status = 'open', worker = worker,
          title = 'Task approval', category = 'merge', request = 'Review before merge' })
        return response
      end }
    end
    return result
  end
  tick(); settle()
  vim.system = system
  assert(prompts() == 2 and #chat._cockpit.queue == 0, 'send-time race woke')
  tick(); settle()
  assert(prompts() == 2, 'blocked woke')
  -- Even the synchronous send-time read can dispatch scheduled editor input.
  json(action, { origin = origin, status = 'resolved', worker = worker })
  -- Same revision remains eligible after the approval race cancellation.
  vim.system = function(args, opts, callback)
    local result = system(args, opts, callback)
    if args[3] == 'continue-check' then
      return { wait = function(_, timeout)
        local response = result:wait(timeout)
        chat.current_request = { fixture = true }
        return response
      end }
    end
    return result
  end
  tick(); settle()
  vim.system = system
  assert(prompts() == 2 and #chat._cockpit.queue == 0, 'send-time busy race woke')
  chat.current_request = nil
  -- Queue replacement during validation must not remove the new user entry.
  -- Same revision remains eligible after the busy race cancellation.
  local replacement = { state = 'Failed', error = 'retained user request' }
  vim.system = function(args, opts, callback)
    local result = system(args, opts, callback)
    if args[3] == 'continue-check' then
      return { wait = function(_, timeout)
        local response = result:wait(timeout)
        chat._cockpit.queue = { replacement }
        return response
      end }
    end
    return result
  end
  tick(); settle()
  vim.system = system
  assert(prompts() == 2 and chat._cockpit.queue[1] == replacement, 'replacement queue lost')
  chat._cockpit.queue = {}
  -- Starting the persistent send transition can also dispatch editor input.
  vim.system = function(args, opts, callback)
    local result = system(args, opts, callback)
    if args[3] == 'continue-start' then
      return { wait = function(_, timeout)
        local response = result:wait(timeout)
        chat.current_request = { fixture = true }
        return response
      end }
    end
    return result
  end
  tick(); settle()
  vim.system = system
  assert(prompts() == 2 and chat._cockpit.queue[1].state == 'Failed', 'start-time busy race woke')
  chat.current_request = nil
  chat._cockpit.queue = {}
  -- Known enqueue failure releases its reservation and leaves no hidden queue.
  fail_enqueue = true
  tick(); settle()
  assert(prompts() == 2 and #chat._cockpit.queue == 0, 'failed enqueue retained reservation')
  hold_enqueue = true
  tick(); settle()
  assert(#chat._cockpit.queue == 1, 'failed enqueue stranded work')
  local cancelled = chat._cockpit.queue[1]
  cancelled.fail() -- the real Ctrl-C path calls fail before detaching
  chat._cockpit.queue = {}
  hold_enqueue = false
  tick()
  wait(function() return prompts() == 3 and not chat.current_request and #chat._cockpit.queue == 0 end)
  -- If parking disconnected the session before the snapshot arrived, the
  -- watcher discards that read. The next poll must refresh the parked tab.
  local function refresh()
    local before = chat._cockpit.continuation
    tick(); settle()
    if chat._cockpit.parked and chat._cockpit.continuation == before then tick(); settle() end
    assert(chat._cockpit.continuation ~= before, 'stale continuation status')
  end
  data.finalized = { commit = string.rep('f', 40) }; save()
  refresh()
  assert(prompts() == 3, 'completed woke')
  assert(chat._cockpit.recovered_workers == 1, 'finalized worker retained in live presentation')
  assert(chat._cockpit.continuation.reason:find('Finalized:', 1, true))
  -- Explicit coordinator work with no worker/binding also enters the real FIFO.
  local task = string.rep('c', 32)
  local record = vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/' .. task .. '.json'
  json(record, { id = task })
  refresh()
  assert(prompts() == 3 and #chat._cockpit.queue == 0, 'ownerless work executed')
  assert(chat._cockpit.continuation.state == 'blocked', 'ownerless work silently idle')
  assert(chat._cockpit.continuation.reason:find('No continuation owner', 1, true))
  -- Native notifications from several missing records/tabs must not block input.
  local cockpit = require('agent_config_delegate')
  local missing = {}
  for number = 1, 12 do
    local id = string.format('%032x', number)
    local file = vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/' .. id .. '.json'
    json(file, { id = id })
    missing[id] = file
  end
  vim.cmd('tabnew')
  api.nvim_win_set_buf(0, plan)
  local other_chat = assert(cockpit.new())
  wait(function() return other_chat.acp_connection:is_connected() end)
  local active_tab, active_win = api.nvim_get_current_tabpage(), api.nvim_get_current_win()
  local active_cursor = api.nvim_win_get_cursor(active_win)
  local notify, notifications = vim.notify, {}
  vim.notify = function(message, ...)
    table.insert(notifications, message)
    native_notify(message, ...)
  end
  for _ = 1, 2 do
    local launches = tick()
    settle()
    local expected = { 'planners', origin, notices.origin(other_chat), 'worker-tick' }
    table.sort(expected)
    table.sort(launches)
    assert(vim.deep_equal(launches, expected), vim.inspect(launches))
    assert(api.nvim_get_current_tabpage() == active_tab and api.nvim_get_current_win() == active_win)
    assert(vim.deep_equal(active_cursor, api.nvim_win_get_cursor(active_win)), 'diagnostics moved cursor')
    assert(vim.api.nvim_get_mode().mode ~= 'r', 'diagnostics blocked input')
    for _, target in ipairs({ chat, other_chat }) do
      assert(target._cockpit.continuation.state == 'blocked')
      assert(#target._cockpit.queue == 0 and prompts() == 3, 'missing ownership executed work')
      api.nvim_set_current_tabpage(target._cockpit.tab)
      cockpit.queue()
      local display = table.concat(api.nvim_buf_get_lines(0, 0, -1, false), '\n')
      for id in pairs(missing) do
        assert(display:find(id .. ': Coordinator reconciliation required: No continuation owner', 1, true), display)
      end
      vim.cmd('close')
    end
    api.nvim_set_current_tabpage(active_tab)
    api.nvim_set_current_win(active_win)
  end
  -- A failed background read remains inspectable through the same status UI.
  vim.system = function(args, opts, callback)
    if args[3] == 'continue' then
      vim.schedule(function() callback({ code = 1, stderr = 'fixture continuation read failure' }) end)
      return {}
    end
    return system(args, opts, callback)
  end
  tick(); settle()
  vim.system = system
  assert(chat._cockpit.continuation.state == 'blocked' and chat._cockpit.continuation.actor == 'coordinator')
  api.nvim_set_current_tabpage(chat._cockpit.tab)
  cockpit.queue()
  local failure_display = table.concat(api.nvim_buf_get_lines(0, 0, -1, false), '\n')
  assert(failure_display:find('fixture continuation read failure', 1, true), failure_display)
  vim.cmd('close')
  vim.notify = notify
  assert(#notifications == 0, table.concat(notifications, '\n'))
  other_chat:close()
  for _, file in pairs(missing) do vim.fn.delete(file) end
  -- The remaining headless checks intentionally unload a plan with dirty buffers.
  if vim.g.agent_config_notification_ui then return end
  -- Register inspection through the supported editor-safe progress API.
  local server = vim.fn.serverstart(vim.env.TASK_BASE .. '/reconcile.sock')
  local source = vim.env.TASK_BASE .. '/reconcile-plan.md'
  vim.fn.writefile({ '- Inspect legacy task <!-- agent-task:' .. task .. ' -->' }, source)
  local task_buffer = vim.fn.bufadd(source)
  vim.fn.bufload(task_buffer)
  api.nvim_buf_set_lines(task_buffer, -1, -1, false, { '- Unsaved neighbor' })
  json(record, { id = task, source = source, server = server })
  local function progress(value)
    value.id = task
    local result
    vim.system({ 'agent-task', 'progress' }, { text = true, stdin = vim.json.encode(value) },
      function(r) result = r end)
    wait(function() return result ~= nil end)
    assert(result.code == 0, result.stdout .. result.stderr)
    assert(vim.bo[task_buffer].modified, 'progress discarded unsaved edits')
    assert(api.nvim_buf_get_lines(task_buffer, -2, -1, false)[1] == '- Unsaved neighbor')
    assert(#vim.fn.readfile(source) == 1, 'progress wrote dirty editor buffer')
  end
  progress({ state = 'pending', actor = 'coordinator', summary = 'Reconciliation assigned',
    next = 'Inspect original conversation authority', origin = origin, authorized = true, scope = 'reconcile' })
  hold_enqueue = true
  tick(); settle()
  assert(#chat._cockpit.queue == 1 and prompts() == 3, 'authorized reconciliation did not reach FIFO')
  assert(chat._cockpit.queue[1].content:find('"reconcile"', 1, true))
  assert(chat._cockpit.queue[1].content:find('do not execute the original task', 1, true))
  hold_enqueue = false
  queues[chat](chat)
  wait(function() return prompts() == 4 and not chat.current_request and #chat._cockpit.queue == 0 end)
  progress({ state = 'blocked', actor = 'coordinator', summary = 'Evidence unavailable',
    next = 'Coordinator must retrieve original authorization conversation' })
  hold_enqueue = true
  tick(); settle()
  assert(prompts() == 4 and #chat._cockpit.queue == 1, 'blocked inspection excluded')
  assert(chat._cockpit.queue[1].content:find('scope=reconcile', 1, true))
  chat._cockpit.queue[1].fail()
  chat._cockpit.queue = {}
  hold_enqueue = false
  local evidence_action = vim.system({ 'agent-task', 'action' }, { text = true,
    stdin = vim.json.encode({ op = 'set', origin = origin, title = 'Original task evidence', category = 'manual', human_reason = 'History is private', expected = 'Authorization available',
      request = 'Provide the original authorization conversation for this exact task' }) }):wait()
  assert(evidence_action.code == 0, evidence_action.stderr)
  local evidence_id = vim.json.decode(evidence_action.stdout).id
  progress({ state = 'blocked', actor = 'user', summary = 'Original evidence required',
    origin = origin, actions = { evidence_id } })
  tick(); settle(); tick(); settle()
  assert(prompts() == 4 and #chat._cockpit.queue == 0, 'valid action did not stop repeated reconciliation')
  local resolved = vim.system({ 'agent-task', 'action' }, { text = true,
    stdin = vim.json.encode({ op = 'resolve', origin = origin, id = evidence_id, resolution = 'Original evidence supplied' }) }):wait()
  assert(resolved.code == 0, resolved.stderr)
  progress({ state = 'pending', actor = 'coordinator', summary = 'Original execution authority verified',
    next = 'Run checks', origin = origin, authorized = true, scope = 'execute' })
  tick()
  wait(function() return prompts() == 5 and not chat.current_request and #chat._cockpit.queue == 0 end)
  -- Reproduce the transport boundary of skill-load distraction: the exact
  -- substantive question remains recorded even when the turn returns unrelated
  -- text. Fake ACP cannot establish a model-semantic fix.
  json(record, { id = task, completed = true })
  local question = 'Can another tab attach to the existing plan?'
  local skill = table.concat(vim.fn.readfile(vim.env.TASK_ROOT .. '/tests/fixtures/legacy-a/SKILL.md'), '\n')
  local entry = { prompt = question, adapter = chat.adapter, session = chat.acp_connection.session_id, state = 'Queued' }
  entry.content = question .. '\n<skill>\n' .. skill .. '\n</skill>\n' .. continuation.selection(chat, entry, question)
  local function assert_research_permit(content)
    for _, term in ipairs({'Decide', '背景', '解決方法', '変更後の挙動'}) do
      assert(content:find(term, 1, true), 'Missing Planner instruction: ' .. term)
    end
    assert(content:find('For implementation-oriented requests explicitly scoped to research/discussion', 1, true))
    assert(content:find('When any investigation identifies a concrete defect requiring implementation', 1, true))
    assert(content:find('Do not mark the selected question done merely because the defect was explained', 1, true))
    assert(content:find('state=blocked, actor=user, actions=[that Permit ID]', 1, true))
    assert(content:find('verification commands with expected results', 1, true))
    assert(content:find('Do not reissue Permit for already authorized work', 1, true))
    assert(content:find('For investigations requiring neither a fix nor requested implementation planning, supply the answer', 1, true))
  end
  assert_research_permit(entry.content)
  table.insert(chat._cockpit.queue, entry)
  queues[chat](chat)
  wait(function() return prompts() == 6 and not chat.current_request and #chat._cockpit.queue == 0 end)
  local questions = vim.json.decode(table.concat(vim.fn.readfile(origin .. '.actions/.questions'), '\n'))
  local id, selected = next(questions)
  assert(selected.text == question and selected.state == 'pending')
  assert(table.concat(api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n'):find('Loading the a skill is not merge approval.', 1, true))
  assert(selected.scope == 'answer/investigate only')
  local events = vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')
  assert(table.concat(events, '\n'):find(question, 1, true), 'selected question lost in skill payload')
  -- Hidden owner continues without stealing the active tab, cursor or draft.
  vim.cmd('tabnew')
  api.nvim_win_set_buf(0, plan)
  local tab, window = api.nvim_get_current_tabpage(), api.nvim_get_current_win()
  local cursor = api.nvim_win_get_cursor(window)
  tick()
  wait(function() return prompts() == 7 and not chat.current_request and #chat._cockpit.queue == 0 end)
  local latest_prompt
  for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
    local event = vim.json.decode(line)
    if event.method == 'session/prompt' then latest_prompt = vim.json.encode(event.params) end
  end
  assert_research_permit(latest_prompt)
  assert(api.nvim_get_current_tabpage() == tab and api.nvim_get_current_win() == window)
  assert(vim.deep_equal(cursor, api.nvim_win_get_cursor(window)), 'hidden checker moved cursor')
  assert(chat._cockpit.continuation.checked and chat._cockpit.continuation.actor:find('coordinator', 1, true))
  local function question_update(state, actor, reason, actions)
    local result = vim.system({ 'codex-delegate', '--ocp', 'continue-question' }, { text = true,
      stdin = vim.json.encode({ origin = origin, id = id, op = 'update', state = state, actor = actor, reason = reason, actions = actions }) }):wait()
    assert(result.code == 0, result.stderr)
  end
  local details = vim.system({ 'agent-task', 'action' }, { text = true,
    stdin = vim.json.encode({ op = 'set', origin = origin, title = 'Question details', category = 'decision',
      request = 'Which existing plan should the second tab attach to?' }) }):wait()
  assert(details.code == 0, details.stderr)
  question_update('blocked', 'user', 'Awaiting requested details', { vim.json.decode(details.stdout).id })
  refresh()
  assert(prompts() == 7 and chat._cockpit.continuation.state == 'blocked')
  local cockpit = require('agent_config_delegate')
  assert(not cockpit.tabline():find('Continue', 1, true))
  api.nvim_set_current_tabpage(chat._cockpit.tab)
  cockpit.queue()
  local display = table.concat(api.nvim_buf_get_lines(0, 0, -1, false), '\n')
  assert(display:find('Continuation checked:', 1, true) and display:find('Next actor:', 1, true))
  assert(display:find('Awaiting requested details', 1, true))
  vim.cmd('close')
  api.nvim_set_current_tabpage(tab)
  question_update('done', 'none', 'Substantive answer supplied')
  tick(); settle()
  assert(prompts() == 7, 'answered question replayed')
  json(record, { id = task, continuation_origin = origin,
    progress = { actor = 'coordinator', state = 'pending', authorized = true,
      summary = 'Checks authorized', next = 'Run checks' } })
  -- A failure before any ACP write is known unsent and must recover next poll.
  local submit = chat.submit
  chat.submit = function() error('fixture pre-transport submit') end
  tick(); settle()
  chat.submit = submit
  assert(chat._cockpit.queue[1].state == 'Failed' and prompts() == 7)
  tick()
  wait(function() return prompts() == 8 and not chat.current_request and #chat._cockpit.queue == 0 end)
  api.nvim_buf_delete(plan, { force = true })
  assert(stops[1], 'timer survived plan unload')
  tick(); settle()
  assert(prompts() == 8)
end
