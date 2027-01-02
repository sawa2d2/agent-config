#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'tmux -S "$tmp/socket" kill-server 2>/dev/null || true; rm -rf "$tmp"' EXIT
unset TMUX TMUX_PANE
export HOME=$tmp TEST_ROOT=$tmp PATH="$tmp:$root/bin:$PATH"
ln -s "$root/tests/fixture-worker-acp" "$tmp/claude-agent-acp"
cat > "$tmp/gwt-path" <<'EOF'
#!/bin/sh
git worktree add -qb "$2" "$TEST_ROOT/$2" && echo "$TEST_ROOT/$2"
EOF
chmod +x "$tmp/gwt-path"
git init -q "$tmp/repo"
cd "$tmp/repo"
git -c user.name=t -c user.email=t@example.org commit -q --allow-empty -m init
[[ $(agent-list | wc -l) -eq 1 ]]
agent-delegate alpha hold
if agent-delegate alpha duplicate 2>/dev/null; then exit 1; fi
wait_for_text() {
  for _ in {1..100}; do
    if grep -q "$1" "$2" 2>/dev/null; then return; fi
    sleep .05
  done
  echo "missing $1"; return 1
}
tmux -S "$tmp/socket" -f /dev/null new-session -d -s isolated 'sleep 60'
pane=$(tmux -S "$tmp/socket" new-window -P -F '#{pane_id}' "$root/bin/agent-attach" alpha)
for _ in {1..80}; do
  tmux -S "$tmp/socket" capture-pane -pt "$pane" > "$tmp/view"
  if grep -q working "$tmp/view"; then break; fi
  sleep .05
done
grep -q working "$tmp/view"
tmux -S "$tmp/socket" send-keys -t "$pane" first Enter
for _ in {1..80}; do
  tmux -S "$tmp/socket" capture-pane -pt "$pane" | grep -q queued && break
  sleep .05
done
tmux -S "$tmp/socket" kill-pane -t "$pane"
(cd "$tmp/alpha" && agent-list) > "$tmp/list"
grep -Eq '^alpha +claude +busy +[0-9]{4}-' "$tmp/list"
PYTHONPATH="$root/lib" python3 - <<'PYTEST'
import branch_worker
try:
    branch_worker.contact(branch_worker.lookup("alpha"), 'duplicate', idle=True)
except branch_worker.Rejected as error:
    assert 'busy' in str(error)
else:
    raise AssertionError("idle-only send accepted while busy")
PYTEST
agent-send --branch alpha second
[[ $(wc -l < "$tmp/turns") -eq 1 ]]
touch "$tmp/release"
printf 'third\n' | agent-attach alpha > "$tmp/out"
wait_for_text 'third' "$tmp/turns"
for _ in {1..50}; do
  agent-attach alpha </dev/null > "$tmp/history"
  if grep -q 'reply third' "$tmp/history"; then break; fi
  sleep .05
done
grep -q working "$tmp/history"
grep -q 'reply third' "$tmp/history"
agent-list | grep -Eq '^alpha +claude +idle '
jq -se 'map(.prompt)==["hold","first","second","third"] and (map(.session)|unique|length)==1' "$tmp/turns" >/dev/null
PYTHONPATH="$root/lib" python3 - <<'PYTEST'
import branch_worker
target = branch_worker.lookup("alpha")
try:
    branch_worker.contact(dict(target, session='wrong'), 'misdirected')
except ValueError as error:
    assert 'replaced' in str(error)
else:
    raise AssertionError("stale session accepted")
PYTEST
git -C "$tmp/alpha" switch -qc changed
if agent-send --branch alpha wrong; then exit 1; fi
[[ $(wc -l < "$tmp/turns") -eq 4 ]]

# A delegate-created pane is only a view. A waiting permission survives closure.
source_pane=$(tmux -S "$tmp/socket" display-message -p -t isolated '#{pane_id}')
TMUX="$tmp/socket,0,0" TMUX_PANE="$source_pane" agent-delegate beta permission
pane=$(tmux -S "$tmp/socket" display-message -p -t isolated:beta '#{pane_id}')
for _ in {1..80}; do
  tmux -S "$tmp/socket" capture-pane -pt "$pane" > "$tmp/view"
  if grep -q '/permission 72-0' "$tmp/view"; then break; fi
  sleep .05
done
grep -q '/permission 72-0' "$tmp/view"
tmux -S "$tmp/socket" kill-pane -t "$pane"
agent-list > "$tmp/list"
[[ $(wc -l < "$tmp/list") -eq 3 ]]
grep -Eq '^alpha +claude +unavailable ' "$tmp/list"
grep -Eq '^beta +claude +permission ' "$tmp/list"
agent-send --branch beta waiting
if printf '/permission 73-0\n' | agent-attach beta > /dev/null; then exit 1; fi
[[ $(wc -l < "$tmp/turns") -eq 5 ]]
printf '/permission 72-0\n' | agent-attach beta > "$tmp/reconnected"
grep -q 'Permission requested' "$tmp/reconnected"
wait_for_text 'waiting' "$tmp/turns"
if printf '/permission 72-0\n' | agent-attach beta > /dev/null; then exit 1; fi
jq -se 'map(.prompt)[4:]==["permission","waiting"] and (map(.session)|unique|length)==2' "$tmp/turns" >/dev/null
mv "$tmp/alpha" "$tmp/moved"
for _ in {1..30}; do
  agent-list > "$tmp/list"
  if grep -Eq '^alpha +claude +offline +-$' "$tmp/list"; then break; fi
  sleep .1
done
grep -Eq '^alpha +claude +offline +-$' "$tmp/list"
grep -Eq '^beta +claude +idle ' "$tmp/list"
