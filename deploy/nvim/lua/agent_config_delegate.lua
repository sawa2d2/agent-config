-- Loaded on demand by the user's active Visual mapping. No startup hooks.
local M = {}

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
        notify('CLI failed: ' .. (result.stderr or '') .. (result.stdout or ''))
      elseif value.error then
        notify(value.error)
      else
        callback(value, result.code)
      end
    end)
  end)
  if not ok then notify(tostring(err)) end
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

local function preview(request, task)
  local lines = {
    'Send to cockpit — y sends; n / Esc / Enter cancels (default: no)',
    'Agent: ' .. task.agent .. '  Paired pane: ' .. task.pair.pane,
    'Path: ' .. task.path .. '  Routing: ' .. task.mode,
    'Session: ' .. (task.session ~= vim.NIL and task.session or '(current session)') .. '  Branch: ' .. (task.branch ~= vim.NIL and task.branch or '(agent chooses if delegating)'),
    'Source: ' .. task.source .. '  Lines: ' .. (task.start[1] + 1) .. '-' .. (task['end'][1] + 1),
    'Git authorization: ' .. task.git_authorization,
    'Confirm the right agent is ready for input; y pastes and presses Enter.', 'Full prompt:',
  }
  vim.list_extend(lines, vim.split(task.prompt, '\n', { plain = true }))
  local buffer = scratch(lines)
  local consumed = false
  local function answer(yes)
    if consumed then return end
    consumed = true
    if vim.api.nvim_buf_is_valid(buffer) then vim.api.nvim_buf_delete(buffer, { force = true }) end
    if not yes then notify('Cancelled'); return end
    notify('Sending to the paired agent. Do not resend.')
    run('send', { request = request, reviewed = task, confirmed = true }, function(result)
      local output = result.message .. '\n\n' .. result.stdout .. result.stderr
      scratch(vim.split(output, '\n', { plain = true }))
    end)
  end
  vim.keymap.set('n', 'y', function() answer(true) end, { buffer = buffer })
  for _, key in ipairs({ 'n', '<Esc>', '<CR>', 'q' }) do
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
  local valid_pair, pair = pcall(vim.json.decode, vim.env.AGENT_CONFIG_COCKPIT_PAIR or 'null')
  if not valid_pair then notify('Invalid cockpit pairing; reopen plan edit'); return end
  local request = {
    lines = lines, start = { a[2] - 1, start_col }, ['end'] = { b[2] - 1, end_col },
    kind = mode == 'V' and 'line' or 'character',
    source = vim.api.nvim_buf_get_name(0),
    pair = pair,
  }
  if request.source == '' then request.source = '[unsaved buffer]' end
  -- Leave Visual mode without touching registers, marks used for extraction, or text.
  vim.cmd('normal! ' .. string.char(27))
  local function resolve()
    run('prepare', { request = request }, function(task)
      if task.prompt ~= table.concat(selected, '\n') then
        notify('Selection could not be represented exactly; nothing was sent'); return
      end
      preview(request, task)
    end)
  end
  resolve()
end

return M
