-- Conversation identities belong to Markdown sections, independently of tasks.
local M = {}
local cursor_scan

local function scan(buffer)
  local lines = vim.api.nvim_buf_get_lines(buffer, 0, -1, false)
  local section, owners, ids, sections = nil, {}, {}, {}
  local fence, width, parent
  for row, line in ipairs(lines) do
    local indent, marks, tail = line:match('^( *)([`~]+)(.*)$')
    local fenced = indent and #indent <= 3 and #marks >= 3 and
      (marks:match('^`+$') or marks:match('^~+$'))
    if fence then
      if fenced and marks:sub(1, 1) == fence and #marks >= width and tail:match('^%s*$') then
        fence = nil
      end
    elseif fenced then
      fence, width = marks:sub(1, 1), #marks
    else
      local space, hashes, title = line:match('^( *)(#+)(.*)$')
      if space and #space <= 3 and #hashes <= 6 and (title == '' or title:match('^%s')) then
        title = vim.trim(title)
        if #hashes <= 3 then section = nil end
        if #hashes == 1 then parent = nil end
        if #hashes == 2 or #hashes == 3 then
          local id = title:match('<!%-%- ocp:([%w_-]+) %-%->')
          if id and ids[id] then
            error('Duplicate ocp ID at lines ' .. ids[id] .. ' and ' .. row ..
              '; remove the copied <!-- ocp:... --> marker and select again')
          end
          if id then ids[id] = row end
          title = vim.trim(title:gsub('%s*<!%-%- ocp:[%w_-]+ %-%->', ''):gsub('%s+#+%s*$', ''))
          section = { id = id, row = row, title = title, parent = #hashes == 3 and parent or nil }
          if #hashes == 2 then parent = title end
          table.insert(sections, section)
        end
      end
    end
    owners[row] = section or false
  end
  return lines, owners, sections
end

local function identify(buffer, section)
  local path = vim.api.nvim_buf_get_name(buffer)
  path = vim.uv.fs_realpath(path) or vim.fn.fnamemodify(path, ':p')
  section.key = path .. '\n' .. (section.id or 'default')
  if section.id then
    section.label = section.parent and (section.parent .. '_' .. section.title) or section.title
  end
  return section
end

-- A browser selection survives line shifts and registration of the ocp marker.
function M.web(buffer, row)
  local _, owners, sections = scan(buffer)
  local counts = {}
  for _, section in ipairs(sections) do
    section.key = vim.fn.sha256(vim.json.encode({ section.parent or false, section.title }))
    counts[section.key] = (counts[section.key] or 0) + 1
  end
  local available = {}
  for _, section in ipairs(sections) do
    if counts[section.key] == 1 then
      table.insert(available, { key = section.key, row = section.row,
        title = section.parent and (section.parent .. ' / ' .. section.title) or section.title })
    end
  end
  return available, row and owners[row] and owners[row].key
end

-- Read existing identities without registering headings or changing notes.
function M.saved(buffer)
  local _, _, sections = scan(buffer)
  local saved = {}
  for _, section in ipairs(sections) do
    if section.id then table.insert(saved, identify(buffer, section)) end
  end
  return saved
end

-- Cursor navigation fails closed on ambiguous notes. Reuse both successful and
-- failed scans until the buffer changes; explicit saved/register calls still
-- report malformed identities to the user.
function M.at(buffer, row)
  local tick = vim.api.nvim_buf_get_changedtick(buffer)
  if not cursor_scan or cursor_scan.buffer ~= buffer or cursor_scan.tick ~= tick then
    local ok, _, owners = pcall(scan, buffer)
    cursor_scan = { buffer = buffer, tick = tick, owners = ok and owners or nil }
  end
  if not cursor_scan.owners then return nil end
  local section = cursor_scan.owners[row]
  if section and not section.id then return nil end
  return identify(buffer, section or { title = 'Default' })
end

function M.register(buffer, first, last)
  local lines, owners = scan(buffer)
  local section = owners[first]
  for row = first, last do
    if owners[row] ~= section then error('Select content within one ## or ### section (or outside all sections)') end
  end
  local path = vim.api.nvim_buf_get_name(buffer)
  path = vim.uv.fs_realpath(path) or vim.fn.fnamemodify(path, ':p')
  if not section then return identify(buffer, { title = 'Default' }) end
  if not section.id then
    if vim.api.nvim_buf_get_name(buffer) == '' then error('Save the notes document before registering a section') end
    section.id = vim.fn.sha256(path .. tostring(vim.uv.hrtime()) .. tostring(math.random())):sub(1, 24)
    local dirty = vim.bo[buffer].modified
    vim.api.nvim_buf_set_lines(buffer, section.row - 1, section.row, false,
      { lines[section.row] .. ' <!-- ocp:' .. section.id .. ' -->' })
    if not dirty then vim.api.nvim_buf_call(buffer, function() vim.cmd('silent update') end) end
  end
  return identify(buffer, section)
end

return M
