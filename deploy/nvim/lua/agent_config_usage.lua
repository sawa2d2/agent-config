-- ACP usage_update is a context snapshot and optional cumulative session cost.
-- It is not cumulative token consumption or a remaining currency balance.
local M = {}

local function number(value)
  return type(value) == 'number' and value >= 0 and value < math.huge
end

function M.text(chat)
  local connection = chat.acp_connection
  local usage = chat._cockpit.usage
  if not connection or not usage or usage.session ~= connection.session_id then usage = {} end
  local context = 'unavailable'
  if number(usage.used) and number(usage.size) and usage.size > 0 then
    context = string.format('%g/%g tok', usage.used, usage.size)
  end
  local cost = 'unavailable'
  if type(usage.cost) == 'table' and number(usage.cost.amount)
      and type(usage.cost.currency) == 'string' and usage.cost.currency ~= '' then
    cost = string.format('%g %s', usage.cost.amount, usage.cost.currency)
  end
  local text = 'Ctx: ' .. context .. ' | Cost: ' .. cost
  if chat.adapter.name == 'bob' then text = text .. ' | Coins: unavailable' end
  -- Provider strings are literal text, never statusline expressions.
  return text:gsub('[\r\n]', ' '):gsub('%%', '%%%%')
end

function M.attach(chat, refresh)
  local connection = chat.acp_connection
  local turn, running, completed = 0, false, nil
  chat:add_callback('on_submitted', function() turn = turn + 1; running = true; completed = nil; chat._cockpit.usage_completed = nil end)
  chat:add_callback('on_cancelled', function() running = false; completed = nil; chat._cockpit.usage_completed = nil end)
  chat:add_callback('on_completed', function(_, result)
    running = false
    completed = not result.error and result.status == 'success' and turn or nil
    chat._cockpit.usage_completed = completed
  end)
  local original = connection.handle_incoming_request_or_notification
  function connection:handle_incoming_request_or_notification(message)
    local params = type(message) == 'table' and message.params
    local update = type(params) == 'table' and params.update
    if type(message) == 'table' and message.method == 'session/update' and type(update) == 'table'
        and update.sessionUpdate == 'usage_update' and type(params.sessionId) == 'string'
        and (not self.session_id or params.sessionId == self.session_id) then
      chat._cockpit.usage = { session = params.sessionId, used = update.used,
        size = update.size, cost = update.cost, turn = running and turn or nil }
      refresh()
    end
    return original(self, message)
  end
end

function M.pressure(chat)
  local usage = chat._cockpit.usage
  return usage and chat.acp_connection and usage.session == chat.acp_connection.session_id
    and usage.turn and usage.turn == chat._cockpit.usage_completed
    and number(usage.used) and number(usage.size) and usage.size > 0 and usage.used / usage.size or nil
end

return M
