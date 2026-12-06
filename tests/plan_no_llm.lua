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
-- RPC is served while the external CLI waits; do not block the editor event loop.
local function record(text)
  local result
  vim.system({vim.env.TASK_ROOT .. '/bin/plan', 'add', text}, {text=true}, function(r) result=r end)
  assert(vim.wait(5000, function() return result ~= nil end, 10))
  assert(result.code == 0, result.stdout .. result.stderr)
end
record('Clean accepted task')
assert(not vim.bo[notes].modified)
local initial = vim.fn.readfile(api.nvim_buf_get_name(notes))
assert(initial[#initial] == '- [ ] Clean accepted task')
api.nvim_buf_set_lines(notes, 0, -1, false, { 'Unsaved draft', '## Next', '- [ ] identity <!-- agent-task:' .. string.rep('a', 32) .. ' -->', '## Later' })
record('identity')
record('Accepted original wording')
record('Accepted original wording')
assert(vim.deep_equal(api.nvim_buf_get_lines(notes, 0, -1, false), {
 'Unsaved draft', '## Next', '- [ ] identity <!-- agent-task:' .. string.rep('a', 32) .. ' -->',
 '- [ ] Accepted original wording', '## Later' }))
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
print('PASS: no-model startup, shared watcher, editor recording and identity')
vim.cmd('qa!')
