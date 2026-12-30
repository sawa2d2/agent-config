#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export HOME="$tmp/home"
export CODEX_HOME="$tmp/codex"
config="$CODEX_HOME/config.toml"
install_privacy() { bash "$root/scripts/install-codex-privacy" >/dev/null; }
check() {
  grep -q '^check_for_update_on_startup = false$' "$config"
  grep -q '^apps = false$' "$config"
  grep -q '^remote_plugin = false$' "$config"
  grep -q '^enabled = false$' "$config"
  grep -q '^exporter = "none"$' "$config"
  grep -q '^metrics_exporter = "none"$' "$config"
  grep -q '^trace_exporter = "none"$' "$config"
  grep -q '^log_user_prompt = false$' "$config"
}

install_privacy
check
cp "$config" "$tmp/expected"
install_privacy
cmp "$tmp/expected" "$config"
cat > "$config" <<'TOML'
model = "test"
check_for_update_on_startup = true
# [feedback]
[analytics] # preserve this comment
enabled = true # previously enabled
[otel]
metrics_exporter = "statsig"
log_user_prompt = true
environment = "local"
[features]
apps = true
remote_plugin = true
multi_agent = true
[tui]
theme = "custom"
TOML
chmod 600 "$config"
install_privacy
check
grep -q '^enabled = false # previously enabled$' "$config"
grep -q '^environment = "local"$' "$config"
grep -q '^theme = "custom"$' "$config"
grep -q '^multi_agent = true$' "$config"
[[ $(stat -c %a "$config" 2>/dev/null || stat -f %Lp "$config") == 600 ]]
cp "$config" "$tmp/expected"
install_privacy
cmp "$tmp/expected" "$config"

# Root dotted keys, quoted names and privacy-looking text in a multiline string.
cat > "$config" <<'TOML'
"analytics"."enabled" = true
otel.log_user_prompt = true
features.apps = true
instructions = """
[feedback]
enabled = true
"""
[tui]
theme = "custom"
TOML
install_privacy
grep -q '^"analytics"."enabled" = false$' "$config"
grep -q '^otel.log_user_prompt = false$' "$config"
grep -q '^otel.metrics_exporter = "none"$' "$config"
grep -q '^features.apps = false$' "$config"
grep -q '^features.remote_plugin = false$' "$config"
grep -q '^enabled = true$' "$config" # only the instruction example
cp "$config" "$tmp/expected"
install_privacy
cmp "$tmp/expected" "$config"

# Preserve a symlink and refuse structured exporter configuration untouched.
mv "$config" "$tmp/target.toml"
ln -s "$tmp/target.toml" "$config"
printf '[otel]\nexporter = "otlp-http"\n' > "$tmp/target.toml"
install_privacy
[[ -L "$config" ]]
check
printf '[otel]\nexporter = { otlp-http = { endpoint = "https://example.invalid" } }\n' > "$tmp/target.toml"
cp "$config" "$tmp/expected"
if install_privacy 2>/dev/null; then
  echo 'FAIL: structured exporter silently discarded' >&2
  exit 1
fi
cmp "$tmp/expected" "$config"

echo 'PASS: Codex privacy settings'
