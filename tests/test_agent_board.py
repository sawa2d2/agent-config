"""Agent board integrates with the existing Plan continuation, not a second scheduler."""
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
from delegate_registry import branch_key
import agent_board as board
import cockpit_actions as api
import work_continuation as continuation
import plan_completion as plans


class AgentBoard(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, XDG_STATE_HOME=str(self.root / 'state'))
        env.start()
        self.addCleanup(env.stop)
        self.a = self.origin('a')
        self.b = self.origin('b')
        self.c = self.origin('c', workspace='other')
        self.recipient = board.identity(self.b)['id']

    def origin(self, name, workspace=None):
        path = self.root / (name + '.json')
        path.write_text(json.dumps(dict(workspace=workspace or str(self.root), adapter='codex', session=name)))
        return str(path)

    def post(self, **extra):
        return board.command(dict(origin=self.a, op='post', to=self.recipient,
                                  body='Found API contract', topic='contract', **extra))

    def call(self, action='continue', **extra):
        return continuation.command(api, action, dict(origin=self.b, token='test', **extra))

    def test_message_wakes_parked_planner_and_receipt_prevents_duplicate(self):
        self.assertFalse(self.call()['items'])
        request = dict(origin=self.a, op='post', to=self.recipient, body='Found API contract')
        result = subprocess.run([str(Path(__file__).resolve().parents[1] / 'bin/agent-task'), 'board'],
                                input=json.dumps(request), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        message = json.loads(result.stdout)
        row, = continuation.planners(api, dict(origins=[self.b], mode='tick', editor_pid=os.getpid()))
        self.assertTrue(row['actionable'])
        self.assertFalse(row['parkable'])
        item, = self.call()['items']
        self.assertEqual(item['board'], message['id'])
        self.assertEqual(item['scope'], 'board')
        args = dict(revisions=[item['revision']])
        self.assertTrue(self.call('continue-claim', **args))
        self.assertTrue(self.call('continue-start', **args))
        self.assertFalse(self.call()['items'])
        self.assertTrue(self.call('continue-release', completed=True))
        self.assertFalse(self.call()['items'])
        self.assertEqual(board.command(dict(origin=self.b, op='inbox'))[0]['delivery'], 'delivered')

    def test_uncertain_delivery_is_not_replayed_and_can_be_acknowledged(self):
        message = self.post()
        item, = self.call()['items']
        args = dict(revisions=[item['revision']])
        self.assertTrue(self.call('continue-claim', **args))
        self.assertTrue(self.call('continue-start', **args))
        self.assertTrue(self.call('continue-release', completed=False))
        self.assertFalse(self.call()['items'])
        self.assertEqual(board.command(dict(origin=self.b, op='inbox'))[0]['delivery'], 'sending')
        board.command(dict(origin=self.b, op='ack', id=message['id']))
        self.assertEqual(board.command(dict(origin=self.b, op='inbox'))[0]['delivery'], 'delivered')

    def test_board_receipt_error_does_not_retain_completed_turn_reservation(self):
        message = self.post()
        item, = self.call()['items']
        args = dict(revisions=[item['revision']])
        self.assertTrue(self.call('continue-claim', **args))
        self.assertTrue(self.call('continue-start', **args))
        with patch.object(board, 'transition', side_effect=board.sqlite3.OperationalError('database unavailable')):
            self.assertTrue(self.call('continue-release', completed=True))
        self.assertIsNone(self.call()['reservation'])
        self.assertFalse(self.call()['items'])
        self.assertEqual(board.command(dict(origin=self.b, op='inbox'))[0]['delivery'], 'sending')
        board.command(dict(origin=self.b, op='ack', id=message['id']))

    def test_workspace_search_and_reply(self):
        message = self.post()
        self.assertEqual(len(board.command(dict(origin=self.b, op='search', query='contract'))), 1)
        self.assertFalse(board.command(dict(origin=self.c, op='search', query='contract')))
        with self.assertRaises(ValueError):
            board.command(dict(origin=self.c, op='post', to=self.recipient, body='out of scope'))
        self.assertEqual(board.command(dict(origin=self.b, op='post', to=board.identity(self.a)['id'],
                                          body='Thanks', reply_to=message['id']))['reply_to'], message['id'])

    def test_detached_worker_receives_board_only_turn_after_handoff(self):
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        worker_id = branch_key(self.root, 'feature/task')
        folder = Path(self.b + '.workers')
        folder.mkdir()
        (folder / (worker_id + '.json')).write_text(json.dumps(dict(id=worker_id, repo=str(self.root))))
        ledger = self.root / '.codex-tasks'
        ledger.mkdir()
        subprocess.run(['git', 'symbolic-ref', 'HEAD', 'refs/heads/feature/task'], cwd=self.root, check=True)
        worker = dict(id=worker_id, repo=str(self.root), worktree=str(self.root), branch='feature/task', ocp_origin=self.b,
                      execution=dict(owner='worker'), report=dict(state='completed', reported_at='one'))
        (ledger / (worker_id + '.json')).write_text(json.dumps(worker))
        # Existing completed report has already been handed off; only a message
        # should justify another inspection turn.
        with api.locked(self.b) as actions:
            api.save(actions / ('.continuations-' + worker_id),
                     dict(state='idle', handoff=dict(report='one', steps={})))
        request = dict(directory=str(self.root), workspace=str(self.root), editor_pid=os.getpid())
        with patch.dict(os.environ, AGENT_CONFIG_AUTO_CONTINUE='1'), \
             patch.object(continuation.worker_execution, 'evidence', return_value=dict(state='idle', lifecycle='task_complete')), \
             patch.object(continuation.worker_execution, 'delivery_outcome', return_value='task_complete'), \
             patch.object(continuation.worker_execution, 'send') as send:
            continuation.worker_tick(api, request)
            send.assert_not_called()
            address = dict(repo=str(self.root), branch=worker['branch'])
            message = board.command(dict(origin=self.a, op='post', to=address, body='Inspect contract'))
            continuation.worker_tick(api, dict(request, paused=True))
            send.assert_not_called()
            send.side_effect = continuation.worker_execution.NotSent('buffer unavailable')
            self.assertEqual(continuation.worker_tick(api, request)[0]['state'], 'blocked')
            self.assertEqual(board.pending(self.b, worker_id)[0]['id'], message['id'])
            send.reset_mock()
            send.side_effect = None
            continuation.worker_tick(api, request)
            send.assert_called_once()
            self.assertIn('Inspect coordination messages only', send.call_args.args[1])
            self.assertIn(message['id'], send.call_args.args[1])
            continuation.worker_tick(api, request)
            send.assert_called_once()
            inbox = board.command(dict(origin=self.b, worker=address, op='inbox'))
            self.assertEqual(inbox[0]['delivery'], 'delivered')

    def test_task_registry_is_existing_ledger_and_does_not_grant_authority(self):
        task_id = '1' * 32
        source = self.root / 'plan.md'
        source.write_text('- Task <!-- agent-task:' + task_id + ' -->\n')
        record = dict(id=task_id, continuation_origin=self.b, description='Task', source=str(source),
                      progress=dict(actor='coordinator', state='pending', authorized=False))
        plans.write(plans.record(task_id), record)
        task, = board.command(dict(origin=self.a, op='tasks'))
        self.assertFalse(task['launchable'])
        record['progress']['authorized'] = True
        plans.write(plans.record(task_id), record)
        self.assertTrue(board.command(dict(origin=self.a, op='tasks'))[0]['launchable'])
        import task_dag
        plans.write(task_dag.graph_path(), dict(nodes={task_id: []}, children={}))
        dag = task_dag.report(task_dag.Graph(), self.b)['tasks'][task_id]
        view = board.command(dict(origin=self.a, op='tasks'))[0]
        self.assertEqual(view['launchable'], dag['launchable'])
        self.assertEqual(view['dependency']['state'], dag['state'])
        source.write_text('- Task without saved marker\n')
        self.assertFalse(board.command(dict(origin=self.a, op='tasks'))[0]['launchable'])
        self.assertFalse(task_dag.report(task_dag.Graph(), self.b)['tasks'][task_id]['launchable'])
        self.assertFalse(board.command(dict(origin=self.c, op='tasks')))


if __name__ == '__main__':
    unittest.main()
