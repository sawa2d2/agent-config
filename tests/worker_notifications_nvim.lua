vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
local messages = {}
vim.notify = function(s) table.insert(messages, s) end
vim.cmd('runtime plugin/agent-acp.lua')
local module = require('agent_config_delegate')
local notices = require('agent_config_worker_notifications')
local function wait(test)
  assert(vim.wait(vim.env.NOTIFICATION_CASE == 'real' and 90000 or 8000, test, 10), table.concat(messages, '\n'))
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
local chat = assert(module.open(vim.env.NOTIFICATION_CASE == 'real'))
wait(function() return chat.acp_connection:is_connected() end)
local origin = notices.origin(chat)
vim.fn.writefile({ origin }, vim.env.TASK_BASE .. '/origin-path')
local id = string.rep('a', 32)
local scenario = vim.env.NOTIFICATION_CASE
if scenario == 'real' then
  json(vim.env.TASK_REPO .. '/.codex-tasks/' .. id .. '.json', {
    id = id, branch = 'feat/worker', worktree = vim.env.TASK_REPO, ocp_origin = origin,
  })
  json(origin .. '.workers/' .. id .. '.json', { id = id, repo = vim.env.TASK_REPO })
  command({ 'codex-delegate', '--report', id, 'completed', '--summary', 'Disposable verification worker completed; inspect report and Git evidence', '--checks', 'git show --format=%s --no-patch HEAD: fixture' })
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
  command({ 'codex-delegate', '--report', id, 'running', '--summary', 'Independent worker active' })
  chat:add_message({ role = 'user', content = 'Busy request interrupted' })
  chat:add_buf_message({ role = 'user', content = 'Busy request interrupted' })
  chat:submit({ auto_submit = true })
  wait(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 end)
  vim.api.nvim_set_current_win(chat._cockpit.editor)
  vim.cmd('close')
  vim.wait(1000, function() return false end, 10)
  error('Closing plan should exit while ACP is active')
elseif scenario == 'active-resume' then
  wait(function() return table.concat(messages, '\n'):find('Independent worker active', 1, true) end)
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
  command({ 'codex-delegate', '--report', id, 'completed', '--summary', 'Verified worker result', '--checks', 'fixture checks' })
  -- A different foreground conversation must not receive the completion.
  local other = assert(module.new())
  wait(function() return other.acp_connection:is_connected() end)
  wait(function() return #chat._cockpit.queue == 2 end)
  assert(#other._cockpit.queue == 0)
  assert(chat._cockpit.queue[2].content:find(id, 1, true))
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
