-- ACP adapters deliver prose, not a structured suggested-reply field. Accept
-- explicit next-message labels and quoted reply requests in their shared UI.
local M = {}

local function quoted_request(line)
  local first, value, remainder
  local patterns = { '`([^`]+)`', '"([^"]+)"', '「(.-)」' }
  for _, pattern in ipairs(patterns) do
    local start, finish, content = line:find(pattern)
    if start and (not first or start < first) then
      first, value, remainder = start, content, line:sub(finish + 1)
    end
  end
  if remainder then
    for _, pattern in ipairs(patterns) do
      if remainder:find(pattern) then return nil end
    end
  end
  return value
end

function M.extract(text)
  local lines = vim.split(text, '\n', { plain = true })
  local candidate
  for index, line in ipairs(lines) do
    line = line:gsub('^%s*[#>*%-]*%s*', '')
    local lower = line:lower()
    local label = lower:match('^next user message%s*:') or lower:match('^next message%s*:')
      or line:match('^次のユーザーメッセージ%s*：') or line:match('^次のメッセージ%s*：')
      or line:match('^次のユーザーメッセージ%s*:') or line:match('^次のメッセージ%s*:')
    local request = lower:find('reply with', 1, true) or lower:find('respond with', 1, true)
      or line:find('と返信', 1, true) or line:find('と送信', 1, true) or line:find('と入力', 1, true)
      or line:find('を送って', 1, true) or line:find('を返信', 1, true)
    if label or request then
      local value
      if label then
        value = line:match(':%s*(.+)$') or line:match('：%s*(.+)$')
        if value then
          value = value:gsub('^%*%*%s*', '')
          value = value:match('^`(.-)`%.?$') or value:match('^"(.-)"%.?$')
            or value:match('^「(.-)」$') or value
        end
        if not value then
          local next_line = index + 1
          while lines[next_line] and vim.trim(lines[next_line]) == '' do next_line = next_line + 1 end
          if lines[next_line] and lines[next_line]:match('^%s*```') then
            local body = {}
            next_line = next_line + 1
            while lines[next_line] and not lines[next_line]:match('^%s*```%s*$') do
              body[#body + 1] = lines[next_line]
              next_line = next_line + 1
            end
            if lines[next_line] then value = table.concat(body, '\n') end
          end
        end
      else
        value = quoted_request(line)
      end
      if value then
        value = vim.trim(value)
        -- Canonical approval *draft* only; authorization still needs submission.
        local merge = lower:find('merge', 1, true) or line:find('マージ', 1, true)
        if merge and (value == 'Approved' or value == 'A') then value = 'approved' end
        if value ~= '' then
          if candidate and candidate ~= value then return nil end
          candidate = value
        end
      end
    end
  end
  return candidate
end

return M
