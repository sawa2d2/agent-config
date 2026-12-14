#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export HOME="$tmp/home" CODEX_HOME="$tmp/codex-config" XDG_CONFIG_HOME="$tmp/config"
mkdir -p "$tmp/bin" "$CODEX_HOME"
export PATH="$tmp/bin:/usr/bin:/bin"
export TEST_LOOKUP_STUB="$root/tests/codex_thread_list_stub.py"
fail() { echo "FAIL: $*" >&2; exit 1; }
cat > "$tmp/bin/codex" <<'CLI'
#!/usr/bin/env bash
if [[ ${1:-} == app-server ]]; then exec python3 "$TEST_LOOKUP_STUB"; fi
printf '%s\n' "$@" > "$CODEX_HOME/argv"
# Hooks must already be refreshed when the underlying CLI starts.
python3 - "$CODEX_HOME/hooks.json" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1])
if p.exists():
    assert '/old/scripts/codex-rtk-hook' not in p.read_text()
PY
CLI
chmod +x "$tmp/bin/codex"
launch() { "${CLI_TEST_BASH:-bash}" "$root/bin/codex" "$@"; }

# Unrelated malformed settings must neither block Codex nor be modified.
mkdir -p "$HOME/.bob/settings" "$HOME/.claude"
for config in "$HOME/.bob/settings/settings.json" "$HOME/.claude/settings.json"; do
  printf '{invalid\n' > "$config"
done

# Status and handoff hooks are registered even without RTK.
launch
python3 - "$CODEX_HOME/hooks.json" <<'PYTEST'
import json, sys
hooks = json.load(open(sys.argv[1]))['hooks']
assert 'PermissionRequest' in hooks and 'Stop' in hooks and 'PreCompact' in hooks
assert any(h['command'].endswith('/agent-approval-marker') for g in hooks['UserPromptSubmit'] for h in g['hooks'])
PYTEST
printf '#!/bin/sh\n' > "$tmp/bin/rtk"
chmod +x "$tmp/bin/rtk"
cat > "$CODEX_HOME/hooks.json" <<'JSON'
{"description":"user metadata","hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"/old/scripts/codex-rtk-hook"},{"type":"command","command":"echo user","timeout":7}]}],"Stop":[{"hooks":[{"type":"command","command":"echo done"}]}]}}
JSON
TEST_LOOKUP_ERROR=1 launch --sandbox read-only
python3 - "$CODEX_HOME/hooks.json" "$HOME/.local/share/agent-config/hooks" <<'PY'
import json, sys
p, root = sys.argv[1:]
d = json.load(open(p))
assert d['description'] == 'user metadata'
assert d['hooks']['Stop'] == [{'hooks': [{'type': 'command', 'command': 'echo done'}]},
    {'hooks': [{'type': 'command', 'command': root + '/agent-tmux-status done'}]}]
assert d['hooks']['PreToolUse'] == [
    {'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'echo user', 'timeout': 7}]},
    {'hooks': [{'type': 'command', 'command': root + '/agent-tmux-status working'}]},
    {'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': root + '/codex-rtk-hook'}]}]
PY
[[ $(cat "$CODEX_HOME/argv") == $'-c\ntui.animations=false\n--no-alt-screen\n--sandbox\nread-only' ]] || fail 'explicit sandbox changed'
# Atomic rewrites replace the inode: verify both bytes and file identity stay stable.
cp "$CODEX_HOME/hooks.json" "$tmp/before.json"
file_identity() { python3 -c 'import os, sys; s = os.stat(sys.argv[1]); print(s.st_ino, s.st_mtime_ns)' "$CODEX_HOME/hooks.json"; }
identity=$(file_identity)
launch -a on-request
cmp -s "$CODEX_HOME/hooks.json" "$tmp/before.json" || fail 'unchanged definitions rewritten'
[[ $(file_identity) == "$identity" ]] || fail 'unchanged file replaced'
[[ $(cat "$CODEX_HOME/argv") == $'-c\ntui.animations=false\n--no-alt-screen\n-a\non-request' ]] || fail 'explicit approval changed'
rm "$tmp/bin/rtk"
launch
python3 - "$CODEX_HOME/hooks.json" "$HOME/.local/share/agent-config/hooks" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
assert d['hooks']['PreToolUse'] == [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'echo user', 'timeout': 7}]},
    {'hooks': [{'type': 'command', 'command': sys.argv[2] + '/agent-tmux-status working'}]}]
assert d['description'] == 'user metadata'
PY
[[ $(cat "$CODEX_HOME/argv") == $'-c\ntui.animations=false\n--no-alt-screen\n--approve-for-me' ]] || fail 'empty history did not start a fresh conversation'
TEST_THREAD_ID=11111111-1111-4111-8111-111111111111 launch
[[ $(cat "$CODEX_HOME/argv") == $'-c\ntui.animations=false\n--no-alt-screen\n--approve-for-me\n-c\nfeatures.worktrees=false\nresume\n11111111-1111-4111-8111-111111111111' ]] || fail 'wrong conversation resumed'
rm "$CODEX_HOME/argv"
if TEST_LOOKUP_ERROR=1 launch 2> "$tmp/error"; then fail 'failed lookup accepted'; fi
[[ ! -e $CODEX_HOME/argv ]] && grep -q 'lookup unavailable' "$tmp/error" || fail 'lookup error hidden'

for config in "$HOME/.bob/settings/settings.json" "$HOME/.claude/settings.json"; do
  [[ $(cat "$config") == '{invalid' ]] || fail 'unrelated settings modified'
done

# Malformed configuration must fail visibly before starting the CLI.
printf '{invalid\n' > "$CODEX_HOME/hooks.json"
if launch > "$tmp/out" 2> "$tmp/error"; then fail 'invalid hooks accepted'; fi
[[ -s $tmp/error && ! -e $CODEX_HOME/argv ]] || fail 'refresh error hidden'
[[ $(cat "$CODEX_HOME/hooks.json") == '{invalid' ]] || fail 'invalid hooks overwritten'
echo 'PASS: Codex startup refreshes hooks safely'
