---
name: takeover
description: Resolve a selected shared task note, verify Git state, and continue the work the user asked to resume.
---

# Takeover

1. Resolve the user-provided full task ID or `agent-backlog selected`. If none is
   selected, `agent-backlog list` shows summaries without loading all bodies;
   ask which task to resume. Listing/selection alone is not authorization.
   Use `select ID` to bind an explicitly chosen task to this worktree.
2. Read `agent-backlog show ID`. Do not fall back to `.backlog.md` or a local
   `.agent-handoff.md`; legacy files require explicit migration (backlog skill).
3. Run `agent-backlog check ID`: it prints recorded/current worktree, branch,
   HEAD and status and fails on differences or missing recorded state. Inspect
   actual diffs and relevant commits too. The check does not verify remote push
   state. Worktree/branch references may have disappeared; do not recreate or
   switch blindly. Report discrepancies before acting and ask when they change
   the meaning of next steps. A moved/deleted worktree never invalidates the note.
4. Summarize the full goal, current segment and next steps, then continue only the
   authorized work under the existing Git/verification rules without requiring the
   user to reauthorize its remaining steps. Resume actionable assigned pending
   work, including coordinator review and scoped follow-ups to assigned workers
   per delegation procedures; listing unrelated tasks grants no authority. Use
   explicit IDs thereafter so another session changing a selector cannot redirect a save.
5. Update the same note using handoff while work remains. A completed segment
   does not complete a broader task. When the full goal is achieved, mark it with
   `agent-backlog complete ID`; retain the note and decisions rather than delete.
