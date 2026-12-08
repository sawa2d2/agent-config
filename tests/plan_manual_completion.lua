-- Actual Visual mapping, real CLI/editor archive, isolated files/state only.
-- A headless process without a UI automatically accepts confirm()'s default.
if not vim.g.manual_completion_test_ui then
  local child = vim.fn.jobstart({ 'nvim', '--embed', '-u', 'NONE', '-i', 'NONE' }, { rpc = true })
  vim.rpcrequest(child, 'nvim_ui_attach', 80, 24, {})
  local ok, err = pcall(vim.rpcrequest, child, 'nvim_exec_lua',
    'vim.g.manual_completion_test_ui = true; dofile(...)',
    { vim.env.PLAN_TEST_ROOT .. '/tests/plan_manual_completion.lua' })
  vim.fn.jobstop(child)
  assert(ok, err)
end
vim.opt.runtimepath:prepend(vim.env.PLAN_TEST_ROOT .. '/deploy/nvim')
local root = vim.env.PLAN_TEST_DIRECTORY
local plan, done = root .. '/plan.md', root .. '/done.md'
local original = { '# Tasks', '- first', '  details', '  - child', '- neighbor' }
local notices, confirmations, accept = {}, 0, true
local real_confirm = vim.fn.confirm
vim.notify = function(message) notices[#notices + 1] = message end
local function stub_confirm(message, choices, default)
  confirmations = confirmations + 1
  assert(message:find('first', 1, true), message)
  assert(choices == '&Yes\n&No', 'Confirmation must offer Yes/No')
  assert(default == 1, 'Default must complete')
  return accept and 1 or 2
end
local function keys(value)
  vim.api.nvim_feedkeys(vim.api.nvim_replace_termcodes(value, true, false, true), 'xt', false)
end
local function reset()
  vim.fn.writefile(original, plan)
  vim.fn.writefile({ '# Done' }, done)
  vim.cmd('edit! ' .. plan)
  local b = vim.fn.bufadd(done)
  vim.fn.bufload(b)
  vim.api.nvim_buf_call(b, function() vim.cmd('edit!') end)
  require('agent_config_plan').setup(0)
  return b
end
local function invoke(selection, row, reply)
  vim.api.nvim_win_set_cursor(0, { row or 2, 0 })
  keys(selection .. '<Space>af' .. (reply or '<Esc>'))
end
local function unchanged(b, before_plan, before_done)
  assert(vim.deep_equal(vim.fn.readfile(plan), original))
  assert(vim.deep_equal(vim.fn.readfile(done), { '# Done' }))
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(0, 0, -1, false), before_plan))
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(b, 0, -1, false), before_done))
end
-- Exercise Neovim's real confirmation and key handling through the Visual map.
if vim.g.manual_completion_test_ui then
  vim.fn.confirm = function(message, choices, default)
    local answer = real_confirm(message, choices, default)
    assert(choices == '&Yes\n&No', 'Confirmation must offer Yes/No')
    assert(default == 1, 'Default must complete')
    return answer
  end
  for _, reply in ipairs({ 'n', '<Esc>', '<CR>' }) do
    local buffer = reset()
    invoke('V', 2, reply)
    if reply == '<CR>' then
      assert(vim.wait(10000, function()
        return vim.deep_equal(vim.fn.readfile(plan), { '# Tasks', '- neighbor' })
      end), 'Enter must complete: ' .. table.concat(notices, '\n'))
      local archived_task = table.concat(vim.fn.readfile(done), '\n')
      assert(archived_task:find('first', 1, true))
      assert(archived_task:find('  - child', 1, true))
      assert(not archived_task:find('neighbor', 1, true))
    else
      unchanged(buffer, original, { '# Done' })
    end
  end
  return
end
vim.fn.confirm = stub_confirm
local b = reset()
assert(vim.fn.maparg(' af', 'x') ~= '', 'Visual <Space>af mapping is absent')
accept = false
invoke('V')
assert(confirmations == 1, table.concat(notices, '\n'))
unchanged(b, original, { '# Done' })
accept = true
invoke('V3j')
assert(confirmations == 1, 'Multiple tasks must reject before confirmation')
unchanged(b, original, { '# Done' })
for _, dirty in ipairs({ 0, b }) do
  vim.api.nvim_buf_set_lines(dirty, -1, -1, false, { 'unsaved' })
  local p, d = vim.api.nvim_buf_get_lines(0, 0, -1, false), vim.api.nvim_buf_get_lines(b, 0, -1, false)
  invoke('V')
  unchanged(b, p, d)
  b = reset()
end
assert(confirmations == 1, 'Dirty buffers must reject before confirmation')
-- Every existing Git association fence rejects without touching either buffer.
local id = string.rep('a', 32)
local marked = vim.deepcopy(original)
marked[2] = marked[2] .. ' <!-- agent-task:' .. id .. ' -->'
local records = vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks'
vim.fn.mkdir(records, 'p')
for _, field in ipairs({ 'binding', 'branch', 'bound_ids', 'merged', 'receipt', 'pr' }) do
  vim.fn.writefile(marked, plan)
  vim.cmd('edit!')
  local data = { id = id, source = plan, done = done }
  data[field] = field == 'bound_ids' and { id } or 'fixture'
  vim.fn.writefile({ vim.json.encode(data) }, records .. '/' .. id .. '.json')
  invoke('V')
  assert(vim.deep_equal(vim.fn.readfile(plan), marked), field)
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(0, 0, -1, false), marked), field)
  assert(vim.deep_equal(vim.fn.readfile(done), { '# Done' }), field)
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(b, 0, -1, false), { '# Done' }), field)
end
assert(confirmations == 1, 'Git-bound tasks must reject before confirmation')
vim.fn.delete(records .. '/' .. id .. '.json')
b = reset()
-- Inject a plan write failure after done has persisted, then explicitly reload
-- the clean disk plan and retry the same real mapping/identity.
local failure = vim.api.nvim_create_autocmd('BufWritePre', { buffer = 0,
  callback = function()
    if not vim.api.nvim_get_current_line():find('agent%-task:') then error('fixture plan write failure') end
  end })
invoke('V')
assert(vim.wait(10000, function() return table.concat(notices, '\n'):find('fixture plan write failure', 1, true) ~= nil end), table.concat(notices, '\n'))
local archived = table.concat(vim.fn.readfile(done), '\n')
local identity = assert(archived:match('agent%-task:([0-9a-f]+)'))
assert(archived:find('  - child', 1, true))
assert(not archived:find('neighbor', 1, true))
vim.api.nvim_del_autocmd(failure)
vim.cmd('edit!')
invoke('v$', 3)
assert(vim.wait(10000, function()
  local path = records .. '/' .. identity .. '.json'
  return vim.fn.filereadable(path) == 1 and vim.json.decode(table.concat(vim.fn.readfile(path), '\n')).completed == true
end), table.concat(notices, '\n'))
assert(vim.deep_equal(vim.fn.readfile(plan), { '# Tasks', '- neighbor' }))
assert(table.concat(vim.fn.readfile(done), '\n') == archived, 'Retry must not duplicate done')
local data = vim.json.decode(table.concat(vim.fn.readfile(records .. '/' .. identity .. '.json'), '\n'))
assert(data.manual_completion and not data.merged and not data.binding)
local retry = vim.system({ 'agent-task', 'manual-complete' }, { text = true,
  stdin = vim.json.encode({ id = identity, confirmed = true }) }):wait()
assert(retry.code == 0, retry.stdout .. retry.stderr)
assert(table.concat(vim.fn.readfile(done), '\n') == archived)
local rejected = vim.system({ 'agent-task', 'manual-complete' }, { text = true,
  stdin = vim.json.encode({ id = identity }) }):wait()
assert(rejected.code ~= 0, 'CLI must require confirmation too')
print('manual Visual completion: passed')
vim.cmd('qa!')
