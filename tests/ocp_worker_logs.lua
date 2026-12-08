-- Actual CodeCompanion chats + actual codex-delegate reader + persisted rollouts.
local api = vim.api
local module = require('agent_config_delegate')
local open = module.open
module.open = function(...)
  local target = open(...)
  if not target._cockpit.refresh_logs then require('agent_config_progress').watch(target) end
  return target
end
local logs = require('agent_config_progress')
local first = module.open()
local notes = api.nvim_win_get_buf(first._cockpit.editor)
api.nvim_buf_set_lines(notes, 0, -1, false, { '# Notes', 'Keep this draft and its layout.' })
local note_text = api.nvim_buf_get_lines(notes, 0, -1, false)
local original = api.nvim_buf_get_lines(first.bufnr, 0, -1, false)
local history = vim.deepcopy(first.messages)
local function wait(test) assert(vim.wait(7000, test, 20), 'Timed out waiting for automatic logs') end
local function log_view(target)
  for _, win in ipairs(api.nvim_tabpage_list_wins(target._cockpit.tab)) do
    local buf = api.nvim_win_get_buf(win)
    if vim.b[buf].agent_config_worker_logs then return buf, win end
  end
  error('Missing automatic human-only log window')
end
local function text(buffer) return table.concat(api.nvim_buf_get_lines(buffer, 0, -1, false), '\n') end
local buffer, window = log_view(first)
assert(vim.fn.getwininfo(window)[1].height == 12, 'Initial first-tab worker text height must be 12')
assert(not vim.bo[buffer].modifiable and not vim.bo[buffer].buflisted and vim.bo[buffer].buftype == 'nofile')
assert(vim.fn.exists(':CodexTasks') == 0)
assert(vim.fn.exists(':CockpitQueue') == 2)
assert(vim.wait(7000, function() return text(buffer):find('no workers explicitly', 1, true) end, 20), text(buffer))
local second = module.new()
wait(function() return second.acp_connection:is_connected() end)
local second_buffer, second_window = log_view(second)
local function record(kind, payload) return vim.json.encode({ type = kind, payload = payload }) end
local function message(value, channel)
  return record('response_item', { type = 'message', role = 'assistant', channel = channel,
    content = { { type = 'output_text', text = value } } })
end
local function fixture(target, id, thread, label)
  local repo = vim.env.TASK_REPO
  local origin = logs.origin(target)
  local folder = vim.env.TASK_BASE .. '/sessions/2026/12/06'
  vim.fn.mkdir(folder, 'p')
  vim.fn.mkdir(repo .. '/.codex-tasks', 'p')
  vim.fn.mkdir(origin .. '.workers', 'p')
  local path = folder .. '/rollout-2026-12-06T00-00-00-' .. thread .. '.jsonl'
  vim.fn.writefile({ record('session_meta', { id = thread, cwd = repo }),
    message(label), message('SECRET REASONING', 'analysis'),
    record('response_item', { type = 'function_call', name = 'exec_command', call_id = 'call-1', arguments = '{"cmd":"pwd"}' }),
    record('response_item', { type = 'function_call_output', call_id = 'call-1', output = 'VISIBLE TOOL RESULT' }) }, path)
  vim.fn.writefile({ vim.json.encode({ id = id, branch = 'feat/' .. label, worktree = repo,
    ocp_origin = origin, codex_session = { id = thread, home = vim.env.TASK_BASE } }) }, repo .. '/.codex-tasks/' .. id .. '.json')
  vim.fn.writefile({ vim.json.encode({ repo = repo, id = id }) }, origin .. '.workers/' .. id .. '.json')
  return path
end
local path = fixture(first, string.rep('a', 32), '11111111-1111-1111-1111-111111111111', 'FIRST WORKER')
fixture(second, string.rep('b', 32), '22222222-2222-2222-2222-222222222222', 'SECOND WORKER')
wait(function() return text(buffer):find('FIRST WORKER', 1, true) and text(second_buffer):find('SECOND WORKER', 1, true) end)
assert(not text(buffer):find('SECOND WORKER', 1, true))
assert(not text(second_buffer):find('FIRST WORKER', 1, true))
assert(not text(buffer):find('SECRET REASONING', 1, true))
assert(text(buffer):find('VISIBLE TOOL RESULT', 1, true))
vim.fn.writefile({ message('ARRIVING REPLY') }, path, 'a')
wait(function() return text(buffer):find('ARRIVING REPLY', 1, true) end)
-- Refreshing a background tab must not move focus, mutate notes, or submit.
assert(api.nvim_get_current_tabpage() == second._cockpit.tab)
assert(api.nvim_get_current_win() == second._cockpit.editor)
for _, target in ipairs({ first, second }) do
  local _, win = log_view(target)
  assert(vim.fn.getwininfo(win)[1].height == 12,
    'Worker log content height must be 12 lines, got ' .. vim.fn.getwininfo(win)[1].height)
  local plan = api.nvim_win_get_position(target._cockpit.editor)
  local position = api.nvim_win_get_position(win)
  assert(position[2] == plan[2] and position[1] > plan[1], 'Worker logs must be below plan')
  assert(api.nvim_win_get_position(target.ui.winnr)[2] < position[2])
end
assert(vim.deep_equal(note_text, api.nvim_buf_get_lines(notes, 0, -1, false)))
assert(vim.deep_equal(original, api.nvim_buf_get_lines(first.bufnr, 0, -1, false)))
assert(vim.deep_equal(history, first.messages), 'Worker logs must not enter serialized chat messages')
assert(#first._cockpit.queue == 0 and #second._cockpit.queue == 0)
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0, 'No ACP prompt or model call')
api.nvim_set_current_win(second_window)
api.nvim_win_set_cursor(second_window, { 1, 0 })
vim.cmd('normal! V')
module.visual()
vim.cmd('normal! ' .. string.char(27))
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0 and #second._cockpit.queue == 0)
-- Match the environment association used by a Codex orchestration tool process.
local identity = vim.json.decode(table.concat(vim.fn.readfile(logs.origin(first)), '\n'))
identity.session = '33333333-3333-3333-3333-333333333333'
local key = vim.fn.sha256(vim.json.encode({ identity.workspace, identity.adapter, identity.session }))
local identity_path = logs.directory() .. '/' .. key .. '.json'
vim.fn.writefile({ vim.json.encode(identity) }, identity_path)
local result = vim.system({ 'python3', '-c',
  "import sys,os;sys.path.insert(0,sys.argv[1]);import worker_log;from pathlib import Path;import json;" ..
  "api=type('API',(),{'read':staticmethod(lambda p:json.loads(Path(p).read_text()))})();print(worker_log.inherited_origin(api,os.environ))",
  vim.env.TASK_ROOT .. '/lib' }, { text = true, env = {
    CODEX_THREAD_ID = identity.session, AGENT_CONFIG_OCP_ORIGINS = logs.directory(),
    AGENT_CONFIG_OCP_WORKSPACE = identity.workspace, AGENT_CONFIG_OCP_ADAPTER = identity.adapter,
  } }):wait()
assert(result.code == 0 and vim.trim(result.stdout) == identity_path, result.stderr)
