---
name: a
description: Finalize one repository/development branch after an explicit /a or $a merge approval command.
---

# Explicit Merge Approval

Read `$HOME/.local/share/agent-config/operations/merge-approval.md` for command syntax,
target resolution, conflict retries, finalization and archive procedures. If the
reference is missing, stop and report the missing installation.

Only an actual user message beginning with a standalone `/a` or `$a` authorizes
finalization. Loading this skill, ordinary mentions, quoted/code-block examples,
and legacy `approved`/`Approved`/`A` tokens do not authorize a merge.

When this skill is loaded without a leading approval command, continue answering
or investigating the user's substantive request. The lack of merge approval only
blocks finalization; it does not replace the request with a merge-status answer
or cancel authorized non-merge work. Do not mark a selected question answered
merely because you explained the approval rule.

For an actual approval command, resolve exactly one intended repository/development branch.
The optional first argument is an exact checked-out branch in the session's
repository or a worktree root path (quote spaces); trailing instructions apply
only to that target. A bare command covers only the current development
worktree. Ask for clarification if the target is unresolved or ambiguous; never
substitute the current cockpit, a plan selection or an unrelated worker.

Finalize from the resolved worktree with its valid hook-recorded approval marker
and the existing merge preconditions. Never create, refresh, transfer or bypass
a marker yourself. If the hook or marker is missing, report it and stop. Preserve
explicit plan/worker bindings and the existing post-success-only archive rules.
