return function(module, first, wait_for)
  local function bar(chat) return vim.wo[chat.ui.winnr].winbar end
  local expected = 'Ctx: 123 tok (last request; limit unavailable) | Cost: 1.25 Bobcoins | Coins: unavailable'
  wait_for(function() return bar(first):find(expected, 1, true) end)
  assert(require('agent_config_usage').pressure(first) == nil, 'DB history must not trigger handoff')
  local second = module.new()
  wait_for(function() return bar(second):find('Cost: 2.5 Bobcoins', 1, true) end)
  assert(bar(first):find('Cost: 1.25 Bobcoins', 1, true), 'Separate exact task snapshots')
  for _, chat in ipairs({ first, second, first, second }) do
    vim.api.nvim_set_current_tabpage(chat._cockpit.tab)
    assert(bar(chat):find(chat == first and 'Cost: 1.25 Bobcoins' or 'Cost: 2.5 Bobcoins', 1, true))
  end
  -- Update only the selected root task; completion must replace its snapshot.
  local changed = vim.system({ 'python3', '-c', [[
import json, os, sqlite3
with sqlite3.connect(os.path.join(os.environ['HOME'], '.bob/db/bob.db')) as db:
    db.execute('UPDATE tasks SET costs = ? WHERE id = ?', (json.dumps({'cost': 3}), 'previous'))
    db.execute('UPDATE messages SET data = ? WHERE id = ?',
               (json.dumps({'_meta': {'spend': {'contextTokens': 20}}}), 'previous2'))
]] }):wait()
  assert(changed.code == 0, changed.stderr)
  first:dispatch('on_completed', { status = 'success' })
  wait_for(function() return bar(first):find('Ctx: 20 tok', 1, true) and bar(first):find('Cost: 3 Bobcoins', 1, true) end)
  assert(bar(second):find('Cost: 2.5 Bobcoins', 1, true))
  local focus = vim.api.nvim_get_current_win()
  first:dispatch('on_completed', { status = 'success' })
  first.acp_connection.session_id = 'missing-session'
  first:clear()
  vim.wait(200, function() return false end, 10)
  assert(bar(first):find('Ctx: unavailable | Cost: unavailable', 1, true), 'Discard read from pre-reset task')
  assert(vim.api.nvim_get_current_win() == focus, 'DB read must not change focus')
end
