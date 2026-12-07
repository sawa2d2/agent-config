#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

# Keep installation and discovery isolated from real agent homes/settings.
python3 - "$root" "$tmp" <<'PY'
import os
from pathlib import Path
import subprocess
import sys
import yaml

root, base = map(Path, sys.argv[1:])
home = base / 'home'
env = dict(os.environ, HOME=str(home))
env.pop('CODEX_HOME', None)
source = root / 'deploy/skills/tweak'

def install(path, *targets):
    subprocess.run(['bash', str(root / 'scripts/install-skill'), str(path),
                    path.name, *map(str, targets)], env=env, check=True,
                   stdout=subprocess.DEVNULL)

install(source)
install(source)  # Managed reinstall preserves discovery and policy.
for path in (root / 'deploy/skills').iterdir():
    if (path / 'SKILL.md').is_file():
        install(path, home / '.bob/skills')

for agent in ('.bob', '.claude', '.codex'):
    installed = home / agent / 'skills/tweak'
    assert (installed / '.agent-config-managed').is_file(), agent
    text = (installed / 'SKILL.md').read_text()
    assert text == (source / 'SKILL.md').read_text(), agent
    fields = yaml.safe_load(text.split('---', 2)[1])
    assert fields['name'] == 'tweak' and fields['description'], agent
    assert fields['disable-model-invocation'] is True, agent
    assert fields.get('user-invocable', True) is True, agent
    metadata = yaml.safe_load((installed / 'agents/openai.yaml').read_text())
    assert metadata['policy']['allow_implicit_invocation'] is False, agent

# Bob matches names and descriptions; the explicit name must be unambiguous.
matches = []
for path in (home / '.bob/skills').glob('*/SKILL.md'):
    fields = yaml.safe_load(path.read_text().split('---', 2)[1])
    if any('tweak' in fields[key].lower() for key in ('name', 'description')):
        matches.append(fields['name'])
assert matches == ['tweak'], matches

env['CODEX_HOME'] = str(base / 'custom-codex')
install(source)
installed = Path(env['CODEX_HOME']) / 'skills/tweak'
assert (installed / 'SKILL.md').read_bytes() == (source / 'SKILL.md').read_bytes()
assert yaml.safe_load((installed / 'agents/openai.yaml').read_text()) == {
    'policy': {'allow_implicit_invocation': False}}
PY
echo 'PASS: install-tweak'
