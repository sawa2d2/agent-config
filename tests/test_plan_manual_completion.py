"""Headless actual Visual mapping with isolated editor, state and notes."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ManualCompletion(unittest.TestCase):
    def test_visual_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            workspace = base / 'cockpit-workspace'
            workspace.mkdir()
            env = dict(os.environ, HOME=directory, XDG_STATE_HOME=str(base / 'state'),
                       XDG_CONFIG_HOME=str(base / 'config'), XDG_DATA_HOME=str(base / 'data'),
                       XDG_CACHE_HOME=str(base / 'cache'),
                       PLAN_TEST_ROOT=str(ROOT), PLAN_TEST_DIRECTORY=str(workspace),
                       AGENT_CONFIG_DELEGATE_WORKSPACE=str(workspace), DONE_FILE=str(workspace / 'done.md'),
                       PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH'])
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE',
                                     '-l', str(ROOT / 'tests/plan_manual_completion.lua')],
                                    env=env, capture_output=True, text=True, timeout=35)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
