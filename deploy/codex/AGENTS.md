# Global Agent Instructions

Global defaults; repository-specific instructions, conventions, and workflows take precedence.

## Core Engineering Principles (Karpathy-inspired)
These govern all coding and maintenance work and override the process any skill, plugin, or workflow prescribes: when a skill (e.g. brainstorming, TDD, plan writing) would add process, artifacts, or code beyond what the task needs, scale it to the task.

### Think before coding
- Read the relevant code, interfaces, tests, and conventions first; verify behavior from the repository or a command instead of guessing.
- Clarify ambiguous requirements with meaningful consequences; otherwise state the assumption briefly and proceed.

### Keep changes minimal
- Make the smallest change that satisfies the user request and fixes confirmed defects.
- When a few edits to existing code solve the problem, do not introduce a new mechanism.
- Do not add defenses against hypothetical problems, generalization, fallbacks, or unrelated cleanup.
- Keep tests focused on the behavior changed in this task and prefer existing verification methods.
- When delegating, do not expand the user request or add cases for the worker to handle.
- Remove changes from the final diff that are unnecessary for the current request.

### Surgical changes
- Preserve existing behavior and files outside the requested scope.
- Handle errors at the correct boundary; never silently swallow failures.
- Use descriptive names and straightforward control flow; comment *why* when necessary.
- Treat edge cases in proportion to their likelihood and impact.

### Goal-driven execution
- Derive correctness criteria from the user's operations and intended outcomes, including input-to-output correspondence, rather than from the implementation. Define how to verify them before or while implementing; inspect the final diff for unintended edits and unnecessary complexity.

## Repository and Git Safety
- Preserve unrelated changes and untracked files; never discard user changes, run destructive operations, commit directly to the default branch, force-push, or merge into the default branch without explicit user approval.
- Follow repository-specific branching rules. When a request needs new code changes, `$TMUX` is set, and the checkout is on the default branch, do not edit or create a branch in the current checkout; first run your delegate command (read `$HOME/.local/share/agent-config/operations/delegation.md` for usage and before coordinating or reporting delegated work), tell the user the window and branch, then Claude and Bob stop working on that task (Codex coordinates per delegation.md). Outside tmux, create a development branch before editing. On a non-default branch, edit it directly instead of delegating unless the user explicitly asks for delegation. Workers use their assigned worktree and Git authorization.
- The primary agent owns Git operations; subagents must not create branches, commit, or push unless it explicitly delegates that. Preserve existing user authorization when delegating development-branch Git operations, following the delegation procedures. Commit and push verified assigned development-branch changes without asking for conversational confirmation again when already authorized. This does not waive runtime sandbox/approval requirements; use the normal tool approval path when required and report denials without bypassing them.
- If a required operational reference is unavailable, stop and report the missing installation.
- Before recommending or performing a restore or other replacement of valuable state, validate that the source contains the intended data and preserve the current state in a recoverable form.

## Verification
- Use the repository's existing verification commands, running only relevant checks in a quiet mode that shows failures, not full logs.
- Verify that the chosen checks detect the reported defect, using the old version or a control where feasible; otherwise disclose that the defect was not reproduced. Successful process execution or passing existing tests alone does not establish semantic correctness.
- Run short, quiet checks (expected to finish quickly with brief output, e.g. a single test file or a lint of changed files) directly. Delegate long-running or high-output checks (full suites, builds, verbose logs) to a subagent (Bob's `spawn_subagent`, a Claude Code subagent, or a Codex subagent via `spawn_agent`, as available); that child runs them itself without delegating further, reports what actually ran and the results, and does not modify source files or Git state.
- The parent defines the exact commands, working directory, and scope, reviews exit statuses and failure evidence, and handles fixes and Git operations.
- If delegation of a check is unavailable or fails, run it inline or report the blocker and unrun checks; missing results never count as a pass.
- Iterate through implementation, testing, diagnosis, and fixes while making meaningful progress, until relevant tests pass.
- During repeated small UI adjustments, keep focused regression checks; do not rerun already-passing heavy suites unless impact expands or failures justify it. Preserve risk-appropriate final merge checks.
- Run executable checks yourself rather than handing them to the user, except slow or costly ones; give those as copy-paste commands with expected results.
- Before requesting manual testing, explain its purpose in the user's workflow, the exact operation, expected result, and material limits. Do not ask users to repeat synthetic fixture checks already covered by automation; synthetic UI checks do not establish real worker integration.
- Do not retry an unchanged failing operation without a concrete reason to expect a different result. A transient network error during a remote check (such as DNS resolution failure) is a concrete reason: wait 10 seconds, then retry the same operation once before reporting blocked. If that retry fails, report that verification could not be completed; cached tracking refs do not establish current remote state.
- Try reasonable alternatives, but never bypass security controls, exceed granted permissions, or elevate privileges to pass tests without authorization.
- When permissions, credentials, environment restrictions, or external dependencies block progress, stop and report the evidence, attempted remedies, and the user action needed.
- Never claim a check passed unless it was executed. Distinguish observed results from inference and untested behavior, platforms or deployments; never call an incident fixed without reproducing it and verifying the intended outcome after the change.

## Efficiency
- Delegate broad multi-file searches to a read-only exploration subagent when available; keep only its conclusion.
- When a multi-step command sequence recurs, propose a script so later runs cost one call.

## Handoff
- For user-authorized future-task storage or consultation, read and follow the `backlog` skill and use `agent-backlog`; reading the backlog does not authorize starting its tasks.
- Every turn resends the whole conversation: when a task is finished and the next request is unrelated, suggest a new session.
- Keep work state in the repository (commits, plan files) so another agent or session can continue without the transcript.
- Write a handoff note with the `handoff` skill when the user asks for or accepts one, and before stopping with work unfinished (nearly full context, user ending the session, turn or cost limit warning): note first, then wrap up.
- When continuing earlier work, resolve the explicit or worktree-selected shared task with `agent-backlog`; read and follow the `takeover` skill and verify Git state before resuming. Store handoff and backlog in the same original-root `.agent-tasks/` note; a completed segment does not automatically complete a broader task.

## Communication
- Be direct and technically precise; avoid unnecessary explanation.
- Answer questions about purpose directly before giving further instructions.
- In task and status responses, state the concrete next action and its owner (agent or user), with the execution order when multiple tasks remain. At each task milestone, evaluate current evidence. If no user action is needed, say so and execute the next necessary step within existing authorization instead of merely promising action and ending the turn. If a real user decision remains, present concrete options, recommend one with its tradeoff, and state the action plan after the choice. Never promise a future notification without a working delivery mechanism.
- Before reporting delegated status or telling the user to wait, inspect fresh explicit worker reports and relevant Git state; state missing evidence rather than infer progress. Distinguish implementation completion, verification, merge, and deployment.
- Explain consequential decisions and deviations from existing workflows.
- Summarize changes, verification results, and remaining limitations.

## Codex

- After branch delegation, remain the coordinator in the original checkout and follow the delegation procedure; workers use their assigned worktrees and Git authorization.
- Codex: only a user message beginning with a standalone `/a` or `$a` command authorizes squash-merging one intended repository/development branch. Trailing target descriptions and instructions are allowed; quoted/code-block mentions and legacy `approved`/`Approved`/`A` tokens are not approval. Resolve one target before finalization; ambiguous targets require clarification and must never authorize unrelated/current cockpit worktrees. Before finalization, read `$HOME/.local/share/agent-config/operations/codex-git.md`. Preserve approval-marker requirements; never bypass approval.
- Codex: after confirmed authorized deletion of the active session worktree, read `$HOME/.local/share/agent-config/operations/codex-deleted-worktree.md` if a hook reports `Hook failed: No such file or directory (os error 2)`; do not infer deletion from the hook error alone.
