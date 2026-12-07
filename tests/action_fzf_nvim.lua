-- Real terminal/editor bridge; the transport is a fixture, no model is contacted.
local api = vim.api
vim.opt.rtp:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
local workspace = vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE
local first = api.nvim_get_current_tabpage()
vim.cmd('tabnew')
local second = api.nvim_get_current_tabpage()
vim.cmd('tabprevious')
local composer = api.nvim_create_buf(false, true)
local target = { bufnr = composer, header_line = 0, adapter = { name = 'codex' },
  _cockpit = { tab = first, queue = {} }, acp_connection = { session_id = 'owner',
    _agent_config_workspace = workspace, is_connected = function() return true end } }
local function record(value)
  vim.fn.writefile({ vim.json.encode(value) }, vim.env.TASK_EVENTS, 'a')
end
target.ui = { unlock_buf = function() end, winnr = api.nvim_get_current_win() }
function target:submit()
  record({ kind = 'reply', content = table.concat(api.nvim_buf_get_lines(composer, 0, -1, false), '\n') })
  self.current_request = {}
end
package.loaded.agent_config_delegate = {
  origin_title = function(identity) return identity.session end,
  focus_origin = function(identity)
    assert(identity.workspace == workspace and identity.session == 'owner')
    record({ kind = 'focus' }); return target
  end,
  enqueue = function(_, content, session) record({ kind = 'response', content = content, session = session }) end,
}
-- No Action Required pane or terminal-specific editor API is loaded.
vim.ui.select = function() error('Terminal menus must stay in fzf') end
vim.ui.input = function() error('Terminal input must stay in fzf') end
assert(package.loaded.agent_config_actions == nil)
api.nvim_create_autocmd('TabEnter', { callback = function()
  record({ kind = 'tab', tab = api.nvim_get_current_tabpage() == first and 1 or 2 })
end })
vim.fn.writefile({ 'ready' }, vim.env.TASK_READY)
