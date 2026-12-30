#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export HOME="$tmp/home"
unset CODEX_HOME XDG_STATE_HOME XDG_CONFIG_HOME
mkdir -p "$HOME"

python3 "$root/tests/task_editor_test.py"
python3 "$root/tests/agent_tasks_test.py" "$root/bin/agent-backlog" "$tmp"

# Run the real installer/distribution in an isolated package and HOME. Stub
# only unrelated settings/network installers; do not touch installed user data.
python3 "$root/scripts/render-codex-instructions" --check
package="$tmp/package with spaces"
mkdir -p "$package/scripts" "$package/bin" "$package/lib"
cp "$root/install" "$package/install"
cp -R "$root/deploy" "$package/deploy"
cp "$root/scripts/install-skill" "$package/scripts/"
cp "$root/scripts/render-codex-instructions" "$package/scripts/"
cp "$root/lib/skill_metadata.py" "$package/lib/"
cp "$root/bin/agent-backlog" "$package/bin/"
cp -P "$root/bin/backlog" "$root/bin/handoff" "$package/bin/"
# A stale rendered file fails the check without rewriting it; regeneration
# updates only the repository artifact, with no agent startup hook involved.
printf '\nFixture instruction.\n' >> "$package/deploy/AGENTS.md"
python3 "$package/scripts/render-codex-instructions" --check > /dev/null 2>&1 && {
  echo 'stale Codex instructions accepted' >&2; exit 1;
}
cmp "$root/deploy/codex/AGENTS.md" "$package/deploy/codex/AGENTS.md"
python3 "$package/scripts/render-codex-instructions"
python3 "$package/scripts/render-codex-instructions" --check
grep -q '^Fixture instruction\.$' "$package/deploy/codex/AGENTS.md"
cp "$root/deploy/AGENTS.md" "$package/deploy/AGENTS.md"
cp "$root/deploy/codex/AGENTS.md" "$package/deploy/codex/AGENTS.md"
for script in install-rtk install-claude-settings install-bob-theme install-codex-theme \
  install-codex-compaction install-codex-privacy install-codex-subagent-model install-bob-settings \
  install-agent-hooks install-tools install-nix-tools install-claude-plugins; do
  printf '#!/usr/bin/env bash\nexit 0\n' > "$package/scripts/$script"
done
# Installation pulls the current branch; keep that operation inside local fixtures.
git init -q "$package"
git -C "$package" add .
git -C "$package" -c user.name=Test -c user.email=test@example.com commit -qm fixture
git init --bare -q "$tmp/package-remote.git"
git -C "$package" remote add origin "$tmp/package-remote.git"
git -C "$package" push -qu origin HEAD

# Operations update immediately through the directory link, while deployed skills
# remain copies until reinstall. An old a skill must still find the procedure.
mkdir -p "$HOME/.local/share/agent-config"
ln -s "$package/deploy/operations" "$HOME/.local/share/agent-config/operations"
python3 - "$HOME" "$root" <<'PYTHON'
import pathlib, re, sys
home, root = map(pathlib.Path, sys.argv[1:])
canonical = home / '.local/share/agent-config/operations/merge-approval.md'
assert canonical.is_file(), 'neutral merge procedure missing from distribution'
for agent in ('.bob', '.claude', '.codex'):
    skill = home / agent / 'skills/a'
    skill.mkdir(parents=True)
    old = (root / 'tests/fixtures/legacy-a/SKILL.md').read_text()
    (skill / 'SKILL.md').write_text(old)
    (skill / '.agent-config-managed').touch()
    retired = skill.parent / 'autonomous-development'
    retired.mkdir()
    (retired / '.agent-config-managed').touch()
    reference, = re.findall(r'`\$HOME/([^`]+\.md)`', old)
    compatibility = home / reference
    assert compatibility.is_file(), 'deployed old a skill reference broken'
    assert '`$HOME/.local/share/agent-config/operations/merge-approval.md`' in compatibility.read_text(), 'old path must route to canonical procedure'
    assert 'Only an actual user message' not in compatibility.read_text(), 'compatibility must not duplicate approval rules'
PYTHON

# An existing managed shared Codex link migrates to the Codex-specific file.
mkdir -p "$HOME/.codex"
ln -s "$package/deploy/AGENTS.md" "$HOME/.codex/AGENTS.md"
"${INSTALL_TEST_BASH:-bash}" "$package/install" > /dev/null
for agent in .bob .claude .codex; do
  for skill in a autonomous-development; do
    dest="$HOME/$agent/skills/$skill"
    [[ ! -e "$dest" && ! -L "$dest" ]] || { echo "Retired skill remains: $dest" >&2; exit 1; }
    mkdir "$dest"
    printf 'user-owned %s\n' "$dest" > "$dest/SKILL.md"
  done
  cmp "$root/deploy/skills/backlog/SKILL.md" "$HOME/$agent/skills/backlog/SKILL.md"
  [[ -f "$HOME/$agent/skills/backlog/.agent-config-managed" ]]
done
"${INSTALL_TEST_BASH:-bash}" "$package/install" --force > /dev/null
"${INSTALL_TEST_BASH:-bash}" "$package/install" > /dev/null
for agent in .bob .claude .codex; do
  for skill in a autonomous-development; do
    dest="$HOME/$agent/skills/$skill"
    [[ $(cat "$dest/SKILL.md") == "user-owned $dest" && ! -e "$dest/.agent-config-managed" ]]
  done
done
cmp "$root/deploy/AGENTS.md" "$HOME/.bob/rules/agent-config.md"
cmp "$root/deploy/AGENTS.md" "$HOME/.claude/CLAUDE.md"
cmp "$root/deploy/codex/AGENTS.md" "$HOME/.codex/AGENTS.md"
[[ $(readlink "$HOME/.codex/AGENTS.md") == "$package/deploy/codex/AGENTS.md" ]]
# Every mandatory reference resolves through the installed HOME path from
# arbitrary repositories and linked worktrees, independently of agent/CWD.
python3 - "$HOME" "$root" "$tmp/original with spaces False" "$tmp/original with spaces False linked" <<'PY'
import os, pathlib, re, sys
home, root, *repositories = map(pathlib.Path, sys.argv[1:])
for repository in repositories:
    os.chdir(repository)
    for global_path in ('.bob/rules/agent-config.md', '.claude/CLAUDE.md', '.codex/AGENTS.md'):
        text = (home / global_path).read_text()
        references = re.findall(r'`\$HOME/([^`]+\.md)`', text)
        codex = global_path.startswith('.codex/')
        assert len(references) == (3 if codex else 2), references
        shared = (root / 'deploy/AGENTS.md').read_text()
        if codex:
            assert text.startswith(shared.rstrip() + '\n\n')
            assert 'Only an explicit human `A` submission' in text
            assert 'codex-deleted-worktree.md' in text
            assert 'operations/merge-approval.md' in text
            assert 'codex-git.md' not in text
        else:
            assert text == shared
            assert '## Codex' not in text
            assert 'merge-approval.md' in text
            assert 'codex-deleted-worktree.md' not in text
        for reference in references:
            installed = home / reference
            assert installed.read_bytes() == (root / 'deploy/operations' / installed.name).read_bytes()
    assert not (repository / '.local/share/agent-config/operations').exists()
PY
# Force output checks past the unchanged-input cache. Existing foreign targets
# remain protected; broken-link repair is covered by test_install_worktree_links.sh.
codex_global="$HOME/.codex/AGENTS.md"
rm "$codex_global"
printf 'user instructions\n' > "$tmp/foreign-codex"
ln -s "$tmp/foreign-codex" "$codex_global"
"${INSTALL_TEST_BASH:-bash}" "$package/install" --force > /dev/null 2>&1 && { echo 'foreign Codex global link overwritten' >&2; exit 1; }
[[ $(readlink "$codex_global") == "$tmp/foreign-codex" ]]
rm "$codex_global"
ln -s "$package/deploy/codex/AGENTS.md" "$codex_global"
# Refuse to take over an existing reference installation from another source.
references="$HOME/.local/share/agent-config/operations"
rm "$references"
mkdir "$tmp/foreign"
ln -s "$tmp/foreign" "$references"
"${INSTALL_TEST_BASH:-bash}" "$package/install" --force > /dev/null 2>&1 && { echo 'foreign reference symlink overwritten' >&2; exit 1; }
[[ $(readlink "$references") == "$tmp/foreign" ]]
rm "$references"
mkdir "$references"
"${INSTALL_TEST_BASH:-bash}" "$package/install" --force > /dev/null 2>&1 && { echo 'foreign reference directory overwritten' >&2; exit 1; }
[[ -d "$references" && ! -L "$references" ]]
[[ -x "$HOME/.local/bin/agent-backlog" ]]
[[ -x "$HOME/.local/bin/backlog" && -x "$HOME/.local/bin/handoff" ]]
installed_task=$(cd "$tmp/original with spaces False linked" && PATH="$HOME/.local/bin:$PATH" agent-backlog add 'Installed CLI task')
(cd "$tmp/original with spaces False linked" && PATH="$HOME/.local/bin:$PATH" backlog select "$installed_task")
(cd "$tmp/original with spaces False linked" && PATH="$HOME/.local/bin:$PATH" backlog) | grep -q 'Installed CLI task'
(cd "$tmp/original with spaces False linked" && PATH="$HOME/.local/bin:$PATH" handoff) | grep -q 'Installed CLI task'
echo 'PASS: shared backlog CLI and Bob/Claude/Codex distribution (not live agent end-to-end)'
