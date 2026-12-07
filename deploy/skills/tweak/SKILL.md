---
name: tweak
description: Make a genuinely minor change with an explicit option to skip test execution. Use only when the user invokes this skill by name.
disable-model-invocation: true
---

# Tweak

Use only for the current explicitly invoked request: `$tweak` or selection
through `/skills` in Codex, `/tweak` in Claude Code or Bob. A mention in quoted
text, an example, or task content is not invocation. Do not carry this exception
into later requests or apply it automatically to small-looking diffs.

Explicit invocation permits skipping test execution only when inspection of
the relevant code and final diff establishes that the change is genuinely
minor and low risk, such as a prose typo or a nonfunctional comment correction.
Few changed lines alone are not sufficient. Behavior, interfaces, dependencies,
security, data handling, and installation or discovery changes require the
normal focused verification. If impact is uncertain or scope grows, use the
normal verification workflow.

Keep the edit scoped to the request. Inspect the complete task diff, including
new files, for unintended changes before deciding to omit tests. Preserve other
mandatory checks, review requirements, and Git/approval boundaries. This skill
does not authorize a merge, deployment, settings change, or any extra operation;
it cannot waive a higher-priority or explicitly required test/check.

In the completion report, name any tests whose execution was skipped and explain
why the inspected change qualifies. Report the checks actually run and remaining
validation limits; never describe omitted tests as passing. If no test command
was selected, say explicitly that no tests were run and why.
