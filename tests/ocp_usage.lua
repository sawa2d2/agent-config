return function(module, first, wait_for)
  local api = vim.api
  local function bar(chat) return vim.wo[chat.ui.winnr].winbar end
  local function update(chat, data, session)
    chat.acp_connection:handle_incoming_request_or_notification({ method = 'session/update',
      params = { sessionId = session or chat.acp_connection.session_id,
        update = vim.tbl_extend('force', { sessionUpdate = 'usage_update' }, data) } })
  end
  assert(bar(first):find('Ctx: 123/1000 tok | Cost: 0.25 USD', 1, true),
    'Restore usage sent by ACP before session/load returns')
  local second = module.new()
  wait_for(function() return second.acp_connection:is_connected() end)
  assert(bar(second):find('Ctx: unavailable | Cost: unavailable', 1, true))
  if first.adapter.name == 'bob' then assert(bar(first):find('Coins: unavailable', 1, true)) end
  api.nvim_set_current_win(second._cockpit.editor)
  local focus, layout = api.nvim_get_current_win(), vim.fn.winlayout()
  local cursor = api.nvim_win_get_cursor(focus)
  update(first, { used = 400, size = 2000, cost = { amount = 1.5, currency = 'credits' } })
  update(second, { used = 0, size = 500, cost = { amount = 0, currency = 'USD' } })
  assert(bar(first):find('Ctx: 400/2000 tok | Cost: 1.5 credits', 1, true))
  assert(bar(second):find('Ctx: 0/500 tok | Cost: 0 USD', 1, true))
  assert(api.nvim_get_current_win() == focus and vim.deep_equal(layout, vim.fn.winlayout()))
  assert(vim.deep_equal(cursor, api.nvim_win_get_cursor(focus)))
  update(first, { used = 999, size = 1000 }, 'foreign-session')
  for _, chat in ipairs({ first, second, first, second }) do
    api.nvim_set_current_tabpage(chat._cockpit.tab)
    assert(bar(chat):find(chat == first and '400/2000' or '0/500', 1, true))
  end
  -- A later snapshot replaces context (including compaction), never adds it.
  update(first, { used = 20, size = 2000 })
  assert(bar(first):find('Ctx: 20/2000 tok | Cost: unavailable', 1, true))
  update(first, { used = vim.NIL, size = 2000, cost = { amount = 1 } })
  assert(bar(first):find('Ctx: unavailable | Cost: unavailable', 1, true))
  update(first, { used = 20, size = 2000, cost = { amount = 1, currency = '%{oops}' } })
  assert(bar(first):find('1 %%{oops}', 1, true), 'Escape provider text')
  first.acp_connection.session_id = 'reset-session'
  first:clear()
  assert(bar(first):find('Ctx: unavailable | Cost: unavailable', 1, true), 'Reset must clear old usage')
end
