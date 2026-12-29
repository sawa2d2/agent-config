# Merge approval

A human authorizes one squash merge by submitting `A` in the intended development worktree or by submitting `A "/absolute/worktree"` with its exact root. The command occupies the whole message.

Use the same plain text in Codex, Bob and Claude. Each wrapper sets
`AGENT_APPROVAL_DIR`. Its UserPromptSubmit hook records the SHA256 of the
resolved worktree root in that directory. A bare grant uses the current Git
worktree. A cockpit can submit the quoted absolute root, including spaces.
The target must be a checked-out development branch. Default branches and
detached HEADs cannot receive approval. An unavailable hook or missing or
expired marker stops finalization. Never create or transfer a marker yourself.

The OCP Merge reply displays the same targeted text. Its quoted path must
match `reply.worktree`. Registration and polling confer no authority.
Only the human submission activates the existing delivery path.

## Partial publication

Submit exactly `P` in the intended development worktree or `P "/absolute/worktree"`
in the cockpit. The same submission hook records a separate one-hour grant
for that root, branch, plan binding and committed HEAD. Numbers such as P1
describe successive publications. The literal command is always `P`.

Verify the approved HEAD with the relevant project checks. Stop on failure,
a changed HEAD or a dirty checkout. From the primary checkout with the origin
default branch checked out, run:

```sh
agent-task partial --worktree "/absolute/worktree" -m "Summarize this increment"
```

The command checks the binding, publication policy (including `push: deny`)
and exact squash tree. It pushes the increment to origin and merges that
squash back into the development branch, preserving both parents. Continue
in the same worktree and session. No task is archived, branch removed or
finalization receipt issued. Each further increment requires a new P.

If publication succeeded but synchronization stopped, inspect the failure
and rerun the same command before further edits. It checks the recorded
commit against origin and resumes synchronization without another squash.
Never break a repository lock or recreate a marker. Use a separate human
A for finalization. If HEAD is still the exact synchronized commit, run the
same online `agent-task finish --worktree "/absolute/worktree" -y -m "Summary"`
command. It verifies the published squash on both local and remote default
branches and uses that commit for the receipt and archival. The default
branch stays unchanged.

## Discard

Only a human submission of exactly `D` in the development worktree or
`D "/absolute/worktree"` authorizes discard. The one-hour grant covers the
selected root, branch, committed HEAD and plan binding. From the primary
checkout with the origin default branch checked out, run

```sh
agent-task discard --worktree "/absolute/worktree"
```

Stop on staged, unstaged or untracked changes, an interrupted publication
or remote work missing locally. Discard removes the clean worktree and
development branch locally and on origin, including unpublished and unmerged
commits. Earlier partial squashes remain on the default branch. The worker
ledger records the discard separately. Without a unique worker, the record
is stored in the common Git directory. The plan remains open without an
integration receipt or archive entry.

## Finalization

- For a cockpit selection carrying a plan task ID, include `agent-task bind ID` in the authorized worker's instructions and run it from the assigned development branch before finalization. Never infer an association from task text or branch names. Normal integrated `gfinish` captures the explicit association before deleting the worktree and records a verified squash receipt after successful default push (or authorized offline local merge), before any feature cleanup, and archives only after full success. After cleanup failure, `agent-task complete ID` recovers from the receipt. The explicit `A` requirement and all existing merge preconditions still apply. Worker completion, checks, commits and pushes do not archive anything. Without agent-task or a binding, gfinish works normally; helper errors stop finalization. `agent-task finish` captures evidence for older gfinish, including post-success-only callbacks, and also permits non-plan work. Land agent-config first and use this wrapper during staged deployment; direct older gfinish cannot provide the receipt. If merging succeeds but archival fails, stop: use the printed `agent-task complete ID` to retry archival only, without rerunning the merge or creating an approval marker. Preserve the receipt until that succeeds.

- The grant covers resolving conflicts with main/the default branch on that development branch, preserving both intended changes, focused verification, committing/pushing the resolution, and retrying `gfinish -y -m "<concise branch summary>"` without a new conversational approval once the working tree is clean and verified. Inspect the actual gfinish implementation and approval-marker lifecycle first. Merge the current default ref into the development branch to recover, never resolve in the default checkout or rebase a published branch. Let gfinish handle remote synchronization; unpushed commits alone must not block execution or require a separate push. Ask only when conflict resolution requires choosing between incompatible intended behavior. Stop and report unrelated failures, permission/credential errors, failed verification, or lack of progress; never force-push. Retry only a diagnosed default-branch conflict after recovery makes progress, with clean verified state and valid worktree-scoped approval. Preserve marker expiry and all other safety checks; never fabricate, refresh, restore or bypass an approval marker. Conflict retries depend on the companion dotfiles gfinish change that retains the existing marker on detected default-branch merge conflicts by consuming it only after successful conflict detection. If the installed gfinish still consumes it before detecting conflicts, or the marker expires, stop and report the missing valid approval; do not recreate it. Changing the externally managed implementation or installed user settings requires separate authorization.

- For GitHub Web UI completion, explicitly register the existing bound plan ID with `agent-task bind-pr ID https://github.com/OWNER/REPO/pull/NUMBER`. `agent-task reconcile` checks the recorded PR identity and merged evidence, then persists a receipt and reuses archival. It never performs a merge and needs no new `A` approval to observe a completed Web UI merge. Do not infer associations from branch deletion or a latest selection. Unmerged closes and API failures do not archive. Dotfiles' shell fetch/pull wrapper invokes reconciliation after successful sync; other Git clients need the explicit command. Keep gfinish's scoped approval-marker requirement unchanged.

- With the matching dotfiles gfinish, run `agent-task finish --worktree "/absolute/worktree" -y -m "branch summary"` from the primary checkout after exact approval of that target. The wrapper reads the binding and worker association at the named root, then passes the target and remaining arguments to gfinish from the caller's directory. gfinish checks the target's approval and owns branch-list removal after cleanup. Older gfinish requires invoking the wrapper from the development worktree without the target option.

- For delegated branches without a plan task ID, use `agent-task finish` with the usual gfinish arguments after explicit `A` approval. It records unified completion history from the explicit worker association and verified finalization receipt, without selecting or removing a plan item. Direct gfinish plan hooks do not record unbound workers. After history failure, retry only `agent-task complete-worker WORKER_ID`; this requires the persisted finalized receipt. Deploy the matching agent-config runtime before relying on this behavior.

## Opt-in automatic integration (Codex detached Worker)

The human may explicitly configure `merge: auto` plus `verify: COMMAND` in the saved
`agent-target` block of a new, confirmed plan task. The default is manual; `push: deny`
always wins. For one bound Codex Worker with explicit transferred ownership and an agreed
spec, complete work and report exact commits/checks, then invoke
`agent-task finish --auto -y -m "summary"` from the assigned worktree.
The existing independent reviewer must approve the exact report/commit; the configured
command is executed on the exact candidate squash in a disposable checkout,
or a matching successful tree receipt is reused under the explicit policy below. Any conflict,
rejected review, failed check, changed base/feature or open human action stops publication.
Repair the feature and report/retry within the same agreed scope; escalate actual ambiguous
decisions or permission failures. Never fabricate A, change the merge/verify policy,
or bypass runtime permissions. Existing manual, multi-branch and offline finalization are
unchanged. The plan watcher can resume the exact unfinished opted-in worker.
Deploy matching agent-config and dotfiles before enabling the option.

### Optional seen verification reuse

In the same saved block, `verify-cache: ./scripts/verification-fingerprint`
opts into speculative verification and exact-tree reuse. The fingerprint
command must output a stable, nonempty identity covering all external inputs
to the check (toolchain, dependencies, configuration and relevant environment).
Enable it only for checks whose result depends on the tracked tree and those
inputs, not on commit identity, mutable history, time or other untracked
state. It runs inside a disposable checkout and must not modify it.

The existing seen watch can check immutable prefixes for opted-in bound tasks
across Planner owners. The final queue reuses only successes matching the
candidate tree, configured command, fingerprint command and environment
identity. A missing/mismatched fingerprint or receipt triggers the normal
check. Independent review, exact candidate, DAG, policy, freshness and
publication checks remain mandatory. Failures are evidence, never receipts;
no new approval or cross-task authority is granted.

## Checking the Bob 2.1.0 path

Run the installed bundle and the finalization gate against temporary worktrees:

```sh
GFINISH_TEST_EXECUTABLE=/absolute/path/to/gfinish node tests/test_bob_approval_runtime.mjs /absolute/path/to/native/bob
```

The fixture runs Bob's clear, Enter, skill expansion, submission and command-hook
code. Authentication, storage and model execution are outside the fixture.
After clearing, `A` reaches the hook literally. With the legacy skill fixture, Bob expands `$a` before the hook.
With hooks disabled, even `A` produces no marker. The temporary repository has
no remote so a valid grant can pass the approval gate without completing a merge.
