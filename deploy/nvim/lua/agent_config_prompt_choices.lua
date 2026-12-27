-- Live CodeCompanion prompts belong to one editor, chat and request. The
-- installed prompt mappings own preview, cancellation, cleanup and response.
local M = {}
local api = vim.api
local pending = {}
local publish

local function current(item)
  local chat, connection = item.chat, item.connection
  local window = chat.ui.winnr
  return pending[chat.bufnr] == item and window and api.nvim_win_is_valid(window) and
    api.nvim_win_get_buf(window) == chat.bufnr and api.nvim_win_get_tabpage(window) == chat._cockpit.tab and
    chat.acp_connection == connection and
    connection:is_connected() and connection.session_id == item.session and
    connection._agent_config_workspace == item.workspace and chat.adapter.name == item.adapter and
    chat.current_request == item.request and not (item.request and item.request.cancelled)
end

function M.focus(item)
  if current(item) then api.nvim_set_current_win(item.chat.ui.winnr) end
end

function M.items()
  local items = {}
  for _, item in pairs(pending) do
    if current(item) then table.insert(items, item) end
  end
  table.sort(items, function(a, b) return a.chat.bufnr < b.chat.bufnr end)
  return items
end

local function mapping(chat, key)
  return api.nvim_buf_call(chat.bufnr, function() return vim.fn.maparg(key, 'n', false, true) end)
end

local function register(chat, title, offered, include_line)
  local connection = chat.acp_connection
  if not connection or not connection.session_id then return end
  local item = { chat = chat, title = title, connection = connection, session = connection.session_id,
    workspace = connection._agent_config_workspace, adapter = chat.adapter.name, request = chat.current_request,
    choices = {}, include_line = include_line }
  local seen = {}
  for _, choice in ipairs(offered) do
    local map = mapping(chat, choice.key)
    if not seen[choice.key] and map.buffer == 1 and map.desc == choice.desc and type(map.callback) == 'function' then
      seen[choice.key] = true
      choice.callback = map.callback
      table.insert(item.choices, choice)
    end
  end
  item.id = vim.fn.sha256(vim.v.servername .. ':' .. vim.fn.getpid() .. ':' .. tostring(vim.uv.hrtime()))
  item.origin = require('agent_config_progress').origin(chat)
  pending[chat.bufnr] = item
  publish()
  require('agent_config_actions').refresh()
end

local function question_choices(question)
  local choices = {}
  local function add(key, label, desc, input)
    table.insert(choices, { key = key, label = label, desc = 'CodeCompanion question: ' .. desc, input = input })
  end
  local options = question.options or {}
  if question.multiSelect and #options > 0 then
    add('g1', 'Yes', 'include this option')
    add('g2', 'No', 'exclude this option')
  else
    for i = 1, math.min(9, #options) do
      local option = options[i]
      local label = option.label .. (option.recommended and ' (recommended)' or '') ..
        (option.description and ' - ' .. option.description or '')
      add('g' .. i, label, option.label)
    end
    add('gc', 'Write a custom answer', 'write a custom answer', true)
  end
  add('gs', 'Skip this question', 'skip this question')
  return choices
end

function M.install()
  if M.installed then return end
  M.installed = true
  local prefix = 'codecompanion.interactions.chat.helpers.'
  local approvals, questions = require(prefix .. 'approval_prompt'), require(prefix .. 'question_prompt')
  local request, ask = approvals.request, questions.ask
  function approvals.request(chat, opts)
    local finish = request(chat, opts)
    if chat._cockpit then
      local choices = {}
      for _, choice in ipairs(opts.choices) do
        table.insert(choices, { key = choice.keymap, desc = choice.label, label = choice.label, preview = choice.preview })
      end
      register(chat, table.concat(vim.tbl_filter(function(s) return s ~= '' end,
        { opts.title or '', opts.prompt or '' }), '\n'), choices)
    end
    return finish
  end
  function questions.ask(chat, opts)
    ask(chat, opts)
    if chat._cockpit and api.nvim_buf_is_valid(chat.bufnr) then
      -- The native multi-select prompt updates its final line after every Yes/No.
      local line = opts.question.multiSelect and #(opts.question.options or {}) > 0 and
        api.nvim_buf_line_count(chat.bufnr) or nil
      register(chat, opts.question.question, question_choices(opts.question), line)
    end
  end
  api.nvim_create_autocmd('User', {
    pattern = { 'CodeCompanionToolApprovalFinished', 'CodeCompanionToolQuestionAnswered' },
    callback = function(ev)
      if ev.data and pending[ev.data.bufnr] then
        pending[ev.data.bufnr] = nil
        publish()
        require('agent_config_actions').refresh()
      end
    end,
  })
  api.nvim_create_autocmd('BufWipeout', { callback = function(ev)
    if pending[ev.buf] then
      pending[ev.buf] = nil
      vim.schedule(publish)
    end
  end })
  publish()
end

local function context(item)
  if item.include_line then
    return api.nvim_buf_get_lines(item.chat.bufnr, item.include_line - 1, item.include_line, false)[1]
  end
  return item.title
end

-- Export only live native responses. The terminal's decision menu supplies
-- named candidates and a separate free-text "Other" operation.
local function snapshot(item)
  local prompt = context(item)
  if not prompt then return end
  local candidates, by_label, custom = {}, {}, nil
  local seen, duplicate = {}, false
  for _, choice in ipairs(item.choices) do
    if seen[choice.label] then duplicate = true end
    seen[choice.label] = true
  end
  for _, choice in ipairs(item.choices) do
    if not choice.preview and mapping(item.chat, choice.key).callback == choice.callback then
      if choice.input then custom = choice
      else
        local label = choice.label
        if duplicate then label = choice.key .. ': ' .. label end
        table.insert(candidates, label)
        by_label[label] = choice
      end
    end
  end
  if #candidates == 0 and not custom then return end
  return { id = item.id, origin = item.origin, native = true, category = 'decision',
    destination = { workspace = item.workspace, session = item.session, adapter = item.adapter },
    title = item.title, request = prompt, candidates = candidates, accepts_custom = custom ~= nil,
    response_revision = item.include_line and api.nvim_buf_get_changedtick(item.chat.bufnr) or 0 },
    by_label, custom
end

function M.shared(workspace, origins)
  local rows = {}
  for _, item in ipairs(M.items()) do
    if item.workspace == workspace and vim.fs.dirname(item.origin) == origins then
      local row = snapshot(item)
      if row then table.insert(rows, row) end
    end
  end
  return rows
end

-- A zero count also identifies a second editor for the same workspace.
local last_count, checking
publish = function()
  local lock = vim.env.AGENT_CONFIG_COCKPIT_LOCK
  if not lock or not vim.env.TMUX then return end
  local workspace = vim.uv.fs_realpath(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE)
  local origins = require('agent_config_progress').directory()
  local count = #M.shared(workspace, origins)
  -- Cancellation, remapping and ACP disconnects need not emit a finish event.
  if next(pending) and not checking then
    checking = vim.defer_fn(function()
      checking = nil
      publish()
    end, 500)
  end
  if count == last_count then return end
  local directory = vim.fs.dirname(lock) .. '/prompts/' .. vim.fn.sha256(workspace)
  local path = directory .. '/' .. vim.fs.basename(lock)
  local temporary = path .. '.' .. vim.fn.getpid()
  local record = { server = vim.v.servername, inode = assert(vim.uv.fs_stat(vim.v.servername)).ino,
    tmux = vim.env.TMUX, pane = vim.env.TMUX_PANE, origins = origins, count = count }
  vim.fn.mkdir(directory, 'p', 448)
  assert(vim.fn.writefile({ vim.json.encode(record) }, temporary, 'b') == 0)
  assert(vim.uv.fs_rename(temporary, path))
  if not last_count then
    api.nvim_create_autocmd('VimLeavePre', { callback = function() vim.fn.delete(path) end })
  end
  last_count = count
end

-- Capture the native custom-answer continuation so both clients finish the
-- same mapping after their own input has been collected.
local function custom_input(choice)
  local input = vim.ui.input
  local opts, submit
  vim.ui.input = function(options, finish) opts, submit = options, finish end
  local ok, err = pcall(choice.callback)
  vim.ui.input = input
  if not ok then error(err) end
  return opts, submit
end

function M.answer(row, operation, answer)
  for _, item in ipairs(M.items()) do
    if item.id == row.id then
      api.nvim_win_call(item.chat.ui.winnr, function()
        assert(current(item), 'Action changed')
        local live, choices, custom = snapshot(item)
        assert(vim.deep_equal(live, row), 'Action changed')
        local choice = operation == 'candidate' and choices[answer] or (operation == 'other' and custom)
        assert(choice and type(answer) == 'string' and answer ~= '', 'Invalid native response')
        item.menu = nil
        if choice.input then
          local _, submit = custom_input(choice)
          assert(submit, 'Action changed')
          submit(answer)
        else
          choice.callback()
        end
      end)
      return 'ok'
    end
  end
  error('Action disappeared')
end

function M.select(item)
  if not current(item) then return end
  local chat = item.chat
  local tick = item.include_line and api.nvim_buf_get_changedtick(chat.bufnr)
  local prompt = context(item)
  if not prompt then return end
  local ticket = {}
  item.menu = ticket
  local used = false
  vim.ui.select(item.choices, { prompt = prompt, format_item = function(choice) return choice.label end },
    function(choice, index)
      if used or item.menu ~= ticket then return end
      used = true
      local function valid()
        return item.menu == ticket and current(item) and
          (not tick or api.nvim_buf_get_changedtick(chat.bufnr) == tick) and
          mapping(chat, choice.key).callback == choice.callback
      end
      if not choice or choice ~= item.choices[index] or not valid() then return end
      if choice.preview then
        api.nvim_set_current_win(chat.ui.winnr)
        if valid() then choice.callback() end
        return
      end
      api.nvim_win_call(chat.ui.winnr, function()
        if not valid() then return end
        if not choice.input then return choice.callback() end
        -- The native custom-answer mapping opens asynchronous input. Recheck
        -- ownership at its completion too, before CodeCompanion resolves it.
        local opts, submit = custom_input(choice)
        if submit then vim.ui.input(opts, function(answer) if valid() then submit(answer) end end) end
      end)
    end)
end
return M
