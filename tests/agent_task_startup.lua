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
