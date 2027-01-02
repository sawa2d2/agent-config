#!/usr/bin/env bash
set -euo pipefail
export AGENT_CONFIG_ACP_WORKER_MODEL=bob

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
# Select the delegate interpreter independently of the test harness.
delegate() { "${BOB_DELEGATE_BASH:-bash}" "$root/bin/bob-delegate" "$@"; }

# Fake gwt-path creates the worktree directory; fake tmux records its calls and
# acknowledges shell readiness and returns a ready Bob input box.
mkdir -p "$tmp/fake"
ln -s "$root/tests/fixture-worker-acp" "$tmp/fake/bob"
cat > "$tmp/fake/gwt-path" <<'SH'
#!/usr/bin/env bash
[[ $1 == -b ]] || exit 2
git worktree add -q -b "$2" "$TEST_ROOT/worktrees/$2"
printf '%s\n' "$TEST_ROOT/worktrees/$2"
SH
cat > "$tmp/read-launch.py" <<'PYTHON'
import fcntl, json, sys
with open(sys.argv[1]) as payload:
    fcntl.flock(payload, fcntl.LOCK_SH)
    print(json.dumps(json.load(payload)))
PYTHON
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
    esac ;;
  new-window|split-window)
    if [[ $* != *"agent-attach --socket "* ]]; then
      python3 "$TEST_ROOT/read-launch.py" "${!#}" >> "$TEST_ROOT/tmux.log" 2>&1 &
    fi
    echo %9 ;;
  capture-pane) echo '❯' ;;
  load-buffer) cat > "$TEST_ROOT/pasted" ;;
esac
SH
cat > "$tmp/fake/ps" <<'SH'
#!/usr/bin/env bash
echo '100 1 bash bash'
echo '101 100 bob bob'
SH
chmod +x "$tmp/fake/gwt-path" "$tmp/fake/tmux" "$tmp/fake/ps"
export TEST_ROOT="$tmp" PATH="$tmp/fake:$PATH" TMUX=/tmp/fake,1,0 TMUX_PANE=%1
# A fake home keeps the trust entry out of the real ~/.bob/trustedFolders.json.
mkdir -p "$tmp/home/.bob"
echo '{"version":1,"folders":{"/other":"TRUST_FOLDER"}}' > "$tmp/home/.bob/trustedFolders.json"
export HOME="$tmp/home"
git init -q "$tmp/repo"
cd "$tmp/repo"
git -c user.name=t -c user.email=t@t commit -q --allow-empty -m init

if AGENT_CONFIG_ACP_WORKER_MODEL=bob:unsupported delegate feat/model "task" 2>"$tmp/model-error"; then fail "accepted unsupported Bob model"; fi
grep -q "Bob Worker CLI has no model option" "$tmp/model-error" || fail "missing Bob model diagnostic"

# Without a note or a prompt nothing is created.
if delegate feat/x 2>/dev/null; then fail 'ran without a note or prompt'; fi
[[ ! -e $tmp/worktrees && ! -e $tmp/tmux.log ]] || fail 'created a worktree or window without a note'

# The shared selection is bound in the new worktree, bob chat is started, and the handoff
# prompt is typed into the pane.
task_id=$("$root/bin/agent-backlog" add "Shared fixture")
"$root/bin/agent-backlog" select "$task_id"
printf note | "$root/bin/agent-backlog" save "$task_id"
note=$("$root/bin/agent-backlog" path)
delegate feat/x > /dev/null
"$root/bin/agent-list" | grep -Eq '^feat/x +bob +(idle|busy) ' || fail 'missing Bob Worker'
[[ $(cat .seen-branches.txt) == feat/x ]] || fail 'verified branch missing from primary list'
[[ -f $note && $(cd "$tmp/worktrees/feat/x" && "$root/bin/agent-backlog" selected) == "$task_id" ]] || fail 'shared selection was not transferred'
grep -Fq "new-window -d -t \$7 -n feat/x -c $tmp/worktrees/feat/x -P -F #{pane_id}" "$tmp/tmux.log" || fail "window: $(cat "$tmp/tmux.log")"
tail -1 "$tmp/turns" | jq -e '.argv[1:]==["acp","--auto-approve"]' >/dev/null || fail 'Bob ACP arguments'
! grep -q '^send-keys' "$tmp/tmux.log" || fail 'branch prompt used pane input'
# The ACP prompt carries the selected task.
[[ $(cat "$tmp/pasted") == "Use the takeover skill for task $task_id; verify Git state before continuing." ]] || fail "prompt: $(cat "$tmp/tmux.log")"

# The new worktree is trusted; the existing entries are kept.
jq -e --arg dir "$tmp/worktrees/feat/x" \
  '.version == 1 and .folders[$dir] == "TRUST_FOLDER" and .folders["/other"] == "TRUST_FOLDER"' \
  "$HOME/.bob/trustedFolders.json" > /dev/null || fail "trust: $(cat "$HOME/.bob/trustedFolders.json")"

# Workspace hooks report each turn end and the session end; .bob stays untracked.
wt=$tmp/worktrees/feat/x
run_hook() { bash -c "$(jq -r --arg e "$1" '.hooks[$e][0].hooks[0].command' "$wt/.bob/settings.json")" <<< "$2"; }
run_hook Stop '{"session_id":"s1","cwd":"/w","last_assistant_message":"done: tests pass"}'
jq -e '.event == "Stop" and .session_id == "s1" and .last_assistant_message == "done: tests pass" and (.at | length) > 0' \
  "$wt/.bob/delegate-status.json" > /dev/null || fail "Stop report: $(cat "$wt/.bob/delegate-status.json")"
run_hook SessionEnd '{"session_id":"s1","reason":"exit"}'
jq -e '.event == "SessionEnd" and .reason == "exit" and .last_assistant_message == "done: tests pass"' \
  "$wt/.bob/delegate-status.json" > /dev/null || fail "SessionEnd report: $(cat "$wt/.bob/delegate-status.json")"
[[ -z $(git -C "$wt" status --porcelain --ignored=no -- .bob) ]] || fail ".bob not excluded: $(git -C "$wt" status --porcelain -- .bob)"

# A repository that tracks .bob/settings.json keeps it untouched.
mkdir .bob && echo '{}' > .bob/settings.json
git add -f .bob/settings.json && git -c user.name=t -c user.email=t@t commit -q -m bob
delegate feat/tracked "x" > /dev/null 2>&1
[[ $(cat "$tmp/worktrees/feat/tracked/.bob/settings.json") == '{}' ]] || fail 'tracked settings changed'

# A missing trust file is created.
rm "$HOME/.bob/trustedFolders.json"
delegate feat/w "x" > /dev/null
jq -e --arg dir "$tmp/worktrees/feat/w" \
  '.version == 1 and .folders[$dir] == "TRUST_FOLDER"' \
  "$HOME/.bob/trustedFolders.json" > /dev/null || fail "created trust file: $(cat "$HOME/.bob/trustedFolders.json")"

# An explicit prompt works without a note.
: > "$tmp/tmux.log"
delegate feat/y "fix the build" > /dev/null
[[ $(cat "$tmp/pasted") == "fix the build" ]] || fail "explicit prompt: $(cat "$tmp/tmux.log")"

# A leading dash and multiline content remain literal through helper/paste.
delegate feat/literal $'--literal\nsecond line' > /dev/null
[[ $(cat "$tmp/pasted") == $'--literal\nsecond line' ]] || fail 'multiline prompt changed'

# Branch submission also works without a tmux view.
TMUX= delegate feat/z "x" >/dev/null
[[ $(cat "$tmp/pasted") == x ]] || fail "headless prompt"

# Directory launch works without Git/worktree creation and keeps local settings.
mkdir -p "$tmp/plain directory/.bob" "$tmp/repo/ignored task"
printf 'ignored task/\n' > "$tmp/repo/.gitignore"
echo preserve > "$tmp/plain directory/.bob/settings.json"
echo keep > "$tmp/plain directory/.agent-handoff.md"
mv "$tmp/fake/gwt-path" "$tmp/fake/gwt-path.disabled"
for target in "$tmp/plain directory" "$tmp/repo/ignored task"; do
  : > "$tmp/tmux.log"
  delegate --cwd "$target" --pane $'--literal\nsecond line' > /dev/null
  grep -Fq "split-window -d -b -t %1 -c $target -P -F #{pane_id}" "$tmp/tmux.log" || fail 'directory split target'
  grep -Fqx "[\"$root/bin/bob\", \"chat\", \"--no-limit\", \"--auto-approve\"]" "$tmp/tmux.log" || fail 'directory default launch'
  [[ $(cat "$tmp/pasted") == *$'--literal\nsecond line' ]] || fail 'directory prompt changed'
  [[ $(cat "$tmp/pasted") == 'Directory delegation:'* ]] || fail 'missing directory instructions'
  [[ ! -e $target/.git ]] || fail 'directory acquired git metadata'
done
[[ $(cat "$tmp/plain directory/.bob/settings.json") == preserve ]] || fail 'directory settings overwritten'
[[ $(cat "$tmp/plain directory/.agent-handoff.md") == keep ]] || fail 'directory handoff moved'
if delegate --cwd "$tmp/missing" x 2>/dev/null; then fail 'accepted missing directory'; fi
if delegate --cwd "$tmp/plain directory" 2>/dev/null; then fail 'accepted missing directory prompt'; fi
: > "$tmp/tmux.log"
delegate --cwd "$tmp/plain directory" 'task' > /dev/null
grep -Fq 'new-window -d' "$tmp/tmux.log" || fail 'directory default window'

: > "$tmp/tmux.log"
delegate --no-limit --pane --cwd "$tmp/plain directory" 'unlimited directory' > /dev/null
grep -Fqx "[\"$root/bin/bob\", \"chat\", \"--no-limit\", \"--auto-approve\"]" "$tmp/tmux.log" || fail 'directory no-limit launch'
[[ $(cat "$tmp/pasted") == *'unlimited directory' ]] || fail 'no-limit directory prompt changed'

mv "$tmp/fake/gwt-path.disabled" "$tmp/fake/gwt-path"
: > "$tmp/tmux.log"
delegate --pane --no-limit feat/pane 'branch pane' > /dev/null
grep -Fq 'split-window -d -b -t %1' "$tmp/tmux.log" || fail 'branch split'
tail -1 "$tmp/turns" | jq -e '.argv[1:]==["acp","--auto-approve"]' >/dev/null || fail 'Bob ACP arguments'
[[ $(cat "$tmp/pasted") == 'branch pane' ]] || fail 'no-limit branch prompt changed'

# An explicit session is exact; invalid or vanished targets create no worktree.
: > "$tmp/tmux.log"
delegate --session '$42' feat/session 'session task' > /dev/null
grep -Fq 'new-window -d -t $42 -n feat/session' "$tmp/tmux.log" || fail 'explicit session target'
for target in '$99' name; do
  if delegate --session "$target" feat/missing-session task 2>/dev/null; then fail 'accepted invalid session'; fi
done
if delegate --session '$42' --pane feat/missing-session task 2>/dev/null; then fail 'accepted pane/session conflict'; fi
[[ ! -e $tmp/worktrees/feat/missing-session ]] || fail 'created worktree for invalid session'

# Workers retain the selected relative directory in the new worktree.
mkdir -p 'docs with spaces'
printf tracked > 'docs with spaces/readme'
git add 'docs with spaces/readme'
git -c user.name=t -c user.email=t@t commit -qm docs
: > "$tmp/tmux.log"
printf '%s\n' feat/subdir >> .seen-branches.txt
delegate --worktree-subdir 'docs with spaces' feat/subdir task > /dev/null
[[ $(grep -Fxc feat/subdir .seen-branches.txt) == 1 ]] || fail 'duplicated existing branch'
grep -Fq -- "-c $tmp/worktrees/feat/subdir/docs with spaces -P" "$tmp/tmux.log" || fail 'lost worker subdirectory'
: > "$tmp/tmux.log"
if delegate --worktree-subdir missing feat/missing-dir task 2>/dev/null; then fail 'accepted missing subdirectory'; fi
if grep -Fxq feat/missing-dir .seen-branches.txt; then fail 'registered failed delegation'; fi
if delegate --worktree-subdir ../escape feat/escape task 2>/dev/null; then fail 'accepted escaping subdirectory'; fi
if delegate --cwd "$tmp/repo" --worktree-subdir docs task 2>/dev/null; then fail 'accepted directory/subdir mix'; fi
! grep -Eq '^(new-window|split-window)' "$tmp/tmux.log" || fail 'created pane with invalid subdirectory'

# A Planner stays in its own Git workspace while targeting another checkout.
git init -q "$tmp/plan workspace"
cd "$tmp/plan workspace"
git -c user.name=t -c user.email=t@t commit -qm plan --allow-empty
plan_head=$(git rev-parse HEAD)
target_head=$(git -C "$tmp/repo" rev-parse HEAD)
plan_task=$("$root/bin/agent-backlog" add 'Plan workspace selection')
"$root/bin/agent-backlog" select "$plan_task"
: > "$tmp/tmux.log"
delegate --repo '../repo' --worktree-subdir 'docs with spaces' --session '$42' feat/cross-repo 'Cross-repo task' > /dev/null
[[ $(git -C "$tmp/worktrees/feat/cross-repo" rev-parse HEAD) == "$target_head" ]] || fail 'used plan workspace commit'
grep -Fq "new-window -d -t \$42 -n feat/cross-repo -c $tmp/worktrees/feat/cross-repo/docs with spaces -P -F #{pane_id}" "$tmp/tmux.log" || fail 'cross-repo worker cwd'
[[ $(cat "$tmp/pasted") == 'Cross-repo task' ]] || fail 'cross-repo prompt changed'
[[ -z $(cd "$tmp/worktrees/feat/cross-repo" && "$root/bin/agent-backlog" selected) ]] || fail 'explicit prompt inherited a selection'
[[ $(git rev-parse HEAD) == "$plan_head" && $(git worktree list --porcelain | grep -c '^worktree ') == 1 ]] || fail 'plan workspace mutated'
[[ $("$root/bin/agent-backlog" selected) == "$plan_task" ]] || fail 'plan selection changed'

# Promptless --repo uses only the target checkout's selected task.
delegate --repo "$tmp/repo" feat/cross-selected > /dev/null
[[ $(cd "$tmp/worktrees/feat/cross-selected" && "$root/bin/agent-backlog" selected) == "$task_id" ]] || fail 'lost target selection'
[[ $(cat "$tmp/pasted") == "Use the takeover skill for task $task_id; verify Git state before continuing." ]] || fail 'used plan workspace selection'

# Paths with spaces and literal option-looking prompts retain existing options.
ln -s "$tmp/repo" "$tmp/target repo"
: > "$tmp/tmux.log"
delegate --repo "$tmp/target repo" --pane --no-limit feat/cross-options $'--repo literal\nsecond line' > /dev/null
grep -Fq "split-window -d -b -t %1 -c $tmp/worktrees/feat/cross-options -P -F #{pane_id}" "$tmp/tmux.log" || fail 'cross-repo pane target'
tail -1 "$tmp/turns" | jq -e '.argv[1:]==["acp","--auto-approve"]' >/dev/null || fail 'Bob ACP arguments'
[[ $(cat "$tmp/pasted") == $'--repo literal\nsecond line' ]] || fail 'cross-repo literal prompt changed'

# Bad targets and incompatible modes fail before any launch or state writes.
git init -q --bare "$tmp/bare.git"
cp "$HOME/.bob/trustedFolders.json" "$tmp/trust-before"
git -C "$tmp/repo" worktree list --porcelain > "$tmp/worktrees-before"
: > "$tmp/tmux.log"
for target in "$tmp/missing" "$tmp/plain directory" "$tmp/bare.git"; do
  if delegate --repo "$target" feat/invalid-repo task 2>/dev/null; then fail "accepted repo $target"; fi
done
if delegate --repo '' feat/invalid-repo task 2>/dev/null; then fail 'accepted empty repo'; fi
if delegate --repo "$tmp/repo" --cwd "$tmp/plain directory" task 2>/dev/null; then fail 'accepted repo/cwd mix'; fi
[[ ! -s $tmp/tmux.log ]] || fail 'contacted tmux for invalid repo'
cmp "$HOME/.bob/trustedFolders.json" "$tmp/trust-before" || fail 'invalid repo changed trust'
git -C "$tmp/repo" worktree list --porcelain > "$tmp/worktrees-after"
cmp "$tmp/worktrees-before" "$tmp/worktrees-after" || fail 'invalid repo created worktree'

echo 'PASS: bob-delegate'
