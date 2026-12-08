"""Actual prefix+a / x through an attached PTY on a fixture-only tmux server."""
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import shlex
import shutil
import struct
import subprocess
import tempfile
import termios
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('tmux'), 'tmux required')
class Popup(unittest.TestCase):
    def test_binding_menu_cancel_result_and_approval_guard(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            origins = base / 'origins'
            origins.mkdir()
            origin = origins / 'fixture.json'
            origin.write_text(json.dumps(dict(workspace=temporary, adapter='codex', session='fixture')))
            env = dict(os.environ, AGENT_CONFIG_OCP_ORIGINS=str(origins), TERM='xterm-256color')
            env.pop('TMUX', None)
            def action(**request):
                return json.loads(subprocess.check_output([str(ROOT / 'bin/agent-task'), 'action'],
                    input=json.dumps(dict(origin=str(origin), **request)), text=True, env=env))
            item = action(op='set', category='manual', title='A fixture cleanup', request='Fixture result only')
            approval = action(op='set', category='permission', title='Z outstanding approval', request='Must remain open')
            folder = Path(str(origin) + '.actions')
            record = folder / (item['id'] + '.json')
            approval_path = folder / (approval['id'] + '.json')
            before, approval_before = record.read_bytes(), approval_path.read_bytes()
            socket = str(base / 'socket')
            def tmux(*args):
                return subprocess.check_output(['tmux', '-S', socket, *args], env=env, text=True).strip()
            tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'fixture', '-x', '140', '-y', '35')
            self.addCleanup(subprocess.run, ['tmux', '-S', socket, 'kill-server'], capture_output=True)
            launch = shlex.join([str(ROOT / 'bin/agent-task'), 'action-popup', '--workspace', temporary])
            tmux('bind-key', 'a', 'run-shell', launch)
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 35, 140, 0, 0))
            client = subprocess.Popen(['tmux', '-S', socket, 'attach-session', '-t', 'fixture'],
                stdin=slave, stdout=slave, stderr=slave, env=env)
            os.close(slave)
            self.addCleanup(os.close, master)
            self.addCleanup(client.wait, 5)
            self.addCleanup(client.terminate)
            def expect(text):
                output = b''
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    if select.select([master], [], [], .1)[0]:
                        output += os.read(master, 65536)
                        if text.encode() in output:
                            return
                self.fail(f'PTY missing {text!r}: {output[-3000:]!r}')
            def send(keys):
                os.write(master, keys)
            expect('fixture')
            send(b'\x02a')
            expect('Action Required cleanup')
            # Record order follows ID; select by moving down if needed.
            if approval['id'] < item['id']:
                send(b'j')
            send(b'x')
            expect('Free-form result')
            send(b'\r')  # Default Cancel.
            expect('Action Required cleanup')
            self.assertEqual(record.read_bytes(), before)
            send(b'x')
            expect('Free-form result')
            send(b'kk\r')  # Cancel -> Free-form -> Report done.
            expect('Recorded for exact owner review')
            saved = json.loads(record.read_text())
            self.assertEqual(saved['status'], 'resolved')
            self.assertEqual(saved['cleanup']['choice'], 'done')
            self.assertNotIn('delivery', saved)
            send(b'x')
            expect('Free-form result')
            send(b'kk\r')
            expect('Outstanding approval or delivery requires owner review')
            self.assertEqual(approval_path.read_bytes(), approval_before)
            send(b'q')


if __name__ == '__main__':
    unittest.main()
