"""Real local gbatch-watch conflict and exact Planner continuation checks."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import pty
import select
import signal
import subprocess
import time
import unittest

from test_agent_task import Tasks, ROOT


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

    def test_scoped_repair_waits_and_sends_once(self):
        from unittest.mock import patch
        import runpy

        owner, _ = self.owners()
        worker_id = 'a' * 32
        worker = dict(id=worker_id, branch='change', window='@7', report=dict(state='completed'),
                      execution=dict(owner='worker', route=dict(repo=str(self.repo))))
        evidence = dict(failed=dict(branch='later'), overlaps=[dict(branch='change')], sources={})
        watch = runpy.run_path(str(ROOT/'bin/agent-seen-watch'))
        wait = watch['wait_for_change']
        actions = watch['cockpit_actions']
        decision = [(None, dict(worker=worker_id, category='decision'))]
        with patch.object(actions, 'worker', return_value=worker), \
             patch.object(actions, 'open_actions', side_effect=[decision, []]), \
             patch.object(watch['worker_execution'], 'evidence', return_value=dict(state='idle')), \
             patch.dict(wait.__globals__, current=lambda *args: clock.call_count < 4), \
             patch('time.sleep') as clock, patch('subprocess.run') as send:
            send.return_value.returncode = 0
            wait(self.repo, owner, [worker_id], evidence)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0][:-1], [ROOT/'bin/agent-send', '--window', '@7',
                             '--origin', owner, '--revise-worker', worker_id, '--'])

    def planner(self, workspace, session, state='active'):
        ledger = workspace/'planner-ledger.json'
        data = json.loads(ledger.read_text()) if ledger.exists() else dict(workspace=str(workspace), planners=[])
        data['planners'].append(dict(adapter='codex', session=session, state=state))
        ledger.write_text(json.dumps(data))
        identity = dict(workspace=str(workspace), adapter='codex', session=session)
        directory = Path(self.env['XDG_STATE_HOME'])/'nvim/agent-config/cockpit/origins'
        directory.mkdir(parents=True, exist_ok=True)
        key = json.dumps(list(identity.values()), ensure_ascii=False, separators=(',', ':'))
        path = directory/(hashlib.sha256(key.encode()).hexdigest() + '.json')
        path.write_text(json.dumps(identity))
        return path

    def test_watch_selection(self):
        self.env.pop('AGENT_CONFIG_OCP_ORIGINS', None)
        self.env.pop('TMUX', None)
        self.script('git-seen', """
import time
print(json.dumps([sys.argv[1:], os.getcwd(), os.environ['AGENT_CONFIG_SEEN_ORIGIN']]), flush=True)
time.sleep(10)
""")
        def run(*args, expected=None, choice=None, error=None):
            with contextlib.ExitStack() as stack:
                stdin = subprocess.DEVNULL
                if choice:
                    master, stdin = pty.openpty()
                    stack.callback(os.close, master)
                    stack.callback(os.close, stdin)
                    os.write(master, (choice + '\n').encode())
                with subprocess.Popen([ROOT/'bin/agent-seen-watch', *args], cwd=self.repo/'docs',
                                      env=self.env, stdin=stdin, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True) as child:
                    try:
                        if error:
                            output, reason = child.communicate(timeout=5)
                            self.assertNotEqual(child.returncode, 0)
                            self.assertEqual(output, '')
                            self.assertIn(error, reason)
                            return
                        self.assertTrue(select.select([child.stdout], [], [], 5)[0])
                        line = child.stdout.readline()
                        if not line:
                            self.fail(child.stderr.read())
                        self.assertEqual(json.loads(line), [['watch'], str(self.repo), str(expected)])
                        child.send_signal(signal.SIGINT)
                        self.assertEqual(child.wait(timeout=5), 130)
                        if choice:
                            menu = child.stderr.read()
                            self.assertIn('first', menu)
                            self.assertIn('second', menu)
                    finally:
                        if child.poll() is None:
                            child.terminate()

        first = self.planner(self.workspace, 'first')
        run(expected=first)
        other = self.base/'別 workspace'
        other.mkdir()
        self.planner(other, 'done', 'done')
        retired = self.planner(other, 'retired')
        actions = Path(str(retired) + '.actions')
        actions.mkdir()
        (actions/'.handoff').write_text(json.dumps(dict(phase='active')))
        run('--workspace', other, error='No eligible Planner')
        mismatch = self.planner(other, 'mismatch')
        mismatch.write_text(first.read_text())
        selected = self.planner(other, 'another')
        run('--workspace', other, expected=selected)
        second = self.planner(self.workspace, 'second')
        run(error='Multiple eligible Planners')
        run(choice='0', error='Invalid Planner selection')
        run(choice='2', expected=second)
        thread = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
        inherited = self.planner(self.workspace, thread)
        self.env.update(AGENT_CONFIG_OCP_ORIGINS=str(inherited.parent), CODEX_THREAD_ID=thread,
                        AGENT_CONFIG_OCP_ADAPTER='codex', AGENT_CONFIG_OCP_WORKSPACE=str(self.workspace))
        run('--workspace', other, expected=inherited)
        run('--origin', first, '--workspace', other, '--worker', 'a'*32, expected=first)
        self.env.pop('CODEX_THREAD_ID')
        run('--workspace', other, error='no exact Codex conversation identity')
        self.env.pop('AGENT_CONFIG_OCP_ORIGINS')
        self.env.pop('AGENT_CONFIG_DELEGATE_WORKSPACE')
        run(error='Specify --workspace')

    def test_foreground_watch(self):
        self.fixture()
        self.env.pop('AGENT_CONFIG_OCP_ORIGINS', None)
        self.env.pop('TMUX', None)
        self.planner(self.workspace, 'owner')
        remote = self.base/'remote.git'
        self.git('init', '--bare', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        hook = remote/'hooks/pre-receive'
        hook.write_text('#!/bin/sh\ndate +%s >> attempts\ntest "$(wc -l < attempts)" -gt 1\n')
        hook.chmod(0o755)
        record = self.repo/'.seen-branches.txt'
        record.write_text('later\n')
        log = self.base/'watch.log'
        evidence = self.repo/'.git/git-seen-conflict'
        command = [ROOT/'bin/agent-seen-watch']

        def wait_for(test):
            for _ in range(250):
                if watcher.poll() is not None:
                    self.fail(log.read_text())
                if test():
                    return
                time.sleep(.05)
            self.fail(log.read_text())

        def published():
            return self.git('rev-parse', 'seen', cwd=remote)

        with log.open('w') as output, subprocess.Popen(command, cwd=self.batch, env=self.env,
                stdout=output, stderr=output, start_new_session=True) as watcher:
            try:
                wait_for(lambda: 'seen is current' in log.read_text())
                first, retry = map(int, (remote/'attempts').read_text().splitlines())
                self.assertGreaterEqual(retry - first, 3)
                previous = published()
                for branch in ('change', 'batch/test'):
                    record.write_text('later\nchange\nbatch/test\n')
                    wait_for(evidence.exists)
                    time.sleep(3.3)
                    self.assertIsNone(watcher.poll())
                    self.assertEqual(previous, published())
                    self.assertEqual(previous, self.git('rev-parse', 'seen'))
                    record.write_text('later\n' + branch + '\n')
                    wait_for(lambda: published() != previous)
                    previous = published()
                    self.assertEqual(self.git('show', branch + ':file'), self.git('show', 'seen:file', cwd=remote))
                    self.assertEqual(self.git('show', 'seen:later', cwd=remote), 'later')
                watcher.send_signal(signal.SIGINT)
                self.assertEqual(watcher.wait(timeout=6), 130)
                self.assertFalse((self.repo/'.git/git-seen.lock').exists())
                self.assertEqual(log.read_text().count('Seen conflict:'), 2)
            finally:
                if watcher.poll() is None:
                    watcher.terminate()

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
