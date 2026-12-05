-- Explicit actionable state only. Selecting a row never submits or resolves it.
local M = {}
local categories = { merge = 'Merge approval', permission = 'Implementation permission',
  decision = 'Specification/design decision', verification = 'Real verification' }

function M.watch(target, log_window)
  local api = vim.api
  local buffer = api.nvim_create_buf(false, true)
  vim.bo[buffer].bufhidden = 'hide'
  vim.bo[buffer].undolevels = -1
  vim.bo[buffer].modifiable = false
  vim.b[buffer].agent_config_human_only = true
  vim.b[buffer].agent_config_actions = true
  local window
  api.nvim_win_call(log_window, function()
    vim.cmd('belowright vsplit')
    window = api.nvim_get_current_win()
    api.nvim_win_set_buf(window, buffer)
  end)
  vim.wo[window].winbar = 'Action Required'
  vim.wo[window].number, vim.wo[window].relativenumber = false, false
  vim.wo[window].wrap = true
  local rows, busy, stopped = {}, false, false
  local timer = vim.uv.new_timer()
  local displayed_lines
  local function show(lines, mapped)
    if stopped or not api.nvim_buf_is_valid(buffer) then return end
    rows = mapped or {}
    if vim.deep_equal(lines, displayed_lines) then return end
    displayed_lines = lines
    vim.bo[buffer].modifiable = true
    api.nvim_buf_set_lines(buffer, 0, -1, false, lines)
    vim.bo[buffer].modifiable = false
  end
  vim.keymap.set('n', '<CR>', function()
    local item = rows[api.nvim_win_get_cursor(0)[1]]
    if item then require('agent_config_delegate').focus_origin(item.destination) end
  end, { buffer = buffer, desc = 'Open reply conversation (no send)' })
  vim.keymap.set('n', 'H', 'gT', { buffer = buffer, desc = 'Previous tab' })
  vim.keymap.set('n', 'L', 'gt', { buffer = buffer, desc = 'Next tab' })
  local function stop()
    if stopped then return end
    stopped = true
    timer:stop(); timer:close()
    if api.nvim_win_is_valid(window) then pcall(api.nvim_win_close, window, true) end
    if api.nvim_buf_is_valid(buffer) then api.nvim_buf_delete(buffer, { force = true }) end
  end
  target:add_callback('on_closed', stop)
  api.nvim_create_autocmd('BufWipeout', { buffer = target.bufnr, once = true, callback = stop })
  local function refresh()
    if stopped or busy then return end
    local connection = target.acp_connection
    if not connection then return end
    busy = true
    local ok, err = pcall(vim.system, { 'agent-task', 'action' }, {
      text = true, stdin = vim.json.encode({ op = 'list', directory = require('agent_config_progress').directory(),
        workspace = connection._agent_config_workspace, adapter = target.adapter.name }),
    }, function(result)
      vim.schedule(function()
        busy = false
        if stopped then return end
        local decoded, items = pcall(vim.json.decode, result.stdout or '')
        if result.code ~= 0 or not decoded or type(items) ~= 'table' then
          show({ 'Actions unavailable: ' .. (result.stderr ~= '' and result.stderr or result.stdout or '') }); return
        end
        local lines, mapped = {}, {}
        for _, item in ipairs(items) do
          local first = #lines + 1
          table.insert(lines, item.title .. ' [' .. (categories[item.category] or item.category) .. ']')
          vim.list_extend(lines, vim.split(item.request, '\n', { plain = true }))
          table.insert(lines, (item.window ~= vim.NIL and item.window and ('Window ' .. item.window .. ' | ') or '') ..
            'Reply: ' .. item.destination.adapter .. ' / ' .. item.destination.session)
          for row = first, #lines do mapped[row] = item end
          table.insert(lines, '')
        end
        show(#lines > 0 and lines or { 'No action required.' }, mapped)
      end)
    end)
    if not ok then busy = false; show({ 'Actions unavailable: ' .. tostring(err) }) end
  end
  show({ 'Loading actions...' })
  timer:start(0, 3000, vim.schedule_wrap(refresh))
end

return M
