"""Real Git fixtures for explicitly scoped parallel integration."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import sys

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / "lib"))
from delegate_registry import branch_key

class ParallelIntegration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        (self.repo / 'base').write_text('base\n')
        self.git('add', 'base')
        self.git('commit', '-qm', 'base')
        self.base = self.git('rev-parse', 'HEAD')
        self.origin = self.root / 'origin.json'
        self.origin.write_text(json.dumps(dict(workspace=str(self.root), adapter='codex', session='exact')))
        self.addresses = [dict(repo=str(self.repo), branch=f'feat/worker{i}') for i in range(2)]
        self.workers = [branch_key(self.repo, a['branch']) for a in self.addresses]
        self.heads = {}
        ledger = self.repo / '.codex-tasks'
        ledger.mkdir()
        registry = Path(str(self.origin) + '.workers')
        registry.mkdir()
        for index, worker in enumerate(self.workers):
            branch = 'feat/worker' + str(index)
            worktree = self.root / ('worker' + str(index))
            self.git('worktree', 'add', '-qb', branch, str(worktree), self.base)
            (worktree / ('file' + str(index))).write_text(str(index))
            subprocess.run(['git', '-C', str(worktree), 'add', 'file' + str(index)], check=True)
            subprocess.run(['git', '-C', str(worktree), 'commit', '-qm', branch], check=True)
            self.heads[worker] = self.git('rev-parse', branch)
            (registry / (worker + '.json')).write_text(json.dumps(dict(repo=str(self.repo), id=worker)))
            (ledger / (worker + '.json')).write_text(json.dumps(dict(id=worker, repo=str(self.repo), branch=branch,
                worktree=str(worktree), ocp_origin=str(self.origin))))

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.repo, text=True, stderr=subprocess.PIPE).strip()

    def call(self, action, **request):
        env = dict(os.environ, XDG_STATE_HOME=str(self.root / 'state'), TMPDIR=str(self.root))
        return subprocess.run([str(ROOT / 'bin/codex-delegate'), '--ocp', action], cwd=self.repo,
                              input=json.dumps(dict(origin=str(self.origin), **request)), env=env,
                              text=True, capture_output=True)

    def test_explicit_start_and_update_reaches_continuation(self):
        started = self.call('integration-start', workers=self.addresses, base=self.base)
        self.assertEqual(started.returncode, 0, started.stderr)
        result = json.loads(started.stdout)
        self.assertEqual(result['commits'], self.heads)
        self.assertEqual((Path(result['worktree']) / 'file0').read_text(), '0')
        self.assertEqual((Path(result['worktree']) / 'file1').read_text(), '1')
        (Path(result['worktree']) / 'local-result').write_text('preserve integration edits')
        initial = self.call('continue')
        self.assertTrue(any(item.get('integration') == result['id'] for item in json.loads(initial.stdout)['items']))
        checked = self.call('integration-result', id=result['id'], worktree=result['worktree'],
                            commits=result['commits'], result='Both fixture files are present')
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertFalse(json.loads(checked.stdout)['result_current'])
        worktree = self.root / 'worker0'
        (worktree / 'file0').write_text('updated')
        subprocess.run(['git', '-C', str(worktree), 'add', 'file0'], check=True)
        subprocess.run(['git', '-C', str(worktree), 'commit', '-qm', 'update'], check=True)
        state = self.call('continue')
        self.assertEqual(state.returncode, 0, state.stderr)
        self.assertTrue(any(item.get('integration') == result['id'] for item in json.loads(state.stdout)['items']))
        status = json.loads(self.call('integration-status', id=result['id']).stdout)
        self.assertTrue(status['stale'])
        self.assertFalse(status['result_current'])
        self.assertEqual(status['commits'], self.heads)
        self.assertNotEqual(self.call('integration-result', id=result['id'], worktree=result['worktree'],
                                     commits=result['commits'], result='Outdated').returncode, 0)
        refreshed = json.loads(self.call('integration-refresh', id=result['id']).stdout)
        self.assertFalse(refreshed['stale'])
        self.assertNotEqual(refreshed['worktree'], result['worktree'])
        self.assertEqual((Path(refreshed['worktree']) / 'file0').read_text(), 'updated')
        self.assertEqual((Path(result['worktree']) / 'file0').read_text(), '0')
        self.assertEqual((Path(result['worktree']) / 'local-result').read_text(), 'preserve integration edits')

    def test_explicit_scope_dirty_and_origin(self):
        self.assertNotEqual(self.call('integration-start', workers=[], base=self.base).returncode, 0)
        (self.root / 'worker0' / 'local').write_text('preserve')
        result = json.loads(self.call('integration-start', workers=self.addresses, base=self.base).stdout)
        self.assertIn(self.workers[0], result['dirty'])
        self.assertEqual((self.root / 'worker0' / 'local').read_text(), 'preserve')
        self.assertFalse((Path(result['worktree']) / 'local').exists())
        other = self.root / 'other.json'
        other.write_text(json.dumps(dict(workspace=str(self.root), adapter='codex', session='other')))
        denied = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--ocp', 'integration-status'],
                                input=json.dumps(dict(origin=str(other), id=result['id'])),
                                text=True, capture_output=True)
        self.assertNotEqual(denied.returncode, 0)
        self.assertNotEqual(subprocess.run(['git', '-C', str(self.repo), 'config', '--local', '--get',
                                            'rerere.enabled'], capture_output=True).returncode, 0)

    def test_reuse_invalidates_integration_at_same_commit(self):
        result = json.loads(self.call('integration-start', workers=self.addresses, base=self.base).stdout)
        path = self.repo / '.codex-tasks' / (self.workers[0] + '.json')
        path.write_text(json.dumps(dict(json.loads(path.read_text()), codex_session=dict(id='replacement'))))
        denied = self.call('integration-result', id=result['id'], worktree=result['worktree'],
                           commits=result['commits'], result='Old session')
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn('session changed', denied.stderr)

    def test_cross_repository_selection_is_rejected(self):
        other = self.root / 'other-repo'
        other.mkdir()
        subprocess.run(['git', '-C', str(other), 'init', '-q', '-b', 'main'], check=True)
        subprocess.run(['git', '-C', str(other), 'config', 'user.name', 'Fixture'], check=True)
        subprocess.run(['git', '-C', str(other), 'config', 'user.email', 'fixture@example.invalid'], check=True)
        subprocess.run(['git', '-C', str(other), 'commit', '--allow-empty', '-qm', 'base'], check=True)
        worker = branch_key(other, 'main')
        ledger = other / '.codex-tasks'
        ledger.mkdir()
        (ledger / (worker + '.json')).write_text(json.dumps(dict(id=worker, branch='main',
            worktree=str(other), ocp_origin=str(self.origin))))
        (Path(str(self.origin) + '.workers') / (worker + '.json')).write_text(json.dumps(dict(repo=str(other), id=worker)))
        self.addresses[1] = dict(repo=str(other), branch='main')
        denied = self.call('integration-start', workers=self.addresses, base=self.base)
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn('same repository', denied.stderr)

    def test_conflict_is_preserved(self):
        for index in range(2):
            worktree = self.root / ('worker' + str(index))
            (worktree / 'collision').write_text(str(index))
            subprocess.run(['git', '-C', str(worktree), 'add', 'collision'], check=True)
            subprocess.run(['git', '-C', str(worktree), 'commit', '-qm', 'conflict'], check=True)
        result = json.loads(self.call('integration-start', workers=self.addresses, base=self.base).stdout)
        self.assertEqual(result['conflict']['worker'], self.workers[1])
        self.assertIn('CONFLICT', result['conflict']['details'])
        self.assertTrue((Path(result['worktree']) / 'collision').exists())

    def test_verification_is_bound_to_current_commits(self):
        result = json.loads(self.call('integration-start', workers=self.addresses, base=self.base).stdout)
        binding = dict(id=result['id'], worktree=result['worktree'], commits=result['commits'],
                       operation='Open the combined view', expected='Both changes are visible')
        request = ' '.join([binding['worktree'], *binding['commits'].values(),
                            binding['operation'], binding['expected']])
        def action(**payload):
            return subprocess.run([str(ROOT / 'bin/agent-task'), 'action'],
                                  input=json.dumps(dict(origin=str(self.origin), **payload)),
                                  text=True, capture_output=True)
        created = action(op='set', title='Check combined view', category='verification',
                         request=request, integration=binding)
        self.assertEqual(created.returncode, 0, created.stderr)
        item = json.loads(created.stdout)
        (self.root / 'worker0' / 'uncommitted').write_text('preserve')
        self.assertIn('STALE', json.loads(action(op='list').stdout)[0]['request'])
        self.assertNotEqual(action(op='claim', id=item['id'], response='Passed').returncode, 0)
        (self.root / 'worker0' / 'uncommitted').unlink()
        worktree = self.root / 'worker1'
        (worktree / 'file1').write_text('new revision')
        subprocess.run(['git', '-C', str(worktree), 'add', 'file1'], check=True)
        subprocess.run(['git', '-C', str(worktree), 'commit', '-qm', 'update'], check=True)
        listed = json.loads(action(op='list').stdout)
        self.assertIn('STALE', listed[0]['request'])
        expected = {key: item.get(key) for key in ('category', 'request', 'candidates', 'reply')}
        self.assertNotEqual(action(op='claim', id=item['id'], expected=expected, response='Passed').returncode, 0)


if __name__ == '__main__':
    unittest.main()
