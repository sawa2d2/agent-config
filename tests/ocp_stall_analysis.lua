-- Real watcher/FIFO/session with deterministic fake ACP; no live models/editors.
return function(f)
  local chat, api = f.chat, vim.api
  local case = vim.env.CONTINUATION_CASE
  if case:match('^close') then
    local delegate = require('agent_config_delegate')
    local tab = chat._cockpit.tab
    if case == 'close' then delegate.new() end
    require('agent_config_input').clear(chat)
    local correction = 'Finish this selected orchestration'
    local entry = { prompt = correction, adapter = chat.adapter, session = chat.acp_connection.session_id, state = 'Queued' }
    entry.content = correction .. require('agent_config_continuation').selection(chat, entry, correction)
    table.insert(chat._cockpit.queue, entry)
    require('agent_config_delegate').enqueue(chat, 'Fixture notification', entry.session)
    f.wait(function() return f.prompts() == 2 and not chat.current_request and #chat._cockpit.queue == 0 end)
    local questions = vim.json.decode(table.concat(vim.fn.readfile(f.origin .. '.actions/.questions'), '\n'))
    for _, question in pairs(questions) do
      local result = vim.system({ 'codex-delegate', '--ocp', 'continue-question' }, { text = true, stdin = vim.json.encode({
        origin = f.origin, id = question.id, op = 'update', state = 'done', actor = 'none', reason = 'Fixture verified answer' }) }):wait()
      assert(result.code == 0, result.stderr)
    end
    f.worker.finalized = { commit = string.rep('f', 40) }; f.save_worker()
    f.tick(); f.settle()
    assert(api.nvim_buf_is_valid(chat.bufnr), 'unreviewed finalized report closed')
    f.worker.notifications[1].review = { reported_at = f.worker.report.reported_at }; f.save_worker()
    chat.ui:unlock_buf()
    api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { 'UNSENT DRAFT' })
    f.tick(); f.settle()
    assert(api.nvim_buf_is_valid(chat.bufnr), 'draft closed')
    require('agent_config_input').clear(chat)
    chat.current_request = { fixture = true }
    f.tick(); f.settle()
    assert(api.nvim_buf_is_valid(chat.bufnr), 'active closed')
    chat.current_request = nil
    chat._cockpit.queue = { { state = 'Failed', prompt = 'Unreviewed queued work' } }
    f.tick(); f.settle()
    assert(api.nvim_buf_is_valid(chat.bufnr), 'queued work closed')
    chat._cockpit.queue = {}
    chat._cockpit.continuation_paused = true
    f.tick(); f.settle()
    assert(api.nvim_buf_is_valid(chat.bufnr), 'paused conversation closed')
    chat._cockpit.continuation_paused = nil
    f.tick(); f.settle()
    assert(api.nvim_buf_is_valid(chat.bufnr), 'exhausted work must leave watcher alive')
    assert(api.nvim_tabpage_is_valid(tab), 'watcher tab must remain open')
    local count = f.prompts()
    f.worker.finalized = nil
    f.worker.notifications[1].review = nil
    f.save_worker()
    f.tick()
    f.wait(function() return f.prompts() == count + 1 and not chat.current_request end)
    assert(#api.nvim_list_tabpages() >= 1)
    return
  end
  local continuation = require('agent_config_continuation')
  local correction = 'Default: I meant cleaning obsolete Next entries, not recovery-API implementation. Why did local-ai and network-infra questions get only a merge disclaimer?'
  local entry = { prompt = correction, adapter = chat.adapter, session = chat.acp_connection.session_id, state = 'Queued' }
  entry.content = correction .. '\n<skill>a</skill>' .. continuation.selection(chat, entry, correction)
  table.insert(chat._cockpit.queue, entry)
  -- Let the existing queue timer deliver the selected request.
  require('agent_config_delegate').enqueue(chat, 'Fixture notification', entry.session)
  f.wait(function() return f.prompts() == 2 and not chat.current_request and #chat._cockpit.queue == 0 end)
  chat.ui:unlock_buf()
  api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { 'SECRET UNSENT ME DRAFT' })
  for expected = 3, 6 do
    f.tick()
    f.wait(function() return f.prompts() == expected and not chat.current_request and #chat._cockpit.queue == 0 end)
  end
  local analyses, last = {}, nil
  for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
    local event = vim.json.decode(line)
    if event.method == 'session/prompt' then
      last = vim.json.encode(event.params)
      assert(not last:find('SECRET UNSENT', 1, true), 'draft leaked')
      if last:find('Stalled orchestration analysis', 1, true) then table.insert(analyses, last) end
    end
  end
  assert(#analyses == 1, 'expected one content analysis, not generic repeats or repeated analysis')
  assert(analyses[1]:find(correction, 1, true), 'latest correction omitted')
  assert(analyses[1]:find('Loading the a skill is not merge approval.', 1, true), 'assistant mismatch evidence omitted')
  assert(last:find('Restart by inspecting exact owning task/action evidence', 1, true), 'actual analysis answer not delivered')
  assert(last:find('Recovery foothold', 1, true), 'analysis did not feed continued authorized work')
  assert(table.concat(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false), '\n'):find('SECRET UNSENT', 1, true))
end
