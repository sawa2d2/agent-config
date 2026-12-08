-- Exercise the real Visual selection, CLI binding lookup and continuation FIFO.
return function(f)
  vim.notify = f.notify
  local api = vim.api
  local module = require('agent_config_delegate')
  local chat, origin = f.chat, f.origin
  local id = string.rep('c', 32)
  local source = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md'
  local plan = api.nvim_win_get_buf(chat._cockpit.editor)
  api.nvim_buf_set_name(plan, source)
  api.nvim_buf_set_lines(plan, 0, -1, false, {
    '# Plan', '```agent-target', 'path: ' .. vim.env.TASK_REPO, '```',
    '- [ ] Continue the assigned task <!-- agent-task:' .. id .. ' -->',
  })
  api.nvim_set_current_win(chat._cockpit.editor)
  vim.cmd('write')
  local binding = vim.env.TASK_REPO .. '/.git/plan-task-' .. vim.fn.sha256('refs/heads/feat/worker') .. '.json'
  f.json(binding, { id = id })
  f.json(vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/' .. id .. '.json', {
    id = id, source = source, done = vim.env.HOME .. '/cockpit-workspace/done.md', repo = vim.env.TASK_REPO,
    branch = 'refs/heads/feat/worker', binding = binding,
    progress = { state = 'running', actor = 'worker', summary = 'Assigned', next = 'Finish assigned changes' },
  })
  f.data.plan_task = id
  f.data.report = { state = 'running', summary = 'Turn has stopped' }
  f.data.notifications = {}
  f.save()
  vim.env.AGENT_CONFIG_DELEGATE_CONFIRM = '0'
  vim.keymap.set('x', '<Space>ad', module.visual)
  local checks, sends = 0, 0
  local system = vim.system
  vim.system = function(args, opts, callback)
    if args[1] == 'agent-task' and args[2] == 'send' then sends = sends + 1 end
    if args[3] == 'continue' then checks = checks + 1 end
    return system(args, opts, callback)
  end
  local function reselect(forwarded)
    local previous = checks
    api.nvim_set_current_win(chat._cockpit.editor)
    api.nvim_win_set_cursor(0, { 5, 0 })
    api.nvim_feedkeys(api.nvim_replace_termcodes('V<Space>ad', true, false, true), 'xt', false)
    f.wait(function() return forwarded and f.prompts() == 1 or not forwarded and checks > previous end)
    f.settle()
  end
  -- An explicit pause remains authoritative even after manual reselection.
  chat._cockpit.continuation_paused = true
  reselect()
  assert(f.prompts() == 0 and #chat._cockpit.queue == 0, 'reselection bypassed pause')
  -- Real human decisions and merge waits must not request a continuation turn.
  chat._cockpit.continuation_paused = false
  local action = origin .. '.actions/' .. string.rep('e', 32) .. '.json'
  for _, category in ipairs({ 'decision', 'merge' }) do
    f.json(action, { id = string.rep('e', 32), origin = origin, status = 'open', worker = f.worker,
      title = 'Existing human wait', category = category, request = 'Choose before continuing' })
    reselect()
    assert(f.prompts() == 0 and #chat._cockpit.queue == 0, 'reselection bypassed ' .. category)
  end
  vim.fn.delete(action)
  -- A busy owning coordinator gets no interrupt or duplicate queued request.
  chat.current_request = { fixture = true }
  reselect()
  assert(f.prompts() == 0 and #chat._cockpit.queue == 0, 'busy coordinator interrupted')
  chat.current_request = nil
  assert(not vim.uv.fs_stat(origin .. '.actions/.questions'), 'owning reselection created a question')
  -- A newly selected subsection conversation must not adopt existing work.
  local selected = assert(module.new())
  f.wait(function() return selected.acp_connection:is_connected() end)
  local route = module.route
  module.route = function() return selected end
  -- A different conversation forwards the original request exactly once to
  -- the verified owner, rather than adopting its continuation or authority.
  reselect(true)
  module.route = route
  assert(#selected._cockpit.queue == 0 and not selected.current_request, 'selection conversation adopted work')
  f.wait(function() return f.prompts() == 1 and not chat.current_request and #chat._cockpit.queue == 0 end)
  assert(sends == 5, 'selection did not use the real send protocol')
  local events = table.concat(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log'), '\n')
  assert(events:find('Continue the assigned task', 1, true), 'original request was not forwarded')
  assert(events:find(id, 1, true), 'explicit plan selection lost')
  local questions = vim.json.decode(table.concat(vim.fn.readfile(origin .. '.actions/.questions'), '\n'))
  local key, question = next(questions)
  assert(key and not next(questions, key) and question.scope == 'answer/investigate only', 'forwarded question scope changed')
  assert(question.text:find('Continue the assigned task', 1, true), 'forwarded question text lost')
  local stored = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_REPO .. '/.codex-tasks/' .. f.worker .. '.json'), '\n'))
  assert(stored.ocp_origin == origin and stored.plan_task == id, 'worker association changed')
  vim.system = system
end
