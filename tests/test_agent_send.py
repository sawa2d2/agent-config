"""Exercise only disposable raw input receivers on a private tmux server."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def wait_for(predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError('timed out waiting for receiver')


with tempfile.TemporaryDirectory(prefix='agent-send-') as directory:
    base = Path(directory)
    socket = base / 'socket'
    env = dict(os.environ, TMUX=f'{socket},0,0')

    def tmux(*args):
        return subprocess.run(['tmux', '-S', str(socket), *args], env=env,
                              check=True, capture_output=True, text=True).stdout.strip()

    def send(*args):
        return subprocess.run([str(ROOT / 'bin/agent-send'), *args], env=env,
                              capture_output=True, text=True)

    receiver = base / 'receiver.py'
    receiver.write_text('''import os, sys, tty
from pathlib import Path
tty.setraw(0)
os.write(1, b'\\x1b[?2004h')
with open(sys.argv[1], 'ab', buffering=0) as output:
    Path(sys.argv[1] + '.ready').touch()
    while True:
        output.write(os.read(0, 65536))
''')

    def command(name):
        return shlex.join(['python3', str(receiver), str(base / name)])

    try:
        first = tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'work', '-n',
                     'inbox', '-P', '-F', '#{pane_id}', command('first'))
        tmux('move-window', '-s', 'work:0', '-t', 'work:3')
        tmux('new-window', '-d', '-t', 'work:0', '-n', 'inbox', command('same-session'))
        tmux('set-window-option', '-t', 'work:3', 'pane-base-index', '5')
        second = tmux('split-window', '-d', '-t', first, '-P', '-F', '#{pane_id}', command('second'))
        tmux('select-pane', '-t', second)
        # Same window name and a session name prefix must not confuse exact targeting.
        tmux('new-session', '-d', '-s', 'work-extra', '-n', 'inbox', command('other'))
        for name in ('first', 'second', 'other', 'same-session'):
            wait_for(lambda: (base / (name + '.ready')).exists())
        panes = tmux('list-panes', '-t', '=work:3', '-F', '#{pane_index} #{pane_id}').splitlines()
        assert sorted((int(line.split()[0]), line.split()[1]) for line in panes)[0] == (5, first), panes
        window = tmux('display-message', '-p', '-t', first, '#{window_id}')
        tmux('set-buffer', '-b', 'keep', 'existing buffer')

        for args in ([], ['--window', 'work', 'x'], ['--window', '0', 'x'],
                     ['--window', 'work:inbox', 'x'], ['--window', 'work:3'],
                     ['--window', 'work:3', 'x', 'extra']):
            result = send(*args)
            assert result.returncode == 2, (args, result.stderr)
        for target in ('wor:3', 'missing:0', 'work:99', '@999999'):
            result = send('--window', target, 'do not deliver')
            assert result.returncode != 0, (target, result.stderr)
        assert send('--help').returncode == 0
        assert not (base / 'first').read_bytes()

        expected = b''
        messages = ['--literal ; $(touch SHOULD_NOT_EXIST) `echo x` \\ " 日本語',
                    'first\nsecond\n', '', 'x' * 20000]
        for index, message in enumerate(messages):
            target = 'work:3' if index % 2 == 0 else window
            result = send('--window', target, '--', message)
            assert result.returncode == 0, result.stderr
            # tmux emits bracket markers for nonempty buffers only.
            expected += ((b'\x1b[200~' + message.encode() + b'\x1b[201~') if message else b'') + b'\r'
            wait_for(lambda: (base / 'first').read_bytes() == expected)
            assert not (base / 'second').read_bytes(), 'sent to active pane instead of first'
            assert not (base / 'other').read_bytes(), 'sent to another session'
            assert not (base / 'same-session').read_bytes(), 'sent to another window'
            assert tmux('show-buffer', '-b', 'keep') == 'existing buffer'
            assert tmux('list-buffers', '-F', '#{buffer_name}') == 'keep'
    finally:
        subprocess.run(['tmux', '-S', str(socket), 'kill-server'], env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print('PASS: agent-send (private tmux server, literal bytes and Enter)')
