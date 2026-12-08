# Codex Git operations

Read before finalizing a branch.

The installed `a` skill supplies discovery: use `$a TARGET` in Codex (or `/skills`
then `a`) and Bob, and `/a TARGET` in Claude. Codex has no custom bare `/a` slash
entry. Hook recognition alone does not register an input candidate; source
changes require separately authorized installation before use in live clients.

Bob Shell 2.1.0 expands `$a` before `UserPromptSubmit`. The repository wrapper
uses `scripts/bob-launch.mjs` and synchronous Node 24 module hooks to preserve
literal leading approval commands across that expansion. It verifies the
package name, version, release commit, entry path and full bundle SHA256 before
changing two in-memory expressions; it never edits the installed Bob bundle.
Normal skill discovery and the expanded message sent to the model remain intact.

The reviewed path is `sendPrompt` → `preparePrompt` → `submitTurn` / `runTurn`
→ `applyInput` → `UserPromptSubmit`. `preparePrompt` associates its literal
input with the fresh metadata object's identity in a private WeakMap; only that
same object can supply the raw hook prompt. Display `meta.mask`, serialized
metadata, model output and a pasted expansion cannot establish this association.
Do not parse the expansion's `User request:` section or manufacture a marker.
The existing marker hook alone resolves targets and writes the marker.

The adaptation supports the reviewed `@ibm/bob` 2.1.0 release
`8afc0007b9b524c0700762ab7d9420972ae60b03` on Node 24. Unknown/updated builds,
alternate executables and missing Node retain their original launch behavior
with a diagnostic, without this adaptation. Approval then depends on the
original hook receiving a literal command; expanded text remains rejected.
Re-review the raw-input path and digest before supporting another build.
Direct native Bob invocations bypass the wrapper. ACP has a separate prompt
path and is not covered by this interactive-chat adaptation. `/a` is not Bob's
skill discovery syntax. Without a valid marker, finalization remains blocked.

The history explains the integration gap: `d0efb74` introduced human-only
approval markers; `eb8df40` changed approval to leading `/a` or `$a` and added
the `a` skill, but tested raw hook events without Bob's preceding expansion.
Rejecting `$a` was not an intended fence. This fix preserves the fences instead
of treating expanded instruction text as human approval.

Verification with the installed executable (Node 24):

```bash
node tests/test_bob_approval_runtime.mjs /absolute/path/to/native/bob
node tests/test_bob_approval_runtime.mjs /absolute/path/to/native/bob --baseline
```

The first must pass; the baseline deliberately fails on the missing `$a`
marker. The test executes the installed bundle's preparation, submission,
task-manager and command-hook code against temporary Git worktrees. CLI
bootstrap, authentication, storage and model execution are fixture boundaries;
this is not an authenticated interactive UI test. It checks exact targets,
normal skill expansion, pasted/quoted/embedded commands, default branches,
other skills and untrusted metadata. Existing marker and wrapper tests cover
shared approval rules and launch compatibility.

Approval command syntax: `/a [TARGET] [instructions...]` or `$a [TARGET] [instructions...]` at the start of the user message (up to three leading spaces). TARGET is an exact checked-out development branch in the session's repository, or an absolute/relative worktree root path (quote paths containing spaces). For example, `/a fix/task merge after checks` or `$a "/path/to/other worktree" 検証後にマージ`. A bare command selects the session's current development worktree only; it cannot approve a default-branch cockpit. With no cached origin/HEAD, the hook conservatively treats the primary checkout's branch as the default. Natural-language descriptions that cannot resolve to one target require clarification and a new command naming the exact branch/path. The hook does not infer targets from a plan selection, worker status, or task prose. Instructions after TARGET apply only to that target; multiple explicit targets require clarification. Only the resolved worktree receives the existing path-keyed marker. Do not manufacture or transfer markers after clarification. The marker protocol, expiry, conflict retry, finalization and archive rules below remain unchanged.

- For a cockpit selection carrying a plan task ID, include `agent-task bind ID` in the authorized worker's instructions and run it from the assigned development branch before finalization. Never infer an association from task text or branch names. Normal integrated `gfinish` captures the explicit association before deleting the worktree and records a verified squash receipt after successful default push (or authorized offline local merge), before any feature cleanup, and archives only after full success. After cleanup failure, `agent-task complete ID` recovers from the receipt. The explicit `/a` or `$a` requirement and all existing merge preconditions still apply. Worker completion, checks, commits and pushes do not archive anything. Without agent-task or a binding, gfinish works normally; helper errors stop finalization. `agent-task finish` captures evidence for older gfinish, including post-success-only callbacks, and also permits non-plan work. Land agent-config first and use this wrapper during staged deployment; direct older gfinish cannot provide the receipt. If merging succeeds but archival fails, stop: use the printed `agent-task complete ID` to retry archival only, without rerunning the merge or creating an approval marker. Preserve the receipt until that succeeds.

- Codex: only a user message beginning with a standalone `/a` or `$a` command authorizes squash-merging one intended repository/development branch. Trailing target descriptions/instructions are allowed; quoted/code-block mentions and legacy `approved`/`Approved`/`A` tokens are not approval. Resolve one target first; ask for clarification on ambiguity, never approve unrelated/current cockpit worktrees. That same approval covers resolving conflicts with main/the default branch on that development branch, preserving both intended changes, focused verification, committing/pushing the resolution, and retrying `gfinish -y -m "<concise branch summary>"` without a new conversational approval once the working tree is clean and verified. Inspect the actual gfinish implementation and approval-marker lifecycle first. Merge the current default ref into the development branch to recover, never resolve in the default checkout or rebase a published branch. Let gfinish handle remote synchronization; unpushed commits alone must not block execution or require a separate push. Ask only when conflict resolution requires choosing between incompatible intended behavior. Stop and report unrelated failures, permission/credential errors, failed verification, or lack of progress; never force-push. Retry only a diagnosed default-branch conflict after recovery makes progress, with clean verified state and valid worktree-scoped approval. Preserve marker expiry and all other safety checks; never fabricate, refresh, restore or bypass an approval marker. Conflict retries depend on the companion dotfiles gfinish change that retains the existing marker on detected default-branch merge conflicts by consuming it only after successful conflict detection. If the installed gfinish still consumes it before detecting conflicts, or the marker expires, stop and report the missing valid approval; do not recreate it. Changing the externally managed implementation or installed user settings requires separate authorization.


- For GitHub Web UI completion, explicitly register the existing bound plan ID with `agent-task bind-pr ID https://github.com/OWNER/REPO/pull/NUMBER`. `agent-task reconcile` checks the recorded PR identity and merged evidence, then persists a receipt and reuses archival. It never performs a merge and needs no new `/a` or `$a` approval to observe a completed Web UI merge. Do not infer associations from branch deletion or a latest selection. Unmerged closes and API failures do not archive. Dotfiles' shell fetch/pull wrapper invokes reconciliation after successful sync; other Git clients need the explicit command. Keep gfinish's scoped approval-marker requirement unchanged.

- For delegated branches without a plan task ID, use `agent-task finish` with the usual gfinish arguments after explicit `/a` or `$a` approval. It records unified completion history from the explicit worker association and verified finalization receipt, without selecting or removing a plan item. Direct gfinish plan hooks do not record unbound workers. After history failure, retry only `agent-task complete-worker WORKER_ID`; this requires the persisted finalized receipt. Deploy the matching agent-config runtime before relying on this behavior.
