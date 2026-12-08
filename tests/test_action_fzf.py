"""Exercise the manual fzf pane against an isolated, real tmux server."""
import base64
from contextlib import ExitStack
import json
import os
import pty
import select
import struct
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest
import fcntl
import termios

ROOT = Path(__file__).resolve().parents[1]


class Workspace(unittest.TestCase):
    def test_status_distinguishes_source_errors_from_empty_registry(self):
        with tempfile.TemporaryDirectory() as temporary:
            origins = Path(temporary) / 'origins'
            env = dict(os.environ, HOME=temporary, AGENT_CONFIG_OCP_ORIGINS=str(origins))

            def status():
                return subprocess.run([str(ROOT / 'bin/agent-task'), 'actions-status'],
                                      capture_output=True, text=True, env=env)

            for source in ('missing', 'file', 'malformed'):
                with self.subTest(source=source):
                    if source == 'file':
                        origins.write_text('not a directory')
                    elif source == 'malformed':
                        origins.unlink()
                        origins.mkdir()
                        (origins / 'broken.json').write_text('{broken')
                    result = status()
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertTrue(json.loads(result.stdout)['error'])
            (origins / 'broken.json').unlink()
            result = status()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout, '')

    def test_fixed_public_workspace_and_resolved_internal_workspace(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            origins = base / 'origins'
            origins.mkdir()
            workspaces = [base / 'cockpit-workspace', base / 'environment', base / 'explicit']
            env = dict(os.environ, HOME=temporary, AGENT_CONFIG_OCP_ORIGINS=str(origins))
            env.pop('AGENT_CONFIG_DELEGATE_WORKSPACE', None)
            for workspace in workspaces:
                workspace.mkdir()
                origin = origins / (workspace.name + '.json')
                origin.write_text(json.dumps(dict(workspace=str(workspace), adapter='codex', session=workspace.name)))
                result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'],
                                        input=json.dumps(dict(op='set', origin=str(origin), title=workspace.name,
                                                              category='decision', request='Choose in Neovim')),
                                        capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            env['AGENT_CONFIG_DELEGATE_WORKSPACE'] = str(workspaces[1])
            for arguments, workspace in (([], workspaces[0]),
                                         (['--workspace', str(workspaces[2])], workspaces[2])):
                result = subprocess.run([shutil.which('python3'), str(ROOT / 'lib/action_fzf.py'),
                                         'rows', *arguments], capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('[decision] ' + workspace.name + ' |', result.stdout)
                self.assertEqual(len(result.stdout.splitlines()), 1, result.stdout)
            for command in ('actions', 'actions-status'):
                result = subprocess.run([str(ROOT / 'bin/agent-task'), command, '--workspace', str(workspaces[2])],
                                        capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn('unrecognized arguments: --workspace', result.stderr)

    def test_origins_follow_neovim_state_and_cockpit_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            cases = [({}, base / '.local/state/nvim'),
                     ({'XDG_STATE_HOME': str(base / 'state')}, base / 'state/nvim'),
                     ({'XDG_STATE_HOME': str(base / 'state'), 'NVIM_APPNAME': 'custom'}, base / 'state/custom'),
                     ({'AGENT_CONFIG_OCP_ORIGINS': str(base / 'inherited')}, None)]
            for settings, state in cases:
                with self.subTest(settings=settings):
                    origins = state / 'agent-config/cockpit/origins' if state else base / 'inherited'
                    origins.mkdir(parents=True)
                    origin = origins / 'owner.json'
                    origin.write_text(json.dumps(dict(workspace=str(base / 'cockpit-workspace'), adapter='codex', session='owner')))
                    env = dict(os.environ, HOME=temporary, AGENT_CONFIG_DELEGATE_WORKSPACE=str(base / 'cockpit-workspace'))
                    for key in ('XDG_STATE_HOME', 'NVIM_APPNAME', 'AGENT_CONFIG_OCP_ORIGINS'):
                        env.pop(key, None)
                    env.update(settings)
                    result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'],
                                            input=json.dumps(dict(op='set', origin=str(origin), title='Auto origins',
                                                                  category='decision', request='Choose in Neovim')),
                                            capture_output=True, text=True, env=env)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    result = subprocess.run([shutil.which('python3'), str(ROOT / 'lib/action_fzf.py'), 'rows'],
                                            capture_output=True, text=True, env=env)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn('[decision] Auto origins |', result.stdout)


@unittest.skipUnless(shutil.which('tmux') and shutil.which('fzf'), 'tmux and fzf required')
class Pane(unittest.TestCase):
    def test_status_and_popup_are_read_only(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as cleanup:
            base = Path(temporary)
            (base / 'cockpit-workspace').mkdir()
            origins = base / 'origins'
            origins.mkdir()
            env = dict(os.environ, HOME=temporary, AGENT_CONFIG_OCP_ORIGINS=str(origins),
                       AGENT_CONFIG_DELEGATE_WORKSPACE=str(base / 'other'), TERM='xterm-256color')
            origin = origins / 'owner.json'
            other = origins / 'other.json'
            for path, workspace in ((origin, base / 'cockpit-workspace'), (other, base / 'other')):
                path.write_text(json.dumps(dict(workspace=str(workspace), adapter='codex', session=path.stem)))

            def action(**request):
                result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'], env=env,
                                        input=json.dumps(dict({'origin': str(origin)}, **request)),
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return json.loads(result.stdout)

            def snapshot():
                return {str(path): path.read_bytes() for path in origins.rglob('*') if path.is_file()}

            def status(expected):
                before = snapshot()
                result = subprocess.run([str(ROOT / 'bin/agent-task'), 'actions-status'], env=env,
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stdout, expected)
                self.assertEqual(snapshot(), before)

            status('')
            action(op='set', origin=str(other), title='FOREIGN POPUP', category='manual', request='Other workspace')
            status('')
            item = action(op='set', title='POPUP FIXTURE', category='verification', request='Check fixture')
            status('● 1\n')
            response = dict(id=item['id'], response='これからやる', response_revision=0,
                            expected={key: item.get(key) for key in ('category', 'request', 'candidates', 'reply')})
            action(op='claim', **response)
            status('● 1\n')
            action(op='sent', **response)
            status('● 1\n')
            second = action(op='set', title='SECOND_POPUP', category='decision', request='Choose fixture')
            status('● 2\n')

            socket = str(base / 'tmux.sock')
            def tmux(*args):
                return subprocess.check_output(['tmux', '-S', socket, *args], text=True).strip()
            tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'popup', '-x', '160', '-y', '40')
            cleanup.callback(subprocess.run, ['tmux', '-S', socket, 'kill-server'], capture_output=True)
            master, slave = pty.openpty()
            cleanup.callback(os.close, master)
            cleanup.callback(os.close, slave)
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 160, 0, 0))
            client = subprocess.Popen(['tmux', '-S', socket, 'attach-session', '-t', 'popup'],
                                      stdin=slave, stdout=slave, stderr=slave, env=env)
            cleanup.callback(client.wait, timeout=5)
            cleanup.callback(client.terminate)
            output = b''
            def wait_for(text):
                nonlocal output
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if text.encode() in output:
                        return
                    if select.select([master], [], [], .05)[0]:
                        output += os.read(master, 65536)
                self.fail('Timed out waiting for ' + text + ': ' + repr(output[-4000:]))
            wait_for('[popup]')
            original_panes = tmux('list-panes', '-a', '-F', '#{pane_id}')
            prefix = ['env', 'HOME=' + temporary, 'AGENT_CONFIG_OCP_ORIGINS=' + str(origins)]
            status_command = shlex.join([*prefix, str(ROOT / 'bin/agent-task'), 'actions-status'])
            tmux('set-option', 'status-interval', '1')
            tmux('set-option', 'status-right', '#(' + status_command + ')')
            before = snapshot()
            wait_for('● 2')
            closed = base / 'closed'
            command = shlex.join([*prefix, str(ROOT / 'bin/agent-task'), 'actions']) + '; touch ' + shlex.quote(str(closed))
            # Exercise the documented binding through a real terminal client.
            tmux('bind-key', 'A', 'display-popup', '-E', '-w', '90%', '-h', '80%', command)
            for close in ('escape', 'display-popup -C'):
                output = b''
                os.write(master, b'\x02A')
                wait_for('POPUP FIXTURE')
                wait_for('SECOND_POPUP')
                self.assertNotIn(b'FOREIGN POPUP', output)
                self.assertEqual(snapshot(), before)
                output = b''
                if close == 'escape':
                    os.write(master, b'\x1b')
                    deadline = time.monotonic() + 10
                    while not closed.exists() and time.monotonic() < deadline:
                        if select.select([master], [], [], .05)[0]:
                            output += os.read(master, 65536)
                    self.assertTrue(closed.exists(), 'Esc must exit fzf before reopening')
                else:
                    tmux('display-popup', '-C')
                wait_for('[popup]')
                self.assertEqual(snapshot(), before)
                self.assertEqual(tmux('list-panes', '-a', '-F', '#{pane_id}'), original_panes)
            action(op='resolve', id=second['id'], resolution='Fixture handled')
            status('● 1\n')
            output = b''
            wait_for('● 1')
            response.update(response='動いた', response_revision=1)
            response['expected'] = {key: item.get(key) for key in ('category', 'request', 'candidates', 'reply')}
            action(op='claim', **response)
            status('● 1\n')
            action(op='sent', **response)
            status('')
            action(op='resolve', id=item['id'], resolution='Fixture complete')
            status('')

    @unittest.skipUnless(shutil.which('nvim'), 'Neovim required')
    def test_vim_keys_and_category_actions(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as cleanup:
            base = Path(temporary)
            (base / 'cockpit-workspace').mkdir()
            state = base / 'state'
            origins = state / 'nvim/agent-config/cockpit/origins'
            origins.mkdir(parents=True)
            origin = origins / 'owner.json'
            origin.write_text(json.dumps(dict(workspace=str(base / 'cockpit-workspace'), adapter='codex', session='owner')))
            socket = str(base / 'tmux')
            def tmux(*args):
                return subprocess.check_output(['tmux', '-S', socket, *args], text=True).strip()
            tmux('new-session', '-d', '-s', 'test', '-x', '240', '-y', '40')
            cleanup.callback(subprocess.run, ['tmux', '-S', socket, 'kill-server'], capture_output=True)
            pane = tmux('display-message', '-p', '-t', 'test', '#{pane_id}')
            editor = tmux('split-window', '-d', '-P', '-F', '#{pane_id}')
            server = tmux('display-message', '-p', '#{pid}')
            env = dict(os.environ, HOME=temporary, XDG_STATE_HOME=str(state), TASK_ROOT=str(ROOT), TASK_READY=str(base / 'ready'),
                       TASK_EVENTS=str(base / 'events'), AGENT_CONFIG_DELEGATE_WORKSPACE=str(base / 'cockpit-workspace'),
                       AGENT_CONFIG_OCP_ORIGINS=str(origins), TMUX=socket + ',' + server + ',0',
                       PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH'])
            def wait(predicate):
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if predicate(): return
                    time.sleep(.05)
                self.fail('Timed out\n' + tmux('capture-pane', '-p', '-t', pane) + '\nEditor:\n' + tmux('capture-pane', '-p', '-t', editor))
            editor_socket = str(base / 'nvim.sock')
            editor_command = shlex.join(['env', *[key + '=' + env[key] for key in (
                'HOME', 'XDG_STATE_HOME', 'TASK_ROOT', 'TASK_READY', 'TASK_EVENTS', 'AGENT_CONFIG_DELEGATE_WORKSPACE', 'PATH')],
                'nvim', '-u', 'NONE', '-i', 'NONE', '--listen', editor_socket,
                '-c', 'luafile ' + str(ROOT / 'tests/action_fzf_nvim.lua')])
            tmux('send-keys', '-t', editor, editor_command, 'Enter')
            wait(lambda: (base / 'ready').exists())
            # Use the same held owner record as agent-task edit, without installing settings.
            owner_directory = state / 'agent-config/cockpit'
            owner_directory.mkdir(parents=True)
            import fcntl
            owner = cleanup.enter_context((owner_directory / 'fixture.lock').open('w+'))
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            json.dump(dict(server=editor_socket, pane=editor, tmux=env['TMUX']), owner)
            owner.flush()
            client = subprocess.Popen(['tmux', '-S', socket, '-C', 'attach-session', '-f', 'no-output', '-t', 'test'],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            cleanup.callback(client.communicate, 'detach-client\n', timeout=5)
            while not client.stdout.readline().startswith('%session-changed'):
                self.assertIsNone(client.poll())
            command = shlex.join(['env', *[key + '=' + env[key] for key in (
                'HOME', 'XDG_STATE_HOME', 'AGENT_CONFIG_DELEGATE_WORKSPACE', 'AGENT_CONFIG_OCP_ORIGINS')],
                str(ROOT / 'bin/agent-task'), 'actions'])
            tmux('send-keys', '-t', pane, command, 'Enter')
            def action(**request):
                result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'],
                                        input=json.dumps(dict(origin=str(origin), **request)),
                                        capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return json.loads(result.stdout)
            def events():
                path = base / 'events'
                return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
            for index, category in enumerate(('merge', 'permission', 'decision', 'verification', 'manual')):
                item = action(op='set', title='Fixture ' + category, category=category, request='Explicit fixture request',
                              candidates=['CSV', 'JSON'] if category == 'decision' else None,
                              reply=dict(target=str(origin), content='$a "/fixture/worktree"', worktree='/fixture/worktree')
                              if category == 'merge' else dict(target=str(origin), task='fixture', content='Implement fixture')
                              if category == 'permission' else None)
                wait(lambda: item['title'] in tmux('capture-pane', '-p', '-t', pane))
                if category == 'merge':
                    wait(lambda: '$a "/fixture/worktree"' in tmux('capture-pane', '-p', '-t', pane))
                before = len(events())
                tmux('select-pane', '-t', pane)
                tmux('send-keys', '-t', pane, 'Enter' if index % 2 == 0 else 'a')
                if category in ('decision', 'verification'):
                    wait(lambda: ('CSV' if category == 'decision' else 'It worked') in tmux('capture-pane', '-p', '-t', pane))
                    tmux('send-keys', '-t', pane, 'Enter')
                if category == 'manual':
                    wait(lambda: 'No longer needed' in tmux('capture-pane', '-p', '-t', pane))
                    tmux('send-keys', '-t', pane, 'Up', 'Up', 'Enter')
                    wait(lambda: 'Result (optional):' in tmux('capture-pane', '-p', '-t', pane))
                    tmux('send-keys', '-t', pane, 'Actual fixture result', 'Enter')
                expected = 'reply' if category in ('merge', 'permission') else 'response'
                wait(lambda: any(event['kind'] == expected for event in events()[before:]))
                self.assertEqual(tmux('display-message', '-p', '-t', 'test', '#{pane_id}'), pane)
                if category == 'merge':
                    self.assertEqual(events()[-1]['content'], '$a "/fixture/worktree"')
                if category in ('decision', 'verification'):
                    response = json.loads(events()[-1]['content'].split('\n', 1)[1])
                    self.assertEqual(response['response'], 'CSV' if category == 'decision' else 'It worked')
                if category == 'manual':
                    self.assertIn('Done: Actual fixture result', events()[-1]['content'])
                if category != 'manual': action(op='resolve', id=item['id'], resolution='Fixture handled')
                wait(lambda: item['title'] not in tmux('capture-pane', '-p', '-t', pane))
            # Cancellation stays entirely in the terminal and does not claim/send.
            for category in ('decision', 'manual'):
                cancelled = action(op='set', title='Cancel ' + category, category=category,
                                   request='Do not submit', candidates=['Yes', 'No'] if category == 'decision' else None)
                wait(lambda: cancelled['title'] in tmux('capture-pane', '-p', '-t', pane))
                before = events()
                tmux('send-keys', '-t', pane, 'Enter')
                wait(lambda: ('Other (describe)' if category == 'decision' else 'No longer needed') in tmux('capture-pane', '-p', '-t', pane))
                tmux('send-keys', '-t', pane, 'Escape' if category == 'decision' else 'Enter')
                wait(lambda: 'Action Required |' in tmux('capture-pane', '-p', '-t', pane))
                self.assertEqual(events(), before)
                self.assertNotIn('delivery', action(op='list')[0])
                action(op='resolve', id=cancelled['id'], resolution='Cancelled fixture')
                wait(lambda: cancelled['title'] not in tmux('capture-pane', '-p', '-t', pane))
            # Free text remains response data even when it looks like approval.
            free = action(op='set', title='Free text', category='decision', request='Describe result')
            wait(lambda: free['title'] in tmux('capture-pane', '-p', '-t', pane))
            tmux('send-keys', '-t', pane, 'a')
            wait(lambda: 'Response (Ctrl-C cancels):' in tmux('capture-pane', '-p', '-t', pane))
            tmux('send-keys', '-t', pane, '$a "/literal/data"', 'Enter')
            wait(lambda: action(op='list')[0].get('delivery') == 'sent')
            self.assertEqual(json.loads(events()[-1]['content'].split('\n', 1)[1])['response'], '$a "/literal/data"')
            action(op='resolve', id=free['id'], resolution='Handled free text')
            wait(lambda: free['title'] not in tmux('capture-pane', '-p', '-t', pane))
            # Persisted Japanese deferrals and the companion English UI both stay
            # available for a subsequent actual result through this same transport.
            for language in (['Japanese', 'English'] if os.environ.get('ACTION_FZF_ENGLISH_VERIFY') == '1' else ['Japanese']):
                deferred = action(op='set', title=language + ' deferred', category='verification', request='Run fixture')
                wait(lambda: deferred['title'] in tmux('capture-pane', '-p', '-t', pane))
                if language == 'Japanese':
                    expected = {key: deferred.get(key) for key in ('category', 'request', 'candidates', 'reply')}
                    action(op='claim', id=deferred['id'], response='これからやる', response_revision=0, expected=expected)
                    action(op='sent', id=deferred['id'], response='これからやる', response_revision=0, expected=expected)
                    wait(lambda: 'これからやる' in tmux('capture-pane', '-p', '-t', pane))
                else:
                    tmux('send-keys', '-t', pane, 'Enter')
                    wait(lambda: 'I will do it now' in tmux('capture-pane', '-p', '-t', pane))
                    tmux('send-keys', '-t', pane, 'Down', 'Enter')
                    wait(lambda: action(op='list')[0].get('response') == 'I will do it now')
                    wait(lambda: any(line.startswith('>') and deferred['title'] in line
                                     for line in tmux('capture-pane', '-p', '-t', pane).splitlines()))
                tmux('send-keys', '-t', pane, 'Enter')
                wait(lambda: 'Other (describe)' in tmux('capture-pane', '-p', '-t', pane))
                tmux('send-keys', '-t', pane, 'Enter')
                wait(lambda: action(op='list')[0].get('response') == 'It worked')
                wait(lambda: deferred['title'] not in tmux('capture-pane', '-p', '-t', pane))
                action(op='resolve', id=deferred['id'], resolution='Handled deferred fixture')
            wait(lambda: '0/0' in tmux('capture-pane', '-p', '-t', pane))
            for key, tab in [('L', 2), ('H', 1)]:
                before = len(events())
                tmux('send-keys', '-t', pane, key)
                wait(lambda: any(event == dict(kind='tab', tab=tab) for event in events()[before:]))
                wait(lambda: '0/0' in tmux('capture-pane', '-p', '-t', pane))
            # An old displayed approval must never submit a newly registered reply.
            stale = action(op='set', title='Stale reply', category='permission', request='Old request',
                           reply=dict(target=str(origin), task='fixture', content='Old fixture reply'))
            displayed = action(op='list')[0]
            token = base64.urlsafe_b64encode(json.dumps([str(origin), stale['id'], None]).encode()).decode()
            snapshot = base64.urlsafe_b64encode(json.dumps(displayed).encode()).decode()
            action(op='set', id=stale['id'], title='Stale reply', category='permission', request='New request',
                   reply=dict(target=str(origin), task='fixture', content='New fixture reply'))
            before = events()
            result = subprocess.run([shutil.which('python3'), str(ROOT / 'lib/action_fzf.py'), 'act',
                                     '--token', token, '--expected', snapshot], capture_output=True, text=True, env=env)
            self.assertIn('Cannot act: Action changed', result.stdout)
            self.assertEqual(events(), before)
            # The editor also rechecks the snapshot after the terminal-side check.
            expression = 'luaeval("assert(loadfile(_A[1]))().call(_A[2])", ' + json.dumps([
                str(ROOT / 'deploy/nvim/lua/agent_config_action_reply.lua'), json.dumps(
                dict(workspace=str(base / 'cockpit-workspace'), item=displayed, key='enter'))]) + ')'
            result = subprocess.run(['nvim', '--server', editor_socket, '--remote-expr', expression],
                                    capture_output=True, text=True, env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Action changed', result.stdout + result.stderr)
            self.assertEqual(events(), before)
            current = action(op='list')[0]
            snapshot = base64.urlsafe_b64encode(json.dumps(current).encode()).decode()
            callback = [shutil.which('python3'), str(ROOT / 'lib/action_fzf.py'), 'act',
                        '--token', token, '--expected', snapshot]
            duplicate = cleanup.enter_context((owner_directory / 'duplicate.lock').open('w+'))
            fcntl.flock(duplicate, fcntl.LOCK_EX | fcntl.LOCK_NB)
            json.dump(dict(server=editor_socket, pane=editor, tmux=env['TMUX']), duplicate)
            duplicate.flush()
            result = subprocess.run(callback, capture_output=True, text=True, env=env)
            self.assertIn('found 2', result.stdout)
            self.assertEqual(events(), before)
            fcntl.flock(duplicate, fcntl.LOCK_UN)
            fcntl.flock(owner, fcntl.LOCK_UN)
            result = subprocess.run(callback, capture_output=True, text=True, env=env)
            self.assertIn('found 0', result.stdout)
            self.assertEqual(events(), before)

    def test_refresh_selection_jump_and_stale_rows(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as cleanup:
            base = Path(temporary)
            origins = base / 'origins'
            origins.mkdir()
            socket = str(base / 'tmux.sock')
            def tmux(*args):
                return subprocess.check_output(['tmux', '-S', socket, *args], text=True).strip()
            tmux('new-session', '-d', '-s', 'actions', '-x', '150', '-y', '35')
            cleanup.callback(subprocess.run, ['tmux', '-S', socket, 'kill-server'], capture_output=True)
            # Screens are read with capture-pane; do not fill an unread control-output pipe.
            client = subprocess.Popen(['tmux', '-S', socket, '-C', 'attach-session', '-f', 'no-output', '-t', 'actions'],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.addCleanup(client.stdin.close)
            self.addCleanup(client.stdout.close)
            self.addCleanup(client.stderr.close)
            self.addCleanup(client.wait)
            self.addCleanup(client.terminate)
            while not client.stdout.readline().startswith('%session-changed'):
                self.assertIsNone(client.poll())
            tmux('new-session', '-d', '-s', 'worker')
            worker_pane = tmux('split-window', '-d', '-t', 'worker', '-P', '-F', '#{pane_id}')
            worker_id = 'a' * 32
            tmux('set-option', '-p', '-t', worker_pane, '@codex_delegate_task', worker_id)
            server = tmux('display-message', '-p', '-t', worker_pane, '#{pid}')
            env = dict(os.environ, HOME=temporary, TMUX=socket + ',' + server + ',0', TERM='xterm-256color',
                       AGENT_CONFIG_OCP_ORIGINS=str(origins))
            origin = origins / 'owner.json'
            origin.write_text(json.dumps(dict(workspace=str(base / 'cockpit-workspace'), adapter='codex', session='owner')))
            other = origins / 'other.json'
            other.write_text(json.dumps(dict(workspace='/another-workspace', adapter='codex', session='other')))
            refs = Path(str(origin) + '.workers')
            refs.mkdir()
            (refs / (worker_id + '.json')).write_text(json.dumps(dict(repo=temporary, id=worker_id)))
            ledger = base / '.codex-tasks'
            ledger.mkdir()
            task = dict(id=worker_id, ocp_origin=str(origin), pane=worker_pane, tmux_server=server,
                        pane_pid=tmux('display-message', '-p', '-t', worker_pane, '#{pane_pid}'))
            (ledger / (worker_id + '.json')).write_text(json.dumps(task))
            def action(**request):
                result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'],
                                        input=json.dumps(dict({'origin': str(origin)}, **request)),
                                        capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return json.loads(result.stdout)
            first = action(op='set', title='First row', category='decision', request='Choose in Neovim')
            second = action(op='set', title='Worker row', category='manual', request='Inspect worker', worker=worker_id)
            action(op='set', origin=str(other), title='FOREIGN ROW', category='manual', request='Other workspace')
            args = ['--workspace', str(base / 'cockpit-workspace')]
            pane = tmux('display-message', '-p', '-t', 'actions', '#{pane_id}')
            original_panes = tmux('list-panes', '-a', '-F', '#{pane_id}')
            (base / 'cockpit-workspace').mkdir()
            command = shlex.join(['env', 'HOME=' + temporary, 'AGENT_CONFIG_OCP_ORIGINS=' + str(origins),
                                  str(ROOT / 'bin/agent-task'), 'actions'])
            tmux('send-keys', '-t', pane, command + "; printf '\\nACTIONS_EXITED\\n'", 'Enter')
            tmux('resize-window', '-t', 'actions', '-x', '240', '-y', '35')
            def screen():
                return tmux('capture-pane', '-p', '-t', pane)
            def wait_for(predicate):
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    output = screen()
                    if predicate(output):
                        return output
                    time.sleep(.1)
                current = subprocess.run([shutil.which('python3'), str(ROOT / 'lib/action_fzf.py'), 'rows', *args],
                                         capture_output=True, text=True, env=env)
                self.fail('Pane did not reach expected state:\n' + screen() +
                          '\nCurrent rows:\n' + current.stdout + current.stderr)
            wait_for(lambda text: 'First row' in text or any(
                line.strip() == 'ACTIONS_EXITED' for line in text.splitlines()))
            self.assertEqual(tmux('list-panes', '-a', '-F', '#{pane_id}'), original_panes)
            wait_for(lambda text: 'First row' in text and 'Worker row' in text)
            self.assertNotIn('FOREIGN ROW', screen())
            tmux('send-keys', '-t', pane, 'Down')
            wait_for(lambda text: any(line.startswith('>') and 'Worker row' in line for line in text.splitlines()))
            action(op='set', id=second['id'], title='Updated worker', category='manual', request='Inspect changed request', worker=worker_id)
            wait_for(lambda text: any(line.startswith('>') and 'Updated worker' in line for line in text.splitlines()))
            action(op='resolve', id=first['id'], resolution='Fixture handled')
            wait_for(lambda text: 'First row' not in text and 'Updated worker' in text)
            tmux('send-keys', '-t', pane, 'Space')
            deadline = time.monotonic() + 5
            while tmux('list-clients', '-F', '#{session_name}') != 'worker' and time.monotonic() < deadline:
                time.sleep(.1)
            self.assertEqual(tmux('list-clients', '-F', '#{session_name}'), 'worker', screen())
            self.assertEqual(tmux('display-message', '-p', '-t', 'worker', '#{pane_id}'), worker_pane)
            self.assertEqual(tmux('display-message', '-p', '-t', pane, '#{pane_dead}'), '0')
            action(op='set', id=second['id'], title='Background worker', category='manual',
                   request='Changed while worker focused', worker=worker_id)
            wait_for(lambda text: 'Background worker' in text and 'Updated worker' not in text)
            self.assertEqual(tmux('list-clients', '-F', '#{session_name}'), 'worker')
            callback = [shutil.which('python3'), str(ROOT / 'lib/action_fzf.py'), 'jump', *args]
            token = base64.urlsafe_b64encode(json.dumps([str(origin), second['id'], worker_id]).encode()).decode()
            def reject_stale():
                tmux('switch-client', '-t', 'actions')
                result = subprocess.run([*callback, '--token', token], capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('Cannot jump:', result.stdout)
                self.assertEqual(tmux('list-clients', '-F', '#{session_name}'), 'actions')
            tmux('set-option', '-p', '-t', worker_pane, '@codex_delegate_task', 'b' * 32)
            tmux('switch-client', '-t', 'actions')
            tmux('send-keys', '-t', pane, 'Space')
            wait_for(lambda text: 'Cannot jump:' in text)
            self.assertEqual(tmux('list-clients', '-F', '#{session_name}'), 'actions')
            reject_stale()
            tmux('set-option', '-p', '-t', worker_pane, '@codex_delegate_task', worker_id)
            replacement = 'b' * 32
            (refs / (replacement + '.json')).write_text(json.dumps(dict(repo=temporary, id=replacement)))
            (ledger / (replacement + '.json')).write_text(json.dumps(dict(task, id=replacement)))
            action(op='set', id=second['id'], title='Changed association', category='manual',
                   request='Different worker', worker=replacement)
            reject_stale()
            action(op='resolve', id=second['id'], resolution='Fixture handled')
            reject_stale()
            wait_for(lambda text: 'Background worker' not in text and 'Changed association' not in text and '0/0' in text)
            # The same pane notices new records even after the list becomes empty.
            third = action(op='set', title='Reappeared', category='decision', request='Still answer in Neovim')
            wait_for(lambda text: 'Reappeared' in text)
            before = (Path(str(origin) + '.actions') / (third['id'] + '.json')).read_bytes()
            tmux('send-keys', '-t', pane, 'Space')
            wait_for(lambda text: 'Cannot jump:' in text)
            self.assertEqual((Path(str(origin) + '.actions') / (third['id'] + '.json')).read_bytes(), before)
            # Match Neovim visibility without resolving durable open records.
            def response_request(item, response):
                return dict(id=item['id'], response=response,
                            expected={key: item.get(key) for key in ('category', 'request', 'candidates', 'reply')},
                            response_revision=item.get('response_revision', 0))
            def jump_response(item, allowed):
                tmux('switch-client', '-t', 'actions')
                selected = base64.urlsafe_b64encode(json.dumps([str(origin), item['id'], worker_id]).encode()).decode()
                result = subprocess.run([*callback, '--token', selected], capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual('Cannot jump:' not in result.stdout, allowed, result.stdout)
                self.assertEqual(tmux('list-clients', '-F', '#{session_name}'), 'worker' if allowed else 'actions')
            sent = action(op='set', title='Pending decision', category='decision', request='Decide in Neovim', worker=worker_id)
            response = response_request(sent, 'これからやる')
            action(op='claim', **response)
            wait_for(lambda text: 'Pending decision' in text)
            jump_response(sent, True)
            action(op='sent', **response)
            wait_for(lambda text: 'Pending decision' not in text)
            jump_response(sent, False)
            self.assertTrue(any(item['id'] == sent['id'] and item['delivery'] == 'sent'
                                for item in action(op='list')), 'Shared API must retain the open sent action')
            deferrals = [('Japanese', 'これからやる', '動いた')]
            # Integration with the companion English Decide/API change (163dbc3).
            if os.environ.get('ACTION_FZF_ENGLISH_VERIFY') == '1':
                deferrals.insert(0, ('English', 'I will do it now', 'It worked'))
            for language, answer, result_answer in deferrals:
                title = 'Verify ' + language
                deferred = action(op='set', title=title, category='verification', request='Check in Neovim', worker=worker_id)
                response = response_request(deferred, answer)
                action(op='claim', **response)
                deferred = action(op='sent', **response)
                with self.subTest(language=language, stage='sent deferral visible'):
                    wait_for(lambda text: title in text and 'Pending decision' not in text)
                with self.subTest(language=language, stage='sent deferral jump'):
                    jump_response(deferred, True)
                response = response_request(deferred, result_answer)
                pending = action(op='claim', **response)
                self.assertEqual(pending['delivery'], 'pending')
                self.assertEqual(pending['response'], result_answer)
                wait_for(lambda text: title in text)
                completed = action(op='sent', **response)
                self.assertEqual(completed['delivery'], 'sent')
                self.assertEqual(completed['response'], result_answer)
                wait_for(lambda text: title not in text)
                jump_response(deferred, False)
            tmux('send-keys', '-t', pane, 'Escape')
            wait_for(lambda text: any(line.strip() == 'ACTIONS_EXITED' for line in text.splitlines()))
            self.assertEqual(tmux('list-panes', '-a', '-F', '#{pane_id}'), original_panes)
            self.assertEqual(tmux('display-message', '-p', '-t', pane, '#{pane_dead}'), '0')


if __name__ == '__main__':
    unittest.main()
