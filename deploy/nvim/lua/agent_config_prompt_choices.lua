-- Live CodeCompanion prompts belong to one editor, chat and request. The
-- installed prompt mappings own preview, cancellation, cleanup and response.
local M = {}
local api = vim.api
local pending = {}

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
  pending[chat.bufnr] = item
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
        require('agent_config_actions').refresh()
      end
    end,
  })
  api.nvim_create_autocmd('BufWipeout', { callback = function(ev) pending[ev.buf] = nil end })
end

function M.select(item)
  if not current(item) then return end
  local chat = item.chat
  local function context()
    if item.include_line then
      return api.nvim_buf_get_lines(chat.bufnr, item.include_line - 1, item.include_line, false)[1]
    end
    return item.title
  end
  local tick = item.include_line and api.nvim_buf_get_changedtick(chat.bufnr)
  local prompt = context()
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
        local input = vim.ui.input
        local input_opts, submit
        vim.ui.input = function(opts, finish) input_opts, submit = opts, finish end
        local ok, err = pcall(choice.callback)
        vim.ui.input = input
        if not ok then error(err) end
        if submit then input(input_opts, function(answer) if valid() then submit(answer) end end) end
      end)
    end)
end
return M
