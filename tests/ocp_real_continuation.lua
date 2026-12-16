-- Actual isolated model, existing cockpit, production 30-second watcher.
return function(chat)
  local origin = require('agent_config_worker_notifications').origin(chat)
  local server = vim.fn.serverstart(vim.env.TASK_BASE .. '/real-plan.sock')
  local source = vim.env.TASK_BASE .. '/research-plan.md'
  local plan = vim.api.nvim_win_get_buf(chat._cockpit.editor)
  vim.api.nvim_buf_set_name(plan, source)
  local ids = { string.rep('1', 32), string.rep('2', 32) }
  local lines, paths = {}, {}
  for i, name in ipairs({ 'alpha', 'beta' }) do
    table.insert(lines, '- Read ' .. name .. ' from facts.txt <!-- agent-task:' .. ids[i] .. ' -->')
    paths[i] = vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/' .. ids[i] .. '.json'
    vim.fn.mkdir(vim.fn.fnamemodify(paths[i], ':h'), 'p')
    local record = { id = ids[i], source = source, server = server,
      continuation_origin = origin, progress = { state = 'pending', actor = 'coordinator', authorized = true,
        scope = 'execute', summary = 'Read-only research: ' .. name,
        next = 'Read facts.txt for ' .. name .. '; answer exactly ' .. name .. '=VALUE and record answer-outcome. Handle only one TODO per turn.' },
    }
    -- Reconciliation is offered once per unchanged revision. Make that the
    -- first task so the one-task-per-turn instruction handles it on delivery.
    if i == 1 then
      record.progress_history = { { at = 'fixture-authorized-before-corruption', progress = vim.deepcopy(record.progress) } }
      record.progress.state = 'schema-invalid'
    end
    vim.fn.writefile({ vim.json.encode(record) }, paths[i])
  end
  vim.api.nvim_buf_set_lines(plan, 0, -1, false, lines)
  vim.fn.writefile(lines, source)
  -- Start this disposable unattended run with an empty composer. CodeCompanion
  -- may prefill the new session with a context reference to the fixture AGENTS.md.
  require('agent_config_input').clear(chat)
  local turns = 0
  chat:add_callback('on_submitted', function() turns = turns + 1 end)
  for _, value in ipairs({ '', '0' }) do
    vim.env.AGENT_CONFIG_AUTO_CONTINUE = value ~= '' and value or nil
    vim.wait(31000, function() return turns > 0 end, 100)
    assert(turns == 0, 'Unexpected automatic turns with opt-in ' .. value .. ': ' .. turns)
  end
  vim.env.AGENT_CONFIG_AUTO_CONTINUE = '1'
  local function read(path) return vim.json.decode(table.concat(vim.fn.readfile(path), '\n')) end
  assert(vim.wait(330000, function()
    return read(paths[1]).answer_outcome and read(paths[2]).answer_outcome and not chat.current_request
  end, 100), 'Real model did not answer both TODOs: ' .. vim.inspect(chat._cockpit.continuation))
  local count, answers = turns, {}
  for _, path in ipairs(paths) do
    local record = read(path)
    assert(record.progress.state ~= 'schema-invalid', 'Inconsistent progress was not reconciled')
    assert(not record.completed and not record.merged and not record.binding, 'Research was finalized')
    table.insert(answers, record.answer_outcome.answer)
  end
  local old, uncertain, add_uncertain = dofile(vim.env.TASK_ROOT .. '/tests/ocp_superseded_launch.lua')({
    origin = origin, json = function(path, value)
      vim.fn.mkdir(vim.fn.fnamemodify(path, ':h'), 'p')
      vim.fn.writefile({ vim.json.encode(value) }, path)
    end,
  })
  vim.wait(65000, function() return false end, 100)
  assert(turns == count, 'Answered research retriggered')
  add_uncertain()
  assert(vim.wait(40000, function()
    local state = chat._cockpit.continuation or {}
    local statuses = {}
    for _, item in ipairs(state.details or {}) do
      if item.worker then statuses[item.worker] = item.state end
    end
    return statuses[old] == 'done' and statuses[uncertain] == 'reconciliation' and turns > count
  end, 100), 'Uncertain worker did not trigger actual cockpit reconciliation')
  assert(#vim.fn.readfile(source) == 2, 'Research archived or wrote plan')
  vim.fn.writefile({ vim.json.encode({ turns = count, answers = answers }) }, vim.env.TASK_BASE .. '/real-continuation-result')
end
