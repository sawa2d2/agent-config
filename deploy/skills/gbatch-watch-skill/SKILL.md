---
name: gbatch-watch-skill
description: Create disposable integration worktrees and rebuild or watch the fixed seen branch with git seen.
---

# Integration testing with git seen

For a named set of branches to test together, run `git seen create <branch>...`.
Report the disposable `batch/*` worktree path and its printed manual checks.
The command writes the ordered source list to that worktree's
`.seen-branches.txt`. Run `git seen create --clean` only when asked.

## Fixed seen

Use the primary worktree's `.seen-branches.txt`, even when invoked from a
linked worktree. Preserve source order when making requested list edits.
Run `git seen rebuild` from any worktree to rebuild local `seen` from local
`main` plus the listed local branches. Removing an entry removes its changes
from the next candidate unless another listed source includes them. A merge
conflict leaves the previous seen tip intact.

For authorized publication, run `agent-seen-watch` until Ctrl+C. Use a version
of `git seen` with the four-argument `resolve` command. The three-second
Git watch continues publishing clean inputs during planning. No `plan`
session, feature Worker or main integration is required.

The first excluded entry (including one present at startup) starts a fresh
standalone ACP Planner selected by `AGENT_CONFIG_ACP_PLANNER_MODEL` (default
Bob, also Codex or Claude). It receives the current conflicts, overlapping
diffs, assignments, agreed specs and reports once at startup. Later turns
send only changes since the last delivered prompt. These include old-to-new
tip diffs, changed assignment fields, specs or reports, and conflict additions,
file updates and removals. The Planner retains omitted inputs in the same
conversation. A superseded reply cannot authorize recording, even when its
prompt is the basis for the next update. Unchanged polls make no model calls.
Clearing the last marker or exiting closes the session and removes its
temporary home. The next session starts without resume.
The adapter needs working authentication in that isolated environment.

The Planner returns replacement text for conflict blocks only. The watcher
applies it to Git's automatic merge in a disposable index, checks the exact
paths, markers and whitespace, and rechecks the inputs before running
`git seen resolve <candidate> <conflicting-branch> <tip> <resolved-tree>`.
These are the three fields from the conflict line and a full tree ID in
the same repository. Recording stores a local resolution. It leaves the
branch list and publication to the watcher. The watcher retries
`git seen rebuild --try <excluded-branch>` even at unchanged source tips.
The conflict may have occurred at a later active branch. Only successful
trial integration clears the colon. Normal watch then pushes `seen`.
Check the resulting remote tree and application behavior separately.
Unsupported conflicts, invalid responses and explicit dependencies appear
in watcher output. Inspect the cause before restarting with unchanged inputs.

Only an essential clarification can go to an overlapping Worker through the
existing scoped `agent-send` route. The question grants no permission to
edit, approve or merge. Busy, paused, needs-input, uncertain and approval-blocked
Workers remain protected. A matching revision receipt or exact input history
confirms delivery. The watcher retries a provably unsent request up to three
times and checks uncertain delivery without replay. Inspect the Worker and
request ID before any manual retry or restart.

For a Worker-owned continuation stuck in `sending`, the watcher checks the
assigned Codex thread under the origin lock. A matching input and its terminal
event settle that turn even after other turns. Without a receipt, recovery
requires an expired reservation, a subsequent completed input, an empty
queue for that thread in `queue_1.sqlite` and unchanged idle evidence.
Unavailable queue evidence keeps an unconfirmed send pending. Recovery
rechecks the current conflict and authorization without replaying old input.

The watcher also reports staged, unstaged and untracked changes missing
from seen in each listed branch's own worktree. A leading `:` keeps a
conflicting branch excluded until its committed inputs merge successfully.
After a completed report and an idle turn,
a separate one-shot review and scoped transport can ask the assigned Worker to verify
and locally commit only its own authorized work. This request forbids push.
An unsubmitted Merge alone permits this request. Successful delivery withdraws
that stale Merge. Pending or sent approvals and other open Worker actions
block delivery and remain unchanged.
The watcher records the Worker and change digest before paste to prevent
replay across restarts, including when the transport reply is lost.

For a single watcher that exits
on conflict and hands recovery to the Planner, use:

```sh
codex-delegate --ocp seen-watch <<'JSON'
{"origin":"/exact/owning/origin.json","worktree":"/absolute/repository/worktree"}
JSON
```

The command prints the registration, then runs the same Git watcher. Yield
while it runs. Inspect its log and the primary Git directory's `git-seen.lock`.
The watcher shares this lock with rebuild and rereads the list itself.
Inspect the process exit and log for startup or push errors. On a candidate conflict, the owning
Planner receives the log and failed source. Inspect the source and current
list before taking further action. Restart through that owner once resolved.
A pending or uncertain send requires inspection of the owning session.

## Disposable batch recovery

For a previously created `batch/*`, use its own list. If `.seen-branches.txt`
is absent, existing jobs read `.gbatch-branches.txt`. Verify all recorded local
branches. Before adding an authorized source or running a merge, safely stop
the batch watcher. Append to the active list only if the exact branch is absent.
Run `gbatch-merge` in the batch worktree. It merges local `main` then the
recorded branches in order. Report missing targets. For an authorized conflict
repair, resolve and commit in the disposable worktree, then rerun
`gbatch-merge` until all sources have merged. Verify the worktree is clean.

For authorized batch watching and publication, use `codex-delegate --ocp
gbatch-watch` with the same JSON shape and the exact batch worktree. Outside
a cockpit run `gbatch-watch` there. The batch CLI retains its per-worktree
`gbatch-watch.lock` and conflict recovery. Follow repository restrictions
on publication. An authorized manual push must fast-forward the exact remote
batch ref. Verify its tip before restarting the watcher through its owner.

In both workflows inspect an existing lock before launch. Only remove a stale
lock after verifying the owning process has stopped. Keep a single watcher
for each target and preserve the existing ownership and delivery state.
