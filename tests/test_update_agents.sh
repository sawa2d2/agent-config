#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/repo/bin" "$tmp/repo/scripts" "$tmp/mock" "$tmp/home" "$tmp/downloads"
cp "$root"/bin/update-* "$tmp/repo/bin/"
cp "$root/scripts/agent-update-check" "$tmp/repo/scripts/"
ln -s "$tmp/repo/bin" "$tmp/alias"
export TEST_ROOT="$tmp" HOME="$tmp/home" TMPDIR="$tmp/downloads"
# An isolated PATH prevents any installed agent or network command from running.
for cmd in bash sh dirname mktemp rm env python3; do
  ln -s "$(command -v "$cmd")" "$tmp/mock/$cmd"
done
for tool in bob claude codex; do
  cat > "$tmp/repo/bin/$tool" <<'WRAPPER'
#!/usr/bin/env bash
printf 'wrapper invoked\n' >> "$TEST_ROOT/forbidden"
exit 99
WRAPPER
  chmod +x "$tmp/repo/bin/$tool"
done
# Pin env bash too, so both the updater and its fixtures run under Bash 3.2.
if [[ -n ${UPDATE_TEST_BASH:-} ]]; then
  rm "$tmp/mock/bash"
  ln -s "$UPDATE_TEST_BASH" "$tmp/mock/bash"
fi
cat > "$tmp/mock/claude" <<'CLAUDE'
#!/usr/bin/env bash
if [[ $1 == --version ]]; then
  printf '%s (Claude Code)\n' "${CURRENT_VERSION:-2.1.0}"
  exit "${VERSION_STATUS:-0}"
fi
printf '%s\n' "$@" > "$TEST_ROOT/claude-args"
printf '%s\n' "$PATH" > "$TEST_ROOT/path"
exit "${MOCK_STATUS:-0}"
CLAUDE
cat > "$tmp/mock/curl" <<'CURL'
#!/usr/bin/env bash
set -euo pipefail
[[ $1 == -fsSL ]]
printf '%s\n' "$2" >> "$TEST_ROOT/requests"
if [[ $# == 2 ]]; then
  [[ ${CHECK_STATUS:-0} == 0 ]] || exit "$CHECK_STATUS"
  if [[ -n ${CHECK_BODY:-} ]]; then
    printf '%s' "$CHECK_BODY"
  else
    case "$2" in
      https://registry.npmjs.org/@ibm/bob/latest) printf '{"version":"%s"}' "${LATEST_VERSION:-2.1.0}" ;;
      https://releases.openai.com/codex/channels/latest|https://api.github.com/repos/openai/codex/releases/latest|https://releases.openai.com/codex/releases/0.100.0/release.json|https://api.github.com/repos/openai/codex/releases/tags/rust-v0.100.0) printf '{"tag_name":"rust-v%s"}' "${LATEST_VERSION:-2.1.0}" ;;
      https://downloads.claude.ai/claude-code-releases/latest) printf '%s' "${LATEST_VERSION:-2.1.0}" ;;
      *) exit 99 ;;
    esac
  fi
  exit 0
fi
[[ $# == 4 && $3 == -o ]]
printf '%s\n' "$2" > "$TEST_ROOT/url"
printf '%s\n' "$4" > "$TEST_ROOT/temp-file"
# Even a failed download leaves an executable fragment: it must not run.
printf '%s\n' 'printf "ran\n" > "$TEST_ROOT/installer"' 'printf "%s\n" "$PATH" > "$TEST_ROOT/path"' 'exit "${INSTALLER_STATUS:-0}"' > "$4"
exit "${MOCK_STATUS:-0}"
CURL
chmod +x "$tmp/mock/claude" "$tmp/mock/curl"
export PATH="$tmp/repo/bin:$tmp/alias:$tmp/mock"

expect_status() {
  local expected=$1 actual=0
  shift
  "$@" > "$tmp/output" 2>&1 || actual=$?
  [[ $actual == "$expected" ]] || {
    printf 'Expected status %s, got %s: %s\n' "$expected" "$actual" "$*" >&2
    /bin/cat "$tmp/output" >&2
    exit 1
  }
}
assert_clean_path() {
  local actual
  actual=$(/bin/cat "$tmp/path")
  [[ $actual == "$tmp/mock" ]]
  [[ ! -e "$tmp/forbidden" ]]
}
for tool in bob claude codex; do
  script="$tmp/repo/bin/update-$tool"
  [[ -x $script ]]
  expect_status 0 "$script" --help
  expect_status 2 "$script" unexpected
  expect_status 2 "$script" --help extra
  [[ ! -e "$tmp/url" && ! -e "$tmp/claude-args" ]]
done

for tool in bob codex; do
  script="$tmp/repo/bin/update-$tool"
  expect_status 0 "$script"
  [[ -f "$tmp/installer" ]]
  url=$(/bin/cat "$tmp/url")
  if [[ $tool == bob ]]; then
    [[ $url == https://bob.ibm.com/download/bobshell.sh ]]
  else
    [[ $url == https://chatgpt.com/codex/install.sh ]]
  fi
  assert_clean_path
  [[ ! -e $(/bin/cat "$tmp/temp-file") ]]
  rm "$tmp/installer"
  expect_status 23 env MOCK_STATUS=23 "$script"
  [[ ! -e "$tmp/installer" && ! -e $(/bin/cat "$tmp/temp-file") ]]
  expect_status 42 env INSTALLER_STATUS=42 "$script"
  [[ ! -e $(/bin/cat "$tmp/temp-file") ]]
  rm "$tmp/installer"
done
# A CLI version check must bypass the wrappers, including a symlinked PATH entry.
for tool in bob codex; do
  /bin/cat > "$tmp/mock/$tool" <<'CLI'
#!/usr/bin/env bash
[[ $1 == --version ]] || exit 99
printf '%s\n' "$PATH" > "$TEST_ROOT/path"
case "${0##*/}" in
  bob) printf '%s\ncommit: abc123\n' "${CURRENT_VERSION:-2.1.0}" ;;
  codex) printf 'codex-cli %s\n' "${CURRENT_VERSION:-2.1.0}" ;;
esac
exit "${VERSION_STATUS:-0}"
CLI
  /bin/chmod +x "$tmp/mock/$tool"
done
for tool in bob codex claude; do
  script="$tmp/repo/bin/update-$tool"
  for current in 2.1.0 2.10.0 3.0.0 2.1.0+build 3.0.0-beta.1; do
    rm -f "$tmp/requests" "$tmp/claude-args" "$tmp/installer"
    expect_status 0 env CURRENT_VERSION="$current" "$script"
    [[ ! -e "$tmp/installer" && ! -e "$tmp/claude-args" ]]
    [[ $(/usr/bin/wc -l < "$tmp/requests") -eq 1 ]]
    /bin/grep -q 'already up to date' "$tmp/output"
  done
  for current in 2.0.9 2.1.0-beta.1; do
    expect_status 0 env CURRENT_VERSION="$current" "$script"
    if [[ $tool == claude ]]; then
      [[ $(/bin/cat "$tmp/claude-args") == $'install\nlatest' ]]
    else
      [[ -e "$tmp/installer" ]]
    fi
    assert_clean_path
    rm -f "$tmp/installer" "$tmp/claude-args"
  done
  expect_status 23 env CHECK_STATUS=23 "$script"
  [[ ! -e "$tmp/installer" && ! -e "$tmp/claude-args" ]]
  for body in '<html>error</html>' '{}' '{"version":"bad","tag_name":"bad"}'; do
    expect_status 1 env CHECK_BODY="$body" "$script"
    [[ ! -e "$tmp/installer" && ! -e "$tmp/claude-args" ]]
  done
  expect_status 37 env VERSION_STATUS=37 "$script"
  expect_status 1 env CURRENT_VERSION=unparseable "$script"
  [[ ! -e "$tmp/installer" && ! -e "$tmp/claude-args" ]]
done
# Compare prerelease identifiers numerically, without downgrading a newer preview.
for tool in bob codex claude; do
  expect_status 0 env CURRENT_VERSION=2.1.0-beta.11 LATEST_VERSION=2.1.0-beta.10 "$tmp/repo/bin/update-$tool"
  [[ ! -e "$tmp/installer" && ! -e "$tmp/claude-args" ]]
done
# Preserve explicit vendor source/release overrides for Codex.
rm -f "$tmp/requests"
expect_status 0 env CODEX_INSTALLER_USE_RELEASES_OPENAI_COM=false "$tmp/repo/bin/update-codex"
[[ $(/bin/cat "$tmp/requests") == https://api.github.com/repos/openai/codex/releases/latest ]]
for release in 0.100.0 v0.100.0 rust-v0.100.0; do
  rm -f "$tmp/requests"
  expect_status 0 env CODEX_RELEASE="$release" LATEST_VERSION=0.100.0 "$tmp/repo/bin/update-codex"
  [[ ! -e "$tmp/installer" ]]
  [[ $(/bin/cat "$tmp/requests") == https://releases.openai.com/codex/releases/0.100.0/release.json ]]
done
expect_status 0 env CODEX_RELEASE=0.100.0 CODEX_INSTALLER_USE_RELEASES_OPENAI_COM=false LATEST_VERSION=0.100.0 "$tmp/repo/bin/update-codex"
[[ ! -e "$tmp/installer" ]]
expect_status 37 env CURRENT_VERSION=2.0.0 MOCK_STATUS=37 "$tmp/repo/bin/update-claude"
rm "$tmp/mock/python3"
for tool in bob codex claude; do
  expect_status 127 "$tmp/repo/bin/update-$tool"
done
rm "$tmp/mock/claude"
expect_status 127 "$tmp/repo/bin/update-claude"
rm "$tmp/mock/curl"
for tool in bob claude codex; do
  expect_status 127 "$tmp/repo/bin/update-$tool"
done
[[ ! -e "$tmp/forbidden" ]]
[[ -z $(/bin/ls -A "$tmp/home") ]]
printf 'PASS: update commands, latest skips, outdated paths, wrapper exclusion, usage, missing dependencies, failures and cleanup\n'
