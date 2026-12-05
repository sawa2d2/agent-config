-- An attached UI is required: headless -l alone auto-saves confirmation prompts.
local child = vim.fn.jobstart({ 'nvim', '--embed', '--headless', '-u', 'NONE', '-i', 'NONE' }, { rpc = true })
assert(child > 0)
vim.rpcrequest(child, 'nvim_ui_attach', 100, 30, {})
vim.rpcnotify(child, 'nvim_exec_lua', [[
  local ok, err = pcall(dofile, vim.env.TASK_ROOT .. '/tests/agent_task_nvim.lua')
  if not ok then
    vim.fn.writefile({ tostring(err) }, vim.env.TASK_BASE .. '/ui-error')
    vim.cmd('cquit')
  end
]], {})
assert(vim.wait(5000, function()
  return vim.rpcrequest(child, 'nvim_get_mode').mode == 'r?'
end, 10), 'Expected native unsaved-buffer confirmation')
vim.rpcrequest(child, 'nvim_input', 'c')
local status = vim.fn.jobwait({ child }, 10000)[1]
if status == -1 then vim.fn.jobstop(child) end
local error_file = vim.env.TASK_BASE .. '/ui-error'
local message = vim.fn.filereadable(error_file) == 1 and table.concat(vim.fn.readfile(error_file), '\n') or ''
assert(status == 0, 'Plan close UI child failed: ' .. status .. ' ' .. message)
