# Repository Instructions

## Plan changes after merge

- Explicit merge approval for plan-related changes also authorizes the necessary agent-config reinstall from the persistent original checkout (`./install`) and plan restart to activate those merged changes, without additional conversational permission. This scope does not authorize unrelated settings changes or bypass exact merge approval, approval markers, merge preconditions, or runtime approval checks.
- Choose a safe boundary before closing the plan editor: finish the current cockpit response/tool operation and handle its editor-local queue. Preserve unsaved input and plan edits without forcing a save or discarding them; retain the exact workspace, conversation/session associations and notification resume information, including any manual conversation that must be reopened explicitly. Drafts and the local queue are not restored automatically. If existing supported operations cannot preserve that state, report the specific blocker instead of forcing a restart. See [Plan cockpit](docs/markdown-delegation.md) for persistence and recovery limits.
- After successful merge and the necessary reinstall, close and reopen the editor with the existing `plan` entry point at that boundary. Active external workers alone are not a reason to defer this restart; they continue independently and must not be stopped, restarted or duplicated. Preserve original origins, explicit plan/worker bindings, notification delivery state and existing post-success-only archival rules; restarting does not grant merge approval or authorize archival.

## Bash compatibility and verification

- Keep Bash scripts intended for macOS/Linux compatible with macOS's system Bash 3.2 unless the script explicitly requires a newer version. Avoid introducing newer Bash features such as associative arrays, `mapfile`, or `readarray` in those scripts.
- Under `set -u`, Bash 3.2 treats an empty array as unset. For optional argument arrays, preserve the safe expansion `${args[@]+"${args[@]}"}`; plain `"${args[@]}"` can fail when the array is empty.
- When changing a compatible Bash script, run focused existing tests with the usual interpreter and an actual Bash 3.2 executable. Exercise both empty and populated optional arguments. A syntax check alone does not verify runtime behavior.
- Use existing interpreter selectors where available: `BOB_DELEGATE_BASH` for `tests/test_bob_delegate.sh` and `BOB_TEST_BASH` for Bob wrapper cases in `tests/test_cli_wrappers.sh`. For example, with `BASH32` set to the available executable:

  ```bash
  bash tests/run tests/test_bob_delegate.sh tests/test_cli_wrappers.sh
  BOB_DELEGATE_BASH="$BASH32" BOB_TEST_BASH="$BASH32" bash tests/run tests/test_bob_delegate.sh tests/test_cli_wrappers.sh
  ```

  These selectors change only the selected scripts' interpreter, not every script invoked by the tests. Use the tests relevant to the change; do not claim full-suite Bash 3.2 coverage. If Bash 3.2 is unavailable, report the unrun compatibility check explicitly.

## Normative TODO Continuation Specification

With `AGENT_CONFIG_AUTO_CONTINUE=1`, the following watcher contract applies. All other values disable unsolicited Planner and Worker turns. Manual submissions and completion notifications remain available.

```mermaid
flowchart TD
    A[Watcher: 30秒周期] --> B{実行対象の未完了TODOあり?}
    B -->|No| E[待機]
    B -->|Yes| C{Agent稼働中?}
    C -->|Yes| E
    C -->|No| D[Agentを強制トリガ]
    D --> E
    E --> A
```

This diagram is normative, not illustrative. Keep the running watcher alive when work is exhausted. Authorized unfinished executable work must cause an idle agent to resume on the next poll. Internal bookkeeping and optional analysis must not prevent progress. Keep explicit execution authority, approval and duplicate-send boundaries. Ctrl+C cancels the current turn, not the watcher; use `:CockpitPause` and `:CockpitResume` for an explicit watcher pause/resume. Do not modify or remove this specification without explicit user approval.
