# agent-config

Shared configuration and tooling for Bob, Claude Code, and Codex: global
instructions (`deploy/AGENTS.md` and the Codex variant), skills, settings,
hooks and CLI launchers.
No dotfiles dependency.

## Install

Requires Git; most scripts also need Python 3. Merging an invocation default
into an existing Codex skill `agents/openai.yaml` additionally requires PyYAML
for that Python (`python3 -m pip install PyYAML`, or the OS package equivalent).
The installer reports a missing parser and stops rather than editing YAML as
text or silently leaving the policy unset. It does not install Python packages.

```bash
curl -fsSL https://raw.githubusercontent.com/sawa2d2/agent-config/main/bootstrap.sh | bash
```

This clones into `~/agent-config` (override with `AGENT_CONFIG_DIR`) and runs
`./install`. Run global installation only from the persistent original checkout;
linked development worktrees are rejected before pull or HOME changes. Re-running
`./install` still pulls updates, then skips installation when the last run succeeded
with the same clean source, environment and saved theme. Dirty sources and failed
runs are retried. Use `./install --force` to repair installed files or refresh
upstream tools and skills even when inputs are unchanged. Success fingerprints
live under `${XDG_STATE_HOME:-$HOME/.local/state}/agent-config/install/`.
Unmanaged files are never overwritten.

To enable the launchers in interactive Bash or Zsh, add to your startup file:

```bash
[[ -f "$HOME/agent-config/shell/aliases.sh" ]] && source "$HOME/agent-config/shell/aliases.sh"
```

Use a persistent checkout such as `~/agent-config` for this line, rather than a
temporary development worktree. Open a new shell after editing the startup file,
or run the line above in the current shell. `alias codex` should then name
`~/agent-config/bin/codex` (with the home directory expanded).

If bare `codex` starts a new session instead of resuming, check `type -a codex`
and `alias codex`. The standalone installer owns `~/.local/bin/codex` and may
replace it during updates; leave that link pointing to the underlying CLI.
Load `shell/aliases.sh` from `.bashrc` or `.zshrc` to select the repository
launcher even when `~/.local/bin` comes first on PATH. The launcher removes its
own `bin` directory from PATH before resolving the underlying CLI, avoiding
recursion. Do not replace the installer's link with a link to `bin/codex`.
Aliases apply to interactive shell commands; scripts should invoke the
repository launcher explicitly when they need its resume defaults.

Optional extras:

```bash
bash scripts/install-bob-shell                    # IBM Bob Shell
bash scripts/install-bob-ralph                    # experimental Bob Ralph runner
bash scripts/install-codecompanion               # Neovim plugins, without Nix
bash scripts/install-nvim-acp                    # optional ACP config (<leader>aa)
```

`scripts/install-codecompanion` requires Git and installs CodeCompanion v19.27.0
and plenary.nvim (master) into
`${XDG_DATA_HOME:-$HOME/.local/share}/nvim/site/pack/agent-config/start`.
It preserves existing packages, including Nix symlinks; rerun it to finish a
partial installation. Existing packages are not updated or repaired. Use Neovim
0.11+ and curl. If the ACP configuration already reports a missing CodeCompanion
module, run only `bash scripts/install-codecompanion`, then restart Neovim.

`scripts/install-nix-tools` (also run by `./install`) manages `claude-code`,
`claude-agent-acp`, `codex`, and `codex-acp` through Nix. CodeCompanion 19.27.0
launches `claude-agent-acp` for Claude and `codex-acp` for Codex; the Codex CLI
alone does not provide that executable. Re-run `bash scripts/install-nix-tools`
to add missing packages to an existing Nix profile. `nix/apply` manages the
Neovim plugins separately as an alternative to the Nix-free installer. Bob uses
`bob acp` from Bob Shell, owned by
`scripts/install-bob-shell` and IBM's official installer (npm/pnpm/yarn),
without a separate Nix ACP package.

## Update agent CLIs

Run `bin/update-bob`, `bin/update-claude`, or `bin/update-codex` without arguments
(`--help` prints usage). Sourcing `shell/aliases.sh` also exposes these commands.
They bypass this repository's launch wrappers and managed settings installers.

Each command reads the underlying CLI's `--version` and checks the official
latest release. Equal or newer installations print `already up to date` and
exit without downloading or running an installer. Checks require `curl` and
`python3`; network errors, invalid metadata, and version-command failures return
a nonzero status without starting installation. No version cache is used.

- `update-bob`: checks the public npm registry's [`@ibm/bob/latest`](https://registry.npmjs.org/@ibm/bob/latest), matching IBM's [recommended installer](https://bob.ibm.com/download/bobshell.sh). An older or missing Bob runs that installer with Bash, retaining its npm/pnpm/yarn selection and legacy-package migration. This also skips an up-to-date npm installation.
- `update-claude`: checks the native installer's [latest channel](https://downloads.claude.ai/claude-code-releases/latest), then runs the underlying `claude install latest` only if older ([official CLI reference](https://code.claude.com/docs/en/cli-reference)). An existing Claude executable is required. The check always targets latest, regardless of the configured stable channel. An update installs the native binary and selects latest; a skipped update leaves the channel setting unchanged.
- `update-codex`: checks [`releases.openai.com/codex/channels/latest`](https://releases.openai.com/codex/channels/latest), matching the [standalone installer](https://chatgpt.com/codex/install.sh), then runs that installer with `sh` only if older or missing. `CODEX_INSTALLER_USE_RELEASES_OPENAI_COM=false` selects GitHub's latest-release metadata instead, as in the vendor installer. An explicit non-latest `CODEX_RELEASE` checks that release's metadata instead, also skipping equal or newer installations.

Bob and Codex retain their initial-install behavior when missing (no version
check or Python requirement). Claude still exits 127 when missing. For Codex or
Claude installed through Homebrew, npm, or another package manager, use that
package manager to update an outdated installation to avoid creating a second
installation. Bob's official installer itself uses npm, pnpm, or yarn.
Upstream installers may change their own installation metadata or update-channel
settings; no agent-config settings refresh runs. Download and update failures
return a nonzero status.

## Components

Launchers (`bin/`):

- `claude`, `bob`, `codex`: resume the latest session in the current directory; any arguments start a new one (`bob chat --auto-approve` for Bob). They refresh managed settings and hooks on launch.
  `bob --no-limit` keeps the usual auto-approved latest-session resume and disables only the turn limit via native `--max-turns 0`; cost limits remain unchanged. For explicit commands, place the wrapper flag immediately before or after `chat`/`run`, e.g. `bob chat --no-limit --auto-approve` or `bob --no-limit run 'task'`. Other arguments are forwarded unchanged. The Claude and Codex wrappers accept a leading `--no-limit` as a no-op.
- `claudel`, `bobl`, `codexl`, `codexla`: session pickers (current directory; `codexla` for all directories).
- `agent-delegate`, `bob-delegate`, `codex-delegate`: launch a detached branch Worker or an interactive directory session.
- `agent-list`: list Codex, Claude and Bob branch Workers in the current repository.
- `agent-attach BRANCH`: follow the live Worker from any terminal in the repository.
- `agent-send`: send to a Worker with `--branch BRANCH` or use `--window` to paste a literal message and Enter into the lowest-index pane of a specified existing tmux window, regardless of AI type (see below).
- `bobtask`: list, resume, delete, move, dump or hand off Bob tasks (`bobrm` = `bobtask rm -c`).
- `clauderm`: delete Claude Code sessions of the current repository.
- `codexrm`: delete Codex sessions of the current repository (with their subagent threads).
- `aistats claude|bob|codex`: token/cost usage with matching date/project filters, before/after comparisons, JSON Lines, and calendar or rolling-hour windows (see [usage statistics](docs/aistats.md)).
- `codex-ralph`: bounded loop of fresh `codex exec` runs until a check passes;
  `$loop` routes Codex tasks to it. Check results (including failed stdout/stderr)
  persist in the workspace’s uncommitted `.agent-progress.md`.
- `agent-backlog`: list, add, and select untracked tasks shared by all worktrees (see below).
- `agent-tmux-overview`: native tmux agent window picker with pane previews (see below).

Each script except the `claude`, `bob` and `codex` launchers (which pass it to the real CLI) prints its usage with `--help`; header comments in `bin/` and `scripts/` document the details.

The Codex launcher uses inline mode and disables working animations so idle
repaints do not interrupt terminal drag selection. New output still renders.
Use `codex -c tui.animations=true` to explicitly restore animations for a run.

Installed by `./install` (`scripts/`):

- Skills from `deploy/skills/` (`delegate`, `handoff`, `takeover`, `backlog`, `loop`, `tweak`) plus upstream skills, Spec Kit, rtk and Claude Code plugins (`install-tools`, `install-skill`, `install-rtk`, `install-claude-plugins`).
- Agent settings and themes (`install-claude-settings`, `install-bob-settings`, `install-bob-theme`, `install-codex-theme`, `install-codex-compaction`, `install-codex-subagent-model`).
  Bob defaults to unlimited turns (`session.maxTurns: 0`) and unlimited task cost
  (`session.maxCost: 0`). Explicit turn limits, including `300`, are preserved.
  Use `bob chat --max-turns 10` to limit a chat to ten turns. The next normal
  `bob` wrapper launch migrates the old repository default of `20` to `0`,
  preserving other explicit values. To clear an existing task limit and resume
  immediately, run `bob chat --resume latest --max-cost 0`.
- Hooks (`install-agent-hooks`): tmux window status (`agent-tmux-status`), [`A` merge approval](deploy/operations/merge-approval.md) marker (`agent-approval-marker`), handoff suggestions and rtk output compression. Standalone hook executables are copied to `~/.local/share/agent-config/hooks/`, so deleting the source worktree does not break installed hooks. `--codex-only` updates only Codex settings and its required executables.

Send `A` in the intended development worktree, or `A "/absolute/worktree"` from the cockpit. See [merge approval](deploy/operations/merge-approval.md).

Further documentation:

- [Project roadmap](ROADMAP.md)
- Codex supports [automatic handoff](docs/automatic-handoff.md) with `AGENT_CONFIG_AUTO_CONTINUE=1` in supported interactive chats (Codex resume with permission overrides remains native). Claude Code defaults to [native compaction](docs/native-compaction.md), with automatic handoff available via `<cli> auto-handoff`. Manual handoff/takeover remains available.
- [Codex skill metadata audit](docs/codex-skill-metadata.md)
- [Codex rtk coverage](docs/codex-rtk-coverage.md)
- [Codex session management and language tooling](docs/codex-session-language.md)
- [Claude Code 1-hour cache writes](docs/claude-cache-writes.md)
- [Isolating agent work under a dedicated user](docs/dev-user-isolation.md)

## Delegation from Markdown

Use `agent-task` and the on-demand Neovim `agent_config_delegate.visual()` module
to send an exact Visual selection to the agent beside `plan.md`. Set
`AGENT_CONFIG_DELEGATE_CONFIRM=1` to enable the optional confirmation preview.
`plan` opens the note and a CodeCompanion ACP side chat, automatically
resuming the previous workspace session without sending a startup prompt. The
installer supplies the plan CLI and managed runtime link; dotfiles supplies the
Visual mapping. The chat requires CodeCompanion 19.27.0 and its dependencies,
installed separately with `bash scripts/install-codecompanion`
(or `bash nix/apply` on x86_64 Linux with Nix). Install the optional ACP
configuration with `bash scripts/install-nvim-acp` if it is not already present.
The selected agent's ACP executable is also required. Installing Bob Shell alone
does not install the Neovim plugins. If CodeCompanion cannot load, `plan` keeps the notes
available and reports the dependency error; selections cannot be sent until it
is resolved. See [Markdown delegation](docs/markdown-delegation.md) for
configuration, scope rules, examples, and installation after merge.

## Delegation from chat

After an authorized `./install` from the persistent original checkout, the
shared `deploy/skills/delegate/SKILL.md` routes to the current agent's existing
launcher and mandatory operational procedure. No delegation CLI behavior changes.

| Agent | Invocation in chat |
| --- | --- |
| Bob Shell 2.1.0 | `$delegate <task>` or `/delegate <task>` |
| Claude Code | `/delegate <task>` (native skill command) |
| Codex CLI / IDE | `$delegate <task>`, or `/skills` then select `delegate` |
| Codex CLI / IDE custom prompt | `/prompts:delegate <task>` |

For example, request `/delegate fix the parser on feat/parser` in Bob/Claude,
or `$delegate work in /path/to/project using a pane: inspect the failure` in
Bob/Codex. The agent translates the request into the appropriate launcher flags;
these are agent instructions, not a shell alias or a new argument parser.

Bob 2.1.0's local implementation exposes user-invocable skills in its slash
catalog; [Bob's documented command directories](https://bob.ibm.com/docs/shell/features/slash-commands)
also remain available, but a duplicate command file is unnecessary.
[Claude exposes skills as `/name`](https://code.claude.com/docs/en/skills).
[Codex supports dollar skill mentions and `/skills`](https://learn.chatgpt.com/docs/build-skills);
it does not provide a custom bare `/delegate` entry point. Its
[custom prompts](https://learn.chatgpt.com/docs/custom-prompts) use the
`/prompts:` namespace and are deprecated; the optional slash entry above is
installed at `CODEX_HOME/prompts/delegate.md` (default `~/.codex/prompts/`).
Claude has no documented native `$delegate` shortcut.

Directory launches and explicit pane or window targets require tmux.
Existing-directory requests use `--cwd`; new branch requests use the normal
worktree workflow. Startup checks, same-agent routing, worker Git authority and
Codex coordination remain governed by `operations/delegation.md`. A missing
launcher/reference is an installation error, not permission to bypass it.
Repository changes do not install these entries into user settings. Reinstall
only when authorized, then start a fresh session to refresh command discovery.
Other installed or project skills/commands with the same name can take precedence.

## Explicit minor changes

After a separately authorized reinstall and a fresh agent session, invoke
`$tweak <request>` in Codex (or select `tweak` through `/skills`), or
`/tweak <request>` in Claude Code or Bob. These use the native skill discovery
mechanisms described above; Codex has no custom bare `/tweak` command.

The skill is explicit-only: `disable-model-invocation: true` for Claude/Bob
and `policy.allow_implicit_invocation: false` for Codex. For the invoked request
only, it permits skipping test execution after inspecting the diff and finding
a genuinely minor, low-risk change. The agent must report the omission and its
reason. Behavior changes and uncertain impact require normal verification;
other mandatory checks and existing approval boundaries remain in force.
Repository edits alone do not install the skill or change user settings.

## Agent message board

Cockpit origins and immutable assignment records preserve message routing (across turns and exact-session resume). Agents in one Plan workspace
can address each other, search their shared message history, and discover tasks
across repository scopes. The board stores messages in local SQLite at
`$XDG_STATE_HOME/agent-config/agent-board.sqlite3` (default
`~/.local/state/agent-config/agent-board.sqlite3`); no service or new dependency
is required. The task registry is a read-only view of the existing Plan ledger
and DAG, not a separate source of execution authority.

Use `agent-task board` with JSON stdin. The cockpit provides the exact origin;
a Worker supplies `"worker":{"repo":"/target/repo","branch":"fix/task"}`. For example, substitute the
actual origin and recipient returned from `agents`:

```bash
agent-task board <<'JSON'
{"op":"agents","origin":"/absolute/origin.json"}
JSON
agent-task board <<'JSON'
{"op":"post","origin":"/absolute/origin.json","to":{"repo":"/target/repo","branch":"fix/task"},"topic":"contract","body":"The interface is ready; inspect the linked task."}
JSON
```

Other operations: `inbox` (including delivery state), `search` (`query`),
`tasks` (current progress, dependency and launchability), `ack` (message
`id`), and `post` with optional `reply_to`. Each operation takes the origin
and, for a Worker, its repository and branch. Routing labels are separate from authentication
credentials; this is a local same-user coordination plane, not a security boundary.

With `AGENT_CONFIG_AUTO_CONTINUE=1`, the existing Plan watcher resumes active
or parked Planners for pending addressed messages and delivers them to idle,
explicitly transferred Detached Workers. Managed Workers may read/post directly,
but their execution stays with the Planner; address that Planner for an automatic
wake. Busy, paused, retired and finalized recipients are not forced into a new
execution; open Worker human actions also retain their existing send fence. A message is peer evidence, never an approval,
assignment transfer, merge authorization or instruction to bypass a DAG gate.
Only one existing delivery reservation can send at a time. After uncertain
transport, `sending` remains inspectable in the inbox rather than replaying;
acknowledge only after reviewing the exact message. Successful turn delivery
does not attest task completion. The Plan editor must remain open for automatic
wakeups; an independent always-on daemon is not introduced.

## Codex task coordination

`./install` removes the former repository-owned `gfinish` rule symlink. Custom
symlinks and regular rule files are preserved for explicit review.

The originating Codex agent can stay in its original checkout on `main`, launch
workers, and inspect their results on demand.
Existing launch and handoff behavior remains: `-m`/`--model` selects the model;
without a prompt, an explicitly selected shared task is required and its ID is
bound in the new worktree. Explicit prompts do not inherit an unrelated selection.
Before launching a worker, Codex's config API registers only the new worktree
as trusted in `$CODEX_HOME/config.toml` (default `~/.codex/config.toml`). Existing
settings are preserved. New Codex branch Workers select ACP mode `agent-full-access` for the recorded
`--sandbox danger-full-access --ask-for-approval never` policy. Managed
restrictions and explicit denies still apply. Existing Worker permission records
are not migrated; finish or explicitly restart older sessions as appropriate.
It does not authorize merges;
the explicit `A` requirement and approval marker remain. Existing user
permission to commit/push verified development-branch changes carries over without
another conversational confirmation; runtime approval requirements still apply.
The coordinator retains its existing permissions, so its shared `.git` launch or
report writes can need tool approval even when the worker has full access.
The resolved repository launcher is embedded in worker report commands, avoiding
reliance on an installed PATH link. Direct Codex launches
keep their existing defaults. Managed environment restrictions still apply.
Hook trust is separate. A failed trust registration stops the launch and is recorded in task
status; the created worktree is retained.

```bash
codex-delegate -m gpt-6.1-sol feat/fix 'Fix the bug; run relevant checks and commit/push'
codex-delegate --list
codex-delegate --status BRANCH
codex-delegate --repo '/path/to/target repo' -m gpt-6.1-sol feat/fix 'Fix the target repository'
codex-delegate --repo '/path/to/target repo' --list
codex-delegate --repo '/path/to/target repo' --status BRANCH
```

Use `--repo <path>` when the target repository is explicitly named; otherwise
the current directory remains the default. Put it before the branch (before or
after `-m`/`--model`). Relative paths resolve from the caller's directory; paths
may name a checkout or a subdirectory, including a linked worktree. The selected
checkout supplies the starting commit and handoff note, and its repository owns
the task records, lock and exclusions. The originating repository is untouched.
Invalid or unsupported repository paths fail before mutations. For `--report`,
`--repo` must select the assigned worker worktree (or a subdirectory), preserving
the worktree/branch identity checks. A prompt after the branch remains literal,
even when it starts with `--repo` or another option.

Bob branch delegation also accepts `bob-delegate --repo ROOT --worktree-subdir
RELATIVE BRANCH PROMPT`. Without `--repo`, it uses the current checkout as before.
Explicit repository paths are validated before mutations; `--repo` cannot combine
with `--cwd`. A promptless launch uses the selected shared task in the target checkout.
In Bob Planner, invoke this command through PATH from the current plan workspace;
omit `execute_command.cwd` or keep it at that workspace. Preserve the selected
task's exact `agent-task bind ID` instruction and existing approval/subdirectory rules.

Claude's command is `agent-delegate`, not `claude-delegate`. It does not support
`--repo`; run it from the target checkout for branch mode.

### Branch Worker terminals

Each new branch owns one detached process and one ACP connection. Install the
provider executable on PATH (`codex-acp`, `claude-agent-acp` or `bob`). Bob uses
`bob acp --auto-approve`. The chat turn-limit flag applies only to directory mode,
which still launches `bob chat --no-limit --auto-approve`.

```bash
agent-list
agent-attach feat/example
agent-send --branch feat/example 'Run the focused check'
```

Run these commands in any worktree of the same repository. `agent-list`
shows each ACP branch Worker as `busy`, `idle` or waiting for `permission`.
It keeps disconnected records visible as `offline` when the socket is gone or
refuses connections, or `unavailable` when the Worker cannot be verified.
Last activity is the latest history update in local time, or `-` when unknown.
Listing never starts, stops or removes a Worker.

In an interactive tmux pane with fzf installed, `agent-list` opens a picker.
Enter focuses an existing attachment to that Worker in the current session
or opens a new window running `agent-attach`. Esc cancels. Use `agent-list --plain`
to print the table. Outside tmux, without fzf or when piped, the table is the default.

Each attached terminal shows the live history, tool progress and replies. Enter sends one line.
For a permission request, type the displayed `/permission ID` for your choice.
Ctrl+C or closing the view leaves the Worker running. Input accepted during a
turn waits in FIFO order, including while all terminals are detached. The owner
checks the branch, worktree and live session before delivery. History and the
queue last for the lifetime of that process. A lost connection is never replayed
automatically. Existing interactive Workers keep their original transport.

For an opt-in live check, run `bash tests/real-branch-worker PROVIDER LOGIN_HOME`
with `codex`, `claude` or `bob` and a separate directory containing only that
provider's login files. This uses a temporary repository, private tmux server and
a copy of the isolated login. It submits two real turns and may incur charges.

#### Codex Remote

From ChatGPT on mobile, ask the local Codex thread on the connected host to
run these commands in the target repository outside tmux. Review the branch
and task before authorizing delegation. Each command can run separately.

On Linux, a network-restricted Codex sandbox can deny even local Unix
socket bind and connect operations. Ask the **calling Codex thread** to
request network access for the exact command through its built-in approval
flow. Keep workspace write restrictions. Review the command and its child
processes before approving once. A launched Worker can outlive that command.
If only broader access is offered, stop and report the restriction. Do not
change global settings, grant a permanent rule or disable sandboxing.

```bash
codex-delegate feat/example 'Run the focused check and report the result'
agent-list --plain
codex-delegate --status feat/example
agent-attach feat/example </dev/null | tail -40
agent-send --branch feat/example -- 'Explain the first failure'
```

Use the host's normal Codex approval flow for host commands. If the Worker
itself requests ACP permission, inspect the current `permission` in
`--status`. Show the repository, branch, operation and choices to the user.
Only after an explicit selection, substitute that option's current ID below.

```bash
printf '/permission %s\n' 'OPTION_ID' | agent-attach feat/example
```

An old choice or a choice from another Worker is rejected. Never infer a
selection from history. Worker permission modes and separate human Git
approval requirements still apply. Codex Workers run in `agent-full-access`
and may never request an ACP choice.

If status shows `failed_stage` of `before_prompt`, correct the startup
failure and run `codex-delegate --retry feat/example` outside tmux. This
reuses the assigned worktree. Inspect uncertain deliveries without resending.

For a live host check, ask the connected thread to run
`bash tests/real-branch-worker remote "$HOME"` from this checkout. It copies
only the Codex login into a temporary home, simulates an initial ACP failure,
then retries with real Codex. Expect a running report, two turns in one
session and an `apricot` reply. This consumes real usage. Verify mobile
approvals separately when prompted. For a restricted host, use this request
from the mobile app:

> Request one-time network permission through Codex for
> `bash tests/real-branch-worker remote "$HOME"` in this checkout. Keep
> workspace write restrictions. The test needs local Unix sockets and
> real Codex service access. Stop if that scope is unavailable. Report
> progress and the session result.

The test removes its temporary repository on exit. After a denied bind
before prompt delivery, repeat the isolated test with approval. For a
retained real assignment, inspect status and use the branch retry above.

All three launchers also support directory mode (no Git repository or `gwt-path`
required):

```bash
bob-delegate --cwd /path/to/summaries/TICKET-123 --pane 'Task prompt'
agent-delegate -m sonnet --cwd '/path/to/existing directory' --pane 'Task prompt'
codex-delegate -m gpt-6.1-sol --cwd '/path/to/existing directory' --pane 'Task prompt'
```

`--cwd` selects an existing directory, including a gitignored subdirectory or a
location outside Git. Relative paths resolve from the caller. A nonempty prompt
is required; no branch/worktree is created, no handoff note is moved, and no Git
metadata or exclusions are written. Worker instructions say to work directly
there without creating a branch/worktree. For authorized implementation, the
worker may commit the verified assigned change on the checked-out development
branch without separate commit permission. This grants no commit authority on
the default branch or for read-only investigations or reviews. Direct `--cwd`
pushes require task authorization. The Planner's `use:` route forbids pushes.
Task-specific instructions and permissions still apply. This is a generic launch
facility: company-specific procedures, data and skills belong outside this repo.

Put options before the prompt (or branch in branch mode). Use `--` before a prompt
that exactly matches an option name. `--pane` splits above the current tmux pane,
keeps focus, and also works in branch mode. Without it, a detached window is
created inside tmux. Outside tmux, branch launches run without a view. If a split fails (for example,
insufficient space), the command fails without switching to another window or
retrying; inspect any retained launch state before retrying.

All three launchers accept `--session '$7'` to create a new window in that exact
tmux session on the current server. Find IDs with
`tmux list-sessions -F '#{session_id} #{session_name}'`. Session names are not
accepted; a missing session fails without fallback. `--session` cannot combine
with `--pane` or Codex management commands.

Directory mode reuses the existing trust registration: Claude updates an existing
`~/.claude.json`, Bob updates `~/.bob/trustedFolders.json`, and Codex registers the
selected directory via its config API. CLI wrappers retain their normal startup
behavior. Running a launcher can therefore update user trust/configuration.
Directory mode preserves existing Bob workspace settings and does not
install completion hooks. Codex directory launches have no task ID or
`--list`/`--status`/`--report` support; `--cwd` cannot combine with `--repo` or
management commands. All directory launches use the stable-process check (up to 30 seconds); Bob also waits for its input box.
This verifies process startup and prompt delivery, not task acceptance or
completion. Review results in the printed pane. Branch-mode status reporting
remains available as described below.

Codex branch launch prints the original repository and branch. Use that pair
for status, reports, logs and retries. The assigned Codex process registers its
session on first report. Opening another session in the same worktree cannot
replace it. After branch deletion a new launch creates a distinct assignment.
The current file is `.codex-tasks/git:<digest>.json`. The SHA-256 digest of
`<original-root>:<branch>` keeps filenames short even for long Unicode names.
It stays the same across assignments. Origin indexes and pane checks use the
same address. Reports and human approvals are bound to the registered session.
Reuse saves the previous record and spec under `.codex-tasks/history/`.
Finish outstanding legacy launches with their original tooling before switching.
Old ledger files remain in place for inspection without migration. `--list` returns stored JSON without contacting
tmux; `--status` adds on-demand pane identity, worktree presence, current branch
head and whether reported commits remain ancestors of that branch. Both reads
are read-only, require no tmux installation, and work from any linked worktree.
Check actual diffs and test evidence before accepting a worker's completion:

```bash
git log --oneline main..feat/fix
git diff main...feat/fix
```

The worker prompt includes concrete reporting instructions. From its assigned
worktree and branch, the worker must explicitly run commands like these (replace
BRANCH and FULL_COMMIT_SHA with the assigned branch and a full commit SHA):

```bash
codex-delegate --report BRANCH running --summary 'Investigating the failure'
codex-delegate --report BRANCH needs-input --summary 'Need a decision about expected behavior'
codex-delegate --report BRANCH completed --summary 'Fixed the bug; no remaining work' --checks 'tests/run tests/test_example.sh: passed' --commit FULL_COMMIT_SHA
codex-delegate --report BRANCH failed --summary 'Dependency unavailable; implementation unfinished' --checks 'Test command failed: dependency missing'
```

Completed/failed reports require actual check commands/outcomes (or why checks
were not run); repeat `--commit` for multiple commits. Explain when no commit is
needed. Invalid reports fail without updating the stored result. Only the latest
report is stored; these are explicit agent statements, not automatic telemetry.
The launch prompt delegates branch commits/pushes unless the task overrides it.
Workers also leave a final outcome in their conversation if reporting is blocked.

Records persist in the original checkout's untracked `.codex-tasks/`, shared
across linked worktrees and retained after a worker worktree is deleted. Root
validation follows `agent-backlog`; unsupported bare/separate-Git-directory
layouts are rejected. Writes use a common Git metadata lock and atomic record
replacement, and append `/.codex-tasks/` to common `info/exclude`; tracked task
state blocks writes. Use the CLI for all writers. Report blocked launch/report
writes; never fall back to worktree-local state. Reads never create files or
change exclusions.

Directory launches run the installed wrapper in a tmux pane with its
interactive login shell environment. The helper reads the argument list from
a private temporary file and executes the wrapper directly. Codex branch
launches register the ACP session before submitting the initial prompt.
No launch is automatically retried: ambiguous delivery can leave a running agent.
On failure, inspect the retained pane/worktree before deciding whether to retry.
A tmux access denial is reported as inaccessible, never as proof of a missing pane.

Codex branch launch waits up to 90 seconds after submission for an explicit worker
`running` or `completed` report. A `failed`/`needs-input` report, lost Worker connection,
or timeout exits nonzero with the branch and inspection advice.
Launch state (`starting`, `sent`, `verified`, `failed`), worker report, and pane
observation are independent. `sent` only confirms input submission; `verified`
confirms the worker reported startup, not that its implementation is correct.
The starting report must describe the worker's actual first action; never submit
example summaries verbatim. If reporting is blocked, explain the missing report
in the session.

Claude/Bob branch launches confirm ACP submission. In directory mode,
Claude/Bob wait up to 30 seconds for a stable agent process in the pane's process
tree. Bob additionally waits up to 30 seconds for its input box before submitting
the prompt via a named bracketed-paste buffer. Timeouts never send the prompt to
a shell or an unready UI. Their success message confirms process startup and
submission; task acceptance and progress remain unverified. Each tmux operation
has a five-second timeout; no user startup files or CLI settings are changed by
the startup checks.
A pane token plus tmux server identity detects stale/reused panes; even a matching
live pane proves neither progress nor success. Failed pane queries are reported
as `inaccessible` with the query error; sandbox denial is not proof of a missing
pane. Missing tmux/panes or deleted
worktrees do not erase reports. Git refs may also disappear; status shows this
separately. Status does not capture terminal output or authenticate worker claims.

On partial launch failure the command exits nonzero, retains its record with
an error, and leaves any created worktree/window and moved handoff in place for
inspection. A crash can leave `starting`; report/storage permission failure may
prevent the final launch update. Inspect the recorded paths and tmux before any
manual recovery; do not blindly relaunch the same branch. Worker reports must be
made before deleting the worker checkout. No standalone daemon, cross-agent management, or automatic merge is provided.
Start the cockpit with `AGENT_CONFIG_AUTO_CONTINUE=1 plan` to enable automatic
Planner and Worker continuation. With the variable unset or set to `0`, manual
submissions and Worker completion notifications still use their usual routes.
When enabled, the running OCP plan checks assigned actionable state every 30 seconds without
a model call and may continue its exact idle owner through the existing queue
(see [continuation polling](docs/markdown-delegation.md#continuation-polling)).

## Send to an existing tmux window

```bash
agent-send --window work:3 -- 'Review the latest changes'
agent-send --window @12 -- $'First line\nSecond line'
```

Use an exact session name plus numeric window index (`SESSION:INDEX`), or a
window ID (`@ID`), on the current tmux server. Window names and bare indexes are
not accepted. `tmux list-windows -a -F '#{session_name}:#{window_index} #{window_id} #{window_name}'`
lists valid targets. The lowest pane index wins, even if it is not zero or the
active pane. Text is pasted literally using a temporary named buffer (preserving
existing buffers), with bracketed paste when supported, then Enter is sent.
Quote the message as one argument; `--` allows a leading dash. No agent detection,
startup, readiness check, or completion verification is performed: the receiver
must already be ready for input. An ordinary shell will receive the same input.
Agents may use this command only when the user explicitly requests that send;
default restrictions on autonomous follow-up injection remain in force.
`./install` installs the command alongside the delegate launchers.

## tmux agent overview

Run `agent-tmux-overview` inside an attached tmux session (`--help` for usage).
It uses native `choose-tree` across sessions on the current server, showing
window names, `@agent_status` and `@agent_attention`, with native pane previews.
Labels also show the last hook update (`@agent_status_at`, local time), and
application-provided native progress (`pane_pb_state` / `pane_pb_progress`) when
available. Window rows collect progress from every pane, identified by pane
index; expanded pane rows show only that pane's progress. For example:

```text
agent-config                 [working  ]   updated=11-07 14:32:10 p1=normal:42%
sample-app                   [waiting  ] ! updated=11-07 14:31:05
dots                         [untracked]   updated=-
```

Names use a 28-column field (long names are shortened with `...`); state,
attention and update fields are aligned, with optional pane details last.
An `!` marks an unacknowledged agent notification; otherwise that column is
blank. Missing update values are shown as `-`.

Progress can be `normal`, `error`, `indeterminate` or `paused`; indeterminate
progress has no percentage. Hidden or unsupported progress is omitted. Shared
agent hooks supply lifecycle state, not task phases or completion percentages;
a percentage appears only when a pane application supplies OSC 9;4 progress.

Bob, Claude Code and Codex use the existing shared hooks installed by `./install`
and refreshed by their launchers; no Fleet, model calls or additional daemon is
involved. `./install` links the command into `~/.local/bin`; sourcing
`shell/aliases.sh` also exposes it interactively.

Use Up/Down and Enter to switch to the selected target, `+` to expand a window's
panes, `v` to toggle previews, and `q` to close. With no marked agent windows the
command prints guidance instead of opening an unfiltered tree. Outside tmux it
asks you to start or attach a session and exits nonzero.

The filter requests marked agent windows. In tmux 3.7c, native `choose-tree` can
retain an unmarked window with multiple panes even when all its panes fail the
filter. These rows are labeled `[untracked]`, with a blank notification column
and `-` for the update field. This picker does not guarantee an agent-only list.

Suggested optional binding (prefix + `A`, unused in tmux's default prefix table;
check your own bindings first):

```tmux
bind-key A run-shell '~/.local/bin/agent-tmux-overview'
```

Add this yourself to your tmux configuration if wanted. This repository does
not edit `~/.tmux.conf` or its dotfiles symlink target, or apply live bindings.

Native `choose-tree` is not a continuously refreshed agent dashboard: item
labels are evaluated when the tree is built, and hook updates do not force a
rebuild. Close and reopen for current membership, state, progress and update
labels; terminal previews can change while the picker is open. Attention remains
set through resumed work until a submitted prompt or your tmux configuration
clears it; selecting a target does not acknowledge it. `stale` means no recent
hook update (normally 300 seconds), and `done` records the agent's Stop event.
Neither proves task completion
or successful checks; inspect the agent output and verification results.

## Shared task notes

Backlog and handoff share one untracked note per task at the original checkout
Git working-tree root: `.agent-tasks/<ID>.md`. This survives linked-worktree
removal. Git common-directory/worktree validation remains the source of truth;
bare repositories and ambiguous separate-Git-directory layouts are refused.

```bash
backlog                                   # task summaries
handoff                                   # selected task note
backlog edit                              # $EDITOR on selected note
handoff edit ID                           # $EDITOR on an explicit task
agent-backlog root
agent-backlog add 'Investigate slow startup'  # prints a full task ID
agent-backlog list                         # ID, status, title; headers only
agent-backlog select ID                    # this worktree only; does not start work
agent-backlog show ID
agent-backlog save ID < /tmp/prepared-note.md
agent-backlog check ID                     # compare recorded/current Git state
agent-backlog complete ID                  # only when the whole task is done
```

`backlog` and `handoff` are executable commands, available after installation.
Both accept `edit [ID]` (also `agent-backlog edit [ID]`); without an ID they use
this worktree's selection. On first use, these human commands initialize empty
shared storage automatically: if exactly one legacy `.backlog.md` or
`.agent-handoff.md` exists at the original/current checkout root, import its
whole body unchanged, retain the source, and select the imported note in this
worktree. If no legacy file exists, `handoff` or either `edit` command creates
and selects an empty `Untitled task`; `backlog` simply displays an empty list.
Multiple legacy files require choosing a source with `agent-backlog migrate`
and selecting its ID. Once shared tasks exist, no automatic selection/import
occurs: an unbound worktree must use `backlog select ID`. Explicit IDs always
skip initialization. No initialization authorizes task execution or invents
Git verification. Editing opens one task, not an aggregate backlog file. `$EDITOR` accepts a command with arguments
and shell-style quoting (no shell evaluation); it defaults to `vi` when unset.
Edit the body and the first-line JSON `title`/`status`; other metadata is managed.
Manual edits preserve the recorded Git snapshot: they do not verify Git state or
refresh automatic handoff markers. Use `save` for a verified handoff snapshot.
The editor works on a temporary file beside the shared note. A successful edit
is atomically applied only if the original is unchanged. On failure/conflict,
the original stays intact and the printed recovery file retains your edits;
review it manually before retrying. Recovery files are excluded from summaries.

Each note has a managed JSON comment header with title/status and the Git
snapshot captured on save; its body contains goal, state, decisions, checks,
blockers and next steps. There is no parallel progress index. Only an ID is
stored in each worktree's Git metadata (`agent-task`) as a selection convenience.
Use full explicit IDs across sessions, especially when sharing a worktree.
A branch or worktree path is a hint, never durable note storage. No newest-note
or branch-name guessing occurs. Duplicate titles are allowed and remain distinct.
`complete` retains history; `reopen` reopens it. Finishing one segment does not
close a broader task. Reads and selection do not authorize task execution.

The handoff skill updates the same note even if commit/push is blocked, recording
actual Git state and failure details. The takeover skill resolves the task and
checks branch, HEAD, worktree and status before proceeding; discrepancies need
review, and meaningful ambiguity needs user input. Remote push verification is
separate. Automatic handoff requires a selected task, verifies its fresh marker
and unchanged selection, and retains the chat if resolution or saving fails.

Writes use a shared lock and atomic replacement, append `/.agent-tasks/` to common
`info/exclude`, and refuse tracked task storage in any registered worktree. They
never modify tracked `.gitignore`. Permission denials need normal approval;
there is no worktree-local fallback. Installation does not migrate user data.
The machine-facing `agent-backlog` read commands never initialize notes or migrate
data. Human `backlog`/`handoff` initialization is locked and uses the same shared
storage checks; a blocked write fails without falling back to local storage.

Explicit, authorized migration preserves whole legacy files verbatim:

```bash
agent-backlog migrate /absolute/path/.backlog.md 'Legacy backlog'
agent-backlog migrate /absolute/path/.agent-handoff.md 'Earlier task'
```

Each file becomes one note, preserving prose and unknown formatting; its source
is untouched. Identical repeat imports are idempotent and do not select/start
work. Review multi-task legacy backlogs before splitting them; no automatic
parsing, deletion, or guessed Git state. Do not migrate actual user data without
permission. The human commands' first-use automatic import is described above;
installation and agent-facing read commands never trigger it.

`./install` distributes backlog/handoff/takeover skills to all three agents and
links `agent-backlog`, `backlog`, and `handoff`. Invoke `/backlog`, `/handoff`, `/takeover` in Claude Code or
`$backlog`, `$handoff`, `$takeover` in Bob and Codex. Fixture tests exercise CLI,
installation, lifecycle safety and delegation, not live agent skill selection
or sandbox approval.

## Test delegation

The shared Verification rules in `deploy/AGENTS.md` delegate each test run to
Bob subagents (`spawn_subagent`), Claude Code subagents, or Codex subagents
(`spawn_agent`). Bob's interactive subtasks are a separate mechanism.
The parent defines commands and scope, reviews results, and handles fixes and
Git operations; the child runs checks directly and reports exit statuses and
failure evidence. Unavailable delegation or missing results never count as a pass.
All three installed variants contain the same shared Verification section.

## On-demand global procedures

`deploy/AGENTS.md` keeps shared engineering principles, test delegation and
safety rules always loaded. Bob and Claude load that shared file; Codex loads
it plus `deploy/codex/instructions.md`, rendered into `deploy/codex/AGENTS.md`.
Codex's approval, coordinator and deleted-worktree triggers
therefore reach only Codex. All agents retain the mandatory delegation
procedure trigger. Backlog storage/consultation and handoff creation/resumption
require the existing `backlog`, `handoff` and `takeover` skills only at their
respective triggers; storage, permission and note-lifecycle details stay there.

| Installed path | Linked repository file |
| --- | --- |
| `~/.bob/rules/agent-config.md` | `deploy/AGENTS.md` |
| `~/.claude/CLAUDE.md` | `deploy/AGENTS.md` |
| `~/.codex/AGENTS.md` | `deploy/codex/AGENTS.md` |

After editing either instruction source, run
`python3 scripts/render-codex-instructions` and commit the rendered file too.
The distribution test checks that it is current. These tracked files keep the
existing immediate-update symlink behavior without startup rendering or a
new always-on workflow. Rerun `./install` once to migrate Codex's former shared
link; the exact legacy target from any registered checkout of this repository
is migrated, and foreign symlinks remain untouched. The rendering command only
writes repository files.

Mandatory triggers direct agents to read only the applicable operational
reference before delegation/coordination/reporting, Codex finalization, or the
confirmed deleted-worktree hook failure. These references
are not a new skill or automatically invoked workflow.

`./install` links `deploy/operations/` to
`$HOME/.local/share/agent-config/operations/`, outside all agents' auto-loaded
instruction and skill directories. This fixed path works from arbitrary
repositories and linked worktrees; it does not depend on the session CWD or
resolving the global instruction symlink.

`merge-approval.md` contains the shared Bob, Codex and Claude approval procedure.
The former `codex-git.md` is a compatibility pointer for already deployed `a`
skill copies: operation references update immediately through the directory
link, while skills are refreshed by `./install`. Keep the pointer so an old
skill can reach the current procedure before reinstallation. Approval conditions
and marker hooks are unchanged.

Existing foreign links/directories are refused. Installation from a linked
development worktree is rejected before pull or HOME changes, so finalizing
that branch cannot break global links.
Reinstall from the persistent original checkout to repair links left by older
installers. Deleted worktrees are recognized while their Git registration remains;
dangling symlinks can also be repaired after removal/pruning. Existing regular
files and live unrelated symlinks are preserved. Review dangling link destinations
before authorizing a reinstall; the installer replaces missing symlink targets.
Rerun the installer after updating to create this link before
using the shortened global instructions; repair a missing reference rather
than skipping its mandatory procedure.

Bob Shell 2.1.0 completes `$skill` against both names and descriptions, keeps
registry order, and initially selects the first match without prioritizing an
exact name. Repository skill descriptions therefore avoid other skill names:
mentioning `handoff` (even inside a shared task note) in `takeover` or `backlog`
made them competing completions for `$handoff`. Cross-references stay in the
skill bodies. `tests/test_install_skill.sh` checks that each full repository
skill name has a single match after deployment. Other installed skills can
still introduce collisions. This metadata fix needs an authorized skill
reinstall and a fresh Bob session; it does not patch the installed Bob binary.

For skills with `disable-model-invocation: true`, `install-skill` fills an
unspecified Codex `policy.allow_implicit_invocation` with `false`, including
upstream metadata that contains only `interface` fields. Other parsed YAML
fields are preserved; an explicit policy choice is left byte-for-byte intact.
When adding the default, YAML comments/formatting may change. Invalid YAML,
duplicate keys or a non-mapping policy fail before replacing that Codex copy.
Bob/Claude copies and upstream sources are unchanged by the conversion.
The explicitly invoked `$loop` skill replaces `autonomous-development`. On the next
install, the installer removes copies of `a` and `autonomous-development`
marked with `.agent-config-managed` from the Bob, Claude and Codex skill
directories. Unmanaged copies are preserved.
Managed installed skills need a separate authorized reinstall to receive it;
repository changes alone do not rewrite real user settings. This does not
guarantee removal of skill metadata from the initial model context.

## Session token status lines

The launch/install hooks provide separate current-context and cumulative-session
indicators. Compaction can reduce context usage without resetting session totals;
neither total is a billing total.

- **Codex:** new settings use `model-with-reasoning`, `context-used`,
  `context-window-size`, `current-dir`, and `used-tokens`. The first two context
  items show native usage percentage and window capacity; `used-tokens` remains
  the cumulative session total. Codex 0.167.0 has no native status-line item for
  current context tokens. We do not estimate that count from rounded percentages
  or substitute cumulative input tokens. Unknown context items may be omitted.
  Supported items and their meanings were checked against the
  [0.167.0 status-line implementation](https://github.com/openai/codex/blob/rust-v0.167.0/codex-rs/tui/src/bottom_pane/status_line_setup.rs).
- **Claude:** `scripts/claude-session-status` displays, for example,
  `Context (last input): 24,000/200,000 tokens (12%) | Session tokens: 1,234,567`.
  Context uses the status JSON's `context_window.current_usage` input, cache-write,
  and cache-read tokens divided by `context_window_size`. This is the latest
  reported input snapshot, not a live count of newly generated output. It matches
  Claude's documented input-only percentage formula. Missing/null usage (including
  before the first response or just after compaction) displays `unavailable`, not
  zero. Session tokens separately sum transcript input, cache creation, cache read,
  and output once per main-session request, excluding subagents. A transcript read
  failure does not hide valid context data. See the
  [Claude status JSON reference](https://code.claude.com/docs/en/statusline#context-window-fields).

Existing status settings are preserved, including disabled/custom Codex footers
and the previous managed default: the installer cannot distinguish that default
from a deliberate user choice. To update an existing Codex footer, use
`/statusline` to replace `context-remaining` with `context-used`, add
`context-window-size`, and retain `used-tokens`. Existing Claude status commands
pointing to this repository's script pick up its new output; other custom commands
need manual integration with the same stdin JSON.

From the repository root, when ready to modify user settings:

```bash
bash scripts/install-codex-theme
bash scripts/install-claude-settings
```

Restart the CLIs afterward. These installers also apply their existing theme and
settings defaults; this change does not alter compaction thresholds. No real home
settings are installed by the tests. See
[Codex configuration](https://learn.chatgpt.com/docs/config-file/config-reference).

## Tests

```bash
tests/run
```

Runs every `tests/*.sh` (or the files given) and prints only failures.
See [AGENTS.md](AGENTS.md) for repository Bash 3.2 compatibility requirements
and focused checks using the existing interpreter selectors.
