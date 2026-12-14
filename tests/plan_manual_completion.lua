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
local notices, confirmations, answer = {}, 0, 1
local real_confirm = vim.fn.confirm
vim.notify = function(message) notices[#notices + 1] = message end
local function stub_confirm(message, choices, default)
  confirmations = confirmations + 1
  assert(message:find('first', 1, true), message)
  assert(choices == '&Success\n&Ended unresolved\n&Cancel', 'Confirmation must offer outcomes and cancel')
  assert(default == 3, 'Default must cancel')
  return answer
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
    assert(choices == '&Success\n&Ended unresolved\n&Cancel', 'Confirmation must offer outcomes and cancel')
    assert(default == 3, 'Default must cancel')
    return answer
  end
  for _, reply in ipairs({ 's', 'e', 'c', '<Esc>', '<CR>' }) do
    local buffer = reset()
    invoke('V', 2, reply)
    if reply == 's' or reply == 'e' then
      assert(vim.wait(10000, function()
        return vim.deep_equal(vim.fn.readfile(plan), { '# Tasks', '- neighbor' })
      end), 'Selected outcome must complete: ' .. table.concat(notices, '\n'))
      local archived_task = table.concat(vim.fn.readfile(done), '\n')
      assert(archived_task:find('Outcome: ' .. (reply == 's' and 'success' or 'ended unresolved'), 1, true), archived_task)
      assert(archived_task:find('first', 1, true))
      assert(archived_task:find('  - child', 1, true))
      assert(not archived_task:find('neighbor', 1, true))
      local id = assert(archived_task:match('agent%-task:([0-9a-f]+)'))
      local path = vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/' .. id .. '.json'
      assert(vim.wait(10000, function()
        return vim.fn.filereadable(path) == 1 and vim.json.decode(table.concat(vim.fn.readfile(path), '\n')).completed == true
      end))
      local record = vim.json.decode(table.concat(vim.fn.readfile(path), '\n'))
      assert(record.outcome == (reply == 's' and 'success' or 'ended_unresolved'))
    else
      unchanged(buffer, original, { '# Done' })
    end
  end
  return
end
vim.fn.confirm = stub_confirm
local b = reset()
assert(vim.fn.maparg(' af', 'x') ~= '', 'Visual <Space>af mapping is absent')
answer = 3
invoke('V')
assert(confirmations == 1, table.concat(notices, '\n'))
unchanged(b, original, { '# Done' })
answer = 2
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
local branch = 'refs/heads/feature/test'
local repo = '/example/repo'
local url = 'https://github.com/example/repo/pull/7'
local pr = { url = url, id = 7, repository = 'example/repo', branch = 'feature/test', head = string.rep('1', 40) }
local receipt = { kind = 'git-squash', default_ref = 'refs/heads/main', commit = string.rep('2', 40),
  parent = string.rep('3', 40), feature = pr.head }
local complete = 'agent-task complete ' .. id
for _, case in ipairs({
  { { binding = 'fixture' }, { 'agent-task list' } },
  { { branch = branch, repo = repo }, { repo, 'git worktree list', 'feature/test', 'Merge' } },
  { { branch = branch, default_push = 'deny' }, { 'feature/test', 'PR' }, { 'Merge' } },
  { { bound_ids = { id } }, { 'agent-task list' } },
  { { merged = true }, { 'agent-task list' } },
  { { receipt = receipt }, { 'agent-task list' } },
  { { pr = 'fixture' }, { 'agent-task list' } },
  { { branch = branch, pr = pr }, { url, 'agent-task reconcile' }, { 'Merge' } },
  { { merged = true, receipt = receipt }, { complete } },
  { { merged = true, pr = pr, receipt = { kind = 'github-pr', id = 7, url = url,
        commit = receipt.commit, merged_at = '2026-01-01T00:00:00Z' } }, { complete }, { 'agent-task reconcile' } },
}) do
  vim.fn.writefile(marked, plan)
  vim.cmd('edit!')
  local data = { id = id, source = plan, done = done }
  data = vim.tbl_extend('force', data, case[1])
  vim.fn.writefile({ vim.json.encode(data) }, records .. '/' .. id .. '.json')
  local count = #notices
  invoke('V')
  assert(#notices > count, 'Missing refusal notice')
  local message = notices[#notices]
  for _, expected in ipairs(vim.list_extend({ 'Git-bound', id }, case[2])) do
    assert(message:find(expected, 1, true), 'Expected ' .. expected .. ' in ' .. message)
  end
  for _, unexpected in ipairs(case[3] or {}) do assert(not message:find(unexpected, 1, true), message) end
  if not (data.merged and data.receipt) then assert(not message:find(complete, 1, true), message) end
  assert(vim.deep_equal(vim.fn.readfile(plan), marked), message)
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(0, 0, -1, false), marked), message)
  assert(vim.deep_equal(vim.fn.readfile(done), { '# Done' }), message)
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(b, 0, -1, false), { '# Done' }), message)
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
assert(archived:find('Outcome: ended unresolved', 1, true))
assert(archived:find('  - child', 1, true))
assert(not archived:find('neighbor', 1, true))
local pending = vim.json.decode(table.concat(vim.fn.readfile(records .. '/' .. identity .. '.json'), '\n'))
assert(pending.outcome == 'ended_unresolved' and not pending.completed)
local conflict = vim.system({ 'agent-task', 'manual-complete' }, { text = true,
  stdin = vim.json.encode({ id = identity, confirmed = true, outcome = 'success' }) }):wait()
assert(conflict.code ~= 0 and conflict.stdout:find('outcome changed', 1, true))
assert(table.concat(vim.fn.readfile(done), '\n') == archived)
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
assert(data.manual_completion and data.outcome == 'ended_unresolved' and not data.merged and not data.binding)
local retry = vim.system({ 'agent-task', 'manual-complete' }, { text = true,
  stdin = vim.json.encode({ id = identity, confirmed = true }) }):wait()
assert(retry.code == 0, retry.stdout .. retry.stderr)
assert(table.concat(vim.fn.readfile(done), '\n') == archived)
local rejected = vim.system({ 'agent-task', 'manual-complete' }, { text = true,
  stdin = vim.json.encode({ id = identity }) }):wait()
assert(rejected.code ~= 0, 'CLI must require confirmation too')
-- Old manual records had no outcome, including after a partial done-first write.
for _, already_archived in ipairs({ false, true }) do
  b = reset()
  local legacy_id = already_archived and string.rep('b', 32) or string.rep('c', 32)
  local legacy_plan = vim.deepcopy(original)
  legacy_plan[2] = legacy_plan[2] .. ' <!-- agent-task:' .. legacy_id .. ' -->'
  vim.fn.writefile(legacy_plan, plan)
  vim.cmd('edit!')
  local legacy_done = { '# Done' }
  if already_archived then
    vim.list_extend(legacy_done, { '- [x] 2020-01-01T00:00:00+00:00: first <!-- agent-task:' .. legacy_id .. ' -->',
      '  details', '  - child' })
    vim.fn.writefile(legacy_done, done)
    vim.api.nvim_buf_call(b, function() vim.cmd('edit!') end)
  end
  local path = records .. '/' .. legacy_id .. '.json'
  local legacy_record = { id = legacy_id, source = plan, done = done, server = vim.v.servername }
  if already_archived then
    legacy_record.binding = 'fixture'
    vim.fn.writefile({ vim.json.encode(legacy_record) }, path)
    local bound = vim.system({ 'agent-task', 'manual-complete' }, { text = true,
      stdin = vim.json.encode({ id = legacy_id, confirmed = true }) }):wait()
    assert(bound.code ~= 0 and bound.stdout:find('Git%-bound'))
    legacy_record.binding = nil
  end
  vim.fn.writefile({ vim.json.encode(legacy_record) }, path)
  if already_archived then
    vim.api.nvim_buf_set_lines(0, -1, -1, false, { 'unsaved' })
    local dirty_result
    vim.system({ 'agent-task', 'manual-complete' }, { text = true,
      stdin = vim.json.encode({ id = legacy_id, confirmed = true }) }, function(value) dirty_result = value end)
    assert(vim.wait(10000, function() return dirty_result ~= nil end))
    assert(dirty_result.code ~= 0 and dirty_result.stdout:find('unsaved edits', 1, true))
    assert(vim.deep_equal(vim.fn.readfile(plan), legacy_plan))
    assert(vim.deep_equal(vim.fn.readfile(done), legacy_done))
    vim.cmd('edit!')
  end
  local result
  vim.system({ 'agent-task', 'manual-complete' }, { text = true,
    stdin = vim.json.encode({ id = legacy_id, confirmed = true }) }, function(value) result = value end)
  assert(vim.wait(10000, function() return result ~= nil end), 'legacy retry timed out')
  assert(result.code == 0, result.stdout .. result.stderr)
  assert(vim.deep_equal(vim.fn.readfile(plan), { '# Tasks', '- neighbor' }))
  local history = table.concat(vim.fn.readfile(done), '\n')
  assert(select(2, history:gsub('agent%-task:' .. legacy_id, '')) == 1)
  assert(not history:find('Outcome:', 1, true), history)
  if already_archived then assert(vim.deep_equal(vim.fn.readfile(done), legacy_done)) end
  local legacy = vim.json.decode(table.concat(vim.fn.readfile(path), '\n'))
  assert(legacy.manual_completion and legacy.completed and legacy.outcome == nil)
  local completed_retry = vim.system({ 'agent-task', 'manual-complete' }, { text = true,
    stdin = vim.json.encode({ id = legacy_id, confirmed = true }) }):wait()
  assert(completed_retry.code == 0, completed_retry.stdout .. completed_retry.stderr)
  assert(table.concat(vim.fn.readfile(done), '\n') == history)
end
print('manual Visual completion: passed')
vim.cmd('qa!')
