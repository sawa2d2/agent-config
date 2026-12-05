-- Opened by agent-task edit; the Visual mapping captures the active selection.
local M = {}
local chat, workspace
local sending = false
local submission = 0

local function notify(message)
  vim.notify('agent-task: ' .. message, vim.log.levels.INFO)
end

local function run(action, data, callback)
  local ok, err = pcall(vim.system, { 'agent-task', action }, {
    stdin = vim.json.encode(data), text = true,
  }, function(result)
    vim.schedule(function()
      local decoded, value = pcall(vim.json.decode, result.stdout or '')
      if not decoded then
        sending = false
        notify('CLI failed: ' .. (result.stderr or '') .. (result.stdout or ''))
      elseif value.error then
        sending = false
        notify(value.error)
      else
        callback(value, result.code)
      end
    end)
  end)
  if not ok then sending = false; notify(tostring(err)) end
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

-- Opening authenticates/resumes ACP, but never submits a user message.
function M.open()
  local chosen = vim.env.AGENT_CONFIG_ACP_AGENT
  if chosen == 'claude' then chosen = 'claude_code' end
  if chosen ~= 'bob' and chosen ~= 'claude_code' and chosen ~= 'codex' then
    notify('set AGENT_CONFIG_ACP_AGENT={codex|claude|bob} before launching Neovim'); return
  end
  if chat and vim.api.nvim_buf_is_valid(chat.bufnr) then
    require('codecompanion.interactions.chat').open({ ui = chat.ui })
    return chat
  end
  local ok, cc = pcall(require, 'codecompanion')
  if not ok then notify('CodeCompanion.nvim is required'); return end
  workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE or vim.fn.expand('~/cockpit-workspace')
  workspace = vim.uv.fs_realpath(workspace)
  if not workspace then notify('Cockpit workspace does not exist'); return end
  local adapter = require('codecompanion.adapters').resolve(chosen)
  if not adapter or adapter.type ~= 'acp' then notify('Configure an ACP adapter with agent-acp.lua'); return end
  local editor = vim.api.nvim_get_current_win()
  chat = cc.chat({
    params = { adapter = chosen },
    auto_submit = false, stop_context_insertion = true,
    window_opts = {
      layout = 'vertical', position = 'left',
      opts = { number = false, relativenumber = false },
    },
    callbacks = { on_created = { function(created)
      require('agent_config_cockpit').attach(created, workspace)
    end } },
  })
  if not chat then notify('Could not open CodeCompanion chat'); return end
  local target = chat
  vim.keymap.set({ 'n', 'i', 'x' }, '<C-c>', function()
    submission = submission + 1
    sending = false
    if target.current_request or target.tool_orchestrator then target:stop() end
    vim.cmd('stopinsert')
    vim.cmd('normal! ' .. string.char(27))
  end, { buffer = target.bufnr, desc = 'Cancel ACP and return to Normal mode' })
  vim.api.nvim_create_autocmd('WinClosed', {
    pattern = { tostring(editor), tostring(target.ui.winnr) }, once = true,
    callback = function()
      -- Wait until either window is gone before closing the cockpit.
      vim.schedule(function()
        if chat ~= target then return end
        local only_chat = #vim.api.nvim_list_wins() == 1 and vim.api.nvim_get_current_buf() == target.bufnr
        chat = nil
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
  return chat
end

local function available(target, adapter, session)
  if chat ~= target or not vim.api.nvim_buf_is_valid(target.bufnr) or target.adapter ~= adapter then
    notify('Reviewed CodeCompanion chat closed or adapter changed; review again'); return false
  end
  if session and (not target.acp_connection or target.acp_connection.session_id ~= session) then
    notify('Reviewed ACP session changed; review again'); return false
  end
  if sending or target.current_request then notify('CodeCompanion is busy; wait and review again'); return false end
  if not target.acp_connection or not target.acp_connection:is_connected() then
    notify('ACP workspace session is not ready; nothing sent'); return false
  end
  return true
end

local function confirm_or_send(request, task, target, adapter, session, ticket)
  local buffer
  local consumed = false
  local function answer(yes)
    if consumed then return end
    consumed = true
    if buffer and vim.api.nvim_buf_is_valid(buffer) then vim.api.nvim_buf_delete(buffer, { force = true }) end
    if not yes then notify('Cancelled'); return end
    if ticket ~= submission then notify('Cancelled'); return end
    if not available(target, adapter, session) then return end
    sending = true
    run('send', { request = request, reviewed = task, confirmed = true }, function(result)
      if ticket ~= submission then return end
      sending = false
      if not available(target, adapter, session) then return end
      if result.completion then
        local ok, err = pcall(require('agent_config_plan').mark, request, result.completion)
        if not ok then notify(tostring(err)); return end
      end
      require('codecompanion.interactions.chat').open({ ui = target.ui })
      vim.cmd('lcd ' .. vim.fn.fnameescape(workspace))
      -- Bypass buffer parsing so Markdown tokens and UTF-8 stay literal. The
      -- exact reviewed payload is added to history and displayed separately.
      local message = { role = 'user', content = result.content }
      target:add_message(message)
      target:add_buf_message(message)
      local ok, err = pcall(target.submit, target, { auto_submit = true })
      if not ok then notify('Submission failed; inspect chat before retrying: ' .. tostring(err)) end
    end)
  end
  if vim.env.AGENT_CONFIG_DELEGATE_CONFIRM ~= '1' then
    answer(true)
    return
  end
  local lines = {
    'Send to cockpit? [Y/n] — Enter / y / yes sends; n / no / Esc / Ctrl+C cancels',
    'Agent: ' .. adapter.name .. '  CodeCompanion buffer: ' .. target.bufnr,
    'Path: ' .. task.path .. '  Routing: ' .. task.mode,
    'Session: ' .. (task.session ~= vim.NIL and task.session or '(current session)') .. '  Branch: ' .. (task.branch ~= vim.NIL and task.branch or '(agent chooses if delegating)'),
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

function M.visual()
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
  local target = chat
  if not target then notify('Open the cockpit with plan edit first'); return end
  local adapter = target.adapter
  local session = target.acp_connection and target.acp_connection.session_id
  if not available(target, adapter, session) then return end
  local request = {
    lines = lines, start = { a[2] - 1, start_col }, ['end'] = { b[2] - 1, end_col },
    kind = mode == 'V' and 'line' or 'character',
    source = vim.api.nvim_buf_get_name(0),
    server = vim.v.servername ~= '' and vim.v.servername or vim.fn.serverstart(),
  }
  if request.source == '' then request.source = '[unsaved buffer]' end
  -- Leave Visual mode without touching registers, marks used for extraction, or text.
  vim.cmd('normal! ' .. string.char(27))
  submission = submission + 1
  local ticket = submission
  local function resolve()
    run('prepare', { request = request }, function(task)
      if ticket ~= submission then return end
      if task.prompt ~= table.concat(selected, '\n') then
        notify('Selection could not be represented exactly; nothing was sent'); return
      end
      confirm_or_send(request, task, target, adapter, session, ticket)
    end)
  end
  resolve()
end

return M
