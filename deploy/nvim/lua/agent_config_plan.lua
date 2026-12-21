-- Keep plan completion in the owning editor while preserving unsaved work.
local M = {}

function M.select_brackets(first_row, first_col, last_row, last_col)
  if vim.fn.mode():match('[vV\022]') then
    vim.cmd('normal! ' .. vim.api.nvim_replace_termcodes('<Esc>', true, false, true))
  end
  -- Visual mode allows the newline immediately after an opening bracket.
  vim.cmd('normal! v')
  vim.api.nvim_win_set_cursor(0, { first_row, first_col + #'「' - 1 })
  vim.cmd('normal! o')
  vim.api.nvim_win_set_cursor(0, { last_row, last_col - 1 })
  if vim.o.selection ~= 'exclusive' then
    vim.cmd(last_col == 1 and 'normal! k$' or 'normal! h')
  end
end

function M.refresh(buffer)
  if not vim.bo[buffer].modified then
    local autoread = vim.bo[buffer].autoread
    vim.bo[buffer].autoread = true
    -- checktime reloads in place; edit would unload the Plan and stop its clock.
    local ok, err = pcall(vim.cmd, 'silent checktime ' .. buffer)
    vim.bo[buffer].autoread = autoread
    if not ok then vim.notify(tostring(err), vim.log.levels.ERROR); return end
  else
    vim.notify('Plan has unsaved edits; kept the draft without reloading disk', vim.log.levels.INFO)
  end
  require('agent_config_actions').refresh()
  require('agent_config_delegate').refresh()
  vim.cmd('redraw!')
end

function M.setup(buffer)
  if vim.env.AGENT_CONFIG_NO_LLM ~= '1' then
    vim.keymap.set('n', '<C-s>', function()
      local ok, err = pcall(M.improve, buffer, vim.fn.line('.'))
      if not ok then vim.notify(tostring(err), vim.log.levels.ERROR) end
    end, { buffer = buffer, desc = 'Improve the repository in this section' })
  end
  vim.keymap.set('n', '<Space>ar', function() M.refresh(buffer) end,
    { buffer = buffer, desc = 'Refresh Plan and select unused idle Planner tabs to close' })
  vim.keymap.set('x', '<Space>af', M.manual_visual,
    { buffer = buffer, desc = 'Confirm manual completion of one selected plan task' })
  vim.keymap.set('x', '<Space>ad', function()
    require('agent_config_delegate').visual(true)
  end, { buffer = buffer, desc = 'Clear Planner context and delegate selection' })
  vim.keymap.set('x', '<Space>aD', function()
    require('agent_config_delegate').visual(false, true)
  end, { buffer = buffer, desc = 'Delegate selection' })
  vim.keymap.set({ 'o', 'x' }, 'iw', function()
    local first = vim.fn.searchpairpos('「', '', '」', 'bnW')
    local last = vim.fn.searchpairpos('「', '', '」', 'nW')
    if first[1] == 0 or last[1] == 0 then return 'iw' end
    local cursor = vim.api.nvim_win_get_cursor(0)
    if (cursor[1] == first[1] and cursor[2] <= first[2] - 1)
        or (cursor[1] == last[1] and cursor[2] >= last[2] - 1) then return 'iw' end
    return string.format('<Cmd>lua require("agent_config_plan").select_brackets(%d,%d,%d,%d)<CR>',
      first[1], first[2], last[1], last[2])
  end, { buffer = buffer, expr = true, desc = 'Inner Japanese brackets or word' })
end

-- Match the selection protocol's top-level items and trailing task identities.
function M.has_assigned_tasks(buffer)
  local owned = {}
  local workspace = vim.uv.fs_realpath(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE or vim.fn.expand('~/cockpit-workspace'))
  if workspace then
    local ok, result = pcall(function()
      local response = vim.system({ 'codex-delegate', '--ocp', 'worker-tick' }, { text = true,
        stdin = vim.json.encode({ scan_only = true, workspace = workspace,
          directory = vim.fn.stdpath('state') .. '/agent-config/cockpit/origins' }),
      }):wait(10000)
      assert(response.code == 0, response.stderr)
      return vim.json.decode(response.stdout)
    end)
    if not ok then
      vim.notify('Worker ownership could not be read: ' .. tostring(result), vim.log.levels.ERROR)
      result = {}
    end
    for _, worker in ipairs(result) do
      if worker.state == 'blocked' then
        vim.notify('Worker ownership needs recovery: ' .. worker.reason, vim.log.levels.ERROR)
      end
      if worker.state == 'transferred' then for _, id in ipairs(worker.plans) do owned[id] = true end end
    end
  end
  local fence, width
  for _, line in ipairs(vim.api.nvim_buf_get_lines(buffer, 0, -1, false)) do
    local indent, marks, tail = line:match('^( *)(`+)(.*)$')
    if not indent then indent, marks, tail = line:match('^( *)(~+)(.*)$') end
    local fenced = indent and #indent <= 3 and #marks >= 3
    if fence then
      if fenced and marks:sub(1, 1) == fence and #marks >= width and tail:match('^%s*$') then
        fence = nil
      end
    elseif fenced then
      fence, width = marks:sub(1, 1), #marks
    elseif line:match('^%- ') and not line:match('^%- %[[xX]%] ') then
      local id = line:match(' <!%-%- agent%-task:([0-9a-f]+) %-%->$')
      if id and #id == 32 and not owned[id] then return true end
    end
  end
  return false
end

local function buffer(path, loaded_only)
  for _, b in ipairs(vim.api.nvim_list_bufs()) do
    if vim.api.nvim_buf_is_loaded(b) and vim.uv.fs_realpath(vim.api.nvim_buf_get_name(b)) == path then
      return b
    end
  end
  if loaded_only then error("Plan is not loaded in owning editor: " .. path) end
  local b = vim.fn.bufadd(path)
  vim.fn.bufload(b)
  return b
end

-- Apply every identity to one snapshot before changing the live buffer.
function M.marked(lines, tasks)
  local updated = vim.deepcopy(lines)
  for _, task in ipairs(tasks.id and { tasks } or tasks) do
    local i = task.start + 1
    local marker = ' <!-- agent-task:' .. task.id .. ' -->'
    local existing = updated[i]:match(' <!%-%- agent%-task:([0-9a-f]+) %-%->$')
    if existing and existing ~= task.id then
      error('Plan identity changed during submission; review the selection again')
    end
    if not existing then updated[i] = updated[i] .. marker end
  end
  return updated
end

function M.mark(request, tasks)
  local first = tasks.id and tasks or tasks[1]
  local b = buffer(first.source)
  local dirty = vim.bo[b].modified
  local lines = vim.api.nvim_buf_get_lines(b, 0, -1, false)
  if not vim.deep_equal(lines, request.editor_lines or request.lines) then
    error('Plan buffer changed during submission; review the selection again')
  end
  local updated = M.marked(lines, tasks)
  if not vim.deep_equal(lines, updated) then
    for i, line in ipairs(updated) do
      if line ~= lines[i] then vim.api.nvim_buf_set_lines(b, i - 1, i, false, { line }) end
    end
    if not dirty then
      vim.api.nvim_buf_call(b, function() vim.cmd('silent update') end)
    end
  end
end

local function content(b)
  local lines = vim.api.nvim_buf_get_lines(b, 0, -1, false)
  if #lines == 1 and lines[1] == '' then return '' end
  local newline = vim.bo[b].fileformat == 'dos' and '\r\n' or '\n'
  return table.concat(lines, newline) .. (vim.bo[b].endofline and newline or '')
end

local function replace(b, text)
  text = text:gsub('\r\n', '\n')
  local eol = text:sub(-1) == '\n'
  if eol then text = text:sub(1, -2) end
  local old = vim.api.nvim_buf_get_lines(b, 0, -1, false)
  local new = vim.split(text, '\n', { plain = true })
  local first, old_end, new_end = 0, #old, #new
  while first < old_end and first < new_end and old[first + 1] == new[first + 1] do
    first = first + 1
  end
  while old_end > first and new_end > first and old[old_end] == new[new_end] do
    old_end, new_end = old_end - 1, new_end - 1
  end
  local changed = {}
  for i = first + 1, new_end do changed[#changed + 1] = new[i] end
  vim.api.nvim_buf_set_lines(b, first, old_end, false, changed)
  vim.bo[b].endofline = eol
end

-- Keep conflicts blocked across retries until an explicit editor read/write
-- reconciles them. checktime itself acknowledges the new disk timestamp.
local conflicts = {}
local function check_disk(b)
  if conflicts[b] then error('Disk conflict for ' .. vim.api.nvim_buf_get_name(b)) end
  local event = vim.api.nvim_create_autocmd('FileChangedShell', {
    buffer = b,
    callback = function()
      vim.v.fcs_choice = ''
      conflicts[b] = true
      vim.api.nvim_create_autocmd({ 'BufReadPost', 'BufWritePost' }, {
        buffer = b, once = true, callback = function() conflicts[b] = nil end,
      })
    end,
  })
  local autoread = vim.bo[b].autoread
  vim.bo[b].autoread = false
  local ok, err = pcall(vim.cmd, 'silent checktime ' .. b)
  vim.bo[b].autoread = autoread
  vim.api.nvim_del_autocmd(event)
  if not ok then error(err) end
  if conflicts[b] then error('Disk conflict for ' .. vim.api.nvim_buf_get_name(b)) end
end

local function disk(path)
  local fd, err, code = vim.uv.fs_open(path, 'r', 0)
  if not fd then
    if code == 'ENOENT' then return { exists = false } end
    error(err)
  end
  local ok, result = pcall(function()
    local stat = assert(vim.uv.fs_fstat(fd))
    return { exists = true, content = assert(vim.uv.fs_read(fd, stat.size, 0)) }
  end)
  assert(vim.uv.fs_close(fd))
  if not ok then error(result) end
  return result
end

local function snapshot(task, plan, done)
  local root = (vim.env.XDG_STATE_HOME or (vim.env.HOME .. '/.local/state'))
    .. '/agent-config/plan-tasks/editor-snapshots'
  vim.fn.mkdir(root, 'p', 448)
  local directory = assert(vim.uv.fs_mkdtemp(root .. '/' .. task.id .. '-XXXXXX'))
  local path = directory .. '/before.json'
  local data = { plan = { path = task.source, disk = disk(task.source), buffer = content(plan) },
    done = { path = task.done, disk = disk(task.done), buffer = content(done) } }
  if vim.fn.writefile({ vim.json.encode(data) }, path, 's') ~= 0 then
    error('Cannot preserve editor completion snapshot: ' .. path)
  end
  return path
end

function M.read(encoded)
  local ok, result = pcall(function()
    local task = vim.json.decode(encoded)
    local b = buffer(task.source, true)
    return vim.json.encode({ content = content(b), modified = vim.bo[b].modified })
  end)
  return ok and result or ('error: ' .. tostring(result))
end

function M.add(encoded)
  local ok, result = pcall(function()
    local task = vim.json.decode(encoded)
    local b = buffer(task.source)
    check_disk(b)
    local original, dirty = content(b), vim.bo[b].modified
    local process = vim.system({ task.command or 'agent-task', 'add-text' }, {
      text = true, stdin = vim.json.encode({ plan = original, item = task.item, multiline = task.multiline }),
    }):wait()
    local changed = vim.json.decode(process.stdout)
    if process.code ~= 0 then error(changed.error or process.stderr) end
    check_disk(b)
    if content(b) ~= original then error('Plan buffer changed; retry add') end
    replace(b, changed.plan)
    if not dirty then
      vim.api.nvim_buf_call(b, function() vim.cmd('silent update') end)
    end
    return 'ok'
  end)
  return ok and result or ('error: ' .. tostring(result))
end

local web_queue = {}

local function task_command(action, data)
  local process = vim.system({ 'agent-task', action }, { text = true, stdin = vim.json.encode(data) }):wait()
  local result = vim.json.decode(process.stdout)
  assert(process.code == 0, result.error or process.stderr)
  return result
end

local function section_planner(delegate, b, row, restore_window)
  local window = vim.api.nvim_get_current_win()
  local target = delegate.route(b, row, row)
  if restore_window and vim.api.nvim_win_is_valid(window) then vim.api.nvim_set_current_win(window) end
  assert(target, 'Section Planner unavailable')
  assert(vim.wait(4000, function()
    local c = target.acp_connection
    return c and c:is_connected() and c.session_id ~= nil
  end, 50), 'Section Planner unavailable; retry when connected')
  return target
end

function M.improve_request(encoded)
  local ok, result = pcall(function()
    local request = vim.json.decode(encoded)
    assert(vim.env.AGENT_CONFIG_NO_LLM ~= '1', 'Open a model-enabled cockpit to improve')
    M.improve(buffer(request.source, true), request.row, request.path)
    return 'Queued improvement for ' .. request.path
  end)
  return ok and result or ('error: ' .. tostring(result))
end

function M.improve(b, row, expected_path)
  local position = { row - 1, 0 }
  local request = { lines = vim.api.nvim_buf_get_lines(b, 0, -1, false),
    start = position, ['end'] = position, kind = 'improve' }
  local task = task_command('prepare', { request = request })
  assert(not expected_path or task.path == expected_path, 'Plan target changed; retry improve')
  local delegate = require('agent_config_delegate')
  local target = section_planner(delegate, b, row)
  local delivery = task_command('send', { request = request, reviewed = task, confirmed = true })
  if delivery.continuations then return delegate.route_existing(target, delivery) end
  local context = require('agent_config_worker_notifications').context(target)
  delegate.enqueue(target, delivery.content .. context, target.acp_connection.session_id, task.prompt)
end

function M.web(encoded)
  local request = vim.json.decode(encoded)
  local id, saved
  local ok, result = pcall(function()
    local b = buffer(request.source, true)
    local sections = require('agent_config_sections').web(b)
    if request.op == 'sections' then return { sections = sections } end
    id = vim.fn.sha256(request.source .. request.id):sub(1, 32)
    local signature = vim.fn.sha256(vim.json.encode({ request.section, request.text }))
    local directory = vim.fn.stdpath('state') .. '/agent-config/web-requests'
    local receipt = directory .. '/' .. id
    local pending = web_queue[id]
    local record = vim.uv.fs_stat(receipt) and vim.fn.readfile(receipt) or {}
    assert(not record[1] or record[1] == signature, 'Request ID already used')
    saved = record[2] ~= nil
    local function persist(state)
      vim.fn.mkdir(directory, 'p', 448)
      assert(vim.fn.writefile({ signature, state }, receipt .. '.tmp', 's') == 0)
      assert(vim.uv.fs_rename(receipt .. '.tmp', receipt))
    end
    if record[2] == 'delivered' then
      return { id = id, processed = true, status = 'Planner processed the request; see the cockpit for worker status.' }
    elseif record[2] == 'sending' then
      if pending and pending.entry.state == 'Sending' then return { id = id, status = 'Planner working' } end
      error('Delivery uncertain; inspect the owning cockpit before another launch')
    end
    if pending then
      assert(pending.signature == signature, 'Request ID already used')
      if pending.entry.state == 'Queued' then return { id = id, status = 'Queued for Planner' } end
      -- A failure before the durable send claim is safe to retry.
      for i, entry in ipairs(pending.target._cockpit.queue) do
        if entry == pending.entry then table.remove(pending.target._cockpit.queue, i); break end
      end
      web_queue[id] = nil
      error((pending.entry.error or pending.entry.state) .. '; retry to submit the saved task')
    end
    check_disk(b)
    local section
    for _, candidate in ipairs(sections) do
      if candidate.key == request.section then section = candidate end
    end
    assert(section, 'Section changed; refresh sections')
    local parts = vim.split(request.text, '\n', { plain = true })
    local marker = ' <!-- agent-task:' .. id .. ' -->'
    local bullet = parts[1]:match('^%[[xX]%] ') and '- [ ] ' or '- '
    parts[1] = bullet .. parts[1] .. marker
    for i = 2, #parts do parts[i] = '    ' .. parts[i] end
    local row
    local lines = vim.api.nvim_buf_get_lines(b, 0, -1, false)
    for i, line in ipairs(lines) do
      if vim.endswith(line, marker) then
        assert(not row and vim.deep_equal(vim.list_slice(lines, i, i + #parts - 1), parts),
          'Task marker or text changed; inspect the plan')
        row = i
      end
    end
    assert(not vim.bo[b].modified, 'Save or reconcile the plan draft in the owning editor and retry')
    if not row then
      assert(not record[2], 'Saved task marker is missing; inspect the plan')
      row = section.row + 1
      vim.api.nvim_buf_set_lines(b, section.row, section.row, false, parts)
      vim.api.nvim_buf_call(b, function() vim.cmd('silent update') end)
      assert(not vim.bo[b].modified, 'Editor could not save the task; inspect the plan draft')
    end
    saved = true
    local _, owner = require('agent_config_sections').web(b, row)
    assert(owner == section.key, 'Task section changed')
    if not record[2] then persist('saved') end
    assert(vim.env.AGENT_CONFIG_NO_LLM ~= '1', 'Open a model-enabled cockpit to delegate')
    local delegate = require('agent_config_delegate')
    local target = section_planner(delegate, b, row, true)
    local connection = target.acp_connection
    local selection = { lines = vim.api.nvim_buf_get_lines(b, 0, -1, false),
      start = { row - 1, 0 }, ['end'] = { row + #parts - 2, 0 }, kind = 'line',
      source = request.source, server = vim.v.servername }
    check_disk(b)
    assert(not vim.bo[b].modified and vim.deep_equal(vim.list_slice(selection.lines, row, row + #parts - 1), parts),
      'Plan changed during connection; retry')
    local _, current_section = require('agent_config_sections').web(b, row)
    assert(current_section == request.section, 'Task section changed')
    local task = task_command('prepare', { request = selection })
    assert(task.completion.id == id, 'Saved task identity changed')
    local delivery = task_command('send', { request = selection, reviewed = task, confirmed = true })
    assert(not delivery.continuations, 'Target already has an owner; review in the cockpit')
    local context = require('agent_config_worker_notifications').context(target)
    local prompt = delivery.content .. context .. '\nOwner request via Plan Web: delegate this saved task (' ..
      id .. ') now using its section routing and permissions. Request text:\n' .. request.text
    local entry = delegate.enqueue(target, prompt, connection.session_id)
    entry.plan_targets, entry.selected_request = delivery.plan_targets, true
    entry.claim = function() persist('sending') end
    entry.complete = function(outcome)
      assert(outcome.status == 'success', 'Planner did not confirm completion')
      persist('delivered')
      web_queue[id] = nil
    end
    web_queue[id] = { entry = entry, target = target, signature = signature }
    return { id = id, status = 'Queued for Planner' }
  end)
  return vim.json.encode(ok and result or { id = id, code = 'unavailable',
    error = (saved and ('Saved task ' .. id .. '. ') or '') .. tostring(result) })
end

function M.progress(encoded)
  local ok, result = pcall(function()
    local task = vim.json.decode(encoded)
    local b = buffer(task.source)
    check_disk(b)
    local original, dirty = content(b), vim.bo[b].modified
    local process = vim.system({ 'agent-task', 'project' }, {
      text = true, stdin = vim.json.encode({ id = task.id, plan = original }),
    }):wait()
    local changed = vim.json.decode(process.stdout)
    if process.code ~= 0 then error(changed.error or process.stderr) end
    check_disk(b)
    if content(b) ~= original then error('Plan buffer changed; retry progress projection') end
    if changed.plan ~= original then replace(b, changed.plan) end
    if not dirty then
      vim.api.nvim_buf_call(b, function() vim.cmd('silent update') end)
    end
    return 'ok'
  end)
  return ok and result or ('error: ' .. tostring(result))
end

-- A distinct entry point fails closed with older loaded editor modules.
function M.close_research(encoded)
  local task = vim.json.decode(encoded)
  task.research_close = true
  return M.complete(vim.json.encode(task))
end

function M.manual_archive(encoded)
  local task = vim.json.decode(encoded)
  task.manual_close = true
  return M.complete(vim.json.encode(task))
end

function M.manual_visual()
  local ok, err = pcall(function()
    local mode = vim.fn.mode()
    if mode ~= 'v' and mode ~= 'V' then error('Select one task in character or line Visual mode') end
    local first, last = vim.fn.getpos('v'), vim.fn.getpos('.')
    if first[4] ~= 0 or last[4] ~= 0 then error('Virtual-column selection is unsupported') end
    local options = { type = mode, exclusive = vim.o.selection == 'exclusive', eol = true }
    local positions = vim.fn.getregionpos(first, last, options)
    local selected = vim.fn.getregion(first, last, options)
    local b = vim.api.nvim_get_current_buf()
    local lines = vim.api.nvim_buf_get_lines(b, 0, -1, false)
    local a, z = positions[1][1], positions[#positions][2]
    local col = math.min(a[3] - 1, #lines[a[2]])
    local request = { lines = lines, start = { a[2] - 1, col },
      ['end'] = { z[2] - 1, (#positions == 1 and col or 0) + #selected[#selected] },
      kind = mode == 'V' and 'line' or 'character', source = vim.api.nvim_buf_get_name(b),
      server = vim.v.servername ~= '' and vim.v.servername or vim.fn.serverstart() }
    vim.cmd('normal! ' .. string.char(27))
    local process = vim.system({ 'agent-task', 'manual-prepare' }, {
      text = true, stdin = vim.json.encode(request),
    }):wait()
    local task = vim.json.decode(process.stdout)
    if process.code ~= 0 then error(task.error or process.stderr) end
    local done = buffer(task.done)
    if vim.bo[b].modified or vim.bo[done].modified then error('Manual completion pending: plan/done have unsaved edits; explicitly save and retry') end
    check_disk(b)
    check_disk(done)
    local choice = vim.fn.confirm('Choose the outcome for this task and its children:\n' .. lines[task.start + 1],
      '&Success\n&Ended unresolved\n&Cancel', 3)
    if choice ~= 1 and choice ~= 2 then return end
    local outcome = choice == 1 and 'success' or 'ended_unresolved'
    M.mark(request, task)
    vim.system({ 'agent-task', 'manual-complete' }, {
      text = true, stdin = vim.json.encode({ task = task, confirmed = true, outcome = outcome }),
    }, function(result)
      vim.schedule(function()
        vim.notify(result.code == 0 and 'Manual completion finished' or
          ('Manual completion pending: ' .. result.stdout .. result.stderr),
          result.code == 0 and vim.log.levels.INFO or vim.log.levels.ERROR)
      end)
    end)
  end)
  if not ok then vim.notify(tostring(err), vim.log.levels.ERROR) end
end

function M.complete(encoded)
  local saved
  local ok, result = pcall(function()
    local task = vim.json.decode(encoded)
    if task.source == task.done then error('plan and done must be different files') end
    local plan, done = buffer(task.source), buffer(task.done)
    if task.research_close and (vim.bo[plan].modified or vim.bo[done].modified) then
      error('Research close pending: plan/done have unsaved edits; explicitly save them and retry close-research')
    end
    if task.manual_close and (vim.bo[plan].modified or vim.bo[done].modified) then
      error('Manual completion pending: plan/done have unsaved edits; explicitly save and retry')
    end
    local original_plan, original_done = content(plan), content(done)
    local process = vim.system({ 'agent-task', 'archive' }, {
      text = true, stdin = vim.json.encode({ id = task.id, plan = original_plan, done = original_done, outcome = task.manual_close and task.outcome or nil }),
    }):wait()
    local changed = vim.json.decode(process.stdout)
    if process.code ~= 0 then error(changed.error or process.stderr) end
    saved = snapshot(task, plan, done)
    check_disk(done)
    check_disk(plan)
    if content(plan) ~= original_plan or content(done) ~= original_done then
      error('Plan/done buffers changed during completion; retry with current content')
    end
    -- Done first: both live buffers and disk remain retry-safe after a failed
    -- plan write. Save unrelated edits too, with their original snapshots kept.
    for _, entry in ipairs({ { done, changed.done }, { plan, changed.plan } }) do
      local b, text = entry[1], entry[2]
      if text ~= content(b) then replace(b, text) end
      if vim.bo[b].modified then
        check_disk(b)
        vim.fn.mkdir(vim.fn.fnamemodify(vim.api.nvim_buf_get_name(b), ':h'), 'p')
        vim.api.nvim_buf_call(b, function() vim.cmd('silent update') end)
        if vim.bo[b].modified then error('Editor write did not persist ' .. vim.api.nvim_buf_get_name(b)) end
      end
    end
    return 'ok'
  end)
  if ok then return result end
  return 'error: ' .. tostring(result) .. (saved and ('; recovery snapshot: ' .. saved) or '')
end

return M
