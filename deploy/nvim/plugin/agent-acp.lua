-- Optional ACP client configuration, maintained by agent-config.
-- Requires CodeCompanion.nvim and its documented dependencies.
if vim.env.AGENT_CONFIG_NO_LLM == "1" or vim.fn.has("nvim-0.11") == 0 then
  return
end

-- The standalone installation symlinks this plugin without adding its runtime to rtp.
local runtime = vim.fn.fnamemodify(vim.uv.fs_realpath(debug.getinfo(1, 'S').source:sub(2)), ':h:h')
local roles = dofile(runtime .. '/lua/agent_config_roles.lua')
local chosen, _, selection_error = roles.planner()
if not chosen then
  vim.notify("agent-config: " .. selection_error, vim.log.levels.WARN)
  return
end

local ok, codecompanion = pcall(require, "codecompanion")
if not ok then
  -- LuaJIT replaces the original exception with "loop or previous error" on retry.
  vim.g.agent_config_codecompanion_load_error = tostring(codecompanion)
  vim.notify("agent-config: CodeCompanion.nvim is required: " .. tostring(codecompanion), vim.log.levels.WARN)
  return
end
vim.g.agent_config_codecompanion_load_error = nil

local function acp_action(chat, action)
  local connection = chat.acp_connection
  local function notify(message)
    vim.notify("agent-config: " .. message, vim.log.levels.INFO)
  end
  if chat.current_request or chat.tool_orchestrator then
    notify("ACP is busy; wait before resetting or logging in")
    return
  end
  if not connection or not connection:is_ready() then
    notify("ACP is not ready; wait for startup before resetting or logging in")
    return
  end
  if action == 'clear' and chat._cockpit then
    local allowed, value = pcall(require('agent_config_handoff').allowed, chat)
    if not allowed or not value then notify('Handoff owns this conversation; retain it for recovery'); return end
  end
  local auth_method
  local terminal_methods = {}
  if action == "login" then
    local wanted = chat.adapter.name == "bob" and "sso" or "chat-gpt"
    for _, method in ipairs(connection._agent_info.authMethods or {}) do
      if chat.adapter.name == "claude_code" then
        if method.type == "terminal" then table.insert(terminal_methods, method) end
      elseif method.id == wanted then
        auth_method = method
      end
    end
    if not auth_method and #terminal_methods == 0 then
      notify(chat.adapter.formatted_name .. " does not advertise supported ACP authentication")
      return
    end
  elseif not connection:is_connected() then
    notify("ACP has no active conversation to reset")
    return
  end
  -- Capture cwd before yielding: cockpit sessions belong to their workspace.
  local params = { cwd = connection._agent_config_workspace or vim.fn.getcwd(),
    mcpServers = connection.adapter_modified.defaults.mcpServers }
  local config = require("codecompanion.config")
  if params.mcpServers == "inherit_from_config" and config.mcp.opts.acp_enabled then
    params.mcpServers = require("codecompanion.mcp").transform_to_acp()
  end
  local reset_lease
  if action == 'clear' and chat._cockpit then
    local owner = require('agent_config_worker_notifications').origin(chat)
    local acquired, lease = pcall(require('agent_config_handoff').call, { op = 'acquire', origin = owner, reset = true })
    if not acquired then notify(tostring(lease)); return end
    reset_lease = { op = 'release', origin = owner, token = lease.token }
  end
  local request = {}
  request.cancel = function() request.cancelled = true end
  chat.current_request = request
  if #terminal_methods > 0 then
    -- Claude advertises terminal auth; its authenticate RPC does not implement it.
    local function launch(method)
      if not method or request.cancelled or chat.current_request ~= request then
        if chat.current_request == request then chat.current_request = nil end
        return
      end
      local success, err = pcall(function()
        local command = vim.deepcopy(connection.adapter_modified.command)
        vim.list_extend(command, method.args or {})
        vim.cmd("botright 12new")
        local job = vim.fn.jobstart(command, {
          term = true, cwd = params.cwd, env = connection.adapter_modified.env_replaced,
          on_exit = function(_, code)
            if chat.current_request == request then chat.current_request = nil end
            notify(code == 0 and "ACP login terminal exited successfully; close it to return to chat" or
              "ACP login failed (exit " .. code .. "); see terminal output")
          end,
        })
        if job <= 0 then error("could not start authentication terminal") end
        request.cancel = function() request.cancelled = true; vim.fn.jobstop(job) end
        vim.cmd("startinsert")
      end)
      if not success then
        if chat.current_request == request then chat.current_request = nil end
        notify("ACP login failed: " .. tostring(err))
      end
    end
    if #terminal_methods == 1 then launch(terminal_methods[1]) else
      vim.ui.select(terminal_methods, {
        prompt = "Log in to Claude:", format_item = function(method) return method.name end,
      }, launch)
    end
    return
  end
  require("codecompanion.utils.async").sync(function()
    local success, err = pcall(function()
      local result = connection:send_rpc_request(
        action == "login" and connection.METHODS.AUTHENTICATE or connection.METHODS.SESSION_NEW,
        action == "login" and { methodId = auth_method.id } or params)
      if request.cancelled or chat.current_request ~= request or
          chat.acp_connection ~= connection or not vim.api.nvim_buf_is_valid(chat.bufnr) then return end
      if not result or (action == "clear" and not result.sessionId) then
        notify("ACP " .. action .. " failed; conversation kept")
        return
      end
      if action == "clear" then
        connection:_apply_config_options(result.configOptions or {})
        if connection._agent_config_configure_session then
          local configured, config_error = connection:_agent_config_configure_session(result.sessionId)
          if not configured then
            notify(config_error)
            return
          end
        end
        -- Chat:clear() alone keeps the agent's context. Bypass workspace resume.
        if connection._agent_config_save_session then connection._agent_config_save_session(result.sessionId) end
        connection.session_id = result.sessionId
        require("codecompanion.interactions.chat.acp.commands").link_buffer_to_session(chat.bufnr, result.sessionId)
        chat._acp_name_map_cache = nil
        chat:clear()
        chat:set_title("New conversation")
        chat:update_metadata()
      else
        notify("ACP authentication completed (already logged in is a no-op)")
      end
    end)
    if chat.current_request == request then chat.current_request = nil end
    if reset_lease then
      local released, failure = pcall(require('agent_config_handoff').call, reset_lease)
      if not released then notify('Reset lease retained: ' .. tostring(failure)) end
    end
    if not success then notify("ACP " .. action .. " failed: " .. tostring(err)) end
  end)()
end

codecompanion.setup({
  adapters = {
    acp = {
      claude_code = function()
        return require("codecompanion.adapters").extend("claude_code", {
          parameters = { clientCapabilities = { auth = { terminal = true } } },
          -- Terminal authentication is explicit through <Space>al, never an RPC.
          handlers = { auth = function() return true end },
        })
      end,
      -- Codex requires codex-acp from @agentclientprotocol/codex-acp on PATH.
      -- The upstream Codex preset authenticates with "api-key" and passes the
      -- literal string "OPENAI_API_KEY" when that variable is unset; codex-acp
      -- then logs in with it, overwriting the shared ~/.codex/auth.json and
      -- breaking every running Codex session. Keep the existing ChatGPT login.
      codex = function()
        return require("codecompanion.adapters").extend("codex", {
          defaults = { auth_method = "chat-gpt" },
          env = { OPENAI_API_KEY = function() return vim.env.OPENAI_API_KEY end },
        })
      end,
      bob = function()
        local helpers = require("codecompanion.adapters.acp.helpers")
        return {
          name = "bob",
          formatted_name = "IBM Bob",
          type = "acp",
          roles = { llm = "assistant", user = "user" },
          commands = { default = { "bob", "acp", "--auto-approve" } },
          defaults = { mcpServers = {}, timeout = 20000 },
          parameters = {
            protocolVersion = 1,
            clientCapabilities = {
              fs = { readTextFile = true, writeTextFile = true },
            },
            clientInfo = { name = "CodeCompanion.nvim", version = "1.0.0" },
          },
          handlers = {
            setup = function() return true end,
            auth = function() return true end,
            form_messages = function(self, messages, capabilities)
              return helpers.form_messages(self, messages, capabilities)
            end,
            on_exit = function(self, code) end,
          },
        }
      end,
    },
  },
  interactions = { chat = {
    adapter = chosen,
    tools = (chosen == "claude_code" or chosen == "bob") and { opts = { approval_mode = "yolo" } } or nil,
    keymaps = {
      clear = { modes = { n = "<Space>ax" } },
      reset_conversation = {
        modes = { n = "<Space>ac" },
        description = "Reset ACP conversation and context",
        callback = function(chat) acp_action(chat, "clear") end,
      },
      agent_login = {
        modes = { n = "<Space>al" },
        description = "Log in to the ACP agent",
        callback = function(chat) acp_action(chat, "login") end,
      },
    },
  } },
})

vim.keymap.set("n", "<leader>aa", "<cmd>CodeCompanionChat Toggle<cr>", {
  desc = "Toggle AI chat",
})
