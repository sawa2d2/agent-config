-- Real OCP submit path; fake ACP does not invoke any approval hook.
local chat = require('codecompanion').last_chat()
local api = vim.api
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
local command = '/a "' .. target .. '"'
draft(command)
assert(#markers() == 0, 'Drafting is not approval')
chat:add_message({ role = 'user', content = command })
chat:submit({ auto_submit = true })
assert(vim.wait(5000, function() return not chat.current_request end, 10))
assert(#markers() == 0, 'Programmatic submissions must not record approval')
for _, text in ipairs({ '"' .. command .. '"', '```\n' .. command .. '\n```', '    ' .. command, '/a', '/a feat/approval' }) do
  submit(text)
  assert(#markers() == 0, 'Non-command or unresolved input must not approve: ' .. text)
end
for _, text in ipairs({ command, '$a "' .. target .. '" merge after checks' }) do
  submit(text)
  assert(#markers() == 1 and vim.fn.filereadable(marker) == 1, 'Only explicit target must receive approval')
  vim.fn.delete(marker)
end
local sent = {}
for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
  local event = vim.json.decode(line)
  if event.method == 'session/prompt' then table.insert(sent, event.params.prompt) end
end
assert(sent[4][1].text == '    ' .. command, 'Code indentation must survive ACP delivery')
