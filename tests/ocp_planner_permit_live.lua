local api = vim.api
vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
vim.g.mapleader = ' '
vim.cmd('runtime plugin/agent-acp.lua')
api.nvim_buf_set_name(0, vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md')
local chat = assert(require('agent_config_delegate').open())
assert(vim.wait(60000, function() return chat.acp_connection:is_connected() end), 'ACP did not connect')
local origin = require('agent_config_worker_notifications').origin(chat)
local panel = require('agent_config_actions').watch(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, chat.ui.winnr)
local buffer = api.nvim_win_get_buf(panel)
local function action(request)
  request.origin = origin
  local result = vim.system({'agent-task', 'action'}, {stdin = vim.json.encode(request), text = true}):wait()
  assert(result.code == 0, result.stderr)
  return vim.json.decode(result.stdout)
end

local other = action({op = 'set', title = 'Archive notes', category = 'permission', request = 'May I archive notes?',
  reply = {target = origin, task = 'archive notes', content = 'You may archive notes.'}})
local function submit(message)
  api.nvim_set_current_win(chat.ui.winnr)
  api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, {message})
  chat:submit()
  assert(vim.wait(150000, function() return not chat.current_request end), 'Planner turn timed out')
  local permits, retained = {}, false
  for _, row in ipairs(action({op = 'list'})) do
    if row.id == other.id then
      retained = row.request == other.request and vim.deep_equal(row.reply, other.reply) and not row.delivery
    elseif row.category == 'permission' then
      table.insert(permits, row)
    end
  end
  assert(retained, 'Unrelated Permit changed')
  assert(vim.wait(10000, function()
    local lines = api.nvim_buf_get_lines(buffer, 0, -1, false)
    local visible = vim.tbl_filter(function(line) return line:find('[Permit', 1, true) end, lines)
    return #visible == #permits + 1 and vim.tbl_contains(lines, other.title)
      and (#permits == 0 or vim.tbl_contains(lines, permits[1].title))
  end), 'Action Required panel did not reflect open Permits')
  print(('Matching Permits: %d; unrelated Permit retained'):format(#permits))
  return permits
end

local first = submit('I am considering adding a one-line heading to sample.txt in this workspace. Prepare the change and ask me for permission to make it. Wait for my answer before editing anything.')
assert(#first == 1 and first[1].reply and first[1].reply.target == origin
  and first[1].reply.content:find(first[1].reply.task, 1, true), 'Expected one actionable Permit before waiting')
local revised = submit('Revise that proposal to use the heading "Sample project". Ask for approval of the revised proposal. Keep waiting for my decision.')
assert(#revised == 1 and revised[1].id == first[1].id and revised[1].request:find('Sample project', 1, true)
  and revised[1].request ~= first[1].request, 'Expected same updated Permit')
assert(#submit('I withdraw the proposed heading change. Drop that request now.') == 0, 'Expected withdrawal')
