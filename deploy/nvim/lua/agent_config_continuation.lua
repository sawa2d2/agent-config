-- The running plan owns this state-only timer; no polling model requests.
local M = {}
local function call(action, request)
  local result = vim.system({ 'codex-delegate', '--ocp', action }, {
    text = true, stdin = vim.json.encode(request),
  }):wait(10000)
  assert(result.code == 0, result.stderr)
  return vim.json.decode(result.stdout)
end

function M.watch(target, plan, watch_queue)
  local timer = vim.uv.new_timer()
  local stopped, polling, warning = false, false, nil
  local function stop()
    if stopped then return end
    stopped = true
    timer:stop(); timer:close()
  end
  target:add_callback('on_closed', stop)
  vim.api.nvim_create_autocmd({ 'BufUnload', 'BufWipeout' }, { buffer = plan, once = true, callback = stop })
  local function available()
    return not stopped and vim.api.nvim_buf_is_loaded(plan) and
      vim.api.nvim_buf_is_valid(target.bufnr) and not target.current_request and
      not target._cockpit.sending and #target._cockpit.queue == 0 and
      target.acp_connection and target.acp_connection:is_connected()
  end
  local function warn(message)
    if message ~= warning then
      warning = message
      vim.notify('Continuation checker: ' .. message, vim.log.levels.WARN)
    end
  end
  local function poll()
    if polling or not available() then return end
    local connection, adapter = target.acp_connection, target.adapter
    local session = connection.session_id
    local ok, origin = pcall(require('agent_config_worker_notifications').origin, target)
    if not ok then warn(tostring(origin)); return end
    local function same()
      return target.acp_connection == connection and connection.session_id == session and target.adapter == adapter
    end
    polling = true
    local started, err = pcall(vim.system, { 'codex-delegate', '--ocp', 'continue' }, {
      text = true, stdin = vim.json.encode({ origin = origin }),
    }, function(result)
      vim.schedule(function()
        polling = false
        if not available() or not same() then return end
        local success, failure = pcall(function()
          assert(result.code == 0, result.stderr)
          local state = vim.json.decode(result.stdout)
          if #state.missing > 0 then warn(table.concat(state.missing, '; ')) end
          if #state.items == 0 then return end
          local revisions = {}
          for _, item in ipairs(state.items) do table.insert(revisions, item.revision) end
          local request = { origin = origin, revisions = revisions }
          -- Synchronous final reread/claim immediately before enqueue: competing
          -- timers/editors cannot enqueue the same unchanged revision twice.
          if not call('continue-claim', request) or not available() or not same() then return end
          local content = 'Continue authorized assigned actionable work for exact OCP origin ' .. origin ..
            '\nEvidence to recheck: ' .. vim.json.encode(state.items) ..
            '\nReview reports and current state before acting. Continue independent executable work; ' ..
            'do not revive unrelated tasks or infer authorization from plan prose. Preserve exact merge ' ..
            'approval, user actions, dependencies, and installation/settings permissions. ' ..
            'Record reviewed report revisions and the actual next actor/state. This request grants no new authority.'
          local entry = { prompt = content, content = content, adapter = adapter, session = session, state = 'Queued' }
          entry.validate = function()
            local valid = call('continue-check', request)
            return valid and not stopped and vim.api.nvim_buf_is_loaded(plan) and same() and
              not target.current_request and not target._cockpit.sending and
              #target._cockpit.queue == 1 and target._cockpit.queue[1] == entry
          end
          table.insert(target._cockpit.queue, entry)
          watch_queue(target)
        end)
        if not success then warn(tostring(failure)) end
      end)
    end)
    if not started then polling = false; warn(tostring(err)) end
  end
  timer:start(60000, 60000, vim.schedule_wrap(poll))
end
return M
