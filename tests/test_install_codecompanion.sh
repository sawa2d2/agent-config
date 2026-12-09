#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export XDG_DATA_HOME="$tmp/data with spaces" XDG_CONFIG_HOME="$tmp/config"
export XDG_STATE_HOME="$tmp/state" XDG_CACHE_HOME="$tmp/cache"
export TEST_LOG="$tmp/git.log" TEST_FAIL="$tmp/fail"
installer_bash=${CODECOMPANION_TEST_BASH:-bash}
packages="$XDG_DATA_HOME/nvim/site/pack/agent-config/start"
fail() { echo "FAIL: $*" >&2; exit 1; }
run() { "$installer_bash" "$root/scripts/install-codecompanion"; }

# Only GitHub transport is a fixture; invoke the normal script entry point.
mkdir -p "$tmp/bin" "$packages/unrelated" "$XDG_CONFIG_HOME/nvim/plugin"
printf 'keep\n' > "$packages/unrelated/marker"
printf 'existing ACP config\n' > "$XDG_CONFIG_HOME/nvim/plugin/agent-acp.lua"
cat > "$tmp/bin/git" <<'GIT'
#!/usr/bin/env bash
set -eu
printf '%s\n' "$*" >> "$TEST_LOG"
[[ $1 == clone && $2 == --depth && $3 == 1 && $4 == --branch ]] || exit 90
case $5:$6 in
  v19.27.0:https://github.com/olimorris/codecompanion.nvim.git) ;;
  master:https://github.com/nvim-lua/plenary.nvim.git) ;;
  *) exit 91 ;;
esac
mkdir -p "$7"
printf '%s\n' "$5" > "$7/version"
if [[ $6 == */plenary.nvim.git && -e $TEST_FAIL ]]; then exit 42; fi
GIT
chmod +x "$tmp/bin/git"
export PATH="$tmp/bin:$PATH"

# Interrupted dependency installation leaves the first completed package usable.
touch "$TEST_FAIL"
if run > "$tmp/output" 2>&1; then fail 'failed clone reported success'; fi
[[ -f "$packages/codecompanion-nvim/version" ]] || fail 'first plugin missing'
[[ ! -e "$packages/plenary-nvim" ]] || fail 'partial dependency published'
[[ $(cat "$packages/codecompanion-nvim/version") == v19.27.0 ]] || fail 'wrong release'
rm "$TEST_FAIL"
run > "$tmp/output" 2>&1
[[ $(cat "$packages/plenary-nvim/version") == master ]] || fail 'rerun did not finish'
[[ $(wc -l < "$TEST_LOG") -eq 3 ]] || fail 'rerun replaced first plugin'
run > "$tmp/output" 2>&1
[[ $(wc -l < "$TEST_LOG") -eq 3 ]] || fail 'rerun fetched existing plugins'
[[ $(cat "$packages/unrelated/marker") == keep ]] || fail 'unrelated plugin changed'
[[ $(cat "$XDG_CONFIG_HOME/nvim/plugin/agent-acp.lua") == 'existing ACP config' ]] || fail 'ACP config changed'
[[ -z $(find "$packages" -maxdepth 1 -name '.install-codecompanion.*' -print) ]] || fail 'staging leaked'

# Preserve externally managed packages, including dangling Nix symlinks.
export XDG_DATA_HOME="$tmp/existing"
packages="$XDG_DATA_HOME/nvim/site/pack/agent-config/start"
mkdir -p "$packages/codecompanion-nvim"
printf 'user package\n' > "$packages/codecompanion-nvim/marker"
ln -s "$tmp/missing-nix-output" "$packages/plenary-nvim"
run > "$tmp/output" 2>&1
[[ $(cat "$packages/codecompanion-nvim/marker") == 'user package' ]] || fail 'existing package overwritten'
[[ $(readlink "$packages/plenary-nvim") == "$tmp/missing-nix-output" ]] || fail 'symlink replaced'
[[ $(wc -l < "$TEST_LOG") -eq 3 ]] || fail 'existing packages fetched'
echo 'PASS: install-codecompanion (Git transport fixture)'
