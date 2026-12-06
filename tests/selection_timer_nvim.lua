return function(module, chat, keys, wait_for, messages)
  local scenario = vim.env.ACP_SCENARIO
  local new_timer, system = vim.uv.new_timer, vim.system
  local callback, handle
  local stops, closes, prepares, sends, submits = 0, 0, 0, 0, 0
  local connected, submit = chat.acp_connection.is_connected, chat.submit
  local ready = false
  chat.acp_connection.is_connected = function() return ready end
  chat.submit = function(self, opts)
    submits = submits + 1
    return submit(self, opts)
  end
  vim.system = function(command, opts, done)
    if command[1] == 'agent-task' then
      if command[2] == 'prepare' then prepares = prepares + 1 end
      if command[2] == 'send' then sends = sends + 1 end
    end
    return system(command, opts, done)
  end
  vim.uv.new_timer = function()
    local timer = new_timer()
    return {
      start = function(_, delay, interval, fn)
        if delay ~= 0 then return timer:start(delay, interval, fn) end
        assert(interval == 50)
        assert(not callback, 'Only one selection readiness timer')
        callback, handle = fn, timer
      end,
      is_closing = function() return timer:is_closing() end,
      stop = function()
        if timer == handle then stops = stops + 1 end
        return timer:stop()
      end,
      close = function()
        if timer == handle then closes = closes + 1 end
        return timer:close()
      end,
    }
  end
  vim.env.AGENT_CONFIG_DELEGATE_CONFIRM = '0'
  vim.keymap.set('x', '<Space>ad', module.visual)
  keys('vll<Space>ad')
  vim.uv.new_timer = new_timer
  assert(callback and #chat._cockpit.queue == 1)
  local entry = chat._cockpit.queue[1]
  assert(entry.prompt == '日本語' and entry.state == 'Preparing')
  -- Exercise a pending tick, then queue several ticks before the main loop runs.
  callback()
  vim.wait(20, function() return false end)
  assert(closes == 0 and prepares == 0)
  if scenario == 'selection-timer-ready' then
    ready = true
  elseif scenario == 'selection-timer-cancel' then
    vim.api.nvim_set_current_win(chat.ui.winnr)
    keys('<C-c>')
  end
  for _ = 1, scenario == 'selection-timer-timeout' and 202 or 3 do callback() end
  vim.wait(50, function() return false end)
  -- Also exercise callbacks delayed until after libuv has finished closing.
  for _ = 1, 3 do callback() end
  vim.wait(50, function() return false end)
  assert(stops == 1 and closes == 1, 'Selection timer must stop/close once: ' .. stops .. '/' .. closes)
  if ready then
    wait_for(function() return submits > 0 and not chat.current_request end)
    assert(prepares == 1 and sends == 1 and submits == 1, 'Resolve and submit exactly once')
    assert(#chat._cockpit.queue == 0)
    local events = 0
    for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
      local event = vim.json.decode(line)
      if event.method == 'session/prompt' then events = events + 1 end
    end
    assert(events == 1, 'Exactly one ACP dispatch')
  else
    assert(prepares == 0 and sends == 0 and submits == 0, 'Cancelled/timed-out selections must not resolve')
    if scenario == 'selection-timer-cancel' then
      assert(#chat._cockpit.queue == 0)
    else
      assert(entry.state == 'Failed' and #chat._cockpit.queue == 1)
      local failures = 0
      for _, message in ipairs(messages) do
        if message:find('Section ACP session is not ready', 1, true) then failures = failures + 1 end
      end
      assert(failures == 1, 'Timeout must fail once')
    end
  end
  vim.system, chat.submit, chat.acp_connection.is_connected = system, submit, connected
end
