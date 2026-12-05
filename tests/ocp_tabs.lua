local M = {}
local api = vim.api
local plan, redundant
local kept = {}
local unsaved = {}

function M.setup()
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
  local targets = { first, module.new(), module.new() }
  for _, target in ipairs(targets) do
    wait_for(function() return target.acp_connection:is_connected() end)
  end
  assert(#api.nvim_list_tabpages() == #targets, 'Every tab in the full cycle must be visible in the cockpit tabline')
  for _, tab in ipairs(api.nvim_list_tabpages()) do
    assert(module.tabline():find('%' .. api.nvim_tabpage_get_number(tab) .. 'T', 1, true),
      'Every native tab must have a cockpit tabline entry')
  end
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
      local target = targets[index]
      assert(api.nvim_win_get_buf(target._cockpit.editor) == plan)
      assert(api.nvim_win_get_position(target.ui.winnr)[2] < api.nvim_win_get_position(target._cockpit.editor)[2])
      api.nvim_set_current_win(target.ui.winnr)
    end
  end
end

return M
