return function(module, chat, original, keys, wait_for, messages)
  local scenario = vim.env.ACP_SCENARIO
  local normal = scenario == 'clear-delegate-normal'
  local single_confirmation = vim.env.TASK_CLEAR_REVIEW == '1'
  local normal_review = vim.env.TASK_NORMAL_REVIEW == '1'
  local normal_cancel = normal and vim.env.TASK_NORMAL_CANCEL == '1'
  local source = vim.api.nvim_buf_get_lines(original, 0, -1, false)
  original = vim.fn.bufnr(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md')
  vim.api.nvim_win_set_buf(0, original)
  vim.api.nvim_buf_set_lines(original, 0, -1, false, source)
  vim.api.nvim_buf_set_lines(original, 5, -1, false, { '- selected 日本語', '  child details' })
  if single_confirmation then
    vim.api.nvim_buf_set_lines(original, 7, -1, false, { '- second TODO' })
  end
  if scenario == 'clear-delegate-cancel' or normal then
    -- A section selection would register an ocp marker if routing ran early.
    vim.api.nvim_buf_set_lines(original, 0, 1, false, { '## Target' })
  end
  vim.cmd('write!')
  vim.api.nvim_win_set_cursor(0, { 6, 0 })
  local before = vim.api.nvim_buf_get_lines(original, 0, -1, false)
  local history, queue = vim.deepcopy(chat.messages), vim.deepcopy(chat._cockpit.queue)
  local original_label = chat._cockpit.label
  local route, stage, activate, system = module.route, module.stage, module.activate, vim.system
  local routed, prepared, sent, cleared = 0, 0, 0, false
  local successor, pending_poll
  local notices = require('agent_config_worker_notifications')
  local origin = notices.origin(chat)
  module.route = function(...)
    routed = routed + 1
    return route(...)
  end
  module.stage = function(target)
    assert(target == chat)
    successor = stage(target)
    return successor
  end
  module.activate = function(old, fresh)
    assert(old == chat and fresh == successor)
    local connection = fresh.acp_connection
    assert(connection:is_connected() and connection.session_id == 'fresh')
    if fresh.adapter.name == 'codex' then
      assert(connection:get_models().currentModelId == 'gpt-6.2-sol')
      assert(connection:_find_config_option('thought_level').currentValue == 'medium')
    end
    assert(not table.concat(vim.api.nvim_buf_get_lines(fresh.bufnr, 0, -1, false), '\n'):find('Previous workspace', 1, true))
    assert(vim.deep_equal(chat.messages, history) and chat.acp_connection.session_id == 'previous')
    activate(old, fresh)
    cleared = true
  end
  vim.system = function(command, opts, done)
    if command[1] == 'agent-task' and (command[2] == 'prepare' or command[2] == 'send') then
      assert((normal and not cleared and not successor and chat.acp_connection.session_id == 'previous') or
        (cleared and successor.acp_connection.session_id == 'fresh' and not successor.current_request),
        'Delegation must follow confirmed fresh ACP session and Planner configuration')
      if command[2] == 'prepare' then prepared = prepared + 1 else sent = sent + 1 end
      local payload = vim.json.decode(opts.stdin)
      if command[2] == 'send' then
        assert(payload.adapter == (successor or chat).adapter.name, 'Send the actual destination adapter')
      end
      local request = payload.request
      assert(vim.deep_equal(request.lines, before), 'Keep the original source snapshot')
      assert(vim.deep_equal(request.start, { 5, 0 }) and
        vim.deep_equal(request['end'], single_confirmation and { 7, 13 } or { 6, 15 }))
    elseif scenario == 'clear-delegate-success' and command[1] == 'codex-delegate' and
        command[2] == '--ocp' and command[3] == 'poll' and vim.json.decode(opts.stdin).origin == origin then
      -- Complete an old-origin poll only after the fresh session is activated.
      local callback = done
      done = function(result) pending_poll = function() callback(result) end end
    end
    return system(command, opts, done)
  end
  local worker = string.rep('a', 32)
  local record_path = vim.env.TASK_REPO .. '/.codex-tasks/' .. worker .. '.json'
  local function json(path, value)
    vim.fn.mkdir(vim.fn.fnamemodify(path, ':h'), 'p')
    vim.fn.writefile({ vim.json.encode(value) }, path)
  end
  if scenario == 'clear-delegate-success' then
    chat._cockpit.sending = true
    local branch = system({ 'git', '-C', vim.env.TASK_REPO, 'symbolic-ref', '--short', 'HEAD' }, { text = true }):wait()
    assert(branch.code == 0, branch.stderr)
    json(record_path, { id = worker, branch = vim.trim(branch.stdout), worktree = vim.env.TASK_REPO, ocp_origin = origin })
    json(origin .. '.workers/' .. worker .. '.json', { id = worker, repo = vim.env.TASK_REPO })
    local result = system({ 'codex-delegate', '--report', worker, 'completed',
      '--summary', 'Old origin report after clear', '--checks', 'fixture checks' }, { text = true, cwd = vim.env.TASK_REPO }):wait()
    assert(result.code == 0, result.stderr)
    wait_for(function() return pending_poll ~= nil end)
  end
  vim.env.AGENT_CONFIG_DELEGATE_CONFIRM = (single_confirmation or normal_review) and '1' or '0'
  local function confirm(key)
    local windows = vim.api.nvim_list_wins()
    local getcharstr, echo = vim.fn.getcharstr, vim.api.nvim_echo
    local prompted, reads = false, 0
    vim.api.nvim_echo = function(chunks, history, opts)
      if chunks[1] and chunks[1][1] == (normal and 'Delegate to current Planner? [Y/n]' or 'Clear context and delegate? [Y/n]') then
        prompted = true
        assert(#chunks == 1 and not chunks[1][1]:find('\n', 1, true))
      end
      return echo(chunks, history, opts)
    end
    vim.fn.getcharstr = function()
      reads = reads + 1
      assert(prompted, 'Show the command-line confirmation before reading a key')
      assert(vim.deep_equal(vim.api.nvim_list_wins(), windows), 'Confirmation must not create a split')
      assert(vim.api.nvim_get_current_buf() == original)
      assert(routed == 0 and prepared == 0 and sent == 0 and not cleared and not successor)
      assert(chat.acp_connection.session_id == 'previous' and not chat.current_request)
      if key == '<C-c>' then error('Vim:Interrupt') end
      return vim.api.nvim_replace_termcodes(key, true, false, true)
    end
    keys(normal and 'Vj<Space>aD' or (single_confirmation and 'V2j<Space>ad' or 'Vj<Space>ad'))
    vim.fn.getcharstr, vim.api.nvim_echo = getcharstr, echo
    assert(vim.deep_equal(vim.api.nvim_list_wins(), windows), 'Confirmation must not create a split')
    assert(prompted and reads == 1, 'Read exactly one key from command-line confirmation')
  end
  if normal and not normal_cancel then
    vim.api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { 'Unsent Planner draft' })
    chat._cockpit.sending = true
    local existing = { state = 'Preparing', prompt = 'Earlier pending entry' }
    table.insert(chat._cockpit.queue, existing)
    confirm('<CR>')
    wait_for(function() return sent == 1 and #chat._cockpit.queue == 2 and chat._cockpit.queue[2].state == 'Queued' end)
    assert(chat._cockpit.queue[1] == existing, 'Keep the existing FIFO head')
    assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0, 'Do not bypass earlier queued work')
    table.remove(chat._cockpit.queue, 1)
    chat._cockpit.sending = false
    wait_for(function() return sent == 1 and vim.fn.filereadable(vim.env.TASK_LOG) == 1 and not chat.current_request end)
    assert(routed == 0 and prepared == 1 and not cleared and not successor)
    assert(chat.acp_connection.session_id == 'previous')
    assert(vim.api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)[1] == 'Unsent Planner draft')
    local saved = vim.fn.readfile(vim.api.nvim_buf_get_name(original))
    assert(saved[6]:match('agent%-task:([%da-f]+)'), 'Persist the explicit selected task ID')
    assert(not table.concat(saved, '\n'):find('ocp:', 1, true), 'Do not register the other section')
    local logged = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
    assert(logged:find('- selected 日本語\n  child details', 1, true), logged)
    assert(not logged:find('Unsent Planner draft', 1, true), 'Never send the draft')
    local command = chat.adapter.name == 'bob' and 'bob-delegate' or 'codex-delegate'
    assert(logged:find('use `' .. command .. '`', 1, true), 'Deliver guidance for the actual Planner')
    if chat.adapter.name == 'bob' then
      assert(not logged:find('--plan-task', 1, true), 'Bob does not accept Codex launch flags')
      local id = assert(saved[6]:match('agent%-task:([%da-f]+)'))
      assert(logged:find('agent-task bind ' .. id, 1, true), 'Bind the selected task in the Bob branch')
    end
  elseif scenario == 'clear-delegate-cancel' or normal_cancel then
    for _, key in ipairs({ 'n', '<Esc>', '<C-c>', 'q', 'Y' }) do
      vim.api.nvim_set_current_win(chat._cockpit.editor)
      vim.api.nvim_win_set_cursor(0, { 6, 0 })
      confirm(key)
      assert(vim.deep_equal(vim.api.nvim_buf_get_lines(original, 0, -1, false), before))
      assert(vim.deep_equal(vim.fn.readfile(vim.api.nvim_buf_get_name(original)), before), 'Cancel must not register section markers')
      assert(vim.deep_equal(chat.messages, history) and vim.deep_equal(chat._cockpit.queue, queue))
      assert(chat.acp_connection.session_id == 'previous' and not chat.current_request)
      assert(routed == 0 and prepared == 0 and sent == 0 and not cleared and not successor)
      assert(vim.fn.glob(vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/*.json') == '')
    end
  else
    confirm(vim.env.TASK_CLEAR_CONFIRM or 'y')
    if scenario == 'clear-delegate-failure' then
      wait_for(function() return table.concat(messages, '\n'):find('Context clear failed', 1, true) end)
      vim.cmd('CockpitQueue')
      local diagnostic = table.concat(vim.api.nvim_buf_get_lines(0, 0, -1, false), '\n')
      assert(diagnostic:find('session/new (-32603): reset failed', 1, true), diagnostic)
      assert(not diagnostic:find('PRIVATE_RPC_DATA', 1, true), 'Never expose raw ACP error data')
      assert(not diagnostic:find('UNRELATED_RPC_ERROR', 1, true), 'Correlate the diagnostic with the establishment request')
      vim.cmd('close')
      vim.wait(250) -- Allow later queue ticks to expose an unintended automatic resend.
      assert(chat.acp_connection.session_id == 'previous' and chat._cockpit.label == original_label)
      assert(vim.deep_equal(chat.messages, history))
      assert(#chat._cockpit.queue == #queue + 1)
      for index, entry in ipairs(queue) do assert(vim.deep_equal(chat._cockpit.queue[index], entry)) end
      assert(chat._cockpit.queue[#queue + 1].state == 'Failed')
      assert(vim.deep_equal(vim.api.nvim_buf_get_lines(original, 0, -1, false), before))
      assert(prepared == 0 and sent == 0 and not cleared)
      assert(vim.fn.glob(vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/*.json') == '')
    else
      wait_for(function() return sent == 1 and vim.fn.filereadable(vim.env.TASK_LOG) == 1 and not successor.current_request end)
      assert(cleared and routed == 1 and prepared == 1 and sent == 1)
      assert(successor._cockpit.label == original_label)
      assert(chat._cockpit.label == (original_label or 'Source') .. ' (' .. chat._cockpit.number .. ')')
      local logged = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
      assert(logged:find('- selected 日本語\n  child details', 1, true), logged)
      assert(not logged:find('Previous workspace', 1, true), 'Old context must not reach the fresh session')
      local saved = vim.fn.readfile(vim.api.nvim_buf_get_name(original))
      assert(saved[6]:find('agent-task:', 1, true) and saved[7] == before[7], 'Retain selected task identity and details')
      if single_confirmation then
        local first_id = saved[6]:match('agent%-task:([%da-f]+)')
        local second_id = saved[8]:match('agent%-task:([%da-f]+)')
        assert(first_id and second_id and first_id ~= second_id, 'Save distinct IDs for both new top-level TODOs')
        for _, id in ipairs({ first_id, second_id }) do
          assert(vim.fn.filereadable(vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/' .. id .. '.json') == 1)
        end
        assert(logged:find('- selected 日本語\n  child details\n- second TODO', 1, true), 'Send the selection as one payload')
        for _, buffer in ipairs(vim.api.nvim_list_bufs()) do
          if vim.api.nvim_buf_is_loaded(buffer) then
            assert(not (vim.api.nvim_buf_get_lines(buffer, 0, 1, false)[1] or ''):find('Send to cockpit?', 1, true),
              'Clear confirmation must bypass the optional send preview')
          end
        end
      end
      assert(#successor._cockpit.queue == 0)
      local association = vim.fn.stdpath('state') .. '/agent-config/cockpit/defaults/' ..
        vim.fn.sha256(chat.adapter.name) .. '/' .. vim.fn.sha256(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE) .. '.json'
      assert(vim.json.decode(table.concat(vim.fn.readfile(association), '\n')).sessionId == 'fresh')
      assert(module.focus_origin({ workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE,
        adapter = chat.adapter.name, session = 'previous' }) == chat, 'Retain exact live owner')
      local release = pending_poll
      -- Subsequent polls proceed normally; only the in-flight old poll was held.
      vim.system = system
      release()
      chat._cockpit.sending = false
      wait_for(function()
        local record = vim.json.decode(table.concat(vim.fn.readfile(record_path), '\n'))
        return record.notifications[1].delivery == 'delivered'
      end)
      assert(chat.acp_connection.session_id == 'previous' and notices.origin(chat) == origin)
      assert(vim.json.decode(table.concat(vim.fn.readfile(record_path), '\n')).ocp_origin == origin)
      local retained_route = require('agent_config_handoff').call({ op = 'route', origin = origin })
      assert(retained_route.origin == origin and retained_route.identity.session == 'previous', 'Do not transfer Worker ownership')
      assert(not table.concat(messages, '\n'):find('Worker notifications stopped', 1, true))
      assert(not table.concat(vim.api.nvim_buf_get_lines(successor.bufnr, 0, -1, false), '\n'):find('Old origin report after clear', 1, true))
      assert(successor.acp_connection._agent_config_last_session == 'fresh')
      successor.acp_connection:disconnect()
      wait_for(function() return not successor.acp_connection:is_connected() end)
      assert(require('agent_config_cockpit').recover(successor))
      assert(successor.acp_connection:is_connected() and successor.acp_connection.session_id == 'fresh')
    end
  end
  assert(vim.fn.getreg('"') == 'register stays' and vim.fn.getreg('a') == 'named register stays')
end
