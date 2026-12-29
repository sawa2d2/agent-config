-- Explicit actionable state. Human reply keys submit only registered replies.
local M = {}
local tabs = { 'all', 'merge', 'permission', 'decision', 'verification', 'manual' }
local categories = { all = 'All', merge = 'Merge', permission = 'Permit', decision = 'Decide', verification = 'Verify', manual = 'Manual' }

local function worker_owned(item)
  return type(item.execution) == 'table' and item.execution.owner == 'worker'
end

local shared
local selected = 1
local function winbar()
  local labels = {}
  for index, category in ipairs(tabs) do
    local label = categories[category]
    labels[index] = index == selected and '[' .. label .. ']' or label
  end
  return 'Action Required  ' .. table.concat(labels, ' ')
end
function M.refresh()
  if M._refresh then M._refresh() end
end
function M.watch(workspace, editor)
  local api = vim.api
  local current_identity = require('agent_config_delegate').current_identity
  local function display(buffer)
    local window
    for _, win in ipairs(api.nvim_tabpage_list_wins(0)) do
      if api.nvim_win_get_buf(win) == buffer then window = win; break end
    end
    if window then
      -- Reuse the notes-only startup view when the first conversation opens.
      assert(vim.fn.win_splitmove(window, editor, { rightbelow = true }) == 0,
        'Cannot move Action Required below conversation')
    else
      api.nvim_win_call(editor, function()
        vim.cmd('belowright split')
        window = api.nvim_get_current_win()
        api.nvim_win_set_buf(window, buffer)
      end)
    end
    vim.wo[window].winbar = winbar()
    api.nvim_win_set_height(window, 12 + vim.fn.getwininfo(window)[1].winbar)
    vim.wo[window].number, vim.wo[window].relativenumber = false, false
    vim.wo[window].wrap = true
    return window
  end
  if shared and api.nvim_buf_is_valid(shared) then return display(shared) end
  local buffer = api.nvim_create_buf(false, true)
  shared, selected = buffer, 1
  vim.bo[buffer].bufhidden = 'hide'
  vim.bo[buffer].undolevels = -1
  vim.bo[buffer].modifiable = false
  vim.b[buffer].agent_config_human_only = true
  vim.b[buffer].agent_config_actions = true
  local action_window = display(buffer)
  local rows, busy, stopped = {}, false, false
  local selection = api.nvim_create_namespace('agent_config_actions_selection')
  local function highlight()
    api.nvim_buf_clear_namespace(buffer, selection, 0, -1)
    local window = vim.fn.bufwinid(buffer)
    if window == -1 then return end
    local item = rows[api.nvim_win_get_cursor(window)[1]]
    if not item then return end
    for row, entry in pairs(rows) do
      if entry == item then
        api.nvim_buf_set_extmark(buffer, selection, row - 1, 0, { line_hl_group = 'Visual' })
      end
    end
  end
  api.nvim_create_autocmd({ 'CursorMoved', 'BufEnter', 'WinEnter' }, { buffer = buffer, callback = highlight })
  local timer = vim.uv.new_timer()
  local displayed_lines
  local function show(lines, mapped)
    if stopped or not api.nvim_buf_is_valid(buffer) then return end
    rows = mapped or {}
    if not vim.deep_equal(lines, displayed_lines) then
      displayed_lines = lines
      vim.bo[buffer].modifiable = true
      api.nvim_buf_set_lines(buffer, 0, -1, false, lines)
      vim.bo[buffer].modifiable = false
    end
    highlight()
  end
  local refresh, render
  local current_items, delivered, waiting = {}, {}, {}
  local function deferred(item)
    -- Keep saved deferrals from the former Japanese menu answerable.
    return item.category == 'verification' and item.delivery == 'sent' and
      (item.response == 'I will do it now' or item.response == 'これからやる')
  end
  local close_request
  local function ready(target, identity)
    local connection = target.acp_connection
    return api.nvim_buf_is_valid(target.bufnr) and api.nvim_tabpage_is_valid(target._cockpit.tab) and
      connection and connection:is_connected() and connection.session_id == identity.session and
      connection._agent_config_workspace == identity.workspace and target.adapter.name == identity.adapter
  end
  local function send_reply(item, target, response)
    local ok, err = pcall(require('agent_config_action_reply').send, item, target, response)
    if not ok then vim.notify(tostring(err))
    elseif not response then delivered[item.origin .. '/' .. item.id] = item.reply end
    render(current_items)
    refresh()
  end
  local function reply(selected)
    local item = selected or rows[api.nvim_win_get_cursor(0)[1]]
    if not item then return end
    if item.chat then return require('agent_config_prompt_choices').select(item) end
    if item.category == 'notice' then
      if not vim.deep_equal(item.destination, current_identity()) then return end
      local result = vim.system({ 'codex-delegate', '--ocp', 'acknowledge-notice' }, { text = true,
        stdin = vim.json.encode({ origin = item.origin, worker = item.worker, id = item.id }),
      }):wait()
      if result.code ~= 0 then vim.notify('Could not acknowledge completion: ' .. result.stderr) end
      refresh()
      return
    end
    local worker = worker_owned(item)
    if worker and item.delivery and not deferred(item) then return end
    if item.category == 'manual' then close_request(vim.deepcopy(item)); return end
    local key = item.origin .. '/' .. item.id
    local target
    if not worker then
      if waiting[key] then return end
      target = require('agent_config_delegate').focus_origin(item.destination)
      if not target then return end
    end
    if item.category == 'decision' or item.category == 'verification' then
      local function can_submit()
        if worker or ready(target, item.destination) then return true end
        vim.notify('Conversation is loading; press Enter/a again after it is ready')
      end
      if not can_submit() or (item.delivery and not deferred(item)) then return end
      -- Capture the owning action before asynchronous input or polling.
      item = vim.deepcopy(item)
      local function submit(content)
        if content and vim.trim(content) ~= '' and can_submit() then send_reply(item, target, content) end
      end
      local verify = item.category == 'verification'
      local candidates = verify and { 'It worked', 'I will do it now', 'It failed' } or item.candidates
      if type(candidates) ~= 'table' or #candidates == 0 then
        vim.ui.input({ prompt = 'Response: ' }, submit)
        return
      end
      local choices = vim.list_extend(vim.deepcopy(candidates), { 'Other (describe)', 'Cancel' })
      vim.ui.select(choices, { prompt = item.title }, function(_, index)
        if not index or index > #candidates + 1 then return end
        if verify and candidates[index] == 'It failed' then
          vim.ui.input({ prompt = 'Failure detail (optional): ' }, function(detail)
            if detail then submit('It failed' .. (vim.trim(detail) ~= '' and ': ' .. detail or '')) end
          end)
        elseif index <= #candidates then submit(candidates[index])
        else vim.ui.input({ prompt = 'Response: ' }, submit) end
      end)
      return
    end
    if worker then
      if item.reply and item.reply ~= vim.NIL then send_reply(item, nil)
      else vim.notify('No registered reply; open the exact worker with Space') end
      return
    end
    if not item.reply or item.reply == vim.NIL or item.delivery then return end
    if not ready(target, item.destination) then
      waiting[key] = { item = vim.deepcopy(item), target = target }
      vim.notify('Conversation is loading; registered reply will be sent once ready')
      return
    end
    send_reply(item, target)
  end
  for _, key in ipairs({ '<CR>', 'a' }) do
    vim.keymap.set('n', key, reply, { buffer = buffer, desc = 'Perform displayed category action' })
  end
  close_request = function(item)
    local prompt = worker_owned(item) and 'Report result: ' or 'Close request: '
    local selected = vim.fn.confirm(prompt .. item.title, '&Done\n&No longer needed\n&Cancel', 3)
    if selected ~= 1 and selected ~= 2 then return end
    local choice = selected == 1 and 'Done' or 'No longer needed'
    vim.ui.input({ prompt = selected == 1 and 'Result (optional): ' or 'Reason (optional): ' }, function(detail)
      if detail == nil then return end
      local resolution = choice .. (vim.trim(detail) ~= '' and ': ' .. detail or '')
      if worker_owned(item) then send_reply(item, nil, resolution); return end
      local delegate = require('agent_config_delegate')
      local target = delegate.focus_origin(item.destination)
      if not target then return end
      local connection = target.acp_connection
      if not connection or not connection:is_connected() or connection.session_id ~= item.destination.session then
        vim.notify('Conversation is loading; press Enter again after it is ready'); return
      end
      local result = vim.system({ 'agent-task', 'action' }, { text = true,
        stdin = vim.json.encode({ op = 'resolve', origin = item.origin, id = item.id, resolution = resolution }),
      }):wait()
      if result.code ~= 0 then
        vim.notify('Could not close request: ' .. (result.stderr ~= '' and result.stderr or result.stdout))
      else
        delegate.enqueue(target, 'Action Required user result\nOrigin: ' .. item.origin ..
          '\nAction: ' .. item.id .. '\nTitle: ' .. item.title .. '\nResult: ' .. resolution ..
          '\nThe user closed this request. This does not authorize merge or mark a plan task complete.',
          connection.session_id)
      end
      refresh()
    end)
  end
  vim.keymap.set('n', '<Space>', function()
    local item = rows[api.nvim_win_get_cursor(0)[1]]
    if not item then return end
    if item.category == 'notice' then return end
    if item.chat then
      return require('agent_config_prompt_choices').focus(item)
    end
    if not worker_owned(item) then
      return require('agent_config_delegate').focus_origin(item.destination)
    end
    local result = vim.system({ 'agent-task', 'action' }, { text = true,
      stdin = vim.json.encode({ op = 'jump', origin = item.origin, id = item.id, worker = item.worker }),
    }):wait()
    if result.code ~= 0 then vim.notify('Worker unavailable: ' .. (result.stderr ~= '' and result.stderr or result.stdout)) end
  end, { buffer = buffer, desc = 'Open owning Planner tab or Worker window' })
  local function switch_category(step)
    local next_tab = selected + step
    if not tabs[next_tab] then return end
    selected = next_tab
    for _, win in ipairs(vim.fn.win_findbuf(buffer)) do
      vim.wo[win].winbar = winbar()
      api.nvim_win_set_cursor(win, { 1, 0 })
    end
    render(current_items)
  end
  vim.keymap.set('n', 'h', function() switch_category(-1) end, { buffer = buffer, desc = 'Previous category' })
  vim.keymap.set('n', 'l', function() switch_category(1) end, { buffer = buffer, desc = 'Next category' })
  vim.keymap.set('n', 'H', 'gT', { buffer = buffer, desc = 'Previous tab' })
  vim.keymap.set('n', 'L', 'gt', { buffer = buffer, desc = 'Next tab' })
  local function stop()
    if stopped then return end
    stopped = true
    timer:stop(); timer:close()
    shared = nil
  end
  api.nvim_create_autocmd('BufWipeout', { buffer = buffer, once = true, callback = stop })
  render = function(items)
    current_items = items
    local lines, mapped = {}, {}
    local category = tabs[selected]
    if category ~= 'all' then
      items = vim.tbl_filter(function(item) return item.category == category end, items)
    end
    local prompts = category == 'all' and require('agent_config_prompt_choices').items() or {}
    for _, item in ipairs(prompts) do
      local first = #lines + 1
      table.insert(lines, 'P [Prompt] ' .. (require('agent_config_planner_state').title(item.chat)))
      vim.list_extend(lines, vim.split(item.title, '\n', { plain = true }))
      table.insert(lines, 'Enter: choose a response | Space: open Planner tab')
      for row = first, #lines do mapped[row] = item end
      table.insert(lines, '')
    end
    for _, item in ipairs(items) do
      if item.category == 'notice' then
        if vim.deep_equal(item.destination, current_identity()) then
          local first = #lines + 1
          table.insert(lines, '[Notice] Detached Worker completed: ' .. item.branch)
          vim.list_extend(lines, vim.split(item.report.summary, '\n', { plain = true }))
          if type(item.report.checks) == 'string' then
            vim.list_extend(lines, vim.split(item.report.checks, '\n', { plain = true }))
          end
          table.insert(lines, 'Enter: acknowledge')
          for row = first, #lines do mapped[row] = item end
          table.insert(lines, '')
        end
      elseif (item.delivery ~= 'sent' or deferred(item)) and not (delivered[item.origin .. '/' .. item.id] and
          vim.deep_equal(delivered[item.origin .. '/' .. item.id], item.reply)) then
        local first = #lines + 1
        local worker = worker_owned(item)
        local owner = worker and ((item.execution.route or {}).branch or item.worker) or
          require('agent_config_delegate').origin_title(item.destination)
        local time = type(item.created_at) == 'number' and os.date('%m:%d-%H:%M', math.floor(item.created_at)) or 'Time unknown'
        table.insert(lines, string.format('%s %s[%-6s]%s', worker and 'W' or 'P', time,
          categories[item.category] or item.category, owner))
        table.insert(lines, item.title)
        vim.list_extend(lines, vim.split(item.request, '\n', { plain = true }))
        local operation_row = #lines + 1
        if item.category == 'decision' then
          if type(item.candidates) == 'table' and #item.candidates > 0 then
            table.insert(lines, 'Enter: choose answer, Other (describe), or Cancel')
            for _, candidate in ipairs(item.candidates) do table.insert(lines, 'Choice: ' .. candidate) end
          else table.insert(lines, 'Enter: type an answer') end
        elseif item.category == 'verification' then
          table.insert(lines, 'Enter: choose It worked, I will do it now, It failed, Other (describe), Cancel')
          if deferred(item) then table.insert(lines, 'Verification incomplete: I will do it now; Enter to report a later result') end
        elseif item.category == 'manual' then
          table.insert(lines, worker and 'Enter: report Done or No longer needed' or 'Enter: close request and report result')
        elseif item.reply and item.reply ~= vim.NIL then
          table.insert(lines, item.delivery == 'pending' and 'Pending / inspect owning conversation (Enter)' or 'Enter: send registered reply to owning conversation')
          vim.list_extend(lines, vim.split(item.reply.content, '\n', { plain = true }))
        else
          table.insert(lines, worker and 'Enter unavailable (no registered reply)' or 'Enter: open owning conversation (no registered reply)')
        end
        if worker then
          if item.delivery == 'pending' then lines[operation_row] = 'Enter unavailable (delivery pending)' end
          lines[operation_row] = lines[operation_row] .. ' | Space: open Worker window'
        else
          lines[operation_row] = lines[operation_row] .. ' | Space: open Planner tab'
        end
        for row = first, #lines do mapped[row] = item end
        table.insert(lines, '')
      end
    end
    for _, plan in ipairs(category == 'all' and api.nvim_list_bufs() or {}) do
      for _, status in ipairs(vim.b[plan].agent_config_worker_continuation or {}) do
        if status.state == 'blocked' then
          table.insert(lines, 'Worker ' .. (status.worker or status.origin or '') .. ': ' .. status.reason)
        end
      end
    end
    show(#lines > 0 and lines or { 'No action required.' }, mapped)
  end
  refresh = function()
    if stopped or busy then return end
    busy = true
    local ok, err = pcall(vim.system, { 'agent-task', 'action' }, {
      text = true, stdin = vim.json.encode({ op = 'list', directory = require('agent_config_progress').directory(),
        workspace = workspace, notice_destination = current_identity() }),
    }, function(result)
      vim.schedule(function()
        busy = false
        if stopped then return end
        local decoded, items = pcall(vim.json.decode, result.stdout or '')
        if result.code ~= 0 or not decoded or type(items) ~= 'table' then
          show({ 'Actions unavailable: ' .. (result.stderr ~= '' and result.stderr or result.stdout or '') }); return
        end
        render(items)
        for key, activation in pairs(waiting) do
          local original, target = activation.item, activation.target
          local current
          for _, item in ipairs(items) do
            if item.origin == original.origin and item.id == original.id then current = item; break end
          end
          if not current or current.delivery or current.category ~= original.category or
              not vim.deep_equal(current.reply, original.reply) or
              not vim.deep_equal(current.destination, original.destination) or
              not api.nvim_buf_is_valid(target.bufnr) or not api.nvim_tabpage_is_valid(target._cockpit.tab) or
              (target.acp_connection and target.acp_connection:is_connected() and not ready(target, original.destination)) then
            waiting[key] = nil
            vim.notify('Waiting reply cancelled: action or owning conversation changed')
          elseif ready(target, original.destination) then
            waiting[key] = nil
            send_reply(current, target)
          end
        end
      end)
    end)
    if not ok then busy = false; show({ 'Actions unavailable: ' .. tostring(err) }) end
  end
  api.nvim_create_autocmd('TabEnter', { callback = function()
    if stopped then return true end
    render(current_items)
    refresh()
  end })
  M._refresh = refresh
  show({ 'Loading actions...' })
  timer:start(0, 3000, vim.schedule_wrap(refresh))
  return action_window
end

return M
