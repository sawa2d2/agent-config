-- Real queue, fake ACP, real isolated ledger; drive only the 60-second timer.
local api = vim.api
local continuation = require('agent_config_continuation')
local original_watch = continuation.watch
local ticks, stops = {}, {}
local fail_enqueue, hold_enqueue = false, false
local queues = {}
continuation.watch = function(target, plan, watch_queue)
  queues[target] = watch_queue
  local new_timer = vim.uv.new_timer
  vim.uv.new_timer = function()
    local index = #ticks + 1
    return { start = function(_, delay, interval, callback)
      assert(delay == 60000 and interval == 60000)
      ticks[index] = callback
    end, stop = function() stops[index] = true end, close = function() end }
  end
  local ok, err = pcall(original_watch, target, plan, function(chat)
    if fail_enqueue then fail_enqueue = false; error('fixture enqueue failure') end
    if not hold_enqueue then watch_queue(chat) end
  end)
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
  data.finalized = { commit = string.rep('f', 40) }; save()
  tick(); settle()
  assert(prompts() == 3, 'completed woke')
  assert(chat._cockpit.recovered_workers == 1, 'finalized worker retained in live presentation')
  assert(chat._cockpit.continuation.reason:find('Finalized:', 1, true))
  -- Explicit coordinator work with no worker/binding also enters the real FIFO.
  local task = string.rep('c', 32)
  local record = vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/' .. task .. '.json'
  json(record, { id = task, continuation_origin = origin,
    progress = { actor = 'coordinator', state = 'pending', authorized = true,
      summary = 'Checks authorized', next = 'Run checks' } })
  tick()
  wait(function() return prompts() == 4 and not chat.current_request and #chat._cockpit.queue == 0 end)
  -- Reproduce the transport boundary of skill-load distraction: the exact
  -- substantive question remains recorded even when the turn returns unrelated
  -- text. Fake ACP cannot establish a model-semantic fix.
  json(record, { id = task, completed = true })
  local question = 'Can another tab attach to the existing plan?'
  local skill = table.concat(vim.fn.readfile(vim.env.TASK_ROOT .. '/deploy/skills/a/SKILL.md'), '\n')
  local entry = { prompt = question, adapter = chat.adapter, session = chat.acp_connection.session_id, state = 'Queued' }
  entry.content = question .. '\n<skill>\n' .. skill .. '\n</skill>\n' .. continuation.selection(chat, entry, question)
  table.insert(chat._cockpit.queue, entry)
  queues[chat](chat)
  wait(function() return prompts() == 5 and not chat.current_request and #chat._cockpit.queue == 0 end)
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
  wait(function() return prompts() == 6 and not chat.current_request and #chat._cockpit.queue == 0 end)
  assert(api.nvim_get_current_tabpage() == tab and api.nvim_get_current_win() == window)
  assert(vim.deep_equal(cursor, api.nvim_win_get_cursor(window)), 'hidden checker moved cursor')
  assert(chat._cockpit.continuation.checked and chat._cockpit.continuation.actor:find('coordinator', 1, true))
  local function question_update(state, actor, reason)
    local result = vim.system({ 'codex-delegate', '--ocp', 'continue-question' }, { text = true,
      stdin = vim.json.encode({ origin = origin, id = id, op = 'update', state = state, actor = actor, reason = reason }) }):wait()
    assert(result.code == 0, result.stderr)
  end
  question_update('blocked', 'user', 'Awaiting requested details')
  tick(); settle()
  assert(prompts() == 6 and chat._cockpit.continuation.state == 'blocked')
  local cockpit = require('agent_config_delegate')
  assert(cockpit.tabline():find('Continue blocked', 1, true))
  api.nvim_set_current_tabpage(chat._cockpit.tab)
  cockpit.queue()
  local display = table.concat(api.nvim_buf_get_lines(0, 0, -1, false), '\n')
  assert(display:find('Continuation checked:', 1, true) and display:find('Next actor:', 1, true))
  assert(display:find('Awaiting requested details', 1, true))
  vim.cmd('close')
  api.nvim_set_current_tabpage(tab)
  question_update('done', 'none', 'Substantive answer supplied')
  tick(); settle()
  assert(prompts() == 6, 'answered question replayed')
  json(record, { id = task, continuation_origin = origin,
    progress = { actor = 'coordinator', state = 'pending', authorized = true,
      summary = 'Checks authorized', next = 'Run checks' } })
  -- Once submission has started, an error is uncertain and cannot be replayed.
  local submit = chat.submit
  chat.submit = function() error('fixture uncertain submit') end
  tick(); settle()
  chat.submit = submit
  assert(chat._cockpit.queue[1].state == 'Failed' and prompts() == 6)
  chat._cockpit.queue = {}
  tick(); settle()
  assert(prompts() == 6 and #chat._cockpit.queue == 0, 'uncertain submission replayed')
  api.nvim_buf_delete(plan, { force = true })
  assert(stops[1], 'timer survived plan unload')
  tick(); settle()
  assert(prompts() == 6)
end
