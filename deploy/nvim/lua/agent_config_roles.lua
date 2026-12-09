local M = {}

function M.planner(saved_adapter)
  local value = vim.env.AGENT_CONFIG_ACP_PLANNER_MODEL
  if not value or value == '' then value = 'bob' end
  local agent, model = value:match('^([^:]+):(.+)$')
  agent = saved_adapter or agent or value
  if agent == 'claude' then agent = 'claude_code' end
  if agent ~= 'bob' and agent ~= 'claude_code' and agent ~= 'codex' then
    if saved_adapter then return nil, nil, 'Unsupported saved ACP adapter: ' .. saved_adapter end
    return nil, nil, 'set AGENT_CONFIG_ACP_PLANNER_MODEL={codex|claude|bob}[:model]'
  end
  if saved_adapter then return agent end
  return agent, model
end

return M
