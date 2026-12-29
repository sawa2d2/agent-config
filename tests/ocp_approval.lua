-- Real OCP submit path; fake ACP does not invoke any approval hook.
local chat = require('codecompanion').last_chat()
local api = vim.api
require('agent_config_actions').watch(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, chat.ui.winnr)
local target = vim.env.TASK_BASE .. '/development target'
local directory = vim.env.HOME .. '/.cache/agent-approval'
local marker = directory .. '/' .. vim.fn.sha256(target)
local function markers() return vim.fn.glob(directory .. '/*', false, true) end
local function draft(text)
  chat.ui:unlock_buf()
  api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, vim.split(text, '\n', { plain = true }))
end
local function submit(text)
  draft(text)
  chat:submit()
  assert(vim.wait(5000, function() return not chat.current_request end, 10))
end
local command = 'A "' .. target .. '"'
draft(command)
assert(#markers() == 0, 'Drafting is not approval')
chat:add_message({ role = 'user', content = command })
chat:submit({ auto_submit = true })
assert(vim.wait(5000, function() return not chat.current_request end, 10))
assert(#markers() == 0, 'Programmatic submissions must not record approval')
for _, text in ipairs({ '"' .. command .. '"', '```\n' .. command .. '\n```', '    ' .. command, 'A', command .. ' merge' }) do
  submit(text)
  assert(#markers() == 0, 'Non-command or unresolved input must not approve: ' .. text)
end
submit(command)
assert(#markers() == 1 and vim.fn.filereadable(marker) == 1, 'Only explicit target must receive approval')
vim.fn.delete(marker)
local partial = 'P "' .. target .. '"'
draft(partial)
assert(#markers() == 0)
submit(partial)
assert(#markers() == 1 and vim.fn.filereadable(marker .. '.partial') == 1)
vim.fn.delete(marker .. '.partial')
submit('D "' .. target .. '"')
assert(#markers() == 1 and vim.fn.filereadable(marker .. '.discard') == 1)
vim.fn.delete(marker .. '.discard')
local sent = {}
for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
  local event = vim.json.decode(line)
  if event.method == 'session/prompt' then table.insert(sent, event.params.prompt) end
end
assert(sent[4][1].text == '    ' .. command, 'Code indentation must survive ACP delivery')

-- Registration/polling never approve; Enter uses the real submit hook.
local origin = require('agent_config_progress').origin(chat)
local reply = { target = origin, content = 'A "' .. target .. '"', worktree = target }
local result = vim.system({ 'agent-task', 'action' }, { text = true,
  stdin = vim.json.encode({ op = 'set', origin = origin, title = 'Exact merge', category = 'merge',
    request = 'Merge the reviewed development target: ' .. reply.content }),
}):wait()
assert(result.code == 0, result.stdout .. result.stderr)
local action_buffer, action_window
for _, win in ipairs(api.nvim_tabpage_list_wins(chat._cockpit.tab)) do
  local buf = api.nvim_win_get_buf(win)
  if vim.b[buf].agent_config_actions then action_buffer, action_window = buf, win end
end
assert(vim.wait(5000, function()
  return table.concat(api.nvim_buf_get_lines(action_buffer, 0, -1, false), '\n'):find(reply.content, 1, true)
end, 20))
assert(#markers() == 0, 'Background action events must not approve')
local function key(key)
  api.nvim_set_current_win(action_window)
  api.nvim_win_set_cursor(action_window, { 1, 0 })
  vim.fn.maparg(key, 'n', false, true).callback()
end
key('<CR>')
assert(#markers() == 0 and not chat.current_request, 'Prose without a structured reply must not approve')
result = vim.system({ 'agent-task', 'action' }, { text = true,
  stdin = vim.json.encode({ op = 'set', origin = origin, id = vim.json.decode(result.stdout).id,
    title = 'Exact merge', category = 'merge', request = 'Merge the reviewed development target.', reply = reply }),
}):wait()
assert(result.code == 0, result.stdout .. result.stderr)
assert(vim.wait(5000, function()
  return table.concat(api.nvim_buf_get_lines(action_buffer, 0, -1, false), '\n'):find('Enter: send registered reply to owning conversation', 1, true)
end, 20))
draft('Unrelated in-flight request')
chat:submit()
assert(chat.current_request)
draft('Preserve merge draft')
key('<CR>')
assert(#chat._cockpit.queue == 1, 'Busy conversation must queue the explicit user reply')
key('<CR>')
key('a')
assert(#chat._cockpit.queue == 1, 'Repeated key must not enqueue twice')
assert(vim.wait(5000, function() return not chat.current_request and #chat._cockpit.queue == 0 end, 10))
assert(#markers() == 1 and vim.fn.filereadable(marker) == 1, 'Reply key must use the real worktree approval hook')
assert(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)[1] == 'Preserve merge draft')
local listed = vim.system({ 'agent-task', 'action' }, { text = true,
  stdin = vim.json.encode({ op = 'list', origin = origin }),
}):wait()
local entries = vim.json.decode(listed.stdout)
assert(#entries == 1 and entries[1].status == 'open' and entries[1].delivery == 'sent')
