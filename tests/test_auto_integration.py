"""Real Git and gfinish conformance; reviewer verdict is a controlled fixture."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
import sys

ROOT = Path(__file__).resolve().parents[1]
GFINISH = Path(os.environ.get('GFINISH_TEST_EXECUTABLE', ROOT.parent / 'dotfiles/bin/git/gfinish'))
sys.path.insert(0, str(ROOT / "lib"))
from delegate_registry import branch_key


@unittest.skipUnless(GFINISH.is_file(), 'Set GFINISH_TEST_EXECUTABLE to the matching dotfiles script')
class IntegrationFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / 'repo'
        self.feature = self.root / 'feature'
        self.remote = self.root / 'remote.git'
        self.plan = self.root / 'plan.md'
        self.done = self.root / 'done.md'
        self.state = self.root / 'state'
        self.origin = self.root / 'origin.json'
        self.task_id, self.worker_id = 'a' * 32, branch_key(self.repo, 'feat/auto')
        self.env = dict(os.environ, PATH=os.pathsep.join([str(GFINISH.parent), str(ROOT / 'bin'), os.environ['PATH']]),
                        HOME=str(self.root), XDG_STATE_HOME=str(self.state), DONE_FILE=str(self.done),
                        GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1',
                        GIT_AUTHOR_NAME='T', GIT_AUTHOR_EMAIL='t@example.invalid',
                        GIT_COMMITTER_NAME='T', GIT_COMMITTER_EMAIL='t@example.invalid',
                        AGENT_APPROVAL_DIR=str(self.root / 'approvals'), GIT_ALLOW_PROTOCOL='file')
        self.git('init', '--bare', '-qb', 'main', str(self.remote), cwd=self.root)
        self.git('clone', str(self.remote), str(self.repo), cwd=self.root)
        (self.repo/'file').write_text('base\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.git('push', '-u', 'origin', 'main')
        self.base = self.git('rev-parse', 'main')
        (self.repo/'.git/info/exclude').write_text('/.codex-tasks/\n/.seen-branches.txt\n')
        self.git('worktree', 'add', '-b', 'feat/auto', str(self.feature))
        (self.feature/'result').write_text('working\n')
        self.git('add', 'result', cwd=self.feature)
        self.git('commit', '-qm', 'feature', cwd=self.feature)
        self.tip = self.git('rev-parse', 'HEAD', cwd=self.feature)
        (self.repo/'.seen-branches.txt').write_text('feat/auto\n')
        self.binding = self.repo/'.git'/('plan-task-' + hashlib.sha256(b'refs/heads/feat/auto').hexdigest() + '.json')
        self.record = self.state/'agent-config/plan-tasks'/(self.task_id+'.json')
        self.ledger = self.repo/'.codex-tasks'/(self.worker_id+'.json')
        self.spec = self.ledger.with_suffix('.spec')
        self.command = ['python3', '-c', "from pathlib import Path; assert Path('result').read_text() == 'working\\n'"]
        self.configure(self.command)
        self.save(self.binding, dict(id=self.task_id))
        self.save(self.origin, dict(workspace=str(self.root), adapter='codex', session='planner'))
        self.save(Path(str(self.origin)+'.workers')/(self.worker_id+'.json'), dict(id=self.worker_id, repo=str(self.repo)))
        self.save(self.spec, dict(revision='v1', requirements={'r': dict(requirement='result', expected='working')}))
        report = dict(state='completed', reported_at='now', summary='Result', commits=[self.tip],
                      checks=json.dumps(dict(revision='v1', results={'r': dict(status='pass', evidence='cat result')})))
        worker = dict(id=self.worker_id, ocp_origin=str(self.origin), worktree=str(self.feature), branch='feat/auto',
                      plan_tasks=[self.task_id], spec=str(self.spec), codex_session=dict(id='worker'),
                      prompt='Create result', report=report)
        review = dict(commit=self.tip, reported_at='now', notification='c'*32, verdict='approved',
                      summary='Checked exact change', session=dict(id='reviewer'))
        worker['execution'] = dict(owner='worker', route=dict(
            **{key: worker.get(key) for key in ('branch','worktree','plan_tasks','codex_session','pane','pane_pid','tmux_server')},
            repo=str(self.repo), process=dict(pid=os.getpid(), started=subprocess.check_output(
                ['ps', '-p', str(os.getpid()), '-o', 'lstart='], text=True).strip())))
        worker['notifications'] = [dict(id='c'*32, report=report, review=review, delivery='pending')]
        self.save(self.ledger, worker)

    def configure(self, argv, *, mode='auto', deny=False, cache=None):
        policy = 'merge: auto\nverify: ' + shlex.join(argv) + '\n' if mode == 'auto' else 'merge: manual\n'
        self.plan.write_text(f'# Target\n```agent-target\npath: {self.repo}\n' + policy +
                             ('verify-cache: ' + shlex.join(cache) + '\n' if cache else '') +
                             ('push: deny\n' if deny else '') +
                             '```\n- task <!-- agent-task:' + self.task_id + ' -->\n')
        record = dict(id=self.task_id, repo=str(self.repo), source=str(self.plan), done=str(self.done),
                      branch='refs/heads/feat/auto', binding=str(self.binding), continuation_origin=str(self.origin),
                      auto_merge=argv, progress=dict(state='pending', actor='worker', next='Finish'))
        if cache:
            record['verify_cache'] = cache
        self.save(self.record, record)

    def save(self, path, obj):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj))

    def git(self, *args, cwd=None):
        return subprocess.check_output(['git', *args], cwd=cwd or self.repo, env=self.env, text=True,
                                       stderr=subprocess.PIPE).strip()

    def finish(self, *args):
        return subprocess.run([str(ROOT/'bin/agent-task'), 'finish', '--worktree', str(self.feature),
                               *args, '-y', '-m', 'auto fixture'], cwd=self.repo,
                              env=self.env, capture_output=True, text=True)

    def assert_unmerged(self):
        self.assertEqual(self.git('rev-parse', 'main'), self.base)
        self.assertEqual(self.git('rev-parse', 'main', cwd=self.remote), self.base)
        self.assertTrue(self.feature.is_dir())
        self.assertFalse(self.done.exists())
        self.assertEqual((self.repo/'.seen-branches.txt').read_text(), 'feat/auto\n')


class AutomaticIntegration(IntegrationFixture):
    def test_success_uses_exact_candidate_and_existing_receipt_cleanup(self):
        self.assertNotEqual(self.finish().returncode, 0)  # no human A
        result = self.finish('--auto')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        tip = self.git('rev-parse', 'main')
        self.assertEqual(tip, self.git('rev-parse', 'main', cwd=self.remote))
        self.assertIn('Auto integration verified exact squash ' + tip, result.stdout)
        self.assertTrue(json.loads(self.record.read_text())['completed'])
        self.assertEqual(json.loads(self.ledger.read_text())['finalized']['commit'], tip)
        self.assertFalse(self.feature.exists())
        self.assertEqual((self.repo/'.seen-branches.txt').read_text(), '')
        self.assertIn('task', self.done.read_text())

    def speculative_check(self, origin=None):
        tree = self.git('merge-tree', '--write-tree', self.base, self.tip)
        prefix = self.git('commit-tree', tree, '-p', self.base, '-p', self.tip, '-m', 'seen prefix')
        result = subprocess.run([str(ROOT/'bin/agent-task'), 'seen-verify', str(origin or self.origin), self.base,
                                 'feat/auto', self.tip, prefix], cwd=self.repo, env=self.env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return prefix

    def configure_cache(self):
        counter = self.root / 'verification-runs'
        external = self.root / 'environment-fingerprint'
        external.write_text('v1')
        command = ['python3', '-c', f"from pathlib import Path; assert Path('result').read_text() == 'working\\n'; p=Path({str(counter)!r}); p.write_text(p.read_text()+'run\\n' if p.exists() else 'run\\n')"]
        self.configure(command, cache=['cat', str(external)])
        return counter, external

    def test_seen_prefix_result_reused_for_different_squash_commit(self):
        counter, _ = self.configure_cache()
        other = self.root / 'other-origin.json'
        self.save(other, dict(workspace=str(self.root), adapter='codex', session='other-planner'))
        prefix = self.speculative_check(other)
        self.assertEqual(counter.read_text(), 'run\n')
        result = self.finish('--auto')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Reused verified tree', result.stdout)
        self.assertEqual(counter.read_text(), 'run\n')
        self.assertNotEqual(prefix, self.git('rev-parse', 'main'))

    def test_changed_environment_fingerprint_rechecks_instead_of_reusing(self):
        counter, external = self.configure_cache()
        self.speculative_check()
        external.write_text('v2')
        result = self.finish('--auto')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('Reused verified tree', result.stdout)
        self.assertEqual(counter.read_text(), 'run\nrun\n')

    def test_failed_check_keeps_feature_and_allows_repair(self):
        self.configure(['python3', '-c', 'raise SystemExit(7)'])
        result = self.finish('--auto')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Integration verification failed', result.stdout + result.stderr)
        self.assert_unmerged()

    def test_policy_revocation_and_open_action_and_review_rejection(self):
        original = self.plan.read_text()
        self.plan.write_text(original.replace('merge: auto', 'merge: manual').replace('verify: '+shlex.join(self.command)+'\n', ''))
        self.assertNotEqual(self.finish('--auto').returncode, 0)
        self.assert_unmerged()
        self.plan.write_text(original)
        action = Path(str(self.origin)+'.actions')/'action.json'
        self.save(action, dict(worker=self.worker_id, worker_session=dict(id='worker'), status='open'))
        self.assertNotEqual(self.finish('--auto').returncode, 0)
        self.assert_unmerged()
        action.unlink()
        worker = json.loads(self.ledger.read_text())
        worker['notifications'][0]['review']['verdict'] = 'changes-required'
        self.save(self.ledger, worker)
        result = self.finish('--auto')
        self.assertIn('Independent review requires changes', result.stdout+result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assert_unmerged()

    def test_auto_waits_for_repository_lock(self):
        import time
        lock = self.repo / '.git/gfinish.lock'
        lock.mkdir()
        command = [str(ROOT/'bin/agent-task'), 'finish', '--worktree', str(self.feature),
                   '--auto', '-y', '-m', 'queued fixture']
        process = subprocess.Popen(command, cwd=self.repo, env=self.env, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(0.6)
            self.assertIsNone(process.poll())
            self.assert_unmerged()
            lock.rmdir()
            stdout, stderr = process.communicate(timeout=15)
            self.assertEqual(process.returncode, 0, stdout + stderr)
            self.assertIn('waiting for repository integration lock', stdout)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
            if lock.exists():
                lock.rmdir()

    def test_remote_rejection_does_not_advance_local_main(self):
        hook = self.remote / 'hooks/pre-receive'
        hook.write_text('#!/bin/sh\nexit 1\n')
        hook.chmod(0o755)
        self.assertNotEqual(self.finish('--auto').returncode, 0)
        self.assert_unmerged()

    def test_latest_remote_base_is_included_in_candidate(self):
        (self.repo/'main-only').write_text('latest\n')
        self.git('add', 'main-only')
        self.git('commit', '-qm', 'other task')
        self.git('push', 'origin', 'main')
        self.configure(['python3', '-c', "from pathlib import Path; assert Path('main-only').read_text() == 'latest\\n'"])
        result = self.finish('--auto')
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertEqual((self.repo/'main-only').read_text(), 'latest\n')
        self.assertEqual((self.repo/'result').read_text(), 'working\n')


if __name__ == '__main__':
    unittest.main()
