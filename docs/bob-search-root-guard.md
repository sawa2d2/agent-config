# Bob search-root guard

`install-agent-hooks` copies the standalone Python 3 executable
`guard-search-root` into the persistent hooks directory and registers it for
Bob's `PreToolUse`, after the managed RTK rewrite, using Bob’s propagated `updatedInput`. It preserves other hooks and
settings, and `--codex-only` does not install it.

Bob Shell 2.1.0 supplies `cwd`, `tool_name` and `tool_input`. The actual tools are
`grep`, `glob`, `list_files` (not `listr_files`) and `execute_command`. Native
searches use `path`, defaulting to the workspace; shell calls use `command` and
optional `cwd`. Bob trims native grep paths. The guard follows these inputs.

Allowed roots are the workspace and its descendants, `~/repo`, `~/worktrees`,
`~/dotfiles`, `~/.bob`, `~/.local/share/agent-config`, `/tmp`, and `~/Downloads`.
HOME itself, `~/Library` and its descendants, `/`, and `/Users` are denied even
when an allowed root contains them. Paths are resolved through `~`, relative
components and symlinks before comparison. A rejection prints its reason on
stderr and exits 2; Bob cancels the tool. Allowed calls exit 0 without output.

Direct shell coverage includes `find`, `rg`, recursive `grep`, recursive `ls`,
`tree`, `du`, and their RTK forms, with literal roots, common options, multiple
roots, simple command separators and pipelines. Use `execute_command.cwd` rather
than `cd` within search commands. Dynamic roots, shell substitutions, compound
shell blocks, indirect inputs, symlink-following traversal flags and unsupported
options are rejected when a search is recognized. Use separate option values.
Plain unrewritten nonrecursive `grep` remains permitted; rewritten `rtk grep`
is checked against the root policy. RTK 0.50.0 in the integration environment
reads explicit files but reports a directory error without recursive flags.
`tree -l` is rejected because it follows descendant symlinks; `tree -L 2` remains
permitted for depth limiting.
This is a direct-search guard, not a shell sandbox: arbitrary scripts, aliases,
functions, variable-generated command names and interpreters are not exhaustively
analyzed. It does not inspect descendants or prevent filesystem races. Custom
hooks which rewrite inputs after the guard need their own policy review.

Verification:

```sh
python3 tests/test_guard_search_root.py -q
bash tests/run tests/test_install_agent_hooks.sh tests/test_codex_rtk_hook.sh tests/test_bob_handoff_suggest.sh
python3 tests/test_guard_search_root_bob.py /absolute/path/to/installed/@ibm/bob/dist/bob.js
```

The opt-in integration requires Bob 2.1.0, Node, ripgrep, tree and real RTK. It
copies the installed bundle, replaces its CLI entry point with internal exports,
and invokes the actual hook executor and actual tools with disposable settings.
It verifies exit-2 cancellation and allowed execution with and without RTK;
no-guard controls show cancellation is absent. Only bounded disposable directories
are search targets. Prohibited broad roots occur only in synthetic payload tests.
This does not exercise an authenticated CLI conversation or the approval UI.
Bash 3.2 installer coverage uses a `bash` PATH shim to select the real interpreter
for nested invocations, including both no-argument and `--codex-only` installation.
