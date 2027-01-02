"""Isolated authoritative classification and persistent claim races, no models."""
import json
import hashlib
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
    def submitted(self, identity='user-one', at=100, human=True, manual=False):
        return self.call('continue-conversation', manual=manual, turn=dict(
            id=identity, input='Clean obsolete Next entries; answer my latest question',
            answer='Loading the a skill is not merge approval.', human=human, at=at))

    def cycle(self):
        state = self.call()
        revisions = [i['revision'] for i in state['items']]
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        self.assertTrue(self.call('continue-start', revisions=revisions))
        self.call('continue-release', completed=True)
        return state

    def test_analysis_once_then_actionable_followup_despite_wording_changes(self):
        self.submitted()
        self.assertEqual(self.cycle()['recovery']['mode'], 'continue')
        analysis = self.cycle()
        self.assertEqual(analysis['recovery']['mode'], 'analysis')
        self.assertIn('obsolete Next', analysis['recovery']['latest_user']['input'])
        for number in range(4):
            self.worker['coordinator_progress'] = dict(state='blocked', actor='user', next='Wording ' + str(number))
            self.save(self.ledger, self.worker)
            self.submitted('automatic-' + str(number), human=False)
            state = self.cycle()
            self.assertEqual(state['recovery']['mode'], 'followup')
            self.assertTrue(state['items'], 'no-progress analysis stranded unfinished work')
            self.assertFalse(state['finished'])
        self.submitted('user-correction')
        self.assertEqual(self.cycle()['recovery']['mode'], 'continue')
        self.assertEqual(self.cycle()['recovery']['mode'], 'analysis')

    def test_analysis_start_does_not_complete_work_or_rearm_after_failed_delivery(self):
        self.submitted()
        self.cycle()
        state = self.call()
        revisions = [i['revision'] for i in state['items']]
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        self.assertTrue(self.call('continue-start', revisions=revisions))
        self.call('continue-release', completed=False)
        state = self.call()
        self.assertEqual(state['recovery']['mode'], 'followup')
        self.assertTrue(state['items'])
        self.assertFalse(state['finished'])

    def test_stale_blocked_user_without_actions_is_reconciled(self):
        self.worker['notifications'][0]['review'] = dict(reported_at='one')
        # Use the existing review API's concrete format rather than inventing authority.
        self.worker['coordinator_progress'] = dict(state='blocked', actor='user', next='Need permission')
        self.save(self.ledger, self.worker)
        self.assertTrue(self.call()['items'])
        self.assertFalse(self.call()['finished'])

    def test_genuine_wait_quiet_new_submitted_correction_gets_one_inspection(self):
        action = api.command(dict(op='set', origin=str(self.origin), worker=self.worker['id'],
                                  title='Choose', category='decision', request='Choose A or B'))
        self.submitted(at=action['created_at'] - 1)
        for _ in range(3):
            self.assertEqual(self.call()['items'], [])
        self.submitted('later-correction', at=action['created_at'] + 1)
        self.assertEqual(self.call()['items'], [], 'normal observation must precede analysis')
        analysis = self.cycle()
        self.assertEqual(analysis['recovery']['mode'], 'analysis')
        self.assertEqual(analysis['items'][0]['scope'], 'reconcile')
        self.assertEqual(analysis['recovery']['actions'][0]['id'], action['id'])
        for _ in range(3):
            self.assertEqual(self.call()['items'], [], 'unchanged genuine wait repeatedly analyzed')
        self.assertEqual(api.command(dict(op='list', origin=str(self.origin)))[0]['id'], action['id'])

    def test_analysis_reservation_fences_new_input_and_competing_claims(self):
        self.submitted()
        self.cycle()
        revisions = [i['revision'] for i in self.call()['items']]
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        self.assertFalse(continuation.command(api, 'continue-claim', dict(
            origin=str(self.origin), token='competing-editor', revisions=revisions)))
        self.submitted('new-question')
        self.assertFalse(self.call('continue-start', revisions=revisions))
        self.call('continue-release')
        self.assertEqual(self.cycle()['recovery']['mode'], 'continue')

    def test_finished_requires_positive_owned_outcome_no_actions_or_manual_conversation(self):
        self.assertFalse(self.call()['finished'])
        self.worker['finalized'] = dict(commit='f'*40)
        self.save(self.ledger, self.worker)
        self.assertFalse(self.call()['finished'], 'unreviewed finalized report must keep tab open')
        self.worker['notifications'][0]['review'] = dict(reported_at='one')
        self.save(self.ledger, self.worker)
        self.assertFalse(self.call()['finished'], 'uncaptured historical conversation must remain open')
        self.submitted()
        self.assertTrue(self.call()['finished'])
        action = api.command(dict(op='set', origin=str(self.origin), title='Pending human work',
                                  category='decision', request='Choose the next operation'))
        self.assertFalse(self.call()['finished'])
        api.command(dict(op='resolve', origin=str(self.origin), id=action['id'], resolution='Handled'))
        self.submitted('manual-user', manual=True)
        self.assertFalse(self.call()['finished'])

    def test_finalized_worker_does_not_hide_remaining_bound_task_from_closure(self):
        self.task(state='pending', actor='coordinator', next='Remaining authorized work', authorized=True)
        self.worker['finalized'] = dict(commit='f'*40)
        self.worker['notifications'][0]['review'] = dict(reported_at='one')
        self.save(self.ledger, self.worker)
        self.submitted()
        self.assertFalse(self.call()['finished'])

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
        live = patch.object(continuation, 'working_evidence', return_value=True)
        live.start()
        self.addCleanup(live.stop)

    def save(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    def call(self, action='continue', **extra):
        if action == "continue-claim":
            extra.setdefault("editor_pid", os.getpid())
            extra.setdefault("acp_pid", os.getpid())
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

    def test_planner_window_follows_exact_pane(self):
        self.worker.update(pane='%8', pane_pid=42, tmux_server=7, report=dict(state='running'))
        self.save(self.ledger, self.worker)
        query = dict(origins=[str(self.origin)], editor_pid=os.getpid(), mode='start')
        with patch('delegate_startup.tmux') as display:
            display.return_value = '7 %8 42 ' + self.worker['id'] + ' 17'
            row, = continuation.planners(api, query)
            self.assertEqual(row['windows'], ['17'])
            self.assertTrue(row['running'])
            self.assertEqual(row['title'], 'feat/task')
            display.return_value = '7 %8 43 ' + self.worker['id'] + ' 17'
            row, = continuation.planners(api, query)
            self.assertFalse(row['windows'])
            self.assertFalse(row.get('running'))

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
        self.call('continue-question', op='update', id=identity, state='blocked', actor='coordinator', reason='Need evidence')
        self.assertEqual(len(self.call()['items']), 1)
        with self.assertRaisesRegex(ValueError, 'Action Required'):
            self.call('continue-question', op='update', id=identity, state='blocked', actor='user', reason='Need evidence')
        action = api.command(dict(op='set', origin=str(self.origin), title='Evidence',
                                  category='decision', request='Which repository contains the referenced configuration?'))
        self.call('continue-question', op='update', id=identity, state='blocked', actor='user',
                  reason='Need repository identity', actions=[action['id']])
        self.assertEqual(self.call()['items'], [])
        api.command(dict(op='resolve', origin=str(self.origin), id=action['id'], resolution='Repository supplied'))
        self.assertEqual(len(self.call()['items']), 1)
        self.call('continue-question', op='update', id=identity, state='done', actor='none', reason='Answered with evidence')
        self.call('continue-question', op='delivered', id=identity)
        self.assertEqual(self.call()['items'], [], 'transport completion cannot reopen an answered question')

    def test_research_defect_waits_on_one_unbound_implementation_permit(self):
        self.worker['finalized'] = dict(commit='f'*40)
        self.save(self.ledger, self.worker)
        identity = '2'*32
        self.call('continue-question', op='start', id=identity, text='Why does selection lose its scope?')
        self.call('continue-question', op='delivered', id=identity)
        request = dict(op='set', origin=str(self.origin), category='permission',
                       title='Preserve selected scope',
                       request='Selection drops scope. Permit preserving it; verify with python3 tests/test_scope.py -q, expected pass.',
                       reply=dict(target=str(self.origin), task='Preserve selected scope',
                                  content='Authorize implementation and verification: Preserve selected scope.'))
        action = api.command(request)
        updated = api.command(dict(request, id=action['id']))
        self.assertEqual(updated['id'], action['id'])
        self.assertEqual(len(api.command(dict(op='list', origin=str(self.origin)))), 1)
        progress = self.call('continue-question', op='update', id=identity,
                             state='blocked', actor='user', actions=[action['id']],
                             reason='Concrete defect requires implementation authorization')
        self.assertEqual(progress['actions'], [action['id']])
        self.assertFalse(progress.get('plan_targets'))
        self.assertNotIn('worker', action)
        for _ in range(2):
            self.assertEqual(self.call()['items'], [], 'open Permit must stop automatic question replay')
        api.command(dict(op='resolve', origin=str(self.origin), id=action['id'],
                         resolution='User authorized the exact scoped implementation'))
        self.assertEqual(self.call()['items'][0]['question'], identity)
        self.call('continue-question', op='update', id=identity, state='pending',
                  actor='coordinator', reason='Continue the now-authorized implementation')
        self.assertEqual(api.command(dict(op='list', origin=str(self.origin))), [])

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
            self.assertEqual(len(self.call()['items']), 0 if state == 'done' else 1)
            self.assertEqual(self.call()['status'][0]['actor'], actor)
        self.worker['coordinator_progress'].update(state='pending', actor='coordinator')
        for delivery in ('sending', 'failed', 'pending'):
            self.worker['notifications'][0]['delivery'] = delivery
            self.save(self.ledger, self.worker)
            self.assertEqual(self.call()['items'][0]['progress']['state'], 'pending')
            self.assertEqual(api.read(self.ledger)['notifications'][0]['delivery'], delivery)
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
        self.worker['finalized'] = dict(commit='f'*40)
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
                  dict(id='e'*32, category='decision', request='Select the required output format', origin=str(self.origin), status='open'))
        self.assertEqual(len(self.call()['items']), 1)
        other = self.root / 'other.json'
        self.save(other, dict(workspace=str(self.root), adapter='codex', session='other'))
        self.assertEqual(continuation.command(api, 'continue', dict(origin=str(other)))['items'], [])
        with self.assertRaisesRegex(ValueError, 'transferred'):
            plan_progress.set_progress(dict(request, authorized=True, origin=str(other)))
        for state, actor in [('blocked', 'coordinator'), ('running', 'worker')]:
            plan_progress.set_progress(dict(request, state=state, actor=actor))
            self.assertEqual(self.call()['items'][0]['scope'], 'reconcile')
        plan_progress.set_progress(request)
        self.assertEqual(self.call()['items'][0]['scope'], 'reconcile', 'missing authority permits inspection only')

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

    def test_legacy_reconciliation_is_visible_without_execution_or_adoption(self):
        self.worker['finalized'] = dict(commit='f'*40)
        self.save(self.ledger, self.worker)
        identity = '1'*32
        task = dict(id=identity, source=str(self.root/'plan.md'),
                    progress=dict(state='pending', actor='coordinator', next='Investigate'))
        self.save(plans.record(identity), task)
        result = self.call()
        self.assertEqual(result['items'], [])
        self.assertIn(identity, ' '.join(result['missing']))
        self.assertEqual(result['status'][-1]['state'], 'reconciliation')
        foreign = self.root/'foreign.json'
        self.save(foreign, dict(workspace=str(self.root/'unrelated'), adapter='codex', session='foreign'))
        self.assertEqual(continuation.command(api, 'continue', dict(origin=str(foreign)))['status'], [])
        # Even explicit legacy progress is not execution authorization.
        task['continuation_origin'] = str(self.origin)
        self.save(plans.record(identity), task)
        self.assertEqual(self.call()['items'][0]['scope'], 'reconcile')
        self.assertTrue(self.call()['missing'])
        plan_progress.set_progress(dict(id=identity, state='pending', actor='coordinator',
            summary='Verified authorization', next='Investigate', authorized=True, origin=str(self.origin)))
        items = self.call()['items']
        self.assertEqual([i['plan'] for i in items], [identity])
        revisions = [i['revision'] for i in items]
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        plan_progress.set_progress(dict(id=identity, state='blocked', actor='coordinator',
            summary='Dependency unavailable', next='Coordinator must obtain dependency result'))
        self.assertFalse(self.call('continue-start', revisions=revisions))
        self.assertTrue(self.call('continue-release'))
        other = self.root/'other.json'
        self.save(other, dict(workspace=str(self.root), adapter='codex', session='other'))
        result = continuation.command(api, 'continue', dict(origin=str(other)))
        self.assertFalse(any(i.get('plan') == identity for i in result['status']))

    def test_explicit_reconciliation_scope_delivery_repair_and_independent_work(self):
        identity = '1'*32
        self.save(plans.record(identity), dict(id=identity))
        request = dict(id=identity, state='pending', actor='coordinator',
            summary='Reconciliation assigned', next='Inspect original authorization evidence',
            authorized=True, origin=str(self.origin), scope='reconcile')
        plan_progress.set_progress(request)
        self.save(Path(str(self.origin)+'.actions') / ('e'*32+'.json'),
                  dict(id='e'*32, category='decision', request='Select the required output format', origin=str(self.origin), status='open', worker='d'*32))
        result = self.call()
        item = next(i for i in result['items'] if i.get('plan') == identity)
        self.assertEqual(item['scope'], 'reconcile')
        self.assertEqual(len(result['items']), 2, 'independent worker review still runs')
        other = self.root/'other.json'
        self.save(other, dict(workspace=str(self.root), adapter='codex', session='other'))
        self.assertEqual(continuation.command(api, 'continue', dict(origin=str(other)))['items'], [])
        with self.assertRaisesRegex(ValueError, 'transferred'):
            plan_progress.set_progress(dict(request, origin=str(other)))
        revisions = [i['revision'] for i in result['items']]
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        self.assertTrue(self.call('continue-start', revisions=revisions))
        self.assertEqual(self.call()['items'], [], 'uncertain inspection must not replay')
        self.assertTrue(self.call('continue-release'))
        plan_progress.set_progress(dict(id=identity, state='blocked', actor='coordinator',
            summary='Original evidence unavailable', next='Coordinator must obtain original conversation'))
        self.assertEqual(next(i for i in self.call()['items'] if i.get('plan') == identity)['scope'], 'reconcile')
        self.assertEqual(len(self.call()['items']), 2)
        Path(str(self.origin)+'.actions', 'e'*32+'.json').unlink()
        action = api.command(dict(op='set', origin=str(self.origin), title='Missing original evidence',
            category='manual', request='Provide the original conversation containing this task authorization', human_reason='History is private', expected='Authorization available'))
        plan_progress.set_progress(dict(id=identity, state='blocked', actor='user', summary='Original evidence needed',
            origin=str(self.origin), actions=[action['id']]))
        self.assertEqual(len(self.call()['items']), 1, 'concrete action stops repeated inspection')
        api.command(dict(op='resolve', origin=str(self.origin), id=action['id'], resolution='Original conversation supplied'))
        self.assertEqual(len(self.call()['items']), 2, 'handled action returns work to coordinator')
        # A later authorized inspection update cannot silently become execution.
        followup = dict(request)
        del followup['scope']
        plan_progress.set_progress(followup)
        self.assertEqual(next(i for i in self.call()['items'] if i.get('plan') == identity)['scope'], 'reconcile')
        plan_progress.set_progress(dict(request, scope='execute', summary='Original authority verified', next='Run checks'))
        repaired = next(i for i in self.call()['items'] if i.get('plan') == identity)
        self.assertEqual(repaired['scope'], 'execute')
        self.assertNotEqual(repaired['revision'], item['revision'])
        plan_progress.set_progress(dict(id=identity, state='withdrawn', actor='none',
            summary='User withdrew task', next='Do not resume'))
        with self.assertRaisesRegex(ValueError, 'withdrawn'):
            plan_progress.set_progress(request)
        self.assertFalse(any(i.get('plan') == identity for i in self.call()['items']))

    def test_independent_work_legacy_user_wait_dependency_and_completion(self):
        self.worker['finalized'] = dict(commit='f'*40)
        self.save(self.ledger, self.worker)
        def record(char, **values):
            task = dict(id=char*32, source=str(self.root/'plan.md'), **values)
            self.save(plans.record(task['id']), task)
            return task['id']
        legacy = record('1')
        runnable = record('2', continuation_origin=str(self.origin), progress=dict(
            state='pending', actor='coordinator', authorized=True, next='Run independent checks'))
        action = api.command(dict(op='set', origin=str(self.origin), title='Choice',
                                  category='decision', request='Choose output format'))
        waiting = record('3', continuation_origin=str(self.origin), progress=dict(
            state='needs-decision', actor='user', origin=str(self.origin), actions=[action['id']]))
        dependency = record('4', progress=dict(state='blocked', actor='worker', next='Worker must restore service'))
        ended = record('5', completed=True, progress=dict(state='pending', actor='coordinator'))
        withdrawn = record('6', progress=dict(state='withdrawn', actor='none', next='User withdrew investigation'))
        result = self.call()
        states = {i['plan']: i for i in result['status'] if 'plan' in i}
        self.assertEqual([i['plan'] for i in result['items']], [runnable])
        self.assertEqual(states[legacy]['state'], 'reconciliation')
        self.assertEqual(states[waiting]['actor'], 'user')
        self.assertEqual(states[dependency]['actor'], 'worker')
        self.assertIn('restore service', states[dependency]['reason'])
        self.assertEqual(states[ended]['state'], 'done')
        self.assertEqual(states[withdrawn]['state'], 'done')
        api.command(dict(op='resolve', origin=str(self.origin), id=action['id'], resolution='Answered'))
        result = self.call()
        states = {i['plan']: i for i in result['status'] if 'plan' in i}
        self.assertEqual(states[waiting]['state'], 'reconciliation', 'closing action is not Quit')
        self.assertEqual([i['plan'] for i in result['items']], [runnable, waiting])

    def test_malformed_records_do_not_hide_independent_work(self):
        self.worker['finalized'] = dict(commit='f'*40)
        self.save(self.ledger, self.worker)
        for char, progress in [('1', 'invalid'), ('2', dict(state='typo', actor='coordinator')),
                               ('3', dict(state='pending', actor='coordinator'))]:
            self.save(plans.record(char*32), dict(id=char*32, continuation_origin=str(self.origin), progress=progress))
        self.save(plans.record('4'*32), ['invalid task'])
        plans.record('5'*32).write_text('{broken')
        self.save(plans.record('6'*32), dict(continuation_origin=str(self.origin), progress=dict(
            state='pending', actor='coordinator', authorized=True, next='Run authorized check')))
        self.save(plans.record('7'*32), dict(id='conflicting', continuation_origin=str(self.origin)))
        result = self.call()
        self.assertEqual({i['plan'] for i in result['items']}, {c*32 for c in '12367'})
        self.assertTrue(all(i['scope'] == 'reconcile' for i in result['items'] if i['plan'] != '6'*32))
        self.assertTrue(all(any(c*32 in reason for reason in result['missing']) for c in '12345'))
        # Only the missing ID is recovered from the authoritative record key.
        repaired = json.loads(plans.record('6'*32).read_text())
        before = json.loads(plans.record('6'*32).with_suffix('.before-id-repair').read_text())
        self.assertEqual(repaired, dict(before, id='6'*32))
        self.assertNotIn('id', before)

    def test_exact_owner_corrupt_registries_get_inspection_only(self):
        ref = Path(str(self.origin)+'.workers') / ('a'*32+'.json')
        ref.write_text('{broken')
        questions = Path(str(self.origin)+'.actions') / '.questions'
        questions.parent.mkdir(exist_ok=True)
        questions.write_text('{broken')
        result = self.call()
        self.assertEqual({item['record'] for item in result['items']}, {str(ref), str(questions)})
        self.assertTrue(all(item['scope'] == 'reconcile' and 'worker' not in item and 'plan' not in item
                            for item in result['items']))
        self.assertEqual(ref.read_text(), '{broken')
        self.assertEqual(questions.read_text(), '{broken')

    def test_invalid_terminal_flags_require_reconciliation_not_completion(self):
        self.worker['finalized'] = dict(commit='f'*40)
        self.save(self.ledger, self.worker)
        for char, field in [('1', 'completed'), ('2', 'merged')]:
            self.save(plans.record(char*32), dict(id=char*32, continuation_origin=str(self.origin),
                                                **{field: 'invalid'}))
        result = self.call()
        self.assertEqual({item['plan'] for item in result['items']}, {c*32 for c in '12'})
        self.assertTrue(all(item['scope'] == 'reconcile' for item in result['items']))

    def test_running_evidence_requires_exact_identity_and_agent_process(self):
        # Exercise the actual implementation, not the default fixture liveness stub.
        worker = dict(self.worker, pane='%1', pane_pid='42', tmux_server='7')
        import importlib.util
        spec = importlib.util.spec_from_file_location('continuation_live', ROOT/'lib/work_continuation.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        thread = '11111111-1111-1111-1111-111111111111'
        worker.update(worktree=str(self.root), codex_session=dict(id=thread, home=str(self.root)))
        folder = self.root/'sessions/2026/12/05'
        folder.mkdir(parents=True)
        rollout = folder/('rollout-fixture-' + thread + '.jsonl')
        meta = json.dumps(dict(type='session_meta', payload=dict(id=thread, cwd=str(self.root)))) + '\n'
        def event(kind):
            return json.dumps(dict(type='event_msg', payload=dict(type=kind))) + '\n'
        with patch('delegate_startup.tmux', return_value='7\t' + worker['id'] + '\t42'), patch('delegate_startup.agent_process', return_value=123):
            rollout.write_text(meta + event('task_started'))
            self.assertTrue(module.working_evidence(worker))
            for terminal in ('task_complete', 'turn_aborted'):
                rollout.write_text(meta + event('task_started') + event(terminal))
                self.assertFalse(module.working_evidence(worker), 'An idle surviving process is not active execution')
            rollout.write_text(meta)
            self.assertFalse(module.working_evidence(worker), 'Missing turn evidence requires inspection')
            rollout.write_text(meta + event('task_started'))
            self.assertFalse(module.working_evidence(dict(worker, worktree='/unrelated')))
        with patch('delegate_startup.tmux', return_value='8\t' + worker['id'] + '\t42'), patch('delegate_startup.agent_process', return_value=123):
            self.assertFalse(module.working_evidence(worker))
        with patch('delegate_startup.tmux', return_value='7\t' + worker['id'] + '\t42'), patch('delegate_startup.agent_process', return_value=None):
            self.assertFalse(module.working_evidence(worker))

    def test_invalid_action_does_not_supply_user_wait_evidence(self):
        self.worker['notifications'] = []
        self.worker['coordinator_progress'] = dict(state='blocked', actor='user', next='Need input')
        self.save(self.ledger, self.worker)
        action = Path(str(self.origin)+'.actions') / ('e'*32+'.json')
        self.save(action, dict(id='e'*32, origin=str(self.origin), status='open', worker=self.worker['id']))
        result = self.call()
        self.assertTrue(any('concrete request' in reason for reason in result['missing']))
        self.assertEqual(result['items'][0]['scope'], 'reconcile')
        self.save(action, dict(id='e'*32, origin=str(self.origin), status='open', worker=self.worker['id'],
            category='manual', request='Provide the inaccessible original authorization conversation'))
        self.assertEqual(self.call()['items'], [])

    def test_unstarted_and_running_without_process_need_reconciliation(self):
        self.worker['notifications'] = []
        self.worker.pop('report')
        self.save(self.ledger, self.worker)
        with patch.object(continuation, 'working_evidence', return_value=False):
            self.assertEqual(self.call()['items'][0]['scope'], 'reconcile')
        self.worker['report'] = dict(state='running')
        self.save(self.ledger, self.worker)
        with patch.object(continuation, 'working_evidence', return_value=False):
            result = self.call()
            self.assertTrue(result['items'])
            self.assertIn('live worker evidence', str(result['status']))
        self.assertEqual(self.call()['items'], [], 'matching live worker remains tracked')
        self.assertEqual(self.call()['status'][0]['actor'], 'worker')
        # Live worker cannot hide an invalid bound task schema.
        task = self.task()
        task['progress'] = 'broken'
        self.save(plans.record(task['id']), task)
        self.assertEqual(self.call()['items'][0]['scope'], 'reconcile')

    def test_reconciliation_continues_until_explicit_outcome(self):
        self.worker['notifications'] = []
        self.save(self.ledger, self.worker)
        items = self.call()['items']
        revisions = [i['revision'] for i in items]
        self.assertEqual(items[0]['scope'], 'reconcile')
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        self.assertTrue(self.call('continue-start', revisions=revisions))
        self.assertTrue(self.call('continue-release', completed=True))
        for _ in range(3):
            result = self.call()
            self.assertEqual(result['items'], [], 'delivered unchanged reconcile evidence was resent')
            self.assertFalse(result['finished'], 'undelivered outcome must keep the work open')
        self.worker['report']['summary'] = 'New report evidence'
        self.save(self.ledger, self.worker)
        self.assertEqual(len(self.cycle()['items']), 1, 'changed evidence must be delivered again')
        self.assertEqual(self.call()['items'], [])
        self.worker['coordinator_progress'] = dict(state='pending', actor='coordinator', next='Run authorized checks')
        self.save(self.ledger, self.worker)
        for _ in range(3):
            self.assertEqual(len(self.cycle()['items']), 1, 'authorized pending work must retrigger after done')

    def test_failed_reconcile_delivery_is_resent(self):
        self.worker['notifications'] = []
        self.save(self.ledger, self.worker)
        revisions = [i['revision'] for i in self.call()['items']]
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        self.assertTrue(self.call('continue-start', revisions=revisions))
        self.assertTrue(self.call('continue-release', completed=False))
        self.assertEqual(len(self.call()['items']), 1, 'undelivered reconcile evidence was dropped')

    def test_failed_startup_worker_is_reconciled_once_and_stays_visible(self):
        # Shape of a delegate startup failure: never started, no report, no live process.
        self.worker.update(notifications=[], started_at=None, report=None)
        self.save(self.ledger, self.worker)
        with patch.object(continuation, 'working_evidence', return_value=False):
            items = self.cycle()['items']
            self.assertEqual([(i['worker'], i['scope']) for i in items], [(self.worker['id'], 'reconcile')])
            for _ in range(3):
                result = self.call()
                self.assertEqual(result['items'], [], 'never-started worker looped')
                self.assertIn(('coordinator', 'blocked', 'Worker state requires explicit review'),
                              [(s['actor'], s['state'], s['reason']) for s in result['status']])
                self.assertFalse(result['finished'])
            self.worker['startup_error'] = 'New failure evidence'
            self.save(self.ledger, self.worker)
            self.assertEqual(len(self.call()['items']), 1, 'changed evidence must surface again')

    def test_live_worker_without_terminal_report_is_a_dependency_wait(self):
        self.worker['notifications'] = []
        self.worker.pop('report')
        self.save(self.ledger, self.worker)
        result = self.call()
        self.assertEqual(result['items'], [], 'live worker without report became a reconcile item')
        self.assertEqual([(s['actor'], s['state']) for s in result['status']], [('worker', 'waiting')])
        self.assertEqual(api.command(dict(op='list', origin=str(self.origin))), [], 'checker never invents actions')

    def test_answered_research_stops_without_implementation_completion(self):
        self.worker['finalized'] = dict(commit='f'*40)
        self.save(self.ledger, self.worker)
        identity = 'd'*32
        task = dict(id=identity, continuation_origin=str(self.origin), progress=dict(
            state='running', actor='coordinator', authorized=True, summary='Investigating', next='Answer question'))
        self.save(plans.record(identity), task)
        self.assertEqual(len(self.call()['items']), 1)
        plan_progress.answer_outcome(dict(id=identity, origin=str(self.origin), research_only=True,
            answer='Verified supported path', evidence='Owning response explains inspected source and checks'))
        self.assertEqual(self.call()['items'], [])
        saved = api.read(plans.record(identity))
        self.assertNotIn('completed', saved)
        self.assertNotIn('merged', saved)
        saved['binding'] = '/implementation-binding'
        self.save(plans.record(identity), saved)
        self.assertEqual(self.call()['items'][0]['scope'], 'reconcile', 'outcome cannot hide implementation')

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
            replacement = dict(origin=str(self.origin), token='replacement', revisions=revisions, editor_pid=os.getpid(), acp_pid=os.getpid())
            self.assertTrue(continuation.command(api, 'continue-claim', replacement))
            self.assertFalse(self.call('continue-release'))
            self.assertFalse(self.call('continue-start', revisions=revisions))
            self.assertTrue(continuation.command(api, 'continue-start', replacement))
        # No automatic timeout of sending/uncertain operations, including restart.
        self.assertEqual(self.call()['items'], [])
        self.assertTrue(continuation.command(api, 'continue-release', replacement))  # successful turn
        self.assertEqual(len(self.call()['items']), 1, 'no-progress turn must allow state reevaluation')

    def test_live_editor_does_not_fence_dead_acp(self):
        from orchestrator_handoff import command as handoff
        pid = os.getpid()
        processes = {str(pid): 'editor-start', '99999999': 'dead-acp-start'}
        folder = Path(str(self.origin) + '.actions')
        for metadata in ({}, dict(editor_pid=pid, acp_pid=99999999)):
            with self.subTest(metadata=metadata):
                self.save(folder / '.continuations', dict(state='sending', token='old', revisions=[], processes=processes, **metadata))
                self.save(folder / '.execution', dict(token='old', processes=processes, **metadata))
                with patch.object(continuation, 'process_evidence', return_value={pid: (1, 'editor-start')}):
                    state = self.call(editor_pid=pid)
                    self.assertTrue(state['recovered_transport'])
                    self.assertGreater(state['pending_count'], 0)
                    self.assertTrue(state['items'])
                    self.assertFalse(state['execution_active'])
                    lease = handoff(api, dict(op='acquire', origin=str(self.origin), editor_pid=pid, acp_pid=pid))
                    self.assertNotEqual(lease['token'], 'old')
                    handoff(api, dict(op='release', origin=str(self.origin), token=lease['token']))

    def test_reservation_does_not_hide_pending_work(self):
        revisions = [i['revision'] for i in self.call()['items']]
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        self.assertTrue(self.call('continue-start', revisions=revisions))
        state = self.call()
        self.assertEqual(state['items'], [])
        self.assertGreater(state['pending_count'], 0)
        self.assertEqual(state['reservation'], 'sending')
        self.assertTrue(self.call('continue-release'))

    def test_corrupt_optional_analysis_journal_does_not_stop_execution(self):
        path = Path(str(self.origin) + '.actions') / '.recovery'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{invalid')
        for _ in range(2):
            state = self.cycle()
            self.assertTrue(state['items'])
            self.assertIn('recovery_error', state)

    def test_stopped_inspection_preserves_original_lease_on_next_poll(self):
        path = Path(str(self.origin) + '.actions') / '.execution'
        old = dict(token='original-uncertain-lease')
        self.save(path, dict(token='stopped-inspection', processes={'99999999': 'ended'}, uncertain=old))
        with patch.object(continuation, 'process_evidence', return_value={}):
            result = self.call()
        self.assertTrue(result.get('inspection'))
        self.assertEqual(result['items'][0]['execution'], old)
        self.assertEqual(api.read(path)['uncertain'], old, 'snapshot must retain original evidence')

    def test_legacy_attempts_are_not_reinterpreted_as_unsent(self):
        path = Path(str(self.origin)+'.actions') / '.continuations'
        self.save(path, [i['revision'] for i in self.call()['items']])
        original = api.read(path)
        result = self.call()
        self.assertEqual(result['items'][0]['scope'], 'reconcile')
        self.assertFalse(self.call('continue-release'))
        revisions = [i['revision'] for i in result['items']]
        self.assertTrue(self.call('continue-claim', revisions=revisions))
        self.assertTrue(self.call('continue-start', revisions=revisions))
        self.assertEqual(self.call()['items'], [], 'live inspection is serialized')
        self.assertTrue(self.call('continue-release'))
        self.assertEqual(api.read(path)['uncertain'], original)
        with self.assertRaisesRegex(ValueError, 'exact uncertainty'):
            self.call('continue-release', reconciliation=dict(digest='wrong', outcome='finished', evidence='checked'))
        digest = hashlib.sha256(json.dumps(original, sort_keys=True).encode()).hexdigest()
        self.assertTrue(self.call('continue-release', reconciliation=dict(digest=digest, outcome='finished',
            evidence='Exact session terminal response and result inspected; original operation finished')))
        self.assertEqual(api.read(path)['history'][-1]['uncertain'], original)
        self.assertNotIn('inspection', self.call())

    def test_delivery_uncertainty_and_existing_event_ownership(self):
        for delivery in ('pending', 'sending', 'failed'):
            self.worker['notifications'][0]['delivery'] = delivery
            self.save(self.ledger, self.worker)
            self.assertEqual(self.call()['items'][0]['scope'], 'reconcile', delivery)
            self.assertEqual(api.read(self.ledger)['notifications'][0]['delivery'], delivery)

    def test_blocked_completed_worker_only_and_legacy(self):
        self.worker['notifications'] = []
        self.save(self.ledger, self.worker)
        self.assertEqual(self.call()['items'][0]['scope'], 'reconcile')
        self.assertTrue(self.call()['missing'])
        for state, actor in [('blocked', 'coordinator'), ('blocked', 'worker'),
                             ('needs-decision', 'user'), ('needs-verification', 'user'), ('running', 'worker')]:
            self.task(state=state, actor=actor)
            self.assertEqual(self.call()['items'][0]['scope'], 'reconcile', (state, actor))
        task = self.task()
        self.assertEqual(len(self.call()['items']), 1)
        for key in ('merged', 'completed'):
            self.save(plans.record(task['id']), dict(task, **{key: True}))
            self.assertEqual(self.call()['items'], [])
        self.task()
        self.worker['report']['state'] = 'running'
        self.save(self.ledger, self.worker)
        self.assertEqual(self.call()['items'], [])

    def test_blocked_plan_requires_reconciliation(self):
        self.task(state='blocked')
        self.assertEqual(self.call()['items'][0]['scope'], 'reconcile')
        self.worker['notifications'][0]['delivery'] = 'failed'
        self.save(self.ledger, self.worker)
        self.assertEqual(self.call()['items'][0]['scope'], 'reconcile')
        self.assertEqual(api.read(self.ledger)['notifications'][0]['delivery'], 'failed')

    def test_independent_action_and_send_time_race(self):
        action = dict(id='e'*32, category='decision', request='Select the required output format', origin=str(self.origin), status='open', worker='d'*32)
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
                  dict(id='e'*32, category='decision', request='Select the required output format', origin=str(self.origin), status='open'))
        self.assertEqual(self.call()['items'][0]['scope'], 'reconcile')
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
                  dict(id='e'*32, category='decision', request='Select the required output format', origin=str(self.origin), status='open', worker=self.worker['id']))
        self.assertTrue(self.call('continue-check', revisions=revisions))

    def test_reselected_bound_owner_protects_active_worker_and_inspects_stall(self):
        subprocess.run(['git', 'init', '-q', '-b', 'feat/task', str(self.root)], check=True)
        # Production resolves active Workers by repository and branch.
        key = plans.registry.branch_key(self.root, self.worker['branch'])
        references = Path(str(self.origin) + '.workers')
        (references / self.ledger.name).unlink()
        self.ledger.unlink()
        self.worker['id'] = key
        self.ledger = self.ledger.with_name(key + '.json')
        self.save(references / self.ledger.name, dict(repo=str(self.root), id=key))
        task = self.task(state='running', actor='worker')
        task['repo'] = str(self.root)
        # Owner routing validates the real branch ledger, not an arbitrary fixture path.
        binding = self.root / '.git' / ('plan-task-' + hashlib.sha256(task['branch'].encode()).hexdigest() + '.json')
        self.save(binding, dict(id=task['id']))
        task['binding'] = str(binding)
        self.save(plans.record(task['id']), task)
        self.worker['report'] = dict(state='running')
        self.worker['notifications'] = []
        self.save(self.ledger, self.worker)
        owner = plans.continuation_owner(task)
        self.assertEqual(owner['origin'], str(self.origin))
        self.assertEqual(owner['plan'], task['id'])
        self.assertEqual(self.call()['items'], [], 'Reselection must not interrupt an active bound worker')
        with patch.object(continuation, 'working_evidence', return_value=False):
            result = self.call()
        self.assertEqual(result['items'][0]['scope'], 'reconcile')
        self.assertIn(task['id'], str(result))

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
        self.assertIn('association changed', ' '.join(self.call()['missing']))
        inspection = self.call()['items']
        self.assertEqual(len(inspection), 1)
        self.assertEqual(inspection[0]['scope'], 'reconcile')
        self.assertNotIn('worker', inspection[0], 'Registry inspection must not adopt the other owner worker')


if __name__ == '__main__':
    unittest.main()
