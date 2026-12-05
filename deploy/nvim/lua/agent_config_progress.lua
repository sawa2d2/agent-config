-- A view of the repository's existing durable Codex ledger, independent of ACP.
local M = {}

function M.open(repo, cleanup)
  repo = vim.fn.fnamemodify(repo ~= '' and repo or vim.fn.getcwd(), ':p')
  local buffer = vim.api.nvim_create_buf(false, true)
  vim.bo[buffer].bufhidden = 'wipe'
  local width = math.max(20, math.min(110, vim.o.columns - 4))
  local height = math.max(3, vim.o.lines - 6)
  vim.api.nvim_open_win(buffer, true, { relative = 'editor', row = 1, col = 1,
    width = width, height = height, border = 'single', title = 'Codex tasks' })
  local timer = vim.uv.new_timer()
  local busy = false
  local function show(lines)
    if not vim.api.nvim_buf_is_valid(buffer) then return end
    vim.bo[buffer].modifiable = true
    vim.api.nvim_buf_set_lines(buffer, 0, -1, false, lines)
    vim.bo[buffer].modifiable = false
  end
  local function command(action, callback)
    vim.system({ 'codex-delegate', '--repo', repo, action }, { text = true }, function(result)
      vim.schedule(function()
        if not vim.api.nvim_buf_is_valid(buffer) then return end
        if result.code ~= 0 then
          busy = false
          show({ 'Codex tasks: ' .. repo, 'Read/cleanup failed; no completion inferred.',
            unpack(vim.split(result.stderr or '', '\n', { plain = true })) })
          return
        end
        callback(vim.json.decode(result.stdout))
      end)
    end)
  end
  local function refresh()
    if busy or not vim.api.nvim_buf_is_valid(buffer) then return end
    busy = true
    local function list(cleaned)
      command('--list', function(tasks)
        local lines = { 'Repository: ' .. repo,
          'Explicit reports only; pane presence and turn-end do not imply progress/completion.',
          cleanup and 'Auto cleanup: finalized owned sole-pane windows (while this view is open).' or
            'Read only. :CodexTasks! PATH enables automatic finalized-window cleanup.',
          'Refresh: 3s / r. Close: q. Times are UTC.', '' }
        for _, result in ipairs(cleaned or {}) do
          if result.result ~= 'closed' then
            table.insert(lines, 'Cleanup ' .. result.id .. ': ' .. result.result)
            if result.error then vim.list_extend(lines, vim.split(result.error, '\n', { plain = true })) end
          end
        end
        table.sort(tasks, function(a, b) return a.updated_at > b.updated_at end)
        for _, task in ipairs(tasks) do
          local report = task.report ~= vim.NIL and task.report or nil
          table.insert(lines, task.branch .. '  [' .. (report and report.state or 'unreported') .. ']')
          table.insert(lines, '  Updated: ' .. (report and report.reported_at or task.updated_at) ..
            '  Launch: ' .. task.launch .. '  Window: ' .. (task.cleanup or 'not cleaned'))
          table.insert(lines, '  ID: ' .. task.id)
          for _, line in ipairs(vim.split(report and report.summary or 'No explicit worker report.', '\n', { plain = true })) do
            table.insert(lines, '  ' .. line)
          end
          table.insert(lines, '')
        end
        if #tasks == 0 then table.insert(lines, 'No delegated Codex records.') end
        show(lines)
        busy = false
      end)
    end
    if cleanup then command('--cleanup-completed', list) else list() end
  end
  vim.keymap.set('n', 'q', function() vim.api.nvim_buf_delete(buffer, { force = true }) end, { buffer = buffer })
  vim.keymap.set('n', 'r', refresh, { buffer = buffer })
  vim.api.nvim_create_autocmd('BufWipeout', { buffer = buffer, once = true,
    callback = function() timer:stop(); timer:close() end })
  show({ 'Loading Codex task reports...' })
  timer:start(3000, 3000, vim.schedule_wrap(refresh))
  refresh()
  return buffer
end

return M
