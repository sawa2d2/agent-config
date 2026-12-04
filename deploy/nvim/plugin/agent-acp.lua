-- Optional ACP client configuration, maintained by agent-config.
-- Requires CodeCompanion.nvim and its documented dependencies.
if vim.fn.has("nvim-0.11") == 0 then
  return
end

-- Choose explicitly at launch; claude is the public alias for claude_code.
local chosen = vim.env.AGENT_CONFIG_ACP_AGENT
if chosen == "claude" then chosen = "claude_code" end
if chosen ~= "bob" and chosen ~= "claude_code" and chosen ~= "codex" then
  vim.notify("agent-config: set AGENT_CONFIG_ACP_AGENT={codex|claude|bob} before launching Neovim", vim.log.levels.WARN)
  return
end

local ok, codecompanion = pcall(require, "codecompanion")
if not ok then
  return
end

codecompanion.setup({
  adapters = {
    acp = {
      -- Claude uses CodeCompanion's upstream preset.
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
          commands = { default = { "bob", "acp" } },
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
  interactions = { chat = { adapter = chosen } },
})

vim.keymap.set("n", "<leader>a", "<cmd>CodeCompanionChat Toggle<cr>", {
  desc = "Toggle AI chat",
})
