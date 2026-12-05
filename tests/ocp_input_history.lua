-- Exercise actual Insert-mode arrow input against the installed ACP composer.
return function(chat, newest, oldest)
  local api = vim.api
  api.nvim_set_current_win(chat.ui.winnr)
  local body = chat.header_line
  local prefix = api.nvim_buf_get_lines(chat.bufnr, 0, body, false)
  local draft = { 'Unsent 日本語', '', 'last draft line' }
  api.nvim_buf_set_lines(chat.bufnr, body, -1, false, draft)
  local observations = {}
  vim.keymap.set('i', '<F12>', function()
    observations[#observations + 1] = {
      lines = api.nvim_buf_get_lines(chat.bufnr, chat.header_line, -1, false),
      cursor = api.nvim_win_get_cursor(0), mode = vim.fn.mode(),
    }
  end, { buffer = chat.bufnr })
  vim.keymap.set('i', '<F11>', function()
    api.nvim_win_set_cursor(0, { api.nvim_buf_line_count(chat.bufnr), 0 })
  end, { buffer = chat.bufnr })
  local function keys(value)
    api.nvim_feedkeys(api.nvim_replace_termcodes(value, true, false, true), 'xt', false)
  end
  api.nvim_win_set_cursor(0, { body + 2, 0 })
  keys('i<Up><F12><Down><F12><Esc>')
  assert(observations[1].cursor[1] == body + 1, 'Ordinary Up inside multiline input')
  assert(observations[2].cursor[1] == body + 2, 'Ordinary Down inside multiline input')
  assert(vim.deep_equal(observations[2].lines, draft))
  observations = {}
  api.nvim_win_set_cursor(0, { body + 1, 3 })
  keys('i<Up><F12><Up><F12><F11><Down><F12><F11><Down><F12><Esc>')
  assert(table.concat(observations[1].lines, '\n') == newest,
    'First Up must recall the newest sent message: ' .. vim.inspect(observations))
  assert(table.concat(observations[2].lines, '\n') == oldest, vim.inspect(observations))
  if newest ~= oldest then
    assert(table.concat(observations[3].lines, '\n') == newest)
  end
  local restored = observations[newest == oldest and 3 or 4]
  assert(vim.deep_equal(restored.lines, draft), 'Down after newest must restore the exact draft')
  assert(vim.deep_equal(restored.cursor, { body + 1, 3 }), 'Restore original draft cursor')
  assert(restored.mode == 'i', 'History recall must stay in Insert mode')
  assert(vim.deep_equal(api.nvim_buf_get_lines(chat.bufnr, 0, body, false), prefix), 'Keep transcript protected')
  api.nvim_win_set_cursor(0, { body + 1, 0 })
  keys('<Up>')
  assert(api.nvim_win_get_cursor(0)[1] == body, 'Normal Up must navigate the transcript')
  assert(vim.deep_equal(api.nvim_buf_get_lines(chat.bufnr, body, -1, false), draft))
  vim.keymap.del('i', '<F12>', { buffer = chat.bufnr })
  vim.keymap.del('i', '<F11>', { buffer = chat.bufnr })
  api.nvim_buf_set_lines(chat.bufnr, body, -1, false, { '' })
  api.nvim_win_set_cursor(0, { body + 1, 0 })
  keys('i<Up><Esc>')
  api.nvim_win_set_cursor(0, { api.nvim_buf_line_count(chat.bufnr), 0 })
  keys('i<Down><Esc>')
  assert(vim.deep_equal(api.nvim_buf_get_lines(chat.bufnr, body, -1, false), { '' }), 'Restore empty draft')
end
