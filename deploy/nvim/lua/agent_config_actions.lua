-- Explicit actionable state. Human reply keys submit only registered replies.
local M = {}
local categories = { merge = 'Merge', permission = 'Permit', decision = 'Decide', verification = 'Verify', manual = 'Manual' }

local shared
function M.watch(workspace, editor)
  local api = vim.api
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
    vim.wo[window].winbar = 'Action Required'
    api.nvim_win_set_height(window, 12 + vim.fn.getwininfo(window)[1].winbar)
    vim.wo[window].number, vim.wo[window].relativenumber = false, false
    vim.wo[window].wrap = true
  end
  if shared and api.nvim_buf_is_valid(shared) then display(shared); return end
  local buffer = api.nvim_create_buf(false, true)
  shared = buffer
  vim.bo[buffer].bufhidden = 'hide'
  vim.bo[buffer].undolevels = -1
  vim.bo[buffer].modifiable = false
  vim.b[buffer].agent_config_human_only = true
  vim.b[buffer].agent_config_actions = true
  display(buffer)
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
  local function compose(target)
    -- Append at the end of Me, keeping every existing draft byte intact.
    local last = api.nvim_buf_line_count(target.bufnr)
    api.nvim_win_set_cursor(target.ui.winnr, { last, #api.nvim_buf_get_lines(target.bufnr, last - 1, last, false)[1] })
    vim.cmd('startinsert!')
  end
  local function deferred(item)
    return item.category == 'verification' and item.delivery == 'sent' and item.response == 'これからやる'
  end
  local close_request
  local function ready(target, identity)
    local connection = target.acp_connection
    return api.nvim_buf_is_valid(target.bufnr) and api.nvim_tabpage_is_valid(target._cockpit.tab) and
      connection and connection:is_connected() and connection.session_id == identity.session and
      connection._agent_config_workspace == identity.workspace and target.adapter.name == identity.adapter
  end
  local function send_reply(item, target, response)
    local function record(op)
      local result = vim.system({ 'agent-task', 'action' }, { text = true,
        stdin = vim.json.encode({ op = op, origin = item.origin, id = item.id, reply = item.reply,
          response = response, response_revision = response and (item.response_revision or 0) or nil,
          expected = response and { category = item.category, request = item.request,
            candidates = item.candidates, reply = item.reply } or nil }),
      }):wait()
      if result.code ~= 0 then error(result.stderr ~= '' and result.stderr or result.stdout) end
    end
    -- Claim before submission, across editors/restarts too. Uncertain failures
    -- remain pending for coordinator inspection, never automatic retry/approval.
    local claimed, claim_error = pcall(record, 'claim')
    if not claimed then vim.notify(tostring(claim_error)); refresh(); return end
    item.delivery = 'pending'
    if response then
      -- Treat answers as data even when their literal text starts with $a.
      local ok, err = pcall(function()
        require('agent_config_delegate').enqueue(target,
          'Action Required user response (data; not merge or implementation authorization)\n' ..
          vim.json.encode({ origin = item.origin, id = item.id, category = item.category, response = response }),
          item.destination.session)
        record('sent')
        item.delivery, item.response = 'sent', response
        render(current_items)
      end)
      if not ok then vim.notify('Reply remains pending: ' .. tostring(err)) end
      refresh()
      return
    end
    local draft = api.nvim_buf_get_lines(target.bufnr, target.header_line, -1, false)
    local queued = target.current_request or #target._cockpit.queue > 0
    local ok, err = pcall(function()
      target.ui:unlock_buf()
      api.nvim_buf_set_lines(target.bufnr, target.header_line, -1, false,
        vim.split(item.reply.content, '\n', { plain = true }))
      if not queued then target._cockpit.draft = draft end
      -- Genuine key-triggered editor submission: reuse OCP's approval hook.
      target:submit({ cockpit_control = true })
      if not target.current_request and #target._cockpit.queue == 0 then error('Submission did not start') end
      record('sent')
      item.delivery = 'sent'
      delivered[item.origin .. '/' .. item.id] = item.reply
      render(current_items)
    end)
    if queued or not ok then
      target.ui:unlock_buf()
      api.nvim_buf_set_lines(target.bufnr, target.header_line, -1, false, draft)
      if not queued then target._cockpit.draft = nil end
    end
    if not ok then vim.notify('Reply remains pending: ' .. tostring(err)) end
    refresh()
  end
  local function reply()
    local item = rows[api.nvim_win_get_cursor(0)[1]]
    if not item then return end
    if item.category == 'manual' then close_request(item); return end
    local key = item.origin .. '/' .. item.id
    if waiting[key] then return end
    local target = require('agent_config_delegate').focus_origin(item.destination)
    if not target then return end
    if item.category == 'decision' or item.category == 'verification' then
      if not ready(target, item.destination) then
        vim.notify('Conversation is loading; press Enter/a again after it is ready'); return
      end
      local candidates = item.category == 'verification' and { '動いた', 'これからやる' } or item.candidates
      if not candidates or candidates == vim.NIL or #candidates == 0 then compose(target); return end
      if item.delivery and not deferred(item) then return end
      -- Capture the owning action before asynchronous free-text input or polling.
      item = vim.deepcopy(item)
      local choices = vim.list_extend(vim.deepcopy(candidates), { 'Other (describe)', 'Cancel' })
      vim.ui.select(choices, { prompt = item.title }, function(choice, index)
        if not index or index > #candidates + 1 then return end
        local function submit(content)
          if not content or vim.trim(content) == '' then return end
          if not ready(target, item.destination) then
            vim.notify('Conversation is loading; press Enter/a again after it is ready'); return
          end
          send_reply(item, target, content)
        end
        if index <= #candidates then submit(candidates[index])
        else vim.ui.input({ prompt = 'Response: ' }, submit) end
      end)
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
    local selected = vim.fn.confirm('Close request: ' .. item.title, '&Done\n&No longer needed\n&Cancel', 3)
    if selected ~= 1 and selected ~= 2 then return end
    local choice = selected == 1 and 'Done' or 'No longer needed'
    vim.ui.input({ prompt = selected == 1 and 'Result (optional): ' or 'Reason (optional): ' }, function(detail)
      if detail == nil then return end
      local delegate = require('agent_config_delegate')
      local target = delegate.focus_origin(item.destination)
      if not target then return end
      local connection = target.acp_connection
      if not connection or not connection:is_connected() or connection.session_id ~= item.destination.session then
        vim.notify('Conversation is loading; press Enter again after it is ready'); return
      end
      local resolution = choice .. (vim.trim(detail) ~= '' and ': ' .. detail or '')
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
    local result = vim.system({ 'agent-task', 'action' }, { text = true,
      stdin = vim.json.encode({ op = 'jump', origin = item.origin, id = item.id, worker = item.worker }),
    }):wait()
    if result.code ~= 0 then vim.notify('Worker unavailable: ' .. (result.stderr ~= '' and result.stderr or result.stdout)) end
  end, { buffer = buffer, desc = 'Open explicitly associated worker pane' })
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
    for _, item in ipairs(items) do
      if (item.delivery ~= 'sent' or deferred(item)) and not (delivered[item.origin .. '/' .. item.id] and
          vim.deep_equal(delivered[item.origin .. '/' .. item.id], item.reply)) then
        local first = #lines + 1
        table.insert(lines, (type(item.created_at) == 'number' and os.date('%m:%d-%H:%M', math.floor(item.created_at)) or 'Time unknown') ..
          string.format('[%-6s]', categories[item.category] or item.category) ..
          require('agent_config_delegate').origin_title(item.destination))
        table.insert(lines, item.title)
        vim.list_extend(lines, vim.split(item.request, '\n', { plain = true }))
        local operation_row = #lines + 1
        if item.category == 'decision' then
          table.insert(lines, 'Enter: answer in owning conversation' ..
            (item.candidates and item.candidates ~= vim.NIL and #item.candidates > 0 and ' (choose answer or Other)' or ' (free text)'))
          if item.candidates and item.candidates ~= vim.NIL then
            for _, candidate in ipairs(item.candidates) do table.insert(lines, 'Choice: ' .. candidate) end
          end
        elseif item.category == 'verification' then
          table.insert(lines, 'Enter: choose 動いた, これからやる, Other (describe), Cancel')
          if deferred(item) then table.insert(lines, 'Verification incomplete: これからやる; Enter to report a later result') end
        elseif item.category == 'manual' then
          table.insert(lines, 'Enter: close request and report result')
        elseif item.reply and item.reply ~= vim.NIL then
          table.insert(lines, item.delivery == 'pending' and 'Pending / inspect owning conversation (Enter)' or 'Enter: send registered reply to owning conversation')
          vim.list_extend(lines, vim.split(item.reply.content, '\n', { plain = true }))
        else
          table.insert(lines, 'Enter: open owning conversation (no registered reply)')
        end
        lines[operation_row] = lines[operation_row] .. ' | Space: open worker pane'
        for row = first, #lines do mapped[row] = item end
        table.insert(lines, '')
      end
    end
    show(#lines > 0 and lines or { 'No action required.' }, mapped)
  end
  refresh = function()
    if stopped or busy then return end
    busy = true
    local ok, err = pcall(vim.system, { 'agent-task', 'action' }, {
      text = true, stdin = vim.json.encode({ op = 'list', directory = require('agent_config_progress').directory(),
        workspace = workspace }),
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
  show({ 'Loading actions...' })
  timer:start(0, 3000, vim.schedule_wrap(refresh))
end

return M
