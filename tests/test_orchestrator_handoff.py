"""Durable handoff/recipient races in disposable Git repositories; no agents."""
import json
import os
from pathlib import Path
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from test_work_continuation import Continuation, ROOT, api, continuation
import orchestrator_handoff as handoff


class Handoff(unittest.TestCase):
    save = Continuation.save

    def setUp(self):
        Continuation.setUp(self)
        for args in (['init', '-q'], ['config', 'user.name', 'Fixture'],
                     ['config', 'user.email', 'fixture@example.invalid']):
            subprocess.run(['git', *args], cwd=self.root, check=True, capture_output=True)
        (self.root/'.gitignore').write_text('*\n')
        subprocess.run(['git', 'add', '-f', '.gitignore'], cwd=self.root, check=True)
        subprocess.run(['git', 'commit', '-qm', 'fixture'], cwd=self.root, check=True)
        self.task = handoff.backlog(str(self.root), 'add', 'Explicit test task')
        handoff.backlog(str(self.root), 'select', self.task)
        self.successor = self.root/'next.json'
        self.save(self.successor, dict(workspace=str(self.root), adapter='codex', session='next'))
        self.state = None
        self.call('bind-task', task=self.task)

    def call(self, op, **fields):
        request = dict(op=op, origin=str(self.origin))
        if self.state:
            request['id'] = self.state['id']
        request.update(fields)
        return handoff.command(api, request)

    def test_retired_cleanup_checks_authoritative_pending_state(self):
        self.assertFalse(self.call('cleanup-status')['eligible'])
        self.active()
        self.assertTrue(self.call('cleanup-status')['eligible'])
        folder = Path(str(self.origin) + '.actions')
        for name, value in (
            ('.execution', dict(token='live')),
            ('.continuations', dict(state='sending')),
            ('late.json', dict(origin=str(self.origin), status='open', category='merge')),
            ('.questions', {'q': dict(id='q', origin=str(self.origin), delivery='pending')}),
        ):
            with self.subTest(name=name):
                path = folder / name
                before = path.read_bytes() if path.exists() else None
                self.save(path, value)
                self.assertFalse(self.call('cleanup-status')['eligible'])
                self.assertEqual(json.loads(path.read_text()), value, 'Cleanup inspection preserves pending state')
                if before is None:
                    path.unlink()
                else:
                    path.write_bytes(before)
        self.worker['notifications'][0]['delivery'] = 'sending'
        self.save(self.ledger, self.worker)
        self.assertFalse(self.call('cleanup-status')['eligible'])
        self.worker['notifications'][0]['delivery'] = 'delivered'
        self.save(self.ledger, self.worker)
        self.assertTrue(self.call('cleanup-status')['eligible'])
        self.save(folder / '.questions', {'late': dict(id='late', origin=str(self.origin), delivery='delivered')})
        self.assertFalse(self.call('cleanup-status')['eligible'], 'Late requests were not transferred to the successor')
        self.assertFalse(self.call('cleanup-status', origin=str(self.successor))['eligible'])

    def test_unused_cleanup_without_handoff(self):
        # A never-assigned anonymous Planner is closable without retiring it.
        self.assertTrue(self.call('cleanup-status', origin=str(self.successor))['eligible'])
        folder = Path(str(self.successor) + '.actions')
        for name, value in (
            ('.execution', dict(token='uncertain')),
            ('.continuations', dict(state='sending')),
            ('wait.json', dict(origin=str(self.successor), status='open')),
            ('.recovery', dict(manual=True, latest_user=dict(id='submitted'))),
            ('.questions', {'q': dict(id='q', origin=str(self.successor), delivery='delivered')}),
        ):
            with self.subTest(name=name):
                path = folder / name
                self.save(path, value)
                self.assertFalse(self.call('cleanup-status', origin=str(self.successor))['eligible'])
                self.assertEqual(json.loads(path.read_text()), value)
                path.unlink()

    def test_completed_assigned_planner_cleanup_requires_owned_evidence(self):
        folder = Path(str(self.origin) + '.actions')
        self.save(folder / '.recovery', dict(latest_user=dict(id='submitted')))
        self.worker['finalized'] = dict(commit='f' * 40)
        self.worker['notifications'][0]['review'] = dict(reported_at='one')
        self.save(self.ledger, self.worker)
        before = self.ledger.read_bytes()
        self.assertTrue(self.call('cleanup-status')['eligible'])
        self.assertEqual(self.ledger.read_bytes(), before)
        self.worker['report']['state'] = 'running'
        self.save(self.ledger, self.worker)
        self.assertFalse(self.call('cleanup-status')['eligible'])
        self.worker['report']['state'] = 'completed'
        self.worker['notifications'][0]['delivery'] = 'sending'
        self.save(self.ledger, self.worker)
        self.assertFalse(self.call('cleanup-status')['eligible'])
        self.worker['notifications'][0]['delivery'] = 'delivered'
        self.worker['notifications'][0].pop('review')
        self.save(self.ledger, self.worker)
        self.assertFalse(self.call('cleanup-status')['eligible'])
        self.worker['notifications'][0]['review'] = dict(reported_at='one')
        self.worker.pop('finalized')
        self.save(self.ledger, self.worker)
        self.assertFalse(self.call('cleanup-status')['eligible'], 'Worker turn end is not completion')
        self.worker['finalized'] = dict(commit='f' * 40)
        Continuation.task(self, state='pending', actor='coordinator', next='Remaining work', authorized=True)
        self.assertFalse(self.call('cleanup-status')['eligible'])
        import plan_completion as plans
        task_path = plans.record('c' * 32)
        task = api.read(task_path)
        task['completed'] = True
        self.save(task_path, task)
        self.assertTrue(self.call('cleanup-status')['eligible'])
        self.save(folder / '.recovery', dict(latest_user=dict(id='submitted'), manual=True))
        self.assertFalse(self.call('cleanup-status')['eligible'])
        self.save(folder / '.recovery', dict(latest_user=dict(id='submitted')))
        task['completed'] = False
        self.save(task_path, task)
        self.worker.pop('finalized')
        self.save(self.ledger, self.worker)
        self.assertFalse(self.call('cleanup-status')['eligible'])

    def test_selection_is_scoped_to_execution_lease(self):
        selected = ['a' * 32]
        lease = self.call('acquire', plan_targets=selected)
        self.assertEqual(handoff.read_execution(str(self.origin))['plan_targets'], selected)
        with self.assertRaisesRegex(ValueError, 'Execution lease changed'):
            self.call('steer-plan-targets', token='other-turn', plan_targets=[])
        self.call('steer-plan-targets', token=lease['token'], plan_targets=selected)
        self.assertEqual(handoff.read_execution(str(self.origin))['plan_targets'], selected)
        self.call('release', token=lease['token'])
        lease = self.call('acquire')
        self.assertIsNone(lease['plan_targets'])
        self.call('release', token=lease['token'])
        with self.assertRaisesRegex(ValueError, 'Invalid submitted plan targets'):
            self.call('acquire', plan_targets='nearby-worker')
        self.assertIsNone(handoff.read_execution(str(self.origin)))

    def test_late_uninherited_action_does_not_block_managed_send(self):
        self.active()
        # A newly delegated source worker is outside the committed manifest.
        late = dict(self.worker, id='f' * 32)
        self.save(self.ledger.parent / (late['id'] + '.json'), late)
        self.save(Path(str(self.origin) + '.workers') / (late['id'] + '.json'),
                  dict(id=late['id'], repo=str(self.root)))
        self.save(Path(str(self.origin) + '.actions') / ('e' * 32 + '.json'),
                  dict(id='e' * 32, origin=str(self.origin), worker=late['id'],
                       status='open', category='manual', request='Late independent worker input'))
        result = continuation.command(api, 'continue', dict(origin=str(self.successor)))
        self.assertTrue(result['items'], 'Uninherited action suppressed Managed continuation')
        self.assertNotIn(late['id'], json.dumps(result['items']))

    def test_mixed_mode_handoff_retains_only_managed_work(self):
        detached = dict(self.worker, id='d' * 32, execution=dict(owner='worker'),
                        orchestration=dict(mode='detached', evaluation_owner='worker', reason='Internal checks'))
        self.save(self.ledger.parent / (detached['id'] + '.json'), detached)
        self.save(Path(str(self.origin) + '.workers') / (detached['id'] + '.json'),
                  dict(id=detached['id'], repo=str(self.root)))
        self.save(Path(str(self.origin) + '.actions') / ('e' * 32 + '.json'),
                  dict(id='e' * 32, origin=str(self.origin), worker=detached['id'],
                       status='open', category='manual', request='Detached human inspection'))
        self.active()
        result = continuation.command(api, 'continue', dict(origin=str(self.successor)))
        self.assertTrue(result['items'])
        self.assertNotIn(detached['id'], json.dumps(self.state['scopes']))
        self.assertNotIn(detached['id'], json.dumps(result['items']))
        self.assertEqual(json.loads((self.ledger.parent / (detached['id'] + '.json')).read_text()), detached)

    def save_note(self):
        result = subprocess.run([str(ROOT/'bin/agent-backlog'), 'save', self.task], cwd=self.root,
                                text=True, input='Goal: fixture\nOCP handoff: '+self.state['id']+'\n', capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def prepare(self):
        self.state = self.call('begin')
        self.save_note()
        self.state = self.call('saved')
        self.state = self.call('stage', successor=str(self.successor))

    def acknowledge(self):
        return self.call('acknowledge', successor=str(self.successor), digest=self.state['digest'],
                         scopes=self.state['scopes'], summary='Checked fixture goal, Git and workers; next: review assigned report')

    def active(self):
        self.prepare()
        self.acknowledge()
        return self.call('activate')

    def notices(self, action, origin=None, **fields):
        result = subprocess.run([str(ROOT/'bin/codex-delegate'), '--ocp', action], cwd=self.root,
                                input=json.dumps(dict(origin=str(origin or self.origin), **fields)),
                                text=True, capture_output=True)
        return result

    def question(self, identity='1'*32, **fields):
        request = dict(origin=str(self.origin), id=identity, **fields)
        return continuation.command(api, 'continue-question', request)

    def test_question_and_unbound_progress_keep_inherited_scope(self):
        self.question(op='start', text='Investigate selected question only')
        self.question(op='delivered')
        self.worker['notifications'][0]['review'] = dict(reported_at='one')
        self.worker['coordinator_progress'] = dict(state='pending', actor='coordinator', next='Recover completion record')
        self.save(self.ledger, self.worker)
        self.active()
        retired = continuation.command(api, 'continue', dict(origin=str(self.origin)))
        self.assertEqual(retired, dict(items=[], missing=[], status=[]))
        with self.assertRaisesRegex(ValueError, 'active question recipient'):
            self.question(op='update', state='pending', actor='coordinator', reason='Retired source')
        with self.assertRaisesRegex(ValueError, 'active question recipient'):
            self.question('2'*32, recipient=str(self.successor), op='start', text='Not inherited')
        # Simulate a late source record without granting it an inherited scope.
        path = Path(str(self.origin)+'.actions')/'.questions'
        questions = api.read(path)
        questions['2'*32] = dict(questions['1'*32], id='2'*32, text='Unassigned late question')
        self.save(path, questions)
        foreign = dict(self.worker, id='f'*32)
        self.save(Path(str(self.origin)+'.workers')/(foreign['id']+'.json'), dict(repo=str(self.root), id=foreign['id']))
        self.save(self.root/'.codex-tasks'/(foreign['id']+'.json'), foreign)
        result = continuation.command(api, 'continue', dict(origin=str(self.successor)))
        self.assertEqual([i['question'] for i in result['items'] if 'question' in i], ['1'*32])
        self.assertEqual([i['worker'] for i in result['items'] if 'worker' in i], [self.worker['id']])
        self.assertEqual({s['origin'] for s in result['status']}, {str(self.origin)})
        self.assertTrue(all(s['actor'] == 'coordinator' and s['reason'] for s in result['status']))
        question = next(i for i in result['items'] if 'question' in i)
        self.assertEqual(question['scope'], 'answer/investigate only')
        self.assertNotIn('plan', question)
        with self.assertRaisesRegex(ValueError, 'active question recipient'):
            self.question('2'*32, recipient=str(self.successor), op='update', state='done', actor='none', reason='Outside scope')
        progress = dict(state='blocked', actor='user', next='Awaiting actual user decision')
        self.assertNotEqual(self.notices('progress', worker=self.worker['id'], progress=progress).returncode, 0)
        self.assertNotEqual(self.notices('review', worker=self.worker['id'], id='b'*32,
            reported_at='one', reviewer=str(self.origin), summary='Cannot revive retired work', progress=progress).returncode, 0)
        self.assertNotEqual(self.notices('progress', recipient=str(self.successor), worker=foreign['id'], progress=progress).returncode, 0)
        updated = self.notices('progress', recipient=str(self.successor), worker=self.worker['id'], progress=progress)
        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.question(recipient=str(self.successor), op='update', state='blocked', actor='coordinator', reason='Need evidence')
        result = continuation.command(api, 'continue', dict(origin=str(self.successor)))
        self.assertTrue(result['items'], 'inherited blocked work requires owning-recipient reconciliation')
        self.assertTrue(all(i['origin'] == str(self.origin) for i in result['items']))
        self.question(recipient=str(self.successor), op='update', state='done', actor='none', reason='Answered')
        worker = api.read(self.ledger)
        worker['finalized'] = dict(commit='e'*40)
        self.save(self.ledger, worker)
        result = continuation.command(api, 'continue', dict(origin=str(self.successor)))
        self.assertEqual(result['items'], [])
        self.assertEqual(result['status'][0]['state'], 'done')
        self.assertEqual(api.read(self.ledger)['ocp_origin'], str(self.origin))

    def test_review_requires_active_scoped_recipient(self):
        self.active()
        review = dict(worker=self.worker['id'], id='b'*32, reported_at='one',
                      reviewer=str(self.successor), summary='Inspect inherited report')
        self.assertNotEqual(self.notices('review', **review).returncode, 0)
        reviewed = self.notices('review', recipient=str(self.successor), **review)
        self.assertEqual(reviewed.returncode, 0, reviewed.stderr)
        self.assertEqual(api.read(self.ledger)['ocp_origin'], str(self.origin))

    def test_question_delivery_and_progress_revisions_fence_handoff(self):
        self.question(op='start', text='Investigate first')
        with self.assertRaisesRegex(ValueError, 'Uncertain selected question'):
            self.call('begin')
        self.question(op='delivered')
        self.prepare()
        self.acknowledge()
        self.worker['coordinator_progress'] = dict(state='pending', actor='coordinator', next='Changed during staging')
        self.save(self.ledger, self.worker)
        with self.assertRaisesRegex(ValueError, 'assignments changed'):
            self.call('activate')

    def test_question_revision_fences_activation(self):
        self.question(op='start', text='Investigate first')
        self.question(op='delivered')
        self.prepare()
        self.acknowledge()
        path = Path(str(self.origin)+'.actions')/'.questions'
        questions = api.read(path)
        questions['1'*32]['reason'] = 'Changed during staging'
        self.save(path, questions)
        with self.assertRaisesRegex(ValueError, 'assignments changed'):
            self.call('activate')

    def test_two_origins_ignore_workspace_selection_and_retain_exact_note(self):
        other_task = handoff.backlog(str(self.root), 'add', 'Another conversation task')
        other = self.root/'other.json'
        self.save(other, dict(workspace=str(self.root), adapter='codex', session='other'))
        handoff.backlog(str(self.root), 'select', other_task)
        with self.assertRaisesRegex(ValueError, 'Bind an explicitly authorized'):
            self.call('begin', origin=str(other))
        self.call('bind-task', origin=str(other), task=other_task)
        with self.assertRaisesRegex(ValueError, 'Cannot replace'):
            self.call('bind-task', task=other_task)
        self.state = self.call('begin')
        self.assertEqual(self.state['task'], self.task)
        self.assertEqual(self.call('begin', origin=str(other))['task'], other_task)
        untouched = Path(handoff.backlog(str(self.root), 'path', other_task)).read_bytes()
        handoff.backlog(str(self.root), 'select', self.task)
        self.save_note()
        handoff.backlog(str(self.root), 'select', other_task)
        self.state = self.call('saved')
        self.state = self.call('stage', successor=str(self.successor))
        self.assertEqual(self.call('status', origin=str(self.successor))['task_binding'],
                         self.call('status')['task_binding'])
        self.acknowledge()
        self.call('activate')
        self.call('rearm', origin=str(self.successor))
        next_state = self.call('begin', origin=str(self.successor))
        self.assertEqual((next_state['task'], next_state['path']), (self.task, self.state['path']))
        self.assertEqual(Path(handoff.backlog(str(self.root), 'path', other_task)).read_bytes(), untouched)

    def test_note_binding_change_fails_instead_of_redirecting(self):
        self.state = self.call('begin')
        self.save_note()
        other = handoff.backlog(str(self.root), 'add', 'Unrelated note')
        path = handoff.backlog(str(self.root), 'path', other)
        before = Path(path).read_bytes()
        self.save(Path(str(self.origin)+'.actions')/'.handoff-task',
                  dict(workspace=str(self.root), task=other, path=path))
        with self.assertRaisesRegex(ValueError, 'Source shared-note binding changed'):
            self.call('saved')
        self.assertEqual(Path(path).read_bytes(), before)

    def test_saved_digest_successor_and_ack_are_required(self):
        self.state = self.call('begin')
        with self.assertRaisesRegex(ValueError, 'fresh'):
            self.call('saved')
        self.save_note()
        self.state = self.call('saved')
        with self.assertRaisesRegex(ValueError, 'distinct'):
            self.call('stage', successor=str(self.origin))
        self.state = self.call('stage', successor=str(self.successor))
        with self.assertRaisesRegex(ValueError, 'acknowledgement'):
            self.call('activate')
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            self.call('acknowledge', successor=str(self.successor), digest='wrong')
        self.acknowledge()
        Path(self.state['path']).write_text('changed')
        with self.assertRaisesRegex(ValueError, 'stale'):
            self.call('activate')
        self.call('cancel', error='changed note')
        self.assertTrue(self.call('status')['allowed'])
        self.assertFalse(self.call('status', origin=str(self.successor))['allowed'])

    def test_report_arrival_during_transition_recovers_original(self):
        self.prepare()
        self.worker['notifications'][0]['delivery'] = 'pending'
        self.save(self.ledger, self.worker)
        self.assertEqual(json.loads(self.notices('poll').stdout), [])
        self.assertEqual(json.loads(self.notices('poll', self.successor).stdout), [])
        self.acknowledge()
        with self.assertRaisesRegex(ValueError, 'notification'):
            self.call('activate')
        self.call('cancel', error='report arrived')
        self.assertEqual(len(json.loads(self.notices('poll').stdout)), 1)
        self.assertEqual(json.loads(self.notices('poll', self.successor).stdout), [])
        self.assertEqual(api.read(self.ledger)['ocp_origin'], str(self.origin))

    def test_active_recipient_claim_fencing_and_original_provenance(self):
        before = api.read(self.ledger)
        self.active()
        self.assertEqual(api.read(self.ledger), before)
        with self.assertRaisesRegex(ValueError, 'original owner before resetting'):
            self.call('acquire', origin=str(self.successor), reset=True)
        self.worker['notifications'][0]['delivery'] = 'pending'
        self.save(self.ledger, self.worker)
        self.assertEqual(json.loads(self.notices('poll').stdout), [])
        self.assertEqual(len(json.loads(self.notices('poll', self.successor).stdout)), 1)
        request = dict(worker=self.worker['id'], id='b'*32)
        self.assertNotEqual(self.notices('claim', **request).returncode, 0)
        result = self.notices('claim', recipient=str(self.successor), **request)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(self.notices('claim', recipient=str(self.successor), **request).returncode, 0)
        # Action arrival blocks new inherited work but not completion of this delivery.
        self.save(Path(str(self.origin)+'.actions')/('e'*32+'.json'),
                  dict(origin=str(self.origin), status='open', worker=self.worker['id']))
        self.assertFalse(self.call('status', origin=str(self.successor))['allowed'])
        self.assertEqual(self.notices('complete', recipient=str(self.successor), **request).returncode, 0)
        self.assertEqual(api.read(self.ledger)['ocp_origin'], str(self.origin))

    def test_continuation_reservation_fences_recovery_until_completion(self):
        self.active()
        request = dict(origin=str(self.successor), token='fixture-token')
        items = continuation.command(api, 'continue', request)['items']
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['origin'], str(self.origin))
        request['revisions'] = [items[0]['revision']]
        self.assertTrue(continuation.command(api, 'continue-claim', request))
        self.assertTrue(continuation.command(api, 'continue-start', request))
        self.assertEqual(continuation.command(api, 'continue', dict(origin=str(self.origin)))['items'], [])
        with self.assertRaisesRegex(ValueError, 'stopped'):
            self.call('recover', summary='checked')
        with self.assertRaisesRegex(ValueError, 'Continuation reservation'):
            self.call('recover', successor_stopped=True, summary='checked')
        self.assertFalse(continuation.command(api, 'continue-release', dict(request, token='other')))
        self.assertTrue(continuation.command(api, 'continue-release', request))
        self.call('recover', successor_stopped=True, summary='Stopped successor, checked Git and completed delivery')
        self.assertEqual(self.call('route', origin=str(self.successor))['origin'], str(self.origin))
        self.assertFalse(self.call('status', origin=str(self.successor))['allowed'])
        self.assertEqual(continuation.command(api, 'continue', dict(origin=str(self.successor)))['items'], [])
        self.assertEqual(len(continuation.command(api, 'continue', dict(origin=str(self.origin)))['items']), 1)

    def test_coordinator_only_scope_and_reservations(self):
        import plan_completion as plans
        identity = 'd'*32
        self.save(plans.record(identity), dict(id=identity, continuation_origin=str(self.origin),
                  progress=dict(state='pending', actor='coordinator', authorized=True, next='Inspect fixture')))
        request = dict(origin=str(self.origin), token='fixture')
        items = continuation.command(api, 'continue', request)['items']
        self.assertTrue(continuation.command(api, 'continue-claim', dict(request, revisions=[i['revision'] for i in items])))
        with self.assertRaisesRegex(ValueError, 'Continuation reservation'):
            self.call('begin')
        continuation.command(api, 'continue-release', request)
        self.active()
        late = 'e'*32
        self.save(plans.record(late), dict(id=late, continuation_origin=str(self.origin),
                  progress=dict(state='pending', actor='coordinator', authorized=True, next='Unrelated late task')))
        items = continuation.command(api, 'continue', dict(origin=str(self.successor)))['items']
        self.assertEqual([i['plan'] for i in items if 'plan' in i], [identity])
        task = api.read(plans.record(identity))
        task['continuation_origin'] = str(self.successor)
        self.save(plans.record(identity), task)
        with self.assertRaisesRegex(ValueError, 'ownership changed'):
            continuation.command(api, 'continue', dict(origin=str(self.successor)))

    def test_foreign_worker_and_actions_are_not_adopted(self):
        self.active()
        foreign = dict(self.worker, id='f'*32)
        self.save(Path(str(self.origin)+'.workers')/(foreign['id']+'.json'), dict(repo=str(self.root), id=foreign['id']))
        self.save(self.root/'.codex-tasks'/(foreign['id']+'.json'), foreign)
        items = continuation.command(api, 'continue', dict(origin=str(self.successor)))['items']
        self.assertEqual([i['worker'] for i in items], [self.worker['id']])
        self.assertFalse(self.call('status')['allowed'])

    def test_execution_claims_and_partial_persistence_fail_closed(self):
        def acquire():
            try:
                return self.call('acquire')
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: acquire(), range(2)))
        leases = [r for r in results if r]
        self.assertEqual(len(leases), 1)
        with self.assertRaisesRegex(ValueError, 'execution lease'):
            self.call('begin')
        self.call('release', token=leases[0]['token'])
        self.state = self.call('begin')
        self.save_note()
        self.state = self.call('saved')
        original = handoff.save
        def fail_source(origin, name, value):
            if origin == str(self.origin):
                raise OSError('injected source write failure')
            return original(origin, name, value)
        with patch.object(handoff, 'save', fail_source), self.assertRaises(OSError):
            self.call('stage', successor=str(self.successor))
        with self.assertRaisesRegex(ValueError, 'predecessor'):
            self.call('status', origin=str(self.successor))
        self.assertFalse(self.call('status')['allowed'])
        self.call('cancel', error='failed staging')
        self.assertTrue(self.call('status')['allowed'])

    def test_action_or_plan_revision_change_prevents_activation(self):
        Continuation.task(self)
        self.prepare()
        self.acknowledge()
        import plan_completion as plans
        path = plans.record('c'*32)
        data = api.read(path)
        data['progress']['next'] = 'Changed task meaning'
        self.save(path, data)
        with self.assertRaisesRegex(ValueError, 'assignments changed'):
            self.call('activate')

    def test_successor_rearm_and_nested_recovery(self):
        first = self.active()
        with self.assertRaisesRegex(ValueError, 'below-threshold'):
            self.call('begin', origin=str(self.successor))
        self.call('rearm', origin=str(self.successor))
        self.assertTrue(self.call('status', origin=str(self.successor))['predecessor']['rearmed'])
        source, successor = self.origin, self.successor
        self.origin = successor
        self.successor = self.root/'third.json'
        self.save(self.successor, dict(workspace=str(self.root), adapter='codex', session='third'))
        self.state = None
        self.active()
        with self.assertRaisesRegex(ValueError, 'downstream'):
            self.call('recover', origin=str(source), id=first['id'], successor_stopped=True, summary='checked')
        self.call('recover', successor_stopped=True, summary='Stopped third and checked effects')
        self.call('recover', origin=str(source), id=first['id'], successor_stopped=True, summary='Stopped second and checked effects')
        self.assertEqual(self.call('route', origin=str(self.successor))['origin'], str(source))

    def test_removed_inherited_binding_fails_closed(self):
        self.active()
        (Path(str(self.origin)+'.workers')/(self.worker['id']+'.json')).unlink()
        with self.assertRaisesRegex(ValueError, 'binding missing'):
            self.call('status', origin=str(self.successor))

    def test_inspection_keeps_uncertain_original_fenced_from_handoff(self):
        path = Path(str(self.origin) + '.actions') / '.continuations'
        self.save(path, dict(state='idle', uncertain=['unresolved-original']))
        with self.assertRaisesRegex(ValueError, 'uncertain delivery'):
            self.call('begin')

    def test_stale_note_and_pending_action_gate(self):
        action = Path(str(self.origin)+'.actions')/('e'*32+'.json')
        self.save(action, dict(origin=str(self.origin), status='open'))
        with self.assertRaisesRegex(ValueError, 'Open user actions'):
            self.call('begin')
        self.save(action, dict(origin=str(self.origin), status='resolved'))
        self.prepare()
        self.acknowledge()
        self.save(action, dict(origin=str(self.origin), status='open'))
        with self.assertRaisesRegex(ValueError, 'Open user actions'):
            self.call('activate')


if __name__ == '__main__':
    unittest.main()
