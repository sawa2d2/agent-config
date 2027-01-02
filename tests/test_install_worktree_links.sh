#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export HOME="$tmp/home"
export XDG_CONFIG_HOME="$HOME/.config"
export CODEX_HOME="$HOME/.codex"
export XDG_STATE_HOME="$HOME/.local/state"
unset AGENT_CONFIG_THEME_VARIANT
mkdir -p "$HOME"

python3 - "$root/install" "$tmp" <<'PY'
import os
from pathlib import Path
import shutil
import subprocess
import sys

installer, base = map(Path, sys.argv[1:])
home = Path(os.environ['HOME'])
primary = base / 'repo with spaces'
linked = base / 'linked with spaces'
links = {
    '.codex/prompts/delegate.md': 'deploy/codex/prompts/delegate.md',
    '.local/share/agent-config/operations': 'deploy/operations',
    '.local/share/agent-config/nvim': 'deploy/nvim',
    '.bob/rules/agent-config.md': 'deploy/AGENTS.md',
    '.claude/CLAUDE.md': 'deploy/AGENTS.md',
    '.codex/AGENTS.md': 'deploy/codex/AGENTS.md',
    **{f'.local/bin/{name}': f'bin/{name}' for name in (
        'plan', 'agent-task', 'agent-send', 'agent-attach', 'agent-list', 'agent-seen-watch', 'agent-delegate', 'bob-delegate', 'codex-delegate', 'codex-ralph', 'agent-backlog')},
}


def run(*args):
    result = subprocess.run(args, text=True, capture_output=True)
    assert result.returncode == 0, (args, result.stdout, result.stderr)
    return result.stdout


def git(*args):
    return run('git', '-C', str(primary), *args)


def run_installer(checkout=primary, force=False):
    return subprocess.run([os.environ.get('INSTALL_TEST_BASH', 'bash'),
                           str(checkout / 'install'), *(['--force'] if force else [])],
                          text=True, capture_output=True)


def install(checkout=primary, refused=None):
    result = run_installer(checkout, force=True)
    if refused is None:
        assert result.returncode == 0, (result.stdout, result.stderr)
        assert 'stub: install-claude-plugins' in result.stdout, 'installer did not finish'
        for dest, source in links.items():
            assert (home / dest).readlink() == checkout / source, dest
    else:
        assert result.returncode != 0, 'custom path accepted'
        assert f'Refusing to replace existing {refused}' in result.stderr, result.stderr


primary.mkdir()
run('git', 'init', '-q', str(primary))
git('branch', '-M', 'main')
shutil.copyfile(installer, primary / 'install')
for source in set(links.values()):
    path = primary / source
    if source in ('deploy/operations', 'deploy/nvim'):
        path.mkdir(parents=True)
        path /= 'reference.md'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('fixture\n')
# Stub every unrelated subinstaller: no package downloads, settings or hooks.
for name in (
    'install-rtk', 'install-claude-settings', 'install-bob-theme',
    'install-codex-theme', 'install-codex-compaction', 'install-codex-privacy', 'install-codex-subagent-model',
    'install-bob-settings', 'install-agent-hooks', 'install-tools',
    'install-nix-tools', 'install-claude-plugins',
):
    path = primary / 'scripts' / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"printf 'stub: {name}\\n'\n")
# Failure injection stays outside the source tree so a failed forced run starts clean.
with (primary / 'scripts/install-claude-plugins').open('a') as stream:
    stream.write('[ ! -f "$HOME/fail-install" ]\n')
git('add', '.')
git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'fixture')
remote = base / 'remote.git'
run('git', 'init', '--bare', '-q', str(remote))
git('remote', 'add', 'origin', str(remote))
git('push', '-qu', 'origin', 'main')
git('worktree', 'add', '-qb', 'linked', str(linked))
run('git', '-C', str(linked), 'push', '-qu', 'origin', 'linked')

# Fresh install and idempotence from the persistent original checkout.
install()
install()
# The cache is scoped to this isolated HOME and repository; subinstallers are stubs.
state_dir = home / '.local/state/agent-config/install'


def assert_run(skipped=False, force=False):
    result = run_installer(force=force)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert ('SKIP: installation unchanged' in result.stdout) == skipped, f'expected skipped={skipped}'
    assert ('stub: install-claude-plugins' in result.stdout) != skipped, result.stdout
    return result


assert_run(skipped=True)
assert len(list(state_dir.iterdir())) == 1, 'success fingerprint missing'
# Pull must still happen before skipping; a pulled commit must run installation.
updater = base / 'updater'
run('git', 'clone', '-q', str(remote), '-b', 'main', str(updater))
run('git', '-C', str(updater), 'config', 'user.name', 'Test')
run('git', '-C', str(updater), 'config', 'user.email', 'test@example.com')
(updater / 'deploy/AGENTS.md').write_text('updated upstream\n')
run('git', '-C', str(updater), 'commit', '-qam', 'upstream change')
run('git', '-C', str(updater), 'push', '-q')
assert_run()
assert (primary / 'deploy/AGENTS.md').read_text() == 'updated upstream\n'
assert_run(skipped=True)
# Tracked and untracked dirty sources must neither skip nor record success.
source = primary / 'deploy/AGENTS.md'
original = source.read_text()
source.write_text('dirty\n')
assert_run()
assert not list(state_dir.iterdir())
assert_run()
source.write_text(original)
assert_run()
untracked = primary / 'untracked-input'
untracked.write_text('dirty\n')
assert_run()
assert not list(state_dir.iterdir())
untracked.unlink()
assert_run()
# Theme contents, override and destination/PATH changes invalidate success.
theme = home / '.config/dotfiles/theme'
theme.parent.mkdir(parents=True)
for variant in ('teal', 'blue'):
    theme.write_text(variant + '\n')
    assert_run()
    assert_run(skipped=True)
for variable, value in (
    ('AGENT_CONFIG_THEME_VARIANT', 'orange'),
    ('CODEX_HOME', str(home / 'alternate codex')),
    ('XDG_CONFIG_HOME', str(home / 'alternate config')),
    ('PATH', str(base / 'extra-bin') + os.pathsep + os.environ['PATH']),
):
    old = os.environ.get(variable)
    os.environ[variable] = value
    assert_run()
    assert_run(skipped=True)
    if old is None:
        del os.environ[variable]
    else:
        os.environ[variable] = old
    assert_run()
# Tool availability can change without changing PATH itself.
old_path = os.environ['PATH']
tool_dir = base / 'fixture-bin'
tool_dir.mkdir()
os.environ['PATH'] = str(tool_dir) + os.pathsep + old_path
assert_run()
assert_run(skipped=True)
tool = tool_dir / 'rtk'
tool.write_text('#!/bin/sh\nexit 0\n')
tool.chmod(0o755)
assert_run()
assert_run(skipped=True)
tool.unlink()
assert_run()
os.environ['PATH'] = old_path
assert_run()
# Force repairs a missing output even though the input fingerprint still matches.
prompt = home / '.codex/prompts/delegate.md'
prompt.unlink()
assert_run(force=True)
assert prompt.is_symlink()
assert_run(skipped=True)
# Failure after partial work invalidates a previous success, including --force.
failure = home / 'fail-install'
failure.touch()
result = run_installer(force=True)
assert result.returncode != 0
assert not list(state_dir.iterdir()), 'failed run retained success'
failure.unlink()
assert_run()
assert_run(skipped=True)
# An unchanged source with a failed pull must also invalidate success.
git('branch', '--unset-upstream')
result = run_installer()
assert result.returncode != 0
assert 'There is no tracking information' in result.stderr
assert not list(state_dir.iterdir()), 'failed pull retained success'
git('branch', '--set-upstream-to=origin/main', 'main')
assert_run()
assert_run(skipped=True)

# A development installer must stop before pull or any HOME mutation.
run('git', '-C', str(linked), 'branch', '--unset-upstream')
result = run_installer(linked)
assert result.returncode != 0
assert 'Refusing global installation from a linked worktree' in result.stderr
assert 'There is no tracking information' not in result.stderr
for dest, source in links.items():
    assert (home / dest).readlink() == primary / source


def seed_old_worktree_links():
    # Reproduce links created by installers predating the original-checkout guard.
    for dest, source in links.items():
        path = home / dest
        path.unlink()
        path.symlink_to(linked / source)

# Retire only rule symlinks owned by registered checkouts, including dangling links.
rule = home / '.codex/rules/agent-config.rules'
rule.parent.mkdir(parents=True, exist_ok=True)
for checkout in (primary, linked):
    rule.symlink_to(checkout / 'deploy/codex/rules/agent-config.rules')
    install()
    assert not rule.is_symlink()
rule.symlink_to(base / 'custom.rules')
install()
assert rule.readlink() == base / 'custom.rules'
rule.unlink()
rule.write_text('user rules\n')
install()
assert rule.read_text() == 'user rules\n'
rule.unlink()

# Both former shared Codex links are migrated, including another checkout's.
for checkout in (primary, linked):
    dest = home / '.codex/AGENTS.md'
    dest.unlink()
    dest.symlink_to(checkout / 'deploy/AGENTS.md')
    install()

# A clone with identical contents is still a different repository.
foreign = base / 'foreign'
run('git', 'clone', '-q', str(primary), str(foreign))
for dest, source in links.items():
    path = home / dest
    for target in (foreign / source, primary / 'custom' / source,
                   base / 'unregistered' / source, Path('relative-custom-target')):
        # Unrelated targets are protected while they exist.
        resolved = path.parent / target
        if not resolved.exists():
            resolved.mkdir(parents=True)
        path.unlink()
        path.symlink_to(target)
        install(refused='symlink: ' + str(path))
        assert path.readlink() == target, path
        path.unlink()
        path.symlink_to(primary / source)
    # Files and directories are preserved, including globals and CLI paths.
    path.unlink()
    path.write_text('user content\n')
    install(refused='path: ' + str(path))
    assert path.read_text() == 'user content\n', path
    path.unlink()
    path.mkdir()
    (path / 'custom').write_text('keep\n')
    install(refused='path: ' + str(path))
    assert (path / 'custom').read_text() == 'keep\n', path
    shutil.rmtree(path)
    path.symlink_to(primary / source)

# Deleted but registered worktrees retain enough provenance for safe repair.
seed_old_worktree_links()
shutil.rmtree(linked)
install()

# Removing a worktree also removes its registration; dangling links are repaired.
git('worktree', 'prune', '--expire=now')
git('worktree', 'add', '-q', str(linked), 'linked')
seed_old_worktree_links()

# A failed pull stops before the installer changes HOME.
git('branch', '--unset-upstream')
shutil.rmtree(home)
home.mkdir()
result = run_installer()
assert result.returncode != 0, 'installer continued after pull failed'
assert 'There is no tracking information' in result.stderr, result.stderr
assert not (home / '.local/share/agent-config/operations').exists()

git('branch', '--set-upstream-to=origin/main', 'main')
git('worktree', 'remove', str(linked))
assert str(linked) not in git('worktree', 'list', '--porcelain')
install()
# Custom Codex homes receive the prompt without replacing the default copy.
os.environ['CODEX_HOME'] = str(home / 'custom codex')
links['custom codex/prompts/delegate.md'] = links.pop('.codex/prompts/delegate.md')
install()
assert (home / '.codex/prompts/delegate.md').readlink() == primary / 'deploy/codex/prompts/delegate.md'
print('PASS: install worktree links')
PY
