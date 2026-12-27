-- Watcher -> authoritative snapshot/claim/start -> real FIFO -> ACP prompt.
-- Only the timer clock and responding ACP process are fixtures.
return function(f)
  local chat, origin = f.chat, f.origin
  f.worker.finalized = { commit = string.rep('f', 40) }; f.save_worker()
  local id = string.rep('c', 32)
  local path = vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/' .. id .. '.json'
  local task = { id = id, continuation_origin = origin, progress = {
    state = 'pending', actor = 'coordinator', authorized = true,
    summary = 'Authorized fixture TODO', next = 'Inspect fixture evidence', scope = 'execute',
  } }
  local case = vim.env.CONTINUATION_CASE
  if case == 'missing' then task.progress = nil end
  if case == 'malformed' then task.id = 'wrong-record-id' end
  if case == 'reconcile-once' then task.progress.state = 'blocked' end
  f.json(path, task)
  if case == 'disabled' then
    f.tick()
    f.settle()
    assert(f.prompts() == 0, 'Disabled timer sent ' .. f.prompts() .. ' prompts')
    vim.cmd('CockpitResume')
    f.settle()
    assert(f.prompts() == 0, 'Resume sent ' .. f.prompts() .. ' prompts without opt-in')
    return
  end
  local uncertain
  if case == 'legacy' or case == 'sending' or case == 'legacy-resolved' then
    uncertain = (case == 'legacy' or case == 'legacy-resolved') and { 'old-uncertain-revision' } or {
      state = 'sending', token = 'old-uncertain-token', revisions = { 'old-uncertain-revision' },
    }
    f.json(origin .. '.actions/.continuations', uncertain)
  elseif case == 'lease' or case == 'lease-resolved' then
    f.json(origin .. '.actions/.execution', { token = 'old-uncertain-lease' })
  elseif case == 'notification' then
    f.worker.finalized = nil
    f.worker.notifications[1].delivery = 'failed'
    f.save_worker()
  end
  local reconciled, reconciliation_error
  if case == 'lease-resolved' or case == 'legacy-resolved' then
    chat:add_callback('on_submitted', function()
      if reconciled or reconciliation_error then return end
      local ok, err = pcall(function()
        local execution_path = origin .. '.actions/.execution'
        local execution = vim.json.decode(table.concat(vim.fn.readfile(execution_path), '\n'))
        local request = case == 'lease-resolved' and {
          op = 'abandon', origin = origin, stopped = true,
          summary = 'Fixture independently checked original session terminal result and ended execution; inspection remains active',
        } or {
          origin = origin, reconciliation = { digest = vim.fn.sha256('["old-uncertain-revision"]'),
            outcome = 'finished', evidence = 'Fixture checked exact original session terminal response and operation result' },
        }
        local result = vim.system({ 'codex-delegate', '--ocp', case == 'lease-resolved' and 'handoff' or 'continue-release' },
          { text = true, stdin = vim.json.encode(request) }):wait()
        assert(result.code == 0, result.stderr)
        local retained = vim.json.decode(table.concat(vim.fn.readfile(execution_path), '\n'))
        assert(retained and retained.token == execution.token, 'reconciliation discarded active inspection lease')
        reconciled = true
      end)
      if not ok then reconciliation_error = err end
    end)
  end
  if case == 'busy' then
    chat.current_request = { fixture = true }
    f.tick(); f.settle()
    assert(chat._cockpit.continuation and chat._cockpit.continuation.checked, 'busy suppressed inspection')
    assert(f.prompts() == 0, 'busy duplicated execution')
    chat.current_request = nil
  elseif case == 'queue' then
    chat._cockpit.queue = { { state = 'Failed', prompt = 'Uncertain unrelated delivery', error = 'Preserve original delivery' } }
  elseif case == 'disconnect' then
    chat.acp_connection:disconnect()
    f.wait(function() return not chat.acp_connection:is_connected() end)
  elseif case == 'reservation' then
    local process = vim.system({ 'sleep', '10' })
    local function call(action, request)
      request.origin = origin
      local result = vim.system({ 'codex-delegate', '--ocp', action }, {
        text = true, stdin = vim.json.encode(request),
      }):wait()
      assert(result.code == 0, result.stderr)
      return vim.json.decode(result.stdout)
    end
    local snapshot = call('continue', {})
    local request = { token = 'crashed-editor', revisions = {}, editor_pid = process.pid, acp_pid = process.pid }
    for _, item in ipairs(snapshot.items) do table.insert(request.revisions, item.revision) end
    assert(call('continue-claim', request))
    assert(call('continue-start', request))
    process:kill(15); process:wait()
  elseif case == 'crash' then
    f.tick()
    f.wait(function() return f.prompts() == 1 and not chat.current_request and not chat.acp_connection:is_connected() end)
  elseif case == 'finished' then
    local dropped = false
    chat:add_callback('on_submitted', function()
      local head = chat._cockpit.queue[1]
      if head and not dropped then
        dropped = true
        head.complete = function() end -- Lose the local release callback after a real response.
      end
    end)
    f.tick()
    f.wait(function() return f.prompts() == 1 and not chat.current_request and #chat._cockpit.queue == 0 end)
  elseif case == 'unsent' then
    local submit = chat.submit
    chat.submit = function() error('known pre-ACP failure') end
    f.tick(); f.settle()
    chat.submit = submit
    assert(f.prompts() == 0, 'pre-ACP fixture unexpectedly sent')
  end
  local count = case == 'repeat' and 100 or ((case == 'finished' or case == 'crash') and 2 or 1)
  if case == 'repeat' then
    -- Run the watcher autonomously on a shortened test clock. No per-turn input.
    local clock = vim.uv.new_timer()
    -- Leave time for the dummy turn and its release between automatic polls.
    clock:start(2000, 2000, vim.schedule_wrap(function()
      if f.prompts() < count then f.tick() end
    end))
    -- Allow the same five seconds per turn as the individual recovery cases.
    local completed = vim.wait(count * 5000, function()
      return f.prompts() == count and not chat.current_request and #chat._cockpit.queue == 0
    end, 100)
    clock:stop(); clock:close()
    assert(completed, 'Automatic retriggers completed: ' .. f.prompts() .. '/' .. count ..
      ' ' .. vim.inspect(chat._cockpit.continuation))
  else
    for expected = (case == 'finished' or case == 'crash') and 2 or 1, count do
      f.tick()
      f.wait(function() return f.prompts() == expected and not chat.current_request and #chat._cockpit.queue == (case == 'queue' and 1 or 0) end)
    end
  end
  -- A model returning successfully without changing TODO is never completion.
  assert(f.prompts() == count, 'unchanged unfinished TODO stopped retriggering')
  if case == 'reconcile-once' then
    -- Delivered unchanged reconcile evidence waits; changed evidence is sent once more.
    for _ = 1, 3 do f.tick(); f.settle() end
    assert(f.prompts() == count, 'unchanged reconcile evidence was resent')
    task.progress.next = 'Changed blocker evidence'
    f.json(path, task); f.tick()
    f.wait(function() return f.prompts() == count + 1 and not chat.current_request and #chat._cockpit.queue == 0 end)
    count = count + 1
    for _ = 1, 3 do f.tick(); f.settle() end
    assert(f.prompts() == count, 'changed reconcile evidence was resent after delivery')
  end
  if (uncertain and case ~= 'legacy-resolved') or case == 'lease' or case == 'notification' then
    local events = vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')
    local prompt
    for _, line in ipairs(events) do
      local event = vim.json.decode(line)
      if event.method == 'session/prompt' then prompt = vim.json.encode(event.params) end
    end
    assert(prompt and prompt:find('reconcile', 1, true), 'uncertain evidence did not obtain inspection scope')
    if uncertain then
      local saved = vim.json.decode(table.concat(vim.fn.readfile(origin .. '.actions/.continuations'), '\n'))
      assert(vim.deep_equal(saved.uncertain, uncertain), 'original uncertainty was cleared or rewritten')
      assert(prompt:find('inspection only', 1, true), 'uncertain operation could be replayed')
    elseif case == 'notification' then
      local saved = vim.json.decode(table.concat(vim.fn.readfile(vim.env.TASK_REPO .. '/.codex-tasks/' .. f.worker.id .. '.json'), '\n'))
      assert(saved.notifications[1].delivery == 'failed', 'notification was retried or marked delivered')
      assert(prompt:find(f.worker.id, 1, true), 'uncertain worker silently excluded')
      local review = vim.system({ 'codex-delegate', '--ocp', 'review' }, { text = true, stdin = vim.json.encode({
        origin = origin, worker = f.worker.id, id = f.worker.notifications[1].id,
        reported_at = 'one', reviewer = origin, summary = 'Inspected exact report and result; no worker work remains',
        progress = { state = 'done', actor = 'none', next = 'Reviewed worker outcome; independent TODO remains' },
      }) }):wait()
      assert(review.code == 0, review.stderr)
    end
  end
  if case == 'lease-resolved' or case == 'legacy-resolved' then
    assert(reconciled, reconciliation_error or 'inspection did not reconcile')
    local saved = vim.json.decode(table.concat(vim.fn.readfile(origin .. '.actions/.continuations'), '\n'))
    assert(#saved.history > 0, 'reconciled original evidence was lost')
    f.tick()
    f.wait(function() return f.prompts() == count + 1 and not chat.current_request and #chat._cockpit.queue == 0 end)
    count = count + 1
    local last_prompt
    for _, line in ipairs(vim.fn.readfile(vim.env.TASK_BASE .. '/acp.log')) do
      local event = vim.json.decode(line)
      if event.method == 'session/prompt' then last_prompt = vim.json.encode(event.params) end
    end
    assert(not last_prompt:find('inspection only', 1, true), 'reconciled TODO remained inspection-only')
  end
  local action = vim.system({ 'agent-task', 'action' }, { text = true, stdin = vim.json.encode({
    op = 'set', origin = origin, title = 'Fixture decision', category = 'decision',
    request = 'Choose fixture option A or B',
  }) }):wait()
  assert(action.code == 0, action.stderr)
  task.id = id -- Simulate explicit coordinator repair before recording a valid wait.
  task.progress = { state = 'needs-decision', actor = 'user', summary = 'Decision required',
    origin = origin, actions = { vim.json.decode(action.stdout).id } }
  f.json(path, task); f.tick(); f.settle()
  assert(f.prompts() == count, 'approval/action wait executed')
  task.completed = true -- Fixture receipt only; watcher must never produce it.
  f.json(path, task); f.tick(); f.settle()
  assert(f.prompts() == count, 'all done did not stop')
end
