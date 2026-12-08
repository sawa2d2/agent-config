-- Exercise the CLI's real startup ordering, including a saved editor layout.
vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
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
        if vim.env.TASK_RESTORE == 'zero' then
          local api = vim.api
          local editor, buffer = api.nvim_get_current_win(), api.nvim_get_current_buf()
          assert(not require('codecompanion').last_chat(), 'Zero assigned IDs must not open a chat')
          assert(#api.nvim_list_tabpages() == 1 and #api.nvim_list_wins() == 2)
          assert(vim.fn.maparg('iw', 'o', false, true).buffer == 1)
          local actions
          for _, win in ipairs(api.nvim_list_wins()) do
            if vim.b[api.nvim_win_get_buf(win)].agent_config_actions then actions = win end
          end
          assert(actions and api.nvim_win_get_position(actions)[1] > api.nvim_win_get_position(editor)[1])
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
              assert(prompted and not require('codecompanion').last_chat(), 'Confirm before lazy opening')
              assert(#api.nvim_list_tabpages() == 1 and #api.nvim_list_wins() == 2)
              return api.nvim_replace_termcodes(key, true, false, true)
            end
            api.nvim_win_set_cursor(editor, { 2, 0 })
            api.nvim_feedkeys(api.nvim_replace_termcodes('V<Space>aD', true, false, true), 'xt', false)
            vim.fn.getcharstr, api.nvim_echo = getcharstr, echo
            assert(prompted and reads == 1, 'Actual Plan aD must ask exactly once')
          end
          select('n')
          assert(not require('codecompanion').last_chat(), 'Cancellation must not open a Planner')
          assert(vim.deep_equal(original, api.nvim_buf_get_lines(buffer, 0, -1, false)))
          select('<CR>')
          assert(vim.wait(5000, function()
            local chat = require('codecompanion').last_chat()
            return chat and chat.acp_connection and chat.acp_connection:is_connected()
          end, 10), 'Confirmed first aD must lazily open the Planner')
          local chat = require('codecompanion').last_chat()
          assert(api.nvim_buf_is_valid(api.nvim_win_get_buf(actions)))
          assert(vim.wait(5000, function()
            return vim.fn.filereadable(vim.env.TASK_LOG) == 1 and not chat.current_request
          end, 10), 'Lazy selection must submit exactly once')
          local sent = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_LOG), '\n'))
          assert(sent:find('Selected text:\n- [ ] Select this', 1, true), 'Preserve selected text')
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
