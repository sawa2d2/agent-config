vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
vim.g.mapleader = ' '
local messages = {}
vim.notify = function(s) table.insert(messages, s) end
vim.cmd('runtime plugin/agent-acp.lua')
local module = require('agent_config_delegate')
vim.keymap.set('x', 'gD', module.visual)
local function keys(s)
  vim.api.nvim_feedkeys(vim.api.nvim_replace_termcodes(s, true, false, true), 'xt', false)
end
local function wait_for(test)
  assert(vim.wait(5000, test, 10), table.concat(messages, '\n') .. '\n' .. table.concat(vim.api.nvim_buf_get_lines(0, 0, -1, false), '\n'))
end
local function preview()
  return (vim.api.nvim_buf_get_lines(0, 0, 1, false)[1] or ''):find('Send to cockpit', 1, true) ~= nil
end
local editor
local function source()
  vim.api.nvim_set_current_win(editor)
  vim.cmd('enew!')
  local lines = { '# Target', '```agent-target', 'path: ' .. vim.env.TASK_REPO, 'branch: feat/task', '```', 'before 日本語 after', 'second line' }
  vim.api.nvim_buf_set_lines(0, 0, -1, false, lines)
  return vim.api.nvim_get_current_buf(), lines
end
local function prompt(expected)
  wait_for(preview)
  local lines = vim.api.nvim_buf_get_lines(0, 0, -1, false)
  assert(table.concat(lines, '\n'):find('Git authorization:', 1, true))
  assert(lines[2]:find('Agent: ', 1, true), 'Keep adapter identity in opt-in preview')
  assert(table.concat({ unpack(lines, 9) }, '\n') == expected, vim.inspect(lines))
end
if vim.env.ACP_SCENARIO == 'no-agent' then
  local buffers, windows = #vim.api.nvim_list_bufs(), #vim.api.nvim_list_wins()
  assert(module.open() == nil)
  assert(#messages == 2, vim.inspect(messages))
  for _, message in ipairs(messages) do
    assert(message:find('set AGENT_CONFIG_ACP_PLANNER_MODEL={codex|claude|bob}', 1, true), message)
  end
  assert(#vim.api.nvim_list_bufs() == buffers and #vim.api.nvim_list_wins() == windows)
  vim.cmd('qa!')
  return
end
-- The environment's explicit selection must override any plugin default.
require('codecompanion.config').interactions.chat.adapter = 'invalid-default-must-not-resolve'
vim.api.nvim_buf_set_name(0, vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md')
local plan_window = vim.api.nvim_get_current_win()
local plan_ctrl_c = vim.fn.maparg('<C-c>', 'n')
vim.wo.number, vim.wo.relativenumber = true, true
vim.o.statusline = '%f %m%r %= %l:%c'
if vim.env.ACP_SCENARIO == 'restart-resume' then vim.cmd('edit! ' .. vim.fn.fnameescape(vim.api.nvim_buf_get_name(0))) end
local tab_checks
local panel_checks
if vim.env.ACP_SCENARIO == 'panel-layout' then
  panel_checks = dofile(vim.env.TASK_ROOT .. '/tests/ocp_panel_layout.lua')
  panel_checks.start(module, plan_window)
end
if vim.env.ACP_SCENARIO:find('tab-', 1, true) == 1 then
  tab_checks = dofile(vim.env.TASK_ROOT .. '/tests/ocp_tabs.lua')
  tab_checks.setup()
  plan_window = vim.api.nvim_get_current_win()
end
if vim.env.ACP_SCENARIO:find('duplicate-', 1, true) == 1 then
  local api = vim.api
  local plan = api.nvim_get_current_buf()
  local lines = { '## First <!-- ocp:duplicate -->',
    '- [ ] Assigned <!-- agent-task:' .. string.rep('a', 32) .. ' -->',
    '### Second <!-- ocp:duplicate -->', 'body' }
  if vim.env.ACP_SCENARIO == 'duplicate-open' then
    assert(module.start(), 'Unassigned notes start with Default')
  end
  api.nvim_buf_set_lines(plan, 0, -1, false, lines)
  local chat = assert(vim.env.ACP_SCENARIO == 'duplicate-start' and module.start() or module.open(),
    'Duplicate markers must retain the default editor')
  wait_for(function() return chat.acp_connection:is_connected() end)
  assert(api.nvim_get_current_win() == plan_window and chat._cockpit.editor == plan_window)
  assert(#api.nvim_list_tabpages() == 1)
  if vim.env.ACP_SCENARIO == 'duplicate-start' then
    assert(table.concat(messages, '\n'):find('Duplicate ocp ID', 1, true),
      'Startup must retain the existing saved-section diagnostic')
  end
  local notices = #messages
  for _ = 1, 3 do
    for row = 1, #lines do
      api.nvim_win_set_cursor(plan_window, { row, 0 })
      api.nvim_exec_autocmds('CursorMoved', { buffer = plan })
    end
  end
  assert(#messages == notices, 'Cursor tracking must fail closed without notification spam')
  assert(vim.deep_equal(api.nvim_buf_get_lines(plan, 0, -1, false), lines))
  assert(#chat._cockpit.queue == 0 and chat._cockpit.plan_scope == nil)
  vim.cmd('qa!')
  return
end
local chat = assert(vim.env.ACP_SCENARIO == 'restart-resume' and module.start() or module.open())
if vim.env.ACP_SCENARIO == 'restart-resume' then
  assert(vim.wait(5000, function() return chat.acp_connection:is_connected() end))
  local pending = vim.env.TASK_MULTIPLE_PLANNERS and not vim.env.TASK_PLANNER_STATES
  if pending then
    assert(vim.wait(5000, function() return #vim.api.nvim_list_tabpages() == 2 end))
  end
  assert(#vim.api.nvim_list_tabpages() == (pending and 2 or 1), 'Unexpected startup tabs ' .. module.tabline())
  local select = vim.ui.select
  local expected = {}
  if pending then
    local ids = vim.json.decode(vim.fn.readfile(vim.env.TASK_BASE .. '/expected-sections')[1])
    local workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE
    local ledger = workspace .. '/planner-ledger.json'
    local data = vim.json.decode(table.concat(vim.fn.readfile(ledger), '\n'))
    for _, item in ipairs(data.planners) do
      item._comment = (item.session == 'previous' or item.session == ids[4]) and 'Default' or 'sample-app'
    end
    vim.fn.writefile({ vim.json.encode(data) }, ledger)
    expected[ids[2]], expected[ids[4]] = 'Search results', 'Sort options'
    for _, item in ipairs(require('agent_config_planner_state').entries(workspace)) do
      local title = expected[item.identity.session]
      if title then
        local id = string.rep(title == 'Search results' and 'a' or 'b', 32)
        local repo = vim.env.TASK_REPO
        vim.fn.mkdir(item.origin .. '.workers', 'p')
        vim.fn.mkdir(repo .. '/.codex-tasks', 'p')
        vim.fn.writefile({ vim.json.encode({ repo = repo, id = id }) }, item.origin .. '.workers/' .. id .. '.json')
        vim.fn.writefile({ vim.json.encode({ id = id, ocp_origin = item.origin, task_description = title,
          pane = '%8', pane_pid = 42, tmux_server = 7 }) }, repo .. '/.codex-tasks/' .. id .. '.json')
      end
    end
  end
  local picker = assert(vim.fn.maparg('<Space>ao', 'n', false, true).callback)
  vim.ui.select = function(rows, opts, choose)
    for _, row in ipairs(rows) do
      local display = opts.format_item(row)
      assert(display:find(row.state, 1, true))
      local title = expected[row.identity.session]
      if title and display:find(', open', 1, true) then
        assert(module.tabline():find(title, 1, true), module.tabline())
      end
      if title then
        assert(display:find(title .. (title == 'Sort options' and ' #17' or ''), 1, true), display)
      end
      if row.state == 'active' then
        choose(row)
        local tab = vim.api.nvim_get_current_tabpage()
        choose(row)
        assert(tab == vim.api.nvim_get_current_tabpage())
      end
    end
  end
  picker()
  if pending then
    local tabs = module.tabline()
    assert(tabs:find(' Default %T', 1, true) and tabs:find('Sort options #17', 1, true)
      and tabs:find('Search results', 1, true), tabs)
    local a, b = tabs:match('%((%d+)%) sample%-app.-%((%d+)%) sample%-app')
    assert(a and b and a ~= b, tabs)
  end
  vim.ui.select = select
  vim.api.nvim_set_current_win(plan_window)
end
local function left_layout(target)
  assert(vim.api.nvim_win_get_position(target.ui.winnr)[2] <
    vim.api.nvim_win_get_position(target._cockpit.editor)[2], 'OCP must be left of notes in every tab')
end
left_layout(chat)
assert(not vim.wo[chat.ui.winnr].number and not vim.wo[chat.ui.winnr].relativenumber, 'ACP must hide line numbers')
assert(vim.wo[plan_window].number and vim.wo[plan_window].relativenumber, 'Keep plan.md window options')
assert(vim.fn.maparg('<C-c>', 'n') == plan_ctrl_c, 'Keep plan.md keymaps')
vim.api.nvim_set_current_win(chat.ui.winnr)
for _, mode in ipairs({ 'n', 'i' }) do
  local mapping = vim.fn.maparg('<C-c>', mode, false, true)
  assert(mapping.buffer == 1 and type(mapping.callback) == 'function', 'Bind Ctrl+C only in ACP')
  assert(vim.fn.maparg('<C-s>', mode) ~= '', 'Keep Ctrl+S submission')
end
keys('<C-c>i<C-c>')
assert(vim.fn.mode() == 'n', 'Idle Ctrl+C must return to Normal mode')
assert(vim.api.nvim_buf_is_valid(chat.bufnr) and vim.api.nvim_win_is_valid(chat.ui.winnr))
vim.api.nvim_set_current_win(plan_window)
local expected, model = (vim.env.AGENT_CONFIG_ACP_PLANNER_MODEL or 'bob'):match('^([^:]+):?(.*)$')
if expected == 'claude' then expected = 'claude_code' end
assert(chat.adapter.name == expected, chat.adapter.name)
if vim.env.ACP_SCENARIO == 'list-failure' or vim.env.ACP_SCENARIO == 'load-failure' or vim.env.ACP_SCENARIO == 'model-failure' then
  local diagnostic = 'no fallback'
  if vim.env.ACP_SCENARIO == 'model-failure' then
    if expected == 'claude_code' then
      diagnostic = 'Cannot configure ' .. chat.adapter.formatted_name .. ' Planner model (adapter default) with effort unsupported'
    else
      diagnostic = 'Cannot configure Codex Planner model ' .. model .. ' with medium reasoning'
    end
  end
  wait_for(function()
    for _, message in ipairs(messages) do
      if message:find(diagnostic, 1, true) then return true end
    end
    return false
  end)
  assert(not chat.acp_connection:is_connected())
  assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
  vim.cmd('qa!')
  return
end
wait_for(function() return chat.acp_connection and chat.acp_connection:is_connected() end)
local scenario = vim.env.ACP_SCENARIO
if scenario == 'finish-cleanup' then
  local state = require('agent_config_planner_state')
  local function opened()
    local target = assert(module.new())
    wait_for(function() return target.acp_connection and target.acp_connection:is_connected() end)
    return target, { workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, adapter = target.adapter.name,
      session = target.acp_connection.session_id }
  end
  local default_identity = { workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, adapter = chat.adapter.name,
    session = chat.acp_connection.session_id }
  local idle, idle_identity = opened()
  local second, second_identity = opened()
  local third, third_identity = opened()
  local drafted, drafted_identity = opened()
  local queued, queued_identity = opened()
  local typed, typed_identity = opened()
  local body = vim.api.nvim_buf_get_lines(idle.bufnr, idle.header_line, -1, false)
  local rule = '> - <rules>' .. vim.env.HOME .. '/.claude/CLAUDE.md</rules>'
  assert(vim.trim(table.concat(body, '\n')) == '> Context:\n' .. rule, vim.inspect(body))
  -- Paste a verbatim copy of the rendered context into an empty composer.
  require('agent_config_input').clear(typed)
  vim.api.nvim_buf_set_lines(typed.bufnr, typed.header_line, -1, false, body)
  vim.api.nvim_buf_set_lines(drafted.bufnr, -1, -1, false, { '> unsaved draft' })
  local entry = { state = 'Failed', content = 'kept queue entry' }
  table.insert(queued._cockpit.queue, entry)
  local select, seen = vim.ui.select, {}
  -- One candidate, then a declined and a confirmed "all", then a retained Planner, then cancel.
  local choices = { idle_identity.session, 'all', 'No', 'all', 'Yes', drafted_identity.session }
  vim.ui.select = function(items, opts, callback)
    local wanted = table.remove(choices, 1)
    if type(items[1]) == 'string' then callback(wanted); return end
    local labels = {}
    for _, item in ipairs(items) do labels[item.all and 'all' or item.identity.session] = opts.format_item(item) end
    seen[#seen + 1] = labels
    for _, item in ipairs(items) do
      if (item.all and wanted == 'all') or (item.identity and item.identity.session == wanted) then callback(item); return end
    end
    callback(nil)
  end
  vim.api.nvim_set_current_win(chat.ui.winnr)
  keys('<Space>aF')
  assert(seen[1][idle_identity.session]:find('^candidate'), vim.inspect(seen[1]))
  wait_for(function() return #seen == 5 end)
  vim.ui.select = select
  assert(seen[1].all == 'all 4 listed candidates', vim.inspect(seen[1]))
  assert(seen[1][drafted_identity.session]:find('^deferred.*unsaved or active work'), vim.inspect(seen[1]))
  assert(seen[1][typed_identity.session]:find('^deferred.*unsaved or active work'), vim.inspect(seen[1]))
  assert(seen[1][queued_identity.session]:find('^deferred.*unsaved or active work'), vim.inspect(seen[1]))
  assert(seen[2][idle_identity.session] == nil and seen[2].all == 'all 3 listed candidates', vim.inspect(seen[2]))
  assert(seen[3].all == 'all 3 listed candidates', 'Declined confirmation must not clean anything')
  assert(seen[4].all == nil and seen[4][second_identity.session] == nil, vim.inspect(seen[4]))
  assert(state.get(default_identity) == 'done', 'Confirmed all must include the idle Default chat')
  for _, cleaned in ipairs({ { idle, idle_identity }, { second, second_identity }, { third, third_identity } }) do
    assert(state.get(cleaned[2]) == 'done', 'Selected candidate must be marked done')
    assert(not vim.api.nvim_tabpage_is_valid(cleaned[1]._cockpit.tab), 'Selected candidate tab must close')
  end
  for _, kept in ipairs({ { drafted, drafted_identity }, { queued, queued_identity }, { typed, typed_identity } }) do
    assert(state.get(kept[2]) == 'active', 'Retained Planner must stay active')
    assert(vim.api.nvim_tabpage_is_valid(kept[1]._cockpit.tab), 'Retained Planner tab must stay open')
  end
  assert(vim.api.nvim_buf_get_lines(drafted.bufnr, -2, -1, false)[1] == '> unsaved draft')
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(typed.bufnr, typed.header_line, -1, false), body))
  assert(queued._cockpit.queue[1] == entry)
  assert(table.concat(messages, '\n'):find('Planner retained: open tab: unsaved or active work', 1, true))
  queued._cockpit.queue = {}
  vim.cmd('qa!')
  return
end
if scenario:find('finish-', 1, true) == 1 then
  local other = scenario == 'finish-last' and chat or assert(module.new())
  wait_for(function() return other.acp_connection and other.acp_connection:is_connected() end)
  local tab = other._cockpit.tab
  local plan = vim.api.nvim_win_get_buf(other._cockpit.editor)
  local state = require('agent_config_planner_state')
  local identity = { workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, adapter = other.adapter.name,
    session = other.acp_connection.session_id }
  vim.api.nvim_set_current_win(other.ui.winnr)
  if scenario == 'finish-failure' then
    state.set = function() error('fixture save failure') end
  elseif scenario == 'finish-view' then
    vim.cmd('vnew')
    vim.api.nvim_buf_set_lines(0, 0, -1, false, { 'unsaved other view' })
    vim.api.nvim_set_current_win(other.ui.winnr)
  elseif scenario == 'finish-protect' then
    vim.api.nvim_buf_set_lines(other.bufnr, other.header_line, -1, false, { 'unsaved draft' })
  end
  keys('<Space>af')
  if scenario == 'finish-last' then
    assert(not vim.api.nvim_win_is_valid(other.ui.winnr), 'Last Planner chat window must close')
    assert(vim.api.nvim_win_is_valid(plan_window) and state.get(identity) == 'done')
  elseif scenario == 'finish-success' then
    wait_for(function() return not vim.api.nvim_tabpage_is_valid(tab) end)
    assert(state.get(identity) == 'done')
    assert(vim.api.nvim_tabpage_is_valid(chat._cockpit.tab) and vim.api.nvim_buf_is_valid(chat.bufnr))
    assert(vim.api.nvim_buf_is_valid(plan))
  else
    assert(vim.api.nvim_tabpage_is_valid(tab), 'Failure or unsaved draft must retain layout')
    assert(state.get(identity) == (scenario == 'finish-failure' and 'active' or 'done'))
    if scenario == 'finish-view' then
      assert(vim.api.nvim_buf_get_lines(vim.api.nvim_win_get_buf(vim.api.nvim_tabpage_list_wins(tab)[1]), 0, -1, false)[1] == 'unsaved other view')
    elseif scenario == 'finish-protect' then
      assert(vim.api.nvim_buf_get_lines(other.bufnr, other.header_line, -1, false)[1] == 'unsaved draft')
    end
  end
  vim.cmd('qa!')
  return
end
if panel_checks then
  panel_checks.check(module, chat, wait_for)
  vim.cmd('qa!')
  return
end
if scenario == 'model-resume' then
  if chat.adapter.name == 'codex' then
    assert(chat.acp_connection:get_models().currentModelId == model)
    assert(chat.acp_connection:_find_config_option('thought_level').currentValue == 'medium')
  end
  local message = { role = 'user', content = 'Check resumed orchestrator configuration' }
  chat:add_message(message)
  chat:add_buf_message(message)
  chat:submit({ auto_submit = true })
  wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 and not chat.current_request end)
  vim.cmd('qa!')
  return
end
local function tab_spinner(target)
  local number = vim.api.nvim_tabpage_get_number(target._cockpit.tab)
  local label = assert(module.tabline():match('%%' .. number .. 'T(.-)%%T'))
  return label:match(' ([|/%-\\]+) $')
end
if scenario == 'message-boundaries' then
  local previous = 'Previous workspace question\n## Me\n```markdown\n## Assistant\n```\nStill same message'
  dofile(vim.env.TASK_ROOT .. '/tests/ocp_input_history.lua')(chat, previous, previous)
end
if scenario == 'improve' then
  vim.api.nvim_set_current_win(chat.ui.winnr)
  vim.api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { 'improve agent-config' })
  keys('<C-s>')
  wait_for(function() return not chat.current_request end)
  vim.api.nvim_set_current_win(plan_window)
  local plan = vim.api.nvim_get_current_buf()
  local lines = { '# Notes', '## Project', '```agent-target', 'path: ' .. vim.env.TASK_REPO,
    'push: deny', '```', '', '- unrelated task', '## No target' }
  vim.api.nvim_buf_set_lines(plan, 0, -1, false, lines)
  local function improve(row)
    vim.api.nvim_win_set_cursor(0, { row, 0 })
    keys('<C-s>')
  end
  improve(9)
  assert(#vim.api.nvim_list_tabpages() == 1)
  improve(2)
  assert(#vim.api.nvim_list_tabpages() == 2, "Expected section Planner")
  local target = assert(module.open())
  assert(target ~= chat)
  vim.api.nvim_buf_set_lines(target.bufnr, target.header_line, -1, false, { 'keep draft' })
  improve(4)
  improve(7)
  improve(8)
  wait_for(function() return not target.current_request and #target._cockpit.queue == 0 end)
  assert(require('agent_config_input').message(target).content == 'keep draft')
  assert(vim.bo[plan].modified)
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(plan, 2, -1, false), vim.list_slice(lines, 3)))
  vim.cmd('qa!')
  return
end
if scenario == 'approval' then
  dofile(vim.env.TASK_ROOT .. '/tests/ocp_approval.lua')
  vim.cmd('qa!')
  return
end
if scenario:find('steering-', 1, true) == 1 then
  dofile(vim.env.TASK_ROOT .. '/tests/ocp_queue_steering.lua')(module, chat, wait_for, messages)
  vim.cmd('qa!')
  return
end
if scenario == 'next-message' then
  dofile(vim.env.TASK_ROOT .. '/tests/ocp_next_message.lua')
  vim.cmd('qa!')
  return
end
if scenario == 'tab-usage' then
  dofile(vim.env.TASK_ROOT .. '/tests/ocp_usage.lua')(module, chat, wait_for)
  vim.cmd('qa!')
  return
end
if scenario == 'tab-bob-usage' then
  dofile(vim.env.TASK_ROOT .. '/tests/ocp_bob_usage.lua')(module, chat, wait_for)
  vim.cmd('qa!')
  return
end
if tab_checks then
  tab_checks.check(module, chat, keys, wait_for)
  vim.cmd('qa!')
  return
end
if scenario:find('section-navigation-', 1, true) == 1 then
  dofile(vim.env.TASK_ROOT .. '/tests/ocp_section_navigation.lua')(module, chat, keys, wait_for)
  vim.cmd('qa!')
  return
end
if scenario == 'live-input' then
  dofile(vim.env.TASK_ROOT .. '/tests/ocp_live_input.lua')
  vim.cmd('qa!')
  return
end
if scenario == 'actions' and vim.env.TASK_ACTION_CASE == 'navigation' then
  dofile(vim.env.TASK_ROOT .. '/tests/ocp_action_navigation.lua')(chat, module, keys, wait_for)
  vim.cmd('qa!')
  return
end
if scenario == 'actions' then
  dofile(vim.env.TASK_ROOT .. '/tests/' .. (vim.env.TASK_ACTION_CASE == 'waiting' and 'ocp_action_waiting.lua' or vim.env.TASK_ACTION_CASE == 'choices' and 'ocp_action_choices.lua' or 'ocp_actions.lua'))
  vim.cmd('qa!')
  return
end
if scenario == 'worker-logs' then
  dofile(vim.env.TASK_ROOT .. '/tests/ocp_worker_logs.lua')
  vim.cmd('qa!')
  return
end
if scenario:find('restart-', 1, true) == 1 then
  local plan = vim.api.nvim_win_get_buf(plan_window)
  if scenario == 'restart-resume' and vim.env.TASK_PLANNER_STATES then
    local ids = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_BASE .. '/expected-sections'), '\n'))
    local restored = {}
    for _, tab in ipairs(vim.api.nvim_list_tabpages()) do
      vim.api.nvim_set_current_tabpage(tab)
      local target = module.open()
      wait_for(function() return target.acp_connection:is_connected() end)
      local id = target.acp_connection.session_id
      assert(not restored[id], 'Duplicate Planner session')
      restored[id] = table.concat(vim.api.nvim_buf_get_lines(target.bufnr, 0, -1, false), '\n')
    end
    assert(not restored.previous and not restored[ids[4]], 'Done Planners must not reopen automatically')
    for _, id in ipairs({ ids[1], ids[2], ids[3] }) do
      assert(restored[id] and restored[id]:find('Previous workspace answer ' .. id, 1, true), 'Active history missing')
    end
    local replacement = module.route(plan, 6, 6)
    wait_for(function() return replacement.acp_connection:is_connected() end)
    assert(replacement.acp_connection.session_id ~= ids[4], 'A done section needs a new routed session')
    local identity = { workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, adapter = chat.adapter.name, session = ids[4] }
    local state = require('agent_config_planner_state')
    assert(state.get(identity) == 'done')
    local select = vim.ui.select
    vim.ui.select = function(items, _, callback)
      for _, item in ipairs(items) do
        if type(item) == 'table' and item.identity.session == ids[4] then callback(item); return end
        if item == 'active' then callback(item); return end
      end
      error('Planner state selection missing')
    end
    module.planners()
    vim.ui.select = select
    assert(state.get(identity) == 'active', 'Review must restore active state')
    local reopened = module.focus_origin(identity)
    wait_for(function() return reopened.acp_connection:is_connected() end)
    assert(reopened.acp_connection.session_id == ids[4])
    assert(table.concat(vim.api.nvim_buf_get_lines(reopened.bufnr, 0, -1, false), '\n'):find('Previous workspace answer ' .. ids[4], 1, true))
    vim.cmd('qa!')
    return
  end
  if scenario == 'restart-resume' then
    local prior = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_BASE .. '/expected-sections'), '\n'))
    local restored = {}
    for _, tab in ipairs(vim.api.nvim_list_tabpages()) do
      vim.api.nvim_set_current_tabpage(tab)
      local target = module.open()
      wait_for(function() return target.acp_connection:is_connected() end)
      left_layout(target)
      assert(not restored[target.acp_connection.session_id], 'A session must not be opened twice')
      restored[target.acp_connection.session_id] = table.concat(vim.api.nvim_buf_get_lines(target.bufnr, 0, -1, false), '\n')
    end
    for _, id in ipairs(prior) do
      assert(restored[id] and restored[id]:find('Previous workspace question ' .. id, 1, true) and
        restored[id]:find('Previous workspace answer ' .. id, 1, true), 'Restore exact history before routing')
    end
    if vim.env.TASK_MULTIPLE_PLANNERS then
      local history = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_BASE .. '/history-' .. prior[4] .. '.json'), '\n'))
      assert(history.prompt:find('Selected text:\nFirst', 1, true), 'Actual ad selection must reach the successor')
      assert(restored[prior[4]]:find('First', 1, true) and restored[prior[4]]:find(history.answer, 1, true),
        'Restore the selected input and its successor answer')
    end
    vim.api.nvim_set_current_win(plan_window)
  end
  if scenario == 'restart-create' then
    vim.api.nvim_buf_set_lines(plan, 0, -1, false, { '## Parent', 'Direct', '### Alpha', 'First', '### Beta', 'Second' })
    vim.cmd('write')
  else
    vim.cmd('edit!')
  end
  local prior = scenario ~= 'restart-create' and vim.json.decode(table.concat(
    vim.fn.readfile(vim.env.TASK_BASE .. '/expected-sections'), '\n')) or nil
  local ids = {}
  for _, row in ipairs({ 2, 4, 6 }) do
    local target = module.route(plan, row, row)
    left_layout(target)
    if scenario == 'restart-failure' then
      wait_for(function()
        for _, message in ipairs(messages) do
          if message:find('no fallback', 1, true) then return true end
        end
      end)
      assert(not target.acp_connection:is_connected(), 'Failed resume must not create a replacement')
      vim.cmd('qa!')
      return
    end
    wait_for(function() return target.acp_connection:is_connected() end)
    local id = target.acp_connection.session_id
    assert(id ~= chat.acp_connection.session_id, 'Default must not resume a section session')
    table.insert(ids, id)
    local labels = prior and { 'Renamed Parent', 'Renamed Parent_Renamed Beta', 'Renamed Parent_Renamed Alpha' } or
      { 'Parent', 'Parent_Alpha', 'Parent_Beta' }
    assert(target._cockpit.label == labels[row / 2], 'Restore heading labels with exact conversations')
    assert(module.route(plan, row, row) == target, 'Reuse direct and nested heading conversations')
    if prior then
      -- The second lifetime has renamed the parent and reordered/renamed its children.
      assert(id == prior[row == 2 and 1 or row == 4 and 3 or (vim.env.TASK_MULTIPLE_PLANNERS and 4 or 2)], 'Section identity changed after restart')
      assert(table.concat(vim.api.nvim_buf_get_lines(target.bufnr, 0, -1, false), '\n'):find(
        'Previous workspace answer ' .. id, 1, true), 'Restore corresponding history')
    end
    vim.api.nvim_buf_set_lines(target.bufnr, target.header_line, -1, false, { 'Draft ' .. id })
  end
  assert(ids[1] ~= ids[2] and ids[1] ~= ids[3] and ids[2] ~= ids[3],
    'Parent default and child sections must retain distinct sessions')
  local first = module.route(plan, 2, 2)
  assert(vim.api.nvim_buf_get_lines(first.bufnr, first.header_line, -1, false)[1] == 'Draft ' .. ids[1])
  if not prior and vim.env.TASK_MULTIPLE_PLANNERS then
    local original = module.route(plan, 4, 4)
    local original_draft = vim.api.nvim_buf_get_lines(original.bufnr, original.header_line, -1, false)
    vim.env.AGENT_CONFIG_DELEGATE_CONFIRM = '0'
    vim.api.nvim_set_current_win(original._cockpit.editor)
    vim.api.nvim_win_set_cursor(0, { 4, 0 })
    local getcharstr = vim.fn.getcharstr
    vim.fn.getcharstr = function() return '\r' end
    keys('V<Space>ad')
    vim.fn.getcharstr = getcharstr
    local successor
    wait_for(function()
      successor = module.route(plan, 4, 4)
      return successor ~= original and successor.acp_connection:is_connected()
    end)
    wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 and
      not successor.current_request and #successor._cockpit.queue == 0 end)
    assert(vim.deep_equal(vim.api.nvim_buf_get_lines(original.bufnr, original.header_line, -1, false), original_draft),
      'Clear-and-delegate must preserve the original Planner draft')
    assert(original.acp_connection.session_id == ids[2])
    table.insert(ids, successor.acp_connection.session_id)
    local ledger = vim.json.decode(table.concat(vim.fn.readfile(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/planner-ledger.json'), '\n'))
    local comments = {}
    for _, item in ipairs(ledger.planners) do comments[item.session] = item._comment end
    assert(comments[ids[4]] == 'Parent / Alpha', 'New Planner must record its section title')
  end
  if not prior then
    vim.fn.writefile({ vim.json.encode(ids) }, vim.env.TASK_BASE .. '/expected-sections')
    if vim.env.TASK_PLANNER_STATES then
      local state = require('agent_config_planner_state')
      for _, id in ipairs({ chat.acp_connection.session_id, ids[4] }) do
        local identity = { workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, adapter = chat.adapter.name, session = id }
        local target = module.focus_origin(identity)
        vim.api.nvim_set_current_win(target.ui.winnr)
        keys('<Space>af')
        assert(state.get(identity) == 'done', 'OCP finish must mark the exact Planner done')
      end
    end
    local lines = vim.api.nvim_buf_get_lines(plan, 0, -1, false)
    vim.api.nvim_buf_set_lines(plan, 0, -1, false, {
      lines[1]:gsub('Parent', 'Renamed Parent'), lines[2],
      lines[5]:gsub('Beta', 'Renamed Beta'), lines[6], lines[3]:gsub('Alpha', 'Renamed Alpha'), lines[4],
      '- [ ] Assigned <!-- agent-task:' .. string.rep('a', 32) .. ' -->',
    })
    vim.api.nvim_buf_call(plan, function() vim.cmd('write') end)
  else
    assert(module.tabline():find('Renamed', 1, true))
    if vim.env.TASK_MULTIPLE_PLANNERS then
      assert(module.tabline():find('Sort options #17', 1, true), module.tabline())
    end
  end
  if scenario == 'restart-create' then
    if not vim.api.nvim_win_is_valid(plan_window) then
      plan_window = first._cockpit.editor
    end
    vim.api.nvim_set_current_win(plan_window)
    vim.cmd('close')
    vim.wait(1000, function() return false end)
    error('Closing plan must exit before restoring saved section sessions')
  end
  vim.cmd('qa!')
  return
end
if scenario == 'message-boundaries' then
  local ns = vim.api.nvim_get_namespaces().AgentCockpitInput
  local all = vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false)
  local marks = vim.api.nvim_buf_get_extmarks(chat.bufnr, ns, 0, -1, { details = true })
  assert(#marks == 3, 'Markdown in messages must not create role sections: ' .. vim.inspect(marks))
  assert(marks[1][2] == 0 and marks[1][4].end_row == 9, vim.inspect(marks))
  assert(marks[2][2] == chat.header_line - 1)
  vim.api.nvim_buf_set_lines(chat.bufnr, 3, 4, false, { 'corrupt history' })
  vim.wait(30, function() return false end)
  assert(vim.deep_equal(all, vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false)))
  local text = { 'Draft', '## Me', '```markdown', '## Assistant', '```', 'End of draft' }
  vim.api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, text)
  vim.api.nvim_set_current_win(chat.ui.winnr)
  keys('<C-s>')
  wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 and not chat.current_request end)
  local sent = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
  assert(sent == table.concat(text, '\n'), 'Message Markdown must stay literal: ' .. sent)
  vim.cmd('qa!')
  return
end
if scenario == 'tabs' then
  vim.env.AGENT_CONFIG_DELEGATE_CONFIRM = '1'
  local first_tab = vim.api.nvim_get_current_tabpage()
  local plan = vim.api.nvim_win_get_buf(plan_window)
  local function draft(target, text)
    vim.api.nvim_buf_set_lines(target.bufnr, target.header_line, -1, false, { text })
  end
  draft(chat, 'First unsent draft')
  local section_lines = { '## Parent', '```agent-target', 'path: ' .. vim.env.TASK_REPO,
    'branch: feat/task', '```', '### UI', 'before 日本語 after', 'second line' }
  vim.api.nvim_buf_set_lines(plan, 0, -1, false, section_lines)
  local second = assert(module.route(plan, 7, 7))
  local parent = assert(module.route(plan, 2, 5))
  assert(parent ~= chat and parent ~= second and parent._cockpit.label == 'Parent')
  assert(module.route(plan, 1, 1) == parent, 'Direct level-2 selections reuse its default')
  assert(second._cockpit.label == 'Parent_UI')
  assert(module.tabline():find(' Parent_UI %T', 1, true), 'Display hierarchy without identity suffix')
  left_layout(second)
  local registered = vim.api.nvim_buf_get_lines(plan, 0, -1, false)
  assert(registered[6]:find('<!-- ocp:', 1, true))
  assert(vim.bo[plan].modified, 'Registration must preserve unsaved changes')
  assert(module.route(plan, 7, 7) == second, 'Repeated selection reuses the section')
  registered[6] = registered[6]:gsub('UI', 'Renamed')
  registered[1] = registered[1]:gsub('Parent', 'New Parent')
  table.insert(registered, 6, 'Intro before moved section')
  vim.api.nvim_buf_set_lines(plan, 0, -1, false, registered)
  vim.api.nvim_exec_autocmds('TextChanged', { buffer = plan })
  assert(parent._cockpit.label == 'New Parent', 'Track level-2 renames without replacing its conversation')
  assert(second._cockpit.label == 'New Parent_Renamed', 'Refresh parent and child renames without routing')
  assert(module.tabline():find(' New Parent_Renamed %T', 1, true))
  assert(module.route(plan, 8, 8) == second, 'Rename/move must preserve conversation')
  assert(module.tabline():find('Renamed', 1, true))
  local second_tab = vim.api.nvim_get_current_tabpage()
  local second_editor = vim.api.nvim_get_current_win()
  assert(vim.api.nvim_win_get_buf(second_editor) == plan, 'Tabs must share one plan buffer')
  wait_for(function() return second.acp_connection:is_connected() end)
  assert(chat.acp_connection.session_id == 'previous')
  assert(second.acp_connection.session_id ~= 'previous')
  draft(second, 'Second unsent draft')
  vim.api.nvim_set_current_tabpage(first_tab)
  assert(vim.api.nvim_buf_get_lines(chat.bufnr, -2, -1, false)[1] == 'First unsent draft')
  vim.api.nvim_set_current_win(chat.ui.winnr)
  keys('<C-s>')
  wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 end)
  assert(chat.current_request)
  vim.api.nvim_set_current_tabpage(second_tab)
  assert(vim.api.nvim_buf_get_lines(second.bufnr, -2, -1, false)[1] == 'Second unsent draft')
  assert(tab_spinner(chat), 'Running background tab must have a spinner')
  assert(not tab_spinner(second) and not tab_spinner(parent), 'Idle tabs must not spin')
  local frame = tab_spinner(chat)
  -- A hidden chat window must not stop its conversation tab animation.
  vim.api.nvim_win_set_buf(chat.ui.winnr, plan)
  wait_for(function() return tab_spinner(chat) ~= frame end)
  vim.api.nvim_win_set_buf(chat.ui.winnr, chat.bufnr)
  editor = second_editor
  vim.api.nvim_set_current_win(second_editor)
  local source_lines = registered
  vim.api.nvim_win_set_cursor(0, { 8, 0 })
  keys('VgD')
  wait_for(preview)
  local review = vim.api.nvim_get_current_buf()
  assert(table.concat(vim.api.nvim_buf_get_lines(review, 0, -1, false), '\n'):find(second.acp_connection.session_id, 1, true))
  -- A pending review cannot redirect to a newly active tab.
  local yes = vim.fn.maparg('y', 'n', false, true).callback
  vim.api.nvim_set_current_tabpage(first_tab)
  yes()
  assert(messages[#messages]:find('review again', 1, true))
  vim.api.nvim_set_current_tabpage(second_tab)
  vim.api.nvim_set_current_win(second_editor)
  vim.api.nvim_win_set_cursor(0, { 8, 0 })
  keys('VgD')
  wait_for(preview)
  keys('y')
  wait_for(function() return second.current_request end)
  assert(tab_spinner(chat) and tab_spinner(second), 'Concurrent conversations must both spin')
  local focus = vim.api.nvim_get_current_win()
  local cursor = vim.api.nvim_win_get_cursor(focus)
  local first_frame, second_frame = tab_spinner(chat), tab_spinner(second)
  wait_for(function() return tab_spinner(chat) ~= first_frame and tab_spinner(second) ~= second_frame end)
  assert(vim.api.nvim_get_current_win() == focus and
    vim.deep_equal(cursor, vim.api.nvim_win_get_cursor(focus)), 'Animation must preserve focus and cursor')
  vim.fn.writefile({}, vim.env.TASK_BASE .. '/release-second')
  wait_for(function()
    local text = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
    return text:find(source_lines[8], 1, true) and not second.current_request
  end)
  assert(chat.current_request, 'Second conversation must run while first is pending')
  assert(tab_spinner(chat) and not tab_spinner(second), 'Completion must stop only its own spinner')
  assert(vim.api.nvim_buf_get_lines(second.bufnr, -2, -1, false)[1] == 'Second unsent draft',
    vim.inspect(vim.api.nvim_buf_get_lines(second.bufnr, 0, -1, false)))
  local before = vim.api.nvim_buf_get_lines(second.bufnr, 0, -1, false)
  vim.fn.writefile({ 'release' }, vim.env.TASK_BASE .. '/release-previous')
  wait_for(function() return not chat.current_request end)
  assert(not tab_spinner(chat) and not tab_spinner(second), 'Background completion must clear its spinner')
  assert(vim.api.nvim_get_current_tabpage() == second_tab, 'Background response must not switch tabs')
  assert(vim.deep_equal(before, vim.api.nvim_buf_get_lines(second.bufnr, 0, -1, false)), 'Response leakage')
  assert(table.concat(vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n'):find('Only first conversation answer', 1, true))
  assert(module.route(plan, 1, 1) == parent, 'Parent rename retains its default conversation')
  local all_notes = vim.api.nvim_buf_get_lines(plan, 0, -1, false)
  table.insert(all_notes, '# Outside')
  table.insert(all_notes, 'Outside content')
  table.insert(all_notes, '### Renamed')
  table.insert(all_notes, 'Other same-name section')
  vim.api.nvim_buf_set_lines(plan, 0, -1, false, all_notes)
  vim.api.nvim_set_current_win(second_editor)
  vim.api.nvim_win_set_cursor(0, { #all_notes - 1, 0 })
  keys('VgD')
  prompt('### Renamed') -- The newly assigned marker is not part of this selection.
  keys('n')
  assert(module.route(plan, #all_notes - 2, #all_notes - 2) == chat, 'Outside headings retains workspace default')
  local third = module.route(plan, #all_notes, #all_notes)
  left_layout(third)
  wait_for(function() return third.acp_connection:is_connected() end)
  assert(third ~= second and third.acp_connection.session_id ~= second.acp_connection.session_id)
  assert(module.route(plan, 8, 8) == second)
  assert(vim.api.nvim_buf_get_lines(second.bufnr, -2, -1, false)[1] == 'Second unsent draft')
  local notes = vim.api.nvim_buf_get_lines(plan, 0, -1, false)
  vim.cmd('CockpitNew')
  local manual = module.open()
  left_layout(manual)
  wait_for(function() return manual.acp_connection:is_connected() end)
  assert(manual.acp_connection.session_id ~= third.acp_connection.session_id)
  assert(vim.api.nvim_win_get_buf(manual._cockpit.editor) == plan)
  assert(vim.deep_equal(notes, vim.api.nvim_buf_get_lines(plan, 0, -1, false)))
  vim.cmd('qa!')
  return
end
if scenario:find('input-protection', 1, true) == 1 then
  vim.api.nvim_set_current_win(chat.ui.winnr)
  local function lines() return vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false) end
  local function settle() vim.wait(30, function() return false end) end
  local original = lines()
  local heading = chat.header_line
  assert(original[heading]:find('## Me', 1, true), vim.inspect(original))
  local function unchanged(command, row)
    vim.api.nvim_win_set_cursor(0, { row or 1, 0 })
    keys(command)
    settle()
    assert(vim.deep_equal(lines(), original), command .. ' changed protected text: ' .. vim.inspect(lines()))
  end
  unchanged('dd')
  unchanged('x', 3) -- body of the historical sent ## Me section
  unchanged('dG')
  unchanged('dd', heading)
  unchanged('iBROKEN<Esc>', heading)
  unchanged('VGd', heading)
  unchanged('dgg', #original)

  vim.api.nvim_win_set_cursor(0, { heading + 1, 0 })
  keys('iDraft 日本語<CR>second line<Esc>')
  settle()
  local draft = lines()
  assert(table.concat(draft, '\n'):find('Draft 日本語\nsecond line', 1, true))
  keys('dd')
  settle()
  assert(not table.concat(lines(), '\n'):find('second line', 1, true), 'Input dd must work')
  keys('u')
  settle()
  assert(vim.deep_equal(lines(), draft), 'Input undo must work')
  original = draft
  unchanged('i<BS><Esc>', heading + 1)
  unchanged('vggd', #draft)
  vim.api.nvim_win_set_cursor(0, { heading + 1, 0 })
  keys('dG')
  settle()
  assert(#lines() == heading + 1 and lines()[heading + 1] == '', 'Allow deleting the whole draft')
  keys('u')
  settle()
  assert(vim.deep_equal(lines(), draft), 'Undo must restore a cleared draft: ' .. vim.inspect(lines()) .. ' expected ' .. vim.inspect(draft))
  -- Even before a scheduled rollback, a programmatic update must see intact history.
  vim.cmd('normal! ggdd')
  vim.api.nvim_set_current_win(plan_window)
  chat:update_buf_line(3, 'Updated historical question')
  assert(vim.api.nvim_get_current_win() == plan_window, 'Background updates must keep editor focus')
  vim.api.nvim_set_current_win(chat.ui.winnr)
  settle()
  original[3] = 'Updated historical question'
  assert(vim.deep_equal(lines(), original), 'Log update must preserve input and undo rejected deletion')
  local ns = vim.api.nvim_get_namespaces().AgentCockpitInput
  local marks = vim.api.nvim_buf_get_extmarks(chat.bufnr, ns, 0, -1, { details = true })
  assert(#marks == 3, vim.inspect(marks))
  assert(marks[1][2] == 0 and marks[1][4].hl_group == 'AgentCockpitMe')
  assert(marks[1][4].end_row == 4, 'Historical Me must end at actual assistant boundary')
  assert(marks[2][2] == heading - 1 and marks[2][4].hl_group == 'AgentCockpitMe')
  assert(marks[2][4].end_row == #original and marks[2][4].hl_eol)
  assert(marks[3][4].virt_text[1][1]:find('input', 1, true))
  local me = vim.api.nvim_get_hl(0, { name = 'AgentCockpitMe' })
  assert(me.bg == 0x383838 and me.fg == 0xd8d8d8)
  -- Submit immediately after another forbidden edit, exercising the parser boundary.
  vim.cmd('normal! ggdd')
  keys('<C-s>')
  wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 and not chat.current_request end)
  local logged = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
  assert(logged == 'Draft 日本語\nsecond line', logged)
  if scenario == 'input-protection' then
    assert(table.concat(lines(), '\n'):find('New protected answer', 1, true))
  end
  original = lines()
  unchanged('dd', heading + 2) -- the just-sent body is now history
  vim.api.nvim_win_set_cursor(0, { #original, 0 })
  keys('iNext draft<Esc>')
  settle()
  assert(lines()[#lines()] == 'Next draft', vim.inspect(lines()))
  vim.cmd('qa!')
  return
end
if scenario == 'editor-prefix' then
  -- A partial leader sequence must not toggle the chat and close the cockpit.
  keys('<Space>a')
  vim.wait(50, function() return false end)
  assert(vim.api.nvim_win_is_valid(plan_window) and vim.api.nvim_win_is_valid(chat.ui.winnr))
  local completed = false
  vim.keymap.set('n', '<Space>aX', function() completed = true end)
  keys('<Space>aX')
  assert(completed, 'The complete editor mapping must run')
  vim.fn.writefile({ 'completed' }, vim.env.TASK_BASE .. '/prefix-completed')
  vim.cmd('qa!')
  return
end
if scenario:find('reset', 1, true) == 1 or scenario:find('login', 1, true) == 1 then
  vim.api.nvim_set_current_win(chat.ui.winnr)
  for _, key in ipairs({ '<Space>ac', '<Space>al' }) do
    local mapping = vim.fn.maparg(key, 'n', false, true)
    assert(mapping.buffer == 1 and type(mapping.callback) == 'function')
  end
  -- Both operations must refuse while a response is in flight.
  chat.current_request = {}
  keys('<Space>ac<Space>al')
  assert(messages[#messages]:find('ACP is busy', 1, true))
  chat.current_request = nil
  if scenario:find('reset', 1, true) == 1 then
    -- A real submitted plan identity must outlive both chat clear paths.
    local plan = vim.api.nvim_win_get_buf(plan_window)
    local lines = { '# Target', '```agent-target', 'path: ' .. vim.env.TASK_REPO, '```', '- selected', '  child' }
    vim.api.nvim_buf_set_lines(plan, 0, -1, false, lines)
    -- Each scenario starts a fresh unnamed buffer at the same disposable path.
    vim.api.nvim_buf_call(plan, function() vim.cmd('write!') end)
    local function task_cli(action, data)
      local result = vim.system({ 'agent-task', action }, {
        text = true, stdin = data and vim.json.encode(data) or nil,
      }):wait()
      assert(result.code == 0, result.stdout .. result.stderr)
      return vim.json.decode(result.stdout)
    end
    local request = { lines = lines, source = vim.api.nvim_buf_get_name(plan),
      start = { 4, 0 }, ['end'] = { 5, 0 }, kind = 'line' }
    local reviewed = task_cli('prepare', { request = request })
    local selected = task_cli('send', { request = request, reviewed = reviewed, confirmed = true }).completion
    require('agent_config_plan').mark(request, selected)
    local records = task_cli('list')
    local saved = vim.fn.readfile(request.source)
    local url = 'https://example.org/docs?a=1&b=2#section'
    local link = { role = 'user', content = 'Read ' .. url }
    chat:add_message(link)
    chat:add_buf_message(link)
    chat.context_items = { { id = 'link-context' } }
    local function conversation()
      return vim.deepcopy({ chat.acp_connection.session_id, chat.messages, chat.context_items,
        vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false) })
    end
    local before = conversation()
    assert(vim.fn.search('https://example.org', 'w') > 0)
    local opened, original_open = {}, vim.ui.open
    vim.ui.open = function(path) table.insert(opened, path) end
    vim.cmd([[emenu PopUp.Open\ in\ web\ browser]])
    vim.ui.open = original_open
    local intact = vim.deep_equal(before, conversation())
    assert(vim.deep_equal(opened, { url }) and intact,
      ('opened=%s intact=%s'):format(vim.inspect(opened), tostring(intact)))

    keys('<Space>ax')
    assert(not vim.inspect(chat.messages):find(url, 1, true) and #chat.context_items == 0)
    assert(not table.concat(vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n'):find(url, 1, true))
    assert(chat.acp_connection.session_id == 'previous')
    local old = { role = 'user', content = 'Old conversation secret' }
    chat:add_message(old)
    chat:add_buf_message(old)
    chat.context_items = { { id = 'old-context' } }
    local old_messages = vim.deepcopy(chat.messages)
    vim.cmd('lcd ' .. vim.fn.fnameescape(vim.env.TASK_REPO))
    keys('<Space>ac')
    wait_for(function() return not chat.current_request end)
    if scenario == 'reset-failure' then
      assert(chat.acp_connection.session_id == 'previous')
      assert(vim.deep_equal(chat.messages, old_messages) and #chat.context_items == 1)
      assert(messages[#messages]:find('clear failed', 1, true))
    else
      assert(chat.acp_connection.session_id == 'fresh', 'Reset must replace ACP session, bypassing latest-session resume')
      local directory = vim.fn.stdpath('state') .. '/agent-config/cockpit/defaults/' .. vim.fn.sha256(chat.adapter.name)
      local association = directory .. '/' .. vim.fn.sha256(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE) .. '.json'
      local saved = vim.json.decode(table.concat(vim.fn.readfile(association), '\n'))
      assert(saved.sessionId == 'fresh', 'Explicit reset must update the saved default route')
      assert(#chat.context_items == 0)
      assert(not vim.inspect(chat.messages):find('Old conversation secret', 1, true))
      assert(not table.concat(vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n'):find('Old conversation secret', 1, true))
      local message = { role = 'user', content = 'Fresh conversation question' }
      chat:add_message(message)
      chat:add_buf_message(message)
      chat:submit({ auto_submit = true })
      wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 and not chat.current_request end)
      local logged = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
      assert(logged:find('Fresh conversation question', 1, true))
      assert(not logged:find('Old conversation secret', 1, true))
    end
    assert(vim.deep_equal(task_cli('list'), records), 'Chat clear must preserve selection identity and records')
    assert(vim.deep_equal(vim.fn.readfile(request.source), saved), 'Chat clear must preserve saved plan marker')
  else
    local old_messages = vim.deepcopy(chat.messages)
    local selected = false
    if chat.adapter.name == 'claude_code' then
      vim.ui.select = function(items, opts, callback)
        selected = true
        assert(opts.format_item(items[2]) == 'Anthropic Console')
        callback(scenario ~= 'login-cancel' and items[2] or nil)
      end
    end
    keys('<Space>al')
    wait_for(function() return not chat.current_request end)
    assert(chat.acp_connection.session_id == 'previous' and vim.deep_equal(chat.messages, old_messages))
    if scenario == 'login-cancel' then assert(selected, 'Claude must offer authentication choices') end
    if scenario ~= 'login-cancel' then
      local expected = scenario == 'login-unsupported' and 'does not advertise' or
        scenario == 'login-failure' and 'login failed' or
        chat.adapter.name == 'claude_code' and 'login terminal exited successfully' or 'authentication completed'
      assert(messages[#messages]:find(expected, 1, true), vim.inspect(messages))
    end
    if chat.adapter.name == 'claude_code' and scenario ~= 'login-unsupported' and scenario ~= 'login-cancel' then
      local terminal = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_BASE .. '/terminal'), '\n'))
      assert(terminal.cwd == vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE)
      assert(vim.deep_equal(terminal.args, scenario == 'login-remote' and { '--cli' } or
        { '--cli', 'auth', 'login', '--console' }), vim.inspect(terminal))
    else
      assert(vim.fn.filereadable(vim.env.TASK_BASE .. '/terminal') == 0)
    end
    assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0, 'Login must never send prompt text')
  end
  vim.cmd('qa!')
  return
end
if scenario == 'activity' or scenario == 'prompt-error' then
  vim.api.nvim_set_current_win(chat.ui.winnr)
  -- Put enough history above the request to reproduce submission from the top.
  chat:add_buf_message({ role = 'llm', content = string.rep('history\n', 80) })
  keys('gg')
  local queue_before = vim.deepcopy(chat._cockpit.queue)
  local message = { role = 'user', content = 'Show activity and output' }
  chat:add_message(message)
  chat:add_buf_message(message)
  chat:submit({ auto_submit = true })
  assert(vim.wo[chat.ui.winnr].winbar:find(' | Thinking...', 1, true))
  local spinner = vim.wo[chat.ui.winnr].statusline
  assert(spinner == '%f |%r %= %l:%c', spinner)
  assert(tab_spinner(chat), 'Submission must start the tab spinner immediately')
  wait_for(function() return vim.wo[chat.ui.winnr].statusline ~= spinner end)
  assert(chat.ui:is_following(), 'Submission must show the bottom even for auto_submit')
  if scenario == 'prompt-error' then
    wait_for(function() return not chat.current_request end)
    assert(vim.wo[chat.ui.winnr].winbar == require('agent_config_usage').text(chat), 'Errors must clear activity')
    local requests = {}
    for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
      local request = vim.json.decode(line)
      if request.method == 'session/prompt' then table.insert(requests, request) end
    end
    assert(#requests == 1, 'Diagnostic must not resend the failed prompt')
    assert(vim.deep_equal(chat._cockpit.queue, queue_before), 'Diagnostics must preserve the queue')
    local log = assert(chat.acp_connection._rpc_log).path
    local expected = 'session/prompt (-32603): Internal error [request ID: ' .. requests[1].id ..
      '; local ACP log: ' .. log .. ']'
    local count = 0
    for _, notice in ipairs(messages) do
      if notice:find(expected, 1, true) then count = count + 1 end
    end
    assert(count == (chat.adapter.name == 'bob' and 1 or 0),
      'Keep exactly one correlated Bob prompt diagnostic: ' .. table.concat(messages, '\n'))
    local visible = table.concat(messages, '\n') .. '\n' ..
      table.concat(vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n')
    for _, private in ipairs({ 'PRIVATE_PROMPT_DATA', 'PRIVATE_UNRELATED_DATA', 'UNRELATED_RPC_ERROR',
        'Show activity and output', '"jsonrpc"', 'exception reason' }) do
      -- The user prompt belongs in chat, but never in a diagnostic notification.
      local output = private == 'Show activity and output' and table.concat(messages, '\n') or visible
      assert(not output:find(private, 1, true), 'Diagnostics must not expose ' .. private)
    end
    assert(table.concat(vim.fn.readfile(log), '\n'):find('PRIVATE_PROMPT_DATA', 1, true),
      'Use the actual per-connection local log, whose body stays private')
  else
    local function contains(text)
      return table.concat(vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n'):find(text, 1, true)
    end
    wait_for(function() return contains('output 79') end)
    assert(vim.wo[chat.ui.winnr].winbar:find(' | Processing...', 1, true), 'Streaming is still processing')
    assert(chat.ui:is_following(), 'Follow incoming output from the bottom')
    keys('gg')
    vim.cmd('redraw')
    assert(not chat.ui:is_following(), 'Control must start above the latest output')
    vim.fn.writefile({}, vim.env.TASK_BASE .. '/continue-1')
    wait_for(function() return contains('Second output') end)
    assert(chat.ui:is_following(), 'Incoming output must return to latest even after scrolling up')
    assert(vim.wo[chat.ui.winnr].winbar:find(' | Processing...', 1, true))
    vim.fn.writefile({}, vim.env.TASK_BASE .. '/continue-2')
    wait_for(function() return contains('Third output') and not chat.current_request end)
    assert(chat.ui:is_following() and vim.wo[chat.ui.winnr].winbar == require('agent_config_usage').text(chat))
  end
  assert(not tab_spinner(chat), 'Completion or error must clear the tab spinner')
  assert(vim.wo[chat.ui.winnr].statusline == '%f %m%r %= %l:%c', 'Restore original statusline')
  vim.cmd('qa!')
  return
end
if scenario == 'recovery-failed' or scenario == 'cancel-recovery' or scenario == 'execution-release' then
  vim.api.nvim_set_current_win(chat.ui.winnr)
  local function compose(content)
    vim.api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { content })
  end
  local function prompts()
    local result = {}
    for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
      local event = vim.json.decode(line)
      if event.method == 'session/prompt' then result[#result + 1] = event.params.prompt end
    end
    return result
  end
  if scenario == 'execution-release' then
    -- Keep the real prompt response and editor reset, omit the UI completion notification.
    local callbacks = chat.callbacks.on_completed
    chat.callbacks.on_completed = {}
    compose('First request')
    keys('<C-s>')
    local lease = assert(chat._cockpit.execution)
    local path = lease.origin .. '.actions/.execution'
    wait_for(function() return #prompts() == 1 and not chat.current_request and not chat.acp_connection._active_prompt end)
    chat.callbacks.on_completed = callbacks
    assert(not chat.tool_orchestrator and not chat._cockpit.sending and #chat._cockpit.queue == 0)
    if chat._cockpit.execution then
      assert(chat._cockpit.execution == lease and vim.json.decode(vim.fn.readfile(path)[1]).token == lease.token)
    end
    compose('Follow-up draft')
    chat._cockpit.handoff_staging = true
    keys('<C-s>')
    assert(#prompts() == 1 and not chat.current_request and require('agent_config_input').message(chat).content == 'Follow-up draft')
    chat._cockpit.handoff_staging = nil
    keys('<C-s>')
    assert(chat.current_request, table.concat(messages, '\n'))
    wait_for(function() return #prompts() == 2 and not chat.current_request end)
    assert(prompts()[2][1].text == 'Follow-up draft' and #prompts()[2] == 1)
    assert(not chat._cockpit.execution and vim.json.decode(vim.fn.readfile(path)[1]) == vim.NIL)
    vim.cmd('qa!')
    return
  end
  local failed_entry, active_entry
  local failures, completions = 0, 0
  if scenario == 'recovery-failed' then
    failed_entry = { prompt = 'Uncertain worker notification', content = 'Uncertain worker notification',
      adapter = chat.adapter, session = 'previous', state = 'Failed',
      error = 'Worker notification failed; inspect conversation and worker evidence before any manual resend' }
    table.insert(chat._cockpit.queue, failed_entry)
    assert(not chat.current_request and not chat._cockpit.sending and vim.bo[chat.bufnr].modifiable)
  else
    -- Deliver a queued entry so cancellation must fail, rather than complete, its notification.
    compose('Active request')
    chat._cockpit.sending = true
    table.insert(chat._cockpit.queue, { prompt = 'Block drain', state = 'Failed' })
    keys('<C-s>')
    table.remove(chat._cockpit.queue, 1)
    active_entry = chat._cockpit.queue[1]
    active_entry.claim = function() end
    active_entry.fail = function() failures = failures + 1 end
    active_entry.complete = function() completions = completions + 1 end
    chat._cockpit.sending = false
    wait_for(function() return chat.current_request and #prompts() == 1 end)
  end
  compose('Queued user input 日本語')
  keys('<C-s>')
  assert(#chat._cockpit.queue == 2)
  compose('Unsent draft 日本語')
  keys('i<C-c>')
  wait_for(function() return not chat.current_request and chat.status == '' end)
  assert(#chat._cockpit.queue == 0, 'Ctrl+C must release the failed/active head and queued input')
  assert(not chat._cockpit.sending and vim.bo[chat.bufnr].modifiable and vim.fn.mode() == 'n')
  assert(require('agent_config_input').message(chat).content == 'Unsent draft 日本語', 'Keep draft in Me')
  assert(not module.tabline():find('Queued', 1, true) and not module.tabline():find('Failed', 1, true))
  if active_entry then assert(failures == 1 and completions == 0, 'Cancellation must not acknowledge delivery') end
  vim.cmd('CockpitQueue')
  local recovered = table.concat(vim.api.nvim_buf_get_lines(0, 0, -1, false), '\n')
  assert(recovered:find('Cancelled', 1, true) and recovered:find('Queued user input 日本語', 1, true))
  if failed_entry then assert(recovered:find(failed_entry.error, 1, true), 'Keep uncertain delivery evidence') end
  vim.cmd('close')
  vim.api.nvim_set_current_win(chat.ui.winnr)
  keys('<C-c>') -- Repeated cancellation must retain the recoverable text.
  if active_entry then
    -- Neither local stop nor a different request's response proves cancellation.
    chat.acp_connection:handle_rpc_message(vim.json.encode({
      jsonrpc = '2.0', id = -999, result = { stopReason = 'end_turn' },
    }))
    keys('<C-s>')
    assert(not chat.current_request and #prompts() == 1 and chat._cockpit.execution,
      'Keep the execution fenced until the matching cancellation response')
    vim.fn.writefile({}, vim.env.TASK_BASE .. '/ack-cancel')
    wait_for(function() return not chat._cockpit.execution end)
  end
  compose('Fresh request after cancellation')
  keys('<C-s>')
  wait_for(function() return not chat.current_request and #prompts() == (active_entry and 2 or 1) end)
  local sent = prompts()
  assert(#sent == (active_entry and 2 or 1), 'Never resend cancelled requests')
  assert(#sent[#sent] == 1 and sent[#sent][1].text == 'Fresh request after cancellation', vim.inspect(sent))
  assert(#chat._cockpit.cancelled == 2)
  assert(chat._cockpit.cancelled[2].prompt == 'Queued user input 日本語')
  if active_entry then assert(failures == 1 and completions == 0) end
  assert(require('agent_config_input').message(chat) == nil, 'New send must finish with usable empty Me')
  vim.cmd('qa!')
  return
end
if vim.env.ACP_SCENARIO:find('cancel-', 1, true) == 1 then
  vim.api.nvim_set_current_win(chat.ui.winnr)
  local message = { role = 'user', content = 'Cancel this fake response' }
  chat:add_message(message)
  chat:add_buf_message(message)
  chat:submit({ auto_submit = true })
  assert(vim.wo[chat.ui.winnr].winbar:find(' | Thinking...', 1, true), 'Submission must show activity immediately')
  assert(tab_spinner(chat), 'Cancellation fixture must start with a spinning tab')
  wait_for(function() return chat.current_request and vim.fn.filereadable(vim.env.TASK_LOG) == 1 end)
  keys(vim.env.ACP_SCENARIO == 'cancel-insert' and 'i<C-c>' or '<C-c>')
  wait_for(function()
    return not chat.current_request and vim.fn.filereadable(vim.env.TASK_BASE .. '/cancelled') == 1
  end)
  assert(vim.api.nvim_buf_is_valid(chat.bufnr) and vim.api.nvim_win_is_valid(chat.ui.winnr))
  assert(not tab_spinner(chat), 'Cancellation must clear the tab spinner')
  assert(chat.acp_connection:is_connected() and chat.acp_connection.session_id == 'previous')
  assert(vim.fn.mode() == 'n' and vim.wo[chat.ui.winnr].winbar == require('agent_config_usage').text(chat))
  vim.cmd('qa!')
  return
end
if scenario:find('close-plan-tabs', 1, true) == 1 then
  local plan = vim.api.nvim_win_get_buf(plan_window)
  local targets = { chat, module.new(), module.new() }
  for _, target in ipairs(targets) do
    wait_for(function() return target.acp_connection:is_connected() end)
    local disconnect = target.acp_connection.disconnect
    target.acp_connection.disconnect = function(connection)
      target.test_disconnected = true
      return disconnect(connection)
    end
  end
  -- A human-only log view must not keep the plan instance alive.
  vim.cmd('botright new')
  vim.bo.buftype, vim.bo.bufhidden = 'nofile', 'wipe'
  vim.b.agent_config_human_only = true
  local selected = scenario:find('first', 1, true) and targets[1] or targets[3]
  vim.api.nvim_set_current_win(selected._cockpit.editor)
  if scenario:find('unsaved', 1, true) then
    local edited = plan
    if scenario:find('other', 1, true) then
      edited = vim.fn.bufadd(vim.env.TASK_BASE .. '/other.md')
      vim.fn.bufload(edited)
    end
    vim.api.nvim_buf_set_lines(edited, 0, -1, false, { 'Keep unsaved edits' })
    vim.cmd('close')
    local settled = false
    vim.schedule(function() settled = true end)
    wait_for(function() return settled end)
    assert(vim.bo[edited].modified, 'Cancel must preserve unsaved edits')
    assert(vim.api.nvim_buf_get_lines(edited, 0, -1, false)[1] == 'Keep unsaved edits')
    for _, target in ipairs(targets) do
      assert(not target.test_disconnected, 'Cancel must not disconnect ACP')
      assert(vim.api.nvim_buf_is_valid(target.bufnr) and target.acp_connection:is_connected(),
        'Cancel must leave every chat intact')
    end
    vim.api.nvim_buf_call(edited, function() vim.cmd('silent write') end)
    vim.api.nvim_set_current_win(targets[2]._cockpit.editor)
  end
  vim.api.nvim_create_autocmd('VimLeavePre', { callback = function()
    for _, target in ipairs(targets) do
      assert(target.test_disconnected, 'Exit must disconnect every ACP chat')
    end
    vim.fn.writefile({ 'closed' }, vim.env.TASK_BASE .. '/closed')
  end })
  vim.cmd('close')
  vim.wait(1000, function() return false end)
  error('Closing plan must exit all tabs and log views')
end
if vim.env.ACP_SCENARIO:find('close-', 1, true) == 1 then
  local disconnected = false
  local disconnect = chat.acp_connection.disconnect
  chat.acp_connection.disconnect = function(connection)
    disconnected = true
    return disconnect(connection)
  end
  vim.api.nvim_create_autocmd('VimLeavePre', { callback = function()
    if not scenario:find('close-plan', 1, true) then
      assert(not vim.api.nvim_buf_is_valid(chat.bufnr), 'Closing chat must remove its buffer')
    end
    assert(disconnected, 'Closing ACP must disconnect the agent')
    vim.fn.writefile({ 'closed' }, vim.env.TASK_BASE .. '/closed')
  end })
  local scenario = vim.env.ACP_SCENARIO
  vim.api.nvim_set_current_win(scenario:find('close-plan', 1, true) == 1 and plan_window or chat.ui.winnr)
  if scenario == 'close-acp-chat' then
    chat:close()
  else
    vim.cmd(scenario:find('-window', 1, true) and 'close' or 'quit')
  end
  vim.wait(1000, function() return false end)
  error('Closing either cockpit window must exit the cockpit')
end
if vim.env.ACP_SCENARIO == 'new' then
  assert(chat.acp_connection.session_id == 'first')
  assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
  vim.cmd('qa!')
  return
end
assert(chat.acp_connection.session_id == 'previous')
assert(table.concat(vim.api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n'):find('Previous workspace answer', 1, true))
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0, 'Opening must never send a prompt')
assert(module.open() == chat, 'Opening again must reuse the chat')
editor = vim.api.nvim_list_wins()[1]
for _, win in ipairs(vim.api.nvim_list_wins()) do
  if win == chat._cockpit.editor then editor = win end
end
vim.api.nvim_set_current_win(editor)
vim.fn.setreg('"', 'register stays')
vim.fn.setreg('a', 'named register stays')
local original, original_lines = source()
vim.api.nvim_win_set_cursor(0, { 6, 7 })
if scenario:find('clear-delegate-', 1, true) == 1 then
  dofile(vim.env.TASK_ROOT .. '/tests/clear_delegate_nvim.lua')(module, chat, original, keys, wait_for, messages)
  vim.cmd('qa!')
  return
end
if scenario:find('selection-timer-', 1, true) == 1 then
  dofile(vim.env.TASK_ROOT .. '/tests/selection_timer_nvim.lua')(module, chat, keys, wait_for, messages)
  vim.cmd('qa!')
  return
end
if scenario == 'owner-routing' then
  dofile(vim.env.TASK_ROOT .. '/tests/owner_routing_nvim.lua')(module, chat)
  vim.cmd('qa!')
  return
end
if scenario == 'plan-scope' then
  dofile(vim.env.TASK_ROOT .. '/tests/plan_scope_nvim.lua')(module, chat, keys, wait_for, editor)
  vim.cmd('qa!')
  return
end
if scenario == 'multi-plan' or scenario == 'multi-plan-dirty' then
  local handoff = require('agent_config_handoff')
  local original_call, submitted_targets = handoff.call, {}
  handoff.call = function(request)
    local result = original_call(request)
    if request.op == 'acquire' then
      submitted_targets[#submitted_targets + 1] = result.plan_targets ~= vim.NIL and result.plan_targets or {}
    end
    return result
  end
  vim.env.AGENT_CONFIG_DELEGATE_CONFIRM = nil
  keys('VgD')
  wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 end)
  assert(chat.current_request)
  vim.api.nvim_set_current_win(editor)
  local plan = vim.fn.bufadd(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md')
  vim.fn.bufload(plan)
  vim.api.nvim_win_set_buf(editor, plan)
  local existing = string.rep('a', 32)
  chat._cockpit.plan_task = existing
  local lines = { '# Tasks', '```agent-target', 'path: ' .. vim.env.TASK_REPO, '```',
    '- First', '- Second <!-- agent-task:' .. existing .. ' -->', '- Third' }
  vim.api.nvim_buf_set_lines(plan, 0, -1, false, lines)
  vim.cmd('write!')
  if scenario == 'multi-plan-dirty' then
    table.insert(lines, 'unsaved unrelated text')
    vim.api.nvim_buf_set_lines(plan, 0, -1, false, lines)
  end
  local disk = vim.fn.readfile(vim.api.nvim_buf_get_name(plan))
  vim.api.nvim_win_set_cursor(editor, { 5, 0 })
  keys('VjjgD')
  wait_for(function() return #chat._cockpit.queue == 2 and chat._cockpit.queue[2].state == 'Queued' end)
  assert(chat._cockpit.plan_task == nil, 'Multiple selected tasks must not identify a tab')
  local marked = vim.api.nvim_buf_get_lines(plan, 0, -1, false)
  local ids = {}
  for row = 5, 7 do
    local id = assert(marked[row]:match('agent%-task:([0-9a-f]+)'))
    assert(not ids[id], 'Separate owning bullets need separate IDs')
    ids[id] = true
    assert(chat._cockpit.queue[2].content:find(id, 1, true))
  end
  assert(marked[6] == lines[6], 'Existing marker must remain unchanged')
  if scenario == 'multi-plan-dirty' then
    assert(vim.bo[plan].modified and marked[8] == 'unsaved unrelated text')
    assert(vim.deep_equal(disk, vim.fn.readfile(vim.api.nvim_buf_get_name(plan))))
  else
    assert(not vim.bo[plan].modified)
    assert(vim.deep_equal(marked, vim.fn.readfile(vim.api.nvim_buf_get_name(plan))))
  end
  local payload = table.concat({ lines[5], lines[6], lines[7] }, '\n')
  assert(chat._cockpit.queue[2].content:find('Selected text:\n' .. payload, 1, true))
  vim.api.nvim_set_current_win(editor)
  vim.api.nvim_win_set_cursor(editor, { 5, 0 })
  keys('VjjgD')
  wait_for(function() return #chat._cockpit.queue == 3 and chat._cockpit.queue[3].state == 'Queued' end)
  assert(vim.deep_equal(marked, vim.api.nvim_buf_get_lines(plan, 0, -1, false)))
  assert(#vim.fn.glob(vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/*.json', false, true) == 3)
  vim.fn.writefile({ 'release' }, vim.env.TASK_BASE .. '/release-previous')
  wait_for(function() return #chat._cockpit.queue == 0 and not chat.current_request end)
  local prompts = {}
  for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
    local event = vim.json.decode(line)
    if event.method == 'session/prompt' then table.insert(prompts, vim.inspect(event.params.prompt)) end
  end
  assert(#prompts == 3)
  assert(#submitted_targets == 3 and #submitted_targets[1] == 0)
  for _, index in ipairs({ 2, 3 }) do
    assert(#submitted_targets[index] == 3, 'Selection IDs lost at execution lease boundary')
    for _, id in ipairs(submitted_targets[index]) do assert(ids[id]) end
  end
  for id in pairs(ids) do
    assert(prompts[2]:find(id, 1, true) and prompts[3]:find(id, 1, true))
  end
  vim.cmd('qa!')
  return
end
if scenario == 'request-queue' or scenario == 'request-rapid' or scenario:find('queue-', 1, true) == 1 then
  vim.env.AGENT_CONFIG_DELEGATE_CONFIRM = nil
  -- Hold an actual ACP prompt open before selecting two additional plan tasks.
  keys('VgD')
  wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 end)
  assert(chat.current_request)
  vim.api.nvim_set_current_win(editor)
  local plan = vim.fn.bufadd(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md')
  vim.fn.bufload(plan)
  vim.api.nvim_win_set_buf(editor, plan)
  vim.api.nvim_buf_set_lines(plan, 0, -1, false, {
    '# Tasks', '```agent-target', 'path: ' .. vim.env.TASK_REPO, '```', '- First queued task', '- Second queued task',
  })
  vim.cmd('write!')
  local system = vim.system
  if scenario == 'queue-cli-error' then
    vim.system = function(command, opts, callback)
      if command[2] == 'send' then
        callback({ code = 1, stdout = '{"error":"test CLI failure"}', stderr = '' })
        return {}
      end
      return system(command, opts, callback)
    end
  end
  for row = 5, 6 do
    vim.api.nvim_win_set_cursor(editor, { row, 0 })
    keys('VgD')
    if scenario ~= 'request-rapid' then wait_for(function()
      if scenario == 'queue-cli-error' then return chat._cockpit.queue[#chat._cockpit.queue].error end
      return vim.api.nvim_buf_get_lines(plan, row - 1, row, false)[1]:find('agent-task:', 1, true)
    end) end
  end
  if scenario == 'request-rapid' then
    vim.cmd('tabnew') -- Switch before either asynchronous registration finishes.
    wait_for(function()
      local lines = vim.api.nvim_buf_get_lines(plan, 4, 6, false)
      return lines[1]:find('agent-task:', 1, true) and lines[2]:find('agent-task:', 1, true)
    end)
  end
  assert(#chat._cockpit.queue == 3 and chat._cockpit.queue[1].state == 'Sending')
  assert(not module.tabline():find('Queued', 1, true), module.tabline())
  if scenario ~= 'queue-cli-error' then
    local saved = vim.fn.readfile(vim.api.nvim_buf_get_name(plan))
    local ids = {}
    for row = 5, 6 do
      local id = assert(saved[row]:match('agent%-task:([0-9a-f]+)'))
      assert(not ids[id], 'Distinct selected tasks must have distinct identities')
      ids[id] = true
      if row == 6 then assert(chat._cockpit.plan_task == id, 'Bind latest explicitly selected task to Planner') end
      local record = vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/' .. id .. '.json'
      local task = vim.json.decode(table.concat(vim.fn.readfile(record), '\n'))
      assert(task.id == id and task.source == vim.api.nvim_buf_get_name(plan))
    end
    if scenario == 'request-queue' then
      local id = assert(saved[6]:match('agent%-task:([0-9a-f]+)'))
      assert(module.tabline():find(id:sub(1, 8), 1, true), 'Show the selected task ID')
      vim.api.nvim_buf_set_lines(plan, 6, 6, false, { 'unsaved edit' })
      vim.cmd('tabnew')
      vim.api.nvim_set_current_tabpage(chat._cockpit.tab)
      assert(vim.api.nvim_win_get_cursor(editor)[1] == 6, 'Tab switch opens selected task')
      assert(vim.bo[plan].modified and vim.api.nvim_buf_get_lines(plan, 6, 7, false)[1] == 'unsaved edit',
        'Tab switch preserves unsaved edits')
    end
    assert(#vim.fn.glob(vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/*.json', false, true) == 2,
      'Ordinary prose must not create a speculative task identity')
  end
  vim.system = system
  if scenario == 'queue-submit-error' then chat.submit = function() error('test submit failure') end end
  if scenario == 'queue-session-change' then chat.acp_connection.session_id = 'changed' end
  -- Delivery must not redirect to the active tab or steal focus.
  vim.cmd('tabnew')
  local other_tab = vim.api.nvim_get_current_tabpage()
  vim.fn.writefile({ 'release' }, vim.env.TASK_BASE .. '/release-previous')
  if scenario ~= 'request-queue' and scenario ~= 'request-rapid' then
    wait_for(function() return chat._cockpit.queue[1].error and not chat.current_request end)
    assert(#chat._cockpit.queue == 2)
    assert(not module.tabline():find('Failed', 1, true))
  else
    wait_for(function() return #chat._cockpit.queue == 0 and not chat.current_request end)
  end
  assert(vim.api.nvim_get_current_tabpage() == other_tab)
  local prompts = {}
  for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
    local event = vim.json.decode(line)
    if event.method == 'session/prompt' then table.insert(prompts, vim.inspect(event.params.prompt)) end
  end
  if scenario ~= 'request-queue' and scenario ~= 'request-rapid' then
    assert(#prompts == (scenario == 'queue-acp-error' and 2 or 1), vim.inspect(prompts))
    vim.api.nvim_set_current_tabpage(chat._cockpit.tab)
    vim.cmd('CockpitQueue')
    local shown = table.concat(vim.api.nvim_buf_get_lines(0, 0, -1, false), '\n')
    assert(shown:find('Failed', 1, true) and shown:find('First queued task', 1, true) and shown:find('Second queued task', 1, true))
    vim.wait(150, function() return false end)
    assert(#chat._cockpit.queue == 2)
    vim.cmd('qa!')
    return
  end
  assert(#prompts == 3, vim.inspect(prompts))
  assert(prompts[2]:find('First queued task', 1, true) and prompts[3]:find('Second queued task', 1, true))
  vim.wait(150, function() return false end)
  assert(#chat._cockpit.queue == 0)
  vim.cmd('qa!')
  return
end
if scenario:find('auto-send', 1, true) == 1 then
  vim.env.AGENT_CONFIG_DELEGATE_CONFIRM = scenario == 'auto-send-zero' and '0' or nil
  vim.keymap.set('x', '<Space>ad', module.visual)
  keys('vll<Space>ad')
  wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 end)
  wait_for(function() return not chat.current_request end)
  assert(not preview(), 'Default submission must skip the confirmation buffer')
  local logged = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
  assert(logged:find('Selected text:\n日本語\n\nOCP worker notification origin:', 1, true),
    'Send exactly the selected text')
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(original, 0, -1, false), original_lines))
  assert(vim.fn.getreg('"') == 'register stays' and vim.fn.getreg('a') == 'named register stays')
  vim.cmd('qa!')
  return
end
vim.env.AGENT_CONFIG_DELEGATE_CONFIRM = '1'
keys('vllgD')
prompt('日本語')
keys('no')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
assert(vim.deep_equal(vim.api.nvim_buf_get_lines(original, 0, -1, false), original_lines))
assert(vim.fn.getreg('"') == 'register stays' and vim.fn.getreg('a') == 'named register stays')
-- Reverse and exclusive selections use Neovim's region semantics.
source()
vim.o.selection = 'exclusive'
vim.api.nvim_win_set_cursor(0, { 6, 16 })
keys('vhhhgD')
prompt('日本語')
keys('<Esc>')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
vim.o.selection = 'inclusive'
source()
vim.api.nvim_buf_set_lines(0, 5, 6, false, { 'é suffix' })
vim.api.nvim_win_set_cursor(0, { 6, 0 })
keys('vgD')
prompt('é')
keys('<C-c>')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
source()
vim.api.nvim_win_set_cursor(0, { 6, 0 })
keys('<C-v>jgD')
assert(messages[#messages]:find('block selection is unsupported', 1, true))
keys('<Esc>')
-- Line selection from an unsaved buffer, snapshot remains fixed after edits.
original = source()
-- No target block: use the cockpit workspace independently of :pwd.
vim.api.nvim_buf_set_lines(original, 1, 5, false, {})
vim.ui.input = function(_, callback) callback('feat/default-task') end
vim.api.nvim_buf_set_name(original, vim.env.TASK_ROOT .. '/unsaved-test-note.md')
vim.cmd('lcd ' .. vim.fn.fnameescape(vim.env.TASK_REPO))
vim.api.nvim_win_set_cursor(0, { 2, 0 })
keys('VjgD')
prompt('before 日本語 after\nsecond line')
assert(table.concat(vim.api.nvim_buf_get_lines(0, 0, -1, false), '\n'):find('Path: ' .. vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, 1, true))
vim.cmd('lcd ' .. vim.fn.fnameescape(vim.env.TASK_ROOT))
vim.api.nvim_buf_set_lines(original, 1, 3, false, { 'changed after review' })
keys('<CR>')
wait_for(function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 end)
wait_for(function() return not chat.current_request end)
local logged = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
assert(not logged:find('Previous workspace', 1, true), 'Resumed history must not be resent')
assert(logged:find('Selected text:\nbefore 日本語 after\nsecond line\n\nOCP worker notification origin:', 1, true))
assert(logged:find(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, 1, true))
vim.fn.delete(vim.env.TASK_LOG)
-- Reject the unsupported session field before review or submission.
source()
vim.api.nvim_buf_set_lines(0, 2, 4, false, { 'session: 2' })
vim.api.nvim_win_set_cursor(0, { 5, 0 })
keys('VgD')
wait_for(function() return messages[#messages]:find('Malformed agent-target field at line 3', 1, true) end)
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
-- Missing branch is left to the orchestration conversation, never prompted here.
local asked = 0
vim.ui.input = function() asked = asked + 1 end
source()
vim.api.nvim_buf_set_lines(0, 3, 4, false, {})
vim.api.nvim_win_set_cursor(0, { 6, 0 })
keys('VgD')
prompt('second line')
assert(asked == 0)
keys('n')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
-- Ctrl+C also invalidates a selection queued for CLI revalidation, before ACP
-- has created a request handle. A late CLI result must not submit afterward.
source()
vim.api.nvim_win_set_cursor(0, { 6, 0 })
keys('VgD')
prompt('before 日本語 after')
local system, pending = vim.system, nil
vim.system = function(command, opts, callback)
  assert(command[2] == 'send')
  pending = callback
  return {}
end
keys('y')
assert(pending, 'Submission must reach revalidation')
vim.api.nvim_set_current_win(chat.ui.winnr)
keys('<C-c>')
pending({ code = 0, stdout = vim.json.encode({ content = 'Cancelled queued selection' }), stderr = '' })
vim.wait(50, function() return false end)
vim.system = system
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0, 'Cancelled submission must never reach ACP')
assert(not chat.current_request)
-- A busy or changed ACP session must not receive a reviewed selection.
source()
vim.api.nvim_win_set_cursor(0, { 6, 0 })
keys('VgD')
prompt('before 日本語 after')
chat.current_request = {}
keys('y')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
chat.current_request = nil
source()
vim.api.nvim_win_set_cursor(0, { 6, 0 })
keys('VgD')
prompt('before 日本語 after')
chat.acp_connection.session_id = 'changed'
keys('y')
assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0)
assert(messages[#messages]:find('session changed', 1, true))
vim.cmd('qa!')
