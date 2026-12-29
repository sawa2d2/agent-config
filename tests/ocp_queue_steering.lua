return function(module, chat, wait, messages)
  local api, case = vim.api, vim.env.ACP_SCENARIO
  local function events(method)
    local result = {}
    for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
      local event = vim.json.decode(line)
      if event.method == method then result[#result + 1] = event end
    end
    return result
  end
  local function input(text, send)
    api.nvim_set_current_win(chat.ui.winnr)
    api.nvim_win_set_cursor(0, { api.nvim_buf_line_count(chat.bufnr), 0 })
    api.nvim_feedkeys(api.nvim_replace_termcodes('i' .. text .. '<Esc>', true, false, true), 'xt', false)
    if send then chat:submit(type(send) == 'table' and send or nil) end
  end
  assert(vim.fn.exists(':CockpitQueueSendNow') == 2)
  local selected = { string.rep('a', 32) }
  if case == 'steering-injected' then
    chat._cockpit.plan_scope = { session = chat.acp_connection.session_id, targets = selected }
  end
  local function lease_targets()
    local path = chat._cockpit.execution.origin .. '.actions/.execution'
    return vim.json.decode(table.concat(vim.fn.readfile(path), '\n')).plan_targets
  end
  -- A normally queued prompt must retain ownership even with steering behind it.
  api.nvim_exec_autocmds('User', { pattern = 'CodeCompanionChatStopped', data = { bufnr = chat.bufnr } })
  module.enqueue(chat, 'Initial request', chat.acp_connection.session_id)
  wait(function() return chat.current_request and #events('session/prompt') == 1 end)
  assert(chat._cockpit.session_attention, 'A system prompt must retain attention')
  if case == 'steering-injected' then
    assert(lease_targets() == vim.NIL, 'System request must not inherit human plan scope')
  end
  local owner, prompt = chat.current_request, chat.acp_connection._active_prompt
  local first = chat._cockpit.queue[1]
  assert(first.state == 'Sending')
  input('First queued user 日本語', true)
  input('Second queued user', true)
  local entry, second = chat._cockpit.queue[2], chat._cockpit.queue[3]
  assert(entry.user_message and second.user_message)
  input('Keep this draft')
  local draft = api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)
  api.nvim_win_set_cursor(0, { chat.header_line + #draft, 3 })
  local function unchanged()
    assert(api.nvim_get_current_win() == chat.ui.winnr)
    assert(vim.deep_equal(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false), draft))
    assert(vim.deep_equal(api.nvim_win_get_cursor(0), { chat.header_line + #draft, 3 }))
  end
  if case == 'steering-barriers' then
    local original = entry.prompt
    for _, command in ipairs({ 'A "/repo"', 'P', 'D "/repo"' }) do
      entry.prompt = command
      vim.cmd('CockpitQueueSendNow')
      assert(#events('_session/steering') == 0)
    end
    entry.prompt = original
    for _, field in ipairs({ 'user_message', 'state', 'session' }) do
      local old = entry[field]
      entry[field] = ({ user_message = false, state = 'Failed', session = 'changed' })[field]
      vim.cmd('CockpitQueueSendNow')
      assert(#events('_session/steering') == 0)
      entry[field] = old
    end
    api.nvim_exec_autocmds('User', { pattern = 'CodeCompanionToolApprovalRequested', data = { bufnr = chat.bufnr } })
    vim.cmd('CockpitQueueSendNow')
    assert(#events('_session/steering') == 0)
    api.nvim_exec_autocmds('User', { pattern = 'CodeCompanionToolApprovalFinished', data = { bufnr = chat.bufnr } })
    local handoff = require('agent_config_handoff')
    local allowed = handoff.allowed
    handoff.allowed = function() return false end
    vim.cmd('CockpitQueueSendNow')
    handoff.allowed = allowed
    assert(#events('_session/steering') == 0)
    local claim_calls = 0
    entry.claim = function() claim_calls = claim_calls + 1 end
    vim.cmd('CockpitQueueSendNow')
    assert(claim_calls == 0 and #events('_session/steering') == 0)
    entry.claim = nil
    -- The command acts on the current tab, never the last active chat.
    vim.cmd('tabnew')
    vim.cmd('CockpitQueueSendNow')
    vim.cmd('tabclose')
    assert(#events('_session/steering') == 0)
    unchanged()
    input('Control reply', { cockpit_control = true })
    assert(chat._cockpit.queue[4].user_message == false, 'Structured action replies are not ordinary Me input')
    return
  end
  if case == 'steering-timeout' then
    local defer = vim.defer_fn
    vim.defer_fn = function(fn, ms) return defer(fn, ms == 30000 and 50 or ms) end
  end
  vim.cmd('CockpitQueueSendNow')
  vim.cmd('CockpitQueueSendNow') -- Repeated command before the RPC reply cannot duplicate.
  if case == 'steering-unsupported' or case == 'steering-old-version' then
    assert(entry.state == 'Queued' and #chat._cockpit.queue == 3)
    assert(#events('_session/steering') == 0)
    assert(messages[#messages]:find('message retained', 1, true))
    unchanged()
    return
  end
  wait(function() return entry.state ~= 'Steering' end)
  local steers = events('_session/steering')
  assert(#steers == 1)
  assert(steers[1].params.prompt[1].text == entry.content)
  if case == 'steering-injected' then
    assert(not chat._cockpit.session_attention, 'A successfully injected user prompt clears attention')
    assert(vim.deep_equal(lease_targets(), selected), 'Injected Me lost the selected plan target')
  end
  if case == 'steering-idle' then
    wait(function() return #chat._cockpit.queue == 0 end)
    local prompts = events('session/prompt')
    assert(#prompts == 3)
    assert(prompts[2].params.prompt[1].text:find('First queued user 日本語', 1, true))
    assert(prompts[3].params.prompt[1].text:find('Second queued user', 1, true))
  elseif case == 'steering-completion' then
    wait(function() return #chat._cockpit.queue == 0 end)
    local prompts = events('session/prompt')
    assert(#prompts == 2, 'Injected entry must not be sent again after completion raced')
    for _, part in ipairs(prompts[2].params.prompt) do
      assert(not (part.text or ''):find('First queued user', 1, true), 'Sent history must not replay injected input')
    end
    assert(prompts[2].params.prompt[1].text:find('Second queued user', 1, true))
  elseif case == 'steering-error' or case == 'steering-unexpected' or case == 'steering-timeout' then
    if case == 'steering-timeout' then vim.wait(300, function() return false end, 10) end
    assert(entry.state == 'Failed' and first.state == 'Sending')
    assert(chat.current_request == owner and chat.acp_connection._active_prompt == prompt,
      'Steering RPC errors must not complete the active request')
    vim.cmd('CockpitQueueSendNow')
    assert(#events('_session/steering') == 1)
  else
    assert(entry.state == 'Injected' and #chat._cockpit.queue == 2)
    assert(chat._cockpit.queue[1] == first and chat._cockpit.queue[2] == second)
    assert(first.state == 'Sending' and chat.current_request == owner)
    assert(chat.acp_connection._active_prompt == prompt)
    unchanged()
    -- A whitespace-only Me draft uses the existing Ctrl+S mapping, not
    -- a new key or a direct call to the command.
    api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { '   ' })
    api.nvim_win_set_cursor(0, { chat.header_line + 1, 0 })
    api.nvim_feedkeys(api.nvim_replace_termcodes('<C-s>', true, false, true), 'xt', false)
    wait(function() return second.state == 'Injected' end)
    assert(#events('_session/steering') == 2)
    assert(events('_session/steering')[2].params.prompt[1].text == second.content)
    -- With no pending user message, a blank submit must do nothing.
    require('agent_config_input').clear(chat)
    api.nvim_feedkeys(api.nvim_replace_termcodes('<C-s>', true, false, true), 'xt', false)
    assert(#events('_session/steering') == 2 and #events('session/prompt') == 1)
    assert(chat.current_request == owner and #chat._cockpit.queue == 1)
    api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, draft)
    api.nvim_win_set_cursor(0, { chat.header_line + #draft, 3 })
  end
  unchanged()
end
