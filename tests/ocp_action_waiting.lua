-- Normal Action Required keys, real CLI records and real ACP fixture prompts.
local api = vim.api
local module = require('agent_config_delegate')
local open = module.open
module.open = function(...)
  local target = open(...)
  require('agent_config_actions').watch(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, target.ui.winnr)
  return target
end
local origins = require('agent_config_progress')
local first = module.open()
local function wait(test) assert(vim.wait(7000, test, 20), 'Waiting action timed out') end
local function text(buffer) return table.concat(api.nvim_buf_get_lines(buffer, 0, -1, false), '\n') end
local buffer, window
for _, win in ipairs(api.nvim_tabpage_list_wins(first._cockpit.tab)) do
  local buf = api.nvim_win_get_buf(win)
  if vim.b[buf].agent_config_actions then buffer, window = buf, win end
end
local function action(request)
  local result = vim.system({ 'agent-task', 'action' }, { text = true, stdin = vim.json.encode(request) }):wait()
  assert(result.code == 0, result.stdout .. result.stderr)
  return vim.json.decode(result.stdout)
end
local origin = origins.origin(first)
local function permit(title, owner)
  return action({ op = 'set', origin = owner or origin, title = title, category = 'permission', request = 'Implement ' .. title .. '?',
    reply = { target = owner or origin, task = title, content = 'Implement ' .. title .. '.' } })
end
local function select(title, key)
  api.nvim_set_current_tabpage(first._cockpit.tab)
  api.nvim_set_current_win(window)
  for row, line in ipairs(api.nvim_buf_get_lines(buffer, 0, -1, false)) do
    if line:find(title, 1, true) then
      api.nvim_win_set_cursor(window, { row, 0 })
      vim.fn.maparg(key or '<CR>', 'n', false, true).callback()
      return
    end
  end
  error('Missing action: ' .. title)
end
local function prompts()
  local result = {}
  for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
    local event = vim.json.decode(line)
    if event.method == 'session/prompt' then table.insert(result, event.params) end
  end
  return result
end
local notice, notify = {}, vim.notify
vim.notify = function(message) table.insert(notice, message) end
-- Deterministic investigation result: exercise the existing question/action lifecycle,
-- not an LLM's ability to decide scope or launch a real implementation worker.
local entry = {}
local selected = require('agent_config_continuation').selection(first, entry,
  'Investigate adding CSV export before deciding whether to implement it.')
assert(selected:find('read-only delegate when appropriate', 1, true))
assert(selected:find('concrete implementation scope and executable verification plan', 1, true))
assert(selected:find('one implementation Permit', 1, true))
assert(selected:find('without asking for the same permission again', 1, true))
assert(not selected:find('never implementation, delegation, or merge', 1, true))
entry.claim(); entry.complete()
local function question()
  local records = vim.json.decode(table.concat(vim.fn.readfile(origin .. '.actions/.questions'), '\n'))
  local _, record = next(records)
  return record
end
local question_id = question().id
local item = action({ op = 'set', origin = origin, title = 'CSV export implementation', category = 'permission',
  request = 'Investigation found the export handler. Implement CSV escaping there and verify quoted cells with the focused export test?',
  reply = { target = origin, task = 'CSV export implementation',
    content = 'Approve CSV export implementation: implement CSV escaping in the export handler and verify quoted cells with the focused export test. Start implementation delegation for this scope.' } })
local function update_question(state, actor, actions)
  local result = vim.system({ 'codex-delegate', '--ocp', 'continue-question' }, { text = true,
    stdin = vim.json.encode({ op = 'update', origin = origin, id = question_id, state = state, actor = actor,
      reason = 'Concrete CSV scope and verification supplied; implementation requires the scoped human reply', actions = actions }) }):wait()
  assert(result.code == 0, result.stderr)
end
update_question('blocked', 'user', { item.id })
assert(question().actions[1] == item.id and question().scope == 'answer/investigate only')
assert(#action({ op = 'list', origin = origin }) == 1)
assert(item.worker == nil and item.plan == nil, 'Investigation must not invent a worker or plan binding')
wait(function() return text(buffer):find(item.title, 1, true) end)
select(item.title, '<Space>')
assert(table.concat(notice, '\n'):find('No explicitly associated worker', 1, true), 'Space must report absent association')
assert(#prompts() == 0 and not first.current_request)
local connection = first.acp_connection
local connected = connection.is_connected
connection.is_connected = function() return false end
api.nvim_buf_set_lines(first.bufnr, first.header_line, -1, false, { 'Draft before Enter' })
select(item.title)
select(item.title) -- a second activation while loading must not add a send or tab
assert(#api.nvim_list_tabpages() == 1)
assert(action({ op = 'list', origin = origin })[1].delivery == nil, 'Waiting is not an uncertain transport claim')
assert(#prompts() == 0)
api.nvim_buf_set_lines(first.bufnr, first.header_line, -1, false, { 'Draft edited while waiting' })
connection.is_connected = connected
wait(function() return #prompts() == 1 and not first.current_request end)
assert(prompts()[1].sessionId == connection.session_id and prompts()[1].prompt[1].text == item.reply.content)
assert(api.nvim_buf_get_lines(first.bufnr, first.header_line, -1, false)[1] == 'Draft edited while waiting')
assert(action({ op = 'list', origin = origin })[1].delivery == 'sent')
assert(not text(buffer):find(item.title, 1, true))
assert(question().state == 'blocked', 'Transport must not claim the owner handled approval')
-- Simulate the owner's handling separately: sending itself never resolves approval.
action({ op = 'resolve', origin = origin, id = item.id, resolution = 'Fixture owner handled exact scoped human reply' })
update_question('done', 'none')
assert(question().state == 'done')
-- Changes, withdrawal and another editor's uncertain claim cancel retained activation.
for _, change in ipairs({ 'reply', 'resolved', 'claimed' }) do
  item = permit('Cancel ' .. change)
  wait(function() return text(buffer):find(item.title, 1, true) end)
  connection.is_connected = function() return false end
  select(item.title)
  if change == 'reply' then
    action({ op = 'set', origin = origin, id = item.id, title = item.title, category = 'permission', request = 'Changed task',
      reply = { target = origin, task = 'changed', content = 'Implement changed task.' } })
  elseif change == 'resolved' then
    action({ op = 'resolve', origin = origin, id = item.id, resolution = 'Withdraw fixture' })
  else
    action({ op = 'claim', origin = origin, id = item.id, reply = item.reply })
  end
  local before = #notice
  connection.is_connected = connected
  wait(function() return #notice > before end)
  assert(notice[#notice]:find('Waiting reply cancelled', 1, true))
  assert(#prompts() == 1, 'Stale or uncertain activation must never send')
  if change ~= 'resolved' then action({ op = 'resolve', origin = origin, id = item.id, resolution = 'Withdraw changed fixture' }) end
end
-- A single activation restores an absent exact session. Readiness resumes it even
-- when another conversation is selected, preserving both composer drafts.
local identity = { workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, adapter = 'claude_code', session = 'saved-action-session' }
local saved_origin = origins.directory() .. '/' .. vim.fn.sha256(vim.json.encode({ identity.workspace, identity.adapter, identity.session })) .. '.json'
vim.fn.writefile({ vim.json.encode(identity) }, saved_origin)
item = permit('Cold reply', saved_origin)
wait(function() return text(buffer):find(item.title, 1, true) end)
local focus, restored, restored_connected = module.focus_origin
module.focus_origin = function(destination)
  local target = focus(destination)
  restored = target
  restored_connected = target.acp_connection.is_connected
  target.acp_connection.is_connected = function() return false end
  return target
end
select(item.title)
module.focus_origin = focus
wait(function() return restored.acp_connection.session_id == identity.session end)
api.nvim_buf_set_lines(restored.bufnr, restored.header_line, -1, false, { 'Cold draft' })
local other = assert(module.new())
wait(function() return other.acp_connection:is_connected() end)
api.nvim_buf_set_lines(other.bufnr, other.header_line, -1, false, { 'Other draft' })
restored.acp_connection.is_connected = restored_connected
wait(function() return #prompts() == 2 and not restored.current_request end)
assert(prompts()[2].sessionId == identity.session and prompts()[2].prompt[1].text == item.reply.content)
assert(api.nvim_get_current_tabpage() == other._cockpit.tab, 'Readiness must not steal focus')
assert(api.nvim_buf_get_lines(restored.bufnr, restored.header_line, -1, false)[1] == 'Cold draft')
assert(api.nvim_buf_get_lines(other.bufnr, other.header_line, -1, false)[1] == 'Other draft')
assert(action({ op = 'list', origin = saved_origin })[1].delivery == 'sent')
assert(#vim.fn.glob(vim.env.AGENT_APPROVAL_DIR .. '/*', false, true) == 0, 'Permit must not grant merge approval')
vim.notify = notify
