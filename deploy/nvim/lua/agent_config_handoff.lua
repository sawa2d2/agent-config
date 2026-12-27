-- Staged coordinator handoff. No clear(), reset key or inferred origin transfer.
local M = {}
local function call(request)
  local result = vim.system({ 'codex-delegate', '--ocp', 'handoff' }, {
    text = true, stdin = vim.json.encode(request),
  }):wait(15000)
  assert(result.code == 0, result.stderr)
  return vim.json.decode(result.stdout)
end
M.call = call
local function origin(chat) return require('agent_config_worker_notifications').origin(chat) end
local function empty(chat)
  if not vim.api.nvim_buf_is_valid(chat.bufnr) then return false end
  if require('agent_config_input').message(chat) then return false end
  return vim.trim(table.concat(chat._cockpit.draft or {}, '\n')) == ''
end
local function idle(chat)
  return vim.api.nvim_buf_is_valid(chat.bufnr) and chat.acp_connection and chat.acp_connection:is_connected()
    and not chat.current_request and not chat.tool_orchestrator and not chat._cockpit.sending
    and #chat._cockpit.queue == 0 and empty(chat)
end
local function revision(chat) return chat._cockpit.input_revision or 0 end

function M.release(chat, lease)
  if chat._cockpit.execution ~= lease then return end
  local ok, err = pcall(M.call, { op = 'release', origin = lease.origin, token = lease.token })
  if ok then chat._cockpit.execution = nil else vim.notify('agent-task: ' .. tostring(err), vim.log.levels.ERROR) end
end

function M.allowed(chat, transition)
  if chat._cockpit.handoff_staging and not transition then return false end
  local status = call({ op = 'status', origin = origin(chat) })
  if transition then
    local state = status.transition
    if not state or state == vim.NIL or state.id ~= transition then
      local parent = status.predecessor
      if not parent or parent == vim.NIL or parent.id ~= transition then return false end
      state = call({ op = 'status', origin = parent.origin }).transition
    end
    return state and state.id == transition and
      (state.phase == 'preparing' or state.phase == 'staged')
  end
  return status.allowed
end

function M.attach(chat, plan, enqueue, stage, activate)
  local stopped, attempt = false, nil
  local function warn(err)
    vim.notify('Context handoff stopped: ' .. tostring(err) .. '; original session retained', vim.log.levels.WARN)
  end
  local function cancel(err)
    if not attempt then return end
    local current = attempt
    attempt = nil
    chat._cockpit.handoff_error = tostring(err)
    if current.successor and current.successor.current_request then current.successor:stop() end
    local ok, failure = pcall(call, { op = 'cancel', origin = current.origin, id = current.id, error = tostring(err) })
    warn(ok and err or (tostring(err) .. '; ' .. tostring(failure)))
  end
  local function same()
    return not stopped and attempt and vim.api.nvim_buf_is_loaded(plan) and
      origin(chat) == attempt.origin and revision(chat) == attempt.input and empty(chat) and
      (not attempt.successor or (revision(attempt.successor) == attempt.successor_input and empty(attempt.successor)))
  end
  local function transition(op, extra)
    assert(same(), 'Source changed during handoff')
    local request = vim.tbl_extend('force', { op = op, origin = attempt.origin, id = attempt.id }, extra or {})
    return call(request)
  end
  local function queue(target, content, complete)
    local entry = { prompt = content, content = content, adapter = target.adapter,
      session = target.acp_connection.session_id, state = 'Queued', handoff = attempt.id }
    entry.validate = function()
      local valid = same() and empty(target) and M.allowed(target, entry.handoff)
      if not valid then cancel('Source or successor input changed before send') end
      return valid
    end
    entry.fail = function() cancel('Handoff request failed or cancelled') end
    entry.complete = function()
      -- Queue completion runs before removal and ACP finish callbacks settle.
      vim.schedule(function()
        if not attempt then return end
        local ok, err = pcall(complete)
        if not ok then cancel(err) end
      end)
    end
    enqueue(target, entry)
  end
  local function takeover()
    local state = transition('saved')
    assert(idle(chat), 'Source no longer idle after note readback')
    local successor = assert(stage(chat), 'Cannot stage successor')
    attempt.successor = successor
    attempt.successor_input = revision(successor)
    successor._cockpit.handoff_staging = true
    local remaining = 200
    local function ready()
      if not attempt then return end
      local ok, err = pcall(function()
        assert(same(), 'Source changed while creating successor')
        assert(not successor.acp_connection._agent_config_session_error, successor.acp_connection._agent_config_session_error)
        remaining = remaining - 1
        assert(remaining > 0, 'Successor startup timed out; inspect retained session before retry')
        if not successor.acp_connection:is_connected() then vim.defer_fn(ready, 50); return end
        state = transition('stage', { successor = origin(successor) })
        successor._cockpit.handoff_staging = false
        local ack = { op = 'acknowledge', origin = attempt.origin, id = state.id,
          successor = state.successor, digest = state.digest, scopes = state.scopes,
          summary = 'REPLACE with checked goal, Git/report evidence, discrepancies and concrete next actor/action' }
        local content = 'OCP staged takeover: INSPECT ONLY. Use takeover skill for explicit shared task ' .. state.task ..
          '. Read the note and check Git and assigned workers/reviews/actions; do not execute remaining work yet. ' ..
          'No merge approval or action ownership is transferred. Note digest: ' .. state.digest ..
          '\nAfter successful inspection, run codex-delegate --ocp handoff with the following JSON on stdin, replacing summary. ' ..
          'If discrepancies change scope, report them without acknowledging. Then end this turn; wait for activation.\n' .. vim.json.encode(ack)
        queue(successor, content, function()
          assert(idle(chat) and idle(successor), 'Source or successor no longer idle')
          local active = transition('activate')
          successor._cockpit.handoff_staging = false
          -- Commit recipient first; a failed route projection is recoverable from the ledger.
          activate(chat, successor)
          attempt = nil
          enqueue(successor, { prompt = 'Continue acknowledged handoff', content =
            'Handoff ' .. active.id .. ' is durably active. Continue only the acknowledged assigned work. ' ..
            'Original worker/action origins remain unchanged. Inspect current reports before acting; no merge approval transferred.',
            adapter = successor.adapter, session = successor.acp_connection.session_id, state = 'Queued' })
        end)
      end)
      if not ok then cancel(err) end
    end
    ready()
  end
  local function poll()
    if stopped or attempt or chat._cockpit.handoff_error or vim.env.AGENT_CONFIG_OCP_HANDOFF ~= '1'
      or not require('agent_config_continuation').enabled()
      or not vim.api.nvim_buf_is_loaded(plan) or not idle(chat) then return end
    local pressure = require('agent_config_usage').pressure(chat)
    if not pressure then return end
    local ok, err = pcall(function()
      local status = call({ op = 'status', origin = origin(chat) })
      if not status.allowed then return end
      local parent = status.predecessor
      if pressure < 0.8 then
        if parent and parent ~= vim.NIL and not parent.rearmed then
          call({ op = 'rearm', origin = origin(chat) })
        end
        return
      end
      if parent and parent ~= vim.NIL and not parent.rearmed then return end
      local before = revision(chat)
      local state = call({ op = 'begin', origin = origin(chat), input_revision = before })
      attempt = { id = state.id, origin = state.origin, input = before }
      assert(same() and idle(chat), 'Source changed while claiming handoff')
      queue(chat, 'OCP handoff preparation: use handoff skill for explicit shared task ' .. state.task ..
        '. Save the complete goal, authorization limits, decisions, Git/check results, blockers and next actor. ' ..
        'Preserve original worker origins, plan bindings and notification/review state in this manifest: ' ..
        vim.json.encode(state.scopes) .. '\nInclude this exact freshness marker: OCP handoff: ' .. state.id ..
        '\nOnly prepare the note now; do not reset/clear, merge, archive, or execute subsequent work. End this turn after saving.', takeover)
    end)
    if not ok then
      if attempt then cancel(err) else chat._cockpit.handoff_error = tostring(err); warn(err) end
    end
  end
  chat._cockpit.handoff_poll = poll
  chat:add_callback('on_completed', function() vim.schedule(poll) end)
  chat:add_callback('on_cancelled', function() cancel('User cancelled') end)
  chat:add_callback('on_closed', function() stopped = true; cancel('Source closed') end)
  vim.api.nvim_create_autocmd({ 'BufUnload', 'BufWipeout' }, { buffer = plan, once = true,
    callback = function() stopped = true; cancel('Plan unloaded') end })
end

return M
