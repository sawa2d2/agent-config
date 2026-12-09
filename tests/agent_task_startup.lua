-- Exercise the CLI's real startup ordering, including a saved editor layout.
vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
local unavailable = vim.env.TASK_RESTORE == 'unconfigured' or vim.env.TASK_RESTORE == 'missing-plugin'
local messages, clock = {}, nil
local function reopen_unresolved()
  if vim.env.TASK_RESTORE == 'fresh' then return end
  local module = require('agent_config_delegate')
  for _, session in ipairs({ 'anonymous-unfinished', 'deleted-section-unfinished' }) do
    local select = vim.ui.select
    vim.ui.select = function(items, _, callback)
      for _, item in ipairs(items) do
        if item.identity.session == session then callback(item); return end
      end
      error('Missing exact saved origin: ' .. session)
    end
    vim.cmd('CockpitRestore')
    vim.ui.select = select
    local target = module.open()
    assert(vim.wait(5000, function() return target.acp_connection:is_connected() end, 10))
    assert(target.acp_connection.session_id == session, 'Reopen exact existing session')
    local history = table.concat(vim.api.nvim_buf_get_lines(target.bufnr, 0, -1, false), '\n')
    assert(history:find('Previous workspace answer ' .. session, 1, true), 'Restore provider history')
    assert(not target.current_request and #target._cockpit.queue == 0, 'Do not replay interrupted input')
  end
end
if unavailable then
  vim.notify = function(message) table.insert(messages, message) end
  package.preload.codecompanion = function() error('CodeCompanion unavailable in this fixture') end
  local continuation = require('agent_config_continuation')
  local watch = continuation.plan_watch
  continuation.plan_watch = function(...)
    clock = watch(...)
    return clock
  end
end
vim.api.nvim_create_autocmd('VimEnter', {
  once = true,
  callback = function()
    if vim.env.TASK_RESTORE == '1' then
      vim.cmd.source(vim.env.TASK_SESSION)
    end
    if vim.env.TASK_RESTORE == 'plain' then
      local lines = vim.api.nvim_buf_get_lines(0, 0, -1, false)
      for i, line in ipairs(lines) do lines[i] = line:gsub('^%- %[%s%] Assigned', '- Assigned') end
      vim.api.nvim_buf_set_lines(0, 0, -1, false, lines)
    end
    if vim.env.TASK_RESTORE == 'fresh' then
      vim.api.nvim_buf_set_lines(0, 0, -1, false, { '# Fresh', '- [ ] Select this' })
    end
    if vim.env.TASK_RESTORE == 'zero' then
      -- Disk still has assigned work: startup must inspect the loaded buffer.
      local id = string.rep('b', 32)
      vim.api.nvim_buf_set_lines(0, 0, -1, false, {
        '# Draft', '- [ ] Select this', '- Plain unassigned',
        '- [x] Done <!-- agent-task:' .. id .. ' -->',
        '- [X] Done <!-- agent-task:' .. id .. ' -->',
        '  - [ ] Nested <!-- agent-task:' .. id .. ' -->',
        'Prose <!-- agent-task:' .. id .. ' -->',
        '- [ ] Malformed <!-- agent-task:abc -->',
        '   ````markdown', '- [ ] Fenced <!-- agent-task:' .. id .. ' -->',
        '```', '- Still fenced <!-- agent-task:' .. id .. ' -->', '   `````',
        '~~~', '- Tilde fenced <!-- agent-task:' .. id .. ' -->', '~~~~',
        '```', '- Unclosed fence <!-- agent-task:' .. id .. ' -->',
      })
    end
    vim.defer_fn(function()
      local ok, err = pcall(function()
        if unavailable then
          local diagnostic = vim.env.TASK_RESTORE == 'unconfigured'
            and 'set AGENT_CONFIG_ACP_AGENT={codex|claude|bob}' or 'CodeCompanion.nvim is required'
          assert(table.concat(messages, '\n'):find(diagnostic, 1, true), 'Keep the ACP diagnostic')
          assert(vim.fn.maparg('iw', 'o', false, true).buffer == 1, 'Keep Plan text objects')
          for _, mapping in ipairs({ { '<Space>ar', 'n' }, { '<Space>aD', 'x' }, { '<Space>ad', 'x' } }) do
            assert(vim.fn.maparg(mapping[1], mapping[2], false, true).buffer == 1, 'Keep Plan mappings')
          end
          assert(clock and not clock.paused, 'Start the Plan watcher without ACP')
          assert(clock.workspace == vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE)
          vim.cmd('CockpitPause')
          assert(clock.paused, 'Pause the Plan watcher without ACP')
          vim.cmd('CockpitResume')
          assert(not clock.paused, 'Resume the Plan watcher without ACP')
          assert(#vim.api.nvim_list_tabpages() == 1 and #vim.api.nvim_list_wins() == 1)
          assert(not package.loaded.agent_config_cockpit, 'No conversation starts without ACP')
          if vim.env.TASK_RESTORE == 'missing-plugin' then
            local problems = {}
            local function check(condition, message)
              if not condition then table.insert(problems, message) end
            end
            local cause = 'CodeCompanion unavailable in this fixture'
            check(table.concat(messages, '\n'):find(cause, 1, true), 'Startup must report the dependency load error')
            messages = {}
            local getcharstr, echo = vim.fn.getcharstr, vim.api.nvim_echo
            local prompted, reads = false, 0
            vim.api.nvim_echo = function(chunks, history, opts)
              if chunks[1] and chunks[1][1] == 'Delegate to current Planner? [Y/n]' then prompted = true end
              return echo(chunks, history, opts)
            end
            vim.fn.getcharstr = function()
              reads = reads + 1
              assert(prompted, 'Confirm before creating a conversation')
              return '\r'
            end
            local tab, buffer = vim.api.nvim_get_current_tabpage(), vim.api.nvim_get_current_buf()
            vim.api.nvim_win_set_cursor(0, { 2, 0 })
            vim.api.nvim_feedkeys(vim.api.nvim_replace_termcodes('V<Space>aD', true, false, true), 'xt', false)
            vim.fn.getcharstr, vim.api.nvim_echo = getcharstr, echo
            local diagnostic_text = table.concat(messages, '\n')
            check(prompted and reads == 1, 'Actual Plan aD must confirm exactly once')
            check(diagnostic_text:find('CodeCompanion.nvim is required', 1, true) and
              diagnostic_text:find(cause, 1, true), 'Selection must report the dependency load error')
            check(not diagnostic_text:find('Could not open section conversation', 1, true),
              'Selection must retain the specific diagnostic instead of a generic failure')
            check(#vim.api.nvim_list_tabpages() == 1, 'Failed creation must leave one tab; actual=' .. #vim.api.nvim_list_tabpages())
            check(vim.api.nvim_get_current_tabpage() == tab and vim.api.nvim_get_current_buf() == buffer,
              'Failed creation must return to the original plan')
            check(vim.fn.filereadable(vim.env.TASK_LOG) == 0 and
              vim.fn.filereadable(vim.env.TASK_BASE .. '/acp.log') == 0, 'Failure must not start ACP or send')
            assert(#problems == 0, table.concat(problems, '\n') .. '\nSelection diagnostics: ' .. diagnostic_text)
          end
          vim.fn.writefile({ 'checked' }, vim.env.TASK_BASE .. '/startup-checked')
          return
        end
        if vim.env.TASK_RESTORE ~= 'fresh' then
          assert(vim.fn.exists(':CockpitRestore') == 2, 'Second startup must expose unresolved anonymous/deleted Planners')
          local select, offered = vim.ui.select, nil
          vim.ui.select = function(items, _, callback) offered = items; callback(nil) end
          vim.cmd('CockpitRestore')
          vim.ui.select = select
          local found = {}
          for _, item in ipairs(offered or {}) do found[item.identity.session] = true end
          assert(found['anonymous-unfinished'] and found['deleted-section-unfinished'],
            'Recovery selection must retain exact unresolved origins even without assigned Plan tasks')
        end
        if vim.env.TASK_RESTORE == 'zero' or vim.env.TASK_RESTORE == 'fresh' then
          local api = vim.api
          local chat = require('codecompanion').last_chat()
          assert(chat and api.nvim_win_is_valid(chat.ui.winnr), 'No assigned TODOs must still open Default OCP')
          assert(vim.wait(5000, function() return chat.acp_connection:is_connected() end, 10))
          assert(chat._cockpit.label == 'Default', 'Startup must open Default')
          local editor = chat._cockpit.editor
          local buffer = api.nvim_win_get_buf(editor)
          assert(api.nvim_get_current_win() == editor, 'Startup must focus the plan editor')
          assert(#api.nvim_list_tabpages() == 1 and #api.nvim_list_wins() == 2,
            'No assigned TODOs must open only Default and notes, without saved subsection tabs')
          assert(api.nvim_win_get_position(chat.ui.winnr)[2] < api.nvim_win_get_position(editor)[2])
          if vim.env.TASK_RESTORE == 'zero' then
            local text = table.concat(api.nvim_buf_get_lines(chat.bufnr, 0, -1, false), '\n')
            assert(chat.acp_connection.session_id == 'previous', 'Resume the saved Default session')
            assert(text:find('Previous workspace answer ' .. chat.acp_connection.session_id, 1, true))
          end
          assert(vim.fn.maparg('iw', 'o', false, true).buffer == 1)
          local actions
          for _, win in ipairs(api.nvim_list_wins()) do
            if vim.b[api.nvim_win_get_buf(win)].agent_config_actions then actions = win end
          end
          assert(not actions)
          local original = api.nvim_buf_get_lines(buffer, 0, -1, false)
          vim.env.AGENT_CONFIG_DELEGATE_CONFIRM = '1'
          local function select(key)
            local getcharstr, echo = vim.fn.getcharstr, api.nvim_echo
            local prompted, reads = false, 0
            api.nvim_echo = function(chunks, history, opts)
              if chunks[1] and chunks[1][1] == 'Delegate to current Planner? [Y/n]' then
                prompted = true
                assert(#chunks == 1 and not chunks[1][1]:find('\n', 1, true))
              end
              return echo(chunks, history, opts)
            end
            vim.fn.getcharstr = function()
              reads = reads + 1
              assert(prompted and require('codecompanion').last_chat() == chat, 'Confirm before submitting')
              assert(#api.nvim_list_tabpages() == 1 and #api.nvim_list_wins() == 2)
              return api.nvim_replace_termcodes(key, true, false, true)
            end
            api.nvim_win_set_cursor(editor, { 2, 0 })
            api.nvim_feedkeys(api.nvim_replace_termcodes('V<Space>aD', true, false, true), 'xt', false)
            vim.fn.getcharstr, api.nvim_echo = getcharstr, echo
            assert(prompted and reads == 1, 'Actual Plan aD must ask exactly once')
          end
          select('n')
          assert(require('codecompanion').last_chat() == chat, 'Cancellation must preserve Default')
          assert(vim.fn.filereadable(vim.env.TASK_LOG) == 0, 'Cancellation must not submit')
          assert(vim.deep_equal(original, api.nvim_buf_get_lines(buffer, 0, -1, false)))
          select('<CR>')
          assert(require('codecompanion').last_chat() == chat, 'Selection must reuse Default')
          assert(#api.nvim_list_wins() == 2)
          assert(vim.wait(5000, function()
            return vim.fn.filereadable(vim.env.TASK_LOG) == 1 and not chat.current_request
          end, 10), 'Selection must submit exactly once')
          local sent = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
          assert(sent:find('Selected text:\n- [ ] Select this', 1, true), 'Preserve selected text')
          reopen_unresolved()
          vim.fn.writefile({ 'checked' }, vim.env.TASK_BASE .. '/startup-checked')
          return
        end
        local chat = require('codecompanion').last_chat()
        assert(chat and vim.api.nvim_win_is_valid(chat.ui.winnr), 'OCP must survive session restoration')
        assert(vim.wait(5000, function() return chat.acp_connection:is_connected() end, 10),
          'OCP must connect after startup')
        local editor = chat._cockpit.editor
        assert(vim.api.nvim_buf_get_name(vim.api.nvim_win_get_buf(editor)) ==
          vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md', 'OCP must own the plan editor')
        assert(vim.api.nvim_win_get_position(chat.ui.winnr)[2] <
          vim.api.nvim_win_get_position(editor)[2], 'OCP must be left of the plan')
        assert(#vim.api.nvim_list_tabpages() == 4, 'Restore the parent default and two saved section tabs')
        local prior = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_BASE .. '/expected-sections'), '\n'))
        local restored = {}
        for _, tab in ipairs(vim.api.nvim_list_tabpages()) do
          vim.api.nvim_set_current_tabpage(tab)
          local target = require('agent_config_delegate').open()
          assert(vim.wait(5000, function() return target.acp_connection:is_connected() end, 10))
          assert(vim.api.nvim_win_get_buf(target._cockpit.editor) == vim.api.nvim_win_get_buf(editor))
          assert(vim.api.nvim_win_get_position(target.ui.winnr)[2] <
            vim.api.nvim_win_get_position(target._cockpit.editor)[2])
          restored[target.acp_connection.session_id] = table.concat(
            vim.api.nvim_buf_get_lines(target.bufnr, 0, -1, false), '\n')
        end
        for _, id in ipairs(prior) do
          assert(restored[id] and restored[id]:find('Previous workspace question ' .. id, 1, true) and
            restored[id]:find('Previous workspace answer ' .. id, 1, true), 'Restore exact saved conversation')
        end
        assert(require('agent_config_delegate').tabline():find('Renamed', 1, true))
        reopen_unresolved()
        vim.fn.writefile({ 'checked' }, vim.env.TASK_BASE .. '/startup-checked')
      end)
      if not ok then
        vim.api.nvim_err_writeln(tostring(err))
        vim.cmd('cquit')
      else
        vim.cmd('qa!')
      end
    end, 100)
  end,
})
