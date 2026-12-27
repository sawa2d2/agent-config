-- CodeCompanion 19.27.0 ACP lifecycle integration, scoped to this chat only.
local M = {}

-- Keep presentation state out of chat messages and ACP history.
local function presentation(chat)
  local ui, activity = chat.ui, ''
  local timer, original, frame
  local frames = { '|', '/', '-', '\\' }
  local group = vim.api.nvim_create_augroup('AgentCockpit' .. chat.bufnr, { clear = true })
  local function visible()
    return ui.winnr and vim.api.nvim_win_is_valid(ui.winnr)
      and vim.api.nvim_win_get_buf(ui.winnr) == chat.bufnr
  end
  local function status()
    -- Tab animation belongs to the conversation even when its window is hidden.
    if activity ~= '' then frame = (frame or 0) % #frames + 1 end
    chat._cockpit.spinner = activity ~= '' and frames[frame] or nil
    if visible() then
      vim.wo[ui.winnr].winbar = require('agent_config_usage').text(chat)
        .. (activity ~= '' and (' | ' .. activity) or '')
      if activity ~= '' then
        original = original or vim.wo[ui.winnr].statusline
        local format = original
        -- The installed DotfilesStatusline places %m immediately after the
        -- title: Neovim renders it as [-] for this nonmodifiable chat.
        if format == '%!DotfilesStatusline()' then
          local previous = vim.g.statusline_winid
          vim.g.statusline_winid = ui.winnr
          format = vim.api.nvim_win_call(ui.winnr, vim.fn.DotfilesStatusline)
          vim.g.statusline_winid = previous
        end
        vim.wo[ui.winnr].statusline = format:gsub('%%m', frames[frame])
      elseif original then
        vim.wo[ui.winnr].statusline = original
        original = nil
      end
      vim.cmd('redrawstatus')
    end
    vim.cmd('redrawtabline')
  end
  function ui:is_following()
    return visible() and vim.api.nvim_win_call(self.winnr, function()
      return vim.fn.line('w$') == vim.api.nvim_buf_line_count(chat.bufnr)
    end)
  end
  function ui:resume_following()
    if not visible() then return end
    if vim.api.nvim_get_current_win() == self.winnr and chat.header_line
        and vim.api.nvim_win_get_cursor(self.winnr)[1] > chat.header_line then return end
    vim.api.nvim_win_call(self.winnr, function()
      local last = vim.api.nvim_buf_line_count(chat.bufnr)
      local line = vim.api.nvim_buf_get_lines(chat.bufnr, last - 1, last, false)[1]
      vim.api.nvim_win_set_cursor(self.winnr, { last, #line })
      vim.cmd('normal! zb')
    end)
  end
  function ui:move_cursor()
    self:resume_following()
  end
  -- Follow output unless the user is editing the current Me composer.
  for _, name in ipairs({ 'add_buf_message', 'update_buf_line' }) do
    local original = chat[name]
    chat[name] = function(self, ...)
      local result = { original(self, ...) }
      ui:resume_following()
      return unpack(result)
    end
  end
  chat:add_callback('on_submitted', function()
    if chat._cockpit.explicit_prompt then chat._cockpit.session_attention = nil end
    chat._cockpit.session_state = 'Working'
    activity = 'Thinking...'
    if not timer then
      timer = vim.uv.new_timer()
      timer:start(100, 100, vim.schedule_wrap(function()
        if vim.api.nvim_buf_is_valid(chat.bufnr) then status() end
      end))
    end
    ui:resume_following()
    status()
  end)
  vim.api.nvim_create_autocmd('User', {
    group = group,
    pattern = { 'CodeCompanionRequestStreaming', 'CodeCompanionRequestFinished',
      'CodeCompanionChatDone', 'CodeCompanionChatStopped', 'CodeCompanionChatCleared',
      'CodeCompanionToolApprovalRequested', 'CodeCompanionToolApprovalFinished' },
    callback = function(event)
      if not event.data or event.data.bufnr ~= chat.bufnr then return end
      if event.match == 'CodeCompanionChatCleared' then
        chat._cockpit.session_state = nil
        chat._cockpit.session_attention = nil
      elseif event.match == 'CodeCompanionToolApprovalRequested' then
        chat._cockpit.session_state = 'Waiting'
        chat._cockpit.session_attention = true
      elseif event.match == 'CodeCompanionToolApprovalFinished' or event.match == 'CodeCompanionRequestStreaming' then
        chat._cockpit.session_state = 'Working'
      elseif event.match == 'CodeCompanionChatDone' or event.match == 'CodeCompanionChatStopped' then
        chat._cockpit.session_state = 'Done'
        chat._cockpit.session_attention = true
      end
      if event.match == 'CodeCompanionToolApprovalRequested' or event.match == 'CodeCompanionToolApprovalFinished' then
        vim.cmd('redrawtabline')
        return
      end
      activity = event.match == 'CodeCompanionRequestStreaming' and 'Processing...' or ''
      if activity == '' and timer then
        timer:stop(); timer:close(); timer = nil
      end
      status()
    end,
  })
  vim.api.nvim_create_autocmd({ 'BufWinEnter', 'TabEnter' }, {
    group = group, callback = status,
  })
  status()
  vim.api.nvim_create_autocmd('BufWipeout', {
    group = group, buffer = chat.bufnr, once = true,
    callback = function()
      if timer then timer:stop(); timer:close(); timer = nil end
      vim.api.nvim_del_augroup_by_id(group)
    end,
  })
  return status
end

local function section_directory(adapter)
  return vim.fn.stdpath('state') .. '/agent-config/cockpit/sections/' .. vim.fn.sha256(adapter)
end

function M.section_identity(adapter, key)
  local path = section_directory(adapter) .. '/' .. vim.fn.sha256(key) .. '.json'
  if not vim.uv.fs_stat(path) then return false end
  local record = vim.json.decode(table.concat(vim.fn.readfile(path), '\n'))
  local identity = { workspace = record.cwd, adapter = adapter, session = record.sessionId }
  local origin = vim.fn.stdpath('state') .. '/agent-config/cockpit/origins/' ..
    vim.fn.sha256(vim.json.encode({ identity.workspace, identity.adapter, identity.session })) .. '.json'
  if vim.uv.fs_stat(origin) then
    identity = require('agent_config_handoff').call({ op = 'route', origin = origin }).identity
  end
  if require('agent_config_planner_state').lookup(identity) == 'active' then return identity end
end

function M.attach(chat, workspace, fresh, section_key, default, resume_origin)
  -- ACP adapters can bypass CLI wrappers and their UserPromptSubmit hooks.
  -- Use the same marker directory for this submission hook and agent tools.
  local approval_dir = vim.env.AGENT_APPROVAL_DIR
    or ((vim.env.XDG_RUNTIME_DIR or (vim.env.HOME .. '/.cache')) .. '/agent-approval')
  chat._cockpit.approval_dir = approval_dir
  require('agent_config_input').attach(chat)
  local refresh_usage = presentation(chat)
  local connection = require('codecompanion.acp').new({ adapter = chat.adapter, chat = chat })
  local job = connection.methods.job
  connection.methods.job = function(command, opts, callback)
    opts.cwd = workspace
    opts.env = vim.tbl_extend('force', opts.env or {}, {
      AGENT_APPROVAL_DIR = approval_dir,
      AGENT_CONFIG_OCP_ORIGINS = require('agent_config_progress').directory(),
      AGENT_CONFIG_OCP_WORKSPACE = workspace,
      AGENT_CONFIG_OCP_ADAPTER = chat.adapter.name,
    })
    if chat.adapter.name == 'codex' and vim.uv.os_uname().sysname == 'Linux' then
      opts.env.MALLOC_ARENA_MAX = opts.env.MALLOC_ARENA_MAX or vim.env.MALLOC_ARENA_MAX or '2'
    end
    return job(command, opts, callback)
  end
  chat.acp_connection = connection
  function connection:_agent_config_configure_session(session)
    local adapter, model = require('agent_config_roles').planner()
    local options = {}
    if model and adapter == chat.adapter.name then
      local option = self:_find_config_option('model')
      table.insert(options, { option and option.id or 'model', model })
    end
    local effort = vim.env.AGENT_CONFIG_ACP_PLANNER_EFFORT
    if chat.adapter.name == 'codex' then
      table.insert(options, { 'reasoning_effort', 'medium' })
    elseif chat.adapter.name == 'claude_code' and effort and effort ~= '' then
      table.insert(options, { 'effort', effort })
    end
    for _, option in ipairs(options) do
      local result = self:send_rpc_request(self.METHODS.SESSION_SET_CONFIG_OPTION, {
        sessionId = session, configId = option[1], value = option[2],
      })
      if not result then
        local detail = chat.adapter.name == 'codex' and ' with medium reasoning' or ''
        if option[1] == 'effort' then detail = ' with effort ' .. effort end
        return false, 'Cannot configure ' .. chat.adapter.formatted_name .. ' Planner model ' ..
          (adapter == chat.adapter.name and model or '(adapter default)') .. detail
      end
      if result.configOptions then self:_apply_config_options(result.configOptions) end
    end
    return true
  end
  -- Observe the actual ACP write boundary, not queue/claim bookkeeping.
  local establishment_request, prompt_request
  local loading_session_id, loading_update_matches, last_load_update
  local write_message = connection.write_message
  function connection:write_message(data)
    local ok, message = pcall(vim.json.decode, data)
    if ok and establishment_request and message.method == establishment_request.method then
      establishment_request.id = message.id
    end
    if ok and message.method == 'session/prompt' then
      local lease, entry = chat._cockpit.execution, chat._cockpit.queue[1]
      prompt_request = { id = message.id, lease = lease }
      if lease then lease.transport_attempted = true end
      if entry and entry.state == 'Sending' then
        entry.transport_attempted = true
        prompt_request.entry = entry
      end
    end
    return write_message(self, data)
  end
  local handle_rpc = connection.handle_rpc_message
  function connection:handle_rpc_message(line)
    local ok, message = pcall(vim.json.decode, line)
    loading_update_matches = ok and loading_session_id and message.method == 'session/update' and
      type(message.params) == 'table' and message.params.sessionId == loading_session_id
    if loading_update_matches then last_load_update = vim.uv.hrtime() end
    if ok and establishment_request and establishment_request.id ~= nil and
        establishment_request.id == message.id and
        type(message.error) == 'table' then
      -- Upstream's async callback returns nil on RPC errors. Keep only bounded,
      -- request-correlated detail; error.data and the raw payload stay private.
      local code = type(message.error.code) == 'number' and tostring(message.error.code) or 'unknown'
      local detail = type(message.error.message) == 'string' and
        message.error.message:gsub('%c', ' '):sub(1, 240) or 'Unknown error'
      establishment_request.error = establishment_request.method .. ' (' .. code .. '): ' .. detail
    end
    if ok and prompt_request and message.id and prompt_request.id == message.id and not message.method and
        (type(message.error) == 'table' or (type(message.result) == 'table' and type(message.result.stopReason) == 'string')) then
      if chat.adapter.name == 'bob' and type(message.error) == 'table' then
        -- Bob keeps exception details in error.data. Reference the local log
        -- without copying private details or the payload into OCP diagnostics.
        local code = type(message.error.code) == 'number' and tostring(message.error.code) or 'unknown'
        local detail = type(message.error.message) == 'string' and
          message.error.message:gsub('%c', ' '):sub(1, 240) or 'Unknown error'
        vim.notify('agent-task: session/prompt (' .. code .. '): ' .. detail ..
          ' [request ID: ' .. tostring(message.id) .. '; local ACP log: ' ..
          (self._rpc_log and self._rpc_log.path or 'unavailable') .. ']', vim.log.levels.ERROR)
      end
      -- Ctrl+C may have detached the submitted entry and completed the UI.
      local finished = prompt_request
      prompt_request = nil
      if finished.entry then finished.entry.transport_finished = true end
      if finished.lease then require('agent_config_handoff').release(chat, finished.lease) end
    end
    local result = handle_rpc(self, line)
    loading_update_matches = nil
    return result
  end
  require('agent_config_recovery').attach(chat, connection)
  require('agent_config_usage').attach(chat, refresh_usage)
  connection._agent_config_workspace = workspace
  -- Upstream session/load silently falls back to session/new on failure.
  -- Override only this connection's establishment boundary to make resume strict
  -- and pin cwd even if the user switches editor windows during async startup.
  function connection:_establish_session()
    local function fail(message)
      chat._cockpit.resume_task_session = nil
      self._agent_config_session_error = message
      vim.notify('agent-task: ' .. message, vim.log.levels.ERROR)
      return false
    end
    local directory = section_directory(chat.adapter.name)
    local saved, association, replace_done, previous_association
    if resume_origin then
      if resume_origin.workspace ~= workspace or resume_origin.adapter ~= chat.adapter.name or
          type(resume_origin.session) ~= 'string' or resume_origin.session == '' then
        return fail('Invalid action conversation identity')
      end
      if not self:can_load_session() then return fail('ACP agent must support session/load for action navigation') end
      saved = { sessionId = resume_origin.session, cwd = workspace }
    end
    local key = section_key
    if default and not fresh then
      directory = vim.fn.stdpath('state') .. '/agent-config/cockpit/defaults/' .. vim.fn.sha256(chat.adapter.name)
      key = workspace
    end
    if key then
      association = directory .. '/' .. vim.fn.sha256(key) .. '.json'
      if vim.uv.fs_stat(association) then
        local ok, record = pcall(function()
          return vim.json.decode(table.concat(vim.fn.readfile(association), '\n'))
        end)
        if not ok or type(record) ~= 'table' or record.key ~= key or
            type(record.sessionId) ~= 'string' or record.sessionId == '' or type(record.cwd) ~= 'string' or
            (default and record.cwd ~= workspace) then
          return fail('Invalid cockpit session association: ' .. association)
        end
        if not self:can_load_session() then return fail('ACP agent must support session/load for saved cockpit resume') end
        saved = record
        previous_association = record
        workspace = record.cwd
        self._agent_config_workspace = workspace
      end
    end
    if saved and not resume_origin then
      local identity = vim.json.encode({ workspace, chat.adapter.name, saved.sessionId })
      local path = vim.fn.stdpath('state') .. '/agent-config/cockpit/origins/' .. vim.fn.sha256(identity) .. '.json'
      if vim.uv.fs_stat(path) then
        local ok, route = pcall(require('agent_config_handoff').call, { op = 'route', origin = path })
        if not ok then return fail('Cannot recover handoff route: ' .. tostring(route)) end
        saved = vim.tbl_extend('force', saved, { sessionId = route.identity.session })
      end
      if not self._agent_config_recover_session and require('agent_config_planner_state').lookup({
          workspace = workspace, adapter = chat.adapter.name, session = saved.sessionId }) ~= 'active' then
        saved, fresh, replace_done = nil, true, true
      end
    end
    if self._agent_config_recover_session then
      if not self:can_load_session() then return fail('Exact ACP recovery requires session/load') end
      saved = { sessionId = self._agent_config_recover_session, cwd = workspace }
    end
    local latest = saved
    local params = { cwd = workspace, mcpServers = self.adapter_modified.defaults.mcpServers }
    local config = require('codecompanion.config')
    if params.mcpServers == 'inherit_from_config' and config.mcp.opts.acp_enabled then
      params.mcpServers = require('codecompanion.mcp').transform_to_acp()
    end
    local updates = {}
    if latest then
      params.sessionId = latest.sessionId
      loading_session_id = latest.sessionId
      self._loading_session = true
      self._on_session_update = function(update)
        if loading_update_matches then table.insert(updates, update) end
      end
    end
    establishment_request = { method = latest and self.METHODS.SESSION_LOAD or self.METHODS.SESSION_NEW }
    local result = self:send_rpc_request(establishment_request.method, params)
    local detail = establishment_request.error
    establishment_request = nil
    if result and latest then
      -- Some agents send the load response before replaying history.
      local started = vim.uv.hrtime()
      last_load_update = started
      vim.wait(self.adapter_modified.defaults.timeout or 20000, function()
        return vim.uv.hrtime() - last_load_update >= 300 * 1e6
      end, 10)
    end
    self._loading_session, self._on_session_update = nil, nil
    loading_session_id, last_load_update = nil, nil
    if not result or (not latest and not result.sessionId) then
      self.session_id = nil
      return fail('ACP workspace resume/start failed; no fallback or automatic resend' ..
        (detail and ('; ' .. detail) or ''))
    end
    if result.configOptions then self:_apply_config_options(result.configOptions) end
    local configured, config_error = self:_agent_config_configure_session(latest and latest.sessionId or result.sessionId)
    if not configured then
      self.session_id = nil
      return fail(config_error)
    end
    if latest and not self._agent_config_recover_session then
      require('codecompanion.interactions.chat.acp.render').restore_session(chat, updates)
      if latest.title then chat:set_title(latest.title) end
    end
    if association and not saved and not replace_done then
      -- Exclusive creation prevents simultaneous editors from replacing an identity.
      -- A partial/invalid record fails closed on the next resume.
      local ok, err = pcall(function()
        vim.fn.mkdir(directory, 'p', 448)
        local fd, message = vim.uv.fs_open(association, 'wx', 384)
        assert(fd, message)
        local bytes, write_error = vim.uv.fs_write(fd, vim.json.encode({
          key = key, sessionId = latest and latest.sessionId or result.sessionId, cwd = workspace,
        }), 0)
        vim.uv.fs_close(fd)
        assert(bytes, write_error)
      end)
      if not ok then return fail('Cannot save cockpit session association: ' .. tostring(err)) end
    end
    if association then
      -- An explicit conversation reset must move its saved route as well.
      self._agent_config_save_session = function(session)
        local temporary = association .. '.tmp-' .. vim.fn.getpid()
        assert(vim.fn.writefile({ vim.json.encode({ key = key, sessionId = session, cwd = workspace }) }, temporary) == 0,
          'Cannot write cockpit session association')
        assert(vim.fn.setfperm(temporary, 'rw-------') == 1, 'Cannot protect cockpit session association')
        local renamed, err = vim.uv.fs_rename(temporary, association)
        assert(renamed, err)
      end
      if replace_done then
        local ok, err = pcall(function()
          local current = vim.json.decode(table.concat(vim.fn.readfile(association), '\n'))
          assert(vim.deep_equal(current, previous_association), 'Planner association changed during startup')
          self._agent_config_save_session(result.sessionId)
        end)
        if not ok then return fail('Cannot replace done Planner association: ' .. tostring(err)) end
      end
    end
    self._agent_config_restored = latest ~= nil
    self.session_id = latest and latest.sessionId or result.sessionId
    self._agent_config_last_session = self.session_id
    self._agent_config_session_error = nil
    local ok, err = pcall(require('agent_config_progress').origin, chat)
    if not ok then self.session_id = nil; return fail('Cannot bind worker log conversation: ' .. tostring(err)) end
    refresh_usage()
    require('agent_config_usage').refresh_bob(chat, refresh_usage)
    if chat._cockpit.start_scan then vim.schedule(chat._cockpit.start_scan); chat._cockpit.start_scan = nil end
    if chat._cockpit.resume_task_session == self.session_id then
      chat._cockpit.resume_task_session = nil
      vim.schedule(chat._cockpit.continuation_poll)
    end
    return true
  end
end

function M.recover(chat)
  local connection = chat.acp_connection
  if not connection or connection:is_connected() then return true end
  if chat.current_request or connection._active_prompt then return false end
  assert(connection._agent_config_last_session, 'No exact ACP session evidence for recovery')
  connection._agent_config_recover_session = connection._agent_config_last_session
  local ok, result = pcall(connection.connect_and_initialize, connection)
  connection._agent_config_recover_session = nil
  assert(ok and result and connection:is_connected(), 'Exact ACP recovery failed: ' .. tostring(result))
  chat._cockpit.parked = nil
  return true
end

-- A parked conversation retains its exact session, buffer, history and origin.
-- Never create a replacement session or replay a prompt to wake it.
function M.wake(chat)
  if not chat._cockpit.parked then return true end
  if chat._cockpit.waking then return false end
  chat._cockpit.waking = true
  local ok, result = pcall(M.recover, chat)
  chat._cockpit.waking = nil
  if not ok then
    vim.notify('Planner wake: ' .. tostring(result), vim.log.levels.ERROR)
    return false
  end
  if result and chat.acp_connection:is_connected() then
    chat._cockpit.parked = nil
    return true
  end
  return false
end

return M
