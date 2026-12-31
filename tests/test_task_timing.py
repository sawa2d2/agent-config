import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import cockpit_actions
from delegate_registry import branch_key
import plan_completion as plans
import plan_progress
import task_timing


class Timing(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        env = patch.dict(os.environ, XDG_STATE_HOME=str(self.root / 'state'))
        env.start()
        self.addCleanup(env.stop)
        self.id = 'a' * 32
        self.path = plans.record(self.id)
        plans.write(self.path, dict(id=self.id, repo=str(self.root)))

    def update(self, minute, **values):
        request = dict(id=self.id, state='running', actor='worker', summary='Implementing', next='Run tests')
        request.update(values)
        with patch.object(plans, 'timestamp', return_value=f'2026-01-01T00:{minute:02d}:00+00:00'):
            return plan_progress.set_progress(request)

    def report(self):
        return task_timing.report(self.id, as_of='2026-01-01T00:10:00+00:00')

    def test_meaningful_transitions_and_retry(self):
        first = self.update(0)
        self.assertEqual(self.update(1), first)
        self.update(2, summary='Tests passed', next='Review diff', actor='coordinator')
        self.update(3, state='blocked', next='Diagnose failure')
        result = self.report()
        self.assertEqual([i['wall_seconds'] for i in result['progress_intervals']], [120, 60, 420])
        self.assertEqual([i['actor'] for i in result['progress_intervals']], ['worker', 'coordinator', 'worker'])
        self.assertIsNone(result['active_work_seconds'])
        self.assertNotIn('completed', json.loads(self.path.read_text()))

    def test_legacy_history_is_unknown_and_not_backdated(self):
        old = dict(state='pending', actor='coordinator', summary='Old', next='Start', actions=[])
        plans.write(self.path, dict(id=self.id, progress=old))
        self.assertIsNone(self.report()['progress_intervals'][0]['wall_seconds'])
        self.update(2)
        result = self.report()['progress_intervals']
        self.assertEqual(result[0]['state'], 'pending')
        self.assertIsNone(result[0]['start'])
        self.assertIsNone(result[0]['wall_seconds'])
        self.assertEqual(result[1]['wall_seconds'], 480)
        data = json.loads(self.path.read_text())
        data['completed'] = True
        plans.write(self.path, data)
        self.assertIsNone(self.report()['progress_intervals'][-1]['wall_seconds'])
        with self.assertRaisesRegex(ValueError, 'Finalization owns'):
            self.update(4)

    def test_action_age_and_recorded_wait_are_distinct(self):
        origin = self.root / 'origin.json'
        origin.write_text(json.dumps(dict(workspace=str(self.root), adapter='codex', session='test')))
        with patch.object(cockpit_actions.time, 'time', return_value=1767225600):
            action = cockpit_actions.command(dict(op='set', origin=str(origin), title='Choose',
                category='decision', request='Choose output format'))
        self.update(2, state='needs-decision', actor='user', origin=str(origin), actions=[action['id']])
        result = self.report()
        self.assertEqual(result['progress_intervals'][0]['wall_seconds'], 480)
        self.assertEqual(result['actions'][0]['open_age_wall_seconds'], 600)
        cockpit_actions.command(dict(op='resolve', origin=str(origin), id=action['id'], resolution='CSV'))
        # Historical reporting must not validate old actions as currently open.
        self.assertIsNone(self.report()['actions'][0]['open_age_wall_seconds'])
        self.update(4)
        self.assertEqual(self.report()['progress_intervals'][0]['wall_seconds'], 120)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'no longer open'):
            self.update(5, state='needs-decision', actor='user', origin=str(origin), actions=[action['id']])
        self.assertEqual(self.path.read_bytes(), before)

    def test_workers_use_explicit_binding_and_latest_report(self):
        ledger = self.root / '.codex-tasks'
        ledger.mkdir()
        worker = dict(branch='timing', id=branch_key(self.root, 'timing'), plan_tasks=[self.id], created_at='2026-01-01T00:00:00Z',
                      report=dict(state='running', reported_at='2026-01-01T00:03:00+00:00'))
        (ledger / (worker['id'] + '.json')).write_text(json.dumps(worker))
        other = dict(worker, branch='other', id='c' * 32, plan_tasks=['d' * 32])
        (ledger / (other['id'] + '.json')).write_text(json.dumps(other))
        result = self.report()['workers']
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['launch_to_report_wall_seconds'], 180)
        self.assertEqual(result[0]['state'], 'running')
        before = (ledger / (worker['id'] + '.json')).read_bytes()
        cli = subprocess.run([str(ROOT / 'bin/agent-task'), 'timing', '--worker', worker['branch']],
                             cwd=self.root, capture_output=True, text=True)
        self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
        self.assertEqual(json.loads(cli.stdout)['worker'], result[0])
        self.assertEqual((ledger / (worker['id'] + '.json')).read_bytes(), before)
        # A bound task can outlive its linked worktree. The existing binding
        # identifies the common Git directory without reopening that worktree.
        data = json.loads(self.path.read_text())
        data.update(repo=str(self.root / 'deleted-worktree'),
                    binding=str(self.root / '.git/plan-task-binding.json'))
        plans.write(self.path, data)
        self.assertEqual(self.report()['workers'], result)
        worker['report'] = dict(state='completed')
        self.assertIsNone(task_timing.worker_timing(worker)['launch_to_report_wall_seconds'])

    def test_unknown_and_clock_reversal(self):
        for start, end in [(None, 100), (100, None), (100, 90), ('old', 100),
                           ('2026-01-01T00:00:00', 1767225600)]:
            self.assertIsNone(task_timing.seconds(start, end))
        self.assertEqual(task_timing.seconds(100, 100), 0)

    def test_cli_is_read_only_and_missing_state_is_not_created(self):
        self.update(0)
        def snapshot():
            return {str(p): (p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.rglob('*') if p.is_file()}
        before = snapshot()
        result = subprocess.run([str(ROOT / 'bin/agent-task'), 'timing', self.id], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)['id'], self.id)
        self.assertEqual(snapshot(), before)
        missing = self.root / 'absent'
        with patch.dict(os.environ, XDG_STATE_HOME=str(missing)):
            with self.assertRaises(FileNotFoundError):
                task_timing.report(self.id)
        self.assertFalse(missing.exists())


if __name__ == '__main__':
    unittest.main()
