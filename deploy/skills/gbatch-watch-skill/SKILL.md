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

For authorized publication, run `agent-seen-watch` until Ctrl+C. It retries Git
every three seconds. A conflict requires one active Worker for the failing
branch with a matching repository, worktree and OCP origin. The configured
`AGENT_CONFIG_ACP_PLANNER_MODEL` checks authorization in the seen worktree
and returns only a decision. A failed Planner or any answer other than the
exact affirmative for that request and Worker stops that input until restart.
The watcher rechecks ordered inputs, Worker ownership, scope and outstanding
actions, then calls its scoped `agent-send` once. The Planner needs no tmux
access. Only a matching
Worker revision receipt or exact Worker input history confirms delivery.
The watcher tries up to three times for an unsent request with unchanged
inputs. For uncertain delivery it checks history on subsequent conflicts
without resending. Inspect the displayed Worker and request ID before any
manual retry or restart. Other Git errors never start an agent.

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
the same Planner and scoped transport can ask the assigned Worker to verify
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
