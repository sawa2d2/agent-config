"""Human approval through the real hook, agent-task and external gfinish."""
import json
import subprocess
import unittest

from test_auto_integration import IntegrationFixture, ROOT


class PartialApproval(IntegrationFixture):
    def setUp(self):
        super().setUp()
        self.configure([], mode='manual')

    def submit(self, prompt, cwd=None):
        subprocess.run([ROOT/'scripts/agent-approval-marker'], env=self.env, check=True,
                       input=json.dumps(dict(prompt=prompt, cwd=str(cwd or self.feature))),
                       text=True, stderr=subprocess.PIPE)

    def partial(self, success=True, target=None):
        result = subprocess.run([ROOT/'bin/agent-task', 'partial', '--worktree', target or self.feature,
                                 '-m', 'Publish increment'], cwd=self.repo, env=self.env,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def finalize(self):
        self.submit('A "' + str(self.feature) + '"', self.repo)
        result = self.finish()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        tip = self.git('rev-parse', 'main')
        self.assertEqual(tip, self.git('rev-parse', 'main', cwd=self.remote))
        self.assertEqual(json.loads(self.ledger.read_text())['finalized']['commit'], tip)
        self.assertTrue(json.loads(self.record.read_text())['completed'])
        self.assertIn('task', self.done.read_text())
        self.assertFalse(self.feature.exists())
        self.assertFalse(self.git('branch', '--list', 'feat/auto'))
        self.assertFalse(self.git('ls-remote', 'origin', 'refs/heads/feat/auto'))
        self.assertEqual((self.repo/'.seen-branches.txt').read_text(), '')

    def change(self, name):
        (self.feature/name).write_text(name)
        self.git('add', name, cwd=self.feature)
        self.git('commit', '-qm', name, cwd=self.feature)

    def test_increments(self):
        previous = self.base
        for i, name in enumerate(['result', 'two', 'three', 'four']):
            if i:
                self.change(name)
            if i:
                self.assertIn('Missing human P', self.partial(False))
            if i == 3:
                self.finalize()
            else:
                self.submit('P' if i else f'P "{self.feature}"', self.feature if i else self.repo)
                denied = self.finish()
                self.assertNotEqual(denied.returncode, 0)
                self.assertIn('exactly A', denied.stdout + denied.stderr)
                self.partial()
                self.assertEqual(self.git('rev-parse', 'HEAD^2', cwd=self.feature),
                                 self.git('rev-parse', 'main'))
                self.assertEqual(self.git('rev-parse', 'HEAD', cwd=self.feature),
                                 self.git('rev-parse', 'feat/auto', cwd=self.remote))
                self.assertTrue(self.binding.exists())
                self.assertNotIn('merged', json.loads(self.record.read_text()))
                self.assertNotIn('finalized', json.loads(self.ledger.read_text()))
                self.assertFalse(self.done.exists())
                self.assertEqual((self.repo/'.seen-branches.txt').read_text(), 'feat/auto\n')
            tip = self.git('rev-parse', 'main', cwd=self.remote)
            self.assertEqual(self.git('show', '-s', '--format=%P', tip), previous)
            self.assertEqual(self.git('diff', '--name-only', previous, tip), name)
            self.assertEqual(self.git('show', tip + ':' + name), name if i else 'working')
            previous = tip

    def test_standalone(self):
        self.finalize()
        self.assertEqual(self.git('rev-parse', 'main^'), self.base)

    def test_finish_after_partial(self):
        self.submit('P')
        self.partial()
        published = self.git('rev-parse', 'main')
        self.assertNotEqual(self.finish().returncode, 0)
        self.assertTrue(self.feature.exists())
        self.finalize()
        self.assertEqual(self.git('rev-parse', 'main'), published)
        self.assertEqual(json.loads(self.record.read_text())['receipt']['commit'], published)

    def test_finish_requires_verified_partial(self):
        self.submit('P')
        self.partial()
        published = self.git('rev-parse', 'main')
        self.submit('A')
        (self.feature/'dirty').touch()
        self.assertIn('dirty', self.finish().stdout)
        (self.feature/'dirty').unlink()
        self.configure([], mode='manual', deny=True)
        self.assertIn('push: deny', self.finish().stdout)
        self.configure([], mode='manual')
        # The local squash still exists, but origin no longer contains it.
        self.git('update-ref', 'refs/heads/main', self.base, published, cwd=self.remote)
        self.assertNotEqual(self.finish().returncode, 0)
        self.assertEqual(self.git('rev-parse', 'main', cwd=self.remote), self.base)
        self.assertTrue(self.feature.exists())
        self.assertNotIn('merged', json.loads(self.record.read_text()))
        self.assertFalse(self.done.exists())

    def discard(self, success=True, target=None):
        result = subprocess.run([ROOT/'bin/agent-task', 'discard', '--worktree', target or self.feature],
                                cwd=self.repo, env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_discard_guard(self):
        self.git('push', 'origin', 'feat/auto')
        other = self.root/'other'
        self.git('worktree', 'add', '-qb', 'other', str(other))
        for prompt in ('D please', 'd', 'D', f'D "{self.repo}"', f'D "{self.feature}" extra', 'P', 'A'):
            self.submit(prompt, self.repo)
        self.assertIn('Missing human D', self.discard(False))
        self.submit('D')
        self.assertIn('Missing human D', self.discard(False, other))
        self.assertTrue(other.exists())
        for kind in ('untracked', 'unstaged', 'staged'):
            path = self.feature/('new' if kind == 'untracked' else 'result')
            path.write_text(kind)
            if kind == 'staged':
                self.git('add', 'result', cwd=self.feature)
            self.assertIn('dirty', self.discard(False))
            self.assertEqual(path.read_text(), kind)
            self.assertEqual(self.git('rev-parse', 'feat/auto'), self.tip)
            self.assertEqual(self.git('rev-parse', 'feat/auto', cwd=self.remote), self.tip)
            self.assert_unmerged()
            if kind == 'untracked':
                path.unlink()
            elif kind == 'unstaged':
                path.write_text('working\n')
        self.git('commit', '-qm', 'later', cwd=self.feature)
        self.assertIn('target changed', self.discard(False))
        self.assert_unmerged()

    def check_discard(self, main):
        tip = self.git('rev-parse', 'feat/auto')
        self.discard()
        self.assertFalse(self.feature.exists())
        self.assertFalse(self.git('branch', '--list', 'feat/auto'))
        self.assertFalse(self.git('ls-remote', 'origin', 'refs/heads/feat/auto'))
        self.assertEqual(self.git('rev-parse', 'main'), main)
        self.assertEqual(self.git('rev-parse', 'main', cwd=self.remote), main)
        self.assertEqual((self.repo/'.seen-branches.txt').read_text(), '')
        worker = json.loads(self.ledger.read_text())
        self.assertEqual(worker['discarded']['feature'], tip)
        self.assertNotIn('finalized', worker)
        self.assertNotIn('merged', json.loads(self.record.read_text()))
        self.assertFalse(self.done.exists())
        self.assertIn(self.task_id, self.plan.read_text())

    def test_discard(self):
        self.git('push', 'origin', 'feat/auto')
        self.change('unpublished')
        self.submit('D')
        self.check_discard(self.base)

    def test_discard_local_only(self):
        self.submit('D')
        self.check_discard(self.base)

    def test_discard_remote_ahead(self):
        self.submit('D')
        ahead = self.git('commit-tree', 'feat/auto^{tree}', '-p', self.tip, '-m', 'remote work')
        self.git('push', 'origin', ahead + ':refs/heads/feat/auto')
        self.discard(False)
        self.assertEqual(self.git('rev-parse', 'feat/auto', cwd=self.remote), ahead)
        self.assertEqual(self.git('rev-parse', 'feat/auto'), self.tip)
        self.assert_unmerged()

    def test_discard_after_partial(self):
        self.submit('P')
        self.partial()
        published = self.git('rev-parse', 'main')
        self.change('unpublished')
        self.submit(f'D "{self.feature}"', self.repo)
        self.check_discard(published)

    def test_scope(self):
        other = self.root/'other'
        self.git('worktree', 'add', '-qb', 'other', str(other))
        for prompt in ['P please', 'P1', 'P', f'P "{self.repo}"', f'P "{self.feature}/sub"']:
            self.submit(prompt, self.repo)
        self.assertFalse(list((self.root/'approvals').glob('*')))
        self.assertIn('Missing human P', self.partial(False))
        self.submit('P')
        self.assertIn('Missing human P', self.partial(False, other))
        self.assert_unmerged()
        (self.feature/'dirty').touch()
        self.assertIn('Commit changes', self.partial(False))
        self.change('later')
        (self.feature/'dirty').unlink()
        self.assertIn('target changed', self.partial(False))
        self.assert_unmerged()
        self.submit('P')
        original = self.binding.read_bytes()
        self.binding.unlink()
        self.assertIn('target changed', self.partial(False))
        self.assert_unmerged()
        self.binding.write_bytes(original)
        self.configure([], mode='manual', deny=True)
        self.assertIn('push: deny', self.partial(False))
        self.assert_unmerged()
        self.configure([], mode='manual')
        self.save(self.record, dict(json.loads(self.record.read_text()), default_push='deny'))
        self.assertIn('push: deny', self.partial(False))
        self.assert_unmerged()

    def test_interrupted_before_local_update(self):
        hook = self.remote/'hooks/post-receive'
        hook.write_text('#!/bin/sh\ntouch "$HOME/repo/dirty"\n')
        hook.chmod(0o755)
        self.submit('P')
        self.assertIn('resuming synchronization', self.partial(False))
        self.assertEqual(self.git('rev-parse', 'main'), self.base)
        published = self.git('rev-parse', 'main', cwd=self.remote)
        self.assertNotEqual(published, self.base)
        hook.unlink()
        (self.repo/'dirty').unlink()
        self.partial()
        self.assertEqual(self.git('rev-parse', 'main', cwd=self.remote), published)
        self.assertEqual(self.git('rev-parse', 'main'), published)
        self.assertEqual(self.git('rev-parse', 'feat/auto^2', cwd=self.remote), published)

    def test_resume(self):
        # Reject feature synchronization after the default push succeeded.
        hook = self.remote/'hooks/pre-receive'
        hook.write_text('#!/bin/sh\nwhile read old new ref; do test "$ref" = refs/heads/main || exit 1; done\n')
        hook.chmod(0o755)
        self.submit('P')
        self.partial(False)
        published = self.git('rev-parse', 'main', cwd=self.remote)
        self.assertNotEqual(published, self.base)
        hook.unlink()
        self.partial()
        self.assertEqual(self.git('rev-parse', 'main', cwd=self.remote), published)
        self.assertEqual(self.git('rev-parse', 'feat/auto^2', cwd=self.remote), published)
        self.partial(False)


if __name__ == '__main__':
    unittest.main()
