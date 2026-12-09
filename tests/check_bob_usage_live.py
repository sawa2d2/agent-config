#!/usr/bin/env python3
"""Opt-in authenticated real Bob plan turn; no changes to live settings or DB.

Usage: python3 tests/check_bob_usage_live.py /absolute/path/to/installed/bob
Copies only existing license consent and auth into temporary, private test state.
The agent-config Bob wrapper must not be supplied (it installs settings/hooks).
"""
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
home = Path.home()
bob = Path(sys.argv[1]).resolve(strict=True)
plugin = Path(os.environ.get('CODECOMPANION_RUNTIME', home / '.local/share/agent-config/nix/codecompanion-nvim'))
with tempfile.TemporaryDirectory(prefix='bob-usage-live-') as temporary:
    base = Path(temporary)
    settings = base / '.bob/settings'
    settings.mkdir(parents=True)
    original = json.loads((home / '.bob/settings/settings.json').read_text())
    (settings / 'settings.json').write_text(json.dumps({'licenseConsent': original.get('licenseConsent', False)}))
    auth = home / '.bob/settings/auth-secrets.json'
    if auth.exists():
        shutil.copy2(auth, settings / auth.name)
    commands = base / 'bin'
    commands.mkdir()
    launcher = commands / 'bob'
    launcher.write_text('#!/bin/sh\nexec ' + shlex.quote(str(bob)) + ' "$@" --trust --disable-mcp --disable-subagents\n')
    launcher.chmod(0o700)
    for name in ('agent-task', 'codex-delegate'):
        (commands / name).symlink_to(ROOT / 'bin' / name)
    workspace = base / 'workspace'
    workspace.mkdir()
    (workspace / 'plan.md').write_text('# Isolated Bob usage verification\n')
    env = dict(os.environ, HOME=str(base), PATH=str(commands) + os.pathsep + os.environ['PATH'],
               TASK_ROOT=str(ROOT), TASK_BASE=str(base), CODECOMPANION_RUNTIME=str(plugin),
               PLENARY_RUNTIME=str(plugin.parent / 'plenary-nvim'), AGENT_CONFIG_ACP_PLANNER_MODEL='bob',
               AGENT_CONFIG_DELEGATE_WORKSPACE=str(workspace))
    for kind in ('STATE', 'DATA', 'CONFIG', 'CACHE'):
        env['XDG_' + kind + '_HOME'] = str(base / kind.lower())
    env.pop('TMUX', None)
    env.pop('TMUX_PANE', None)
    result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                             str(ROOT / 'tests/ocp_bob_usage_live.lua')], env=env,
                            cwd=workspace, capture_output=True, text=True, timeout=110)
    if result.returncode:
        print(result.stdout + result.stderr)
        raise SystemExit(result.returncode)
    evidence = json.loads((base / 'result.json').read_text())
    db = sqlite3.connect((base / '.bob/db/bob.db').as_uri() + '?mode=ro', uri=True)
    parent, project, costs = db.execute('SELECT parent_id, project_id, costs FROM tasks WHERE id = ?',
                                       (evidence['session'],)).fetchone()
    data = db.execute("SELECT data FROM messages WHERE task_id = ? AND role = 'assistant' "
                      'ORDER BY created_at DESC, rowid DESC LIMIT 1', (evidence['session'],)).fetchone()[0]
    db.close()
    assert parent is None and project in (str(workspace), f"file:{workspace}")
    assert evidence['usage']['used'] == json.loads(data)['_meta']['spend']['contextTokens']
    assert evidence['usage']['cost']['amount'] == json.loads(costs)['cost']
    print(json.dumps(evidence, indent=2))
