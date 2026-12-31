vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
local messages = {}
local notify = vim.notify
vim.notify = function(s, ...)
  table.insert(messages, s)
  if vim.env.NOTIFICATION_CASE == 'recovery' then notify(s, ...) end
end
vim.cmd('runtime plugin/agent-acp.lua')
local run_continuation
if vim.env.NOTIFICATION_CASE == 'continuation' then
  run_continuation = dofile(vim.env.TASK_ROOT .. '/tests/ocp_continuation.lua')
end
local module = require('agent_config_delegate')
local notices = require('agent_config_worker_notifications')
local function wait(test)
  assert(vim.wait(vim.env.NOTIFICATION_CASE:find('real', 1, true) and 90000 or 8000, test, 10), table.concat(messages, '\n'))
end
local function json(path, value)
  vim.fn.mkdir(vim.fn.fnamemodify(path, ':h'), 'p')
  vim.fn.writefile({ vim.json.encode(value) }, path)
end
local function command(args)
  local result = vim.system(args, { text = true, cwd = vim.env.TASK_REPO }):wait()
  assert(result.code == 0, result.stderr)
  return result.stdout
end
if vim.env.NOTIFICATION_CASE == 'recovery' then
  -- Seed two real restored ACP conversations with independent worker ledgers.
  json(vim.env.TASK_BASE .. '/section-sessions', { 'restored-second' })
  for index, session in ipairs({ 'previous', 'restored-second' }) do
    local origin = notices.origin({ adapter = { name = 'bob' }, acp_connection = {
      session_id = session, _agent_config_workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE,
    } })
    for number = 1, 12 do
      local suffix = string.format('%032x', index * 100 + number)
      local branch = 'feat/recovery-' .. suffix
      local worker = 'git:' .. vim.fn.sha256(vim.env.TASK_REPO .. ':' .. branch)
      local path = vim.env.TASK_REPO .. '/.codex-tasks/' .. worker .. '.json'
      command({ 'git', 'switch', '-qc', branch })
      json(path, { id = worker, branch = branch, worktree = vim.env.TASK_REPO, ocp_origin = origin })
      json(origin .. '.workers/' .. worker .. '.json', { id = worker, repo = vim.env.TASK_REPO })
      command({ 'codex-delegate', '--report', branch, number == 1 and 'running' or 'completed',
        '--summary', 'Recovery worker ' .. worker .. '\nDetailed report', '--checks', 'fixture checks' })
      local record = vim.json.decode(table.concat(vim.fn.readfile(path), '\n'))
      if number == 2 or number == 3 then
        record.notifications[1].delivery = number == 2 and 'sending' or 'failed'
      elseif number > 4 then
        record.finalized = { kind = 'git-squash', commit = string.rep('d', 40) }
      end
      json(path, record)
    end
  end
end
local recovery_origin = vim.env.NOTIFICATION_CASE == 'recovery' and {
  workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, adapter = 'bob', session = 'previous',
} or nil
local chat = assert(module.open(vim.env.NOTIFICATION_CASE:find('real', 1, true) ~= nil, nil, recovery_origin))
if vim.env.NOTIFICATION_CASE == 'recovery' then chat._cockpit.sending = true end
wait(function() return chat.acp_connection:is_connected() end)
local origin = notices.origin(chat)
if vim.env.HANDOFF_RESTART then
  local source = vim.fn.readfile(vim.env.TASK_BASE .. '/origin-path')[1]
  local route = require('agent_config_handoff').call({ op = 'route', origin = source })
  assert(origin == route.origin and chat.acp_connection.session_id ~= 'previous', 'restart ignored durable successor')
  vim.cmd('qa!'); return
end
vim.fn.writefile({ origin }, vim.env.TASK_BASE .. '/origin-path')
local id = vim.env.TASK_WORKER
local scenario = vim.env.NOTIFICATION_CASE
if scenario == 'real-gbatch' then
  local batch = vim.env.GBATCH_WORKTREE
  local turns = 0
  chat:add_callback('on_submitted', function() turns = turns + 1 end)
  local request = table.concat(vim.fn.readfile(vim.env.TASK_BASE .. '/watch-request'), '\n') ..
    '\nStart the watcher now with codex-delegate --ocp gbatch-watch and this JSON on stdin: ' ..
    vim.json.encode({ origin = origin, worktree = batch }) ..
    '. Run the command in the foreground in a persistent execution session. End this first turn after launch, even if it exits immediately. Handle the conflict on automatic notification.'
  chat:add_message({ role = 'user', content = request })
  chat:add_buf_message({ role = 'user', content = request })
  chat:submit({ auto_submit = true })
  assert(vim.wait(290000, function()
    local records = vim.fn.glob(origin .. '.actions/.gbatch-*', false, true)
    if #records ~= 2 then return false end
    for _, path in ipairs(records) do
      local watch = vim.json.decode(table.concat(vim.fn.readfile(path), '\n'))
      if watch.delivery == 'watching' and
          vim.fn.isdirectory(vim.fn.fnamemodify(watch.log, ':h') .. '/gbatch-watch.lock') == 1 and
          not chat.current_request then return true end
    end
  end, 150), vim.inspect(chat._cockpit.continuation) .. '\n' .. table.concat(vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n'))
  assert(turns == 2, 'Expected initial launch and one automatic delivery, got ' .. turns)
  local published = vim.trim(command({ 'git', 'rev-parse', 'batch/test' }))
  local before = command({ 'git', 'rev-parse', 'main', 'change', 'later' })
  -- Simulate a new commit by the independent source producer after recovery.
  command({ 'git', 'commit', '--allow-empty', '-qm', 'update after recovery' })
  local update = vim.trim(command({ 'git', 'rev-parse', 'later' }))
  assert(vim.wait(18000, function()
    return vim.trim(command({ 'git', 'rev-parse', 'batch/test^2' })) == update
  end, 300), 'Restarted watcher did not merge a subsequent source update')
  vim.fn.writefile({ published, vim.trim(before):gsub('\n', ' '), update }, vim.env.TASK_BASE .. '/watch-result')
  vim.cmd('qa!'); return
end
if scenario == 'real-continuation' then dofile(vim.env.TASK_ROOT .. '/tests/ocp_real_continuation.lua')(chat); vim.cmd('qa!'); return end
if scenario == 'real-integration' then dofile(vim.env.TASK_ROOT .. '/tests/ocp_real_integration.lua')(chat); vim.cmd('qa!'); return end
if run_continuation then run_continuation(chat, notify); vim.cmd('qa!'); return end
if vim.env.HANDOFF_CASE then dofile(vim.env.TASK_ROOT .. '/tests/ocp_handoff.lua')(chat, messages); vim.cmd('qa!'); return end
if scenario == 'recovery' then
  vim.cmd('tabnew')
  local other = assert(module.open(false, nil, { adapter = 'bob', session = 'restored-second',
    workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE }))
  other._cockpit.sending = true -- Leave pending deliveries inspectable without submitting.
  wait(function() return #chat._cockpit.queue == 3 and #other._cockpit.queue == 3 end)
  vim.wait(3500, function() return false end, 10) -- A second poll must not duplicate entries or notices.
  for _, target in ipairs({ chat, other }) do
    assert(target.acp_connection._agent_config_restored)
    assert(target._cockpit.recovered_workers == 4, 'Count only non-finalized workers')
    assert(#target._cockpit.queue == 3)
    local states = {}
    for _, entry in ipairs(target._cockpit.queue) do
      states[entry.state] = (states[entry.state] or 0) + 1
      if entry.state == 'Failed' then
        assert(entry.error:find('inspect conversation', 1, true))
        assert(entry.claim and entry.complete and not entry.fail)
      end
    end
    assert(states.Failed == 2 and states.Queued == 1)
    vim.api.nvim_set_current_tabpage(target._cockpit.tab)
    module.queue()
    local text = table.concat(vim.api.nvim_buf_get_lines(0, 0, -1, false), '\n')
    assert(text:find('Recovered workers: 4', 1, true), text)
    assert(text:find('notification sending', 1, true) and text:find('notification failed', 1, true), text)
    assert(text:find('Detailed report', 1, true), text)
    vim.cmd('close')
  end
  assert(not module.tabline():find('Recovered', 1, true))
  assert(not table.concat(messages, '\n'):find('agent-task:', 1, true), table.concat(messages, '\n'))
  assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0, 'Recovery must not replay uncertain deliveries')
elseif scenario == 'real' then
  json(vim.env.TASK_REPO .. '/.codex-tasks/' .. id .. '.json', {
    id = id, branch = 'feat/worker', worktree = vim.env.TASK_REPO, ocp_origin = origin,
  })
  json(origin .. '.workers/' .. id .. '.json', { id = id, repo = vim.env.TASK_REPO })
  command({ 'codex-delegate', '--report', 'feat/worker', 'completed', '--summary', 'Disposable verification worker completed; inspect report and Git evidence', '--checks', 'git show --format=%s --no-patch HEAD: fixture' })
  wait(function()
    local record = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_REPO .. '/.codex-tasks/' .. id .. '.json'), '\n'))
    return record.notifications[1].delivery == 'delivered'
  end)
  local text = table.concat(vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n')
  assert(text:find('NEXT_ACTION_EVIDENCE', 1, true), text)
  vim.fn.writefile({ text }, vim.env.TASK_BASE .. '/real-response')
elseif scenario == 'active-exit' then
  json(vim.env.TASK_REPO .. '/.codex-tasks/' .. id .. '.json', {
    id = id, branch = 'feat/worker', worktree = vim.env.TASK_REPO, ocp_origin = origin,
  })
  json(origin .. '.workers/' .. id .. '.json', { id = id, repo = vim.env.TASK_REPO })
  command({ 'codex-delegate', '--report', 'feat/worker', 'running', '--summary', 'Independent worker active' })
  chat:add_message({ role = 'user', content = 'Busy request interrupted' })
  chat:add_buf_message({ role = 'user', content = 'Busy request interrupted' })
  chat:submit({ auto_submit = true })
  wait(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 end)
  vim.api.nvim_set_current_win(chat._cockpit.editor)
  vim.cmd('close')
  vim.wait(1000, function() return false end, 10)
  error('Closing plan should exit while ACP is active')
elseif scenario == 'active-resume' then
  wait(function() return chat._cockpit.recovered_workers == 1 end)
  assert(chat.acp_connection.session_id == 'previous')
  assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0, 'Interrupted request replayed')
elseif scenario == 'first' then
  -- A real assigned-branch report, with no model/tmux worker launch.
  json(vim.env.TASK_REPO .. '/.codex-tasks/' .. id .. '.json', {
    id = id, branch = 'feat/worker', worktree = vim.env.TASK_REPO, ocp_origin = origin,
  })
  json(origin .. '.workers/' .. id .. '.json', { id = id, repo = vim.env.TASK_REPO })
  -- Unassociated historical completion must never be injected.
  json(vim.env.TASK_REPO .. '/.codex-tasks/' .. string.rep('b', 32) .. '.json', {
    id = string.rep('b', 32), report = { state = 'completed', summary = 'PRIVATE HISTORY' },
  })
  chat:add_message({ role = 'user', content = 'Busy request' })
  chat:add_buf_message({ role = 'user', content = 'Busy request' })
  chat:submit({ auto_submit = true })
  wait(function() return chat.current_request ~= nil end)
  -- Use the actual selected-request path while the conversation is busy.
  vim.api.nvim_set_current_win(chat._cockpit.editor)
  vim.api.nvim_buf_set_lines(0, 0, -1, false, {
    '# Target', '```agent-target', 'path: ' .. vim.env.TASK_REPO, '```', 'Selected first',
  })
  vim.api.nvim_win_set_cursor(0, { 5, 0 })
  vim.api.nvim_feedkeys('V', 'xt', false)
  module.visual()
  wait(function() return chat._cockpit.queue[1] and chat._cockpit.queue[1].state == 'Queued' end)
  command({ 'codex-delegate', '--report', 'feat/worker', 'completed', '--summary', 'Verified worker result', '--checks', 'fixture checks' })
  -- A different foreground conversation must not receive the completion.
  local other = assert(module.new())
  wait(function() return other.acp_connection:is_connected() end)
  wait(function() return #chat._cockpit.queue == 2 end)
  assert(#other._cockpit.queue == 0)
  local routing = vim.json.decode(assert(chat._cockpit.queue[2].content:match('Keep these review routing fields: (%b{})')))
  assert(routing.worker.repo == vim.env.TASK_REPO and routing.worker.branch == 'feat/worker')
  assert(not chat._cockpit.queue[2].content:find('PRIVATE HISTORY', 1, true))
  vim.fn.writefile({ 'release' }, vim.env.TASK_BASE .. '/release-previous')
  wait(function() return #chat._cockpit.queue == 0 and not chat.current_request end)
  local text = table.concat(vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n')
  assert(text:find('Next action: inspect worker Git evidence', 1, true), text)
  assert(not table.concat(vim.api.nvim_buf_get_lines(other.bufnr, 0, -1, false), '\n'):find('Verified worker result', 1, true))
elseif scenario == 'queued-close' then
  chat._cockpit.sending = true -- Pause the existing FIFO before its first drain.
  wait(function() return #chat._cockpit.queue == 1 end)
  assert(chat._cockpit.queue[1].state == 'Queued')
  chat:close()
  local record = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_REPO .. '/.codex-tasks/' .. id .. '.json'), '\n'))
  assert(record.notifications[#record.notifications].delivery == 'pending', 'Closing must preserve unsent notification for resume')
elseif scenario == 'pending' then
  wait(function()
    return vim.fn.filereadable(vim.env.TASK_LOG) == 1 and #chat._cockpit.queue == 0 and not chat.current_request
  end)
elseif scenario == 'uncertain' then
  wait(function() return #chat._cockpit.queue == 1 end)
  assert(chat._cockpit.queue[1].state == 'Failed')
  assert(chat._cockpit.queue[1].error:find('sending', 1, true))
  assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
else
  vim.wait(3500, function() return false end, 10)
  assert(#chat._cockpit.queue == 0, vim.inspect(chat._cockpit.queue))
  assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0, 'Delivered history replayed')
end
for _, message in ipairs(messages) do
  assert(not message:find('notifications stopped', 1, true), message)
end
vim.cmd('qa!')
