vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
local api = vim.api
local errors = {}
vim.notify = function(message, level)
  if level == vim.log.levels.ERROR then table.insert(errors, message) end
end
vim.api.nvim_create_autocmd('VimEnter', { once = true, callback = function()
  vim.schedule(function() vim.schedule(function()
    local ok, err = xpcall(function()
      local chat = assert(require('codecompanion').last_chat())
      assert(vim.wait(5000, function() return chat.acp_connection:is_connected() end))
      api.nvim_set_current_win(chat._cockpit.editor)
      api.nvim_win_set_cursor(0, { 5, 0 })
      vim.fn.getcharstr = function() return '\r' end
      api.nvim_feedkeys(api.nvim_replace_termcodes('V<Space>aD', true, false, true), 'xt', false)
      assert(vim.wait(5000, function() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 end), 'no submission')
      local report = vim.system({ 'codex-delegate', '--report', vim.env.TASK_WORKER, 'completed',
        '--summary', 'Live worker result', '--checks', 'fixture' }, { cwd = vim.env.TASK_REPO }):wait()
      assert(report.code == 0, report.stderr)
      local ledger = vim.env.TASK_REPO .. '/.codex-tasks/' .. vim.env.TASK_WORKER .. '.json'
      assert(vim.wait(8000, function()
        return vim.json.decode(table.concat(vim.fn.readfile(ledger), '\n')).notifications[1].delivery == 'delivered'
      end, 50), 'live notification not delivered')
      assert(chat._cockpit.recovered_workers == 1)
    end, debug.traceback)
    if not ok or #errors > 0 then print(err, table.concat(errors, '\n')); vim.cmd('cquit') end
    vim.cmd('qa!')
  end) end)
end })
