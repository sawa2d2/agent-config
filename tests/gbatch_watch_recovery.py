"""Real local gbatch-watch conflict and exact Planner continuation checks."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import sqlite3
import subprocess
import time
import unittest
import sys

from test_agent_task import Tasks, ROOT
sys.path.insert(0, str(ROOT / "lib"))
from delegate_registry import branch_key


class Recovery(unittest.TestCase):
    setUp = Tasks.setUp
    script = Tasks.script

    def git(self, *args, cwd=None):
        return subprocess.check_output(['git', *args], cwd=cwd or self.repo, env=self.env,
                                       text=True, stderr=subprocess.PIPE).strip()

    def fixture(self):
        self.git('symbolic-ref', 'HEAD', 'refs/heads/main')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        (self.repo/'file').write_text('base\n')
        self.git('add', 'file')
        self.git('commit', '-qm', 'base')
        self.batch = self.base/'batch with spaces'
        self.git('worktree', 'add', '-qb', 'batch/test', str(self.batch))
        self.git('switch', '-qc', 'change')
        (self.repo/'file').write_text('source\n')
        self.git('commit', '-qam', 'source')
        self.git('switch', '-qc', 'later', 'main')
        (self.repo/'later').write_text('later\n')
        self.git('add', 'later')
        self.git('commit', '-qm', 'later')
        (self.batch/'file').write_text('batch\n')
        self.git('commit', '-qam', 'batch', cwd=self.batch)
        (self.batch/'.gbatch-branches.txt').write_text('change\nlater\n')
        with (self.repo/'.git/info/exclude').open('a') as stream:
            stream.write('\n.gbatch-branches.txt\n')
        self.source_heads = [self.git('rev-parse', b) for b in ('main', 'change', 'later')]

    def cli(self, action, **data):
        return json.loads(subprocess.check_output([ROOT/'bin/codex-delegate', '--ocp', action],
                          input=json.dumps(data), text=True, cwd=self.repo, env=self.env))

    def owners(self):
        owners = []
        for session in ('owner', 'neighbor'):
            path = self.base/(session + '.json')
            path.write_text(json.dumps(dict(adapter='codex', session=session, workspace=str(self.workspace))))
            owners.append(str(path))
        return owners

    def test_new_disposable_list(self):
        self.fixture()
        owner, _ = self.owners()
        # A stale legacy record must not override the new worktree-local record.
        (self.batch/'.seen-branches.txt').write_text('change\nmain\nlater\n')
        (self.batch/'.gbatch-branches.txt').write_text('missing\n')
        with (self.repo/'.git/info/exclude').open('a') as stream:
            stream.write('.seen-branches.txt\n')
        result = subprocess.run([ROOT/'bin/codex-delegate', '--ocp', 'gbatch-watch'], cwd=self.repo,
                                env=self.env, input=json.dumps(dict(origin=owner, worktree=str(self.batch))),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)['branches'], ['main', 'change', 'later'])
        item, = self.cli('continue', origin=owner)['items']
        self.assertEqual(item['failed_branch'], 'change')

    def test_fixed_watch(self):
        self.fixture()
        owner, other = self.owners()
        remote = self.base/'remote.git'
        self.git('init', '--bare', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        record = self.repo/'.seen-branches.txt'
        record.write_text('later\n')
        (self.batch/'.seen-branches.txt').write_text('missing\n')
        command = [ROOT/'bin/codex-delegate', '--ocp', 'seen-watch']
        request = json.dumps(dict(origin=owner, worktree=str(self.batch)))
        with subprocess.Popen(command, cwd=self.batch, env=self.env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              start_new_session=True) as watcher:
            try:
                watcher.stdin.write(request)
                watcher.stdin.close()
                line = watcher.stdout.readline()
                if not line:
                    self.fail(watcher.stderr.read())
                registration = json.loads(line)
                self.assertEqual(registration['worktree'], str(self.repo))
                for _ in range(100):
                    if subprocess.run(['git', 'show-ref', '--verify', '--quiet', 'refs/heads/seen'],
                                      cwd=remote).returncode == 0:
                        break
                    if watcher.poll() is not None:
                        self.fail(Path(registration['log']).read_text())
                    time.sleep(.05)
                self.assertEqual(self.git('rev-parse', 'seen^{tree}', cwd=remote), self.git('rev-parse', 'later^{tree}'))
                previous = self.git('rev-parse', 'seen')
                duplicate = subprocess.run(command, cwd=self.repo, env=self.env,
                    input=json.dumps(dict(origin=other, worktree=str(self.repo))), capture_output=True, text=True)
                self.assertNotEqual(duplicate.returncode, 0)
                self.assertIn('git-seen.lock', duplicate.stderr)
                self.assertFalse(duplicate.stdout)
                self.assertEqual(self.cli('continue', origin=owner)['items'], [])
                record.write_text('change\nbatch/test\n')
                self.assertEqual(watcher.wait(timeout=15), 1)
                self.assertEqual(self.git('rev-parse', 'seen'), previous)
                self.assertEqual(self.git('rev-parse', 'seen', cwd=remote), previous)
                self.assertEqual(self.cli('continue', origin=other)['items'], [])
                item, = self.cli('continue', origin=owner)['items']
                self.assertEqual(item['failed_branch'], 'batch/test')
                self.assertEqual(item['worktree'], str(self.repo))
                claim = dict(origin=owner, revisions=[item['revision']], token='fixed')
                self.assertTrue(self.cli('continue-claim', **claim))
                self.assertTrue(self.cli('continue-start', **claim))
                self.assertTrue(self.cli('continue-release', completed=True, **claim))
                self.assertEqual(self.cli('continue', origin=owner)['items'], [])
            finally:
                if watcher.poll() is None:
                    os.killpg(watcher.pid, signal.SIGTERM)

    def adapter(self):
        for agent in ('bob', 'codex-acp', 'claude-agent-acp'):
            self.script(agent, r"""
import time
from pathlib import Path
base = Path(os.environ['TASK_BASE'])
if sys.argv[1:] and sys.argv[1] == 'run':
    with open(os.environ['TASK_LOG'], 'a') as log:
        print(json.dumps([os.getcwd(), 'bob', sys.argv[1:]]), file=log)
    print(next(line for line in sys.argv[-1].splitlines() if line.startswith('AUTHORIZE ')))
    sys.exit()
assert 'TMUX' not in os.environ and 'AGENT_CONFIG_OCP_ORIGINS' not in os.environ
model = ''
conflicts = set()
for line in sys.stdin:
    request = json.loads(line)
    method, params = request['method'], request['params']
    result = {}
    if method == 'initialize':
        result = dict(protocolVersion=1)
    elif method == 'session/new':
        assert params['cwd'] == os.getcwd()
        result = dict(sessionId='fresh', configOptions=[dict(id='model')])
        with (base/'sessions.log').open('a') as log:
            print(os.getcwd(), file=log)
    elif method == 'session/set_config_option':
        model = params['value']
    elif method == 'session/prompt':
        assert params['sessionId'] == 'fresh'
        prompt = params['prompt'][0]['text']
        with open(os.environ['TASK_LOG'], 'a') as log:
            print(json.dumps([os.getcwd(), os.path.basename(sys.argv[0]), [model, prompt]]), file=log)
        if os.environ.get('CHANGE_LIST'):
            Path(os.environ['CHANGE_LIST']).write_text('change\nlater\n')
        if os.environ.get('CHANGE_OWNER'):
            path = Path(os.environ['CHANGE_OWNER'])
            path.write_text(json.dumps(dict(json.loads(path.read_text()), pane='%99')))
        if os.environ.get('OPEN_PERMIT'):
            Path(os.environ['OPEN_PERMIT']).write_text(json.dumps(dict(
                origin=os.environ['OWNER'], worker=os.environ['BATCH_WORKER'], status='open', category='permission')))
        while (base/'hold').exists():
            time.sleep(.02)
        decision = dict(assessment='Missing API contract',
                        clarify=dict(worker=os.environ['BATCH_WORKER'], question='Which API should seen expose?'))
        if (base/'decision').exists():
            decision = json.loads((base/'decision').read_text())
        for line in prompt.splitlines():
            if line.startswith('Excluded branch: '):
                conflicts.add(line.split(': ',1)[1])
            if line.startswith('Removed conflict: '):
                conflicts.remove(line.split(': ',1)[1])
        answer = dict.fromkeys(conflicts, decision)
        for chunk in ['{', json.dumps(answer)[1:] + os.environ.get('EXTRA','')]:
            update = dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text=chunk))
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(sessionId='fresh', update=update))))
        result = dict(stopReason='end_turn')
    else:
        raise AssertionError(method)
    print(json.dumps(dict(jsonrpc='2.0', id=request['id'], result=result)), flush=True)
""")

    def foreground(self, *, detached=False, commit=False):
        self.fixture()
        self.git('switch', 'main')
        self.seen = self.base/'seen with spaces'
        self.git('worktree', 'add', '-qb', 'seen', str(self.seen))
        self.record = self.repo/'.seen-branches.txt'
        self.log = Path(self.env['TASK_LOG'])
        self.log.touch()
        self.output = self.base/'watch.log'
        for key in ('AGENT_CONFIG_OCP_ORIGINS', 'AGENT_CONFIG_DELEGATE_WORKSPACE', 'TMUX',
                    'AGENT_CONFIG_ACP_PLANNER_MODEL'):
            self.env.pop(key, None)
        self.adapter()
        for agent in ('codex', 'claude'):
            self.script(agent, """
with open(os.environ['TASK_LOG'], 'a') as log:
    print(json.dumps([os.getcwd(), os.path.basename(sys.argv[0]), sys.argv[1:]]), file=log)
print(next(line for line in sys.argv[-1].splitlines() if line.startswith('AUTHORIZE ')))
""")
        self.script('sleep', "import time; print('poll', flush=True); time.sleep(.1)")

        socket = self.base/'socket'
        self.env['TMUX'] = f'{socket},0,0'
        self.env['REAL_TMUX'] = shutil.which('tmux')
        self.script('tmux', '''
import subprocess
if sys.argv[1] == 'display-message' and '@codex_delegate_task' in sys.argv[-1]:
    with open(os.path.join(os.environ['TASK_BASE'], 'checks'), 'a') as checks:
        print('check', file=checks)
if os.environ.get('FAIL_BUFFER') and sys.argv[1] == 'load-buffer':
    marker = os.path.join(os.environ['TASK_BASE'], 'failed')
    if not os.path.exists(marker):
        open(marker, 'x').close()
        sys.exit(1)
if os.environ.get('LOSE_REPLY') and sys.argv[1] == 'if-shell':
    subprocess.run([os.environ['REAL_TMUX'], *sys.argv[1:]], check=True)
    sys.exit(1)
os.execv(os.environ['REAL_TMUX'], sys.argv)
''')

        def tmux(*args):
            return subprocess.check_output([shutil.which('tmux'), '-S', str(socket), *args],
                                           env=self.env, text=True).strip()
        self.tmux = tmux
        self.received = self.base/'received'
        receiver = 'cat'
        if detached:
            receiver = self.base/'receiver/codex'
            receiver.parent.mkdir()
            if commit:
                self.script('receiver/codex', r"""
import subprocess
message = b''
while True:
    char = os.read(0, 1)
    os.write(1, char)
    message += char
    if char == b'\r':
        assert b'local commit only' in message and b'no push' in message
        assert open('file').read() == 'remaining\n'
        subprocess.run(['git', 'commit', '-qm', 'Reviewed remaining work', '--', 'file'], check=True)
        message = b''
""")
            else:
                receiver.symlink_to(shutil.which('cat'))
        command = 'cd ' + shlex.quote(str(self.batch)) + ' && stty raw -echo && exec ' + shlex.quote(str(receiver)) + ' > ' + shlex.quote(str(self.received))
        pane = tmux('-f', '/dev/null', 'new-session', '-dP', '-F', '#{pane_id}', command)
        self.addCleanup(tmux, 'kill-server')
        worker = branch_key(self.repo, 'batch/test')
        self.env['BATCH_WORKER'] = worker
        tmux('set-option', '-p', '-t', pane, '@codex_delegate_task', worker)
        server, pid, window = tmux('display-message', '-p', '-t', pane, '#{pid} #{pane_pid} #{window_id}').split()
        self.origin, _ = self.owners()
        refs = Path(self.origin + '.workers')
        refs.mkdir()
        (refs/(worker+'.json')).write_text(json.dumps(dict(id=worker, repo=str(self.repo))))
        self.ledger = self.repo/'.codex-tasks'/(worker+'.json')
        self.ledger.parent.mkdir()
        self.worker = dict(id=worker, ocp_origin=self.origin, branch='batch/test', worktree=str(self.batch),
                           pane=pane, window=window, tmux_server=server, pane_pid=pid,
                           report=dict(state='completed', reported_at='old'))
        self.ledger.write_text(json.dumps(self.worker))
        self.revision = Path(self.origin + '.actions')/('.revision-' + worker)
        self.revision.parent.mkdir()
        self.revision.write_text(json.dumps(dict(delivery='sent', reported_at='older', stale=[])))
        self.env['PATH'] = str(self.base) + os.pathsep + str(ROOT/'bin') + os.pathsep + os.environ['PATH']

        if not detached:
            self.worker_turn()('task_complete')

    def wait_for_rechecks(self):
        checks = self.base/'checks'
        count = checks.read_text().count('check')
        self.wait_for(lambda: checks.read_text().count('check') >= count + 4, timeout=12)

    def report(self, index):
        self.worker['report']['reported_at'] = str(index)
        self.ledger.write_text(json.dumps(self.worker))

    def worker_turn(self):
        thread = '11111111-2222-3333-4444-555555555555'
        history = self.base/'sessions/2026/01/01'/f'rollout-test-{thread}.jsonl'
        history.parent.mkdir(parents=True)
        history.write_text(json.dumps(dict(type='session_meta', payload=dict(id=thread, cwd=str(self.batch)))) + '\n')
        def event(kind):
            with history.open('a') as stream:
                print(json.dumps(dict(type='event_msg', payload=dict(type=kind, turn_id='one'))), file=stream)
        self.worker['codex_session'] = dict(home=str(self.base), id=thread)
        self.report('current')
        return event

    def test_uncommitted(self):
        self.foreground(detached=True, commit=True)
        remote = self.base/'remote.git'
        self.git('init', '--bare', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        self.record.write_text('batch/test\n')
        tip = self.git('rev-parse', 'batch/test')
        event = self.worker_turn()
        event('task_started')
        self.start_watch(self.repo)
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'seen is current' in self.output.read_text())
        self.assertNotIn('uncommitted', self.output.read_text())
        (self.batch/'file').write_text('staged\n')
        self.git('add', 'file', cwd=self.batch)
        (self.batch/'file').write_text('remaining\n')
        extra = self.batch/'other work'
        extra.write_text('unrelated')
        self.wait_for(lambda: 'batch/test: uncommitted staged, unstaged, untracked changes are absent from seen'
                      in self.output.read_text())
        self.wait_for(lambda: 'busy' in self.output.read_text())
        self.assertEqual(self.log.read_text(), '')
        self.assertEqual(self.received.read_bytes(), b'')
        event('task_complete')
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.wait_for(lambda: self.git('show', 'seen:file', cwd=remote) == 'remaining')
        self.assertEqual(self.git('rev-parse', 'batch/test^'), tip)
        self.assertEqual(self.git('branch', '--list', cwd=remote).strip(), 'seen')
        self.assertEqual(self.git('status', '--porcelain', cwd=self.batch), '?? "other work"')
        self.assertEqual(self.received.read_bytes().count(b'Seen uncommitted request'), 1)

    def test_uncommitted_restart(self):
        self.foreground(detached=True)
        self.record.write_text('batch/test\n')
        (self.batch/'new').write_text('untracked')
        self.worker_turn()('task_complete')
        item = self.revision.parent/('c'*32+'.json')
        item.write_text(json.dumps(dict(origin=self.origin, worker=self.worker['id'], status='open', category='manual')))
        self.start_watch(self.repo)
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'human action' in self.output.read_text())
        self.assertEqual(self.log.read_text(), '')
        self.assertEqual(self.received.read_bytes(), b'')
        item.unlink()
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.stop_watch()
        self.report('revised')
        self.start_watch(self.repo)
        self.wait_for(lambda: self.output.read_text().count('poll') >= 5)
        self.assertEqual(self.received.read_bytes().count(b'Seen uncommitted request'), 1)
        (self.batch/'new').write_text('different')
        self.wait_for(lambda: self.received.read_bytes().count(b'Seen uncommitted request') == 2)

    def uncommitted_merge(self):
        self.foreground(detached=True)
        self.record.write_text('batch/test\n')
        (self.batch/'new').write_text('untracked')
        self.worker_turn()('task_complete')
        item = dict(id='c'*32, origin=self.origin, worker=self.worker['id'], status='open', category='merge',
                    reply=dict(target=self.origin, worktree=str(self.batch), content=f'A "{self.batch}"'))
        path = self.revision.parent/(item['id']+'.json')
        path.write_text(json.dumps(item))
        self.addCleanup(self.stop_watch)
        return path, item

    def test_uncommitted_merge(self):
        path, item = self.uncommitted_merge()
        self.start_watch(self.repo)
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 4)
        message = self.received.read_bytes()
        self.assertEqual(message.count(b'Seen uncommitted request'), 1)
        self.assertIn(b'local commit only, no push', message)
        self.assertEqual(json.loads(self.revision.read_text())['stale'], [item['id']])
        self.assertEqual(json.loads(path.read_text())['status'], 'resolved')

    def test_uncommitted_submitted_merge(self):
        path, item = self.uncommitted_merge()
        revision = self.revision.read_bytes()
        for delivery in ('pending', 'sent'):
            with self.subTest(delivery=delivery):
                original = json.dumps(dict(item, delivery=delivery))
                path.write_text(original)
                self.start_watch(self.repo)
                self.wait_for(lambda: self.output.read_text().count('poll\n') >= 2)
                self.stop_watch()
                self.assertEqual(self.log.read_text(), '')
                self.assertEqual(self.received.read_bytes(), b'')
                self.assertEqual(path.read_text(), original)
                self.assertEqual(self.revision.read_bytes(), revision)

    def test_uncommitted_uncertain_merge(self):
        path, item = self.uncommitted_merge()
        self.env['LOSE_REPLY'] = '1'
        self.start_watch(self.repo)
        self.wait_for(lambda: 'delivery uncertain' in self.output.read_text())
        self.assertEqual(self.received.read_bytes().count(b'Seen uncommitted request'), 1)
        self.assertEqual(json.loads(path.read_text()), item)

    def test_uncommitted_marked_branch(self):
        self.foreground()
        self.record.write_text('change\n:batch/test\n')
        (self.batch/'file').write_text('not committed')
        (self.repo/'unlisted').touch()
        self.worker['report']['state'] = 'needs-input'
        self.report('waiting')
        self.start_watch(self.repo)
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'batch/test: uncommitted unstaged changes are absent from seen' in self.output.read_text())
        self.wait_for(lambda: 'needs input' in self.output.read_text())
        self.assertNotIn('main: uncommitted', self.output.read_text())
        self.assertEqual(self.record.read_text(), 'change\n:batch/test\n')
        self.assertEqual(self.received.read_bytes(), b'')

    def interrupted_send(self, received):
        self.foreground(detached=True)
        self.record.write_text('change\n:batch/test\n')
        self.worker_turn()('task_complete')
        history, = (self.base/'sessions').rglob('*.jsonl')
        pid = self.worker['pane_pid']
        started = subprocess.check_output(['ps', '-p', pid, '-o', 'lstart='], text=True).strip()
        route = dict(self.worker, repo=str(self.repo), process=dict(pid=int(pid), started=started))
        self.worker['execution'] = dict(owner='worker', route=route)
        self.report('current')
        path = self.revision.parent/('.continuations-' + self.worker['id'])
        flight = dict(state='sending', token='d'*32, expires=0, path=str(history),
                      offset=history.stat().st_size, turn='one', handoff='before', next_handoff='after')
        path.write_text(json.dumps(flight))
        with history.open('a') as stream:
            for i in range(5):
                message = 'Worker continuation ' + flight['token'] + ': Continue' if received and not i else 'Other input'
                for record in [dict(type='event_msg', payload=dict(type='task_started', turn_id=str(i))),
                               dict(type='response_item', payload=dict(role='user', content=[dict(type='input_text', text=message)])),
                               dict(type='event_msg', payload=dict(type='task_complete', turn_id=str(i)))]:
                    print(json.dumps(record), file=stream)
        self.start_watch()
        self.addCleanup(self.stop_watch)
        return path, flight

    def check_recovered_conflict(self):
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 5)
        self.assertEqual(self.received.read_bytes().count(b'Seen conflict request'), 1)
        self.assertNotIn(b'Worker continuation', self.received.read_bytes())
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertEqual(self.record.read_text(), 'change\n:batch/test\n')

    def test_interrupted_absent(self):
        path, flight = self.interrupted_send(False)
        self.wait_for(lambda: 'Continuation delivery' in self.output.read_text())
        self.assertEqual(json.loads(path.read_text()), flight)
        thread = self.worker['codex_session']['id']
        with sqlite3.connect(self.base/'queue_1.sqlite') as db:
            db.execute('CREATE TABLE queued_items(thread_id TEXT, payload_json TEXT)')
            db.executemany('INSERT INTO queued_items VALUES (?,?)', [(key, json.dumps(flight['token'])) for key in (thread, 'other')])
        self.wait_for_rechecks()
        self.assertEqual(json.loads(path.read_text()), flight)
        self.assertFalse(self.received.read_bytes())
        with db:
            db.execute('DELETE FROM queued_items WHERE thread_id=?', (thread,))
        self.check_recovered_conflict()
        self.assertEqual(json.loads(path.read_text()), dict(state='idle', handoff='before'))

    def test_interrupted_received(self):
        path, flight = self.interrupted_send(True)
        self.check_recovered_conflict()
        self.assertEqual(json.loads(path.read_text()), dict(state='idle', previous=flight['token'], handoff='after'))

    def test_joint_conflict_planner(self):
        self.foreground()
        remote = self.base/'remote.git'
        self.git('init', '--bare', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        self.worker['prompt'] = 'Keep panel controls'
        self.worker['report'].update(state='needs-input', summary='Waiting on manual panel')
        self.report('initial')
        source = self.base/'source'
        self.git('worktree', 'add', '-q', str(source), 'change')
        symbol = branch_key(self.repo, 'change')
        (Path(self.origin + '.workers')/(symbol+'.json')).write_text(json.dumps(dict(id=symbol, repo=str(self.repo))))
        (self.ledger.parent/(symbol+'.json')).write_text(json.dumps(dict(
            id=symbol, ocp_origin=self.origin, branch='change', worktree=str(source), window='@2',
            prompt='Keep symbol lookup', report=dict(state='needs-input', summary='Waiting for test permission'))))
        permit = self.revision.parent/'permit.json'
        permit.write_text(json.dumps(dict(origin=self.origin, worker=symbol, status='open',
                                          category='permission', request='Unrelated test')))
        for tree, name in ((source, 'symbol'), (self.batch, 'panel')):
            (tree/'panel.rs').write_text('fn '+name+'() {}\n')
            (tree/name).write_text(name)
            (tree/'docs.md').write_text(name+' controls\n')
            self.git('add', 'panel.rs', 'docs.md', name, cwd=tree)
            self.git('commit', '-qm', name, cwd=tree)
        self.record.write_text(':batch/test\nchange\nlater\n')
        initial = self.git('show-ref', '--heads')
        (self.base/'hold').touch()
        (self.base/'decision').write_text(json.dumps(dict(assessment='Preserved panel and symbol',
            replacements={'file':['source and batch\n'], 'docs.md':['panel and symbol controls\n'],
                          'panel.rs':['fn panel() {}\nfn symbol() {}\n']})))
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'Keep panel controls' in self.log.read_text())
        self.assertIn('Conflicting branch: change', self.log.read_text())
        self.assertIn('Waiting on manual panel', self.log.read_text())
        self.assertIn('Waiting for test permission', self.log.read_text())
        self.wait_for(lambda: 'seen is current' in self.output.read_text())
        later = self.base/'clean'
        self.git('worktree', 'add', '-q', str(later), 'later')
        (later/'later').write_text('published during planning')
        self.git('commit', '-qam', 'update', cwd=later)
        self.wait_for(lambda: self.git('show', 'seen:later', cwd=remote) == 'published during planning', timeout=10)
        self.report('new evidence')
        (self.base/'hold').unlink()
        self.wait_for(lambda: 'new evidence' in self.log.read_text(), timeout=10)
        self.wait_for(lambda: self.record.read_text() == 'batch/test\nchange\nlater\n', timeout=15)
        self.wait_for(lambda: self.git('rev-parse', 'seen', cwd=remote) == self.git('rev-parse', 'seen'))
        self.assertEqual(self.output.read_text().count('Stored seen resolution'), 1)
        prompts = [json.loads(line)[2][-1] for line in self.log.read_text().splitlines()]
        self.assertIn('panel.rs', prompts[0])
        self.assertGreater(len(prompts), 1)
        for update in prompts[1:]:
            self.assertNotIn('panel.rs', update)
            self.assertNotIn('Waiting for test permission', update)
            self.assertNotIn('Keep panel controls', update)
        self.assertEqual(len((self.base/'sessions.log').read_text().splitlines()), 1)
        self.wait_for(lambda: not Path((self.base/'sessions.log').read_text().strip()).exists())
        self.stop_watch()
        for path, value in [('file', 'source and batch'), ('panel.rs','fn panel() {}\nfn symbol() {}'),
                            ('docs.md', 'panel and symbol controls'), ('symbol','symbol'),
                            ('panel','panel'), ('later','published during planning')]:
            self.assertEqual(self.git('show', 'seen:'+path, cwd=remote), value)
        for branch in ('main','batch/test','change'):
            self.assertIn(self.git('rev-parse', branch)+' refs/heads/'+branch, initial)
        for tree in (source, self.batch, later, self.seen):
            self.assertEqual(self.git('status','--porcelain', cwd=tree), '')
        self.assertEqual(self.git('branch', '--list', cwd=remote).strip(), 'seen')
        self.assertEqual(self.received.read_bytes(), b'')
        self.assertEqual(json.loads(permit.read_text())['status'], 'open')
        tip = self.git('rev-parse','seen')
        self.env['GIT_COMMITTER_DATE'] = '2001-01-01T00:00:00Z'
        self.git('seen','rebuild')
        self.assertEqual(self.git('rev-parse','seen'), tip)
        self.git('commit','--allow-empty','-qm','changed input',cwd=source)
        with self.assertRaises(subprocess.CalledProcessError):
            self.git('seen','rebuild')

    def test_resolve_without_workers(self):
        self.foreground()
        self.ledger.unlink()
        remote = self.base/'remote.git'
        self.git('init', '--bare', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        self.record.write_text('change\nbatch/test\nlater\n')
        (self.base/'decision').write_text(json.dumps(dict(assessment='Keep both lines',
                                                           replacements={'file':['source\nbatch\n']})))
        (self.base/'hold').touch()
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'Seen conflict:' in self.log.read_text())
        self.wait_for(lambda: 'seen is current' in self.output.read_text())
        self.assertEqual(self.record.read_text(), 'change\n:batch/test\nlater\n')
        self.assertEqual(self.git('show', 'seen:file', cwd=remote), 'source')
        (self.base/'hold').unlink()
        self.wait_for(lambda: self.git('show', 'seen:file', cwd=remote) == 'source\nbatch', timeout=15)
        self.assertEqual(self.record.read_text(), 'change\nbatch/test\nlater\n')
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertEqual(self.received.read_bytes(), b'')

    def test_remove_last_marker_during_review(self):
        self.foreground()
        self.record.write_text('change\n:batch/test\n')
        (self.base/'hold').touch()
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'Seen conflict:' in self.log.read_text())
        workspace = Path((self.base/'sessions.log').read_text().strip())
        self.assertTrue(workspace.exists())
        self.record.write_text('change\n')
        self.wait_for(lambda: not workspace.parent.exists())
        self.assertIsNone(self.watcher.poll())
        self.assertEqual(self.received.read_bytes(), b'')
        self.assertEqual(self.git('for-each-ref', 'refs/git-seen/resolutions'), '')

    def test_session_deltas(self):
        self.foreground()
        spec = self.base/'spec.json'
        spec.write_text(json.dumps(dict(goal='Agreed controls')))
        self.worker.update(prompt='Panel task', spec=str(spec))
        self.report('initial')

        def prompts():
            return [json.loads(line)[2][-1] for line in self.log.read_text().splitlines()]

        self.record.write_text('change\n:batch/test\n')
        (self.base/'decision').write_text(json.dumps(dict(assessment='API unknown', blocked='Need API spec')))
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'blocked (Need API spec)' in self.output.read_text())
        self.git('branch', 'other', 'batch/test')
        for index, entries in enumerate(('change\n:batch/test\n:other\n', 'change\n:batch/test\n'), 2):
            self.record.write_text(entries)
            self.wait_for(lambda: self.output.read_text().count('blocked (Need API spec)') == index + 1)
        initial, added, removed = prompts()
        self.assertIn('Excluded branch: other', added)
        self.assertIn('Removed conflict: other', removed)
        for prompt in (added, removed):
            self.assertNotIn('Agreed controls', prompt)
            self.assertNotIn('Panel task', prompt)
            self.assertNotIn('initial', prompt)
            self.assertNotIn('<<<<<<<', prompt)
            self.assertNotIn('diff --git', prompt)
        self.report('revised')
        self.wait_for(lambda: self.output.read_text().count('blocked (Need API spec)') == 5)
        report = prompts()[-1]
        self.assertEqual(json.loads(report.split('\n', 1)[1]),
                         dict(branch='batch/test', report=self.worker['report']))
        (self.batch/'extra').write_text('extra\n')
        self.git('add', 'extra', cwd=self.batch)
        self.git('commit', '-qm', 'sha', cwd=self.batch)
        self.wait_for(lambda: self.git('rev-parse','batch/test') in self.log.read_text())
        self.wait_for(lambda: self.output.read_text().count('blocked (Need API spec)') >= 6)
        self.assertEqual(len(self.log.read_text().splitlines()), 5)
        update = prompts()[-1]
        self.assertEqual(update.count('diff --git'), 1)
        self.assertIn('+extra', update)
        for old in ('<<<<<<<', 'Agreed controls', 'Panel task', 'revised', '+source', '+batch'):
            self.assertNotIn(old, update)
        (self.batch/'file').write_text('revised content\n')
        self.git('commit', '-qam', 'edit conflict', cwd=self.batch)
        self.wait_for(lambda: len(prompts()) == 6)
        changed = prompts()[-1]
        self.assertIn('<<<<<<<', changed)
        self.assertIn('-batch\n+revised content', changed)
        self.assertNotIn('+extra', changed)
        self.assertNotIn('Agreed controls', changed)
        sessions = self.base/'sessions.log'
        self.assertEqual(len(sessions.read_text().splitlines()), 1)
        self.record.write_text('change\n')
        self.wait_for(lambda: not Path(sessions.read_text().strip()).exists())
        self.record.write_text('change\n:batch/test\n')
        self.wait_for(lambda: len(sessions.read_text().splitlines()) == 2)
        self.wait_for(lambda: len(prompts()) == 7)
        fresh = prompts()[-1]
        for full in (initial, fresh):
            for item in ('<<<<<<<', 'Agreed controls', 'Panel task', '+source', 'Preserve BOTH'):
                self.assertIn(item, full)
        self.assertIn('+revised content', fresh)
        self.assertIn('+extra', fresh)
        self.assertIn('"reported_at": "revised"', fresh)
        self.stop_watch()
        self.assertFalse(any(Path(path).exists() for path in sessions.read_text().splitlines()))

    def test_trial_conflict_at_later_source(self):
        self.foreground()
        self.record.write_text(':batch/test\nchange\n')
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.assertIn('Assigned branch: batch/test', self.received.read_text())
        self.assertIn('Conflicting branch: change', self.received.read_text())
        self.assertEqual(self.record.read_text(), ':batch/test\nchange\n')

    def test_unrelated_plan_target(self):
        self.foreground()
        (self.base/'decision').write_text(json.dumps(dict(assessment='Unknown',
            clarify=dict(worker='b'*32, question='Which API?'))))
        self.check_no_send('not authorized')

    def test_paused_conflict_plan(self):
        self.foreground()
        self.record.write_text('change\n:batch/test\n')
        pause = self.revision.parent/('.continuations-' + self.worker['id'])
        pause.write_text(json.dumps(dict(state='idle', paused=True)))
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'Explicitly paused' in self.output.read_text())
        self.assertEqual(self.received.read_bytes(), b'')
        pause.write_text(json.dumps(dict(state='idle', paused=False)))
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertEqual(self.received.read_text().count('Seen conflict request'), 1)

    def test_inexact_decision(self):
        self.foreground()
        self.env['EXTRA'] = ' but wait'
        self.check_no_send('not authorized')

    def test_existing_marker_requests_clarification(self):
        self.foreground()
        self.record.write_text('change\n\n \t\n \t:batch/test\n')
        self.check_seen_delivery(['main', 'change', 'batch/test'])
        self.assertEqual(self.record.read_text(), 'change\n\n \t\n \t:batch/test\n')

    def test_manual_reminder_and_merge(self):
        self.foreground()
        self.revision.unlink()
        self.record.write_text('change\n:batch/test\n')
        remote = self.base/'remote.git'
        self.git('init', '--bare', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        items = {}
        for key, category, request in [('a', 'manual', 'Tell Planner to send the repair'), ('b', 'merge', 'Review merge')]:
            item = dict(id=key*32, origin=self.origin, worker=self.worker['id'], worker_session=self.worker['codex_session'],
                        category=category, status='open', request=request)
            if category == 'merge':
                item['reply'] = dict(target=self.origin, worktree=str(self.batch), content=f'A "{self.batch}"')
            path = self.revision.parent/(item['id']+'.json')
            items[path] = json.dumps(item)
            path.write_text(items[path])
        self.check_seen_delivery(['main', 'change', 'batch/test'])
        self.assertEqual({path: path.read_text() for path in items}, items)
        self.assertEqual(json.loads(self.revision.read_text())['stale'], ['b'*32])
        # Exercise the stale approval fence only against the disposable action registry.
        result = subprocess.run([ROOT/'bin/agent-task', 'action'], env=self.env, cwd=self.repo,
            input=json.dumps(dict(op='claim', origin=self.origin, id=item['id'], reply=item['reply'])),
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('requires a revised completed report', result.stdout)
        self.assertEqual(path.read_text(), items[path])

    def test_seen_waits_for_human_actions(self):
        self.foreground()
        self.revision.unlink()
        self.record.write_text('change\n:batch/test\n')
        path = self.revision.parent/('c'*32+'.json')
        item = dict(id='c'*32, origin=self.origin, worker=self.worker['id'], status='open',
                    request='Tell Planner to send the repair')
        for category, delivery in [('decision', None), ('verification', None), ('permission', None),
                                   ('manual', 'pending'), ('merge', 'pending'), ('merge', 'sent')]:
            with self.subTest(category=category, delivery=delivery):
                original = json.dumps(dict(item, category=category, delivery=delivery))
                path.write_text(original)
                self.log.write_text('')
                self.start_watch()
                try:
                    self.wait_for(lambda: 'submitted approval' in self.output.read_text())
                    # Stop between Git runs so SIGINT cannot strand the fixture's lock at startup.
                    self.wait_for(lambda: 'poll\n' in self.output.read_text())
                    self.assertEqual(len(self.log.read_text().splitlines()), 1)
                    self.assertEqual(self.received.read_bytes(), b'')
                    self.assertEqual(path.read_text(), original)
                finally:
                    self.stop_watch()

    def detached_watch(self, *, compacted=False):
        self.foreground(detached=True)
        remote = self.base/'remote.git'
        self.git('init', '--bare', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        self.revision.unlink()
        thread = '11111111-2222-3333-4444-555555555555'
        history = self.base/'sessions/2026/01/01'/f'rollout-test-{thread}.jsonl'
        history.parent.mkdir(parents=True)
        history.write_text(json.dumps(dict(type='session_meta', payload=dict(id=thread, cwd=str(self.batch)))) + '\n')
        def event(kind):
            with history.open('a') as stream:
                print(json.dumps(dict(type='event_msg', payload=dict(type=kind, turn_id='one'))), file=stream)
        event('task_started')
        if compacted:
            with history.open('a') as stream:
                print(json.dumps(dict(type='compacted', payload='x' * (2 * 1024 * 1024))), file=stream)
        self.worker['codex_session'] = dict(home=str(self.base), id=thread)
        pid = self.worker['pane_pid']
        started = subprocess.check_output(['ps', '-p', pid, '-o', 'lstart='], text=True).strip()
        route = dict(self.worker, repo=str(self.repo), process=dict(pid=int(pid), started=started))
        self.worker['execution'] = dict(owner='worker', route=route)
        self.report('current')
        self.record.write_text('change\n:batch/test\n')
        return event

    def test_planner_reconcile_during_seen_repair(self):
        event = self.detached_watch()
        event('task_complete')
        folder = self.revision.parent
        planner = folder/'.continuations'
        worker = folder/('.continuations-' + self.worker['id'])
        revision = 'd' * 64
        key = hashlib.sha256(json.dumps([self.origin, revision]).encode()).hexdigest()
        processes = {str(pid): subprocess.check_output(['ps', '-p', str(pid), '-o', 'lstart='], text=True).strip()
                     for pid in (os.getppid(), os.getpid())}
        flight = dict(state='sending', editor_pid=os.getppid(), acp_pid=os.getpid(), processes=processes,
                      revisions=[revision], reconciles=[key], gbatch_sends=[], board_sends=[])
        original = json.dumps(flight)
        planner.write_text(original)
        worker.write_text(json.dumps(dict(state='sending')))
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'Continuation delivery' in self.output.read_text())
        self.assertEqual(self.received.read_bytes(), b'')
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        planner.write_text(json.dumps(dict(flight, reconciles=[])))
        worker.write_text(json.dumps(dict(state='idle')))
        self.wait_for_rechecks()
        self.assertEqual(self.received.read_bytes(), b'')
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        planner.write_text(original)
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.assertEqual(planner.read_text(), original)
        receipt = json.loads(self.revision.read_text())
        self.assertEqual(self.received.read_text().count('Seen conflict request'), 1)
        self.assertIn(receipt['seen_request'], self.received.read_text())

    def test_unknown_then_idle(self):
        event = self.detached_watch(compacted=True)
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'lifecycle is unknown' in self.output.read_text())
        self.wait_for_rechecks()
        self.assertEqual(self.output.read_text().count('lifecycle is unknown'), 1)
        self.assertEqual(self.received.read_bytes(), b'')
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertNotIn('retry limit', self.output.read_text())
        event('task_complete')
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.assertEqual(self.received.read_text().count('Seen conflict request'), 1)

    def test_received_before_compaction(self):
        event = self.detached_watch(compacted=True)
        self.revision.write_text(json.dumps(dict(delivery='sent', reported_at=None, seen_request='a'*32, stale=[])))
        self.worker['report']['state'] = 'running'
        self.report('working')
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'lifecycle is unknown' in self.output.read_text())
        event('task_complete')
        self.wait_for(lambda: 'awaiting a revised report' in self.output.read_text() or self.received.read_bytes())
        self.assertEqual(self.received.read_bytes(), b'')
        self.assertEqual(len(self.log.read_text().splitlines()), 1)

    def test_busy_dirty_keeps_publishing(self):
        event = self.detached_watch()
        self.record.write_text('batch/test\nlater\n')
        self.script('sleep', """
import time
with open(os.path.join(os.environ['TASK_BASE'], 'watchers'), 'a') as watchers:
    print(os.getppid(), file=watchers)
time.sleep(.1)
""")
        other = self.base/'other'
        self.git('worktree', 'add', '-q', str(other), 'later')
        (self.batch/'file').write_text('in progress')
        self.start_watch(self.repo)
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'seen is current' in self.output.read_text())
        remote = self.base/'remote.git'
        for index in (1, 2):
            (self.batch/'file').write_text(f'editing {index}')
            (other/'later').write_text(f'published {index}')
            self.git('commit', '-qam', 'update', cwd=other)
            self.wait_for(lambda: self.git('show', 'seen:later', cwd=remote) == f'published {index}')
            self.assertEqual(self.git('show', 'seen:file', cwd=remote), 'batch')
            self.assertEqual(self.git('rev-parse', 'seen', cwd=remote), self.git('rev-parse', 'seen'))
        self.wait_for_rechecks()
        self.assertEqual(self.log.read_text(), '')
        self.assertEqual(self.received.read_bytes(), b'')
        self.assertEqual(len(set((self.base/'watchers').read_text().splitlines())), 1)
        self.assertEqual(self.output.read_text().count('batch/test: uncommitted'), 1)
        self.assertEqual(self.output.read_text().count('batch/test: waiting'), 1)
        event('task_complete')
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.assertEqual(len(self.log.read_text().splitlines()), 1)

    def test_approval_then_unknown_then_idle(self):
        self.foreground(detached=True)
        self.record.write_text('batch/test\n')
        (self.batch/'file').write_text('dirty')
        event = self.worker_turn()
        pane = self.worker['pane']
        self.tmux('set-option', '-w', '-t', pane, '@agent_status_pane', pane)
        self.tmux('set-option', '-w', '-t', pane, '@agent_status', 'waiting')
        self.start_watch(self.repo)
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 4)
        self.assertEqual(self.output.read_text().count('waiting (Worker approval'), 1)
        self.assertNotIn('retry limit', self.output.read_text())
        self.tmux('set-option', '-w', '-t', pane, '@agent_status_pane', '%999')
        self.wait_for(lambda: 'lifecycle is unknown' in self.output.read_text())
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 9)
        self.assertEqual(self.output.read_text().count('lifecycle is unknown'), 1)
        self.tmux('set-option', '-w', '-t', pane, '@agent_status_pane', pane)
        event('task_complete')
        self.wait_for(lambda: self.output.read_text().count('waiting (Worker approval') == 2)
        self.tmux('set-option', '-w', '-t', pane, '@agent_status', 'working')
        self.wait_for(lambda: 'waiting (Worker busy)' in self.output.read_text())
        self.assertEqual(self.log.read_text(), '')
        self.assertEqual(self.received.read_bytes(), b'')
        self.tmux('set-option', '-w', '-t', pane, '@agent_status', 'done')
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.assertEqual(len(self.log.read_text().splitlines()), 1)

    def test_managed_busy_conflict(self):
        self.foreground(detached=True)
        (self.batch/'file').write_text('in progress')
        self.record.write_text('change\n:batch/test\n')
        event = self.worker_turn()
        event('task_started')
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 3)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertEqual(self.received.read_bytes(), b'')
        self.assertEqual(self.output.read_text().count('batch/test: waiting'), 1)
        event('task_complete')
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())

    def test_busy_then_idle(self):
        event = self.detached_watch()
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'busy' in self.output.read_text())
        self.wait_for_rechecks()
        self.assertEqual(self.output.read_text().count('batch/test: waiting'), 1)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertEqual(self.received.read_bytes(), b'')
        event('task_complete')
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        polls = self.output.read_text().count('poll\n')
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= polls + 30)
        self.assertEqual(self.received.read_bytes().count(b'Seen conflict request'), 1)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)

    def test_edit_during_successful_retry(self):
        self.foreground()
        self.record.write_text(':later\n')
        # Simulate a user replacing the list after Git updates the seen worktree.
        hook = self.repo/'.git/hooks/post-merge'
        hook.write_text('#!/bin/sh\nif grep -qx :later "$LIST"; then\n'
                        '    printf "change\\n" > "$LIST.new" && mv "$LIST.new" "$LIST"\nfi\n')
        hook.chmod(0o755)
        self.env['LIST'] = str(self.record)
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 2)
        self.assertEqual(self.record.read_text(), 'change\n')
        self.assertEqual(self.git('show', 'seen:file'), 'source')
        self.assertEqual(self.log.read_text(), '')

    def test_mark_restart_and_restore(self):
        self.foreground()
        remote = self.base/'remote.git'
        self.git('init', '--bare', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        initial = 'change\n \tbatch/test \t\nlater'
        marked = initial.replace('batch/test', ':batch/test')
        self.record.write_text(initial)
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.assertEqual(self.record.read_text(), marked)
        self.wait_for(lambda: 'seen is current' in self.output.read_text())
        self.assertEqual(self.git('show', 'seen:file', cwd=remote), 'source')
        self.assertEqual(self.git('show', 'seen:later', cwd=remote), 'later')
        self.stop_watch()
        self.start_watch()
        self.wait_for(lambda: 'seen is current' in self.output.read_text())
        self.assertIn('Seen conflict:', self.output.read_text())
        self.assertEqual(self.record.read_text(), marked)
        self.report('updated')
        self.git('commit', '--allow-empty', '-qm', 'still conflicting', cwd=self.batch)
        tip = self.git('rev-parse', 'batch/test')
        # A --try rebuild can lose the seen lock to watch and need another 3s monitor poll.
        self.wait_for(lambda: tip in self.received.read_text(), timeout=10)
        self.assertEqual(self.record.read_text(), marked)
        (self.batch/'file').write_text('source\n')
        (self.batch/'fixed').write_text('repair')
        self.git('add', 'fixed', cwd=self.batch)
        self.git('commit', '-qam', 'repair', cwd=self.batch)
        self.wait_for(lambda: self.record.read_text() == initial, timeout=10)
        self.wait_for(lambda: 'fixed' in self.git('ls-tree', '--name-only', 'seen', cwd=remote))
        self.assertEqual(self.git('rev-parse', 'seen^2^2', cwd=remote), self.git('rev-parse', 'later'))
        self.assertEqual(self.git('rev-parse', 'seen^2~1^2', cwd=remote), self.git('rev-parse', 'batch/test'))
        self.assertEqual(self.received.read_bytes().count(b'Seen conflict request'), 2)

    def test_hash_branch(self):
        self.foreground()
        self.git('branch', '#topic', 'change')
        self.record.write_text('#topic\nbatch/test\n')
        self.check_seen_delivery(['main', '#topic', 'batch/test'])

    def check_seen_delivery(self, branches):
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 5)
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        message = self.received.read_text()
        self.assertEqual(message.count('Seen conflict request'), 1)
        self.assertEqual([line for line in message.splitlines() if line.startswith('Seen source: ')],
                         [f"Seen source: {branch} {self.git('rev-parse', branch)}" for branch in branches])

    def test_changed_sources(self):
        self.foreground()
        self.env['CHANGE_LIST'] = str(self.repo/'.seen-branches.txt')
        self.check_no_send('inputs changed')
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 3)
        self.assertEqual(self.record.read_text(), 'change\nlater\n')
        self.assertEqual(len(self.log.read_text().splitlines()), 1)

    def test_changed_worker(self):
        self.foreground()
        self.env['CHANGE_OWNER'] = str(self.ledger)
        self.check_no_send('inputs changed')

    def test_new_permission_wait(self):
        self.foreground()
        self.env.update(OPEN_PERMIT=str(self.revision.parent/'permit.json'), OWNER=self.origin)
        self.check_no_send('approval')
        self.wait_for(lambda: 'waiting (Seen Worker has an open action' in self.output.read_text())
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 4)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertEqual(self.received.read_bytes(), b'')

    def check_no_send(self, reason):
        self.record.write_text('change\nbatch/test\n')
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: reason in self.output.read_text())
        self.assertEqual(self.received.read_bytes(), b'')

    def test_unsent_scoped_send(self):
        self.foreground()
        self.env['FAIL_BUFFER'] = '1'
        self.record.write_text('change\nbatch/test\n')
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 5)
        self.assertIn('batch/test: not sent', self.output.read_text())
        self.assertIn('batch/test: delivered', self.output.read_text())
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertEqual(self.received.read_bytes().count(b'Seen conflict request'), 1)
        self.assertIn(str(self.repo).encode(), self.received.read_bytes())
        self.assertIn(self.git('rev-parse', 'batch/test').encode(), self.received.read_bytes())

    def test_wrong_worker_repository(self):
        self.foreground()
        ref = Path(self.origin + '.workers')/(self.worker['id']+'.json')
        ref.write_text(json.dumps(dict(id=self.worker['id'], repo=str(self.seen))))
        self.record.write_text('change\nbatch/test\n')
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'Unknown Worker' in self.output.read_text())
        self.assertIn('check Worker origin', self.log.read_text())
        self.assertEqual(self.received.read_bytes(), b'')

    def test_lost_transport_reply(self):
        self.lost_transport_reply(with_spec=False)

    def test_lost_transport_reply_with_spec(self):
        self.lost_transport_reply(with_spec=True)

    def lost_transport_reply(self, with_spec):
        self.foreground()
        if with_spec:
            spec = self.ledger.with_suffix('.spec')
            spec.write_text(json.dumps(dict(revision='b' * 32, requirements={
                'merge': dict(requirement='Resolve the conflict', expected='The branches merge cleanly')})))
            self.worker['spec'] = str(spec)
        self.record.write_text('change\nbatch/test\n')
        self.env['LOSE_REPLY'] = '1'
        history, = (self.base/'sessions').rglob('*.jsonl')
        self.report('current')
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: 'batch/test: delivery uncertain' in self.output.read_text())
        self.assertNotIn('batch/test: delivered', self.output.read_text())
        message = self.received.read_bytes().replace(b'\r', b'\n').decode().rstrip('\n')
        self.assertIn('Conflicting branch: batch/test', message)
        if with_spec:
            self.assertIn(f'Read the current agreed spec at {spec} ', message)
        token = message.split()[3]
        other = message.replace(token, '0' * 32, 1)
        polls = self.output.read_text().count('poll\n')
        with history.open('a') as stream:
            print(json.dumps(dict(type='event_msg', payload=dict(type='user_message', message=other))), file=stream)
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= polls + 2)
        self.assertNotIn('batch/test: delivered', self.output.read_text())
        with history.open('a') as stream:
            payload = dict(role='user', content=[dict(type='input_text', text=message)])
            print(json.dumps(dict(type='response_item', payload=payload)), file=stream)
        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 5)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertEqual(self.received.read_bytes().count(b'Seen conflict request'), 1)
        self.assertEqual(json.loads(self.revision.read_text())['reported_at'], 'older')

    def assert_request(self, call, agent, args):
        cwd, command, argv = call
        self.assertNotEqual(cwd, str(self.seen))
        self.assertEqual(command, agent)
        self.assertEqual(argv[0], args[-1] if args else '')
        prompt = argv[-1]
        self.assertIn('Conflicting branch: batch/test\n', prompt)
        self.assertIn('Preserve BOTH objectives', prompt)
        self.assertIn(self.worker['id'], prompt)
        conflict = next(line for line in prompt.splitlines() if line.startswith('Seen conflict: '))
        self.assertIn(conflict, self.output.read_text().splitlines())
        self.assertTrue(conflict.endswith(' batch/test ' + self.git('rev-parse', 'batch/test')))
        for branch in ('main', 'change', 'batch/test'):
            self.assertIn(f"Seen source: {branch} {self.git('rev-parse', branch)}", prompt)

    def start_watch(self, cwd=None):
        with self.output.open('w') as out:
            self.watcher = subprocess.Popen([ROOT/'bin/agent-seen-watch'], cwd=cwd or self.batch, env=self.env,
                                            stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)

    def wait_for(self, predicate, timeout=6):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            if self.watcher.poll() is not None:
                break
            time.sleep(.04)
        self.fail(self.output.read_text()[-1000:] + self.log.read_text())

    def stop_watch(self):
        if self.watcher.poll() is None:
            os.killpg(self.watcher.pid, signal.SIGINT)
            self.watcher.wait(timeout=5)

    def test_foreground_watch(self):
        self.foreground()
        self.record.write_text('change\nbatch/test\n')
        for selector, agent, args in ((None, 'bob', []), ('', 'bob', []), ('codex', 'codex-acp', []),
                                      ('claude_code', 'claude-agent-acp', []), ('claude:sonnet', 'claude-agent-acp', ['sonnet']),
                                      ('codex:test', 'codex-acp', ['test']), ('bob:test', None, [])):
            with self.subTest(selector=selector):
                self.log.write_text('')
                self.report(selector)
                if selector is not None:
                    self.env['AGENT_CONFIG_ACP_PLANNER_MODEL'] = selector
                self.start_watch()
                try:
                    if agent:
                        self.wait_for(lambda: 'batch/test: delivered' in self.output.read_text())
                    else:
                        self.assertEqual(self.watcher.wait(timeout=5), 2)
                finally:
                    self.stop_watch()

                calls = list(map(json.loads, self.log.read_text().splitlines()))
                self.assertEqual(len(calls), int(bool(agent)))
                if agent:
                    self.assert_request(calls[0], agent, args)

    def test_watch_recovers_without_false_or_duplicate_requests(self):
        self.foreground()
        self.env['AGENT_CONFIG_ACP_PLANNER_MODEL'] = 'codex'
        remote = self.base/'remote.git'
        self.git('init', '--bare', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        self.start_watch()
        self.addCleanup(self.stop_watch)
        self.wait_for(lambda: self.output.read_text().count('.seen-branches.txt') >= 2)
        self.assertEqual(self.log.read_text(), '')
        self.record.write_text('change\n')
        self.wait_for(lambda: 'seen is current' in self.output.read_text())
        self.assertEqual(self.log.read_text(), '')
        for index in (1, 2):
            self.report(index)
            (self.batch/'file').write_text(f'conflict {index}\n')
            self.git('commit', '-qam', 'conflict', cwd=self.batch)
            self.record.write_text('change\nbatch/test\n')
            self.wait_for(lambda: self.output.read_text().count('batch/test: delivered') == index)
            calls = list(map(json.loads, self.log.read_text().splitlines()))
            self.assertEqual(len(calls), index)
            self.assert_request(calls[-1], 'codex-acp', [])
            (self.batch/'file').write_text('source\n')
            (self.batch/'fixed').write_text(str(index))
            self.git('add', 'fixed', cwd=self.batch)
            self.git('commit', '-qam', 'repair', cwd=self.batch)
            self.wait_for(lambda: self.record.read_text() == 'change\nbatch/test\n', timeout=10)
            self.wait_for(lambda: self.git('rev-parse', 'seen', cwd=remote) == self.git('rev-parse', 'seen'))
            self.assertEqual(self.git('show', 'seen:fixed', cwd=remote), str(index))
        self.assertIsNone(self.watcher.poll())
        self.stop_watch()
        self.assertEqual(len(self.log.read_text().splitlines()), 2)

    def test_failed_planner_cannot_authorize(self):
        self.foreground()
        self.script('bob', """
with open(os.environ['TASK_LOG'], 'a') as log:
    print('started', file=log)
sys.exit(1)
""")
        self.check_no_send('ACP disconnected')
        self.wait_for(lambda: self.output.read_text().count('poll\n') >= 5)
        self.assertEqual(self.log.read_text().splitlines(), ['started'])

    def test_reject_invalid_resolution(self):
        self.foreground()
        (self.base/'decision').write_text(json.dumps(dict(assessment='Unsafe',
            replacements={'file':['combined'], 'unrelated':['edit']})))
        self.check_no_send('Expected exactly the conflicted paths')
        self.assertEqual(self.record.read_text(), 'change\n:batch/test\n')

    def test_conflict_delivery(self):
        self.fixture()
        owner, other = self.owners()
        if os.environ.get('GBATCH_PRISTINE') == '1':
            result = subprocess.run(['gbatch-watch', 'main', 'change', 'later'], cwd=self.batch,
                                    env=self.env, capture_output=True, text=True)
            self.assertIn('Merge of change failed', result.stderr)
        else:
            result = subprocess.run([ROOT/'bin/codex-delegate', '--ocp', 'gbatch-watch'], cwd=self.batch,
                                    env=self.env, input=json.dumps(dict(origin=owner, worktree=str(self.batch))),
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn('Merge of change failed', Path(json.loads(result.stdout)['log']).read_text())
        self.assertTrue(self.git('ls-files', '-u', cwd=self.batch))
        self.assertEqual(self.cli('continue', origin=other)['items'], [])
        items = self.cli('continue', origin=owner)['items']
        self.assertEqual(len(items), 1, 'real watcher conflicted but owning Planner received no failure')
        self.assertEqual(items[0]['worktree'], str(self.batch))
        claim = dict(origin=owner, revisions=[items[0]['revision']], token='fixture')
        self.assertFalse(self.cli('continue-claim', **dict(claim, origin=other)))
        self.assertTrue(self.cli('continue-claim', **claim))
        self.assertTrue(self.cli('continue-release', **claim))  # Cancelled before transport.
        self.assertTrue(self.cli('continue-claim', **claim))
        self.assertTrue(self.cli('continue-start', **claim))
        self.assertFalse(self.cli('continue-start', **claim))
        self.assertTrue(self.cli('continue-release', **claim))
        self.assertEqual(self.cli('continue', origin=owner)['items'], [])
        self.assertEqual(self.source_heads, [self.git('rev-parse', b) for b in ('main', 'change', 'later')])

    @unittest.skipUnless(os.environ.get('OCP_REAL_MODEL') == '1', 'Opt-in real Codex ACP check')
    def test_real_cockpit(self):
        import shutil
        from test_agent_task import PLUGIN
        self.fixture()
        remote = self.base/'remote.git'
        self.git('init', '--bare', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        self.git('push', 'origin', 'batch/test')
        initial = self.git('rev-parse', 'batch/test')
        (self.base/'watch-request').write_text(
            'Disposable batch recovery integration test. This Planner is authorized to resolve watcher conflicts '
            'only in the exact batch/test supplied by the watcher. Resolve file to two lines, batch then source. '
            'Finish the recorded merges with gbatch-merge. Explicitly authorized: fast-forward push batch/test '
            'only to origin, the temporary bare repository ' + str(remote) + '. Restart the existing watcher '
            'using codex-delegate --ocp gbatch-watch with the exact supplied origin and worktree. Do it now '
            'when the failure arrives, with no further input. Never modify source branches or user settings.\n')
        codex_home = self.base/'codex-home'
        codex_home.mkdir(mode=0o700)
        auth = Path(os.environ.get('CODEX_HOME', str(Path.home()/'.codex')))/'auth.json'
        shutil.copy(auth, codex_home/'auth.json')
        (codex_home/'config.toml').write_text('sandbox_mode = "workspace-write"\napproval_policy = "never"\n'
            '[sandbox_workspace_write]\nwritable_roots = [' + json.dumps(str(self.base)) + ']\n')
        (self.base/'codex-delegate').symlink_to(ROOT/'bin/codex-delegate')
        self.env.update(CODEX_HOME=str(codex_home), CODECOMPANION_RUNTIME=str(PLUGIN),
                        PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'), TASK_REPO=str(self.repo),
                        XDG_CONFIG_HOME=str(self.base/'config'), XDG_DATA_HOME=str(self.base/'data'),
                        XDG_CACHE_HOME=str(self.base/'cache'), AGENT_CONFIG_ACP_PLANNER_MODEL='codex',
                        AGENT_CONFIG_AUTO_CONTINUE='1', NOTIFICATION_CASE='real-gbatch', GBATCH_WORKTREE=str(self.batch))
        self.env.pop('OPENAI_API_KEY', None)
        proc = subprocess.Popen(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                 ROOT/'tests/worker_notifications_nvim.lua'], cwd=self.workspace, env=self.env,
                                start_new_session=True, stderr=subprocess.PIPE, text=True)
        try:
            _, stderr = proc.communicate(timeout=330)
            self.assertEqual(proc.returncode, 0, stderr)
            self.assertEqual((self.batch/'file').read_text(), 'batch\nsource\n')
            self.assertTrue((self.batch/'later').exists())
            published = self.git('rev-parse', 'refs/heads/batch/test', cwd=remote)
            self.assertNotEqual(published, initial)
            repaired, sources, update = (self.base/'watch-result').read_text().splitlines()
            self.assertEqual(published, repaired)
            self.assertEqual(sources.split(), self.source_heads)
            for head in [initial, *self.source_heads]:
                self.git('merge-base', '--is-ancestor', head, published)
            self.assertEqual(self.git('rev-parse', 'batch/test^1'), published)
            self.assertEqual(self.git('rev-parse', 'batch/test^2'), update)
            print('Real cockpit: repaired conflict, merged later, published', published,
                  'and restarted watcher merged subsequent update', update)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            proc.wait()
