#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export HOME="$tmp/home" CODEX_HOME="$tmp/codex"
export XDG_CONFIG_HOME="$tmp/config" XDG_DATA_HOME="$tmp/data" XDG_STATE_HOME="$tmp/state" XDG_CACHE_HOME="$tmp/cache"
mkdir -p "$HOME"

bash "$root/scripts/install-nvim-acp" > /dev/null
destination="$HOME/.config/nvim/plugin/agent-acp.lua"
[[ $(readlink "$destination") == "$root/deploy/nvim/plugin/agent-acp.lua" ]]
bash "$root/scripts/install-nvim-acp" > /dev/null
rm "$destination"
printf 'user config\n' > "$destination"
if bash "$root/scripts/install-nvim-acp" > /dev/null 2>&1; then
  echo 'FAIL: overwrote user config' >&2
  exit 1
fi
[[ $(cat "$destination") == 'user config' ]]

command -v nvim > /dev/null || { echo 'SKIP: nvim configuration checks (nvim unavailable)'; exit 0; }
cat > "$tmp/check.lua" <<'LUA'
local source = assert(vim.env.ACP_SOURCE)
vim.opt.runtimepath:prepend(vim.fn.fnamemodify(source, ":h:h"))
vim.g.mapleader = " "
local captured, messages
package.loaded.codecompanion = { setup = function(config) captured = config end }
vim.notify = function(message) table.insert(messages, message) end
vim.fn.executable = function() error("Agent availability must not select an adapter") end
local function check(choice, expected)
  captured, messages = nil, {}
  pcall(vim.keymap.del, "n", "<leader>aa")
  vim.env.AGENT_CONFIG_ACP_PLANNER_MODEL = choice
  dofile(source)
  if not expected then
    assert(captured == nil, "must not configure an agent: " .. tostring(choice))
    assert(#messages == 1 and messages[1]:find("set AGENT_CONFIG_ACP_PLANNER_MODEL={codex|claude|bob}", 1, true))
    assert(vim.fn.maparg("<leader>aa", "n") == "", "must not map chat without an agent")
    -- The cockpit must reject before loading/resolving CodeCompanion's default,
    -- even when the plugin configuration was not loaded or the workspace is bad.
    package.loaded.codecompanion = nil
    package.preload.codecompanion = function() error("must not load a default agent") end
    vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE = "/nonexistent-cockpit-workspace"
    local cockpit = dofile(assert(vim.env.ACP_COCKPIT))
    assert(cockpit.open() == nil)
    assert(#messages == 2 and messages[2]:find("set AGENT_CONFIG_ACP_PLANNER_MODEL={codex|claude|bob}", 1, true))
    package.preload.codecompanion = nil
    package.loaded.codecompanion = { setup = function(config) captured = config end }
    return
  end
  assert(captured.interactions.chat.adapter == expected, "wrong selection: " .. tostring(choice))
  local approval_mode = vim.tbl_get(captured, "interactions", "chat", "tools", "opts", "approval_mode")
  local expected_modes = { claude_code = "yolo", bob = "yolo" }
  assert(approval_mode == expected_modes[expected],
    "unexpected approval_mode for " .. expected .. ": " .. tostring(approval_mode))
  assert(#messages == 0)
  local bob = captured.adapters.acp.bob()
  assert(vim.deep_equal(bob.commands.default, { "bob", "acp", "--auto-approve" }))
  assert(vim.fn.maparg("<leader>aa", "n"):find("CodeCompanionChat Toggle", 1, true))
end
package.loaded["codecompanion.adapters.acp.helpers"] = {}
package.loaded["codecompanion.adapters"] = {
  extend = function(name, opts) return { name = name, opts = opts } end,
}
-- Codex must keep the ChatGPT login instead of logging in with a placeholder key.
vim.env.OPENAI_API_KEY = nil
check("codex", "codex")
local codex = captured.adapters.acp.codex()
assert(codex.name == "codex" and codex.opts.defaults.auth_method == "chat-gpt")
assert(codex.opts.env.OPENAI_API_KEY() == nil)
vim.env.AGENT_CONFIG_ACP_AGENT = "codex" -- retired setting is ignored
check(nil, "bob")
check("", "bob")
check("codex:")
check("claude:sonnet", "claude_code")
check("codex:configured", "codex")
check("invalid")
check("codex", "codex")
check("claude", "claude_code")
check("claude_code", "claude_code")
check("bob", "bob")
local toggles = 0
vim.api.nvim_create_user_command("CodeCompanionChat", function(opts)
  assert(opts.args == "Toggle")
  toggles = toggles + 1
end, { nargs = 1 })
local function keys(s)
  vim.api.nvim_feedkeys(vim.api.nvim_replace_termcodes(s, true, false, true), "xt", false)
end
keys("<Space>a")
assert(toggles == 0, "Partial <Space>a must not toggle chat")
keys("<Space>aa")
assert(toggles == 1, "Complete <Space>aa must toggle chat once")
LUA
ACP_SOURCE="$root/deploy/nvim/plugin/agent-acp.lua" ACP_COCKPIT="$root/deploy/nvim/lua/agent_config_delegate.lua" nvim --headless -u NONE -i NONE -l "$tmp/check.lua"
echo 'PASS: Neovim ACP selection and isolated installation'
