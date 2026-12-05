-- CodeCompanion 19.27.0 ACP lifecycle integration, scoped to this chat only.
local M = {}

function M.attach(chat, workspace)
  local connection = require('codecompanion.acp').new({ adapter = chat.adapter, chat = chat })
  local job = connection.methods.job
  connection.methods.job = function(command, opts, callback)
    opts.cwd = workspace
    return job(command, opts, callback)
  end
  chat.acp_connection = connection
  connection._agent_config_workspace = workspace
  -- Upstream session/load silently falls back to session/new on failure.
  -- Override only this connection's establishment boundary to make resume strict
  -- and pin cwd even if the user switches editor windows during async startup.
  function connection:_establish_session()
    local function fail(message)
      vim.notify('agent-task: ' .. message, vim.log.levels.ERROR)
      return false
    end
    if not self:can_list_sessions() or not self:can_load_session() then
      return fail('ACP agent must support session/list and session/load for workspace resume')
    end
    local latest, cursor
    repeat
      local result = self:send_rpc_request(self.METHODS.SESSION_LIST, { cwd = workspace, cursor = cursor })
      if not result or type(result.sessions) ~= 'table' then return fail('Cannot list ACP sessions; no fallback') end
      for _, session in ipairs(result.sessions) do
        if session.cwd == workspace then
          local timestamp = require('codecompanion.utils').timestamp_from_iso(session.updatedAt or '')
          if not timestamp or type(session.sessionId) ~= 'string' then
            return fail('Workspace session has no valid timestamp or ID; cannot choose the previous session')
          end
          if not latest or timestamp > latest.timestamp or
              (timestamp == latest.timestamp and session.sessionId > latest.sessionId) then
            latest = { sessionId = session.sessionId, timestamp = timestamp, title = session.title }
          end
        end
      end
      -- codex-acp ends pagination with JSON null, which decodes to truthy vim.NIL.
      cursor = result.nextCursor ~= vim.NIL and result.nextCursor or nil
    until not cursor
    local params = { cwd = workspace, mcpServers = self.adapter_modified.defaults.mcpServers }
    local config = require('codecompanion.config')
    if params.mcpServers == 'inherit_from_config' and config.mcp.opts.acp_enabled then
      params.mcpServers = require('codecompanion.mcp').transform_to_acp()
    end
    local updates = {}
    if latest then
      params.sessionId = latest.sessionId
      self._loading_session = true
      self._on_session_update = function(update) table.insert(updates, update) end
    end
    local result = self:send_rpc_request(latest and self.METHODS.SESSION_LOAD or self.METHODS.SESSION_NEW, params)
    self._loading_session, self._on_session_update = nil, nil
    if not result or (not latest and not result.sessionId) then
      self.session_id = nil
      return fail('ACP workspace resume/start failed; no fallback or automatic resend')
    end
    if result.configOptions then self:_apply_config_options(result.configOptions) end
    if latest then
      require('codecompanion.interactions.chat.acp.render').restore_session(chat, updates)
      if latest.title then chat:set_title(latest.title) end
    end
    self.session_id = latest and latest.sessionId or result.sessionId
    return true
  end
end

return M
