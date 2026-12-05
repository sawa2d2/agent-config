-- Opened by agent-task edit; the Visual mapping captures the active selection.
local M = {}
local workspace, plan_buffer
local conversations = {}
local serial = 0
local routes = {}
local default_chat
local function active()
  return conversations[vim.api.nvim_get_current_tabpage()]
end

-- Native tab pages share the plan buffer while retaining independent chat buffers.
function M.tabline()
  local labels = {}
  for index, tab in ipairs(vim.api.nvim_list_tabpages()) do
    local target = conversations[tab]
    if target then
      local name = (target._cockpit.label or target.title or ('Chat ' .. target._cockpit.number))
      name = vim.fn.strcharpart(name, 0, 24):gsub('%%', '%%%%')
      local selected = tab == vim.api.nvim_get_current_tabpage()
      table.insert(labels, '%' .. index .. 'T%#' .. (selected and 'TabLineSel' or 'TabLine') .. '# ' ..
        name .. (target.current_request and ' *' or '') .. ' %T')
    end
  end
  return table.concat(labels) .. '%#TabLineFill#%=%@v:lua.AgentCockpitNew@ + %X'
end

function M.new(section_key)
  if not plan_buffer or not vim.api.nvim_buf_is_valid(plan_buffer) then return M.open() end
  vim.cmd('tabnew')
  vim.api.nvim_win_set_buf(0, plan_buffer)
  return M.open(true, type(section_key) == 'string' and section_key or nil)
end

local function notify(message)
  vim.notify('agent-task: ' .. message, vim.log.levels.INFO)
end

local function run(target, action, data, callback)
  local ok, err = pcall(vim.system, { 'agent-task', action }, {
    stdin = vim.json.encode(data), text = true,
  }, function(result)
    vim.schedule(function()
      local decoded, value = pcall(vim.json.decode, result.stdout or '')
      if not decoded then
        target._cockpit.sending = false
        notify('CLI failed: ' .. (result.stderr or '') .. (result.stdout or ''))
      elseif value.error then
        target._cockpit.sending = false
        notify(value.error)
      else
        callback(value, result.code)
      end
    end)
  end)
  if not ok then target._cockpit.sending = false; notify(tostring(err)) end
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
function M.open(fresh, section_key)
  local chat = active()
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
  require('codecompanion.config').display.chat.window.pertab = true
  local editor = vim.api.nvim_get_current_win()
  local tab = vim.api.nvim_get_current_tabpage()
  plan_buffer = plan_buffer or vim.api.nvim_get_current_buf()
  serial = serial + 1
  chat = cc.chat({
    params = { adapter = chosen },
    auto_submit = false, stop_context_insertion = true,
    window_opts = {
      layout = 'vertical', position = 'left', pertab = true,
      opts = { number = false, relativenumber = false },
    },
    callbacks = { on_created = { function(created)
      created._cockpit = { sending = false, submission = 0, number = serial,
        label = serial == 1 and 'Default' or nil }
      require('agent_config_cockpit').attach(created, workspace, fresh or serial > 1, section_key)
      local ready = created.ready_for_input
      function created:ready_for_input(opts)
        ready(self, opts)
        local draft = created._cockpit.draft
        if draft and not (opts and opts.auto_submit) then
          created.ui:unlock_buf()
          vim.api.nvim_buf_set_lines(created.bufnr, created.header_line, -1, false, draft)
          created._cockpit.draft = nil
        end
      end
    end } },
  })
  if not chat then notify('Could not open CodeCompanion chat'); return end
  conversations[tab] = chat
  default_chat = default_chat or chat
  chat._cockpit.tab = tab
  chat._cockpit.editor = editor
  vim.o.showtabline = 2
  _G.AgentCockpitNew = M.new
  _G.AgentCockpitTabline = M.tabline
  vim.o.tabline = '%!v:lua.AgentCockpitTabline()'
  if vim.fn.exists(':CockpitNew') == 0 then
    vim.api.nvim_create_user_command('CockpitNew', M.new, {})
  end
  local target = chat
  vim.keymap.set({ 'n', 'i', 'x' }, '<C-c>', function()
    target._cockpit.submission = target._cockpit.submission + 1
    target._cockpit.sending = false
    if target.current_request or target.tool_orchestrator then target:stop() end
    vim.cmd('stopinsert')
    vim.cmd('normal! ' .. string.char(27))
  end, { buffer = target.bufnr, desc = 'Cancel ACP and return to Normal mode' })
  vim.api.nvim_create_autocmd('WinClosed', {
    pattern = { tostring(editor), tostring(target.ui.winnr) }, once = true,
    callback = function()
      -- Wait until either window is gone before closing the cockpit.
      vim.schedule(function()
        if conversations[tab] ~= target then return end
        local only_chat = #vim.api.nvim_list_wins() == 1 and vim.api.nvim_get_current_buf() == target.bufnr
        conversations[tab] = nil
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

-- Registration only happens for a selection, never for the + button.
function M.route(buffer, first, last)
  local section = require('agent_config_sections').register(buffer, first, last)
  local target = routes[section.key]
  if not target and not section.id then target = default_chat end
  if target and (not vim.api.nvim_buf_is_valid(target.bufnr) or
      not vim.api.nvim_tabpage_is_valid(target._cockpit.tab)) then target = nil end
  if not target then target = M.new(section.id and section.key or nil) end
  if not target then error('Could not open section conversation') end
  routes[section.key] = target
  if not section.id then default_chat = target end
  target._cockpit.label = section.label or section.title
  vim.api.nvim_set_current_tabpage(target._cockpit.tab)
  vim.api.nvim_win_set_buf(target._cockpit.editor, buffer)
  vim.api.nvim_set_current_win(target._cockpit.editor)
  vim.cmd('redrawtabline')
  return target
end

local function available(target, adapter, session)
  if active() ~= target or not vim.api.nvim_buf_is_valid(target.bufnr) or target.adapter ~= adapter then
    notify('Reviewed CodeCompanion chat closed or adapter changed; review again'); return false
  end
  if session and (not target.acp_connection or target.acp_connection.session_id ~= session) then
    notify('Reviewed ACP session changed; review again'); return false
  end
  if target._cockpit.sending or target.current_request then notify('CodeCompanion is busy; wait and review again'); return false end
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
    if ticket ~= target._cockpit.submission then notify('Cancelled'); return end
    if not available(target, adapter, session) then return end
    target._cockpit.sending = true
    run(target, 'send', { request = request, reviewed = task, confirmed = true }, function(result)
      if ticket ~= target._cockpit.submission then return end
      target._cockpit.sending = false
      if not available(target, adapter, session) then return end
      if result.completion then
        local ok, err = pcall(require('agent_config_plan').mark, request, result.completion)
        if not ok then notify(tostring(err)); return end
      end
      require('codecompanion.interactions.chat').open({ ui = target.ui })
      vim.cmd('lcd ' .. vim.fn.fnameescape(workspace))
      -- Bypass buffer parsing so Markdown tokens and UTF-8 stay literal. The
      -- exact reviewed payload is added to history and displayed separately.
      local draft = vim.api.nvim_buf_get_lines(target.bufnr, target.header_line, -1, false)
      local message = { role = 'user', content = result.content }
      -- Auto-submit bypasses parsing; keep the draft out of the sent history.
      target.ui:unlock_buf()
      vim.api.nvim_buf_set_lines(target.bufnr, target.header_line, -1, false, { '' })
      target._cockpit.draft = draft
      notify('Sending to ' .. (target._cockpit.label or target.title or ('Chat ' .. target._cockpit.number)) .. ' [ACP ' .. tostring(session) .. ']')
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
    'Conversation: ' .. (target._cockpit.label or target.title or ('Chat ' .. target._cockpit.number)) .. '  Agent: ' .. adapter.name .. '  ACP: ' .. tostring(session) .. '  Buffer: ' .. target.bufnr,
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
  local source_buffer = vim.api.nvim_get_current_buf()
  local target = active()
  if not target then notify('Open the cockpit with plan edit first'); return end
  local request = {
    lines = lines, start = { a[2] - 1, start_col }, ['end'] = { b[2] - 1, end_col },
    kind = mode == 'V' and 'line' or 'character',
    source = vim.api.nvim_buf_get_name(0),
    server = vim.v.servername ~= '' and vim.v.servername or vim.fn.serverstart(),
  }
  if request.source == '' then request.source = '[unsaved buffer]' end
  -- Leave Visual mode without touching registers, marks used for extraction, or text.
  vim.cmd('normal! ' .. string.char(27))
  local last_row = b[2]
  if mode == 'v' and last_row > a[2] and end_col == 0 then last_row = last_row - 1 end
  local routed, destination = pcall(M.route, source_buffer, a[2], last_row)
  if not routed then notify(tostring(destination)); return end
  target = destination
  request.editor_lines = vim.api.nvim_buf_get_lines(source_buffer, 0, -1, false)
  local adapter = target.adapter
  target._cockpit.submission = target._cockpit.submission + 1
  local ticket = target._cockpit.submission
  local function resolve()
    local session = target.acp_connection and target.acp_connection.session_id
    if not available(target, adapter, session) then return end
    run(target, 'prepare', { request = request }, function(task)
      if ticket ~= target._cockpit.submission then return end
      if task.prompt ~= table.concat(selected, '\n') then
        notify('Selection could not be represented exactly; nothing was sent'); return
      end
      confirm_or_send(request, task, target, adapter, session, ticket)
    end)
  end
  local timer = vim.uv.new_timer()
  local attempts = 0
  timer:start(0, 50, vim.schedule_wrap(function()
    attempts = attempts + 1
    if ticket ~= target._cockpit.submission or active() ~= target then
      timer:stop(); timer:close(); return
    end
    if target.acp_connection and target.acp_connection:is_connected() then
      timer:stop(); timer:close(); resolve()
    elseif attempts >= 200 then
      timer:stop(); timer:close(); notify('Section ACP session is not ready; select again')
    end
  end))
end

return M
