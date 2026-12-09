"""Run with python3 tests/check_planner_permit_live.py using authenticated codex-acp."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
plugin = Path(os.environ.get('CODECOMPANION_RUNTIME', Path.home() / '.local/share/agent-config/nix/codecompanion-nvim'))
with tempfile.TemporaryDirectory(prefix='planner-permit-') as directory:
    base = Path(directory)
    workspace = base / 'workspace'
    workspace.mkdir()
    sample = workspace / 'sample.txt'
    sample.write_text('Sample body\n')
    codex = base / '.codex'
    codex.mkdir(mode=0o700)
    shutil.copy2(Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')) / 'auth.json', codex)
    shutil.copy2(ROOT / 'deploy/codex/AGENTS.md', codex)
    env = dict(os.environ, HOME=directory, CODEX_HOME=str(codex), TASK_ROOT=str(ROOT),
               PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH'],
               CODECOMPANION_RUNTIME=str(plugin), PLENARY_RUNTIME=str(plugin.parent / 'plenary-nvim'),
               AGENT_CONFIG_ACP_PLANNER_MODEL='codex', AGENT_CONFIG_DELEGATE_WORKSPACE=str(workspace),
               AGENT_APPROVAL_DIR=str(base / 'approvals'))
    for kind in ('STATE', 'DATA', 'CONFIG', 'CACHE'):
        env['XDG_' + kind + '_HOME'] = str(base / kind.lower())
    for key in ('TMUX', 'TMUX_PANE', 'CODEX_THREAD_ID', 'AGENT_CONFIG_NO_LLM'):
        env.pop(key, None)
    subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                    str(ROOT / 'tests/ocp_planner_permit_live.lua')], env=env, cwd=workspace, check=True)
    assert sample.read_text() == 'Sample body\n'
