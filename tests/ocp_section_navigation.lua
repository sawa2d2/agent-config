return function(module, default, keys, wait_for)
  local api = vim.api
  local plan = api.nvim_win_get_buf(default._cockpit.editor)
  api.nvim_buf_set_lines(plan, 0, -1, false, {
    '# Plan', 'outside', '## Parent', 'parent body', '### Child', 'child body',
    '## Unopened <!-- ocp:unopened -->', 'missing route', '## Unregistered', 'unmarked body',
  })
  local parent = module.route(plan, 4, 4)
  local child = module.route(plan, 6, 6)
  local manual = module.new()
  for _, target in ipairs({ parent, child, manual }) do
    wait_for(function() return target.acp_connection:is_connected() end)
  end
  local before = api.nvim_buf_get_lines(plan, 0, -1, false)
  local writes = 0
  api.nvim_create_autocmd('BufWritePost', { buffer = plan, callback = function() writes = writes + 1 end })
  local function move(row, col)
    api.nvim_win_set_cursor(0, { row, col or 0 })
    api.nvim_exec_autocmds('CursorMoved', { buffer = plan })
  end
  local function position(target, row, col)
    assert(api.nvim_get_current_tabpage() == target._cockpit.tab, 'Expected matching section tab')
    assert(api.nvim_get_current_win() == target._cockpit.editor, 'Keep plan focus')
    assert(vim.deep_equal(api.nvim_win_get_cursor(0), { row, col or 0 }), 'Keep destination row/column')
  end
  if vim.env.ACP_SCENARIO == 'section-navigation-cursor' then
    api.nvim_set_current_win(manual._cockpit.editor)
    move(2)
    move(4, 3)
    position(parent, 4, 3)
    -- A delayed cursor event from tab activation must not snap back to a heading.
    api.nvim_exec_autocmds('CursorMoved', { buffer = plan })
    position(parent, 4, 3)
    keys('2j')
    api.nvim_exec_autocmds('CursorMoved', { buffer = plan })
    position(child, 6, 3)
    -- Normal movement returns to Default Planner without an explicit selection.
    keys('4k')
    api.nvim_exec_autocmds('CursorMoved', { buffer = plan })
    position(default, 2, 3)
    move(6, 3)
    position(child, 6, 3)
    move(8, 2)
    position(child, 8, 2)
    move(10, 1)
    position(child, 10, 1)
    -- Unowned Markdown uses the existing Default Planner even before an explicit selection.
    move(2, 3)
    position(default, 2, 3)
    keys('v')
    move(4, 2)
    position(default, 4, 2)
    assert(vim.fn.mode() == 'v', 'Preserve visual selection')
    keys('<Esc>')
    -- Exercise the callback during a real insert-mode mapping.
    local inserted = false
    vim.keymap.set('i', '<F6>', function()
      assert(vim.fn.mode() == 'i')
      api.nvim_win_set_cursor(0, { 6, 0 })
      api.nvim_exec_autocmds('CursorMovedI', { buffer = plan })
      api.nvim_exec_autocmds('TabEnter', {})
      position(default, 6)
      assert(vim.fn.mode() == 'i', 'Keep insert mode')
      inserted = true
    end)
    keys('i<F6><Esc>')
    assert(inserted)
    api.nvim_exec_autocmds('CursorMoved', { buffer = plan })
    position(default, 6)
  else
    local id = string.rep('a', 32)
    api.nvim_buf_set_lines(plan, 3, 4, false, { '- task <!-- agent-task:' .. id .. ' -->' })
    parent._cockpit.plan_task = id
    assert(module.tabline():find(id:sub(1, 8), 1, true), 'Show short selected task ID')
    vim.cmd('tabnext ' .. api.nvim_tabpage_get_number(parent._cockpit.tab))
    position(parent, 4)
    assert(vim.bo[plan].modified, 'Keep unsaved task edits')
    api.nvim_buf_set_lines(plan, 4, 4, false, { '- duplicate <!-- agent-task:' .. id .. ' -->' })
    api.nvim_set_current_tabpage(manual._cockpit.tab)
    api.nvim_set_current_tabpage(parent._cockpit.tab)
    position(parent, 3)
    api.nvim_buf_set_lines(plan, 4, 5, false, {})
    api.nvim_buf_set_lines(plan, 3, 4, false, { '- task without marker' })
    api.nvim_set_current_tabpage(manual._cockpit.tab)
    api.nvim_set_current_tabpage(parent._cockpit.tab)
    position(parent, 3)
    parent._cockpit.plan_task = nil
    api.nvim_set_current_tabpage(manual._cockpit.tab)
    vim.cmd('tabnext ' .. api.nvim_tabpage_get_number(parent._cockpit.tab))
    position(parent, 3)
    local lines = api.nvim_buf_get_lines(plan, 0, -1, false)
    api.nvim_buf_set_lines(plan, 0, -1, false, {
      lines[1], lines[2], lines[5]:gsub('Child', 'Renamed'), lines[6], lines[3], lines[4],
      lines[7], lines[8], lines[9], lines[10],
    })
    api.nvim_set_current_tabpage(child._cockpit.tab)
    position(child, 3)
    api.nvim_exec_autocmds('CursorMoved', { buffer = plan })
    position(child, 3)
    api.nvim_win_set_cursor(parent._cockpit.editor, { 6, 2 })
    assert(module.route(plan, 6, 6) == parent, 'Keep explicit selection routing')
    position(parent, 6, 2)
    module.focus_origin({ workspace = child.acp_connection._agent_config_workspace,
      adapter = child.adapter.name, session = child.acp_connection.session_id })
    assert(api.nvim_get_current_win() == child.ui.winnr, 'Keep internal origin focus')
    assert(vim.deep_equal(api.nvim_win_get_cursor(child._cockpit.editor), { 3, 0 }),
      'Internal origin routing must preserve plan position')
    api.nvim_set_current_win(child._cockpit.editor)
    move(4, 1)
    keys('v')
    api.nvim_exec_autocmds('TabEnter', {})
    position(child, 4, 1)
    assert(vim.fn.mode() == 'v', 'Tab synchronization must preserve selection')
    keys('<Esc>')
    api.nvim_win_set_cursor(manual._cockpit.editor, { 10, 2 })
    api.nvim_set_current_tabpage(manual._cockpit.tab)
    position(manual, 10, 2)
    -- A removed marker cannot resolve a heading and must retain the view.
    api.nvim_buf_set_lines(plan, 2, 3, false, { '### Renamed' })
    api.nvim_win_set_cursor(child._cockpit.editor, { 8, 1 })
    api.nvim_set_current_tabpage(child._cockpit.tab)
    position(child, 8, 1)
    before = api.nvim_buf_get_lines(plan, 0, -1, false)
  end
  assert(#api.nvim_list_tabpages() == 4, 'Navigation must not create conversations')
  assert(writes == 0, 'Navigation must not write the plan buffer')
  assert(vim.deep_equal(before, api.nvim_buf_get_lines(plan, 0, -1, false)), 'Navigation must not edit Markdown')
  for _, target in ipairs({ default, parent, child, manual }) do
    assert(target._cockpit.plan_scope == nil and #target._cockpit.queue == 0, 'Navigation cannot change scope or send')
  end
end
