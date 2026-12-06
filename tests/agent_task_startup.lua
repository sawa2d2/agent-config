-- Exercise the CLI's real startup ordering, including a saved editor layout.
vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
vim.api.nvim_create_autocmd('VimEnter', {
  once = true,
  callback = function()
    if vim.env.TASK_RESTORE == '1' then
      vim.cmd.source(vim.env.TASK_SESSION)
    end
    vim.defer_fn(function()
      local ok, err = pcall(function()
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
