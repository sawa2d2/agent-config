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
      assert(text == ' ' .. name .. (spinner and (' [' .. spinner .. ']') or '') .. ' ',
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
