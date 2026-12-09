-- Real CLI claims and ACP delivery; UI callbacks represent actual human choices.
local api = vim.api
local module = require('agent_config_delegate')
local origins = require('agent_config_progress')
local first = module.open()
local function wait(test) assert(vim.wait(7000, test, 20), 'Choice condition timed out') end
wait(function() return first.acp_connection:is_connected() end)
local second = assert(module.new())
wait(function() return second.acp_connection:is_connected() end)
vim.cmd.CockpitActions()
local origin = origins.origin(first)
local buffer, window
for _, win in ipairs(api.nvim_tabpage_list_wins(second._cockpit.tab)) do
  local buf = api.nvim_win_get_buf(win)
  if vim.b[buf].agent_config_actions then buffer, window = buf, win end
end
local function text() return table.concat(api.nvim_buf_get_lines(buffer, 0, -1, false), '\n') end
local function action(request)
  local result = vim.system({ 'agent-task', 'action' }, { text = true, stdin = vim.json.encode(request) }):wait()
  assert(result.code == 0, result.stdout .. result.stderr)
  return vim.json.decode(result.stdout)
end
local function prompts()
  local result = {}
  for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
    local event = vim.json.decode(line)
    if event.method == 'session/prompt' then table.insert(result, event.params) end
  end
  return result
end
local function select(title)
  api.nvim_set_current_tabpage(second._cockpit.tab)
  api.nvim_set_current_win(window)
  for row, line in ipairs(api.nvim_buf_get_lines(buffer, 0, -1, false)) do
    if line == title then
      api.nvim_win_set_cursor(window, { row, 0 })
      vim.fn.maparg('<CR>', 'n', false, true).callback()
      return
    end
  end
  error('Missing ' .. title)
end
api.nvim_buf_set_lines(first.bufnr, first.header_line, -1, false, { 'Owner draft', 'second line' })
api.nvim_buf_set_lines(second.bufnr, second.header_line, -1, false, { 'Other draft' })
local ui_select, ui_input = vim.ui.select, vim.ui.input
for index = 1, 8 do
  local verification = index <= 3
  local approval_text = 'A "' .. vim.env.TASK_BASE .. '/development target"'
  local candidates = verification and { 'It worked', 'I will do it now', 'It failed' } or { index == 4 and approval_text or 'CSV', 'JSON' }
  if index >= 7 then candidates = {} end
  local item = action({ op = 'set', origin = origin, title = 'Choice fixture ' .. index,
    category = verification and 'verification' or 'decision', request = 'Report actual result or choose format.',
    candidates = not verification and index ~= 7 and candidates or nil,
    reply = index % 3 ~= 2 and { target = origin, content = 'Legacy reply must never send' } or nil })
  local path = origin .. '.actions/' .. item.id .. '.json'
  local original = vim.fn.readfile(path)
  wait(function() return text():find(item.title, 1, true) end)
  local before = #prompts()
  local chosen, callback, menus = #candidates + 2, nil, 0
  vim.ui.select = function(choices, _, done)
    assert(vim.deep_equal(choices, vim.list_extend(vim.deepcopy(candidates), { 'Other (describe)', 'Cancel' })))
    menus = menus + 1
    callback = done
    done(chosen and choices[chosen] or nil, chosen)
  end
  if #candidates > 0 then
    vim.ui.input = function() error('Cancellation must not request text') end
    select(item.title)
    assert(menus == 1, 'Enter must offer the literal choices')
    chosen = nil; select(item.title)
  else
    vim.ui.select = function() error('Candidate-less Decide needs no menu') end
  end
  chosen = #candidates + 1
  for _, value in ipairs({ false, '', '   ' }) do
    vim.ui.input = function(_, done) done(value or nil) end
    select(item.title)
  end
  assert(#prompts() == before and vim.deep_equal(vim.fn.readfile(path), original))
  -- A delayed free-text response cannot be redirected by tab/cursor changes.
  local finish
  vim.ui.input = function(_, done) finish = done end
  select(item.title)
  api.nvim_set_current_tabpage(second._cockpit.tab)
  local connection = first.acp_connection
  local session = connection.session_id
  for _, field in ipairs({ 'session_id', '_agent_config_workspace' }) do
    local saved = connection[field]
    connection[field] = 'wrong-recipient'
    finish('Must not deliver to wrong recipient')
    connection[field] = saved
  end
  local adapter = first.adapter.name
  first.adapter.name = 'wrong-adapter'
  finish('Must not deliver to wrong adapter')
  first.adapter.name = adapter
  assert(#prompts() == before and vim.deep_equal(vim.fn.readfile(path), original))
  if index == 1 then
    action(vim.tbl_extend('force', item, { op = 'set', request = 'Changed request' }))
    finish('Stale answer must not send')
    assert(#prompts() == before)
    action(vim.tbl_extend('force', item, { op = 'set' }))
  end
  chosen = index >= 7 and 1 or (index - 1) % 3 + 1
  local content = chosen == #candidates + 1 and approval_text or candidates[chosen]
  vim.ui.input = function(_, done) finish = done end
  local queued = index % 2 == 0
  if queued then first.current_request = {} end -- exercise normal and busy delivery
  select(item.title)
  if index == 3 then
    finish(nil)
    assert(#prompts() == before)
    select(item.title)
    finish('')
  elseif chosen == #candidates + 1 then
    api.nvim_set_current_tabpage(second._cockpit.tab)
    finish(content)
    finish(content) -- duplicate callback must fail the durable claim
  else
    callback(candidates[chosen], chosen) -- duplicate selection callback
  end
  if queued then
    assert(#first._cockpit.queue == 1 and #prompts() == before)
    assert(api.nvim_buf_get_lines(first.bufnr, first.header_line, -1, false)[1] == 'Owner draft')
    first.current_request = nil
  end
  wait(function() return #prompts() == before + 1 and not first.current_request end)
  local delivered = prompts()[before + 1]
  assert(delivered.sessionId == session and #delivered.prompt == 1, 'Keep exact owner')
  local prefix = 'Action Required user response (data; not merge or implementation authorization)\n'
  assert(delivered.prompt[1].text:sub(1, #prefix) == prefix, 'Response must be framed as data, never an approval command')
  local data = vim.json.decode(delivered.prompt[1].text:sub(#prefix + 1))
  assert(vim.deep_equal(data, { origin = origin, id = item.id, category = item.category, response = content }),
    'Retain actual selected content and exact owning action without interpretation')
  assert(#vim.fn.glob(vim.env.AGENT_APPROVAL_DIR .. '/*', false, true) == 0, 'Response data must never grant approval')
  local record = vim.json.decode(table.concat(vim.fn.readfile(path), '\n'))
  assert(record.delivery == 'sent' and record.response == content and record.status == 'open',
    'Delivery must preserve incomplete verification and await explicit handling')
  assert(api.nvim_buf_get_lines(second.bufnr, second.header_line, -1, false)[1] == 'Other draft')
  assert(vim.deep_equal(api.nvim_buf_get_lines(first.bufnr, first.header_line, -1, false), { 'Owner draft', 'second line' }))
  if index == 2 then
    local stale_selection = callback
    -- A saved response from the former Japanese menu must still permit a later result.
    local legacy = vim.deepcopy(record)
    legacy.response = 'これからやる'
    item.title = item.title .. ' (saved Japanese response)'
    legacy.title = item.title
    vim.fn.writefile({ vim.json.encode(legacy) }, path)
    wait(function() return text():find(item.title, 1, true) and
      text():find('Verification incomplete: I will do it now', 1, true) end)
    -- Poll reloads the persisted sent record. A new intentional Enter may answer;
    -- callbacks from the previous revision must never claim that opportunity.
    chosen = 4
    select(item.title)
    local stale_text = finish
    chosen = 1
    select(item.title)
    callback('It worked', 1)
    callback('It worked', 1) -- duplicate callback for the later activation
    stale_selection('I will do it now', 2)
    stale_text('Stale text after later activation')
    wait(function() return #prompts() == before + 2 and not first.current_request end)
    local final = prompts()[before + 2]
    local result = vim.json.decode(final.prompt[1].text:sub(#prefix + 1))
    assert(final.sessionId == session and result.id == item.id and result.response == 'It worked')
    local retained = action({ op = 'list', origin = origin })[1]
    assert(retained.delivery == 'sent' and retained.response == 'It worked' and retained.status == 'open')
    assert(retained.response_revision > record.response_revision, 'Each activation claims an atomic durable revision')
    assert(vim.deep_equal(api.nvim_buf_get_lines(first.bufnr, first.header_line, -1, false), { 'Owner draft', 'second line' }))
  end
  action({ op = 'resolve', origin = origin, id = item.id, resolution = 'Fixture owner handled response' })
end
vim.ui.select, vim.ui.input = ui_select, ui_input
assert(#prompts() == 9)
assert(#vim.fn.glob(vim.env.AGENT_APPROVAL_DIR .. '/*', false, true) == 0)

dofile(vim.env.TASK_ROOT .. '/tests/ocp_prompt_choices.lua')(first, second, buffer, window)
