"""Isolated authoritative classification and persistent claim races, no models."""
import json
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import cockpit_actions as api
import plan_completion as plans
import work_continuation as continuation
import plan_progress


class Continuation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, XDG_STATE_HOME=str(self.root / 'state'))
        env.start()
        self.addCleanup(env.stop)
        self.origin = self.root / 'origin.json'
        self.save(self.origin, dict(workspace=str(self.root), adapter='codex', session='exact'))
        self.worker = dict(id='a'*32, branch='feat/task', ocp_origin=str(self.origin),
                           report=dict(state='completed', reported_at='one'), notifications=[dict(
                               id='b'*32, state='completed', summary='Checked', reported_at='one',
                               delivery='delivered')])
        self.save(Path(str(self.origin)+'.workers') / ('a'*32+'.json'), dict(repo=str(self.root), id='a'*32))
        self.ledger = self.root / '.codex-tasks' / ('a'*32+'.json')
        self.save(self.ledger, self.worker)

    def save(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    def call(self, action='continue', **extra):
        return continuation.command(api, action, dict(origin=str(self.origin), token="test-request", **extra))

    def task(self, **progress):
        identity = 'c'*32
        binding = self.root / 'binding.json'
        self.save(binding, dict(id=identity))
        self.worker['plan_task'] = identity
        self.save(self.ledger, self.worker)
        task = dict(id=identity, branch='refs/heads/feat/task', binding=str(binding),
                    progress=dict(state='pending', actor='coordinator', summary='Reviewed', next='Run checks'))
        task['progress'].update(progress)
        self.save(plans.record(identity), task)
        return task

    def test_question_exact_owner_scope_and_answer_lifecycle(self):
        self.worker['finalized'] = dict(commit='f'*40)
        self.save(self.ledger, self.worker)
        identity = '1'*32
        question = 'Can another tab attach to the existing plan?'
        value = self.call('continue-question', op='start', id=identity, text=question)
        self.assertEqual(value['scope'], 'answer/investigate only')
        self.assertEqual(self.call()['items'], [], 'uncertain initial delivery must not replay')
        self.call('continue-question', op='update', id=identity, state='pending', actor='coordinator', reason='Investigate next')
        self.assertEqual(self.call()['items'], [], 'progress cannot clear uncertain delivery')
        self.call('continue-question', op='delivered', id=identity)
        items = self.call()['items']
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['text'], question)
        self.assertNotIn('plan', items[0])
        other = self.root/'other.json'
        self.save(other, dict(workspace=str(self.root), adapter='codex', session='other'))
        self.assertEqual(continuation.command(api, 'continue', dict(origin=str(other)))['items'], [])
        with self.assertRaisesRegex(ValueError, 'Unknown question'):
            continuation.command(api, 'continue-question', dict(origin=str(other), id=identity,
                op='update', state='done', actor='none', reason='Not my answer'))
        for actor in ('coordinator', 'user'):
            self.call('continue-question', op='update', id=identity, state='blocked', actor=actor, reason='Need evidence')
            self.assertEqual(self.call()['items'], [])
        self.call('continue-question', op='update', id=identity, state='done', actor='none', reason='Answered with evidence')
        self.call('continue-question', op='delivered', id=identity)
        self.assertEqual(self.call()['items'], [], 'transport completion cannot reopen an answered question')

    def test_reviewed_unbound_progress_and_presentation(self):
        self.worker['notifications'][0]['review'] = dict(reported_at='one')
        self.worker['coordinator_progress'] = dict(state='pending', actor='coordinator', next='Recover completion record')
        self.save(self.ledger, self.worker)
        result = self.call()
        self.assertEqual(len(result['items']), 1)
        self.assertNotIn('plan', result['items'][0])
        self.assertEqual(result['status'][0]['reason'], 'Recover completion record')
        for state, actor in [('blocked', 'user'), ('blocked', 'worker'), ('blocked', 'coordinator'), ('done', 'none')]:
            self.worker['coordinator_progress'].update(state=state, actor=actor)
            self.save(self.ledger, self.worker)
            self.assertEqual(self.call()['items'], [])
            self.assertEqual(self.call()['status'][0]['actor'], actor)
        self.worker['coordinator_progress'].update(state='pending', actor='coordinator')
        for delivery in ('sending', 'failed', 'pending'):
            self.worker['notifications'][0]['delivery'] = delivery
            self.save(self.ledger, self.worker)
            self.assertEqual(self.call()['items'], [], 'review cannot clear uncertain notification delivery')
        self.worker['finalized'] = dict(commit='f'*40)
        self.save(self.ledger, self.worker)
        result = self.call()
        self.assertEqual(result['items'], [])
        self.assertEqual(result['status'][0]['state'], 'done')
        self.assertIn('f'*40, result['status'][0]['reason'])

    def test_delivered_review_claim_dedup_restart_and_revision(self):
        result = self.call()
        revisions = [i['revision'] for i in result['items']]
        self.assertEqual(len(revisions), 1)
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        self.assertEqual(api.command(dict(op='list', origin=str(self.origin))), [])
        self.assertFalse(self.call('continue-claim', revisions=revisions))
        self.assertTrue(self.call('continue-check', revisions=revisions))
        command = [str(ROOT/'bin/codex-delegate'), '--ocp', 'continue']
        proc = subprocess.run(command, input=json.dumps(dict(origin=str(self.origin))), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)['items'], [])
        self.worker['report']['reported_at'] = 'two'
        self.worker['notifications'][0]['reported_at'] = 'two'
        self.save(self.ledger, self.worker)
        self.assertEqual(self.call()['items'], [])
        self.assertFalse(self.call('continue-check', revisions=revisions))
        self.assertTrue(self.call('continue-release'))
        self.assertEqual(len(self.call()['items']), 1)

    def test_competing_editors_claim_once(self):
        request = dict(origin=str(self.origin), token="race", revisions=[i['revision'] for i in self.call()['items']])
        def claim():
            result = subprocess.run([str(ROOT/'bin/codex-delegate'), '--ocp', 'continue-claim'],
                                    input=json.dumps(request), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: claim(), range(2)))
        self.assertEqual(sorted(results), [False, True])

    def test_coordinator_without_worker_requires_explicit_owner_authorization(self):
        self.worker['notifications'] = []
        self.save(self.ledger, self.worker)
        identity = 'f'*32
        self.save(plans.record(identity), dict(id=identity))
        request = dict(id=identity, state='pending', actor='coordinator',
                       summary='Authorized checks remain', next='Run checks')
        plan_progress.set_progress(request)
        self.assertEqual(self.call()['items'], [])
        plan_progress.set_progress(dict(request, authorized=True, origin=str(self.origin)))
        items = self.call()['items']
        self.assertEqual([item['plan'] for item in items], [identity])
        self.assertNotIn('worker', items[0])
        # Unrelated unassociated approval must not block explicitly owned work.
        self.save(Path(str(self.origin)+'.actions') / ('e'*32+'.json'),
                  dict(origin=str(self.origin), status='open'))
        self.assertEqual(len(self.call()['items']), 1)
        other = self.root / 'other.json'
        self.save(other, dict(workspace=str(self.root), adapter='codex', session='other'))
        self.assertEqual(continuation.command(api, 'continue', dict(origin=str(other)))['items'], [])
        with self.assertRaisesRegex(ValueError, 'transferred'):
            plan_progress.set_progress(dict(request, authorized=True, origin=str(other)))
        for state, actor in [('blocked', 'coordinator'), ('running', 'worker')]:
            plan_progress.set_progress(dict(request, state=state, actor=actor))
            self.assertEqual(self.call()['items'], [])
        plan_progress.set_progress(request)
        self.assertEqual(self.call()['items'], [], 'authorization must be explicit for the next step')

    def test_bound_coordinator_without_worker_and_other_origin_are_distinct(self):
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        task = self.task()
        task['repo'] = str(self.root)
        self.save(plans.record(task['id']), task)
        plan_progress.set_progress(dict(id=task['id'], state='pending', actor='coordinator',
            summary='Authorized coordinator work', next='Run checks', authorized=True, origin=str(self.origin)))
        self.worker['notifications'] = []
        self.worker['report']['state'] = 'running'
        self.save(self.ledger, self.worker)
        self.assertEqual(self.call()['items'], [], 'explicit owner must not bypass running worker')
        del self.worker['plan_task']
        self.save(self.ledger, self.worker)
        self.assertEqual([i['plan'] for i in self.call()['items']], [task['id']])
        other = dict(self.worker, id='e'*32, plan_task=task['id'], ocp_origin='another-origin')
        self.save(self.root / '.codex-tasks' / (other['id']+'.json'), other)
        self.assertEqual(self.call()['items'], [], 'must not adopt a different origin worker')

    def test_safe_release_expiry_and_no_progress_reevaluation(self):
        revisions = [i['revision'] for i in self.call()['items']]
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        self.assertTrue(self.call('continue-release'))  # known unsent cancellation/enqueue failure
        self.assertEqual(len(self.call()['items']), 1)
        with patch.object(continuation.time, 'time', return_value=100):
            self.assertTrue(self.call('continue-claim', revisions=revisions))
        with patch.object(continuation.time, 'time', return_value=221):
            self.assertFalse(self.call('continue-start', revisions=revisions))
            self.assertEqual(len(self.call()['items']), 1)
            replacement = dict(origin=str(self.origin), token='replacement', revisions=revisions)
            self.assertTrue(continuation.command(api, 'continue-claim', replacement))
            self.assertFalse(self.call('continue-release'))
            self.assertFalse(self.call('continue-start', revisions=revisions))
            self.assertTrue(continuation.command(api, 'continue-start', replacement))
        # No automatic timeout of sending/uncertain operations, including restart.
        self.assertEqual(self.call()['items'], [])
        self.assertTrue(continuation.command(api, 'continue-release', replacement))  # successful turn
        self.assertEqual(len(self.call()['items']), 1, 'no-progress turn must allow state reevaluation')

    def test_legacy_attempts_are_not_reinterpreted_as_unsent(self):
        path = Path(str(self.origin)+'.actions') / '.continuations'
        self.save(path, [i['revision'] for i in self.call()['items']])
        self.assertEqual(self.call()['items'], [])
        self.assertIn('Legacy', self.call()['missing'][0])
        self.assertFalse(self.call('continue-release'))

    def test_delivery_uncertainty_and_existing_event_ownership(self):
        for delivery in ('pending', 'sending', 'failed'):
            self.worker['notifications'][0]['delivery'] = delivery
            self.save(self.ledger, self.worker)
            self.assertEqual(self.call()['items'], [], delivery)

    def test_blocked_completed_worker_only_and_legacy(self):
        self.worker['notifications'] = []
        self.save(self.ledger, self.worker)
        self.assertEqual(self.call()['items'], [])
        self.assertTrue(self.call()['missing'])
        for state, actor in [('blocked', 'coordinator'), ('blocked', 'worker'),
                             ('needs-decision', 'user'), ('needs-verification', 'user'), ('running', 'worker')]:
            self.task(state=state, actor=actor)
            self.assertEqual(self.call()['items'], [], (state, actor))
        task = self.task()
        self.assertEqual(len(self.call()['items']), 1)
        for key in ('merged', 'completed'):
            self.save(plans.record(task['id']), dict(task, **{key: True}))
            self.assertEqual(self.call()['items'], [])
        self.task()
        self.worker['report']['state'] = 'running'
        self.save(self.ledger, self.worker)
        self.assertEqual(self.call()['items'], [])

    def test_blocked_plan_suppresses_stale_review(self):
        self.task(state='blocked')
        self.assertEqual(self.call()['items'], [])

    def test_independent_action_and_send_time_race(self):
        action = dict(origin=str(self.origin), status='open', worker='d'*32)
        path = Path(str(self.origin)+'.actions') / ('e'*32+'.json')
        self.save(path, action)
        items = self.call()['items']
        self.assertEqual(len(items), 1)
        revisions = [i['revision'] for i in items]
        action['worker'] = self.worker['id']
        self.save(path, action)
        self.assertFalse(self.call('continue-claim', revisions=revisions))
        self.assertFalse(self.call('continue-check', revisions=revisions))
        self.assertEqual(self.call()['items'], [])

    def test_unscoped_action_reports_missing_ownership_without_blocking_bound_work(self):
        self.save(Path(str(self.origin)+'.actions') / ('e'*32+'.json'),
                  dict(origin=str(self.origin), status='open'))
        self.assertEqual(self.call()['items'], [])
        self.assertIn('association', self.call()['missing'][0])
        self.task()
        self.assertEqual(len(self.call()['items']), 1)

    def test_one_send_time_blocker_does_not_cancel_independent_review(self):
        other = dict(self.worker, id='d'*32)
        self.save(Path(str(self.origin)+'.workers') / (other['id']+'.json'),
                  dict(repo=str(self.root), id=other['id']))
        self.save(self.root / '.codex-tasks' / (other['id']+'.json'), other)
        revisions = [i['revision'] for i in self.call()['items']]
        self.assertEqual(len(revisions), 2)
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        self.save(Path(str(self.origin)+'.actions') / ('e'*32+'.json'),
                  dict(origin=str(self.origin), status='open', worker=self.worker['id']))
        self.assertTrue(self.call('continue-check', revisions=revisions))

    def test_active_worker_does_not_replay_old_review(self):
        self.worker['report']['state'] = 'running'
        self.save(self.ledger, self.worker)
        self.assertEqual(self.call()['items'], [])

    def test_review_ack_finalization_and_wrong_owner(self):
        revisions = [i['revision'] for i in self.call()['items']]
        self.worker['notifications'][0]['review'] = dict(reported_at='one')
        self.save(self.ledger, self.worker)
        self.assertFalse(self.call('continue-check', revisions=revisions))
        self.worker['finalized'] = dict(commit='f'*40)
        self.save(self.ledger, self.worker)
        self.assertEqual(self.call()['items'], [])
        self.worker['ocp_origin'] = str(self.root/'other.json')
        self.save(self.ledger, self.worker)
        with self.assertRaisesRegex(ValueError, 'association changed'):
            self.call()


if __name__ == '__main__':
    unittest.main()
