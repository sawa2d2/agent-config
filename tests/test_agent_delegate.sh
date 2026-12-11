#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
delegate() { "${AGENT_DELEGATE_BASH:-bash}" "$root/bin/agent-delegate" "$@"; }
fail() { echo "FAIL: $*" >&2; exit 1; }

# Fake gwt-path creates the worktree directory; fake tmux records its calls.
mkdir -p "$tmp/fake"
cat > "$tmp/fake/gwt-path" <<'SH'
#!/usr/bin/env bash
[[ $1 == -b ]] || exit 2
git worktree add -q -b "$2" "$TEST_ROOT/worktrees/$2"
printf '%s\n' "$TEST_ROOT/worktrees/$2"
SH
cat > "$tmp/fake/tmux" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$TEST_ROOT/tmux.log"
case $1 in
  display-message)
    case ${!#} in
      '#{session_id}') case $4 in
        '$42') echo '$42' ;;
        '$99') exit 1 ;;
        *) echo '$7' ;;
      esac ;;
      '#{pane_dead}') echo 0 ;;
      '#{pane_pid}') echo 100 ;;
      '#{@delegate_ready}') cat "$TEST_ROOT/ready" ;;
    esac ;;
  new-window|split-window) echo %9 ;;
  send-keys)
    if [[ ${!#} == *'@delegate_ready'* ]]; then
      printf '%s' "${!#}" > "$TEST_ROOT/probe"
    elif [[ ${!#} == Enter && -f $TEST_ROOT/probe ]]; then
      bash -c "$(cat "$TEST_ROOT/probe")"
      rm "$TEST_ROOT/probe"
    fi ;;
  set-option) printf '%s\n' "${!#}" > "$TEST_ROOT/ready" ;;
  capture-pane) echo '❯' ;;
  load-buffer)
    content=$(cat)
    if [[ $content == "\$'"* ]]; then
      printf '%s\n' "$content" > "$TEST_ROOT/launch-command"
    else
      printf '%s' "$content" > "$TEST_ROOT/pasted"
    fi ;;
esac
SH
cat > "$tmp/fake/ps" <<'SH'
#!/usr/bin/env bash
echo '100 1 bash bash'
echo '101 100 claude claude'
SH
chmod +x "$tmp/fake/gwt-path" "$tmp/fake/tmux" "$tmp/fake/ps"
export AGENT_CONFIG_ACP_WORKER_MODEL=claude
export TEST_ROOT="$tmp" PATH="$tmp/fake:$PATH" TMUX=/tmp/fake,1,0 TMUX_PANE=%1
# A fake home keeps the trust entry out of the real ~/.claude.json.
mkdir -p "$tmp/home"
echo '{"projects":{"/other":{"hasTrustDialogAccepted":false}},"numStartups":3}' > "$tmp/home/.claude.json"
export HOME="$tmp/home"
git init -q "$tmp/repo"
cd "$tmp/repo"
git -c user.name=t -c user.email=t@t commit -q --allow-empty -m init

# Without a note or a prompt nothing is created.
if delegate feat/x 2>/dev/null; then fail 'ran without a note or prompt'; fi
[[ ! -e $tmp/worktrees && ! -e $tmp/tmux.log ]] || fail 'created a worktree or window without a note'

# The shared selection is bound in the new worktree and claude is typed into a detached window.
task_id=$("$root/bin/agent-backlog" add "Shared fixture")
"$root/bin/agent-backlog" select "$task_id"
printf note | "$root/bin/agent-backlog" save "$task_id"
note=$("$root/bin/agent-backlog" path)
delegate feat/x > /dev/null
[[ -f $note && $(cd "$tmp/worktrees/feat/x" && "$root/bin/agent-backlog" selected) == "$task_id" ]] || fail 'shared selection was not transferred'
grep -qx "new-window -d -t \$7 -n feat/x -c $tmp/worktrees/feat/x -P -F #{pane_id}" "$tmp/tmux.log" || fail "window: $(cat "$tmp/tmux.log")"
grep -Fqx "\$'$root/bin/claude' \$'Use the takeover skill for task $task_id\073 verify Git state before continuing.'" "$tmp/launch-command" || fail "keys: $(cat "$tmp/tmux.log")"
grep -qx 'send-keys -t %9 Enter' "$tmp/tmux.log" || fail 'Enter was not sent'
# The new worktree is trusted; the rest of the config is kept.
jq -e --arg dir "$tmp/worktrees/feat/x" \
  '.projects[$dir].hasTrustDialogAccepted == true and .projects["/other"].hasTrustDialogAccepted == false and .numStartups == 3' \
  "$HOME/.claude.json" > /dev/null || fail "trust: $(cat "$HOME/.claude.json")"

# An explicit prompt works without a note.
: > "$tmp/tmux.log"
delegate feat/y "fix the build" > /dev/null
grep -Fqx "\$'$root/bin/claude' \$'fix the build'" "$tmp/launch-command" || fail "prompt: $(cat "$tmp/tmux.log")"

# A model is passed through to claude; a missing model value is rejected.
export AGENT_CONFIG_ACP_WORKER_MODEL=claude:configured
: > "$tmp/tmux.log"
delegate --model sonnet feat/m "merge it" > /dev/null
grep -Fqx "\$'$root/bin/claude' \$'--model' \$'sonnet' \$'merge it'" "$tmp/launch-command" || fail "model: $(cat "$tmp/tmux.log")"
if delegate -m 2>/dev/null; then fail 'ran with -m and no model'; fi

# A prompt beginning with '-' remains a positional helper argument.
delegate feat/literal --literal > /dev/null

# A prompt whose escaped launch command exceeds MAX_ARG_STRLEN (each newline
# becomes 4 bytes) is rejected before a worktree or window exists.
rm -rf -- "$tmp/worktrees" "$tmp/tmux.log"
big=$(printf '%40000s' '' | tr ' ' '\n'; printf x)
if delegate feat/big "$big" 2> "$tmp/err"; then fail 'accepted an oversized prompt'; fi
grep -q 'agent-delegate: prompt too long.*MAX_ARG_STRLEN' "$tmp/err" || fail "oversized error: $(cat "$tmp/err")"
[[ ! -e $tmp/worktrees && ! -e $tmp/tmux.log ]] || fail 'created a worktree or window for an oversized prompt'

# Outside tmux it refuses.
if TMUX= delegate feat/z "x" 2>/dev/null; then fail 'ran outside tmux'; fi

# Directory launch works without Git/worktree creation and keeps local settings.
mkdir -p "$tmp/plain directory/.bob" "$tmp/repo/ignored task"
printf 'ignored task/\n' > "$tmp/repo/.gitignore"
echo preserve > "$tmp/plain directory/.bob/settings.json"
echo keep > "$tmp/plain directory/.agent-handoff.md"
mv "$tmp/fake/gwt-path" "$tmp/fake/gwt-path.disabled"
for target in "$tmp/plain directory" "$tmp/repo/ignored task"; do
  : > "$tmp/tmux.log"
  delegate --cwd "$target" --pane $'--literal\nsecond line' > /dev/null
  grep -Fqx "split-window -d -b -t %1 -c $target -P -F #{pane_id}" "$tmp/tmux.log" || fail 'directory split target'
  grep -Fq "\$'--model' \$'configured'" "$tmp/launch-command" || fail 'missing configured Claude model'
  grep -Fq 'Directory delegation:' "$tmp/launch-command" || fail 'missing directory instructions'
  [[ ! -e $target/.git ]] || fail 'directory acquired git metadata'
done
[[ $(cat "$tmp/plain directory/.bob/settings.json") == preserve ]] || fail 'directory settings overwritten'
[[ $(cat "$tmp/plain directory/.agent-handoff.md") == keep ]] || fail 'directory handoff moved'
if delegate --cwd "$tmp/missing" x 2>/dev/null; then fail 'accepted missing directory'; fi
if delegate --cwd "$tmp/plain directory" 2>/dev/null; then fail 'accepted missing directory prompt'; fi
: > "$tmp/tmux.log"
delegate --cwd "$tmp/plain directory" 'task' > /dev/null
grep -Fq 'new-window -d' "$tmp/tmux.log" || fail 'directory default window'

mv "$tmp/fake/gwt-path.disabled" "$tmp/fake/gwt-path"
delegate --pane feat/pane 'branch pane' > /dev/null
grep -Fq 'split-window -d -b -t %1' "$tmp/tmux.log" || fail 'branch split'

# An explicit session is exact; invalid or vanished targets create no worktree.
: > "$tmp/tmux.log"
delegate --session '$42' feat/session 'session task' > /dev/null
grep -Fq 'new-window -d -t $42 -n feat/session' "$tmp/tmux.log" || fail 'explicit session target'
for target in '$99' name; do
  if delegate --session "$target" feat/missing-session task 2>/dev/null; then fail 'accepted invalid session'; fi
done
if delegate --session '$42' --pane feat/missing-session task 2>/dev/null; then fail 'accepted pane/session conflict'; fi
[[ ! -e $tmp/worktrees/feat/missing-session ]] || fail 'created worktree for invalid session'

echo 'PASS: agent-delegate'

# Workers retain the selected relative directory in the new worktree.
mkdir -p 'docs with spaces'
printf tracked > 'docs with spaces/readme'
git add 'docs with spaces/readme'
git -c user.name=t -c user.email=t@t commit -qm docs
: > "$tmp/tmux.log"
delegate --worktree-subdir 'docs with spaces' feat/subdir task > /dev/null
grep -Fq -- "-c $tmp/worktrees/feat/subdir/docs with spaces -P" "$tmp/tmux.log" || fail 'lost worker subdirectory'
: > "$tmp/tmux.log"
if delegate --worktree-subdir missing feat/missing-dir task 2>/dev/null; then fail 'accepted missing subdirectory'; fi
if delegate --worktree-subdir ../escape feat/escape task 2>/dev/null; then fail 'accepted escaping subdirectory'; fi
if delegate --cwd "$tmp/repo" --worktree-subdir docs task 2>/dev/null; then fail 'accepted directory/subdir mix'; fi
! grep -Eq '^(new-window|split-window)' "$tmp/tmux.log" || fail 'created pane with invalid subdirectory'
