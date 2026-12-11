---
name: gbatch-watch
description: Create and maintain a disposable integration branch with gbatch and gbatch-watch for combined testing of local feature branches.
---

# Batch integration monitoring

Use this workflow when asked to assemble or renew a disposable integration branch and monitor its local source branches.

1. Identify the repository and exact local branches from the request and existing batch context. Include `main` when requested. Inspect the current worktree and any existing watcher before acting; preserve unrelated changes.
2. For a new integration branch, run `gbatch <branch>...` and report its worktree path and any printed manual checks. For an existing one, reuse its batch worktree and confirm the branch list and current state.
3. In the batch worktree, run `gbatch-watch <branch>...` using the installed command. It periodically merges local commits and stops on conflicts or other errors; it does not push or wake an idle AI session. Report whether the process is still running and how its output will be observed; do not promise automatic response without a verified notification route.
4. When a conflict is reported, inspect and resolve it in the disposable batch branch, commit the merge, and restart the watcher. Skip tests when the user requests no tests. Push only when explicitly authorized for that batch branch; watching alone does not push.
5. When the user adds a branch, stop the existing watcher safely, verify the local branch, and restart with the complete updated branch list. Do not launch a duplicate watcher. For a renewal request, inspect the watcher and integration state first, handle any stopped merge, and bring the requested sources up to date.

Follow repository Git rules and exact user authorization for conflicts, push, and cleanup. Never merge a batch branch into the default branch or clean it up unless explicitly authorized.
