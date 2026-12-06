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

# Only a leading standalone command is approval, never old tokens or mentions.
for prompt in 'approved' 'Approved' 'A' 'approve 可能？' 'APPROVED' 'Approved?' 'approved, merge it' 'not approved' 'a' '' '/approve' '/a?' '/a, feat' '$abc' 'please /a feat' '"/a feat"' "'/a feat'" '`/a feat`' '> /a feat' $'```\n/a feat\n```' $'    /a feat' $'\t/a feat' $'Example:\n/a feat'; do
  out=$(hook "$prompt" "$tmp/link/sub")
  [[ -z $out && ! -e $AGENT_APPROVAL_DIR ]] || fail "marker or output for: $prompt"
done

# Both commands accept targets and trailing instructions; a bare command in a
# development worktree retains the real-path marker, including through symlinks.
for prompt in '/a' '$a' $'  /a \n' '/a feat merge after checks' '$a feat 検証後にマージ' "/a feat don't skip checks"; do
  [[ -z $(hook "$prompt" "$tmp/link/sub") ]] || fail 'output on approval'
  [[ -f $marker ]] || fail "marker missing for: $prompt"
  [[ $(ls -A "$AGENT_APPROVAL_DIR" | wc -l) == 1 ]] || fail 'extra markers'
  rm "$marker"
done
# A cockpit/default checkout can explicitly select a different worktree, but
# cannot approve itself or guess a target from a description/repository name.
hook '/a feat merge after checks' "$tmp/real repo"
[[ -f $marker && ! -e $main_marker && ! -e $unrelated_marker ]] || fail 'branch target leaked'
rm "$marker"
for prompt in '/a' '$a' '/a main' '/a unknown-target' '/a merge that task' '/a feat unrelated' '/a feat main' '/a "unterminated'; do
  err=$(hook "$prompt" "$tmp/real repo" 2>&1 >/dev/null)
  [[ $err == *clarify* && ! -e $marker && ! -e $main_marker && ! -e $unrelated_marker ]] || fail "ambiguous/default target accepted: $prompt"
done
# An unresolved target from a development session must not approve its cwd.
hook '/a some other repository' "$tmp/link/sub" 2>/dev/null
[[ ! -e $marker ]] || fail 'unresolved target approved current worktree'
# Explicit worktree paths support spaces and cross-repository targets; cwd and
# other worktrees receive no marker. A repository root alone is not a dev branch.
mkdir "$tmp/other"
git -C "$tmp/other" init -q -b main
git -C "$tmp/other" -c user.name=Test -c user.email=test@example.com commit -q --allow-empty -m base
git -C "$tmp/other" worktree add -q -b feat "$tmp/other wt"
other_marker=$(marker_for "$tmp/other wt")
hook "/a \"$tmp/other wt\" merge after checks" "$tmp/link/sub"
[[ -f $other_marker && ! -e $marker && ! -e $main_marker && ! -e $unrelated_marker ]] || fail 'cross-repository target isolation'
rm "$other_marker"
hook "/a feat \"$tmp/other wt\"" "$tmp/link/sub" 2>/dev/null
[[ ! -e $marker && ! -e $other_marker ]] || fail 'multiple repository targets accepted'
hook '\$a' "$tmp/other wt" # An escaped shell mention is not the command.
[[ ! -e $other_marker ]] || fail 'escaped mention accepted'
hook "\$a \"$tmp/linked wt\" 検証してマージ" "$tmp/other wt"
[[ -f $marker && ! -e $other_marker ]] || fail 'quoted path target missing'
rm "$marker"
hook '/a "../linked wt" merge after checks' "$tmp/real repo"
[[ -f $marker && ! -e $main_marker ]] || fail 'relative target path missing'
rm "$marker"
# A non-Git cockpit resolves only explicit worktree roots, including spaces.
for prompt in "/a \"$tmp/linked wt\" merge after checks" '$a "../linked wt"'; do
  hook "$prompt" "$tmp/plain"
  [[ -f $marker && ! -e $main_marker && ! -e $unrelated_marker ]] || fail 'non-Git cockpit target missing or leaked'
  rm "$marker"
done
for prompt in '/a' '/a feat' "/a \"$tmp/real repo\"" "/a \"$tmp/linked wt/sub\"" "/a \"$tmp/linked wt\" unrelated" "/a \"$tmp/linked wt\" \"$tmp/other wt\""; do
  hook "$prompt" "$tmp/plain" 2>/dev/null
  [[ ! -e $marker && ! -e $main_marker && ! -e $unrelated_marker && ! -e $other_marker ]] || fail "invalid cockpit target accepted: $prompt"
done
# A cached nonstandard default branch is still a cockpit, never a bare target.
git -C "$tmp/real repo" branch -m main trunk
git -C "$tmp/real repo" update-ref refs/remotes/origin/trunk HEAD
git -C "$tmp/real repo" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/trunk
hook /a "$tmp/real repo" 2>/dev/null
[[ ! -e $main_marker ]] || fail 'nonstandard default branch approved'
# Approval only refreshes the selected marker; an unrelated expired marker stays old.
touch -d '2 hours ago' "$marker" "$unrelated_marker"
hook '/a feat' "$tmp/real repo"
[[ -n $(find "$marker" -mmin -1) ]] || fail 'marker not refreshed'
[[ -z $(find "$unrelated_marker" -mmin -60) ]] || fail 'unrelated marker refreshed'

# Invalid input, non-repositories and absent configuration do not block prompts.
rm -rf "$AGENT_APPROVAL_DIR"
hook /a "$tmp/plain" || fail 'failed outside a repository'
hook /a "$tmp/missing" || fail 'failed for a missing cwd'
(unset AGENT_APPROVAL_DIR; hook /a "$tmp/link/sub") || fail 'failed without AGENT_APPROVAL_DIR'
echo 'not json' | "${APPROVAL_HOOK:-$root/scripts/agent-approval-marker}" || fail 'failed for invalid input'
[[ ! -e $AGENT_APPROVAL_DIR ]] || fail 'marker written without a valid target'
# Write errors remain visible without blocking the prompt.
printf x > "$AGENT_APPROVAL_DIR"
err=$(hook /a "$tmp/link/sub" 2>&1 >/dev/null) || fail 'blocked on a write error'
[[ $err == agent-approval-marker:* ]] || fail "write error not reported: $err"
echo 'PASS: agent-approval-marker'
