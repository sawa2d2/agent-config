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
            gh = base / 'gh'
            gh.write_text('#!/bin/sh\ntouch "$HOME/gh-called"\nexit 1\n')
            gh.chmod(0o755)
            env = dict(os.environ, HOME=directory, XDG_STATE_HOME=str(base / 'state'),
                       XDG_CONFIG_HOME=str(base / 'config'), XDG_DATA_HOME=str(base / 'data'),
                       XDG_CACHE_HOME=str(base / 'cache'),
                       PLAN_TEST_ROOT=str(ROOT), PLAN_TEST_DIRECTORY=str(workspace),
                       AGENT_CONFIG_DELEGATE_WORKSPACE=str(workspace), DONE_FILE=str(workspace / 'done.md'),
                       PATH=os.pathsep.join((directory, str(ROOT / 'bin'), os.environ['PATH'])))
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE',
                                     '-l', str(ROOT / 'tests/plan_manual_completion.lua')],
                                    cwd=workspace, env=env, capture_output=True, text=True, timeout=35)
            self.assertFalse((base / 'gh-called').exists(), 'Manual completion invoked gh')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
