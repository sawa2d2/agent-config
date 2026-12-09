return function(first, second, buffer, window)
  local api = vim.api
  local permission = require('codecompanion.interactions.chat.acp.handler').new(first)
  local answers = {}
  local title = 'Fixture command permission'
  permission:handle_permission_request({ id = 987, tool_call = { kind = 'execute', title = title },
    options = { { kind = 'allow_once', optionId = 'once-99' }, { kind = 'reject_once', optionId = 'deny-31' } },
    respond = function(id, cancelled) table.insert(answers, { id = id, cancelled = cancelled }) end })
  local function row(needle)
    for i, line in ipairs(api.nvim_buf_get_lines(buffer, 0, -1, false)) do
      if line:find(needle, 1, true) then return i end
    end
  end
  local function open(needle, key)
    assert(vim.wait(4000, function() return row(needle) end), 'Action Required missing live prompt: ' .. needle)
    api.nvim_set_current_tabpage(second._cockpit.tab)
    api.nvim_set_current_win(window)
    api.nvim_win_set_cursor(window, { row(needle), 0 })
    api.nvim_feedkeys(api.nvim_replace_termcodes(key or '<CR>', true, false, true), 'xt', false)
  end
  assert(table.concat(api.nvim_buf_get_lines(first.bufnr, 0, -1, false), '\n'):find(title, 1, true))
  local original = vim.ui.select
  local menu, done, menu_prompt
  vim.ui.select = function(items, opts, cb)
    menu_prompt = opts.prompt
    menu, done = {}, function(i) cb(i and items[i], i) end
    for _, item in ipairs(items) do table.insert(menu, opts.format_item and opts.format_item(item) or item) end
  end
  open(title, '<Space>')
  assert(api.nvim_get_current_win() == first.ui.winnr and not menu and #answers == 0)
  assert(row('P [Prompt]') and row('Space: open Planner tab'))
  open(title)
  assert(vim.deep_equal(menu, { 'Accept', 'Reject', 'Cancel' }), vim.inspect(menu))
  done(nil)
  assert(#answers == 0)
  open(title)
  local session = first.acp_connection.session_id
  first.acp_connection.session_id = 'wrong-recipient'
  done(1)
  first.acp_connection.session_id = session
  assert(#answers == 0)
  open(title)
  done(2); done(1)
  assert(vim.deep_equal(answers, { { id = 'deny-31', cancelled = false } }))
  local question = require('codecompanion.interactions.chat.helpers.question_prompt')
  local function ask(chat, prompt, options, multi)
    question.ask(chat, { index = 1, total = 1, question = { question = prompt, options = options, multiSelect = multi },
      callback = function(answer) table.insert(answers, { chat = chat.bufnr, answer = answer }) end })
  end
  local choices = { { label = 'CSV' }, { label = 'JSON' } }
  ask(first, 'Which format?', choices)
  ask(second, 'Another format?', choices)
  open('Which format?')
  local stale = done
  api.nvim_buf_call(first.bufnr, function() vim.fn.maparg('gs', 'n', false, true).callback() end)
  ask(first, 'Replacement format?', choices)
  stale(1)
  assert(#answers == 2 and answers[2].chat == first.bufnr and answers[2].answer == nil)
  open('Replacement format?')
  assert(menu[2] == 'JSON')
  done(2); done(1)
  assert(#answers == 3 and answers[3].chat == first.bufnr and answers[3].answer == 'JSON')
  open('Another format?')
  assert(menu[1] == 'CSV')
  done(1)
  assert(#answers == 4 and answers[4].chat == second.bufnr and answers[4].answer == 'CSV')
  ask(first, 'Pick formats', choices, true)
  open('Pick formats')
  assert(menu_prompt == "Include 'CSV'?" and vim.deep_equal(menu, { 'Yes', 'No', 'Skip this question' }))
  done(2); done(2)
  open('Pick formats')
  assert(menu_prompt == "Include 'JSON'?")
  done(1)
  assert(#answers == 5 and answers[5].answer == 'JSON')
  ask(first, 'Custom format?', {})
  local input, submit = vim.ui.input
  vim.ui.input = function(_, cb) submit = cb end
  open('Custom format?')
  done(1)
  submit(nil)
  assert(#answers == 5)
  open('Custom format?')
  done(1)
  first.acp_connection.session_id = 'wrong-recipient'
  submit('Wrong')
  first.acp_connection.session_id = session
  assert(#answers == 5)
  open('Custom format?')
  done(1)
  submit('Parquet'); submit('Duplicate')
  assert(#answers == 6 and answers[6].answer == 'Parquet')
  vim.ui.input = input
  permission:handle_permission_request({ id = 988, tool_call = { title = 'Cancel permission' },
    options = {}, respond = function(id, cancelled) table.insert(answers, { id = id, cancelled = cancelled }) end })
  open('Cancel permission')
  assert(vim.deep_equal(menu, { 'Cancel' }))
  done(1)
  assert(#answers == 7 and answers[7].cancelled and not answers[7].id)

  -- Use the default Neovim picker for the actual wire request.
  vim.ui.select = original
  require('agent_config_delegate').enqueue(first, 'Exercise fixture permission', session)
  assert(vim.wait(5000, function() return row('Wire permission') end))
  api.nvim_set_current_win(window)
  api.nvim_win_set_cursor(window, { row('Wire permission'), 0 })
  api.nvim_feedkeys(api.nvim_replace_termcodes('<CR>2<CR>', true, false, true), 'xt', false)
  assert(vim.wait(5000, function() return not first.current_request end))
  assert(vim.fn.filereadable(vim.env.TASK_BASE .. '/wire-permission') == 1)

  assert(#vim.fn.glob(vim.env.AGENT_APPROVAL_DIR .. '/*', false, true) == 0)
end
