-- CodeCompanion keeps history and input in one buffer. Reject edits outside
-- the current input body before either submission parsing or another render.
local M = {}
local readers = setmetatable({}, { __mode = 'k' })
local history_resets = setmetatable({}, { __mode = 'k' })
local parser_installed = false

function M.message(chat)
  return readers[chat]()
end

function M.has_cleanup_input(chat)
  return readers[chat](true) ~= nil
end

function M.clear(chat)
  history_resets[chat]()
  vim.api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { '' })
end

function M.attach(chat)
  local api, buffer = vim.api, chat.bufnr
  local ns = api.nvim_create_namespace('AgentCockpitInput')
  local group = api.nvim_create_augroup('AgentCockpitInput' .. buffer, { clear = true })
  local snapshot = api.nvim_buf_get_lines(buffer, 0, -1, false)
  local body = chat.header_line -- 1-based heading equals 0-based first body row
  local trusted, pending = 0, false
  local submitted = false
  local live, draft = false, { '' }
  local response = {}
  local restore
  local rule_rows, snapshot_rule_rows = {}, {}
  local rendering_context = false
  if chat.parsers then
    -- Track rows written by the context renderer. User edits can have exactly
    -- the same text, and the submission parser strips leading Markdown quotes.
    for _, name in ipairs({ 'add', 'render' }) do
      local original = chat.context[name]
      chat.context[name] = function(self, ...)
        rendering_context = true
        local ok, result = pcall(original, self, ...)
        rendering_context = false
        if not ok then error(result) end
        return result
      end
    end
    readers[chat] = function(for_cleanup)
      restore()
      if not body then return nil end
      local lines = api.nvim_buf_get_lines(buffer, body, -1, false)
      if for_cleanup then
        for i in ipairs(lines) do
          if rule_rows[body + i - 1] then lines[i] = '' end
        end
      else
        lines = require('codecompanion.interactions.chat.helpers').strip_context(lines)
      end
      -- Leading whitespace distinguishes Markdown code from approval commands.
      local content = table.concat(lines, '\n'):gsub('%s+$', '')
      return vim.trim(content) ~= '' and { content = content } or nil
    end
    if not parser_installed then
      local parser = require('codecompanion.interactions.chat.parser')
      local messages = parser.messages
      parser.messages = function(target, start)
        if readers[target] then return readers[target]() end
        return messages(target, start)
      end
      parser_installed = true
    end
  end
  local sections = body and { { row = body - 1, user = true } } or {}
  local rendering = false
  local history
  local function reset_history() history = nil end
  history_resets[chat] = reset_history
  local function colors()
    api.nvim_set_hl(0, 'AgentCockpitMe', { bg = '#383838', fg = '#d8d8d8' })
  end
  colors()
  api.nvim_create_autocmd('ColorScheme', { group = group, callback = colors })
  -- Capture the renderer's actual role boundaries, never Markdown in content.
  local set_header = chat.ui.set_header
  if set_header then
    function chat.ui:set_header(lines, role)
      if rendering then
        table.insert(sections, { row = #lines, user = role == self.roles.user })
      end
      return set_header(self, lines, role)
    end
  end
  if chat.builder then
    local write = chat.builder._write
    function chat.builder:_write(lines, opts, change)
      local result = { write(self, lines, opts, change) }
      if change.role_changed then
        table.insert(sections, { row = self.state.current_header_line,
          user = self.state.last_role == 'user' })
      end
      return unpack(result)
    end
  end

  local function highlight()
    api.nvim_buf_clear_namespace(buffer, ns, 0, -1)
    local count = api.nvim_buf_line_count(buffer)
    local highlighted = vim.deepcopy(sections)
    if live and body then table.insert(highlighted, { row = body - 1, user = true }) end
    for index, section in ipairs(highlighted) do
      local last = highlighted[index + 1] and highlighted[index + 1].row or count
      if section.user and section.row < count and last > section.row then
        api.nvim_buf_set_extmark(buffer, ns, section.row, 0, {
          end_row = math.min(last, count), hl_group = 'AgentCockpitMe',
          hl_eol = true, priority = 110,
        })
      end
    end
    if body and body > 0 and body <= count then
      api.nvim_buf_set_extmark(buffer, ns, body - 1, 0, {
        virt_text = { { ' ‹ input', 'Comment' } }, virt_text_pos = 'eol', priority = 120,
      })
    end
  end

  restore = function()
    if not pending or not api.nvim_buf_is_valid(buffer) then return end
    pending = false
    trusted = trusted + 1
    local modifiable = vim.bo[buffer].modifiable
    vim.bo[buffer].modifiable = true
    -- Keep a rejected edit and its repair in the same undo entry. After an
    -- undo/redo Vim forbids joining (E790), so that repair needs its own entry.
    local ok, err = pcall(api.nvim_buf_call, buffer, function() vim.cmd('undojoin') end)
    if not ok and not tostring(err):find('E790:', 1, true) then error(err) end
    api.nvim_buf_set_lines(buffer, 0, -1, false, snapshot)
    rule_rows = snapshot_rule_rows
    vim.bo[buffer].modifiable = modifiable
    trusted = trusted - 1
    highlight()
  end

  -- Reuse renderer role boundaries, including session/load history which ACP
  -- renders without adding it to chat.messages. Never parse Markdown headings.
  local function navigate(direction)
    restore()
    local cursor = api.nvim_win_get_cursor(0)
    local last = api.nvim_buf_line_count(buffer)
    if not body or cursor[1] <= body or
        (direction < 0 and cursor[1] ~= body + 1) or
        (direction > 0 and cursor[1] ~= last) then
      return false
    end
    if not history then
      if direction > 0 then return false end
      local items = {}
      for index, section in ipairs(sections) do
        if section.user and section.row < body - 1 then
          local following = sections[index + 1]
          local finish = math.min(following and following.row or body - 2, body - 2)
          local content = vim.trim(table.concat(api.nvim_buf_get_lines(buffer, section.row + 1, finish, false), '\n'))
          if content ~= '' then items[#items + 1] = vim.split(content, '\n', { plain = true }) end
        end
      end
      if #items == 0 then return false end
      history = { items = items, index = #items + 1,
        draft = api.nvim_buf_get_lines(buffer, body, -1, false),
        cursor = { cursor[1] - body, cursor[2] } }
    end
    history.index = math.max(1, math.min(#history.items + 1, history.index + direction))
    local original = history.index == #history.items + 1
    local lines = original and history.draft or history.items[history.index]
    api.nvim_buf_set_lines(buffer, body, -1, false, lines)
    local row = original and history.cursor[1] or (direction < 0 and 1 or #lines)
    api.nvim_win_set_cursor(0, { body + row, original and history.cursor[2] or #lines[row] })
    if original then reset_history() end
    return true
  end
  for key, direction in pairs({ Up = -1, Down = 1 }) do
    local fallback = api.nvim_replace_termcodes('<' .. key .. '>', true, false, true)
    vim.keymap.set('i', '<' .. key .. '>', function()
      if not navigate(direction) then api.nvim_feedkeys(fallback, 'ni', false) end
    end, { buffer = buffer, desc = direction < 0 and 'Older sent message at input start' or 'Newer sent message at input end' })
  end

  -- on_lines runs under textlock. Keep the last valid contents there, and
  -- restore at the next safe point; never use :undo (it may undo valid input).
  api.nvim_buf_attach(buffer, false, { on_lines = function(_, _, _, first, last, new_last)
    local remaining = {}
    for row in pairs(rule_rows) do
      if row < first then remaining[row] = true
      elseif row >= last then remaining[row + new_last - last] = true end
    end
    rule_rows = remaining
    if rendering_context then
      for i, line in ipairs(api.nvim_buf_get_lines(buffer, first, new_last, false)) do
        if line == chat.context.HEADER or line:match('^> %- <rules>.+</rules>$') then
          rule_rows[first + i - 1] = true
        end
      end
    end
    if trusted > 0 then return end
    local lines = api.nvim_buf_get_lines(buffer, 0, -1, false)
    local valid = body ~= nil and #lines >= body
    for row = 1, body or #snapshot do
      if lines[row] ~= snapshot[row] then valid = false; break end
    end
    if valid then
      if not vim.deep_equal(snapshot, lines) then
        chat._cockpit.input_revision = (chat._cockpit.input_revision or 0) + 1
      end
      snapshot = lines
      snapshot_rule_rows = rule_rows
      pending = false
      if #lines == body then
        -- Deleting the entire draft still needs one empty composition line.
        snapshot[#snapshot + 1] = ''
        pending = true
        vim.schedule(restore)
      else
        vim.schedule(function()
          if api.nvim_buf_is_valid(buffer) then highlight() end
        end)
      end
    else
      pending = true
      vim.schedule(restore)
    end
  end })
  api.nvim_create_autocmd({ 'TextChanged', 'TextChangedI', 'TextChangedP', 'InsertLeave' }, {
    group = group, buffer = buffer, callback = restore,
  })

  -- Avoid highlighting the whole conversation on each keystroke.
  local paused = false
  api.nvim_create_autocmd('InsertEnter', {
    group = group, buffer = buffer, callback = function()
      local highlighter = vim.treesitter.highlighter.active[buffer]
      if highlighter and highlighter.tree:lang() == 'markdown' then
        vim.treesitter.stop(buffer)
        paused = true
      end
    end,
  })
  api.nvim_create_autocmd('InsertLeave', {
    group = group, buffer = buffer, callback = function()
      if paused then
        paused = false
        vim.treesitter.start(buffer, 'markdown')
      end
    end,
  })

  -- Only these synchronous CodeCompanion mutation boundaries may replace
  -- history. Nesting is intentional: ready/clear/submit call render methods.
  local function wrap(object, name, input_boundary)
    local original = object[name]
    object[name] = function(self, ...)
      if trusted == 0 then restore() end
      local outer = trusted == 0
      local finishing = outer and live and name == 'ready_for_input'
      local input_window, input_cursor
      if outer and live and body and api.nvim_get_current_buf() == buffer then
        local cursor = api.nvim_win_get_cursor(0)
        if cursor[1] > body then
          input_window, input_cursor = api.nvim_get_current_win(), { cursor[1] - body, cursor[2] }
        end
      end
      trusted = trusted + 1
      local opts = ...
      if name == 'clear' or (name == 'submit' and not (opts and opts.auto_submit)) then reset_history() end
      if name == 'add_buf_message' and live then
        local message_opts = select(2, ...)
        if opts.role == 'llm' and message_opts and message_opts.type == chat.MESSAGE_TYPES.LLM_MESSAGE
            and type(opts.content) == 'string' then
          response[#response + 1] = opts.content
        end
      end
      -- The builder owns the transcript; remove the composition tail while it
      -- writes so streamed chunks never consume or overwrite the live draft.
      if outer and live then
        draft = api.nvim_buf_get_lines(buffer, body, -1, false)
        api.nvim_buf_set_lines(buffer, body - 2, -1, false, {})
        body = nil
        if name == 'ready_for_input' then live = false end
      end
      if name == 'render' then
        sections = {}; rendering = true
        -- render replaces the entire transcript. Keeping its old trees makes
        -- Tree-sitter copy them for edits to text that is about to be discarded.
        for _, parser in pairs(chat.parsers or {}) do parser:invalidate(true) end
        local highlighter = vim.treesitter.highlighter.active[buffer]
        if highlighter then highlighter.tree:invalidate(true) end
      end
      local result = { pcall(function(...)
        if name == 'ready_for_input' and submitted and not (opts and opts.auto_submit)
            and chat._last_role == 'user' then
          -- An empty/cancelled response has no assistant section. Upstream would
          -- reuse the sent user section; give the next draft its own heading.
          chat:add_buf_message({ role = 'user', content = '' }, { force_role = true })
          chat.header_line = chat.builder.state.current_header_line + 1
        end
        return original(self, ...)
      end, ...) }
      if name == 'render' then rendering = false end
      if input_boundary then
        if name == 'ready_for_input' and opts and opts.auto_submit then
          body = nil
        else
          body = chat.header_line
          submitted = false
        end
      elseif chat._last_role ~= 'user' then
        body = nil
      end
      if outer and api.nvim_buf_is_valid(buffer) then
        if live then
          chat.ui:unlock_buf()
          local count = api.nvim_buf_line_count(buffer)
          api.nvim_buf_set_lines(buffer, count, -1, false, { '', '## ' .. chat.ui.roles.user, unpack(draft) })
          body = count + 2
          chat.header_line = body
        elseif finishing and body then
          api.nvim_buf_set_lines(buffer, body, -1, false, draft)
          draft = { '' }
        end
        -- Removing and rebuilding the live tail clamps its cursor into history.
        if input_cursor and body and api.nvim_win_is_valid(input_window) then
          api.nvim_win_set_cursor(input_window, { body + input_cursor[1], input_cursor[2] })
        end
      end
      trusted = trusted - 1
      if trusted == 0 and api.nvim_buf_is_valid(buffer) then
        snapshot = api.nvim_buf_get_lines(buffer, 0, -1, false)
        snapshot_rule_rows = rule_rows
        highlight()
      end
      if not result[1] then error(result[2]) end
      return unpack(result, 2)
    end
  end
  wrap(chat.ui, 'render', true)
  wrap(chat, 'clear', true)
  wrap(chat, 'ready_for_input', true)
  wrap(chat, 'add_buf_message')
  wrap(chat, 'update_buf_line')
  wrap(chat, 'submit')
  chat:add_callback('on_submitted', function()
    response = {}
    submitted = true
    live = true
    draft = chat._cockpit.draft or { '' }
    chat._cockpit.draft = nil
    body = nil
    highlight()
  end)
  chat:add_callback('on_completed', function(_, result)
    if result.error or result.status == 'error' then return end
    restore()
    if not body or not api.nvim_buf_is_valid(buffer) then return end
    local input = api.nvim_buf_get_lines(buffer, body, -1, false)
    if vim.trim(table.concat(input, '\n')) ~= '' then return end
    local suggestion = require('agent_config_next_message').extract(table.concat(response))
    if suggestion then
      api.nvim_buf_set_lines(buffer, body, -1, false, vim.split(suggestion, '\n', { plain = true }))
    end
  end)
  api.nvim_create_autocmd('BufWipeout', {
    group = group, buffer = buffer, once = true,
    callback = function() api.nvim_del_augroup_by_id(group) end,
  })
  highlight()
end

return M
