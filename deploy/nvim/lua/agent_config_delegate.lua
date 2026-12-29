-- Opened by agent-task edit; the Visual mapping captures the active selection.
local M = {}
local workspace, plan_buffer
local conversations = {}
local serial = 0
local routes = {}
local default_chat
local internal_tab_switch = false
local cursor_sections = {}
local pane_ratio

local function pane_widths(target)
  if not target then return end
  local chat, editor = target.ui.winnr, target._cockpit.editor
  if not chat or not editor or not vim.api.nvim_win_is_valid(chat) or
      not vim.api.nvim_win_is_valid(editor) then return end
  return vim.api.nvim_win_get_width(chat), vim.api.nvim_win_get_width(editor)
end

local function apply_pane_ratio(target)
  if not pane_ratio then return end
  local left, right = pane_widths(target)
  if left then
    vim.api.nvim_win_set_width(target.ui.winnr, math.floor((left + right) * pane_ratio + 0.5))
  end
end

local function select_tab(tab)
  internal_tab_switch = true
  vim.api.nvim_set_current_tabpage(tab)
  internal_tab_switch = false
end

local function cursor_section(window)
  if not vim.api.nvim_win_is_valid(window) or vim.api.nvim_win_get_buf(window) ~= plan_buffer then return end
  local section = require('agent_config_sections').at(plan_buffer, vim.api.nvim_win_get_cursor(window)[1])
  return section and section.key, section and not section.id
end

local function remember_cursor(window)
  cursor_sections[window] = cursor_section(window) or false
end
local function pending_count(target)
  local queue = target._cockpit.queue
  return #queue - (queue[1] and queue[1].state == 'Sending' and 1 or 0)
end
local function active()
  return conversations[vim.api.nvim_get_current_tabpage()]
end

function M.current_identity()
  local target = active()
  local connection = target and target.acp_connection
  if connection and connection.session_id then
    return { workspace = connection._agent_config_workspace, adapter = target.adapter.name, session = connection.session_id }
  end
end

local function planner_label(target, title, category)
  if target and target == default_chat then
    return title and ('Default: ' .. title) or 'Default'
  end
  if title then return title end
  if target then return '(' .. target._cockpit.number .. ') ' .. category end
  return category
end

-- Native tab pages share the plan buffer while retaining independent chat buffers.
function M.tabline()
  local labels = {}
  for index, tab in ipairs(vim.api.nvim_list_tabpages()) do
    local target = conversations[tab]
    if target then
      local name = require('agent_config_planner_state').title(target)
      local cockpit = target._cockpit
      if cockpit.task_name or cockpit.ledger_name then
        name = planner_label(target, cockpit.task_name, name)
      end
      name = vim.fn.strcharpart(name, 0, 24):gsub('%%', '%%%%') .. (cockpit.windows or '')
      if target._cockpit.plan_task then name = name .. ' ' .. target._cockpit.plan_task:sub(1, 8) end
      local selected = tab == vim.api.nvim_get_current_tabpage()
      local state = target._cockpit.session_state
      if state == 'Working' and target._cockpit.session_attention then state = 'Attention' end
      local highlight = state and ('AgentCockpit' .. state .. (selected and 'Sel' or ''))
        or (selected and 'TabLineSel' or 'AgentCockpitTab')
      table.insert(labels, '%' .. index .. 'T%#' .. highlight .. '# ' ..
        name .. (target._cockpit.spinner and (' ' .. target._cockpit.spinner) or '') ..
        ' %T')
    end
  end
  return table.concat(labels, '%#TabLineFill# ') .. '%#TabLineFill#%=%@v:lua.AgentCockpitNew@ + %X'
end

function M.new(section_key, section_title)
  if not plan_buffer or not vim.api.nvim_buf_is_valid(plan_buffer) then return M.open() end
  vim.cmd('tabnew')
  vim.api.nvim_win_set_buf(0, plan_buffer)
  local tab = vim.api.nvim_get_current_tabpage()
  local ok, target = pcall(M.open, true, type(section_key) == 'string' and section_key or nil, nil, section_title)
  if not ok or not target then
    if vim.api.nvim_tabpage_is_valid(tab) then
      select_tab(tab)
      vim.cmd('tabclose')
    end
    if not ok then error(target, 0) end
  end
  return target
end

local function notify(message)
  vim.notify('agent-task: ' .. message, vim.log.levels.INFO)
end

-- Human-selected scope belongs to this live editor conversation, never the origin
-- registry. Delivery order decides scope for queued Me input; system work does
-- not inherit it. A reset/new session cannot inherit the previous session's scope.
local function scope_targets(target)
  local scope = target._cockpit.plan_scope
  if scope and scope.session == target.acp_connection.session_id then return scope.targets end
  target._cockpit.plan_scope = nil
  return {}
end

function M.scope(choice)
  local target = active()
  if not target then return end
  if choice == 'chat' then
    if target.current_request or #target._cockpit.queue > 0 then
      notify('Scope change requires an idle conversation with an empty queue; queued input retains its scope'); return
    end
    target._cockpit.plan_scope = nil
  elseif choice ~= '' then
    notify('Use :CockpitScope chat for independent chat work, or select another saved plan item'); return
  end
  local targets = scope_targets(target)
  notify(#targets > 0 and ('Plan scope: ' .. table.concat(targets, ', ') ..
    '; select another item to change target, or :CockpitScope chat for independent work') or 'Scope: independent chat')
end

-- Preserve live Plan routes; a removed heading alone never proves completion.
local function cleanup_eligible(target)
  local state, connection = target._cockpit, target.acp_connection
  if target == default_chat then return false end
  for _, section in ipairs(require('agent_config_sections').saved(plan_buffer)) do
    if routes[section.key] == target then return false end
  end
  if not vim.api.nvim_tabpage_is_valid(state.tab) or not vim.api.nvim_buf_is_valid(target.bufnr)
      or not connection or not connection:is_connected() or not connection.session_id or target.current_request or target.tool_orchestrator
      or connection._active_prompt or state.sending or state.execution or state.handoff_staging
      or state.recovery_pending or #state.queue > 0 or #(state.cancelled or {}) > 0
      or vim.trim(table.concat(state.draft or {}, '\n')) ~= ''
      or require('agent_config_input').message(target) then return false end
  -- An additional user window could contain valuable state outside this layout.
  for _, win in ipairs(vim.api.nvim_tabpage_list_wins(state.tab)) do
    local buffer = vim.api.nvim_win_get_buf(win)
    if win ~= state.editor and buffer ~= target.bufnr and not vim.b[buffer].agent_config_human_only then
      return false
    end
    if win == state.editor and buffer ~= plan_buffer then return false end
  end
  local status = require('agent_config_handoff').call({ op = 'cleanup-status',
    origin = require('agent_config_worker_notifications').origin(target) })
  return status.eligible == true
end

-- Closing a chat deletes its buffer and stops its request. Report live work
-- that would be lost; nil means the layout can close.
local function live_work(target)
  local cockpit = target._cockpit
  if target.current_request or target.tool_orchestrator or cockpit.sending or cockpit.execution
      or cockpit.handoff_staging or cockpit.recovery_pending or #cockpit.queue > 0
      or #(cockpit.cancelled or {}) > 0 or vim.trim(table.concat(cockpit.draft or {}, '\n')) ~= ''
      or require('agent_config_input').has_cleanup_input(target) then
    return 'unsaved or active work'
  end
  for _, win in ipairs(vim.api.nvim_list_wins()) do
    local buffer = vim.api.nvim_win_get_buf(win)
    if (vim.api.nvim_win_get_tabpage(win) == cockpit.tab and win ~= cockpit.editor and win ~= target.ui.winnr)
        or (buffer == target.bufnr and win ~= target.ui.winnr)
        or (win == cockpit.editor and buffer ~= plan_buffer) then
      return 'additional view'
    end
  end
end

local function close_layout(target)
  local tab = target._cockpit.tab
  conversations[tab] = nil
  if default_chat == target then default_chat = nil end
  for key, routed in pairs(routes) do if routed == target then routes[key] = nil end end
  target:close()
  if vim.api.nvim_tabpage_is_valid(tab) and #vim.api.nvim_list_tabpages() > 1 then
    vim.cmd('tabclose ' .. vim.api.nvim_tabpage_get_number(tab))
  end
end

function M.refresh()
  local candidates = {}
  for _, tab in ipairs(vim.api.nvim_list_tabpages()) do
    local target = conversations[tab]
    if target then
      if target._cockpit.refresh_logs then target._cockpit.refresh_logs() end
      local ok, eligible = pcall(cleanup_eligible, target)
      if not ok then notify('Planner cleanup unavailable: ' .. tostring(eligible))
      elseif eligible then candidates[#candidates + 1] = target end
    end
  end
  vim.cmd('redrawtabline')
  if #candidates == 0 then return end
  vim.ui.select(candidates, { prompt = 'Close an unused idle Planner tab (cancel to keep all):',
    format_item = function(target)
      return require('agent_config_planner_state').title(target)
    end,
  }, function(target)
    if not target then return end
    local ok, err = pcall(function()
      assert(cleanup_eligible(target), 'Planner changed; tab retained')
      close_layout(target)
    end)
    if not ok then notify('Planner cleanup: ' .. tostring(err)) end
  end)
end

local function run(action, data, callback, failure)
  local ok, err = pcall(vim.system, { 'agent-task', action }, {
    stdin = vim.json.encode(data), text = true,
  }, function(result)
    vim.schedule(function()
      local decoded, value = pcall(vim.json.decode, result.stdout or '')
      if not decoded then
        failure('CLI failed: ' .. (result.stderr or '') .. (result.stdout or ''))
      elseif result.code ~= 0 or value.error then
        failure(value.error or result.stderr or 'CLI failed')
      else
        callback(value, result.code)
      end
    end)
  end)
  if not ok then failure(tostring(err)) end
end

local function scratch(lines)
  vim.cmd('botright new')
  local buffer = vim.api.nvim_get_current_buf()
  vim.bo[buffer].buftype = 'nofile'
  vim.bo[buffer].bufhidden = 'wipe'
  vim.bo[buffer].swapfile = false
  vim.api.nvim_buf_set_lines(buffer, 0, -1, false, lines)
  vim.bo[buffer].modifiable = false
  return buffer
end

local function failed(target, entry, reason, closing)
  if entry.fail and not (closing and entry.state ~= 'Sending') then
    local ok, err = pcall(entry.fail)
    if not ok then reason = tostring(reason) .. '; cannot persist failure: ' .. tostring(err) end
  end
  entry.error = tostring(reason)
  entry.state = 'Failed'
  notify('Queued request failed: ' .. entry.error .. '; inspect :CockpitQueue (not retried automatically)')
  vim.cmd('redrawtabline')
end

function M.queue()
  local target = active()
  if not target then return end
  local lines = { 'Queued requests: ' .. #target._cockpit.queue,
    'Scope: ' .. (#scope_targets(target) > 0 and table.concat(scope_targets(target), ', ') or 'independent chat'),
    'Watcher: ' .. (not require('agent_config_continuation').enabled() and 'off (AGENT_CONFIG_AUTO_CONTINUE=1 to enable)' or
      target._cockpit.continuation_paused and 'paused (:CockpitResume)' or 'enabled') }
  if (target._cockpit.recovered_workers or 0) > 0 then
    table.insert(lines, 'Recovered workers: ' .. target._cockpit.recovered_workers ..
      '. Workers run independently; pending notifications use this queue. ' ..
      'Uncertain deliveries require review; interrupted ACP operations are not replayed.')
  end
  local continuation = target._cockpit.continuation
  if continuation then
    table.insert(lines, 'Continuation checked: ' .. continuation.checked .. '; ' .. continuation.state ..
      '; Next actor: ' .. continuation.actor)
    table.insert(lines, continuation.reason)
  else
    table.insert(lines, 'Continuation: not checked yet')
  end
  for index, entry in ipairs(target._cockpit.queue) do
    table.insert(lines, index .. '. ' .. entry.state .. (entry.error and (': ' .. entry.error) or ''))
    vim.list_extend(lines, vim.split(entry.prompt, '\n', { plain = true }))
  end
  for index, entry in ipairs(target._cockpit.cancelled or {}) do
    table.insert(lines, 'Cancelled ' .. index .. (entry.error and (': ' .. entry.error) or ''))
    vim.list_extend(lines, vim.split(entry.prompt, '\n', { plain = true }))
  end
  scratch(lines)
end

-- Keep the selected conversation even when another tab becomes active. Only the
-- head can run; uncertain failures stay here to prevent automatic duplicate sends.
local function drain(target)
  local entry = target._cockpit.queue[1]
  if not entry or entry.state ~= 'Queued' or target._cockpit.sending or target._cockpit.steering or target.current_request then return end
  if target._cockpit.parked and not require('agent_config_cockpit').wake(target) then
    failed(target, entry, 'Cannot resume parked ACP conversation'); return
  end
  if not vim.api.nvim_buf_is_valid(target.bufnr) or target.adapter ~= entry.adapter or
      not target.acp_connection or target.acp_connection.session_id ~= entry.session or
      not target.acp_connection:is_connected() then
    failed(target, entry, 'Selected ACP conversation closed or changed'); return
  end
  if entry.validate then
    local ok, valid = pcall(entry.validate)
    if not ok then failed(target, entry, valid); return end
    if not valid then
      if target._cockpit.queue[1] == entry then table.remove(target._cockpit.queue, 1) end
      return
    end
  end
  local permitted, allowed = pcall(require('agent_config_handoff').allowed, target, entry.handoff)
  if not permitted or not allowed then failed(target, entry, permitted and 'Conversation fenced by handoff; inspect original session' or allowed); return end
  entry.state = 'Sending'
  target._cockpit.sending = true
  local ok, err = pcall(function()
    if entry.claim then entry.claim() end
    local draft = vim.api.nvim_buf_get_lines(target.bufnr, target.header_line, -1, false)
    local window, cursor
    if vim.api.nvim_get_current_buf() == target.bufnr then
      cursor = vim.api.nvim_win_get_cursor(0)
      if cursor[1] > target.header_line then
        window = vim.api.nvim_get_current_win()
        cursor = { cursor[1] - target.header_line, cursor[2] }
      end
    end
    target.ui:unlock_buf()
    vim.api.nvim_buf_set_lines(target.bufnr, target.header_line, -1, false, { '' })
    target._cockpit.draft = draft
    local message = { role = 'user', content = entry.content }
    target:add_message(message)
    target:add_buf_message(message)
    notify('Sending queued request')
    target:submit({ auto_submit = true, handoff = entry.handoff })
    if window then
      vim.api.nvim_win_set_cursor(window, { target.header_line + cursor[1], cursor[2] })
    end
    if not target.current_request and entry.state == 'Sending' then error('ACP submission did not start') end
  end)
  target._cockpit.sending = false
  if not ok then failed(target, entry, err) end
  vim.cmd('redrawtabline')
end

-- One explicit command sends only the oldest pending user entry. Never skip a
-- notification, control, failed, preparing or handoff entry to reach later input.
function M.queue_send_now(target)
  target = target or active()
  if not target then return end
  local state, connection = target._cockpit, target.acp_connection
  if state.steering or state.sending then notify('Queue send-now already in progress'); return end
  local index = state.queue[1] and state.queue[1].state == 'Sending' and 2 or 1
  local entry = state.queue[index]
  if not entry or entry.state ~= 'Queued' or not entry.user_message or entry.handoff or
      entry.claim or entry.validate or entry.complete or entry.fail then
    notify('Queue send-now: oldest pending entry is not an unsent user message'); return
  end
  local text = vim.trim(entry.prompt)
  if text:match('^[/$\\]') or text == 'approved' or text == 'Approved' or text:match('^[APD]$') or text:match('^[APD]%s') then
    notify('Queue send-now: approval/control messages must wait for normal delivery'); return
  end
  if not vim.api.nvim_buf_is_valid(target.bufnr) or target.adapter ~= entry.adapter or
      not connection or connection.session_id ~= entry.session or not connection:is_connected() then
    notify('Queue send-now: selected ACP conversation closed or changed'); return
  end
  local ok, allowed = pcall(require('agent_config_handoff').allowed, target)
  if not ok or not allowed then notify('Queue send-now: handoff barrier: ' .. tostring(allowed)); return end
  local steering = require('agent_config_steering')
  local reason = steering.unsupported(connection)
  if reason then notify('Queue send-now: ' .. reason .. '; message retained'); return end
  if not target.current_request then drain(target); return end
  if target.current_request.cancelled or not connection._active_prompt or state.approval_pending then
    notify('Queue send-now: active prompt unavailable or waiting for approval'); return
  end
  -- The injected Me turn keeps the human-selected scope, including when the
  -- active request was a system continuation. Do this before possible delivery.
  if state.execution then
    local updated, err = pcall(require('agent_config_handoff').call,
      vim.tbl_extend('force', state.execution, { op = 'steer-plan-targets', plan_targets = scope_targets(target) }))
    if not updated then notify('Queue send-now: ' .. tostring(err)); return end
  end
  local owner, ticket = target.current_request, state.submission
  entry.state, state.steering = 'Steering', entry
  steering.send(connection, entry.session, entry.content, function(result, err)
    state.steering = nil
    -- Closing/cancelling detaches the queue; a late reply must never replay it.
    if ticket ~= state.submission or entry.state ~= 'Steering' then return end
    if target.acp_connection ~= connection or connection.session_id ~= entry.session then
      failed(target, entry, 'ACP identity changed during steering; delivery uncertain'); return
    end
    if result and result.outcome == 'injected' then
      state.session_attention = nil
      for i, queued in ipairs(state.queue) do
        if queued == entry then table.remove(state.queue, i); break end
      end
      entry.state = 'Injected'
      local message = { role = 'user', content = entry.content }
      target:add_message(message, { _meta = { sent = true } })
      -- The live-input wrapper preserves draft/cursor while a turn streams.
      -- A completion race has already opened a new draft: do not render over it.
      if target.current_request == owner then target:add_buf_message(message) end
      notify('Queued user message injected into the active turn')
    elseif result and result.outcome == 'promptRequired' and result.reason == 'noRunningTurn' then
      entry.state = 'Queued'
      notify('Queue send-now: no running turn; retained for normal FIFO delivery')
    else
      failed(target, entry, err or ('Steering outcome ' .. tostring(result and result.outcome) ..
        '; delivery uncertain, not retried'))
    end
    vim.cmd('redrawtabline')
  end)
end

local function watch_queue(target)
  if target._cockpit.queue_timer then return end
  local timer = vim.uv.new_timer()
  target._cockpit.queue_timer = timer
  timer:start(50, 50, vim.schedule_wrap(function()
    if timer:is_closing() then return end
    local entry = target._cockpit.queue[1]
    if not entry or entry.error then
      timer:stop(); timer:close(); target._cockpit.queue_timer = nil
      return
    end
    drain(target)
  end))
end

-- System/user-result messages use the same FIFO without consuming Me drafts or
-- invoking the explicit editor approval hook.
function M.enqueue(target, content, session, selection)
  local entry = { prompt = content, content = content,
    adapter = target.adapter, session = session, state = 'Queued' }
  if selection then
    entry.content = content .. require('agent_config_continuation').selection(target, entry, selection)
  end
  table.insert(target._cockpit.queue, entry)
  watch_queue(target)
  return entry
end

function M.stage(source)
  local tab, window = vim.api.nvim_get_current_tabpage(), vim.api.nvim_get_current_win()
  local successor = M.new(nil, source._cockpit.section_title)
  if successor then
    successor._cockpit.handoff_staging = true
    -- Constructor-generated context labels are not a human draft. This new
    -- buffer has not yielded to the user; subsequent input is never cleared.
    require('agent_config_input').clear(successor)
  end
  select_tab(tab)
  if vim.api.nvim_win_is_valid(window) then vim.api.nvim_set_current_win(window) end
  return successor
end

function M.activate(source, successor)
  local save = source.acp_connection._agent_config_save_session
  if save then save(successor.acp_connection.session_id) end
  successor.acp_connection._agent_config_save_session = save
  if default_chat == source then default_chat = successor end
  for key, target in pairs(routes) do if target == source then routes[key] = successor end end
  successor._cockpit.label = source._cockpit.label
  source._cockpit.label = (source._cockpit.label or 'Source') .. ' (' .. source._cockpit.number .. ')'
  if vim.api.nvim_get_current_tabpage() == source._cockpit.tab then
    select_tab(successor._cockpit.tab)
    vim.api.nvim_set_current_win(successor._cockpit.editor)
  end
end

local function setup_plan()
  if not plan_buffer then
    plan_buffer = vim.api.nvim_get_current_buf()
    require('agent_config_plan').setup(plan_buffer)
    vim.keymap.set('n', '<Space>ao', M.pick, { buffer = plan_buffer })
    require('agent_config_continuation').plan_watch(plan_buffer, workspace)
    remember_cursor(vim.api.nvim_get_current_win())
    vim.api.nvim_create_autocmd({ 'CursorMoved', 'CursorMovedI' }, {
      buffer = plan_buffer,
      callback = function(event)
        local window = vim.api.nvim_get_current_win()
        local source = active()
        if not source or window ~= source._cockpit.editor then return end
        local ok, key, is_default = pcall(cursor_section, window)
        if not ok then cursor_sections[window] = nil; return end
        key = key or false
        local previous = cursor_sections[window]
        cursor_sections[window] = key
        if event.event ~= 'CursorMoved' or vim.fn.mode() ~= 'n' then return end
        if previous == nil or previous == key then return end
        local target = routes[key] or (is_default and default_chat)
        if not target or target == source or not vim.api.nvim_buf_is_valid(target.bufnr) or
            not vim.api.nvim_tabpage_is_valid(target._cockpit.tab) or
            not vim.api.nvim_win_is_valid(target._cockpit.editor) or
            vim.api.nvim_win_get_buf(target._cockpit.editor) ~= plan_buffer then return end
        local position = vim.api.nvim_win_get_cursor(window)
        select_tab(target._cockpit.tab)
        vim.api.nvim_set_current_win(target._cockpit.editor)
        vim.api.nvim_win_set_cursor(target._cockpit.editor, position)
        remember_cursor(target._cockpit.editor)
      end,
    })
    vim.api.nvim_create_autocmd('TabLeave', {
      callback = function()
        local left, right = pane_widths(active())
        if left then pane_ratio = left / (left + right) end
      end,
    })
    vim.api.nvim_create_autocmd('TabEnter', {
      callback = function()
        local target = active()
        if not target then return end
        apply_pane_ratio(target)
        local editor = target._cockpit.editor
        if not editor or not vim.api.nvim_win_is_valid(editor) or
            vim.api.nvim_win_get_buf(editor) ~= plan_buffer then return end
        if not internal_tab_switch and vim.fn.mode() == 'n' then
          local ok, sections = pcall(require('agent_config_sections').saved, plan_buffer)
          if not ok then notify(tostring(sections)); return end
          local row, id = nil, target._cockpit.plan_task
          if id then
            local marker = ' <!-- agent-task:' .. id .. ' -->'
            for index, line in ipairs(vim.api.nvim_buf_get_lines(plan_buffer, 0, -1, false)) do
              if line:sub(-#marker) == marker and line:match('^%- ') then
                if row then row = nil; break end
                row = index
              end
            end
          end
          if not row then
            for _, section in ipairs(sections) do
              if routes[section.key] == target then row = section.row; break end
            end
          end
          if row then vim.api.nvim_win_set_cursor(editor, { row, 0 }) end
        end
        -- TabEnter can produce a later CursorMoved; it is not a boundary crossing.
        remember_cursor(editor)
      end,
    })
    vim.api.nvim_create_autocmd({ 'TextChanged', 'TextChangedI', 'BufWritePost' }, {
      buffer = plan_buffer,
      callback = function()
        local ok, sections = pcall(require('agent_config_sections').saved, plan_buffer)
        if not ok then notify(tostring(sections)); return end
        for _, section in ipairs(sections) do
          local target = routes[section.key]
          if target then
            target._cockpit.label = section.label
            target._cockpit.section_title = section.parent and (section.parent .. ' / ' .. section.title) or section.title
          end
        end
        vim.cmd('redrawtabline')
      end,
    })
  end
end

-- Opening authenticates/resumes ACP, but never submits a user message.
function M.open(fresh, section_key, resume_origin, section_title)
  if vim.env.AGENT_CONFIG_NO_LLM == '1' then notify('Model startup disabled by --no-llm'); return end
  local chat = active()
  local chosen, _, selection_error = require('agent_config_roles').planner(resume_origin and resume_origin.adapter)
  if not chosen then notify(selection_error); return end
  if chat and vim.api.nvim_buf_is_valid(chat.bufnr) then
    require('codecompanion.interactions.chat').open({ ui = chat.ui })
    return chat
  end
  local ok, cc = pcall(require, 'codecompanion')
  if not ok then
    notify('CodeCompanion.nvim is required: ' .. (vim.g.agent_config_codecompanion_load_error or tostring(cc)))
    return
  end
  workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE or vim.fn.expand('~/cockpit-workspace')
  workspace = vim.uv.fs_realpath(workspace)
  if not workspace then notify('Cockpit workspace does not exist'); return end
  local adapter = require('codecompanion.adapters').resolve(chosen)
  if not adapter or adapter.type ~= 'acp' then notify('Configure an ACP adapter with agent-acp.lua'); return end
  require('codecompanion.config').display.chat.window.pertab = true
  local editor = vim.api.nvim_get_current_win()
  local tab = vim.api.nvim_get_current_tabpage()
  setup_plan()
  serial = serial + 1
  chat = cc.chat({
    params = { adapter = chosen },
    auto_submit = false, stop_context_insertion = true,
    window_opts = {
      layout = 'vertical', position = 'left', pertab = true,
      opts = { number = false, relativenumber = false },
    },
    callbacks = { on_created = { function(created)
      created._cockpit = { sending = false, submission = 0, queue = {}, number = serial,
        label = serial == 1 and 'Default' or nil, resume_origin = resume_origin,
        section_title = section_title or (serial == 1 and 'Default' or nil) }
      require('agent_config_prompt_choices').install()
      require('agent_config_steering').watch_approval(created)
      require('agent_config_cockpit').attach(created, workspace, fresh or serial > 1, section_key, serial == 1, resume_origin)
      local submit = created.submit
      function created:submit(opts)
        local ok, allowed = pcall(require('agent_config_handoff').allowed, self, opts and opts.handoff)
        if not ok or not allowed then
          notify(ok and 'Conversation fenced by handoff; inspect original session' or tostring(allowed)); return
        end
        -- Only an explicit editor submission is authority, never history,
        -- assistant drafts, queued auto-submit, or worker notifications.
        if not (opts and opts.auto_submit) then
          local message = require('agent_config_input').message(self)
          if not message then
            -- Empty Me submission (Ctrl+S): steer the oldest pending ordinary
            -- user message through the same guarded command. Never send a blank
            -- prompt or acquire a lease just to discover there is no input.
            if not (opts and opts.cockpit_control) then
              local queue = self._cockpit.queue
              local index = queue[1] and queue[1].state == 'Sending' and 2 or 1
              if queue[index] then M.queue_send_now(self) end
            end
            return
          end
          if message.content:match('^ ? ? ?[APD]%s*$') or message.content:match('^ ? ? ?[APD] "') then
            local result = vim.system({ vim.env.HOME .. '/.local/share/agent-config/hooks/agent-approval-marker' }, {
              stdin = vim.json.encode({ prompt = message.content, cwd = workspace }), text = true,
              env = { AGENT_APPROVAL_DIR = self._cockpit.approval_dir },
            }):wait()
            if result.code ~= 0 or result.stderr ~= '' then
              notify('Approval hook: ' .. (result.stderr or 'failed'))
            end
          end
        end
        if not (opts and opts.auto_submit) and (self.current_request or #self._cockpit.queue > 0) then
          local input = require('agent_config_input')
          local message = input.message(self)
          if not message then return end
          local session = self.acp_connection.session_id or
            (self._cockpit.parked and self.acp_connection._agent_config_last_session)
          table.insert(self._cockpit.queue, { prompt = message.content, content = message.content,
            adapter = self.adapter, session = session, state = 'Queued', user_message = not (opts and opts.cockpit_control) })
          input.clear(self)
          watch_queue(self)
          vim.cmd('redrawtabline')
          return
        end
        if self._cockpit.parked and not require('agent_config_cockpit').wake(self) then return end
        local entry = opts and opts.auto_submit and self._cockpit.queue[1]
        local targets
        if entry and entry.selected_request and entry.plan_targets and #entry.plan_targets > 0 then
          targets = entry.plan_targets
        elseif (entry and (entry.user_message or entry.selected_request)) or
            (not (opts and opts.auto_submit) and not (opts and opts.cockpit_control)) then
          targets = scope_targets(self)
        end
        local handoff = require('agent_config_handoff')
        local owner = require('agent_config_worker_notifications').origin(self)
        local acquired, lease = pcall(handoff.call, { op = 'acquire', origin = owner, transition = opts and opts.handoff,
          editor_pid = vim.fn.getpid(), acp_pid = self.acp_connection._state.handle.pid,
          plan_targets = targets,
          continuation_token = self._cockpit.queue[1] and self._cockpit.queue[1].continuation_token })
        if not acquired then notify(tostring(lease)); return end
        if entry and entry.selected_request and targets and #targets > 0 then
          self._cockpit.plan_scope = { session = self.acp_connection.session_id, targets = vim.deepcopy(targets) }
          notify('Plan scope: ' .. table.concat(targets, ', ') .. '; :CockpitScope chat ends this scope when idle')
        end
        local execution = { origin = owner, token = lease.token }
        self._cockpit.execution = execution
        self._cockpit.explicit_prompt = (entry and entry.user_message) or
          (not (opts and opts.auto_submit) and not (opts and opts.cockpit_control))
        local sent, result = pcall(submit, self, opts)
        self._cockpit.explicit_prompt = nil
        if not execution.transport_attempted and (not sent or not self.current_request) then
          handoff.release(self, execution)
        end
        if not sent then error(result) end
        return result
      end
      local ready = created.ready_for_input
      function created:ready_for_input(opts)
        ready(self, opts)
        local draft = created._cockpit.draft
        if draft and not (opts and opts.auto_submit) then
          created.ui:unlock_buf()
          vim.api.nvim_buf_set_lines(created.bufnr, created.header_line, -1, false, draft)
          created._cockpit.draft = nil
        end
      end
    end }, on_closed = { function(target)
      target._cockpit.submission = target._cockpit.submission + 1
      if target._cockpit.queue_timer then
        target._cockpit.queue_timer:stop()
        target._cockpit.queue_timer:close()
        target._cockpit.queue_timer = nil
      end
      for _, entry in ipairs(target._cockpit.queue) do
        failed(target, entry, 'Conversation closed; undelivered selection: ' .. entry.prompt, true)
      end
    end }, on_completed = { function(target, result)
      local entry = target._cockpit.queue[1]
      if not entry or entry.state ~= 'Sending' then return end
      if result.error or result.status == 'error' or (entry.handoff and result.status ~= 'success') then
        failed(target, entry, result.error or 'ACP request failed')
      else
        if entry.complete then
          local ok, err = pcall(entry.complete, result)
          if not ok then failed(target, entry, err); return end
        end
        table.remove(target._cockpit.queue, 1)
      end
      vim.cmd('redrawtabline')
    end } },
  })
  if not chat then notify('Could not open CodeCompanion chat'); return end
  -- Local cancellation can complete the UI before ACP confirms the prompt ended.
  chat:add_callback('on_completed', function()
    local lease = chat._cockpit.execution
    if lease and not lease.transport_attempted and not chat.current_request then
      require('agent_config_handoff').release(chat, lease)
    end
  end)
  local function enqueue(target, entry)
    table.insert(target._cockpit.queue, entry)
    watch_queue(target)
  end
  require('agent_config_handoff').attach(chat, plan_buffer, enqueue, M.stage, M.activate)
  require('agent_config_worker_notifications').watch(chat, watch_queue)
  require('agent_config_continuation').watch(chat, plan_buffer, watch_queue)
  conversations[tab] = chat
  default_chat = default_chat or chat
  chat._cockpit.tab = tab
  chat._cockpit.editor = editor
  apply_pane_ratio(chat)
  -- Session layouts can leave another native tab showing only this plan.
  -- Close the redundant view, keeping its buffer in the cockpit editor.
  for _, other in ipairs(vim.api.nvim_list_tabpages()) do
    if other ~= tab and not conversations[other] then
      local windows = vim.api.nvim_tabpage_list_wins(other)
      if #windows == 1 and vim.api.nvim_win_get_buf(windows[1]) == plan_buffer then
        vim.api.nvim_win_close(windows[1], false)
      end
    end
  end
  vim.o.showtabline = 2
  local function colors()
    local inactive = vim.api.nvim_get_hl(0, { name = 'TabLine', link = false })
    inactive.bg = 0xbcbcbc
    vim.api.nvim_set_hl(0, 'AgentCockpitTab', inactive)
    for state, fg in pairs({ Working = 0x006b24, Waiting = 0x9b5200, Done = 0x2356a0, Attention = 0x9b5200 }) do
      for _, selected in ipairs({ false, true }) do
        local base = vim.api.nvim_get_hl(0, { name = selected and 'TabLineSel' or 'AgentCockpitTab', link = false })
        base.fg = selected and ({ Working = 0x8aff9e, Waiting = 0xffcf70, Done = 0x9bc9ff, Attention = 0xffcf70 })[state] or fg
        base.bold = true
        vim.api.nvim_set_hl(0, 'AgentCockpit' .. state .. (selected and 'Sel' or ''), base)
      end
    end
  end
  colors()
  local group = vim.api.nvim_create_augroup('AgentCockpitTabs', { clear = true })
  vim.api.nvim_create_autocmd('ColorScheme', { group = group, callback = colors })
  _G.AgentCockpitNew = M.new
  _G.AgentCockpitTabline = M.tabline
  vim.o.tabline = '%!v:lua.AgentCockpitTabline()'
  if vim.fn.exists(':CockpitNew') == 0 then
    vim.api.nvim_create_user_command('CockpitNew', M.new, {})
    vim.api.nvim_create_user_command('CockpitActions', function()
      local target = active()
      if target then vim.api.nvim_set_current_win(require('agent_config_actions').watch(workspace, target.ui.winnr)) end
    end, {})
    vim.api.nvim_create_user_command('CockpitQueue', M.queue, {})
    vim.api.nvim_create_user_command('CockpitScope', function(opts) M.scope(opts.args) end,
      { nargs = '?', complete = function() return { 'chat' } end })
    vim.api.nvim_create_user_command('CockpitQueueSendNow', function() M.queue_send_now() end, {})
    vim.api.nvim_create_user_command('CockpitPause', function()
      require('agent_config_continuation').pause(plan_buffer, true)
      local selected = active()
      if selected then selected._cockpit.continuation_paused = true; vim.cmd('redrawtabline') end
    end, {})
    vim.api.nvim_create_user_command('CockpitResume', function()
      require('agent_config_continuation').pause(plan_buffer, false)
      local selected = active()
      if not selected then return end
      selected._cockpit.continuation_paused = false
      if require('agent_config_continuation').enabled() and selected._cockpit.continuation_poll then
        vim.schedule(selected._cockpit.continuation_poll)
      end
      vim.cmd('redrawtabline')
    end, {})
  end
  local target = chat
  -- Avoid remapping gt into CodeCompanion's gtx/gty buffer-local mappings.
  vim.keymap.set('n', 'H', 'gT', { buffer = target.bufnr, desc = 'Previous tab' })
  vim.keymap.set('n', 'L', 'gt', { buffer = target.bufnr, desc = 'Next tab' })
  vim.keymap.set('n', '<Space>af', function()
    local connection = target.acp_connection
    local session = connection and (connection.session_id or connection._agent_config_last_session)
    if not session then notify('Planner state: ACP session is not ready'); return end
    local identity = { workspace = connection._agent_config_workspace, adapter = target.adapter.name, session = session }
    local ok, err = pcall(require('agent_config_planner_state').set, identity, 'done')
    if not ok then notify('Planner state: ' .. tostring(err)); return end
    notify('Planner state: done')
    local blocker = live_work(target)
    if blocker then notify('Planner layout retained: ' .. blocker); return end
    close_layout(target)
  end, { buffer = target.bufnr, desc = 'Mark this Planner done' })
  vim.keymap.set('n', '<Space>ao', M.pick, { buffer = target.bufnr })
  vim.keymap.set('n', '<Space>aF', function() M.cleanup_planners() end,
    { buffer = target.bufnr, desc = 'Clean up done Planners' })
  vim.keymap.set({ 'n', 'i', 'x' }, '<C-c>', function()
    target._cockpit.submission = target._cockpit.submission + 1
    target._cockpit.sending = false
    if target._cockpit.queue_timer then
      target._cockpit.queue_timer:stop()
      target._cockpit.queue_timer:close()
      target._cockpit.queue_timer = nil
    end
    local cancelled = target._cockpit.queue
    -- Detach before stop() can complete a request: cancellation is not delivery.
    target._cockpit.queue = {}
    target._cockpit.cancelled = target._cockpit.cancelled or {}
    for _, entry in ipairs(cancelled) do
      if entry.state ~= 'Failed' then
        failed(target, entry, 'Cancelled; inspect chat before resubmitting')
      end
      entry.state = 'Cancelled'
      table.insert(target._cockpit.cancelled, entry)
    end
    -- ACP may have received these messages even without a completed response.
    -- Keep them in history, but exclude them from the next prompt.
    target:label_sent_items()
    if target.current_request or target.tool_orchestrator then target:stop() end
    target.ui:unlock_buf()
    vim.cmd('redrawtabline')
    vim.cmd('stopinsert')
    vim.cmd('normal! ' .. string.char(27))
  end, { buffer = target.bufnr, desc = 'Cancel ACP and return to Normal mode' })
  vim.api.nvim_create_autocmd('WinClosed', {
    pattern = { tostring(editor), tostring(target.ui.winnr) }, once = true,
    callback = function(event)
      -- Wait until either window is gone before closing the cockpit.
      vim.schedule(function()
        if conversations[tab] ~= target then return end
        if event.match == tostring(editor) then
          -- Check every tab's unsaved buffers before leaving; ACP's exit hooks
          -- disconnect chats without removing their saved session associations.
          vim.cmd('confirm qall')
          return
        end
        local windows = vim.tbl_filter(function(win)
          return not vim.b[vim.api.nvim_win_get_buf(win)].agent_config_human_only
        end, vim.api.nvim_list_wins())
        local only_chat = #windows == 1 and vim.api.nvim_win_get_buf(windows[1]) == target.bufnr
        conversations[tab] = nil
        -- Shared action buffer survives other tabs, but this view belongs to
        -- the closing notes/chat layout.
        if vim.api.nvim_tabpage_is_valid(tab) then
          for _, win in ipairs(vim.api.nvim_tabpage_list_wins(tab)) do
            if vim.b[vim.api.nvim_win_get_buf(win)].agent_config_actions then
              vim.api.nvim_win_close(win, true)
            end
          end
        end
        if vim.api.nvim_buf_is_valid(target.bufnr) then target:close() end
        if vim.api.nvim_win_is_valid(editor) then
          vim.api.nvim_set_current_win(editor)
          vim.cmd('quit')
        elseif only_chat then
          vim.cmd('quit')
        end
      end)
    end,
  })
  vim.cmd('lcd ' .. vim.fn.fnameescape(workspace))
  vim.api.nvim_set_current_win(editor)
  remember_cursor(editor)
  return chat
end

local function origin_chat(identity)
  for tab, target in pairs(conversations) do
    local connection = target.acp_connection
    if vim.api.nvim_tabpage_is_valid(tab) and connection and
        connection._agent_config_workspace == identity.workspace and
        target.adapter.name == identity.adapter and ((connection.session_id or connection._agent_config_last_session) == identity.session or
          (not connection.session_id and target._cockpit.resume_origin and
            target._cockpit.resume_origin.workspace == identity.workspace and
            target._cockpit.resume_origin.adapter == identity.adapter and
            target._cockpit.resume_origin.session == identity.session)) then
      return target, tab
    end
  end
end

function M.origin_title(identity)
  local target = origin_chat(identity)
  if target then return require('agent_config_planner_state').title(target) end
  return 'Owning conversation unavailable (open to restore)'
end

-- Match all three durable identity fields. Never route by a title, task or pane.
function M.focus_origin(identity)
  if vim.env.AGENT_CONFIG_NO_LLM == '1' then
    notify('Reply: ' .. identity.adapter .. ' / ' .. identity.session .. '; reopen plan without --no-llm to reply'); return
  end
  local existing, tab = origin_chat(identity)
  if existing then
    if not require('agent_config_cockpit').wake(existing) then return end
    select_tab(tab)
    vim.api.nvim_set_current_win(existing.ui.winnr)
    return existing
  end
  if identity.workspace ~= workspace then
    notify('Action belongs to another workspace; nothing sent'); return
  end
  vim.cmd('tabnew')
  vim.api.nvim_win_set_buf(0, plan_buffer)
  local target = M.open(true, nil, identity)
  if target then vim.api.nvim_set_current_win(target.ui.winnr) end
  return target
end

-- Discovery reads exact origins, including anonymous and removed-section sessions.
-- Explicit navigation reuses focus_origin; it does not replay interrupted input.
local function restorable_origins()
  local candidates = {}
  local directory = vim.fn.stdpath('state') .. '/agent-config/cockpit/origins'
  for _, path in ipairs(vim.fn.glob(directory .. '/*.json', false, true)) do
    local ok, identity = pcall(function()
      local identity = vim.json.decode(table.concat(vim.fn.readfile(path), '\n'))
      assert(type(identity) == 'table' and type(identity.workspace) == 'string' and
        type(identity.adapter) == 'string' and type(identity.session) == 'string', 'Invalid saved origin identity')
      return identity
    end)
    if not ok then
      notify('Cannot inspect saved Planner origin ' .. path .. ': ' .. tostring(identity))
    elseif identity.workspace == workspace and not origin_chat(identity) then
      local checked, status = pcall(require('agent_config_handoff').call, { op = 'cleanup-status', origin = path })
      if not checked then status = { eligible = false, reason = tostring(status) } end
      if status.eligible ~= true then
        candidates[#candidates + 1] = { origin = path, identity = identity, reason = status.reason }
      end
    end
  end
  return candidates
end

function M.restore()
  vim.ui.select(restorable_origins(), { prompt = 'Reopen a saved Planner (no prompt replay):',
    format_item = function(item)
      return item.identity.adapter .. ' / ' .. item.identity.session ..
        (item.reason and (' — ' .. item.reason) or '')
    end,
  }, function(item)
    if not item then return end
    local ok, err = pcall(function()
      local identity = vim.json.decode(table.concat(vim.fn.readfile(item.origin), '\n'))
      assert(vim.deep_equal(identity, item.identity), 'Saved Planner identity changed')
      M.focus_origin(identity)
    end)
    if not ok then notify('Planner restore: ' .. tostring(err)) end
  end)
end

-- Review durable identities without opening or changing their sessions.
function M.planners()
  local directory = vim.fn.stdpath('state') .. '/agent-config/cockpit/origins'
  local items = {}
  for _, path in ipairs(vim.fn.glob(directory .. '/*.json', false, true)) do
    local identity = vim.json.decode(table.concat(vim.fn.readfile(path), '\n'))
    if identity.workspace == workspace then
      local state = require('agent_config_planner_state').lookup(identity)
      if state then
        local display = path .. '.display'
        local name = vim.uv.fs_stat(display) and vim.json.decode(table.concat(vim.fn.readfile(display), '\n')).name
        items[#items + 1] = { identity = identity, name = name, state = state }
      end
    end
  end
  vim.ui.select(items, { prompt = 'Review Planner:', format_item = function(item)
    return item.state .. ' — ' .. (item.name or 'Planner') .. ' — ' .. item.identity.adapter .. ' / ' .. item.identity.session
  end }, function(item)
    if not item then return end
    vim.ui.select({ 'active', 'done', 'open' }, { prompt = 'Planner action:' }, function(state)
      if not state then return end
      if state == 'open' then M.focus_origin(item.identity); return end
      local ok, err = pcall(require('agent_config_planner_state').set, item.identity, state)
      if not ok then notify('Planner state: ' .. tostring(err)) else notify('Planner state: ' .. state) end
    end)
  end)
end

-- Disk evidence comes from `plan planners`; live tabs are checked here because
-- only this editor can observe their requests, queues, drafts and views.
local function cleanup_rows()
  local result = vim.system({ 'plan', 'planners' }, { text = true }):wait(30000)
  assert(result.code == 0, 'plan planners failed: ' .. (result.stderr or ''))
  local report = vim.json.decode(result.stdout, { luanil = { object = true, array = true } })
  assert(report.workspace == workspace, 'plan planners reported another workspace: ' .. tostring(report.workspace))
  local rows = {}
  for _, row in ipairs(report.planners) do
    local identity = { workspace = workspace, adapter = row.adapter, session = row.session }
    local target = origin_chat(identity)
    local reasons = vim.deepcopy(row.deferred)
    local blocker = target and live_work(target)
    if blocker then reasons[#reasons + 1] = 'open tab: ' .. blocker end
    rows[#rows + 1] = { identity = identity, name = row.name or row.comment, target = target, deferred = reasons }
  end
  return rows
end

-- Recheck the selected identities once, then mark and close only those still
-- free of disk and live blockers. Returns cleaned sessions and retained reasons.
local function clean_planners(identities)
  local fresh = {}
  for _, item in ipairs(cleanup_rows()) do fresh[item.identity.adapter .. '/' .. item.identity.session] = item end
  local cleaned, retained = {}, {}
  for _, identity in ipairs(identities) do
    local row = fresh[identity.adapter .. '/' .. identity.session]
    local reason = not row and 'no longer an active ledger entry'
      or #row.deferred > 0 and ('changed: ' .. table.concat(row.deferred, '; ')) or nil
    if not reason then
      local ok, err = pcall(function()
        require('agent_config_planner_state').set(identity, 'done')
        if row.target then close_layout(row.target) end
      end)
      reason = not ok and tostring(err) or nil
    end
    if reason then retained[#retained + 1] = identity.session .. ': ' .. reason
    else cleaned[#cleaned + 1] = identity.session end
  end
  return cleaned, retained
end

local function report_cleanup(cleaned, retained)
  if #cleaned > 0 then notify('Planner done: ' .. table.concat(cleaned, ', ')) end
  if #retained > 0 then notify('Planner retained: ' .. table.concat(retained, '; ')) end
end

-- Nothing is preselected. The user picks one entry, or explicitly picks the
-- "all listed candidates" item and confirms; the picker then reopens with
-- rechecked rows.
function M.cleanup_planners()
  local ok, rows = pcall(cleanup_rows)
  if not ok then notify('Planner cleanup: ' .. tostring(rows)); return end
  if #rows == 0 then notify('Planner cleanup: no active ledger entries'); return end
  table.sort(rows, function(a, b) return (#a.deferred == 0) and #b.deferred > 0 end)
  local candidates = vim.tbl_filter(function(row) return #row.deferred == 0 end, rows)
  if #candidates > 1 then table.insert(rows, 1, { all = candidates }) end
  vim.ui.select(rows, { prompt = 'Mark Planners done and close their tabs (cancel to stop):',
    format_item = function(row)
      if row.all then return 'all ' .. #row.all .. ' listed candidates' end
      local label = (row.name or 'Planner') .. ' — ' .. row.identity.adapter .. ' / ' .. row.identity.session
        .. (row.target and ' [open]' or ' [no tab]')
      if #row.deferred == 0 then return 'candidate — ' .. label end
      return 'deferred — ' .. label .. ' — ' .. table.concat(row.deferred, '; ')
    end,
  }, function(row)
    if not row then return end
    local function run(identities)
      local done, cleaned, retained = pcall(clean_planners, identities)
      if done then report_cleanup(cleaned, retained) else notify('Planner cleanup: ' .. tostring(cleaned)) end
      vim.schedule(M.cleanup_planners)
    end
    if row.all then
      vim.ui.select({ 'No', 'Yes' }, { prompt = 'Mark all ' .. #row.all .. ' listed candidates done and close their tabs?' },
        function(answer)
          if answer ~= 'Yes' then vim.schedule(M.cleanup_planners); return end
          run(vim.tbl_map(function(item) return item.identity end, row.all))
        end)
    elseif #row.deferred > 0 then
      notify('Planner retained: ' .. table.concat(row.deferred, '; '))
      vim.schedule(M.cleanup_planners)
    else
      run({ row.identity })
    end
  end)
end

local function update_planner_title(target, row)
  local cockpit = target._cockpit
  cockpit.task_name = row.title
  cockpit.ledger_name = row.ledger_name
  cockpit.windows = row.windows
end

-- Discover closed owners without creating an ACP session for each ledger entry.
local function planner_rows(mode, callback, done)
  local rows, paths = {}, {}
  for _, item in ipairs(require('agent_config_planner_state').entries(workspace)) do
    local id, path = item.identity, item.origin
    local target = origin_chat(id)
    local inspect = mode == 'pick' or item.state == 'active'
    if mode == 'notify' then
      inspect = inspect and (not target or target == default_chat)
        and (vim.uv.fs_stat(path .. '.workers') or vim.uv.fs_stat(path .. '.actions/.predecessor'))
    end
    if inspect then
      local ok, record = pcall(function() return vim.json.decode(table.concat(vim.fn.readfile(path), '\n')) end)
      if ok and vim.deep_equal(record, id) then
        rows[path] = item
        paths[#paths + 1] = path
      else
        notify('Cannot restore Planner with missing or invalid origin: ' .. path)
      end
    end
  end
  if #paths == 0 then return callback({}) end
  local function receive(result)
    if result.code ~= 0 then notify('Planner inspection failed: ' .. result.stderr); return end
    local list = vim.json.decode(result.stdout, { luanil = { object = true } })
    for _, row in ipairs(list) do
      local item = rows[row.origin]
      row.identity, row.state = item.identity, item.state
      local target = origin_chat(item.identity)
      row.ledger_name = item.name
      local category = (target and target._cockpit.section_title) or item.name
      row.name = planner_label(target, row.title, category or (item.identity.adapter .. ' / ' .. item.identity.session))
      row.windows = #row.windows > 0 and (' #' .. table.concat(row.windows, ',#')) or ''
      if target then update_planner_title(target, row) end
      if row.error then notify('Planner ' .. row.name .. ': ' .. row.error) end
    end
    callback(list)
  end
  local args = { 'codex-delegate', '--ocp', 'planners' }
  local opts = { text = true, stdin = vim.json.encode({ origins = paths, editor_pid = vim.fn.getpid(),
    mode = mode }) }
  if mode == 'pick' then return receive(vim.system(args, opts):wait()) end
  vim.system(args, opts, vim.schedule_wrap(function(result)
    done(pcall(receive, result))
  end))
  return true
end

local function open_row(row)
  local identity = vim.json.decode(table.concat(vim.fn.readfile(row.origin), '\n'))
  assert(vim.deep_equal(identity, row.identity), 'Saved Planner identity changed')
  local target = M.focus_origin(identity)
  if target then update_planner_title(target, row) end
  return target
end

function M.pick()
  planner_rows('pick', function(rows)
    vim.cmd('redrawtabline')
    vim.ui.select(rows, { prompt = 'Open Planner:', format_item = function(row)
      return row.name .. row.windows .. ' [' .. row.state .. (origin_chat(row.identity) and ', open' or ', closed')
        .. '] ' .. table.concat(row.workers, ', ') .. ' — ' .. row.identity.adapter .. '/' .. row.identity.session
    end }, function(row) if row then open_row(row) end end)
  end)
end

local scanning, pending
local function run_scan()
  local request = pending
  pending = nil
  if not vim.api.nvim_buf_is_loaded(plan_buffer) or vim.env.AGENT_CONFIG_NO_LLM == '1' then return end
  -- Both full scans include notifications, but startup also restores chats
  -- when continuation is disabled. Keep that intent alongside a pending tick.
  local clock = request.tick
  local mode = clock and 'tick' or request.start and 'start' or 'notify'
  if mode == 'notify' and request.notify ~= default_chat then return end
  scanning = true
  local function done(ok, err)
    scanning = false
    if not ok then notify('Planner scan: ' .. tostring(err)) end
    if pending then run_scan() end
  end
  local ok, started = pcall(planner_rows, mode, function(rows)
    if not vim.api.nvim_buf_is_loaded(plan_buffer) then return end
    local window = vim.api.nvim_get_current_win()
    for _, row in ipairs(rows) do
      local target = origin_chat(row.identity)
      local resume = row.actionable and mode == 'tick' and not clock.paused
        and require('agent_config_continuation').enabled()
      local restore = request.start and (row.actionable or
        (row.running and not require('agent_config_continuation').enabled()))
      if not target and (row.notification or resume or restore) then
        if require('agent_config_planner_state').lookup(row.identity) == 'active' then
          target = open_row(row)
          if target and resume then
            if target.acp_connection:is_connected() then target._cockpit.continuation_poll()
            else target._cockpit.resume_task_session = row.identity.session end
          end
          if vim.api.nvim_win_is_valid(window) then vim.api.nvim_set_current_win(window) end
        end
      elseif target then
        if target._cockpit.parked and row.notification then
          -- Managed reports retain the existing notification delivery route.
          require('agent_config_cockpit').wake(target)
        elseif row.finished and not row.error and not row.notification and not row.running
            and target ~= default_chat and vim.api.nvim_get_mode().mode == 'n'
            and target._cockpit.tab ~= vim.api.nvim_get_current_tabpage() and not live_work(target)
            and not target.acp_connection._active_prompt and not target._cockpit.steering
            and not target._cockpit.continuation_paused
            and (target.acp_connection:is_connected() or target._cockpit.parked) then
          close_layout(target)
        elseif mode == 'tick' and require('agent_config_continuation').enabled() and not clock.paused
            and row.parkable and not row.error and not row.notification
            and vim.api.nvim_get_mode().mode == 'n'
            and live_work(target) ~= 'unsaved or active work'
            and not target.acp_connection._active_prompt and not target._cockpit.steering
            and not target._cockpit.continuation_paused and not target._cockpit.resume_task_session
            and not target._cockpit.waking and not target._cockpit.parked
            and target.acp_connection:is_connected() and target.acp_connection:can_load_session()
            and target.acp_connection._agent_config_last_session == row.identity.session then
          -- Keep the tab, its route and the plan timer. Only the idle ACP
          -- transport is stopped; workers and their exact sessions continue.
          target._cockpit.parked = true
          target.acp_connection:disconnect()
        end
      end
    end
    vim.cmd('redrawtabline')
  end, done)
  if not ok or not started then done(ok, started) end
end

function M.scan(mode, clock)
  if not plan_buffer or not workspace or vim.env.AGENT_CONFIG_NO_LLM == '1' then return end
  if mode == 'notify' and clock ~= default_chat then return end
  pending = pending or {}
  pending[mode] = clock or true
  if not scanning then run_scan() end
end

function M.start()
  workspace = vim.uv.fs_realpath(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE or vim.fn.expand('~/cockpit-workspace'))
  if vim.env.AGENT_CONFIG_NO_LLM == '1' then
    plan_buffer = vim.api.nvim_get_current_buf()
    require('agent_config_plan').setup(plan_buffer)
  else
    setup_plan()
  end
  local editor = vim.api.nvim_get_current_win()
  if vim.fn.exists(':CockpitPause') == 0 then
    vim.api.nvim_create_user_command('CockpitPause', function()
      require('agent_config_continuation').pause(plan_buffer, true)
    end, {})
    vim.api.nvim_create_user_command('CockpitResume', function()
      require('agent_config_continuation').pause(plan_buffer, false)
    end, {})
  end
  vim.api.nvim_set_current_win(editor)
  if vim.env.AGENT_CONFIG_NO_LLM == '1' then return end
  if require('agent_config_plan').has_assigned_tasks(plan_buffer) then
    local ok, err = pcall(require('agent_config_sections').saved, plan_buffer)
    if not ok then notify(tostring(err)) end
  end
  local chat = M.open()
  if not chat then return end
  if vim.fn.exists(':CockpitPlanners') == 0 then
    vim.api.nvim_create_user_command('CockpitPlanners', M.planners, {})
    vim.api.nvim_create_user_command('CockpitPlannerCleanup', M.cleanup_planners, {})
  end
  if vim.fn.exists(':CockpitRestore') == 0 then
    vim.api.nvim_create_user_command('CockpitRestore', M.restore, {})
  end
  if chat.acp_connection.session_id then M.scan('start')
  else chat._cockpit.start_scan = function() M.scan('start') end end
  return chat
end

-- Registration only happens for a selection, never for the + button.
function M.route(buffer, first, last)
  local section = require('agent_config_sections').register(buffer, first, last)
  local target = routes[section.key]
  if not target and not section.id then target = default_chat end
  if target and (not vim.api.nvim_buf_is_valid(target.bufnr) or
      not vim.api.nvim_tabpage_is_valid(target._cockpit.tab)) then target = nil end
  local section_title = section.parent and (section.parent .. ' / ' .. section.title) or section.title
  if not target and section.id and default_chat then
    local identity = require('agent_config_cockpit').section_identity(default_chat.adapter.name, section.key)
    if identity then
      target = M.focus_origin(identity)
      if not target then return end
    end
  end
  if not target then target = M.new(section.id and section.key or nil, section_title) end
  if not target then return end -- M.open already reported the specific failure.
  routes[section.key] = target
  if not section.id then default_chat = target end
  target._cockpit.label = section.label or section.title
  target._cockpit.section_title = section_title
  select_tab(target._cockpit.tab)
  vim.api.nvim_win_set_buf(target._cockpit.editor, buffer)
  vim.api.nvim_set_current_win(target._cockpit.editor)
  vim.cmd('redrawtabline')
  return target
end

local function available(target, adapter, session, reviewing)
  if (reviewing and active() ~= target) or not vim.api.nvim_buf_is_valid(target.bufnr) or target.adapter ~= adapter then
    notify('Reviewed CodeCompanion chat closed or adapter changed; review again'); return false
  end
  if session and (not target.acp_connection or target.acp_connection.session_id ~= session) then
    notify('Reviewed ACP session changed; review again'); return false
  end
  if not target.acp_connection or not target.acp_connection:is_connected() then
    notify('ACP workspace session is not ready; nothing sent'); return false
  end
  return true
end

-- Use the same FIFO as action results; never consume either conversation's draft.
function M.route_existing(result)
  assert(#result.continuations == 1, 'Expected one verified lead')
  local item = result.continuations[1]
  local route = require('agent_config_handoff').call({ op = 'route', origin = item.origin })
  local owner = assert(M.focus_origin(route.identity), 'Owning conversation unavailable')
  if item.reselection then
    if owner.acp_connection:is_connected() then
      owner._cockpit.continuation_poll()
    else
      -- A reopened tab has no session until ACP finishes loading its history.
      owner._cockpit.resume_task_session = route.identity.session
    end
    notify('Checking existing work in its owning conversation')
  else
    M.enqueue(owner, item.content, owner.acp_connection and owner.acp_connection.session_id, item.request)
    notify('Original request queued once in the owning conversation')
  end
end

local function confirm_or_send(request, task, target, adapter, session, ticket, entry, confirmed)
  local buffer
  local consumed = false
  local reviewing = not confirmed and vim.env.AGENT_CONFIG_DELEGATE_CONFIRM == '1'
  local function answer(yes)
    if consumed then return end
    consumed = true
    if buffer and vim.api.nvim_buf_is_valid(buffer) then vim.api.nvim_buf_delete(buffer, { force = true }) end
    local function remove_review()
      for i, item in ipairs(target._cockpit.queue) do
        if item == entry then table.remove(target._cockpit.queue, i); break end
      end
    end
    if not yes then remove_review(); notify('Cancelled'); return end
    if ticket ~= target._cockpit.submission then return end
    if not available(target, adapter, session, reviewing) then
      if reviewing then remove_review() else failed(target, entry, 'Selected conversation unavailable') end
      return
    end
    run('send', { request = request, reviewed = task, confirmed = true }, function(result)
      if ticket ~= target._cockpit.submission then return end
      if result.completion then
        local ok, err = pcall(require('agent_config_plan').mark, request, result.completion)
        if not ok then failed(target, entry, err); return end
        -- Our own marker insertion must not invalidate another rapid selection.
        local original = request.editor_lines
        local updated = require('agent_config_plan').marked(original, result.completion)
        for _, conversation in pairs(conversations) do
          for _, queued in ipairs(conversation._cockpit.queue) do
            local other = queued.request
            if other and other.source == request.source and vim.deep_equal(other.editor_lines, original) then
              other.editor_lines = updated
            end
          end
        end
      end
      if result.continuations then
        local ok, err = pcall(M.route_existing, result)
        if not ok then failed(target, entry, err); return end
        remove_review()
        return
      end
      local ok, context = pcall(require('agent_config_worker_notifications').context, target)
      if not ok then failed(target, entry, context); return end
      entry.plan_targets = result.plan_targets
      local targets = result.plan_targets
      if entry.selection_number == target._cockpit.selection_number then
        target._cockpit.plan_task = type(targets) == 'table' and #targets == 1 and targets[1] or nil
      end
      local tracked, question = pcall(require('agent_config_continuation').selection, target, entry, task.prompt)
      if not tracked then failed(target, entry, question); return end
      entry.content, entry.session, entry.state = result.content .. context .. question, session, 'Queued'
      notify('Queued (' .. pending_count(target) .. ' pending)')
      vim.cmd('redrawtabline')
      watch_queue(target)
    end, function(err) failed(target, entry, err) end)
  end
  if not reviewing then
    answer(true)
    return
  end
  local lines = {
    'Send to cockpit? [Y/n] — Enter / y / yes sends; n / no / Esc / Ctrl+C cancels',
    'Conversation: ' .. (require('agent_config_planner_state').title(target)) .. '  Agent: ' .. adapter.name .. '  ACP: ' .. tostring(session) .. '  Buffer: ' .. target.bufnr,
    'Path: ' .. task.path .. '  Routing: ' .. task.mode,
    task.use and ('Checked-out branch: ' .. task.use) or 'Branch: ' .. (task.branch ~= vim.NIL and task.branch or '(agent chooses if delegating)'),
    'Source: ' .. task.source .. '  Lines: ' .. (task.start[1] + 1) .. '-' .. (task['end'][1] + 1),
    'Git authorization: ' .. task.git_authorization,
    'y submits once to the persistent CodeCompanion chat.', 'Full prompt:',
  }
  vim.list_extend(lines, vim.split(task.prompt, '\n', { plain = true }))
  buffer = scratch(lines)
  for _, key in ipairs({ 'y', 'yes', '<CR>' }) do
    vim.keymap.set('n', key, function() answer(true) end, { buffer = buffer })
  end
  for _, key in ipairs({ 'n', 'no', '<Esc>', '<C-c>', 'q' }) do
    vim.keymap.set('n', key, function() answer(false) end, { buffer = buffer })
  end
end

function M.visual(clear_context, current_planner)
  if vim.b.agent_config_human_only then
    notify('Worker logs are human-only and cannot be submitted'); return
  end
  local mode = vim.fn.mode()
  if mode ~= 'v' and mode ~= 'V' then
    notify('Use an active character or line Visual selection; block selection is unsupported')
    return
  end
  if vim.fn.exists('*getregionpos') == 0 or not vim.system then
    notify('Neovim with getregion/getregionpos and vim.system is required')
    return
  end
  local first, last = vim.fn.getpos('v'), vim.fn.getpos('.')
  if first[4] ~= 0 or last[4] ~= 0 then
    notify('Virtual-column selection is unsupported'); return
  end
  local options = { type = mode, exclusive = vim.o.selection == 'exclusive', eol = true }
  local positions = vim.fn.getregionpos(first, last, options)
  local selected = vim.fn.getregion(first, last, options)
  local lines = vim.api.nvim_buf_get_lines(0, 0, -1, false)
  local a, b = positions[1][1], positions[#positions][2]
  local start_col = math.min(a[3] - 1, #lines[a[2]])
  local end_col = (#positions == 1 and start_col or 0) + #selected[#selected]
  local source_buffer = vim.api.nvim_get_current_buf()
  local target = active()
  if not target and (not plan_buffer or vim.env.AGENT_CONFIG_NO_LLM == '1') then
    notify('Open the cockpit with plan first'); return
  end
  local request = {
    lines = lines, start = { a[2] - 1, start_col }, ['end'] = { b[2] - 1, end_col },
    kind = mode == 'V' and 'line' or 'character',
    source = vim.api.nvim_buf_get_name(0),
    server = vim.v.servername ~= '' and vim.v.servername or vim.fn.serverstart(),
  }
  if request.source == '' then request.source = '[unsaved buffer]' end
  -- Leave Visual mode without touching registers, marks used for extraction, or text.
  vim.cmd('normal! ' .. string.char(27))
  local last_row = b[2]
  if mode == 'v' and last_row > a[2] and end_col == 0 then last_row = last_row - 1 end
  local function delegate()
    if not current_planner or not target then
      local routed, destination = pcall(M.route, source_buffer, a[2], last_row)
      if not routed then notify(tostring(destination)); return end
      if not destination then return end
      target = destination
    end
    if not require('agent_config_cockpit').wake(target) then return end
    request.editor_lines = vim.api.nvim_buf_get_lines(source_buffer, 0, -1, false)
    local adapter = target.adapter
    local ticket = target._cockpit.submission
    target._cockpit.selection_number = (target._cockpit.selection_number or 0) + 1
    local entry = { prompt = table.concat(selected, '\n'), adapter = adapter, state = 'Preparing', request = request,
      selection_number = target._cockpit.selection_number }
    if not clear_context then
      table.insert(target._cockpit.queue, entry)
      watch_queue(target)
    end
    local function prepare()
      local session = target.acp_connection and target.acp_connection.session_id
      run('prepare', { request = request }, function(task)
        if ticket ~= target._cockpit.submission then return end
        if task.prompt ~= table.concat(selected, '\n') then
          failed(target, entry, 'Selection could not be represented exactly'); return
        end
        confirm_or_send(request, task, target, adapter, session, ticket, entry, clear_context or current_planner)
      end, function(err) failed(target, entry, err) end)
    end
    local timer = vim.uv.new_timer()
    local attempts = 0
    local retained, retained_ticket
    timer:start(0, 50, vim.schedule_wrap(function()
      -- Stopping the timer does not discard callbacks already scheduled in Neovim.
      if timer:is_closing() then return end
      attempts = attempts + 1
      if ticket ~= target._cockpit.submission or
          (retained and retained_ticket ~= retained._cockpit.submission) then
        timer:stop(); timer:close(); return
      end
      local connection = target.acp_connection
      if clear_context and connection and connection._agent_config_session_error then
        timer:stop(); timer:close()
        -- Staging failed before prepare/send. Retain the diagnostic on the
        -- original Planner, whose session and history are still authoritative.
        local owner = retained or target
        failed(owner, entry, 'Context clear failed: ' .. connection._agent_config_session_error)
        table.insert(owner._cockpit.queue, entry)
      elseif connection and connection:is_connected() then
        if clear_context and not retained then
          -- Keep the exact old session alive for its workers and in-flight polls.
          retained, retained_ticket = target, ticket
          local ok, successor = pcall(M.stage, retained)
          if not ok or not successor then
            timer:stop(); timer:close()
            failed(retained, entry, 'Context clear failed: ' .. tostring(successor)); return
          end
          target = successor
          adapter, ticket = target.adapter, target._cockpit.submission
          entry.adapter = adapter
          return
        end
        timer:stop(); timer:close()
        if clear_context then
          local ok, err = pcall(M.activate, retained, target)
          if not ok then failed(target, entry, 'Context clear failed: ' .. tostring(err)); return end
          target._cockpit.handoff_staging = false
          table.insert(target._cockpit.queue, entry)
          watch_queue(target)
        end
        prepare()
      elseif attempts >= 200 then
        timer:stop(); timer:close(); failed(target, entry, 'Section ACP session is not ready')
      end
    end))
  end
  if not clear_context and not current_planner then delegate(); return end
  vim.api.nvim_echo({ { current_planner and 'Delegate to current Planner? [Y/n]' or 'Clear context and delegate? [Y/n]' } }, false, {})
  vim.cmd('redraw')
  local ok, key = pcall(vim.fn.getcharstr)
  vim.api.nvim_echo({ { '' } }, false, {})
  if ok and (key == 'y' or key == '\r') then delegate() end
end

return M
