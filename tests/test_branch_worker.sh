#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'tmux -S "$tmp/socket" kill-server 2>/dev/null || true; rm -rf "$tmp"' EXIT
unset TMUX TMUX_PANE FZF_DEFAULT_OPTS FZF_DEFAULT_OPTS_FILE
export HISTFILE=/dev/null HOME=$tmp TEST_ROOT=$tmp PATH="$tmp:$root/bin:$PATH"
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
# Select the existing attachment, then reopen it after closure. An unrelated
# shell in the same worktree must never receive Worker input.
picker=$(tmux -S "$tmp/socket" new-window -c "$tmp/alpha" -P -F '#{pane_id}' bash --norc -i)
pick_worker() {
  tmux -S "$tmp/socket" select-window -t "$picker"
  tmux -S "$tmp/socket" send-keys -t "$picker" 'agent-list' Enter
  for _ in {1..50}; do
    tmux -S "$tmp/socket" capture-pane -pt "$picker" > "$tmp/picker"
    if grep -q 'Worker>' "$tmp/picker"; then break; fi
    sleep .05
  done
  grep -q 'Worker>' "$tmp/picker"
  tmux -S "$tmp/socket" send-keys -t "$picker" "$1"
  for _ in {1..50}; do
    tmux -S "$tmp/socket" capture-pane -pt "$picker" > "$tmp/picker"
    if grep -q '1/' "$tmp/picker"; then break; fi
    sleep .05
  done
  grep -q '1/' "$tmp/picker"
  tmux -S "$tmp/socket" send-keys -t "$picker" Enter
  for _ in {1..50}; do
    active=$(tmux -S "$tmp/socket" display-message -p -t isolated '#{pane_id}')
    if [[ $active != "$picker" ]]; then return; fi
    sleep .05
  done
  return 1
}
pick_worker alpha
[[ $active == "$pane" ]]
tmux -S "$tmp/socket" kill-pane -t "$pane"
pick_worker alpha
pane=$active
pick_worker alpha
[[ $active == "$pane" ]]
[[ $(tmux -S "$tmp/socket" list-windows -t isolated | wc -l) -eq 3 ]]
tmux -S "$tmp/socket" send-keys -t "$pane" first Enter
for _ in {1..80}; do
  tmux -S "$tmp/socket" capture-pane -pt "$pane" | grep -q queued && break
  sleep .05
done
tmux -S "$tmp/socket" kill-pane -t "$pane"
(cd "$tmp/alpha" && agent-list) > "$tmp/list"
grep -Eq '^alpha +claude +busy +[0-9]{4}-' "$tmp/list"
PYTHONPATH="$root/lib" python3 - <<'PYTEST'
import asyncio
from unittest.mock import AsyncMock, patch
import branch_worker
identity = branch_worker.lookup("alpha")
with patch('socket.socket.connect', side_effect=PermissionError(1, 'Operation not permitted')):
    try:
        branch_worker.contact(identity, 'duplicate')
    except branch_worker.Rejected as error:
        assert 'Unix socket connect' in str(error) and 'approval' in str(error)
    else:
        raise AssertionError("denied connect accepted")

owner = branch_worker.Owner(identity, AsyncMock(pid=1), None)
owner.rpc = AsyncMock(return_value={'sessionId': 'test'})
with patch('asyncio.start_unix_server', side_effect=PermissionError(1, 'Operation not permitted')):
    try:
        asyncio.run(owner.run(None, 'duplicate', None))
    except PermissionError as error:
        assert 'Unix socket bind' in str(error) and 'approval' in str(error)
    else:
        raise AssertionError("denied bind accepted")
assert owner.queue.empty()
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
  if grep -q '^/permission .* Deny' "$tmp/view"; then break; fi
  sleep .05
done
grep -q '^/permission .* Deny' "$tmp/view"
choice=$(awk '/^\/permission .* Deny/{print $2}' "$tmp/view")
pick_worker beta
[[ $active == "$pane" ]]
tmux -S "$tmp/socket" kill-pane -t "$pane"
agent-list > "$tmp/list"
[[ $(wc -l < "$tmp/list") -eq 3 ]]
grep -Eq '^alpha +claude +unavailable ' "$tmp/list"
grep -Eq '^beta +claude +permission ' "$tmp/list"
agent-send --branch beta waiting
if printf '/permission 73-0\n' | agent-attach beta > /dev/null; then exit 1; fi
[[ $(wc -l < "$tmp/turns") -eq 5 ]]
printf '/permission %s\n' "$choice" | agent-attach beta > "$tmp/reconnected"
grep -q 'Permission requested' "$tmp/reconnected"
wait_for_text 'waiting' "$tmp/turns"
if printf '/permission %s\n' "$choice" | agent-attach beta > /dev/null; then exit 1; fi
jq -se 'map(.prompt)[4:]==["permission","waiting"] and (map(.session)|unique|length)==2' "$tmp/turns" >/dev/null
mv "$tmp/alpha" "$tmp/moved"
for _ in {1..30}; do
  agent-list > "$tmp/list"
  if grep -Eq '^alpha +claude +offline +-$' "$tmp/list"; then break; fi
  sleep .1
done
grep -Eq '^alpha +claude +offline +-$' "$tmp/list"
grep -Eq '^beta +claude +idle ' "$tmp/list"
