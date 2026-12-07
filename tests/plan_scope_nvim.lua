return function(module, chat, keys, wait_for, editor)
  local base = vim.env.TASK_BASE
  local origin = require('agent_config_progress').origin(chat)
  local update, character = string.rep('a', 32), string.rep('b', 32)
  local function configure(n, cases, hold)
    vim.fn.writefile({ vim.json.encode({ origin = origin, cases = cases or {}, hold = hold }) }, base .. '/scope-' .. n .. '.json')
  end
  local function done(n)
    wait_for(function() return vim.fn.filereadable(base .. '/scope-done-' .. n) == 1 end)
    local result = vim.json.decode(table.concat(vim.fn.readfile(base .. '/scope-done-' .. n), '\n'))
    assert(not result.error, result.error)
  end
  local function idle(n)
    done(n)
    wait_for(function() return not chat.current_request and #chat._cockpit.queue == 0 end)
  end
  local function me(text)
    vim.api.nvim_set_current_win(chat.ui.winnr)
    vim.api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { text })
    chat:submit()
  end
  local plan = vim.fn.bufadd(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md')
  vim.fn.bufload(plan)
  vim.api.nvim_set_current_win(editor)
  vim.api.nvim_win_set_buf(editor, plan)
  vim.api.nvim_buf_set_lines(plan, 0, -1, false, {
    '# Tasks', '```agent-target', 'path: ' .. vim.env.TASK_REPO, '```',
    '- dev→ts Update <!-- agent-task:' .. update .. ' -->',
    '- Character UI <!-- agent-task:' .. character .. ' -->',
  })
  vim.cmd('write!')
  local function select(row)
    vim.api.nvim_set_current_win(editor)
    vim.api.nvim_win_set_cursor(editor, { row, 0 })
    keys('VgD')
  end
  configure(1)
  select(5)
  idle(1)
  configure(2, {}, true)
  me('Character UI worker の状況について')
  done(2)
  configure(3)
  me('feat/story-character-detail-ui はどのブランチ？')
  configure(4, { { reject = true }, { reject = true, targets = { character } } })
  me('実装を開始して')
  assert(#chat._cockpit.queue == 2)
  -- Also run against old editors: absence of this command must not hide the
  -- actual later-turn launch failure in the control.
  if module.scope then module.scope('chat') end -- Busy scope changes must be refused.
  vim.fn.writefile({}, base .. '/scope-release-2')
  idle(4)
  configure(5, { { reject = true }, { reject = true, targets = { character } },
    { reject = false, targets = { update } } })
  me('実装を開始して')
  idle(5)
  vim.cmd('CockpitScope chat')
  configure(6, { { reject = false } })
  me('Independent plain chat delegation')
  idle(6)
  configure(7)
  select(6)
  idle(7)
  configure(8, { { reject = true, targets = { update } }, { reject = false, targets = { character } } })
  me('Implement the newly selected Character UI')
  idle(8)
  -- System work has no inherited target but does not erase the human scope.
  configure(9, { { reject = false } })
  module.enqueue(chat, 'System continuation fixture', chat.acp_connection.session_id)
  idle(9)
  configure(10, { { reject = true }, { reject = false, targets = { character } } })
  me('Continue selected work')
  idle(10)
  keys('<Space>ac')
  wait_for(function() return chat.acp_connection.session_id == 'fresh' and not chat.current_request end)
  origin = require('agent_config_progress').origin(chat)
  configure(11, { { reject = false } })
  me('Independent work in reset conversation')
  idle(11)
end
