"""Exercise only disposable raw input receivers on a private tmux server."""
import os
import sys
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
from delegate_registry import branch_key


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
                     ['--window', 'work:3', 'x', 'extra'],
                     ['--window', 'work:3', '--origin', '/missing', 'x'],
                     ['--window', 'work:3', '--revise-worker', 'a' * 32, 'x']):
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
        # Scoped Planner revision through the real CLI and private tmux transport.
        origin = base / 'planner.json'
        origin.write_text(json.dumps(dict(workspace=str(base), adapter='codex', session='planner')))
        repo = base / 'repo'
        worker_id = branch_key(repo, 'feat/revision')
        ledger = repo / '.codex-tasks' / (worker_id + '.json')
        ledger.parent.mkdir(parents=True)
        subprocess.run(['git', 'init', '-qb', 'feat/revision', str(repo)], check=True)
        refs = Path(str(origin) + '.workers')
        refs.mkdir()
        (refs / (worker_id + '.json')).write_text(json.dumps(dict(id=worker_id, repo=str(repo))))
        task = dict(id=worker_id, repo=str(repo), branch='feat/revision', ocp_origin=str(origin), worktree=str(repo), pane=first,
                    tmux_server=tmux('display-message', '-p', '-t', first, '#{pid}'),
                    pane_pid=tmux('display-message', '-p', '-t', first, '#{pane_pid}'),
                    report=dict(state='completed', reported_at='old'), notifications=[])
        ledger.write_text(json.dumps(task))
        tmux('set-option', '-p', '-t', first, '@codex_delegate_task', worker_id)

        def action(ok=True, **request):
            result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'], env=env,
                input=json.dumps(dict(origin=str(origin), **request)), capture_output=True, text=True)
            assert result.returncode == (0 if ok else 1), (result.stdout, result.stderr)
            return json.loads(result.stdout)

        def merge(**extra):
            return action(op='set', title='Merge', category='merge', request='Review exact branch',
                          worker=worker_id, reply=dict(target=str(origin),
                              content='A "' + str(repo) + '"', worktree=str(repo)), **extra)

        stale = merge()
        pending, sent = merge(), merge()
        actions = Path(str(origin) + '.actions')
        for item, delivery in ((pending, 'pending'), (sent, 'sent')):
            (actions / (item['id'] + '.json')).write_text(json.dumps(dict(item, delivery=delivery)))
        other_worker = dict(task, branch='other', id='b' * 32)
        other_worker.pop('repo')
        (ledger.parent / ('b' * 32 + '.json')).write_text(json.dumps(other_worker))
        (refs / ('b' * 32 + '.json')).write_text(json.dumps(dict(id='b' * 32, repo=str(repo))))
        unrelated = action(op='set', worker='b' * 32, title='Other', category='merge', request='Other worker')
        permit = action(op='set', worker=worker_id, title='Permit', category='permission', request='Other scope',
                        reply=dict(target=str(origin), task='fixture', content='Permit fixture'))
        action(op='claim', id=permit['id'], reply=permit['reply'])
        unbound = action(op='set', title='Merge', category='merge', request='Unbound')
        before = {p.name: p.read_bytes() for p in actions.glob('*.json')}
        scoped = ['--origin', str(origin), '--repo', str(repo), '--revise-worker', task['branch']]
        result = send('--window', 'work:0', *scoped, '--', 'Accepted scoped correction')
        assert result.returncode != 0
        assert {p.name: p.read_bytes() for p in actions.glob('*.json')} == before
        wrong_origin = base / 'wrong.json'
        wrong_origin.write_text(origin.read_text())
        result = send('--window', window, '--origin', str(wrong_origin), '--repo', str(repo), '--revise-worker', task['branch'], '--', 'Wrong owner')
        assert result.returncode != 0
        assert {p.name: p.read_bytes() for p in actions.glob('*.json')} == before
        tmux('set-option', '-p', '-t', first, '@codex_delegate_task', 'wrong-worker')
        result = send('--window', window, *scoped, '--', 'Wrong pane owner')
        assert result.returncode != 0
        assert {p.name: p.read_bytes() for p in actions.glob('*.json')} == before
        tmux('set-option', '-p', '-t', first, '@codex_delegate_task', worker_id)
        # Ordinary sends to the same Worker do not change durable actions.
        assert send('--window', window, '--', 'Generic send').returncode == 0
        expected += b'\x1b[200~Generic send\x1b[201~\r'
        wait_for(lambda: (base / 'first').read_bytes() == expected)
        assert {p.name: p.read_bytes() for p in actions.glob('*.json')} == before
        # A failed load-buffer cannot have delivered input and must not reserve it.
        real_tmux = shutil.which('tmux')
        shim = base / 'shim'
        shim.mkdir()
        wrapper = shim / 'tmux'
        wrapper.write_text('#!/usr/bin/env python3\nimport os,sys\n'
            'if sys.argv[1] == "load-buffer": sys.exit(1)\n'
            'os.execv(' + repr(real_tmux) + ', ["tmux", *sys.argv[1:]])\n')
        wrapper.chmod(0o755)
        normal_path = env['PATH']
        env['PATH'] = str(shim) + os.pathsep + normal_path
        failed = send('--window', window, *scoped, '--', 'Accepted scoped correction')
        assert failed.returncode != 0
        assert {p.name: p.read_bytes() for p in actions.glob('*.json')} == before
        assert not (actions / ('.revision-' + worker_id)).exists(), 'unsent buffer failure left a sticky barrier'
        # An identity rejection at the transport boundary is also provably unsent.
        wrapper.write_text('#!/usr/bin/env python3\nimport os,sys\n'
            'if sys.argv[1] == "if-shell":\n print("identity-changed")\n sys.exit(0)\n'
            'os.execv(' + repr(real_tmux) + ', ["tmux", *sys.argv[1:]])\n')
        failed = send('--window', window, *scoped, '--', 'Accepted scoped correction')
        assert failed.returncode != 0 and 'input was not sent' in failed.stderr, failed.stderr
        assert {p.name: p.read_bytes() for p in actions.glob('*.json')} == before
        assert not (actions / ('.revision-' + worker_id)).exists()
        env['PATH'] = normal_path
        assert (base / 'first').read_bytes() == expected
        # Safe to submit now: both failures prove that no pane input was delivered.
        result = send('--window', window, *scoped, '--', 'Accepted scoped correction')
        assert result.returncode == 0, result.stderr
        expected += b'\x1b[200~Accepted scoped correction\x1b[201~\r'
        wait_for(lambda: (base / 'first').read_bytes() == expected)
        for name in ('second', 'other', 'same-session'):
            assert not (base / name).read_bytes(), 'scoped correction reached a different receiver'
        withdrawn = json.loads((actions / (stale['id'] + '.json')).read_text())
        assert withdrawn['status'] == 'resolved', withdrawn
        for item in (pending, sent, unrelated, permit, unbound):
            assert (actions / (item['id'] + '.json')).read_bytes() == before[item['id'] + '.json']
        # Pending/sent approval refreshes keep their pre-existing delivery handling.
        for item, delivery in ((pending, 'pending'), (sent, 'sent')):
            refreshed = merge(id=item['id'])
            assert refreshed['delivery'] == delivery
        action(False, op='set', id=permit['id'], worker=worker_id, title='Convert Permit',
               category='merge', request='No readiness bypass through activated non-Merge action')
        action(False, op='set', worker=worker_id, title='Premature', category='merge', request='Old report')
        task['report'] = dict(state='completed', reported_at='revised')
        notification = dict(id='c' * 32, state='completed', delivery='delivered', report=task['report'])
        task['notifications'] = [notification]
        ledger.write_text(json.dumps(task))
        action(False, op='set', worker=worker_id, title='Unreviewed', category='merge', request='Revised report')
        # Exercise the actual Managed review entry point; readiness judgment is fixture text.
        review = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--ocp', 'review'],
            cwd=repo, env=env, capture_output=True, text=True,
            input=json.dumps(dict(origin=str(origin), worker=worker_id, id=notification['id'],
                reported_at='revised', reviewer=str(origin), summary='Fixture evidence reviewed; ready for Merge')))
        assert review.returncode == 0, (review.stdout, review.stderr)
        task = json.loads(ledger.read_text())
        fresh = merge()
        assert fresh['id'] != stale['id']
        action(False, op='set', worker=worker_id, title='Duplicate', category='merge', request='Same revision')
        assert action(op='set', id=fresh['id'], worker=worker_id, title='Merge', category='merge',
                      request='Updated exact request')['id'] == fresh['id']

        action(False, op='set', id=stale['id'], worker=worker_id, title='Reopen stale',
               category='merge', request='Must remain withdrawn')
        # An ambiguous failure can occur after bytes/Enter reached the receiver.
        # Do not replay it: confirm the outcome through the existing report/review.
        before_failure = {p.name: p.read_bytes() for p in actions.glob('*.json')}
        revision = actions / ('.revision-' + worker_id)
        previous_revision = revision.read_bytes()
        wrapper.write_text('#!/usr/bin/env python3\nimport os,sys,subprocess\n'
            'if sys.argv[1] == "if-shell":\n'
            ' subprocess.run([' + repr(real_tmux) + ', *sys.argv[1:]], check=True)\n'
            ' sys.exit(1)\n'
            'os.execv(' + repr(real_tmux) + ', ["tmux", *sys.argv[1:]])\n')
        env['PATH'] = str(shim) + os.pathsep + normal_path
        result = send('--window', window, *scoped, '--', 'Second accepted correction')
        assert result.returncode != 0 and 'outcome uncertain' in result.stderr, result.stderr
        expected += b'\x1b[200~Second accepted correction\x1b[201~\r'
        wait_for(lambda: (base / 'first').read_bytes() == expected)
        assert {p.name: p.read_bytes() for p in actions.glob('*.json')} == before_failure
        assert revision.read_bytes() == previous_revision, 'failed send replaced the last successful revision'
        env['PATH'] = normal_path
        task['report'] = dict(state='completed', reported_at='confirmed-outcome')
        notification = dict(id='d' * 32, state='completed', delivery='delivered', report=task['report'])
        task['notifications'].append(notification)
        ledger.write_text(json.dumps(task))
        review = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--ocp', 'review'],
            cwd=repo, env=env, capture_output=True, text=True,
            input=json.dumps(dict(origin=str(origin), worker=worker_id, id=notification['id'],
                reported_at='confirmed-outcome', reviewer=str(origin),
                summary='Fixture confirms ambiguous correction completed; reviewed current readiness')))
        assert review.returncode == 0, (review.stdout, review.stderr)
        assert merge(id=fresh['id'])['id'] == fresh['id'], 'reviewed outcome cannot refresh Merge'
        assert (base / 'first').read_bytes() == expected, 'uncertain delivery was replayed'
        # This is a different request after the confirmed outcome, never a retry.
        result = send('--window', window, *scoped, '--', 'New independently accepted correction')
        assert result.returncode == 0, result.stderr
        expected += b'\x1b[200~New independently accepted correction\x1b[201~\r'
        wait_for(lambda: (base / 'first').read_bytes() == expected)
        assert json.loads((actions / (fresh['id'] + '.json')).read_text())['status'] == 'resolved'

    finally:
        subprocess.run(['tmux', '-S', str(socket), 'kill-server'], env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print('PASS: agent-send (private tmux, literal bytes, scoped Merge withdrawal and re-review)')
