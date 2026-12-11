-- Human-only presentation. Never add log text to a chat object or ACP request.
local M = {}

function M.directory()
  return vim.fn.stdpath('state') .. '/agent-config/cockpit/origins'
end

-- Same identity/index format as worker completion notifications; reading logs
-- neither claims notifications nor submits the selected-conversation queue.
function M.origin(target)
  local connection = target.acp_connection
  assert(connection and connection.session_id, 'ACP conversation is not ready')
  local identity = { workspace = connection._agent_config_workspace,
    adapter = target.adapter.name, session = connection.session_id }
  local key = vim.fn.sha256(vim.json.encode({ identity.workspace, identity.adapter, identity.session }))
  local directory = M.directory()
  local path = directory .. '/' .. key .. '.json'
  if vim.uv.fs_stat(path) then
    assert(vim.deep_equal(identity, vim.json.decode(table.concat(vim.fn.readfile(path), '\n'))),
      'Worker log origin identity changed')
  else
    vim.fn.mkdir(directory, 'p', 448)
    local fd, err = vim.uv.fs_open(path, 'wx', 384)
    assert(fd, err)
    local bytes, write_error = vim.uv.fs_write(fd, vim.json.encode(identity), 0)
    vim.uv.fs_close(fd)
    assert(bytes, write_error)
  end
  require('agent_config_planner_state').register(identity, target._cockpit and target._cockpit.section_title)
  return path
end

function M.watch(target)
  local api = vim.api
  local buffer = api.nvim_create_buf(false, true)
  vim.bo[buffer].bufhidden = 'hide'
  vim.bo[buffer].undolevels = -1
  vim.bo[buffer].modifiable = false
  vim.b[buffer].agent_config_human_only = true
  vim.b[buffer].agent_config_worker_logs = true
  local window
  -- Keep this conversation's logs below its plan view.
  api.nvim_win_call(target._cockpit.editor, function()
    vim.cmd('belowright split')
    window = api.nvim_get_current_win()
    api.nvim_win_set_buf(window, buffer)
  end)
  vim.wo[window].winbar = 'Worker logs (human only)'
  -- nvim_win_set_height includes the winbar; reserve 12 actual text rows.
  api.nvim_win_set_height(window, 12 + vim.fn.getwininfo(window)[1].winbar)
  vim.wo[window].number, vim.wo[window].relativenumber = false, false
  local timer = vim.uv.new_timer()
  local busy, stopped = false, false
  local displayed_lines
  local function show(lines)
    if stopped or not api.nvim_buf_is_valid(buffer) then return end
    if vim.deep_equal(lines, displayed_lines) then return end
    displayed_lines = lines
    vim.bo[buffer].modifiable = true
    api.nvim_buf_set_lines(buffer, 0, -1, false, lines)
    vim.bo[buffer].modifiable = false
    if api.nvim_win_is_valid(window) and api.nvim_win_get_buf(window) == buffer then
      api.nvim_win_set_cursor(window, { #lines, 0 })
    end
  end
  local function stop()
    if stopped then return end
    stopped = true
    timer:stop(); timer:close()
    if api.nvim_win_is_valid(window) then pcall(api.nvim_win_close, window, true) end
    if api.nvim_buf_is_valid(buffer) then api.nvim_buf_delete(buffer, { force = true }) end
  end
  target:add_callback('on_closed', stop)
  api.nvim_create_autocmd('BufWipeout', { buffer = target.bufnr, once = true, callback = stop })
  local function refresh()
    if stopped or busy then return end
    local connection = target.acp_connection
    if not connection or not connection.session_id then
      show({ 'Worker logs unavailable: waiting for the exact ACP conversation.' }); return
    end
    local ok, origin = pcall(M.origin, target)
    if not ok then show({ 'Worker logs unavailable: ' .. tostring(origin) }); return end
    local session = connection.session_id
    busy = true
    local started, err = pcall(vim.system, { 'codex-delegate', '--logs', origin }, { text = true }, function(result)
      vim.schedule(function()
        busy = false
        if stopped then return end
        if target.acp_connection ~= connection or connection.session_id ~= session then
          show({ 'Worker logs unavailable: ACP conversation changed; waiting for refresh.' }); return
        end
        local decoded, lines = pcall(vim.json.decode, result.stdout or '')
        if result.code ~= 0 or not decoded or type(lines) ~= 'table' then
          show({ 'Worker logs unavailable: ' .. (result.stderr or 'invalid log response') }); return
        end
        show(lines)
      end)
    end)
    if not started then busy = false; show({ 'Worker logs unavailable: ' .. tostring(err) }) end
  end
  show({ 'Worker logs unavailable: waiting for the exact ACP conversation.' })
  target._cockpit.refresh_logs = refresh
  timer:start(0, 3000, vim.schedule_wrap(refresh))
end

return M
