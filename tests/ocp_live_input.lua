-- Installed CodeCompanion, with each ACP thinking/streaming stage held by a file.
local module = require('agent_config_delegate')
local chat = require('codecompanion').last_chat()
local api = vim.api
local history = dofile(vim.env.TASK_ROOT .. '/tests/ocp_input_history.lua')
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
local function editing_event(event, done, insert)
  api.nvim_set_current_win(chat.ui.winnr)
  local body = chat.header_line
  local draft = api.nvim_buf_get_lines(chat.bufnr, body, -1, false)
  local row = #draft
  api.nvim_win_set_cursor(0, { body + row, 3 })
  local function check()
    local mode = vim.fn.mode()
    event()
    wait(done)
    assert(vim.fn.mode() == mode, 'Background output must preserve editing mode')
    assert(api.nvim_get_current_win() == chat.ui.winnr, 'Background output must preserve focus')
    assert(vim.deep_equal(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false), draft),
      'Background output must preserve the exact draft')
    assert(vim.deep_equal(api.nvim_win_get_cursor(0), { chat.header_line + row, 3 }),
      'Background output must preserve the cursor relative to Me: ' .. vim.inspect(api.nvim_win_get_cursor(0)))
  end
  if insert then
    local ok, err
    vim.keymap.set('i', '<F12>', function() ok, err = pcall(check) end, { buffer = chat.bufnr })
    api.nvim_feedkeys(api.nvim_replace_termcodes('i<F12><Esc>', true, false, true), 'xt', false)
    vim.keymap.del('i', '<F12>', { buffer = chat.bufnr })
    assert(ok, err or 'Insert-mode event check must run')
  else
    check()
  end
end
history(chat, 'Previous workspace question', 'Previous workspace question')
assert(#prompts() == 0, 'Recalling restored history must not submit')
api.nvim_win_set_cursor(0, { chat.header_line + 1, 0 })
api.nvim_feedkeys(api.nvim_replace_termcodes('i<Up><C-u>Initial live request<Esc>', true, false, true), 'xt', false)
assert(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)[1] == 'Initial live request',
  'A recalled message must remain editable before explicit submission')
submit()
wait(function() return chat.current_request and #prompts() == 1 end)
assert(vim.bo[chat.bufnr].modifiable, 'Thinking must leave Me editable')
history(chat, 'Initial live request', 'Previous workspace question')
assert(#prompts() == 1 and #chat._cockpit.queue == 0, 'Recall while busy must not submit or queue')
type_input('Queued while thinking 日本語')
vim.cmd('normal! ggdd') -- Queue capture must repair a protected-history edit first.
submit()
assert(#chat._cockpit.queue == 1 and not module.tabline():find('Queued', 1, true), module.tabline())
assert(#prompts() == 1, 'Do not deliver before completion')
submit() -- An empty live draft must not enqueue another request.
assert(#chat._cockpit.queue == 1)
type_input('Queued while streaming')
api.nvim_feedkeys(api.nvim_replace_termcodes('i<Up><Esc>', true, false, true), 'xt', false)
assert(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)[1] == 'Initial live request',
  'Pending queue entries must not enter sent history')
editing_event(function() release(1, 'thinking') end,
  function() return text():find('thinking answer 1', 1, true) end, true)
api.nvim_feedkeys(api.nvim_replace_termcodes('i<Down><Esc>', true, false, true), 'xt', false)
assert(text():find('Queued while streaming', 1, true), 'Stream must preserve the draft')
submit()
assert(#chat._cockpit.queue == 2 and not module.tabline():find('Queued', 1, true), module.tabline())
assert(#prompts() == 1)
type_input('Unsent draft survives all responses')
-- Another active tab must never receive or redirect this conversation's queue.
local second = assert(module.new())
wait(function() return second.acp_connection:is_connected() end)
local other = api.nvim_get_current_tabpage()
assert(#second._cockpit.queue == 0)
api.nvim_set_current_win(second.ui.winnr)
api.nvim_win_set_cursor(0, { second.header_line + 1, 0 })
local empty = api.nvim_buf_get_lines(second.bufnr, second.header_line, -1, false)
api.nvim_feedkeys(api.nvim_replace_termcodes('i<Up><Down><Esc>', true, false, true), 'xt', false)
assert(vim.deep_equal(api.nvim_buf_get_lines(second.bufnr, second.header_line, -1, false), empty),
  'A fresh conversation must not recall another conversation history')
api.nvim_buf_set_lines(second.bufnr, second.header_line, -1, false, { 'Independent unsent draft' })
release(1, 'streaming')
wait(function() return #prompts() == 2 end)
assert(#chat._cockpit.queue == 2 and not module.tabline():find('Queued', 1, true))
for number = 2, 3 do
  if number == 2 then
    api.nvim_buf_set_lines(chat.bufnr, chat.header_line + 1, -1, false, { '', 'last draft line 日本語' })
    editing_event(function() release(number, 'thinking') end,
      function() return text():find('thinking answer ' .. number, 1, true) end, true)
  else
    release(number, 'thinking')
    wait(function() return text():find('thinking answer ' .. number, 1, true) end)
  end
  assert(text():find('Unsent draft survives all responses', 1, true))
  local function done() return number == 2 and #prompts() == 3 or number == 3 and not chat.current_request end
  editing_event(function() release(number, 'streaming') end, done, number == 3)
  api.nvim_set_current_win(second.ui.winnr)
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
api.nvim_set_current_win(chat.ui.winnr)
api.nvim_win_set_cursor(0, { chat.header_line + 1, 0 })
api.nvim_feedkeys(api.nvim_replace_termcodes('i<Up><Esc>', true, false, true), 'xt', false)
assert(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)[1] == 'Queued while streaming',
  'FIFO-delivered messages must enter sent history')
for _, expected in ipairs({ 'Queued while thinking 日本語', 'Initial live request',
    'Previous workspace question', 'Previous workspace question' }) do
  api.nvim_feedkeys(api.nvim_replace_termcodes('i<Up><Esc>', true, false, true), 'xt', false)
  assert(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)[1] == expected,
    'Older history must stay ordered and stop at the oldest item')
end
for _, expected in ipairs({ 'Initial live request', 'Queued while thinking 日本語',
    'Queued while streaming', 'Unsent draft survives all responses' }) do
  api.nvim_feedkeys(api.nvim_replace_termcodes('i<Down><Esc>', true, false, true), 'xt', false)
  assert(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)[1] == expected,
    'Newer history must stay ordered and return to the draft')
end
assert(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false)[1] == 'Unsent draft survives all responses')
assert(#prompts() == 3, 'History navigation must not resubmit')
