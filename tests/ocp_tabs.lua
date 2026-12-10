local M = {}
local api = vim.api
local plan, redundant
local kept = {}
local unsaved = {}
local tab_colors = {
  TabLine = { fg = 0x222222, bg = 0xaaaaaa },
  TabLineSel = { fg = 0xf4f4f4, bg = 0x393939, bold = true },
  TabLineFill = { fg = 0x393939, bg = 0xb1a5e5 },
}

local function check_tabline(targets)
  local rendered = api.nvim_eval_statusline(vim.o.tabline, {
    use_tabline = true, highlights = true, maxwidth = 200,
  })
  local separators, labels = 0, 0
  for index, span in ipairs(rendered.highlights) do
    local next_span = rendered.highlights[index + 1]
    local text = rendered.str:sub(span.start + 1, next_span and next_span.start or #rendered.str)
    if span.group == 'TabLineFill' and next_span then
      separators = separators + 1
      assert(text == ' ' and vim.fn.strdisplaywidth(text) == 1,
        'Adjacent cockpit tabs need exactly one rendered fill cell')
      assert(api.nvim_get_hl(0, { name = span.group, link = false }).bg == 0xb1a5e5)
    elseif span.group == 'TabLineSel' or span.group == 'AgentCockpitTab' or span.group == 'TabLine' then
      labels = labels + 1
      local target = targets[labels]
      local selected = target._cockpit.tab == api.nvim_get_current_tabpage()
      assert(span.group == (selected and 'TabLineSel' or 'AgentCockpitTab'),
        'Inactive cockpit tabs must use their own lighter background')
      local name = target._cockpit.label or target.title or ('Chat ' .. target._cockpit.number)
      local spinner = target._cockpit.spinner
      assert(text == ' ' .. name .. (spinner and (' ' .. spinner) or '') .. ' ',
        'Render only the title and optional active spinner: ' .. text)
      local colors = api.nvim_get_hl(0, { name = span.group, link = false })
      assert(colors.bg == (selected and 0x393939 or 0xbcbcbc))
      assert(colors.fg == (selected and 0xf4f4f4 or tab_colors.TabLine.fg))
    end
  end
  assert(labels == #targets and separators == #targets - 1,
    'Render one fill separator per adjacent pair, with none around a single tab')
  for name, expected in pairs(tab_colors) do
    assert(vim.deep_equal(api.nvim_get_hl(0, { name = name, link = false }), expected),
      'Cockpit styling must preserve theme group ' .. name)
  end
end

function M.setup()
  for name, colors in pairs(tab_colors) do
    api.nvim_set_hl(0, name, colors)
    tab_colors[name] = api.nvim_get_hl(0, { name = name, link = false })
  end
  -- Match dotfiles' recursive normal-mode tab mappings.
  vim.cmd('nmap <S-H> gT')
  vim.cmd('nmap <S-L> gt')
  plan = api.nvim_get_current_buf()
  if vim.env.ACP_SCENARIO == 'tab-plan-view' then
    api.nvim_buf_set_lines(plan, 0, -1, false, { '# Keep unsaved plan edits' })
    redundant = api.nvim_get_current_tabpage()
    -- Session restoration can leave the same plan in a standalone native tab.
    vim.cmd('tab split')
  elseif vim.env.ACP_SCENARIO == 'tab-preserve-views' then
    local layout = api.nvim_get_current_tabpage()
    vim.cmd('vnew')
    api.nvim_buf_set_lines(0, 0, -1, false, { 'Keep unsaved notes' })
    unsaved[api.nvim_get_current_buf()] = 'Keep unsaved notes'
    kept[layout] = api.nvim_tabpage_list_wins(layout)
    vim.cmd('tabnew ' .. vim.fn.fnameescape(vim.env.TASK_BASE .. '/other-plan.md'))
    api.nvim_buf_set_lines(0, 0, -1, false, { 'Keep another plan' })
    unsaved[api.nvim_get_current_buf()] = 'Keep another plan'
    kept[api.nvim_get_current_tabpage()] = api.nvim_tabpage_list_wins(0)
    vim.cmd('tabnew')
    api.nvim_win_set_buf(0, plan)
  end
end

function M.check(module, first, keys, wait_for)
  if vim.env.ACP_SCENARIO == 'tab-refresh-cleanup' then
    assert(type(module.refresh) == 'function', 'Plan refresh must offer explicit retired Planner cleanup')
    local handoff = require('agent_config_handoff')
    local statuses = {}
    local original = handoff.call
    handoff.call = function(request)
      if request.op == 'cleanup-status' then return { eligible = statuses[request.origin] == true } end
      return original(request)
    end
    local function retired()
      local target = module.new()
      wait_for(function() return target.acp_connection:is_connected() end)
      require('agent_config_input').clear(target)
      statuses[require('agent_config_worker_notifications').origin(target)] = true
      return target
    end
    local eligible = retired()
    local log_refreshes = 0
    local refresh_logs = eligible._cockpit.refresh_logs
    eligible._cockpit.refresh_logs = function() log_refreshes = log_refreshes + 1; if refresh_logs then refresh_logs() end end
    local draft = retired()
    draft.ui:unlock_buf()
    api.nvim_buf_set_lines(draft.bufnr, draft.header_line, -1, false, { 'Unsent composer draft' })
    local queued = retired()
    queued._cockpit.queue = { { state = 'Failed', prompt = 'Keep pending work' } }
    local live = retired()
    live.current_request = { protected = true }
    local pending = retired()
    pending.acp_connection._active_prompt = true
    local denied = retired()
    statuses[require('agent_config_worker_notifications').origin(denied)] = false
    api.nvim_set_current_win(first._cockpit.editor)
    api.nvim_buf_set_lines(plan, 0, -1, false, { '# Unsaved Plan draft' })
    local continuation = require('agent_config_continuation')
    local clock = continuation.plan_watch(plan, '')
    assert(clock.callbacks[first] and clock.callbacks[eligible])
    api.nvim_set_current_win(eligible._cockpit.editor)
    local before = #api.nvim_list_tabpages()
    local select, selection = vim.ui.select
    vim.ui.select = function(items, _, callback) selection = { items = items, callback = callback } end
    keys('<Space>ar')
    assert(log_refreshes == 1, 'Refresh must update Planner worker logs')
    assert(#api.nvim_list_tabpages() == before, 'Refresh must not close tabs without explicit selection')
    assert(selection and #selection.items == 1 and selection.items[1] == eligible,
      'Only retired idle tabs without drafts, requests or pending work may be offered')
    selection.callback(nil)
    api.nvim_set_current_win(first._cockpit.editor)
    assert(api.nvim_tabpage_is_valid(eligible._cockpit.tab), 'Cancellation retains eligible tab')
    module.refresh()
    statuses[require('agent_config_worker_notifications').origin(eligible)] = false
    selection.callback(eligible)
    assert(api.nvim_tabpage_is_valid(eligible._cockpit.tab), 'Recheck authoritative state after selection')
    statuses[require('agent_config_worker_notifications').origin(eligible)] = true
    module.refresh()
    eligible._cockpit.draft = { 'Draft arrived during selection' }
    selection.callback(eligible)
    assert(api.nvim_tabpage_is_valid(eligible._cockpit.tab), 'Recheck input after selection')
    eligible._cockpit.draft = nil
    module.refresh()
    selection.callback(eligible)
    assert(vim.wait(1000, function() return not api.nvim_tabpage_is_valid(eligible._cockpit.tab) end, 10),
      'Explicit selection must close the eligible tab without quitting the editor')
    assert(#api.nvim_list_tabpages() == before - 1)
    assert(api.nvim_get_current_tabpage() == first._cockpit.tab, 'Preserve current Planner')
    assert(vim.bo[plan].modified and api.nvim_buf_get_lines(plan, 0, -1, false)[1] == '# Unsaved Plan draft')
    assert(continuation.plan_watch(plan, '') == clock and clock.callbacks[first]
      and not clock.callbacks[eligible], 'Keep Plan watcher and other callbacks; retire only the closed chat callback')
    assert(require('agent_config_input').message(draft).content == 'Unsent composer draft')
    for _, target in ipairs({ first, draft, queued, live, pending, denied }) do
      assert(api.nvim_tabpage_is_valid(target._cockpit.tab), 'Preserve protected Planner tabs')
    end
    live.current_request, pending.acp_connection._active_prompt = nil, nil
    queued._cockpit.queue = {}
    -- Exercise the authoritative backend for unused anonymous and deleted routes.
    handoff.call = original
    api.nvim_set_current_win(first._cockpit.editor)
    local lines = { '# Unsaved Plan draft', '## Removed <!-- ocp:removed -->', 'Work' }
    api.nvim_buf_set_lines(plan, 0, -1, false, lines)
    local removed = module.route(plan, 3, 3)
    wait_for(function() return removed.acp_connection:is_connected() end)
    require('agent_config_input').clear(removed)
    selection = nil
    keys('<Space>ar')
    for _, item in ipairs(selection and selection.items or {}) do
      assert(item ~= removed, 'Keep a live Plan route')
    end
    api.nvim_buf_set_lines(plan, 0, -1, false, { '# Unsaved Plan draft' })
    keys('<Space>ar')
    assert(selection and vim.tbl_contains(selection.items, removed), 'Offer unused deleted section without handoff')
    -- Restoring the heading while the picker is open restores its live route.
    api.nvim_buf_set_lines(plan, 0, -1, false, lines)
    selection.callback(removed)
    assert(api.nvim_tabpage_is_valid(removed._cockpit.tab), 'Recheck restored live route')
    api.nvim_buf_set_lines(plan, 0, -1, false, { '# Unsaved Plan draft' })
    keys('<Space>ar')
    selection.callback(removed)
    assert(not api.nvim_tabpage_is_valid(removed._cockpit.tab), 'Close only selected deleted route')
    api.nvim_set_current_win(first._cockpit.editor)
    keys('<Space>ar')
    assert(selection and vim.tbl_contains(selection.items, denied), 'Offer unused anonymous Planner without handoff')
    selection.callback(nil)
    vim.ui.select = select
    handoff.call = original
    return
  end
  if next(kept) then
    assert(#api.nvim_list_tabpages() == 3, 'Keep unrelated tabs and plan tabs with other windows')
    for tab, windows in pairs(kept) do
      assert(vim.deep_equal(api.nvim_tabpage_list_wins(tab), windows))
    end
    for buffer, text in pairs(unsaved) do
      assert(vim.bo[buffer].modified, 'Keep unrelated unsaved buffers')
      assert(api.nvim_buf_get_lines(buffer, 0, -1, false)[1] == text)
    end
    assert(vim.fn.maparg('H', 'n') == 'gT' and vim.fn.maparg('L', 'n') == 'gt',
      'Keep the plan editor mappings')
    assert(vim.fn.maparg('L', 'n', false, true).noremap == 0, 'Keep global mapping recursion unchanged')
    return
  end
  if redundant then
    assert(not api.nvim_tabpage_is_valid(redundant), 'Remove the redundant standalone plan tab')
    assert(vim.bo[plan].modified, 'Keep unsaved plan edits')
    assert(api.nvim_buf_get_lines(plan, 0, -1, false)[1] == '# Keep unsaved plan edits')
  end
  check_tabline({ first })
  local targets = { first, module.new(), module.new() }
  for _, target in ipairs(targets) do
    wait_for(function() return target.acp_connection:is_connected() end)
  end
  assert(#api.nvim_list_tabpages() == #targets, 'Every tab in the full cycle must be visible in the cockpit tabline')
  for _, tab in ipairs(api.nvim_list_tabpages()) do
    assert(module.tabline():find('%' .. api.nvim_tabpage_get_number(tab) .. 'T', 1, true),
      'Every native tab must have a cockpit tabline entry')
  end
  check_tabline(targets)
  local function event(target, name)
    api.nvim_exec_autocmds('User', { pattern = name, data = { bufnr = target.bufnr } })
  end
  local function state(target, expected)
    local number = api.nvim_tabpage_get_number(target._cockpit.tab)
    local label = assert(module.tabline():match('%%' .. number .. 'T(.-)%%T'))
    assert(label:find('%%#AgentCockpit' .. expected .. '#'), label)
  end
  event(first, 'CodeCompanionRequestStreaming')
  state(first, 'Working')
  event(first, 'CodeCompanionToolApprovalRequested')
  state(first, 'Waiting')
  assert(not module.tabline():match('%%' .. api.nvim_tabpage_get_number(targets[2]._cockpit.tab) .. 'T%%#AgentCockpitWaiting#'))
  event(first, 'CodeCompanionToolApprovalFinished')
  state(first, 'Attention')
  assert(first._cockpit.session_state == 'Working', 'Resumed work retains its actual state')
  assert(not targets[2]._cockpit.session_attention, 'Attention is isolated to the originating tab')
  event(first, 'CodeCompanionChatStopped')
  state(first, 'Done')
  event(first, 'CodeCompanionRequestStreaming')
  state(first, 'Attention')
  event(first, 'CodeCompanionChatCleared')
  assert(first._cockpit.session_state == nil, 'Clearing the conversation removes the previous state')
  check_tabline(targets)
  -- Queue, recovery and continuation diagnostics belong in :CockpitQueue.
  local state = first._cockpit
  local queue, recovered, continuation, spinner = state.queue, state.recovered_workers, state.continuation, state.spinner
  state.queue = { { state = 'Failed', error = 'Retained failure', prompt = 'Pending request' } }
  state.recovered_workers = 4
  state.continuation = { state = 'blocked' }
  state.spinner = nil
  check_tabline(targets)
  state.spinner = '|'
  check_tabline(targets)
  state.queue, state.recovered_workers, state.continuation, state.spinner = queue, recovered, continuation, spinner
  assert(module.tabline():find('%@v:lua.AgentCockpitNew@ + %X', 1, true), 'Keep new-tab control')
  -- Theme reloads must retain the cockpit background and adopt the theme foreground.
  tab_colors.TabLine.fg = 0x202020
  api.nvim_set_hl(0, 'TabLine', tab_colors.TabLine)
  api.nvim_set_hl(0, 'AgentCockpitTab', { bg = 0xaaaaaa })
  vim.cmd('doautocmd ColorScheme')
  check_tabline(targets)
  api.nvim_set_current_win(first.ui.winnr)
  -- Recursive L -> gt otherwise consumes x as CodeCompanion's gtx mapping.
  keys('Lx')
  assert(api.nvim_get_current_tabpage() == targets[2]._cockpit.tab,
    'L from OCP must navigate without waiting for a CodeCompanion mapping suffix')
  for _, key in ipairs({ 'L', 'H' }) do
    api.nvim_set_current_win(first.ui.winnr)
    local index = 1
    for _ = 1, #targets do
      index = (index - 1 + (key == 'L' and 1 or -1)) % #targets + 1
      keys(key)
      assert(api.nvim_get_current_tabpage() == targets[index]._cockpit.tab,
        key .. ' from OCP must navigate native tabs')
      check_tabline(targets)
      local target = targets[index]
      assert(api.nvim_win_get_buf(target._cockpit.editor) == plan)
      assert(api.nvim_win_get_position(target.ui.winnr)[2] < api.nvim_win_get_position(target._cockpit.editor)[2])
      api.nvim_set_current_win(target.ui.winnr)
    end
  end
end

return M
