#!/usr/bin/env python3
"""Duplicate plan launches, using real concurrent owners and isolated UI commands."""
import http.client
import json
import os
import pty
import shlex
import shutil
import socket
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
        self.workspace = self.base / 'cockpit-workspace'
        self.workspace.mkdir()
        self.plan = self.workspace / 'plan.md'
        self.plan.write_text('# Unchanged plan\n')
        (self.base / 'agent-task').symlink_to(ROOT / 'bin/agent-task')
        self.env = dict(os.environ, COCKPIT_WORKSPACE='', HOME=str(self.base), XDG_STATE_HOME=str(self.base / 'state'),
                        AGENT_CONFIG_DELEGATE_WORKSPACE=str(self.workspace),
                        PATH=str(self.base) + os.pathsep + os.environ['PATH'],
                        TMUX='/isolated/socket,123,0', TMUX_PANE='%17', TEST_BASE=str(self.base))
        self.script('nvim', """
with (base / 'editors').open('a') as stream:
    stream.write(os.environ['AGENT_CONFIG_DELEGATE_WORKSPACE'] + '\\n')
with (base / 'sockets').open('a') as stream:
    stream.write(sys.argv[sys.argv.index('--listen') + 1] + '\\n')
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
    pane = a[a.index('-t') + 1]
    if os.environ.get('MISSING_OWNER') and pane == '%17': sys.exit(1)
    session = ('$8' if os.environ.get('MOVED_PANE') else '$7') if pane == '%17' else os.environ.get('TEST_SESSION', '$7')
    print(session + ' ' + pane + ' 0')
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
        (self.base / 'ready').unlink(missing_ok=True)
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

    def test_plan_path_ignores_old_workspace_override(self):
        env = dict(self.env, AGENT_CONFIG_DELEGATE_WORKSPACE='/tmp/plan-override-control')
        env.pop('PLAN_FILE', None)
        result = subprocess.run([str(ROOT / 'bin/plan'), 'path'], env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.plan))

    def test_same_session_switches_without_confirmation(self):
        self.start_owner()
        for answer in ('', 'n\n'):
            with self.subTest(answer=answer):
                result = self.launch(answer, TMUX_PANE='%18')
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn('[Y/n]', result.stdout)
                self.assertEqual(self.commands()[-3:], [['select-pane', '-t', '%17'],
                                 ['select-window', '-t', '%17'], ['switch-client', '-t', '$7']])
        self.assertEqual((self.base / 'editors').read_text().splitlines(), [str(self.workspace)])
        self.assertEqual(self.plan.read_text(), '# Unchanged plan\n')

    def test_different_sessions_have_concurrent_editors_and_sockets(self):
        self.start_owner()
        self.start_owner(TEST_SESSION='$8', TMUX_PANE='%18')
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 2)
        self.assertEqual(len(set((self.base / 'sockets').read_text().splitlines())), 2)
        for session, pane in (('$7', '%17'), ('$8', '%18')):
            result = self.launch(TEST_SESSION=session, TMUX_PANE=pane)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(self.commands()[-1], ['switch-client', '-t', session])
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 2)

    def test_moved_owner_is_not_followed_to_another_session(self):
        self.start_owner()
        result = self.launch(TMUX_PANE='%18', MOVED_PANE='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('moved to another session', result.stdout)
        self.assertFalse(any(command[0] == 'switch-client' for command in self.commands()))

    def test_moved_owner_is_reused_from_destination_session(self):
        self.start_owner()
        result = self.launch(TEST_SESSION='$8', TMUX_PANE='%18', MOVED_PANE='1')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.commands()[-3:], [['select-pane', '-t', '%17'],
                         ['select-window', '-t', '%17'], ['switch-client', '-t', '$8']])
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 1)

    def test_unavailable_other_session_owner_does_not_block_new_editor(self):
        self.start_owner()
        result = self.launch(TEST_SESSION='$8', TMUX_PANE='%18', MISSING_OWNER='1')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('ignoring its unrelated session lock', result.stdout)
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 2)

    def test_missing_pane_errors_before_prompt_and_editor(self):
        self.start_owner()
        result = self.launch(MISSING_PANE='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('tmux pane is unavailable', result.stdout)
        self.assertNotIn('[Y/n]', result.stdout)
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 1)

    def test_owner_without_tmux_errors_before_editor(self):
        self.start_owner(TMUX='', TMUX_PANE='')
        alias = self.base / 'shared-plan'
        alias.mkdir()
        (alias / 'plan.md').symlink_to(self.plan)
        result = self.launch(TMUX='', TMUX_PANE='', COCKPIT_WORKSPACE=str(alias))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('tmux pane is unavailable', result.stdout)
        self.assertFalse((self.base / 'tmux.log').exists())
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 1)

    def test_moved_owner_lookup_distinguishes_workspace_from_plan_target(self):
        self.start_owner()
        other = self.base / 'other'
        other.mkdir()
        (other / 'plan.md').symlink_to(self.plan)
        result = self.launch(TEST_SESSION='$8', TMUX_PANE='%18', MOVED_PANE='1',
                             COCKPIT_WORKSPACE=str(other))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.base / 'editors').read_text().splitlines(),
                         [str(self.workspace), str(other)])
        self.assertFalse(any(command[0] == 'select-pane' for command in self.commands()))

    def test_exit_releases_lock_and_preserves_editor_exit_code(self):
        for code in ('3', '0'):
            result = self.launch(EDITOR_EXIT=code)
            self.assertEqual(result.returncode, int(code), result.stdout + result.stderr)
        self.assertTrue(all(command[0] == 'display-message' for command in self.commands()))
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
        other_pane = run('display-message', '-p', '-t', 'other', '#{pane_id}')
        result = self.launch(TMUX_PANE=other_pane)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 2)
        self.assertEqual(len(set((self.base / 'sockets').read_text().splitlines())), 2)

    def test_workspace_relaunch_on_private_tmux_server(self):
        if not all(shutil.which(tool) for tool in ('tmux', 'nvim')):
            self.skipTest('tmux and nvim are required')
        env = dict(PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH'],
                   HOME=str(self.base), XDG_STATE_HOME=str(self.base / 'state'),
                   TERM='xterm-256color', SHELL='/bin/sh')
        tmux = ['tmux', '-f', '/dev/null', '-S', str(self.base / 'private.sock')]

        def run(*args):
            return subprocess.check_output(tmux + list(args), env=env, text=True).strip()

        with subprocess.Popen(tmux + ['-C', 'new-session', '-c', str(self.base), '-s', 'plan'], env=env,
                              cwd=self.base, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True) as client:
            try:
                while not client.stdout.readline().startswith('%session-changed'):
                    self.assertIsNone(client.poll())
                launcher = run('display-message', '-p', '-t', 'plan', '#{pane_id}')
                owners = {}
                for name in ('a', 'b'):
                    pane = run('new-window', '-c', str(self.base), '-P', '-F', '#{pane_id}', '-t', 'plan',
                               f'COCKPIT_WORKSPACE="$PWD/{name}" plan --no-llm')
                    workspace = self.base / name
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        for sock in (self.base / 'state/agent-config/cockpit').glob('*.sock'):
                            result = subprocess.run(['nvim', '--server', str(sock), '--remote-expr',
                                                     'expand("%:p")'], env=env, capture_output=True, text=True, timeout=5)
                            if result.returncode == 0 and result.stdout.strip() == str(workspace / 'plan.md'):
                                owners[name] = (pane, sock)
                                break
                        if name in owners:
                            break
                        time.sleep(.05)
                    self.assertIn(name, owners, f'{name}/plan.md did not open in its own editor')
                self.assertNotEqual(owners['a'][1], owners['b'][1])
                (self.base / 'alias').symlink_to(self.base / 'a')
                for path, name in [('a', 'a'), ('b', 'b'), ('alias', 'a')]:
                    run('select-window', '-t', launcher)
                    run('send-keys', '-t', launcher,
                        f'COCKPIT_WORKSPACE="$PWD/{path}" plan && tmux wait-for -S focused', 'Enter')
                    subprocess.run(tmux + ['wait-for', 'focused'], env=env, check=True, timeout=5)
                    self.assertEqual(run('display-message', '-p', '-t', 'plan', '#{pane_id}'), owners[name][0])
            finally:
                client.terminate()
                subprocess.run(tmux + ['kill-server'], env=env, capture_output=True)

    def test_web_collision_on_private_tmux_server(self):
        for tool in ('tmux', 'nvim'):
            if not shutil.which(tool):
                self.skipTest(tool + ' is unavailable')
        env = dict(PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH'],
                   HOME=str(self.base), XDG_STATE_HOME=str(self.base / 'state'),
                   TERM='xterm-256color', SHELL='/bin/sh')
        tmux = ['tmux', '-f', '/dev/null', '-S', str(self.base / 'private.sock')]

        def launch(session, port, home=None):
            command = shlex.join(['plan', '--web', '--port', str(port), '--no-llm'])
            if home:
                command = shlex.join(['env', 'HOME=' + str(home)]) + ' ' + command
            subprocess.run(tmux + ['new-session', '-d', '-s', session,
                           f'{command} 2>{session}.err; code=$?; '
                           f'tmux capture-pane -p -t "$TMUX_PANE" >{session}.out; echo $code >{session}.exit'],
                           cwd=self.base, env=env, check=True)

        def wait(check, session):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                result = check()
                if result:
                    return result
                if (self.base / (session + '.exit')).exists():
                    break
                time.sleep(.05)
            output = self.base / (session + '.out')
            self.fail(session + ': ' + (self.base / (session + '.err')).read_text()
                      + (output.read_text() if output.exists() else ''))

        def editor(session):
            pane = subprocess.check_output(tmux + ['display-message', '-p', '-t', session,
                                           '#{pane_id}'], env=env, text=True).strip()
            for lock in (self.base / 'state/agent-config/cockpit').glob('*.lock'):
                try:
                    record = json.loads(lock.read_text())
                except json.JSONDecodeError:
                    continue
                if record['pane'] == pane and Path(record['server']).is_socket():
                    result = subprocess.run(['nvim', '--server', record['server'], '--remote-expr',
                                             'expand("%:p")'], capture_output=True, env=env, text=True)
                    if result.returncode == 0 and Path(result.stdout.strip()).resolve() == self.plan:
                        return record

        def page(port):
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
            try:
                connection.request('GET', '/')
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                return response.read()
            finally:
                connection.close()

        launch('first', 0)
        self.addCleanup(lambda: subprocess.run(tmux + ['kill-server'], env=env, capture_output=True))
        first = wait(lambda: editor('first'), 'first')
        bind, port = first['web']
        self.assertEqual(bind, '127.0.0.1')
        self.assertGreater(port, 0)
        original = page(port)
        other_home = self.base / 'other'
        other_workspace = other_home / 'cockpit-workspace'
        other_workspace.mkdir(parents=True)
        launch('other_plan', port, other_home)
        wait(lambda: (self.base / 'other_plan.exit').exists(), 'other_plan')
        self.assertNotEqual((self.base / 'other_plan.exit').read_text().strip(), '0')
        self.assertIn('Address already in use', (self.base / 'other_plan.out').read_text())
        (other_workspace / 'plan.md').unlink()
        (other_workspace / 'plan.md').symlink_to(self.plan)
        launch('second', port, other_home)
        second = wait(lambda: editor('second'), 'second')
        self.assertNotEqual(first['server'], second['server'])
        self.assertFalse(second['web'])
        self.assertEqual((self.base / 'second.err').read_text().count('Plan Web is already listening'), 1)
        self.assertEqual(page(port), original)
        with socket.socket() as foreign:
            foreign.bind(('127.0.0.1', 0))
            foreign.listen()
            launch('foreign', foreign.getsockname()[1])
            wait(lambda: (self.base / 'foreign.exit').exists(), 'foreign')
            self.assertNotEqual((self.base / 'foreign.exit').read_text().strip(), '0')
            self.assertIn('Address already in use', (self.base / 'foreign.out').read_text())

    def test_switch_failure_is_reported_without_editor(self):
        self.start_owner()
        result = self.launch('y\n', SWITCH_FAILURE='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('error', result.stdout)
        self.assertEqual(len((self.base / 'editors').read_text().splitlines()), 1)


if __name__ == '__main__':
    unittest.main()
