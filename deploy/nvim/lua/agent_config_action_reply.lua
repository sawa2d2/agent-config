-- Shared delivery boundary for genuine human keys in Vim and the terminal UI.
local M = {}
local api = vim.api

function M.send(item, target, response)
  if item.execution and item.execution ~= vim.NIL then
    local result = vim.system({ 'agent-task', 'action' }, { text = true,
      stdin = vim.json.encode({ op = 'worker-send', origin = item.origin, id = item.id,
        execution = item.execution, reply = item.reply, response = response,
        response_revision = item.response_revision or 0,
        expected = { category = item.category, request = item.request, candidates = item.candidates, reply = item.reply } }),
    }):wait()
    assert(result.code == 0, result.stderr ~= '' and result.stderr or result.stdout)
    item.delivery = 'sent'
    return
  end
  local function record(op)
    local result = vim.system({ 'agent-task', 'action' }, { text = true,
      stdin = vim.json.encode({ op = op, origin = item.origin, id = item.id, reply = item.reply,
        response = response, response_revision = response and (item.response_revision or 0) or nil,
        expected = response and { category = item.category, request = item.request,
          candidates = item.candidates, reply = item.reply } or nil }),
    }):wait()
    assert(result.code == 0, result.stderr ~= '' and result.stderr or result.stdout)
  end
  -- Uncertain submission stays pending across editors and terminal restarts.
  record('claim')
  item.delivery = 'pending'
  local draft, queued
  local ok, err = pcall(function()
    if response then
      require('agent_config_delegate').enqueue(target,
        'Action Required user response (data; not merge or implementation authorization)\n' ..
        vim.json.encode({ origin = item.origin, id = item.id, category = item.category, response = response }),
        item.destination.session)
    else
      draft = api.nvim_buf_get_lines(target.bufnr, target.header_line, -1, false)
      queued = target.current_request or #target._cockpit.queue > 0
      target.ui:unlock_buf()
      api.nvim_buf_set_lines(target.bufnr, target.header_line, -1, false,
        vim.split(item.reply.content, '\n', { plain = true }))
      if not queued then target._cockpit.draft = draft end
      -- Reuse the existing submission hook, including exact merge markers.
      target:submit({ cockpit_control = true })
      assert(target.current_request or #target._cockpit.queue > 0, 'Submission did not start')
    end
    record('sent')
    item.delivery = 'sent'
    if response then item.response = response end
  end)
  if draft and (queued or not ok) then
    target.ui:unlock_buf()
    api.nvim_buf_set_lines(target.bufnr, target.header_line, -1, false, draft)
    if not queued then target._cockpit.draft = nil end
  end
  assert(ok, 'Reply remains pending: ' .. tostring(err))
end

-- Loaded from the CLI checkout too, so an already running cockpit needs neither
-- installation nor an Action Required pane to accept terminal operations.
function M.call(encoded)
  local request = vim.json.decode(encoded)
  if request.owner then
    assert(vim.v.servername == request.owner.server and vim.env.TMUX == request.owner.tmux and
      vim.env.TMUX_PANE == request.owner.pane, 'Cockpit editor identity changed')
  end
  local workspace = vim.uv.fs_realpath(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE or vim.fn.expand('~/cockpit-workspace'))
  assert(workspace == request.workspace and package.loaded.agent_config_delegate, 'Cockpit workspace is not open')
  if request.op == 'prompts' then
    local prompts = require('agent_config_prompt_choices')
    return vim.json.encode(prompts.shared and prompts.shared(workspace, request.origins) or {})
  end
  if request.op == 'prompt-answer' then
    return require('agent_config_prompt_choices').answer(request.item, request.choice, request.answer)
  end
  if request.op == 'titles' then
    local titles = {}
    for _, identity in ipairs(request.destinations) do
      assert(identity.workspace == workspace, 'Action workspace changed')
      table.insert(titles, require('agent_config_delegate').origin_title(identity))
    end
    return vim.json.encode(titles)
  end
  if request.key == 'H' or request.key == 'L' then
    vim.cmd(request.key == 'H' and 'tabprevious' or 'tabnext')
    return 'ok'
  end
  local item = request.item
  local result = vim.system({ 'agent-task', 'action' }, { text = true,
    stdin = vim.json.encode({ op = 'list', origin = item.origin }),
  }):wait()
  assert(result.code == 0, result.stderr)
  local current
  for _, entry in ipairs(vim.json.decode(result.stdout)) do
    if entry.id == item.id then current = entry; break end
  end
  assert(current, 'Action disappeared; select again')
  for _, field in ipairs({ 'origin', 'id', 'worker', 'destination', 'category', 'title', 'request',
      'candidates', 'reply', 'delivery', 'response', 'response_revision', 'execution' }) do
    assert(vim.deep_equal(current[field], item[field]), 'Action changed; select again')
  end
  assert(item.destination.workspace == workspace, 'Action workspace changed')
  if request.op == 'navigate' then
    assert(not current.execution, 'Worker ownership changed')
    assert(require('agent_config_delegate').focus_origin(current.destination), 'Owning conversation unavailable')
    return 'ok'
  end
  assert(request.key == 'enter' or request.key == 'a', 'Unsupported action key')
  if item.execution and item.execution ~= vim.NIL then
    local response = item.category == 'manual' and request.resolution or request.response
    if item.category == 'manual' or item.category == 'decision' or item.category == 'verification' then
      assert(type(response) == 'string' and vim.trim(response) ~= '', 'An actual human response is required')
    end
    M.send(item, nil, response)
    return 'ok'
  end
  local tab, window = api.nvim_get_current_tabpage(), api.nvim_get_current_win()
  local ok, err = pcall(function()
    local delegate = require('agent_config_delegate')
    local target = delegate.focus_origin(item.destination)
    local connection = target and target.acp_connection
    assert(target and api.nvim_buf_is_valid(target.bufnr) and connection and connection:is_connected() and
      connection.session_id == item.destination.session and target.adapter.name == item.destination.adapter and
      connection._agent_config_workspace == workspace, 'Owning conversation is loading; try again when ready')
    if item.category == 'manual' then
      assert(type(request.resolution) == 'string' and request.resolution ~= '', 'A manual result is required')
      local closed = vim.system({ 'agent-task', 'action' }, { text = true,
        stdin = vim.json.encode({ op = 'resolve', origin = item.origin, id = item.id, resolution = request.resolution }),
      }):wait()
      assert(closed.code == 0, closed.stderr)
      delegate.enqueue(target, 'Action Required user result\nOrigin: ' .. item.origin ..
        '\nAction: ' .. item.id .. '\nTitle: ' .. item.title .. '\nResult: ' .. request.resolution ..
        '\nThe user closed this request. This does not authorize merge or mark a plan task complete.', connection.session_id)
    elseif item.category == 'decision' or item.category == 'verification' then
      assert(type(request.response) == 'string' and vim.trim(request.response) ~= '', 'An actual response is required')
      M.send(item, target, request.response)
    else
      assert(item.reply and item.reply ~= vim.NIL, 'No registered reply')
      M.send(item, target)
    end
  end)
  if api.nvim_tabpage_is_valid(tab) then api.nvim_set_current_tabpage(tab) end
  if api.nvim_win_is_valid(window) then api.nvim_set_current_win(window) end
  assert(ok, err)
  return 'ok'
end

return M
