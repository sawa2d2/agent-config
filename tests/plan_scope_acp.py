"""Launcher probes run as children of the editor-owned synthetic ACP process."""
import json
import os
from pathlib import Path
import subprocess
import time


def probe(number):
    base = Path(os.environ['TASK_BASE'])
    config = json.loads((base / f'scope-{number}.json').read_text())
    repo = Path(os.environ['TASK_REPO'])
    def snapshot():
        paths = [repo / '.codex-tasks', repo / '.git', base / 'tmux.log', base / 'launch-boundary']
        return {str(p): p.read_bytes() for root in paths
                for p in (root.rglob('*') if root.is_dir() else [root]) if p.is_file()}
    results = []
    for case in config.get('cases', []):
        before = snapshot()
        cmd = [os.environ['TASK_ROOT'] + '/bin/codex-delegate', '--repo', str(repo),
               '--ocp-origin', config['origin']]
        for identity in case.get('targets', []):
            cmd += ['--plan-task', identity]
        cmd += ['feat/story-character-detail-ui', 'Implement the explicitly authorized task']
        result = subprocess.run(cmd, capture_output=True, text=True)
        rejected = 'Selected plan kickoff requires --plan-task' in result.stderr
        if case['reject']:
            assert rejected, f'Later-turn wrong launch escaped preflight: {result.stdout} {result.stderr}'
            assert before == snapshot(), 'Rejected launch caused task, Git or tmux effects'
        else:
            assert not rejected, result.stderr
            assert 'fixture worktree boundary' in result.stderr, result.stderr
            assert before != snapshot(), 'Authorized target did not reach launch boundary'
        results.append(result.stderr)
    (base / f'scope-done-{number}').write_text(json.dumps(results))
    if config.get('hold'):
        deadline = time.monotonic() + 10
        while not (base / f'scope-release-{number}').exists():
            assert time.monotonic() < deadline, 'Scope fixture not released'
            time.sleep(.01)
