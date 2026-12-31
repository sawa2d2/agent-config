"""Requirements policy and exact-process recovery do not infer execution authority."""
import tempfile
import runpy
import shlex
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import worker_execution
import worker_usage

policy = runpy.run_path(str(ROOT / 'bin/codex-delegate'))['delegation_policy']


class Policy(unittest.TestCase):
    def choose(self, evaluator=None, reason=None, opted=False, origin=None):
        return policy(SimpleNamespace(evaluation_owner=evaluator, orchestration_reason=reason,
                                     worker_owned=opted), origin)

    def test_requirements_choose_policy_without_confirming_execution(self):
        with patch.dict(policy.__globals__, read=lambda path: dict(adapter='codex')):
            for evaluator, mode in [('worker', 'detached'), ('planner', 'managed')]:
                result = self.choose(evaluator, 'Evaluate the measured output', origin='/origin')
                self.assertEqual(result, dict(mode=mode, evaluation_owner=evaluator,
                                             reason='Evaluate the measured output'))
            with self.assertRaises(ValueError):
                self.choose('planner', 'Coordination', opted=True, origin='/origin')
        self.assertIsNone(self.choose())
        for evaluator, reason, origin in [('worker', None, '/origin'), (None, 'reason', '/origin'),
                                          ('worker', 'reason', None), ('worker', ' ', '/origin')]:
            with self.assertRaises(ValueError):
                self.choose(evaluator, reason, origin=origin)

    def test_resume_preserves_recorded_worker_permissions(self):
        worker = dict(execution=dict(route=dict(codex_session=dict(
            home='/home/with spaces', id='exact-thread'))))
        base = ['CODEX_HOME=/home/with spaces', 'codex', 'resume', 'exact-thread']
        self.assertEqual(shlex.split(worker_execution.resume_command(worker)), base)
        for approval in ('never', 'on-request'):
            permissions = ['--sandbox', 'danger-full-access', '--ask-for-approval', approval]
            self.assertEqual(shlex.split(worker_execution.resume_command(
                dict(worker, permissions=permissions))), base + permissions)
        with self.assertRaisesRegex(ValueError, 'Unrecognized recorded Worker permissions'):
            worker_execution.resume_command(dict(worker, permissions=['--unknown']))

    def test_recovery_requires_dead_old_process_and_independent_exact_resume(self):
        old = dict(process=dict(pid=1, started='old'), codex_session=dict(id='thread'), pane='%1')
        worker = dict(execution=dict(route=old))
        replacement = dict(old, process=dict(pid=2, started='new'))
        with patch.object(worker_execution, 'processes', return_value={1: (0, 'old')}):
            with self.assertRaisesRegex(ValueError, 'still exists'):
                worker_execution.reacknowledgment(worker, '/repo', old['codex_session'])
        with patch.object(worker_execution, 'processes', return_value={}), patch.object(
                worker_execution, 'acknowledgment', return_value=replacement), patch.object(
                worker_execution.subprocess, 'check_output', return_value='codex resume thread') as command:
            self.assertEqual(worker_execution.reacknowledgment(worker, '/repo', old['codex_session']), replacement)
            command.return_value = 'codex resume other-thread'
            with self.assertRaisesRegex(ValueError, 'does not prove'):
                worker_execution.reacknowledgment(worker, '/repo', old['codex_session'])
            command.return_value = 'codex resume other-thread thread'
            with self.assertRaisesRegex(ValueError, 'does not prove'):
                worker_execution.reacknowledgment(worker, '/repo', old['codex_session'])
            replacement['pane'] = '%2'
            with self.assertRaisesRegex(ValueError, 'immutable'):
                worker_execution.reacknowledgment(worker, '/repo', old['codex_session'])
        self.assertEqual(worker['execution']['route'], old)

    def test_completion_accounting_requires_receipt_and_archive_and_preserves_shared_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            origin = directory + '/origin.json'
            refs = Path(origin + '.workers')
            refs.mkdir()
            (refs / 'worker.json').write_text('{}')
            worker = dict(id='worker', plan_tasks=['a', 'b'], orchestration=dict(mode='managed'),
                          role_sessions={role: dict(home=directory, id=role) for role in ('planner', 'worker', 'reviewer')})
            worker['role_sessions']['reviewers'] = [worker['role_sessions'].pop('reviewer')]
            api = SimpleNamespace(read=lambda path: dict(completed=True))
            rows = [dict(id=role, requests=2, weighted=10) for role in ('planner', 'worker', 'reviewer')]
            with patch.object(worker_usage.cockpit_actions, 'worker', return_value=worker), patch.object(
                    worker_usage.codex, 'read_sessions', return_value=rows), patch.object(
                    worker_usage.plans, 'record', side_effect=lambda identity, **kw: identity), patch.object(
                    worker_usage.plans, 'verify_worker_receipt') as verify, patch.object(
                    worker_usage.cockpit_actions, 'read', return_value=dict(repo='/repo')):
                request = dict(origin=origin, worker='worker')
                self.assertEqual(worker_usage.usage(api, request)['completed_groups'], 0)
                worker['finalized'] = dict(receipt='opaque-verified-receipt')
                api.read = lambda path: dict(completed=path == 'a')
                result = worker_usage.usage(api, request)
                self.assertEqual(result['completed_groups'], 0)
                self.assertIsNone(result['per_completed_group']['weighted'])
                api.read = lambda path: dict(completed=True)
                result = worker_usage.usage(api, request)
                verify.assert_called_with(worker['finalized'], cwd='/repo')
                self.assertEqual(result['completed_groups'], 1)
                self.assertEqual(result['per_completed_group'], dict(requests=6, weighted=30))
                (refs / 'second.json').write_text('{}')
                result = worker_usage.usage(api, request)
                self.assertIsNone(result['per_completed_group']['weighted'])
                self.assertEqual(result['roles']['worker']['weighted'], 10)
                self.assertEqual(result['attribution'], 'unknown: shared Planner session')


if __name__ == '__main__':
    unittest.main()
