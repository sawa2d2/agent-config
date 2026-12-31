---
name: delegate
description: Start the current agent in a tmux window or pane for a task in a new development branch or an existing directory.
---

# Delegate

Read `$HOME/.local/share/agent-config/operations/delegation.md` before
launching or reporting work. If it or the required launcher is missing, stop
and report the missing installation; do not recreate the workflow manually.

In the plan cockpit, use the configured Worker provider (Bob by default).
Elsewhere use the originating agent's launcher. Claude Code uses `agent-delegate`, Bob
Shell uses `bob-delegate`, and Codex uses `codex-delegate`. This skill requests
that existing workflow, including when explicitly invoked on a development
branch; it does not mean an in-process subagent.

Use the user's task, target repository/directory and requested window/pane.
For branch work, choose a descriptive new branch when none is supplied. Pass
an explicit prompt with the task, necessary context, verification and existing
Git authorization/restrictions. Omit the prompt only for an explicitly selected
shared task as described in the procedure. If neither a task nor an authorized
selection is available, ask what to delegate instead of inventing work.

For an existing directory, use `--cwd` with an explicit prompt; do not create
a branch/worktree. For authorized implementation, the worker may commit the
verified assigned change on the checked-out development branch without
separate commit permission. This grants no commit authority on the default
branch or for read-only investigations or reviews. Direct `--cwd` pushes
require task authorization. The Planner’s `use:` route forbids pushes. Use
`--pane` only when requested. Follow the procedure's model selection and
target-repository rules. Quote paths and prompts as shell arguments; do not
evaluate user text as shell code.

For Bob branch work from a Planner, run `bob-delegate --repo ROOT
--worktree-subdir RELATIVE BRANCH PROMPT` through PATH from the current plan
workspace; omit `execute_command.cwd` or keep it at that workspace. Preserve
exact selected task binding and existing approval/subdirectory rules. Bob also
retains branch invocation from the intended checkout without `--repo`.
Otherwise run the launcher from the intended checkout. Require its startup check to
succeed. Report the actual target branch/directory and window/pane. On an
ambiguous launch failure, inspect retained state before retrying; never launch
a duplicate blindly. Preserve runtime approvals and all existing safety rules.
After branch delegation Claude and Bob stop working on that task; Codex stays
in the original checkout as coordinator and reviews explicit worker reports
and Git results. At resume/work boundaries, continue authorized assigned work
and send necessary scoped follow-ups to assigned workers through the procedure,
without repeated permission. Keep actual state in existing task progress rather
than append Next notes and stop. Launch success alone does not establish task
completion; preserve origin ownership, explicit bindings and merge approval.
