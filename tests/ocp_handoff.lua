-- Real CodeCompanion/FIFO, fake ACP, isolated durable ledgers.
return function(chat, messages)
  local api = vim.api
  local module = require('agent_config_delegate')
  local handoff = require('agent_config_handoff')
  local origin = require('agent_config_worker_notifications').origin(chat)
  handoff.call({ op = 'bind-task', origin = origin, task = vim.env.HANDOFF_TASK })
  local function wait(test)
    assert(vim.wait(10000, test, 10), table.concat(messages, '\n'))
  end
  local function settle() vim.wait(180, function() return false end, 10) end
  local function state() return handoff.call({ op = 'status', origin = origin }).transition end
  local function submit(content)
    module.enqueue(chat, content, chat.acp_connection.session_id)
    wait(function() return #chat._cockpit.queue == 0 and not chat.current_request end)
    settle()
  end
  local function prompts()
    local result = {}
    for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
      local request = vim.json.decode(line)
      if request.method == 'session/prompt' then table.insert(result, request) end
    end
    return result
  end
  local function json(path, value)
    vim.fn.mkdir(vim.fn.fnamemodify(path, ':h'), 'p')
    vim.fn.writefile({ vim.json.encode(value) }, path)
  end
  local function continuation(action, request)
    local result = vim.system({ 'codex-delegate', '--ocp', action }, { text = true,
      stdin = vim.json.encode(request) }):wait()
    assert(result.code == 0, result.stderr)
    return vim.json.decode(result.stdout)
  end
  -- Missing, restored/out-of-turn, invalid and stale samples never nominate a handoff.
  submit('No usage request')
  assert(state() == vim.NIL)
  local pressure = require('agent_config_usage').pressure
  for _, sample in ipairs({ { used = 85, size = 100 }, { used = 85, size = 0 }, { used = -1, size = 100 } }) do
    chat.acp_connection:handle_incoming_request_or_notification({ method = 'session/update',
      params = { sessionId = chat.acp_connection.session_id, update = vim.tbl_extend('force', sample,
        { sessionUpdate = 'usage_update' }) } })
    assert(not pressure(chat))
    chat._cockpit.handoff_poll()
    assert(state() == vim.NIL)
  end
  -- A successful manual turn with high context pressure must not start a
  -- handoff solely because its separate nomination policy is enabled.
  if vim.env.HANDOFF_CASE == 'disabled' then
    local before = #prompts()
    submit('Pressure request')
    assert(#prompts() == before + 1 and state() == vim.NIL, 'Handoff ran without continuation opt-in')
    return
  end
  -- A saved/visible draft must survive a pressure-producing queued turn.
  chat.ui:unlock_buf()
  api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { 'Keep this draft' })
  submit('Pressure request')
  assert(state() == vim.NIL, 'draft allowed handoff')
  assert(require('agent_config_input').message(chat).content:find('Keep this draft', 1, true))
  require('agent_config_input').clear(chat)
  submit('No usage after pressure')
  assert(not pressure(chat) and state() == vim.NIL, 'old usage triggered')
  if vim.env.HANDOFF_CASE == 'success' then
    continuation('continue-question', { origin = origin, id = string.rep('1', 32), op = 'start', text = 'Investigate this selected question' })
    continuation('continue-question', { origin = origin, id = string.rep('1', 32), op = 'delivered' })
    local worker = string.rep('a', 32)
    json(origin .. '.workers/' .. worker .. '.json', { repo = vim.env.TASK_REPO, id = worker })
    json(vim.env.TASK_REPO .. '/.codex-tasks/' .. worker .. '.json', { id = worker, branch = 'feat/worker',
      ocp_origin = origin, report = { state = 'completed', reported_at = 'reviewed' }, notifications = {
        { id = string.rep('b', 32), state = 'completed', summary = 'Reviewed', reported_at = 'reviewed',
          delivery = 'delivered', review = { reported_at = 'reviewed' } } },
      coordinator_progress = { state = 'pending', actor = 'coordinator', next = 'Recover completion record' } })
  end
  -- Fake preparation pauses for deterministic draft/report arrival cases.
  module.enqueue(chat, 'Pressure request', chat.acp_connection.session_id)
  wait(function() return vim.uv.fs_stat(vim.env.TASK_BASE .. '/preparing') ~= nil end)
  local case = vim.env.HANDOFF_CASE
  if case == 'draft' then
    chat.ui:unlock_buf()
    api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { 'Typed during preparation' })
    vim.fn.writefile({}, vim.env.TASK_BASE .. '/release-handoff')
  elseif case == 'arrival' then
    local worker = string.rep('a', 32)
    json(origin .. '.workers/' .. worker .. '.json', { repo = vim.env.TASK_REPO, id = worker })
    json(vim.env.TASK_REPO .. '/.codex-tasks/' .. worker .. '.json', { id = worker, branch = 'feat/worker',
      ocp_origin = origin, report = { state = 'completed', reported_at = 'arrived' }, notifications = {
        { id = string.rep('b', 32), state = 'completed', summary = 'Arrived during preparation', reported_at = 'arrived', delivery = 'pending' } } })
    vim.fn.writefile({}, vim.env.TASK_BASE .. '/release-handoff')
  end
  if case == 'success' then
    wait(function() local s = state(); return s ~= vim.NIL and s.phase == 'active' end)
    wait(function() return #prompts() == 7 end) -- four user turns, prepare, takeover, activation
    local s = state()
    assert(s.acknowledgement and s.digest and s.successor ~= origin)
    assert(not handoff.allowed(chat), 'source remains an executor')
    local route = handoff.call({ op = 'route', origin = origin })
    assert(route.origin == s.successor)
    local ps = prompts()
    assert(ps[5].params.sessionId == 'previous' and ps[6].params.sessionId ~= 'previous')
    assert(ps[6].params.sessionId == ps[7].params.sessionId)
    local retired = continuation('continue', { origin = origin })
    assert(#retired.items == 0 and #retired.status == 0, 'retired origin continued work')
    local inherited = continuation('continue', { origin = s.successor })
    assert(#inherited.items == 2 and #inherited.status == 2, vim.inspect(inherited))
    for _, item in ipairs(inherited.status) do
      assert(item.origin == origin and item.actor == 'coordinator' and item.reason)
    end
    assert(inherited.items[1].question == string.rep('1', 32))
    assert(inherited.items[1].scope == 'answer/investigate only' and not inherited.items[1].plan)
  else
    wait(function() local s = state(); return s ~= vim.NIL and s.phase == 'cancelled' end)
    assert(handoff.allowed(chat), 'source did not recover')
    if case == 'draft' then
      wait(function() return not chat.current_request end)
      local content = require('agent_config_input').message(chat)
      assert(content and content.content:find('Typed during preparation', 1, true), 'draft lost')
    end
    for _, request in ipairs(prompts()) do
      local text = vim.json.encode(request.params.prompt)
      assert(not text:find('durably active', 1, true), 'failed transition executed successor')
    end
  end
  assert(chat.acp_connection.session_id == 'previous', 'source identity replaced')
  assert(api.nvim_buf_is_valid(chat.bufnr), 'source removed')
  assert(table.concat(api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n'):find('Previous workspace answer', 1, true), 'source history cleared')
end
