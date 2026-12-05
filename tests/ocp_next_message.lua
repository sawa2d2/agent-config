-- Real editor and adapter commands, synthetic ACP server (no live model).
local chat = require('codecompanion').last_chat()
local api = vim.api
local extract = require('agent_config_next_message').extract
assert(extract('**Next user message:** Explain **why** `git diff` changed') == 'Explain **why** `git diff` changed')
assert(extract('Reply with "A" to choose the first option.') == 'A')
assert(extract('Reply with "Explain `git diff`".') == 'Explain `git diff`')
assert(extract('Reply with `one`.\nReply with `two`.') == nil)
local function wait(test) assert(vim.wait(5000, test, 10), 'Draft condition timed out') end
local function input()
  return table.concat(api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false), '\n')
end
local function prompts()
  local result = {}
  for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
    local event = vim.json.decode(line)
    if event.method == 'session/prompt' then result[#result + 1] = event.params.prompt end
  end
  return result
end
local function submit()
  api.nvim_set_current_win(chat.ui.winnr)
  api.nvim_feedkeys(api.nvim_replace_termcodes('<C-s>', true, false, true), 'xt', false)
end
local function write(value)
  api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, vim.split(value, '\n', { plain = true }))
end
local expected = { 'Inspect the worker diff', 'approved', 'My existing draft 日本語',
  'Review tests\nthen explain the result', '', '', 'approved', '' }
for number = 1, #expected do
  -- Only the last turn explicitly submits the agreed approved draft. All earlier
  -- suggestions are overwritten by a different, deliberate user request.
  if number ~= 8 then write('Draft request ' .. number) end
  submit()
  wait(function() return chat.current_request and #prompts() == number end)
  if number == 3 then write('My existing draft 日本語') end
  vim.fn.writefile({ 'release' }, vim.env.TASK_BASE .. '/next-' .. vim.env.AGENT_CONFIG_ACP_AGENT .. '-' .. number)
  wait(function() return not chat.current_request end)
  assert(input() == expected[number], vim.inspect({ number = number, input = input() }))
  vim.wait(150, function() return #prompts() > number end, 10)
  assert(#prompts() == number, 'Prefilling must never submit a message or approval')
  assert(#chat._cockpit.queue == 0, 'Prefilling must not queue approval')
  assert(not chat._cockpit.sending)
  local markers = vim.fn.glob(vim.env.AGENT_APPROVAL_DIR .. '/*', false, true)
  assert(#markers == 0, 'Draft insertion and legacy approved text must never authorize merge')
end
local sent = prompts()
for number, parts in ipairs(sent) do
  local expected_prompt = number == 8 and 'approved' or 'Draft request ' .. number
  assert(#parts == 1 and parts[1].text == expected_prompt, vim.inspect(parts))
end
