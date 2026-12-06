-- The running plan owns this state-only timer; no polling model requests.
local M = {}
local function call(action, request)
  local result = vim.system({ 'codex-delegate', '--ocp', action }, {
    text = true, stdin = vim.json.encode(request),
  }):wait(10000)
  assert(result.code == 0, result.stderr)
  return vim.json.decode(result.stdout)
end

-- Track the selected request separately from authorization to implement it.
function M.selection(target, entry, text)
  local origin = require('agent_config_worker_notifications').origin(target)
  local id = vim.fn.sha256(origin .. tostring(vim.uv.hrtime())):sub(1, 32)
  local request = { origin = origin, id = id }
  entry.claim = function() call('continue-question', vim.tbl_extend('force', request, { op = 'start', text = text })) end
  entry.complete = function() call('continue-question', vim.tbl_extend('force', request, { op = 'delivered' })) end
  return '\nSelected request awaiting an answer: ' .. vim.json.encode(request) ..
    '\nThis record authorizes answering/investigating only, never implementation, delegation, or merge. ' ..
    'Answer the substantive selected request even when an approval skill is loaded. ' ..
    'Once answered, use codex-delegate --ocp continue-question with JSON stdin: ' ..
    vim.json.encode({ origin = origin, id = id, op = 'update', state = 'done', actor = 'none', reason = 'Describe the answer supplied' }) ..
    '. If blocked, update state=blocked, actor=coordinator or user, and the concrete reason. ' ..
    'A successful model turn alone does not establish that the question was answered.'
end

function M.watch(target, plan, watch_queue)
  local timer = vim.uv.new_timer()
  local stopped, polling, warning = false, false, nil
  local reserved, queued, sending
  local function release()
    if reserved then
      call('continue-release', reserved)
      reserved, queued = nil, nil
    end
  end
  local function stop()
    if stopped then return end
    stopped = true
    timer:stop(); timer:close()
    if not sending then release() end
  end
  target:add_callback('on_closed', stop)
  vim.api.nvim_create_autocmd({ 'BufUnload', 'BufWipeout' }, { buffer = plan, once = true, callback = stop })
  local function available()
    return not stopped and vim.api.nvim_buf_is_loaded(plan) and
      vim.api.nvim_buf_is_valid(target.bufnr) and not target.current_request and
      not target._cockpit.sending and #target._cockpit.queue == 0 and
      target.acp_connection and target.acp_connection:is_connected()
  end
  local function warn(message, failure)
    if failure then
      target._cockpit.continuation = { checked = os.date('%H:%M:%S'), state = 'blocked', actor = 'coordinator', reason = message }
      vim.cmd('redrawtabline')
    end
    if message ~= warning then
      warning = message
      vim.notify('Continuation checker: ' .. message, vim.log.levels.WARN)
    end
  end
  local function poll()
    if target._cockpit.handoff_poll then target._cockpit.handoff_poll() end
    if polling then return end
    if reserved and not sending then
      local present = false
      for _, entry in ipairs(target._cockpit.queue) do
        if entry == queued then present = true end
      end
      if not present then release() end
    end
    if not available() then
      target._cockpit.continuation = { checked = os.date('%H:%M:%S'), state = 'waiting', actor = 'coordinator',
        reason = 'Conversation busy, queued, disconnected, or closed' }
      vim.cmd('redrawtabline')
      return
    end
    local connection, adapter = target.acp_connection, target.adapter
    local session = connection.session_id
    local ok, origin = pcall(require('agent_config_worker_notifications').origin, target)
    if not ok then warn(tostring(origin), true); return end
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
          local details = state.status or {}
          local reasons, actors, blocked, waiting = {}, {}, false, false
          for _, item in ipairs(details) do
            table.insert(reasons, (item.worker or item.plan or item.question or '') .. ': ' .. item.reason)
            actors[item.actor] = true
            blocked = blocked or item.state == 'blocked'
            waiting = waiting or item.state ~= 'done'
          end
          for _, reason in ipairs(state.missing) do table.insert(reasons, reason) end
          local next_actors = vim.tbl_keys(actors); table.sort(next_actors)
          target._cockpit.continuation = { checked = os.date('%H:%M:%S'),
            state = #state.items > 0 and 'actionable' or ((#state.missing > 0 or blocked) and 'blocked' or (waiting and 'waiting' or 'idle')),
            actor = #next_actors > 0 and table.concat(next_actors, ', ') or 'none',
            reason = #reasons > 0 and table.concat(reasons, '; ') or 'No assigned actionable work', details = details }
          -- Refresh the existing recovery badge from authoritative worker state.
          local live_workers = {}
          for _, item in ipairs(details) do
            if item.worker and item.state ~= 'done' then live_workers[item.worker] = true end
          end
          target._cockpit.recovered_workers = vim.tbl_count(live_workers)
          vim.cmd('redrawtabline')
          if #state.missing > 0 then warn(table.concat(state.missing, '; ')) end
          if #state.items == 0 then return end
          local revisions = {}
          for _, item in ipairs(state.items) do table.insert(revisions, item.revision) end
          local request = { origin = origin, revisions = revisions,
            token = vim.fn.sha256(origin .. vim.fn.getpid() .. tostring(vim.uv.hrtime())) }
          -- Reserve across editors; release known unsent work, never an
          -- uncertain submission. Expiry cannot authorize a stale queue entry.
          if not call('continue-claim', request) then return end
          reserved, sending = request, false
          if not available() or not same() then release(); return end
          local content = 'Continue authorized assigned actionable work for exact OCP origin ' .. origin ..
            '\nEvidence to recheck: ' .. vim.json.encode(state.items) ..
            '\nReview reports and current state before acting. Continue independent executable work; ' ..
            'do not revive unrelated tasks or infer authorization from plan prose. Preserve exact merge ' ..
            'approval, user actions, dependencies, and installation/settings permissions. ' ..
            'For scope=reconcile items, inspect ownership/authorization evidence only; do not execute the original task. ' ..
            'Use agent-task progress for the exact plan ID: after verified original execution authority record scope=execute, authorized=true, and the exact origin. ' ..
            'If evidence is missing, record blocked with the responsible actor and concrete evidence/release step in next, or reference a genuine Action Required decision; do not leave reconciliation pending after inspection. ' ..
            'For question items, answer/investigate only and explicitly mark the question done or blocked with continue-question; implementation requires separate user authorization. ' ..
            'For inherited question/progress updates and report reviews, keep the item origin and pass recipient=' .. origin .. '. ' ..
            'Record reviewed report revisions and the actual next actor/state. This request grants no new authority.'
          local entry = { prompt = content, content = content, adapter = adapter, session = session, state = 'Queued' }
          queued = entry
          entry.validate = function()
            local valid = call('continue-check', request)
            valid = valid and not stopped and vim.api.nvim_buf_is_loaded(plan) and same() and
              not target.current_request and not target._cockpit.sending and
              #target._cockpit.queue == 1 and target._cockpit.queue[1] == entry
            if not valid then release() end
            return valid
          end
          entry.claim = function()
            assert(call('continue-start', request), 'Continuation reservation expired or state changed')
            assert(not stopped and vim.api.nvim_buf_is_loaded(plan) and same() and
              not target.current_request and #target._cockpit.queue == 1 and
              target._cockpit.queue[1] == entry, 'Continuation owner became unavailable')
            sending = true
          end
          entry.complete = function() release(); sending = false end
          entry.fail = function() if not sending then release() end end
          table.insert(target._cockpit.queue, entry)
          watch_queue(target)
        end)
        if not success then
          if not sending then
            for index, entry in ipairs(target._cockpit.queue) do
              if entry == queued then table.remove(target._cockpit.queue, index); break end
            end
            local released, err = pcall(release)
            if not released then failure = tostring(failure) .. '; release: ' .. tostring(err) end
          end
          warn(tostring(failure), true)
        end
      end)
    end)
    if not started then polling = false; warn(tostring(err), true) end
  end
  timer:start(60000, 60000, vim.schedule_wrap(poll))
end
return M
