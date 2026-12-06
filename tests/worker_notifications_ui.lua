-- Use a native attached UI: headless notification stubs cannot expose hit-enter.
local status
local child = vim.fn.jobstart({ 'nvim', '--embed', '--headless', '-u', 'NONE', '-i', 'NONE' }, {
  rpc = true, on_exit = function(_, code) status = code end,
})
assert(child > 0)
vim.rpcrequest(child, 'nvim_ui_attach', 80, 24, {})
vim.rpcnotify(child, 'nvim_exec_lua', [[
  vim.g.agent_config_notification_ui = true
  local ok, err = xpcall(function()
    dofile(vim.env.TASK_ROOT .. '/tests/worker_notifications_nvim.lua')
  end, debug.traceback)
  if not ok then
    vim.fn.writefile(vim.split(tostring(err), '\n'), vim.env.TASK_BASE .. '/ui-error')
    vim.cmd('cquit')
  end
]], {})
local prompts = 0
local exited = vim.wait(20000, function()
  if status ~= nil then return true end
  local ok, mode = pcall(vim.rpcrequest, child, 'nvim_get_mode')
  if ok and mode.mode:sub(1, 1) == 'r' then
    prompts = prompts + 1
    -- Let the old-version control finish, while recording every blocked prompt.
    vim.rpcrequest(child, 'nvim_input', mode.mode == 'rm' and ' ' or '<CR>')
  end
  return false
end, 10)
if not exited then vim.fn.jobstop(child) end
local path = vim.env.TASK_BASE .. '/ui-error'
local error = vim.fn.filereadable(path) == 1 and table.concat(vim.fn.readfile(path), '\n') or ''
assert(prompts == 0, 'Background hit-enter prompts: ' .. prompts .. '; ' .. error)
assert(exited and status == 0, 'Notification UI child failed: ' .. tostring(status) .. '; ' .. error)
