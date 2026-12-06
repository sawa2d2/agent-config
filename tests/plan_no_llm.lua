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
assert(require('agent_config_plan').add == nil, 'No task-add RPC')
local initial = vim.fn.readfile(api.nvim_buf_get_name(notes))
api.nvim_buf_set_lines(notes, 0, -1, false, { 'Unsaved draft', '## Tasks', '- [ ] keep' })
local before = api.nvim_buf_get_lines(notes, 0, -1, false)
local result = vim.system({vim.env.TASK_ROOT .. '/bin/plan', 'add', '--section', 'Tasks', 'new task'}, {text=true}):wait()
assert(result.code == 2 and result.stderr:find("invalid choice: 'add'", 1, true), result.stdout .. result.stderr)
assert(vim.deep_equal(api.nvim_buf_get_lines(notes, 0, -1, false), before))
assert(vim.bo[notes].modified)
assert(vim.deep_equal(vim.fn.readfile(api.nvim_buf_get_name(notes)), initial), 'Do not save unrelated edits')
vim.cmd('tabnew')
api.nvim_win_set_buf(0, notes)
require('agent_config_actions').watch(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE, api.nvim_get_current_win())
assert(_G.plan_test_timers == 1, 'Changing tabs cannot create another watcher')
assert(api.nvim_buf_is_valid(actions))
delegate.new()
delegate.focus_origin({workspace=vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE,adapter='codex',session='saved'})
assert(not package.loaded.codecompanion and not package.loaded.agent_config_cockpit)
print('PASS: no-model startup, shared watcher and unavailable task addition')
vim.cmd('qa!')
