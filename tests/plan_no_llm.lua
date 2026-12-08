local api = vim.api
package.path = vim.env.TASK_ROOT .. '/deploy/nvim/lua/?.lua;' .. package.path
-- Loading any model-facing module is a failure, including navigation.
package.preload.codecompanion = function() error('Unexpected model startup') end
local delegate = require('agent_config_delegate')
local notes, editor = api.nvim_get_current_buf(), api.nvim_get_current_win()
assert(vim.fn.maparg('iw', 'o', false, true).buffer == 1, 'Preserve plan text objects in notes-only mode')
assert(_G.plan_test_timers == 1, 'One shared action watcher')
assert(not package.loaded.agent_config_cockpit and not package.loaded.agent_config_input)
local actions
for _, win in ipairs(api.nvim_list_wins()) do
  local b = api.nvim_win_get_buf(win)
  if vim.b[b].agent_config_actions then
    actions = b
    local pos, note_pos = api.nvim_win_get_position(win), api.nvim_win_get_position(editor)
    assert(pos[2] == note_pos[2] and pos[1] > note_pos[1])
  end
end
assert(actions)
assert(type(require('agent_config_plan').add) == 'function')
local initial = vim.fn.readfile(api.nvim_buf_get_name(notes))
api.nvim_buf_set_lines(notes, 0, -1, false, { 'Unsaved draft', '## Tasks', '- [ ] keep' })
local before = api.nvim_buf_get_lines(notes, 0, -1, false)
local result
vim.system({vim.env.TASK_ROOT .. '/bin/plan', 'add', 'new task'}, {text=true}, function(value) result = value end)
assert(vim.wait(5000, function() return result ~= nil end), 'plan add did not finish')
assert(result.code == 0, result.stdout .. result.stderr)
local after = api.nvim_buf_get_lines(notes, 0, -1, false)
for i, line in ipairs(before) do assert(after[i] == line, 'Preserve unsaved edits') end
assert(after[#after - 1] == '# Uncategorized' and after[#after] == '- new task')
assert(vim.bo[notes].modified)
assert(vim.deep_equal(vim.fn.readfile(api.nvim_buf_get_name(notes)), initial), 'Do not save unrelated edits')
-- The actual Plan mappings must not enable models in explicit notes-only mode.
local getcharstr, reads = vim.fn.getcharstr, 0
vim.fn.getcharstr = function() reads = reads + 1; return 'n' end
for _, mapping in ipairs({ 'aD', 'ad' }) do
  api.nvim_win_set_cursor(editor, { 3, 0 })
  api.nvim_feedkeys(api.nvim_replace_termcodes('V<Space>' .. mapping .. '<Esc>', true, false, true), 'xt', false)
  assert(vim.deep_equal(api.nvim_buf_get_lines(notes, 0, -1, false), after))
end
vim.fn.getcharstr = getcharstr
assert(reads == 0, 'Disabled delegation must not ask for confirmation')
vim.cmd('tabnew')
api.nvim_win_set_buf(0, notes)
require('agent_config_actions').watch(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, api.nvim_get_current_win())
assert(_G.plan_test_timers == 1, 'Changing tabs cannot create another watcher')
assert(api.nvim_buf_is_valid(actions))
delegate.new()
delegate.focus_origin({workspace=vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE,adapter='codex',session='saved'})
assert(not package.loaded.codecompanion and not package.loaded.agent_config_cockpit)
print('PASS: no-model startup, shared watcher and editor-owned task addition')
vim.cmd('qa!')
