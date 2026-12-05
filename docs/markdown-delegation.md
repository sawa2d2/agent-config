# Plan cockpit

`plan` (or `plan edit`) opens the existing CodeCompanion.nvim ACP client on the left
and `~/cockpit-workspace/plan.md` on the right. The ACP chat hides line numbers
and uses Ctrl+C in Normal, Insert and Visual mode to cancel a queued submission
or current response and return to Normal mode without closing the chat or
session. While idle it only returns to Normal mode; typed text is kept.
Ctrl+S submits a message. Submission immediately shows `Thinking...`, the first
ACP update changes this to `Processing...`, and completion, error or cancellation
clears activity. Submission and every incoming output update show the latest
output at the bottom, even after scrolling up to inspect earlier messages.
Closing either the plan window or the ACP chat also closes its companion and
exits Neovim when no other windows remain. It connects and automatically resumes
the most recently updated ACP session for that exact canonical workspace and configured adapter. It sends **no prompt on opening**.
If there is no previous workspace session, it creates an empty session.
Listing/loading failures stop explicitly; they never fall back to a fresh session.
The adapter must support ACP `session/list` and `session/load`. Equal update
timestamps are resolved by session ID. Other workspaces are excluded.

Select a sentence with `V` (or characters with `v`) and press `<Space>ad` to
submit once to that chat without confirmation by default. Set
`AGENT_CONFIG_DELEGATE_CONFIRM=1` before launching the editor to show the
selection and routing for confirmation: Enter, `y` or `yes` at `[Y/n]` sends;
`n`, `no`, Escape, Ctrl+C and `q` cancel. Unset or `0` skips confirmation.
Normal-mode `<Space>aa` toggles the chat; `<Space>a` is only a key prefix.
The chat remains available for follow-up conversation; repeated selections use
the same ACP session. Sending an idea is not blanket implementation permission.
The orchestration/delegation instructions accompany a submitted selection only.
No tmux pane is created to open the editor/chat. tmux is still needed for actual
downstream delegation or explicit `session` validation.

## Start with a small note

See [the short sample](markdown-delegation-sample.md). No configuration block
is needed for a conversation. Optional `path` sets the eventual worker's
working directory; the orchestration agent stays in the cockpit.

The workspace is configurable. Its `plan.md` can be a symlink to an existing
cloud note, so neither this integration nor dotfiles needs a cloud-specific path:

```bash
export AGENT_CONFIG_DELEGATE_WORKSPACE="$HOME/cockpit-workspace" # default
mkdir -p "$AGENT_CONFIG_DELEGATE_WORKSPACE"
ln -s "/absolute/cloud/path/my-plan.md" "$AGENT_CONFIG_DELEGATE_WORKSPACE/plan.md"
plan edit
```

Run the symlink command only when `plan.md` does not already exist. Existing
notes are preserved; a broken symlink fails explicitly. Without a note,
`agent-task edit` creates a minimal `plan.md`. The `plan` CLI now belongs to
agent-config, alongside editor/chat startup and selection delivery. `plan show`, `plan path` and `plan add TEXT` keep their
existing behavior. `PLAN_FILE` overrides those operations and `plan done TEXT`;
editing rejects an override pointing at a different note.

`plan done "exact task text"` checks and moves the first matching top-level
`- [ ]` task and all its indented continuation/child lines to `done.md`. Child
checkboxes and content are kept as written; the root uses the existing
`- [x] YYYY-MM-DD: text` convention. Blank lines inside the subtree move with it;
trailing blank separators stay in the plan. `DONE_FILE` overrides the existing
`~/e/done.md` default. This is an explicit CLI action; manually checking a box in
Vim does not archive it automatically.

Git selections covering the entire subtree of one top-level plain `- task` or unchecked `- [ ] task` plan item carry an explicit plan
task identity. On submission the editor appends `<!-- agent-task:ID -->` to that
item, preserving its text and children. A previously clean plan buffer saves
the marker; existing unsaved edits remain unsaved. Save those edits to retain
the identity after editor exit. Child-only and partial selections still deliver the requested text without a completion ID. Arbitrary prose, multiple-item selections and directory work
are not automatically associated with a task. The selected item's originating
canonical plan path, `DONE_FILE` destination (or `~/e/done.md`), repository and
editor address are retained under the existing XDG state directory. No whole
plan snapshot is stored. IDs distinguish even identical task text.

When delegation is authorized, use the exact ID delivered with that selection:

```bash
codex-delegate --repo /target/repo --plan-task ID --worktree-subdir . fix/task "Explicit authorized prompt"
```

Keep other target subdirectories in `--worktree-subdir RELATIVE`. Save the plan
marker before launching; an unsaved/missing marker is rejected before worktree
creation. The delegate binds the ID to the created branch before worker startup,
and includes it in its durable task report. Explicit prompts do not disable this
option. No latest-selection lookup or prose matching is performed. Directory
mode rejects `--plan-task`; it grants no Git authorization. Other delegate types
still require explicit `agent-task bind ID` in the assigned branch. This
explicit association is stored in the repository's shared Git metadata and
survives worktree deletion. Binding a different item to the same branch, or
binding an item to a different repository/branch, fails instead of guessing.
This does not grant merge permission.

When the user explicitly corrects an unbound task's target repository, preserve
its ID and source with `agent-task retarget ID /correct/repo`, then launch
`codex-delegate --repo /correct/repo --plan-task ID fix/task "Authorized prompt"`.
Inspect `agent-task list` first to confirm the explicit ID. Retarget rejects bound
or merged tasks. Re-selection never silently changes the stored repository;
update the plan's routing block explicitly if future selections should use it.

After the user says exactly `approved` or `A`, the finalizer uses normal
`gfinish -y -m "branch summary"`, with its usual return to the primary worktree.
The integrated dotfiles gfinish asks `agent-task finish-binding` for the explicit
ID before merging. After the default-branch push succeeds (or local merge succeeds
in explicitly authorized offline mode), it calls
`agent-task finish-record ID refs/heads/DEFAULT MERGE_SHA` before any feature
cleanup. This durably records the actual squash commit, its parent and feature
commit after checking repository/binding identity, default-branch reachability,
and the squash result tree against Git's merge of the parent and feature.
Recording does not archive or remove the binding. Recording errors stop cleanup
and print a command to retry recording. `agent-task finish-success ID` archives
only after full success. If later cleanup fails, `agent-task complete ID` can
recover archival using the receipt without rerunning the merge.
Approval-marker validation remains in gfinish. Cancellation, failed merge/push,
worker completion, checks, commits and pushes do not archive anything. Without
agent-task installed, or without a binding, gfinish continues normally; a present
helper's errors are not treated as absence.

Land agent-config before dotfiles; deployment is a separate authorized operation.
During staged deployment, use `agent-task finish` with older gfinish (including
the older post-success-only callback). The wrapper captures the feature commit
and local refs before invoking gfinish and verifies the resulting squash before
recording/archiving. Direct older gfinish cannot supply this evidence and fails
with guidance to use the wrapper. Older gfinish cannot record before cleanup,
so cleanup-failure recovery requires the matching new dotfiles implementation.
With the new implementation the wrapper is also idempotent. Never manufacture
approval markers or infer a merge from branch disappearance alone.

Completion uses the owning cockpit editor when it is open, including after
reopening the cockpit. It preserves unrelated content and unsaved edits in both
plan and done buffers. Previously clean buffers are saved; buffers with existing
unsaved changes remain modified, with a nonzero pending-completion result asking
the user to save them and retry. When the
editor is closed, completion uses the saved task marker. A missing or duplicated
marker fails safely. If archival fails after a successful merge, the error prints
`agent-task complete ID` for an archival-only retry; never merge again just to
retry archival. The task ID in done prevents a repeated append, and conflicting
content from a partial move is retained for explicit reconciliation. Existing
branches without an association cannot be recovered from similar text or branch
names; select and bind the intended item before finalizing. `agent-task finish`
also permits unbound branches without moving any plan item. `agent-task list` lists persisted IDs, original plan/done
paths, branch bindings and receipts after chat clear or restart. Inspect the
explicit ID; listing does not select a task or authorize any operation. A normal
cockpit restart reuses the plan's socket path, so completion still reaches live
unsaved buffers. No conversation memory is required. `DONE_FILE` is captured at
selection time, defaults to `~/e/done.md`, and is not plan-adjacent automatically.

## Optional target fields

| Field | When omitted |
| --- | --- |
| `path` | Cockpit workspace, independent of Neovim's `:pwd` |
| `session` | Current tmux session for eventual delegation |
| `branch` | Orchestration agent chooses when delegating Git work |

Only these flat fields are supported. Old `repo`, `cwd`, and `mode` fields are
errors. Paths must be absolute or start with `~/`; no environment or command
expansion. Symlinks resolve to the canonical path shown in the preview.

A path recognized by Git is branch/worktree work, including repository
subdirectories, unless the directory itself is ignored by Git. Outside Git
and in ignored directories, use existing-directory work with no delegated
commit/push. Git errors other than “not a repository” fail explicitly.
Branch/worktree workers start at the corresponding subdirectory in the new
worktree, not the repository root. A missing subdirectory fails without
falling back. Branch names are not generated by Vim; explicit names are
validated, and delegate branch conflicts fail without automatic renaming.

`session` takes an exact tmux ID such as `$7` (find it with
`tmux list-sessions -F '#{session_id} #{session_name}'`). It directs the eventual
worker window, never changes the ACP conversation. Missing sessions fail
without fallback. IDs last only for that session's lifetime.

## Selection and section scope

- The actual unsaved buffer supplies both configuration and selected text.
  UTF-8 character selections honor inclusive/exclusive semantics; line selections
  join selected lines without adding a trailing newline. Block and virtual-column
  selections are rejected. Registers, clipboard and checkbox state stay intact;
  eligible Git tasks receive only their identity marker on submission.
- A block belongs to its enclosing ATX heading. Nested unconfigured headings
  inherit the nearest configured ancestor. Siblings do not inherit each other's
  settings. A child block replaces the whole parent block; fields do not merge.
  With no configured ancestor, use the cockpit defaults.
- Selections cannot cross target scopes or include configuration lines.
  Duplicate blocks in one scope, unknown/duplicate fields and malformed blocks
  are errors. The full selection and configuration are frozen before review;
  edits made afterward cannot redirect the send.

This small line parser supports ATX headings (`#`–`######` followed by whitespace
or end of line) and backtick/tilde fences with up to three leading spaces.
Fences have at least three identical characters; closing fences use the same
character and at least the opening length. Headings inside fences are ignored.
The complete trimmed info string must be `agent-target`; the body contains
only unquoted `key: value` lines. Blank lines, comments, empty values, blocks
before a heading and unclosed target blocks are errors. Setext headings,
list/blockquote nesting, HTML and indented-code semantics are not interpreted.

## Settings, installation and development testing

The existing `deploy/nvim/plugin/agent-acp.lua` configures CodeCompanion:

```bash
export AGENT_CONFIG_ACP_AGENT=codex # or claude / bob
```

Agent selection is required: unset, empty or invalid values print
`set AGENT_CONFIG_ACP_AGENT={codex|claude|bob}` in Neovim and stop ACP setup
and cockpit opening without starting an agent. `claude` selects the upstream
`claude_code` adapter; explicit `claude_code` remains supported.

Cockpit no longer uses
`AGENT_CONFIG_DELEGATE_AGENT` or `AGENT_CONFIG_DELEGATE_MODEL`; model selection
belongs to the ACP chat. Python 3.9+, Git, Neovim with `vim.system`/`getregion`/
`getregionpos`, CodeCompanion and its dependencies, and the configured ACP agent
are required. Codex uses `codex-acp`, not the interactive Codex CLI.

The integration was verified against installed CodeCompanion **19.27.0**. It
uses `chat`, chat message/submit APIs, and a per-connection establishment hook
because that version's stock `load_session` silently creates a new session on
load failure. The hook keeps workspace resume strict, pins the process/session
cwd, and restores history using CodeCompanion's ACP renderer. No global plugin
methods or personal settings are replaced. Version upgrades require rerunning
the real-plugin test below.

In the ACP chat buffer, normal-mode `<Space>ac` starts a new conversation with
`session/new`, then clears local messages and context. It keeps the cockpit
workspace even after `:lcd` changes, and bypasses automatic workspace resume.
The old session remains available in the agent's history. The stock `gx` only
clears local messages and does not reset the agent's conversation.

`<Space>al` uses authentication advertised by the selected ACP agent:

- Bob: `authenticate` with `methodId=sso`. Installed Bob Shell **2.1.0** syncs
  stored credentials and starts browser SSO only when unauthenticated.
- Codex: `authenticate` with `methodId=chat-gpt`. Installed codex-acp **2.8.0**
  keeps a working ChatGPT login or opens browser login. API-key and device-code
  login are not selected by this mapping.
- Claude: installed claude-agent-acp **0.84.0** advertises terminal authentication
  when the client declares support. Choose Claude Subscription or Anthropic
  Console, then complete the advertised CLI flow in the new terminal split.
  In an SSH/remote environment, the agent instead advertises its interactive
  Claude CLI; run `/login` there. Close the terminal split to return to chat.
  Claude's `authenticate` RPC does not implement these terminal methods, so the
  mapping runs the adapter command with the advertised arguments instead.

An already authenticated account is kept by Bob/Codex. Missing supported
methods and authentication failures are reported without sending prompt text.
Both mappings reject operations while ACP is busy or starting. General
slash-command support is not added.

Tests use installed CodeCompanion **19.27.0** with fake ACP agents and terminal
commands, covering reset failure, new-session prompt routing, authentication
success/failure/unavailable cases, and Claude selection cancellation and remote
arguments. Bob's actual `initialize` response was also checked with an isolated
HOME; Codex and Claude behavior was inspected in their installed source. Live
authentication and user settings were not changed; browser login itself has not
been exercised.

After the relevant branches are merged, install from the persistent checkout:

```bash
cd /path/to/persistent/agent-config && ./install
```

Never install a development worktree into real HOME. The installer manages
`~/.local/bin/plan`, `~/.local/bin/agent-task` and `~/.local/share/agent-config/nvim` → `deploy/nvim`.
The dotfiles Visual callback loads that runtime only on invocation and calls
`require('agent_config_delegate').visual()` while Visual mode is active.
A missing module, CodeCompanion, or ACP adapter is reported; there is no terminal-agent fallback.

Before merge, run `./bin/agent-task edit` from this development checkout. It supplies its own CLI and `AGENT_CONFIG_DELEGATE_RUNTIME` to that editor
process. The corresponding dotfiles runtime-override change is required for
`<Space>ad`. For a manual mapping in that editor, use:

```vim
:lua vim.keymap.set('x', '<Space>ad', require('agent_config_delegate').visual)
```

No installation or merge is required for this direct development test.
The managed `plan` is installed from the persistent agent-config checkout.
An existing external `~/bin/plan` (from private.d/dotfiles) can precede
`~/.local/bin/plan` on PATH: replace that external launcher with a thin forwarder
to the managed command, or adjust its ownership/PATH separately. This branch
does not edit external repositories or settings. The installer refuses to
replace an existing unmanaged `~/.local/bin/plan`; resolve that conflict explicitly.
Use `command -v plan` to check the active entry point.

## Delivery and verification limits

With `AGENT_CONFIG_DELEGATE_CONFIRM=1`, the preview shows the entire selected
text, adapter, CodeCompanion buffer,
canonical path, Git routing/authorization, branch, downstream tmux session and
source lines. Submission (automatic by default, or Enter/`y`/`yes` with confirmation enabled)
revalidates routing and submits routing metadata plus exactly
the selected text, never surrounding prose. JSON is passed to the CLI on stdin;
Neovim adds the resulting content directly to chat history and submits it without
reparsing Markdown as CodeCompanion context tokens. A busy, closed, changed
adapter or changed ACP session is rejected. Cancellation does not submit.

`agent-task prepare` accepts `{"request": ...}` on stdin: `lines`, `kind`
(`line`/`character`), `start`/`end` (`[zero-based line, UTF-8 byte column]`,
half-open character range), and optional `source`. Line mode includes both
endpoint lines. `agent-task send` accepts the immutable request, `reviewed`
prepare result and `confirmed: true`. It revalidates and returns `content` to
the editor; it does not deliver anything itself. Missing/false confirmation
cancels before any subprocess. Changed resolution is rejected. This local UI
protocol is not an authentication boundary.

Delivery is not proof of agent acceptance or task completion. Inspect the chat
after errors before retrying; there is no automatic resend. Closing Neovim
ends its ACP client process. Reopening resumes the previous workspace session
from the agent's stored sessions, without sending a startup message.

When authorized, orchestration uses `codex-delegate --repo ROOT
--worktree-subdir RELATIVE BRANCH PROMPT`, or Claude/Bob's delegate from ROOT
with `--worktree-subdir`. Directory work uses `--cwd PATH`; explicit sessions
use `--session ID`. Existing delegate prompt-argv limits still apply.

Focused tests use isolated HOME/XDG directories, real Git and headless Neovim,
and the installed CodeCompanion with a fake ACP server (no paid agent calls):

```bash
python3 tests/test_agent_task.py -q
python3 tests/test_plan_cli.py -q
python3 tests/test_plan_completion.py -q
```

The real-plugin test defaults to `~/.local/share/agent-config/nix/codecompanion-nvim`
and sibling `plenary-nvim`; set `CODECOMPANION_RUNTIME` to override the plugin path.
If unavailable, that integration test reports a skip. It covers rejection of
unset/empty/invalid agent selections, all explicit selections, the side-by-side
layout, response cancellation with Ctrl+C, chat cleanup when closing either
cockpit window, startup without prompts, workspace resume, empty history, strict list/load failure, persistent
selection delivery, cancellation and changed/busy session rejection. Live agent
authentication, capability support and acceptance remain unverified.

For an authorized live manual check with `AGENT_CONFIG_DELEGATE_CONFIRM=1`, open
the sample, confirm no startup prompt
and the previous workspace history, cancel a selection, then submit a read-only
question with `y`. Close and reopen to verify the same workspace conversation.

Dotfiles only needs a thin `plan` forwarder and the Visual callback. Its optional
runtime fallback should continue to honor `AGENT_CONFIG_DELEGATE_RUNTIME`, load
`agent_config_delegate` on demand, and call `visual()` with Visual mode active.
Dotfiles documentation/tests should describe the CodeCompanion side chat and
workspace resume, not pane pairing/paste or `AGENT_CONFIG_DELEGATE_AGENT` settings.

## Durable Codex progress

`:CodexTasks /absolute/repository/path` opens a floating, read-only report view
(refresh every three seconds, `r` to refresh, `q` to close). Specify the target
repository when the cockpit workspace is outside Git. It reads the original
checkout's existing `.codex-tasks/*.json`: branch, explicit report status, latest
summary and UTC report time survive ACP reset, editor exit and worker termination.
An old `running` report remains a dated report, not evidence of a live worker.
Use `codex-delegate --repo PATH --status ID` for separate pane/Git observations
and checks/commits. Stop/turn-end never completes a task.

Press Enter on a worker row to open its human-only persisted log in a separate
unlisted, read-only scratch buffer (`r` refreshes, `q` closes; polling is every
three seconds). This view does not add messages to ACP history or orchestrator
prompts, and the cockpit's selected-text delegation rejects this buffer. Viewing
uses no model calls or tokens. Do not feed `--log` output back into the orchestrator.

The worker's first report carrying the runtime `CODEX_THREAD_ID` explicitly binds
that Codex session and its `CODEX_HOME` in the task record. The existing `session`
field still means the tmux session. Later reports do not replace the binding.
The reader verifies rollout `session_meta.id` and the assigned worktree, and reads
only that session from `sessions` or `archived_sessions`; it never chooses the
newest session by cwd. Older unbound tasks show unavailable until a report from
the worker establishes the binding. A new, distinct Codex thread is not followed
automatically.

Only persisted user/assistant messages and tool calls/results are shown; internal
reasoning and system/developer messages are excluded. Non-text message content is
marked as omitted. The last 2 MiB are read on each refresh with explicit truncation
notice, and an incomplete trailing record waits for the next refresh. Missing or
ambiguous logs are reported as unavailable. Codex may already have truncated tool
output; unpersisted terminal activity cannot be reconstructed. The UI uses
`codex-delegate --repo PATH --log ID`, which returns a JSON array of display lines
without modifying the task record.

`:CodexTasks! /absolute/repository/path` additionally cleans completed windows on
each refresh while the view is open. The equivalent one-shot CLI is
`codex-delegate --repo PATH --cleanup-completed`. Only explicit `completed`
reports qualify; failed, blocked, unreported and merely stopped tasks remain.
Cleanup checks the original tmux server, pane task token, original pane process, window ID and sole-pane
condition inside tmux, then kills only that pane. Split delegations, legacy records
without window identity, reused/moved panes and windows with extra panes are
retained. Reports, worktrees and branches are never removed. Reopen the view after
an editor restart to resume monitoring/cleanup; no daemon or database is installed.

The cockpit spinner replaces the title-adjacent `%m` marker in the installed
`DotfilesStatusline()` (normally `[-]` on the chat buffer), only in the chat window
while a request is active. It restores the original statusline on finish/error/Stop.
Other expression-based statuslines are left intact; external Vim configuration is
not modified.

Run the isolated persistence, cleanup and headless progress/spinner checks with
`python3 tests/test_codex_progress.py -q`. They never use the live tmux server.


For a PR merged in the GitHub Web UI, first register its explicit URL against the
bound plan ID (this does not merge or complete it):

```sh
agent-task bind-pr TASK_ID https://github.com/OWNER/REPO/pull/NUMBER
agent-task reconcile
```

`bind-pr` requires the PR to belong to this repository's origin and its head
branch and commit to match the current explicit task binding, with the head
repository equal to the origin/base repository. The PR must still be open and
unmerged when associated. Same-named fork branches and already merged PRs are
rejected. Reconcile requires the recorded head identity as well as merge evidence.
After adding commits, explicitly rerun `bind-pr` for the same open PR to refresh
the verified head; older URL/ID-only associations also require this refresh.
If an unregistered head has already merged, stop for explicit investigation;
do not bind an old merged PR merely by branch name. GitHub.com HTTPS and SSH origin URLs
are supported. `gh api` must be installed and authenticated with read access.
`reconcile` checks only registered PRs for the current repository; no association
is guessed from deleted branches, text, or the latest selection. The GitHub
[pull request response](https://docs.github.com/en/rest/pulls/pulls#get-a-pull-request)
must confirm `merged`, a merge timestamp and a merge commit. Open PRs and closed
unmerged PRs are left alone. API failures return nonzero without completing that
item. Already verified receipts can retry archival without another API request.

The dotfiles shell `git fetch`/`git pull` wrapper runs reconciliation after a
successful synchronization and before pruning. Helper absence is optional;
helper failure is returned to the caller. Direct `command git`, `gf`, and other
clients do not use that shell wrapper; run `agent-task reconcile` explicitly.
A verified Web UI merge needs no new `approved` prompt: reconcile reads GitHub
state and archives the bound item, but never merges, pushes or deletes branches.
The usual exact approval gate still applies when gfinish performs a merge.
The durable receipt includes PR identity, URL, merge timestamp and commit, and
survives linked-worktree deletion. Missing markers or editor errors preserve the
receipt and print `agent-task complete ID` for an archival-only retry.
