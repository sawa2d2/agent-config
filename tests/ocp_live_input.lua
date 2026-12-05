-- Installed CodeCompanion, with each ACP thinking/streaming stage held by a file.
local module = require('agent_config_delegate')
local chat = require('codecompanion').last_chat()
local api = vim.api
local function wait(test) assert(vim.wait(5000, test, 10), 'Live input condition timed out') end
local function text() return table.concat(api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n') end
local function type_input(value)
  api.nvim_set_current_win(chat.ui.winnr)
  api.nvim_win_set_cursor(0, { api.nvim_buf_line_count(chat.bufnr), 0 })
  local keys = api.nvim_replace_termcodes('i' .. value .. '<Esc>', true, false, true)
  api.nvim_feedkeys(keys, 'xt', false)
  assert(text():find(value, 1, true), 'Typing must work during an ACP response')
end
local function submit()
  api.nvim_feedkeys(api.nvim_replace_termcodes('<C-s>', true, false, true), 'xt', false)
end
local function prompts()
  local result = {}
  for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
    local event = vim.json.decode(line)
    if event.method == 'session/prompt' then result[#result + 1] = event.params end
  end
  return result
end
local function release(number, stage)
  vim.fn.writefile({ 'release' }, vim.env.TASK_BASE .. '/live-' .. number .. '-' .. stage)
end
type_input('Initial live request')
submit()
wait(function() return chat.current_request and #prompts() == 1 end)
assert(vim.bo[chat.bufnr].modifiable, 'Thinking must leave Me editable')
type_input('Queued while thinking 日本語')
vim.cmd('normal! ggdd') -- Queue capture must repair a protected-history edit first.
submit()
assert(module.tabline():find('Queued 1', 1, true), module.tabline())
assert(#prompts() == 1, 'Do not deliver before completion')
submit() -- An empty live draft must not enqueue another request.
assert(#chat._cockpit.queue == 1)
type_input('Queued while streaming')
release(1, 'thinking')
wait(function() return text():find('thinking answer 1', 1, true) end)
assert(text():find('Queued while streaming', 1, true), 'Stream must preserve the draft')
submit()
assert(module.tabline():find('Queued 2', 1, true), module.tabline())
assert(#prompts() == 1)
type_input('Unsent draft survives all responses')
-- Another active tab must never receive or redirect this conversation's queue.
local second = assert(module.new())
wait(function() return second.acp_connection:is_connected() end)
local other = api.nvim_get_current_tabpage()
assert(#second._cockpit.queue == 0)
api.nvim_buf_set_lines(second.bufnr, second.header_line, -1, false, { 'Independent unsent draft' })
release(1, 'streaming')
wait(function() return #prompts() == 2 end)
assert(#chat._cockpit.queue == 2 and module.tabline():find('Queued 1', 1, true))
for number = 2, 3 do
  release(number, 'thinking')
  wait(function() return text():find('thinking answer ' .. number, 1, true) end)
  assert(text():find('Unsent draft survives all responses', 1, true))
  release(number, 'streaming')
  wait(function() return number == 2 and #prompts() == 3 or number == 3 and not chat.current_request end)
end
assert(api.nvim_get_current_tabpage() == other, 'Background queue must keep focus')
local sent = prompts()
for index, expected in ipairs({ 'Initial live request', 'Queued while thinking 日本語', 'Queued while streaming' }) do
  assert(sent[index].sessionId == 'previous')
  local parts = {}
  for _, part in ipairs(sent[index].prompt) do parts[#parts + 1] = part.text end
  assert(table.concat(parts, '\n') == expected, vim.inspect(sent[index]))
end
assert(#chat._cockpit.queue == 0)
assert(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)[1] == 'Unsent draft survives all responses')

assert(#second._cockpit.queue == 0 and not second.current_request)
assert(api.nvim_buf_get_lines(second.bufnr, second.header_line, -1, false)[1] == 'Independent unsent draft')
