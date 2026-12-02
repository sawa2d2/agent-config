# Repository Instructions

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
