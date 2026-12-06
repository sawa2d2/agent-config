-- Run: nvim --headless -u NONE -i NONE -l tests/plan_textobjects_nvim.lua
vim.opt.runtimepath:prepend((vim.env.PLAN_TEST_ROOT or '.') .. '/deploy/nvim')
vim.o.showmode = false
local plan = require('agent_config_plan')
local function keys(s)
  vim.api.nvim_feedkeys(vim.api.nvim_replace_termcodes(s, true, false, true), 'xt', false)
end
local function reset(text, needle)
  keys('<Esc>')
  vim.api.nvim_buf_set_lines(0, 0, -1, false, vim.split(text, '\n', { plain = true }))
  local before = text:sub(1, assert(text:find(needle, 1, true)) - 1)
  local lines = vim.split(before, '\n', { plain = true })
  vim.api.nvim_win_set_cursor(0, { #lines, #lines[#lines] })
  vim.fn.setreg('"', '')
end
local function equal(expected, actual)
  assert(expected == actual, 'expected ' .. vim.inspect(expected) .. ', got ' .. vim.inspect(actual))
end
local function text()
  return table.concat(vim.api.nvim_buf_get_lines(0, 0, -1, false), '\n')
end

-- The old module has no setup; run the same behavioral checks against it.
if plan.setup then plan.setup(0) end
local original = 'before 「日本語 and words」 after'
for _, needle in ipairs({ '日本語', 'and', 'words' }) do
  reset(original, needle)
  keys('yiw')
  equal('日本語 and words', vim.fn.getreg('"'))
  equal(original, text())
  reset(original, needle)
  keys('viw')
  equal('v', vim.fn.mode())
  keys('y')
  equal('日本語 and words', vim.fn.getreg('"'))
  reset(original, needle)
  keys('diw')
  equal('before 「」 after', text())
  reset(original, needle)
  keys('ciwreplacement<Esc>')
  equal('before 「replacement」 after', text())
end
for _, case in ipairs({
  { '「one 「inner words」 end」', 'inner', 'inner words' },
  { '「one 「inner words」 end」', 'one', 'one 「inner words」 end' },
  { '「 日本語。 」', '日本語', ' 日本語。 ' },
  { '「one\nsecond line」', 'one', 'one\nsecond line' },
  { '「one\n」', 'one', 'one\n' },
  { '「\nwords」', 'words', '\nwords' },
  { '「日」', '日', '日' },
}) do
  reset(case[1], case[2])
  keys('yiw')
  equal(case[3], vim.fn.getreg('"'))
end
vim.o.selection = 'exclusive'
reset(original, 'and')
keys('viw')
equal('v', vim.fn.mode())
keys('y')
equal('日本語 and words', vim.fn.getreg('"'))
vim.o.selection = 'inclusive'

-- Compare actual operators and Visual selections with native iw outside pairs.
local buffer = vim.api.nvim_get_current_buf()
for _, case in ipairs({
  { original, 'before' }, { original, 'after' },
  { '「left」 ordinary 「right」', 'ordinary' },
  { 'unmatched 「ordinary words', 'ordinary' },
  { 'ordinary words」 unmatched', 'ordinary' },
  { 'ordinary words here', 'words' },
  { original, '「' }, { original, '」' }, { '「」', '」' },
}) do
  for _, operation in ipairs({ 'yiw', 'viwy', 'diw', 'ciwnew<Esc>', 'y2iw' }) do
    reset(case[1], case[2])
    keys(operation)
    local mapped_text, mapped_register = text(), vim.fn.getreg('"')
    vim.cmd('enew!')
    reset(case[1], case[2])
    keys(operation)
    equal(text(), mapped_text)
    equal(vim.fn.getreg('"'), mapped_register)
    equal('', vim.fn.maparg('iw', 'o'))
    vim.api.nvim_set_current_buf(buffer)
  end
end
print('PASS: plan iw operators, Visual selection, and native fallback')
