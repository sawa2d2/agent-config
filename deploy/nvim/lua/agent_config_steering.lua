-- ACP's pre-standard steering extension. Only known host-owned idle contracts
-- are eligible: the capability alone also covers older detached-turn behavior.
local M = {}
function M.unsupported(connection)
  local info = connection._agent_info or {}
  if not (info._meta and info._meta.steering and info._meta.steering.supported == true) then
    return 'ACP does not advertise steering support'
  end
  local agent = info.agentInfo or {}
  local minimum = ({ ['@agentclientprotocol/codex-acp'] = '2.8.0',
    ['@agentclientprotocol/claude-agent-acp'] = '0.84.0' })[agent.name]
  local version = type(agent.version) == 'string' and vim.version.parse(agent.version)
  if not minimum or not version or version.prerelease or vim.version.lt(version, minimum) then
    return 'ACP version has no verified promptRequired idle contract (' ..
      tostring(agent.name) .. ' ' .. tostring(agent.version) .. ')'
  end
  if not (connection._state and connection._state.id_gen and connection.write_message and
      connection.store_rpc_response and connection.methods and connection.methods.encode) then
    return 'CodeCompanion ACP transport is unsupported'
  end
end

function M.watch_approval(chat)
  local group = vim.api.nvim_create_augroup('AgentCockpitSteering' .. chat.bufnr, { clear = true })
  vim.api.nvim_create_autocmd('User', {
    group = group, pattern = { 'CodeCompanionToolApprovalRequested', 'CodeCompanionToolApprovalFinished' },
    callback = function(event)
      if event.data and event.data.bufnr == chat.bufnr then
        chat._cockpit.approval_pending = event.match == 'CodeCompanionToolApprovalRequested'
      end
    end,
  })
  vim.api.nvim_create_autocmd('BufWipeout', { group = group, buffer = chat.bufnr, once = true,
    callback = function() vim.api.nvim_del_augroup_by_id(group) end })
end

function M.send(connection, session, content, callback)
  -- CodeCompanion 19.27 forwards *all* RPC errors to the active prompt. Route
  -- only our exact response IDs separately so steering never completes/fails it.
  if not connection._cockpit_steers then
    connection._cockpit_steers = {}
    local store = connection.store_rpc_response
    function connection:store_rpc_response(response)
      local receive = self._cockpit_steers[response.id]
      if receive then
        self._cockpit_steers[response.id] = nil
        vim.schedule(function() receive(response.result, response.error and response.error.message) end)
      else
        return store(self, response)
      end
    end
  end
  local id = connection._state.id_gen:next()
  local done = false
  local function finish(result, err)
    if done then return end
    done = true
    callback(result, err)
  end
  connection._cockpit_steers[id] = finish
  local ok, written = pcall(function()
    return connection:write_message(connection.methods.encode({ jsonrpc = '2.0', id = id,
      method = '_session/steering', params = { sessionId = session,
        prompt = { { type = 'text', text = content } },
        _meta = { steering = { idleBehavior = 'promptRequired' } } } }) .. '\n')
  end)
  if not ok or not written then finish(nil, 'Steering write failed; delivery uncertain'); return end
  vim.defer_fn(function()
    -- Keep the ID handler after timeout to absorb late replies without touching
    -- the active prompt or making uncertain content eligible for another send.
    finish(nil, 'Steering response timed out; delivery uncertain, not retried')
  end, 30000)
end
return M
