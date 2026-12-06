-- Run: nvim --headless -u NONE -i NONE -l tests/ocp_replay_memory.lua
-- OCP_INPUT_LUA can select the old module for the regression control.
local installed = vim.fn.expand('~/.local/share/agent-config/nix/')
vim.opt.rtp:prepend(vim.env.CODECOMPANION_RUNTIME or installed .. 'codecompanion-nvim')
vim.opt.rtp:prepend(vim.env.PLENARY_RUNTIME or installed .. 'plenary-nvim')
require('codecompanion').setup({ display = { chat = { show_header_separator = false } } })
local api = vim.api
local chat = assert(require('codecompanion.interactions.chat').new({
  adapter = 'copilot', buffer_context = require('codecompanion.utils.context').get(0),
}))
local input = dofile(vim.env.OCP_INPUT_LUA or 'deploy/nvim/lua/agent_config_input.lua')
input.attach(chat)
api.nvim_win_set_buf(0, chat.bufnr)
vim.bo[chat.bufnr].filetype = 'markdown'
assert(vim.wait(1000, function() return vim.treesitter.highlighter.active[chat.bufnr] ~= nil end, 10))
local highlighter = vim.treesitter.highlighter.active[chat.bufnr]
local restore = require('codecompanion.interactions.chat.acp.render').restore_session
local updates = {}
for i = 1, 40 do
  updates[#updates + 1] = { sessionUpdate = 'user_message_chunk',
    content = { type = 'text', text = 'Question ' .. i .. '\n日本語 **text**' } }
  updates[#updates + 1] = { sessionUpdate = 'agent_message_chunk',
    content = { type = 'text', text = 'Answer\n```lua\nlocal value = ' .. i .. '\n```\n' } }
end
restore(chat, updates)
local expected = api.nvim_buf_get_lines(chat.bufnr, 0, -1, false)
local header, cycle = chat.header_line, chat.cycle
local parsers = {}
for _, parser in pairs(chat.parsers) do parsers[parser] = true end
parsers[highlighter.tree] = true
for parser in pairs(parsers) do parser:parse(true) end

-- Count actual edits of existing native trees, not calls to the invalidation
-- implementation. Full replacement has no useful incremental state to retain.
local class = getmetatable(highlighter.tree).__index
local edit = class._edit
local copies = 0
class._edit = function(self, ...)
  for _ in pairs(self:trees()) do copies = copies + 1 end
  return edit(self, ...)
end
restore(chat, updates)
local replacement_copies = copies
assert(vim.deep_equal(expected, api.nvim_buf_get_lines(chat.bufnr, 0, -1, false)), 'Replay text changed')
assert(chat.header_line == header and chat.cycle == cycle, 'Replay input boundary changed')
assert(vim.treesitter.highlighter.active[chat.bufnr] == highlighter, 'Keep highlighting attached')
for parser in pairs(parsers) do
  local trees = parser:parse(true)
  local fresh = vim.treesitter.get_string_parser(table.concat(expected, '\n') .. '\n', parser:lang())
  assert(trees[1]:root():sexpr() == fresh:parse(true)[1]:root():sexpr(), 'Rebuilt parse differs from fresh parse')
end
assert(replacement_copies == 0, 'Full replay copied ' .. replacement_copies .. ' obsolete native trees')

-- Normal appends still use incremental parsing, and the next draft stays editable.
copies = 0
chat:add_buf_message({ role = 'llm', content = '\nNext response' }, { type = chat.MESSAGE_TYPES.LLM_MESSAGE })
assert(copies > 0, 'Do not invalidate incremental trees for ordinary appends')
chat:ready_for_input()
api.nvim_buf_set_lines(chat.bufnr, chat.header_line, -1, false, { 'Next draft 日本語' })
assert(input.message(chat).content == 'Next draft 日本語', 'Keep the input reader working')
class._edit = edit
print('PASS: full replay avoids obsolete tree copies; text, parsing, highlight and draft preserved')
