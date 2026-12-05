-- Keep plan completion in the owning editor while preserving unsaved work.
local M = {}

local function buffer(path)
  for _, b in ipairs(vim.api.nvim_list_bufs()) do
    if vim.api.nvim_buf_is_loaded(b) and vim.uv.fs_realpath(vim.api.nvim_buf_get_name(b)) == path then
      return b
    end
  end
  local b = vim.fn.bufadd(path)
  vim.fn.bufload(b)
  return b
end

function M.mark(request, task)
  local b = buffer(task.source)
  local dirty = vim.bo[b].modified
  local lines = vim.api.nvim_buf_get_lines(b, 0, -1, false)
  if not vim.deep_equal(lines, request.editor_lines or request.lines) then
    error('Plan buffer changed during submission; review the selection again')
  end
  local i = task.start + 1
  local marker = ' <!-- agent-task:' .. task.id .. ' -->'
  if not lines[i]:find(marker, 1, true) then
    vim.api.nvim_buf_set_lines(b, i - 1, i, false, { lines[i] .. marker })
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

function M.complete(encoded)
  local ok, result = pcall(function()
    local task = vim.json.decode(encoded)
    if task.source == task.done then error('plan and done must be different files') end
    local plan, done = buffer(task.source), buffer(task.done)
    local plan_dirty, done_dirty = vim.bo[plan].modified, vim.bo[done].modified
    local original_plan, original_done = content(plan), content(done)
    local process = vim.system({ 'agent-task', 'archive' }, {
      text = true, stdin = vim.json.encode({ id = task.id, plan = original_plan, done = original_done }),
    }):wait()
    local changed = vim.json.decode(process.stdout)
    if process.code ~= 0 then error(changed.error or process.stderr) end
    -- Done first, matching the CLI's retry-safe ordering. Never save unrelated
    -- unsaved buffer edits; the user retains control of those writes.
    if changed.done ~= original_done then replace(done, changed.done) end
    if not done_dirty and vim.bo[done].modified then
      vim.fn.mkdir(vim.fn.fnamemodify(task.done, ':h'), 'p')
      vim.api.nvim_buf_call(done, function() vim.cmd('silent update') end)
    end
    if changed.plan ~= original_plan then replace(plan, changed.plan) end
    if not plan_dirty and vim.bo[plan].modified then
      vim.api.nvim_buf_call(plan, function() vim.cmd('silent update') end)
    end
    if vim.bo[plan].modified or vim.bo[done].modified then
      vim.notify('Plan task completed in buffers; save plan/done to persist existing unsaved edits.')
      return 'pending'
    end
    return 'ok'
  end)
  return ok and result or ('error: ' .. tostring(result))
end

return M
