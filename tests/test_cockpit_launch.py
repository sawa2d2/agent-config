#!/usr/bin/env python3
"""Duplicate plan launches, using real concurrent owners and isolated UI commands."""
import json
import os
import pty
import shutil
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Launch(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.workspace = self.base / 'workspace'
        self.workspace.mkdir()
        self.plan = self.workspace / 'plan.md'
        self.plan.write_text('# Unchanged plan\n')
        (self.base / 'agent-task').symlink_to(ROOT / 'bin/agent-task')
        self.env = dict(os.environ, HOME=str(self.base), XDG_STATE_HOME=str(self.base / 'state'),
                        AGENT_CONFIG_DELEGATE_WORKSPACE=str(self.workspace),
                        PATH=str(self.base) + os.pathsep + os.environ['PATH'],
                        TMUX='/isolated/socket,123,0', TMUX_PANE='%17', TEST_BASE=str(self.base))
        self.script('nvim', """
with (base / 'editors').open('a') as stream:
    stream.write(os.environ['AGENT_CONFIG_DELEGATE_WORKSPACE'] + '\\n')
if os.environ.get('HOLD_EDITOR'):
    (base / 'ready').touch()
    sys.stdin.read()
sys.exit(int(os.environ.get('EDITOR_EXIT', '0')))
""")
        self.script('tmux', """
a = sys.argv[1:]
assert a[:2] == ['-S', '/isolated/socket'], a
with (base / 'tmux.log').open('a') as stream:
    stream.write(json.dumps(a[2:]) + '\\n')
if a[2] == 'display-message':
    if os.environ.get('MISSING_PANE'):
        sys.exit(1)
    print('$7 %17 0')
elif os.environ.get('SWITCH_FAILURE'):
    sys.exit(1)
""")

    def script(self, name, body):
        path = self.base / name
        path.write_text('#!/usr/bin/env python3\nimport json, os, pathlib, sys\n'
                        'base = pathlib.Path(os.environ["TEST_BASE"])\n' + body)
        path.chmod(0o755)

    def launch(self, answer='', **env):
        return subprocess.run([str(ROOT / 'bin/plan')], input=answer,
                              capture_output=True, text=True, env=dict(self.env, **env), timeout=5)

    def start_owner(self, **env):
        owner = subprocess.Popen([str(ROOT / 'bin/agent-task'), 'edit'],
                                 env=dict(self.env, HOLD_EDITOR='1', **env),
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        def stop():
            owner.communicate('', timeout=5)
        self.addCleanup(stop)
        deadline = time.monotonic() + 5
        while not (self.base / 'ready').exists():
            if owner.poll() is not None or time.monotonic() > deadline:
                self.fail('Owner did not reach the editor')
            time.sleep(.01)
        return owner

    def commands(self):
        return [json.loads(line) for line in (self.base / 'tmux.log').read_text().splitlines()]

    def test_enter_and_y_switch_without_opening_editor(self):
        self.start_owner()
        for answer in ('\n', 'y\n'):
            with self.subTest(answer=answer):
                result = self.launch(answer)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('OCP is already running for this plan.', result.stdout)
                self.assertEqual(self.commands()[-3:], [['select-pane', '-t', '%17'],
                                 ['select-window', '-t', '%17'], ['switch-client', '-t', '$7']])
        self.assertEqual((self.base / 'editors').read_text().splitlines(), [str(self.workspace)])
        self.assertEqual(self.plan.read_text(), '# Unchanged plan\n')

    def test_n_exits_without_switch_or_editor(self):
        self.start_owner()
        result = self.launch('n\n')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.commands()), 1)
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 1)

    def test_missing_pane_errors_before_prompt_and_editor(self):
        self.start_owner()
        result = self.launch(MISSING_PANE='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('tmux pane is unavailable', result.stdout)
        self.assertNotIn('[Y/n]', result.stdout)
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 1)

    def test_owner_without_tmux_errors_before_editor(self):
        self.start_owner(TMUX='', TMUX_PANE='')
        result = self.launch()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('tmux pane is unavailable', result.stdout)
        self.assertFalse((self.base / 'tmux.log').exists())
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 1)

    def test_symlink_alias_detects_same_plan_and_other_plan_starts_normally(self):
        self.start_owner()
        alias = self.base / 'alias'
        alias.mkdir()
        (alias / 'plan.md').symlink_to(self.plan)
        result = self.launch('n\n', AGENT_CONFIG_DELEGATE_WORKSPACE=str(alias))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('[Y/n]', result.stdout)
        other = self.base / 'other'
        result = self.launch(AGENT_CONFIG_DELEGATE_WORKSPACE=str(other))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((other / 'plan.md').read_text(), '# Plan\n\n')
        self.assertEqual((self.base / 'editors').read_text().splitlines(), [str(self.workspace), str(other)])

    def test_exit_releases_lock_and_preserves_editor_exit_code(self):
        for code in ('3', '0'):
            result = self.launch(EDITOR_EXIT=code)
            self.assertEqual(result.returncode, int(code), result.stdout + result.stderr)
        self.assertFalse((self.base / 'tmux.log').exists())
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 2)

    def test_real_tmux_switch_on_private_server(self):
        tmux = shutil.which('tmux', path=os.environ['PATH'])
        if not tmux:
            self.skipTest('tmux is unavailable')
        socket = str(self.base / 'private.sock')
        command = [tmux, '-S', socket]
        def run(*args):
            return subprocess.check_output(command + list(args), text=True).strip()
        run('new-session', '-d', '-s', 'owner', 'sleep 30')
        self.addCleanup(lambda: subprocess.run(command + ['kill-server'], capture_output=True))
        pane = run('display-message', '-p', '-t', 'owner', '#{pane_id}')
        run('new-session', '-d', '-s', 'other', 'sleep 30')
        child, terminal = pty.fork()
        if child == 0:
            os.environ['TERM'] = 'xterm'
            os.execv(tmux, command + ['attach-session', '-t', 'other'])
        def close_client():
            subprocess.run(command + ['detach-client', '-a'], capture_output=True)
            os.close(terminal)
            os.waitpid(child, 0)
        self.addCleanup(close_client)
        deadline = time.monotonic() + 5
        while not run('list-clients', '-F', '#{client_session}'):
            if time.monotonic() > deadline:
                self.fail('Private tmux client did not attach')
            time.sleep(.01)
        (self.base / 'tmux').unlink()
        (self.base / 'tmux').symlink_to(tmux)
        self.env.update(TMUX=socket + ',123,0', TMUX_PANE=pane)
        self.start_owner()
        result = self.launch('y\n')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(run('list-clients', '-F', '#{client_session}'), 'owner')
        self.assertEqual(run('display-message', '-p', '-t', 'owner', '#{pane_id}'), pane)
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 1)

    def test_switch_failure_is_reported_without_editor(self):
        self.start_owner()
        result = self.launch('y\n', SWITCH_FAILURE='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('error', result.stdout)
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 1)


if __name__ == '__main__':
    unittest.main()
