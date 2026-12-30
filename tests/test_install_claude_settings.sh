#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export HOME="$tmp/home"
unset CLAUDE_CONFIG_DIR
export XDG_CONFIG_HOME="$HOME/.config"
mkdir -p "$HOME/.claude" "$XDG_CONFIG_HOME/dotfiles"
printf '%s\n' violet > "$XDG_CONFIG_HOME/dotfiles/theme"
printf '%s\n' '{"permissions":{"allow":["Read"],"deny":["Bash(rm *)","Artifact"]},"theme":"dark"}' > "$HOME/.claude/settings.json"

bash "$root/scripts/install-claude-settings"
python3 - <<'PY'
import json
from pathlib import Path
home = Path.home()
theme = json.loads((home / ".claude/themes/agent-config-selected.json").read_text())
settings = json.loads((home / ".claude/settings.json").read_text())
assert theme["overrides"]["userMessageBackground"].startswith("#")
assert theme["overrides"]["userMessageBackground"] != "#b1a5e5"
assert "text" not in theme["overrides"]
assert settings["theme"] == "custom:agent-config-selected"
assert settings["permissions"]["allow"] == ["Read"]
assert settings["tui"] == "default"
assert settings["autoCompactWindow"] == 100000
assert settings["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "sonnet"
assert {key: settings["env"][key] for key in (
    "DO_NOT_TRACK", "DISABLE_TELEMETRY", "DISABLE_ERROR_REPORTING",
    "DISABLE_FEEDBACK_COMMAND", "CLAUDE_CODE_ENABLE_TELEMETRY",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "CLAUDE_CODE_DISABLE_FEATURE_FLAGS",
    "CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY", "CLAUDE_CODE_ENABLE_FEEDBACK_SURVEY_FOR_OTEL",
    "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS", "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL",
    "DISABLE_AUTOUPDATER", "FORCE_AUTOUPDATE_PLUGINS",
    "OTEL_METRICS_EXPORTER", "OTEL_LOGS_EXPORTER", "OTEL_TRACES_EXPORTER",
    "OTEL_LOG_USER_PROMPTS", "OTEL_LOG_ASSISTANT_RESPONSES", "OTEL_LOG_RAW_API_BODIES",
    "OTEL_LOG_TOOL_CONTENT", "OTEL_LOG_TOOL_DETAILS", "OTEL_LOG_MANAGED_SETTINGS",
)} == {
    "DO_NOT_TRACK": "1", "DISABLE_TELEMETRY": "1", "DISABLE_ERROR_REPORTING": "1",
    "DISABLE_FEEDBACK_COMMAND": "1", "CLAUDE_CODE_ENABLE_TELEMETRY": "0",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "CLAUDE_CODE_DISABLE_FEATURE_FLAGS": "1",
    "CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY": "1", "CLAUDE_CODE_ENABLE_FEEDBACK_SURVEY_FOR_OTEL": "0",
    "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS": "1", "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
    "DISABLE_AUTOUPDATER": "1", "FORCE_AUTOUPDATE_PLUGINS": "0",
    "OTEL_METRICS_EXPORTER": "none", "OTEL_LOGS_EXPORTER": "none", "OTEL_TRACES_EXPORTER": "none",
    "OTEL_LOG_USER_PROMPTS": "0", "OTEL_LOG_ASSISTANT_RESPONSES": "0", "OTEL_LOG_RAW_API_BODIES": "0",
    "OTEL_LOG_TOOL_CONTENT": "0", "OTEL_LOG_TOOL_DETAILS": "0", "OTEL_LOG_MANAGED_SETTINGS": "0",
}
assert "DISABLE_UPDATES" not in settings["env"]
assert settings["skillOverrides"]["docx"] == "user-invocable-only"
assert settings["skillOverrides"]["artifact-design"] == "user-invocable-only"
assert settings["skillOverrides"]["anthropic-skills:docs"] == "user-invocable-only"
assert settings["disableClaudeAiConnectors"] is True
# Existing deny rules are kept and Artifact is not duplicated.
assert settings["permissions"]["deny"] == ["Bash(rm *)", "Artifact", "ArtifactComments", "ArtifactData", "WebFetch"]
assert settings["skillOverrides"]["plugin-authoring"] == "user-invocable-only"
PY

# The previous managed defaults move to the new one.
for old in 120000 200000; do
OLD_COMPACTION_WINDOW="$old" python3 - <<'PY'
import json, os
from pathlib import Path
path = Path.home() / ".claude/settings.json"
settings = json.loads(path.read_text())
settings["autoCompactWindow"] = int(os.environ["OLD_COMPACTION_WINDOW"])
path.write_text(json.dumps(settings))
PY
bash "$root/scripts/install-claude-settings" > /dev/null
python3 -c 'import json, pathlib; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["autoCompactWindow"] == 100000'

done

# An explicit renderer choice (for example via /tui fullscreen) and compact window are preserved.
python3 - <<'PY'
import json
from pathlib import Path
path = Path.home() / ".claude/settings.json"
settings = json.loads(path.read_text())
settings["tui"] = "fullscreen"
settings["autoCompactWindow"] = "auto"
settings["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] = "haiku"
settings["env"]["CLAUDE_CODE_ENABLE_TELEMETRY"] = "1"
settings["env"]["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = ""
settings["env"]["FORCE_AUTOUPDATE_PLUGINS"] = "1"
settings["env"]["OTEL_LOGS_EXPORTER"] = "otlp"
settings["skillOverrides"]["docx"] = "on"
settings["disableClaudeAiConnectors"] = False
settings["skillOverrides"]["plugin-authoring"] = "on"
path.write_text(json.dumps(settings))
PY
bash "$root/scripts/install-claude-settings" > /dev/null
python3 -c 'import json, pathlib; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["tui"] == "fullscreen"'
python3 -c 'import json, pathlib; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["autoCompactWindow"] == "auto"'
python3 -c 'import json, pathlib; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "haiku"; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["env"]["CLAUDE_CODE_ENABLE_TELEMETRY"] == "0"; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["env"]["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["env"]["FORCE_AUTOUPDATE_PLUGINS"] == "0"; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["env"]["OTEL_LOGS_EXPORTER"] == "none"'
python3 -c 'import json, pathlib; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["skillOverrides"]["docx"] == "on"'
python3 -c 'import json, pathlib; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["disableClaudeAiConnectors"] is True'
python3 -c 'import json, pathlib; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["permissions"]["deny"].count("ArtifactData") == 1; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["permissions"]["deny"].count("WebFetch") == 1'
python3 -c 'import json, pathlib; assert json.loads((pathlib.Path.home()/".claude/settings.json").read_text())["skillOverrides"]["plugin-authoring"] == "on"'

# Idempotence and theme change.
bash "$root/scripts/install-claude-settings" > /dev/null
old=$(python3 -c 'import json, pathlib; print(json.loads((pathlib.Path.home()/".claude/themes/agent-config-selected.json").read_text())["overrides"]["userMessageBackground"])')
printf '%s\n' orange > "$XDG_CONFIG_HOME/dotfiles/theme"
bash "$root/scripts/install-claude-settings" > /dev/null
new=$(python3 -c 'import json, pathlib; print(json.loads((pathlib.Path.home()/".claude/themes/agent-config-selected.json").read_text())["overrides"]["userMessageBackground"])')
[[ $old != "$new" ]]

# Every palette must result in a distinct, hue-specific dark background.
declare -A expected=(
  [teal]='#548687'
  [violet]='#5d5487'
  [orange]='#876d54'
  [blue]='#547087'
  [red]='#875457'
  [green]='#54876e'
)
for variant in teal violet orange blue red green; do
  printf '%s\n' "$variant" > "$XDG_CONFIG_HOME/dotfiles/theme"
  bash "$root/scripts/install-claude-settings" > /dev/null
  actual=$(python3 -c 'import json, pathlib; print(json.loads((pathlib.Path.home()/".claude/themes/agent-config-selected.json").read_text())["overrides"]["userMessageBackground"])')
  [[ "$actual" == "${expected[$variant]}" ]] || {
    echo "FAIL: $variant background was $actual, expected ${expected[$variant]}" >&2
    exit 1
  }
done

# Apply privacy settings to an explicit Claude config directory.
CLAUDE_CONFIG_DIR="$tmp/custom-claude" bash "$root/scripts/install-claude-settings" >/dev/null
python3 - "$tmp/custom-claude/settings.json" <<'PYTHON'
import json, sys
with open(sys.argv[1]) as f:
    settings = json.load(f)
assert settings["env"]["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
assert "WebFetch" in settings["permissions"]["deny"]
PYTHON

# Unknown palette must not change either file.
printf '%s\n' invalid > "$XDG_CONFIG_HOME/dotfiles/theme"
if bash "$root/scripts/install-claude-settings" > /dev/null 2>&1; then
  echo 'FAIL: invalid palette accepted' >&2
  exit 1
fi

# Refuse to overwrite unrelated theme with the reserved name.
printf '%s\n' teal > "$XDG_CONFIG_HOME/dotfiles/theme"
printf '%s\n' '{"name":"Personal"}' > "$HOME/.claude/themes/agent-config-selected.json"
if bash "$root/scripts/install-claude-settings" > /dev/null 2>&1; then
  echo 'FAIL: unmanaged theme overwritten' >&2
  exit 1
fi
grep -q Personal "$HOME/.claude/themes/agent-config-selected.json"

echo 'PASS: Claude theme palette, contrast, default renderer, compact window, subagent model, skill overrides, claude.ai connectors, Artifact deny rules, settings preservation, and safety'
