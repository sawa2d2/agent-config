-- Real queue, fake ACP, real isolated ledger; drive only the 60-second timer.
local api = vim.api
local continuation = require('agent_config_continuation')
local original_watch = continuation.watch
local ticks, stops = {}, {}
continuation.watch = function(...)
  local new_timer = vim.uv.new_timer
  vim.uv.new_timer = function()
    local index = #ticks + 1
    return { start = function(_, delay, interval, callback)
      assert(delay == 60000 and interval == 60000)
      ticks[index] = callback
    end, stop = function() stops[index] = true end, close = function() end }
  end
  local ok, err = pcall(original_watch, ...)
  vim.uv.new_timer = new_timer
  assert(ok, err)
end

return function(chat)
  local notices = require('agent_config_worker_notifications')
  local origin = notices.origin(chat)
  local worker = string.rep('a', 32)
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
  local function tick() if ticks[1] then ticks[1]() end end
  local function settle() vim.wait(250, function() return false end, 10) end
  local function prompts()
    local count = 0
    for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
      local event = vim.json.decode(line)
      if event.method == 'session/prompt' then
        assert(event.params.sessionId == chat.acp_connection.session_id, 'wrong owner woke')
        count = count + 1
      end
    end
    return count
  end
  local plan = api.nvim_win_get_buf(chat._cockpit.editor)
  chat.current_request = { fixture = true }
  tick(); settle()
  assert(#chat._cockpit.queue == 0 and prompts() == 0, 'busy woke')
  chat.current_request = nil
  chat._cockpit.queue = { { state = 'Failed', error = 'uncertain delivery' } }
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
  chat.ui:unlock_buf()
  api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { 'KEEP DRAFT' })
  tick(); tick()
  wait(function() return prompts() == 1 and not chat.current_request and #chat._cockpit.queue == 0 end)
  assert(table.concat(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false), '\n'):find('KEEP DRAFT', 1, true))
  tick(); settle()
  assert(prompts() == 1, 'unchanged revision duplicated')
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
  assert(prompts() == 1 and #chat._cockpit.queue == 0, 'send-time race woke')
  tick(); settle()
  assert(prompts() == 1, 'blocked woke')
  -- Even the synchronous send-time read can dispatch scheduled editor input.
  json(action, { origin = origin, status = 'resolved', worker = worker })
  data.report.reported_at = 'three'; save()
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
  assert(prompts() == 1 and #chat._cockpit.queue == 0, 'send-time busy race woke')
  chat.current_request = nil
  -- Queue replacement during validation must not remove the new user entry.
  data.report.reported_at = 'four'; save()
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
  assert(prompts() == 1 and chat._cockpit.queue[1] == replacement, 'replacement queue lost')
  chat._cockpit.queue = {}
  data.finalized = { commit = string.rep('f', 40) }; save()
  tick(); settle()
  assert(prompts() == 1, 'completed woke')
  api.nvim_buf_delete(plan, { force = true })
  assert(stops[1], 'timer survived plan unload')
  tick(); settle()
  assert(prompts() == 1)
end
