#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export AGENT_APPROVAL_DIR="$tmp/approval"
fail() { echo "FAIL: $*" >&2; exit 1; }
mkdir -p "$tmp/real repo/sub" "$tmp/plain"
git -C "$tmp/real repo" init -q -b main
git -C "$tmp/real repo" -c user.name=Test -c user.email=test@example.com commit -q --allow-empty -m base
git -C "$tmp/real repo" worktree add -q -b feat "$tmp/linked wt"
git -C "$tmp/real repo" worktree add -q -b unrelated "$tmp/unrelated"
mkdir "$tmp/linked wt/sub"
ln -s "$tmp/linked wt" "$tmp/link"
marker_for() { printf '%s/%s' "$AGENT_APPROVAL_DIR" "$(printf %s "$1" | sha256sum | cut -c1-64)"; }
marker=$(marker_for "$tmp/linked wt")
main_marker=$(marker_for "$tmp/real repo")
unrelated_marker=$(marker_for "$tmp/unrelated")
hook() {
  PROMPT=$1 CWD=$2 python3 -c 'import json, os; print(json.dumps({"session_id": "s", "hook_event_name": "UserPromptSubmit", "cwd": os.environ["CWD"], "prompt": os.environ["PROMPT"]}))' \
    | "${APPROVAL_HOOK:-$root/scripts/agent-approval-marker}"
}

# Only the literal grant or one quoted absolute root can authorize a target.
hook A "$tmp/link/sub"
[[ -f $marker && ! -e $main_marker && ! -e $unrelated_marker ]] || fail 'standalone A did not select current development worktree'
rm "$marker"
for prompt in 'approved' 'Approved' 'a' '/a' '$a' 'A?' 'A please merge' 'please A' '"A"' '> A' '`A`' $'```\nA\n```' '    A' $'Example:\nA' ''; do
  hook "$prompt" "$tmp/link/sub"
  [[ ! -e $marker && ! -e $main_marker && ! -e $unrelated_marker ]] || fail "marker for: $prompt"
done
for cwd in "$tmp/plain" "$tmp/real repo" "$tmp/unrelated"; do
  hook "A \"$tmp/linked wt\"" "$cwd"
  [[ -f $marker && ! -e $main_marker && ! -e $unrelated_marker ]] || fail 'explicit target missing or leaked'
  rm "$marker"
done
for prompt in "A \"$tmp/real repo\"" "A \"$tmp/linked wt/sub\"" "A \"$tmp/absent\"" "A \"$tmp/unrelated\" merge it" "A \"$tmp/unrelated\" \"$tmp/linked wt\"" 'A "../unrelated"'; do
  hook "$prompt" "$tmp/link/sub" 2>/dev/null
  [[ ! -e $marker && ! -e $main_marker && ! -e $unrelated_marker ]] || fail "invalid target approved: $prompt"
done
# A cached nonstandard default branch is still a cockpit, never a bare target.
git -C "$tmp/real repo" branch -m main trunk
git -C "$tmp/real repo" update-ref refs/remotes/origin/trunk HEAD
git -C "$tmp/real repo" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/trunk
hook A "$tmp/real repo" 2>/dev/null
[[ ! -e $main_marker ]] || fail 'nonstandard default branch approved'
git -C "$tmp/unrelated" checkout -q --detach
hook A "$tmp/unrelated" 2>/dev/null
[[ ! -e $unrelated_marker ]] || fail 'detached HEAD approved'
# Approval only refreshes the selected marker; an unrelated expired marker stays old.
touch -d '2 hours ago' "$marker" "$unrelated_marker"
hook "A \"$tmp/linked wt\"" "$tmp/real repo"
[[ -n $(find "$marker" -mmin -1) ]] || fail 'marker not refreshed'
[[ -z $(find "$unrelated_marker" -mmin -60) ]] || fail 'unrelated marker refreshed'

# Invalid input, non-repositories and absent configuration do not block prompts.
rm -rf "$AGENT_APPROVAL_DIR"
hook A "$tmp/plain" || fail 'failed outside a repository'
hook A "$tmp/missing" || fail 'failed for a missing cwd'
(unset AGENT_APPROVAL_DIR; hook A "$tmp/link/sub") || fail 'failed without AGENT_APPROVAL_DIR'
echo 'not json' | "${APPROVAL_HOOK:-$root/scripts/agent-approval-marker}" || fail 'failed for invalid input'
[[ ! -e $AGENT_APPROVAL_DIR ]] || fail 'marker written without a valid target'
# Write errors remain visible without blocking the prompt.
printf x > "$AGENT_APPROVAL_DIR"
err=$(hook A "$tmp/link/sub" 2>&1 >/dev/null) || fail 'blocked on a write error'
[[ $err == agent-approval-marker:* ]] || fail "write error not reported: $err"
echo 'PASS: agent-approval-marker'
