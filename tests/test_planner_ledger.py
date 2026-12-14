import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class PlannerLedger(unittest.TestCase):
    def test_origin_registration_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            workspace = base / 'workspace'
            workspace.mkdir()
            script = base / 'test.lua'
            script.write_text('''
vim.opt.runtimepath:prepend(vim.env.TEST_REPO .. '/deploy/nvim')
local state = require('agent_config_planner_state')
assert(state.lookup({ workspace = vim.env.TEST_WORKSPACE, adapter = 'bob', session = 'retry' }) == nil)
local register = state.register
state.register = function() error('simulated ledger write failure') end
local chat = { adapter = { name = 'bob' }, acp_connection = {
  _agent_config_workspace = vim.env.TEST_WORKSPACE, session_id = 'retry' }, _cockpit = { section_title = 'Example' } }
local progress = require('agent_config_progress')
assert(not pcall(progress.origin, chat), 'A failed ledger write must be reported')
state.register = register
progress.origin(chat)
local identity = { workspace = vim.env.TEST_WORKSPACE, adapter = 'bob', session = 'retry' }
assert(state.lookup(identity) == 'active', 'Retry must register the already-created origin')
state.set(identity, 'done')
progress.origin(chat)
assert(state.lookup(identity) == 'done', 'Opening an existing origin must preserve done')
chat.acp_connection.session_id = 'notification-retry'
state.register = function() error('simulated ledger write failure') end
local notifications = require('agent_config_worker_notifications')
assert(not pcall(notifications.origin, chat), 'Notification registration failure must be reported')
state.register = register
notifications.origin(chat)
identity.session = 'notification-retry'
assert(state.lookup(identity) == 'active', 'Notification origin registration must be retried')
vim.cmd('qa!')
''')
            env = dict(os.environ, HOME=tmp, XDG_STATE_HOME=str(base / 'state'),
                       TEST_REPO=str(ROOT), TEST_WORKSPACE=str(workspace))
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l', str(script)],
                                    env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_ledger_is_authoritative(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            workspace = str(base / 'workspace')
            Path(workspace).mkdir()
            state = base / 'state' / 'nvim' / 'agent-config' / 'cockpit'
            origins = state / 'origins'
            origins.mkdir(parents=True)
            identity = dict(workspace=workspace, adapter='bob', session='session-one')
            key = hashlib.sha256(json.dumps(list(identity.values()), separators=(',', ':')).encode()).hexdigest()
            origin = origins / (key + '.json')
            origin.write_text(json.dumps(identity))
            Path(str(origin) + '.planner-state').write_text(json.dumps(dict(identity=identity, state='active')))
            ledgers = state / 'planner-ledgers'
            ledgers.mkdir()
            old_ledger = ledgers / (hashlib.sha256(workspace.encode()).hexdigest() + '.json')
            old_ledger.write_text(json.dumps(dict(workspace=workspace, planners=[dict(adapter='bob', session='session-one', state='active')])))
            ledger = Path(workspace) / 'planner-ledger.json'
            ledger.write_text(json.dumps(dict(workspace=workspace, planners=[dict(adapter='bob', session='session-one', state='done', _comment='Example section')])))
            script = base / 'test.lua'
            script.write_text('''
vim.opt.runtimepath:prepend(vim.env.TEST_REPO .. '/deploy/nvim')
local m = require('agent_config_planner_state')
local id = {workspace=vim.env.TEST_WORKSPACE, adapter='bob', session='session-one'}
assert(m.get(id) == 'done', 'Ledger must override retained legacy sidecar')
m.set(id, 'active')
assert(m.get(id) == 'active')
local ledger = vim.env.TEST_LEDGER
local value = vim.json.decode(table.concat(vim.fn.readfile(ledger), '\\n'))
assert(value.planners[1]._comment == 'Example section', 'State changes must preserve comments')
value.planners = {}
vim.fn.writefile({vim.json.encode(value)}, ledger)
assert(not pcall(m.get, id), 'Missing entry must fail closed')
value.planners = {{adapter='bob',session='session-one',state='done'}, {adapter='bob',session='session-one',state='active'}}
vim.fn.writefile({vim.json.encode(value)}, ledger)
assert(not pcall(m.get, id), 'Duplicate entry must fail closed')
vim.cmd('qa!')
''')
            env = dict(os.environ, HOME=tmp, XDG_STATE_HOME=str(base / 'state'), TEST_REPO=str(ROOT),
                       TEST_WORKSPACE=workspace, TEST_LEDGER=str(ledger))
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l', str(script)],
                                    env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(Path(str(origin) + '.planner-state').read_text())['state'], 'active')

    def test_existing_ledger_is_migrated_without_removing_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            workspace = base / 'workspace'
            workspace.mkdir()
            cockpit = base / 'state/nvim/agent-config/cockpit'
            origins = cockpit / 'origins'
            origins.mkdir(parents=True)
            identity = dict(workspace=str(workspace), adapter='bob', session='one')
            key = hashlib.sha256(json.dumps(list(identity.values()), separators=(',', ':')).encode()).hexdigest()
            (origins / (key + '.json')).write_text(json.dumps(identity))
            ledgers = cockpit / 'planner-ledgers'
            ledgers.mkdir()
            source = ledgers / (hashlib.sha256(str(workspace).encode()).hexdigest() + '.json')
            content = json.dumps(dict(workspace=str(workspace), planners=[dict(adapter='bob', session='one', state='done')]))
            source.write_text(content)
            script = base / 'test.lua'
            script.write_text("""
vim.opt.runtimepath:prepend(vim.env.TEST_REPO .. '/deploy/nvim')
local state = require('agent_config_planner_state')
local id = {workspace=vim.env.TEST_WORKSPACE, adapter='bob', session='one'}
assert(state.get(id) == 'done')
assert(vim.fn.filereadable(vim.env.TEST_WORKSPACE .. '/planner-ledger.json') == 1, 'Workspace ledger missing')
state.set(id, 'active')
assert(state.get(id) == 'active')
vim.cmd('qa!')
""")
            env = dict(os.environ, HOME=tmp, XDG_STATE_HOME=str(base / 'state'), TEST_REPO=str(ROOT), TEST_WORKSPACE=str(workspace))
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l', str(script)],
                                    env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(source.read_text(), content)
            self.assertEqual(json.loads((workspace / 'planner-ledger.json').read_text())['planners'][0]['state'], 'active')


class PlannerCleanup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.workspace = base / 'cockpit-workspace'
        self.workspace.mkdir()
        self.origins = base / 'state/nvim/agent-config/cockpit/origins'
        self.origins.mkdir(parents=True)
        self.tasks = base / 'state/agent-config/plan-tasks'
        self.tasks.mkdir(parents=True)
        self.repo = base / 'repo'
        (self.repo / '.codex-tasks').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base), XDG_STATE_HOME=str(base / 'state'))
        self.env.pop('PLAN_FILE', None)
        planners = []
        for session in ('clean', 'action', 'task', 'worker', 'missing', 'lease', 'finished', 'closed'):
            planners.append(dict(adapter='bob', session=session,
                                 state='done' if session == 'closed' else 'active', _comment='Section ' + session))
            if session != 'missing':
                self.origin(session).write_text(json.dumps(dict(workspace=str(self.workspace), adapter='bob', session=session)))
        self.ledger = self.workspace / 'planner-ledger.json'
        self.ledger.write_text(json.dumps(dict(workspace=str(self.workspace), planners=planners)))
        Path(str(self.ledger) + '.initialized').touch()
        actions = Path(str(self.origin('action')) + '.actions')
        actions.mkdir()
        (actions / ('a' * 32 + '.json')).write_text(json.dumps(dict(
            id='a' * 32, origin=str(self.origin('action')), status='open', category='decision', request='Choose')))
        (self.tasks / ('b' * 32 + '.json')).write_text(json.dumps(dict(
            id='b' * 32, continuation_origin=str(self.origin('task')),
            progress=dict(state='pending', actor='coordinator', next='Continue', authorized=True))))
        (self.tasks / ('c' * 32 + '.json')).write_text(json.dumps(dict(
            id='c' * 32, continuation_origin=str(self.origin('finished')), completed=True)))
        for session, worker_id, finalized in (('worker', 'd' * 32, None), ('finished', 'e' * 32, dict(commit='abc'))):
            workers = Path(str(self.origin(session)) + '.workers')
            workers.mkdir()
            (workers / (worker_id + '.json')).write_text(json.dumps(dict(repo=str(self.repo), id=worker_id)))
            (self.repo / '.codex-tasks' / (worker_id + '.json')).write_text(json.dumps(dict(
                id=worker_id, ocp_origin=str(self.origin(session)), branch='feat/x',
                report=dict(state='running', summary='Working', reported_at='2026-01-01T00:00:00+00:00'),
                finalized=finalized)))
        lease = Path(str(self.origin('lease')) + '.actions')
        lease.mkdir()
        (lease / '.execution').write_text(json.dumps(dict(token='t', processes={'1': 'x'})))

    def tearDown(self):
        self.tmp.cleanup()

    def origin(self, session):
        key = json.dumps([str(self.workspace), 'bob', session], separators=(',', ':'))
        return self.origins / (hashlib.sha256(key.encode()).hexdigest() + '.json')

    def plan(self, *args):
        return subprocess.run([str(ROOT / 'bin/plan'), *args], env=self.env, capture_output=True, text=True, timeout=30)

    def test_inventory_separates_candidates_from_deferred(self):
        before = self.ledger.read_text()
        result = self.plan('planners')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['workspace'], str(self.workspace))
        rows = {row['session']: row for row in report['planners']}
        self.assertNotIn('closed', rows)
        self.assertEqual({s for s, row in rows.items() if row['candidate']}, {'clean', 'finished'})
        self.assertIn('a' * 32, json.dumps(rows['action']['deferred']))
        self.assertIn('b' * 32, json.dumps(rows['task']['deferred']))
        self.assertIn('d' * 32, json.dumps(rows['worker']['deferred']))
        self.assertIn('origin', json.dumps(rows['missing']['deferred']))
        self.assertIn('execution', json.dumps(rows['lease']['deferred']))
        self.assertTrue(rows['clean']['unknown'], 'Live cockpit state must be disclosed as unknown')
        self.assertEqual(rows['clean']['comment'], 'Section clean')
        self.assertEqual(self.ledger.read_text(), before, 'Inventory must not modify the ledger')

    def test_only_exact_finalized_worker_merge_is_historical(self):
        origin = str(self.origin('finished'))
        folder = Path(origin + '.actions')
        folder.mkdir()
        action_id, worker_id = 'a' * 32, 'e' * 32
        action_path = folder / (action_id + '.json')
        worker_path = self.repo / '.codex-tasks' / (worker_id + '.json')
        worker = json.loads(worker_path.read_text())

        def git(*args):
            return subprocess.run(['git', *args], cwd=self.repo, check=True, text=True,
                                  capture_output=True, env=self.env).stdout.strip()

        git('init', '-b', 'main')
        git('config', 'user.name', 'Test')
        git('config', 'user.email', 'test@example.org')
        git('commit', '--allow-empty', '-m', 'base')
        git('checkout', '-b', 'feature')
        (self.repo / 'change').touch()
        git('add', 'change')
        git('commit', '-m', 'feature')
        feature = git('rev-parse', 'HEAD')
        git('checkout', 'main')
        git('merge', '--squash', 'feature')
        git('commit', '-m', 'squash')
        receipt = dict(kind='git-squash', commit=git('rev-parse', 'HEAD'), feature=feature,
                       default_ref='refs/heads/main')
        worktree = str(self.repo / 'feature')
        reply = dict(target=origin, worktree=worktree, content=f'A "{worktree}"')
        action = dict(id=action_id, worker=worker_id, status='open', category='merge', origin=origin, reply=reply)
        worker.update(finalized=receipt, worktree=worktree)

        def inspect(action_record, worker_record):
            action_path.write_text(json.dumps(action_record))
            worker_path.write_text(json.dumps(worker_record))
            result = self.plan('planners')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(action_path.read_text()), action_record)
            return next(r for r in json.loads(result.stdout)['planners'] if r['origin'] == origin)

        for delivery in ({}, dict(delivery='sent')):
            row = inspect(dict(action, **delivery), worker)
            self.assertTrue(row['candidate'], row['deferred'])
            self.assertIn(action_id, ' '.join(row['evidence']))
            self.assertTrue(row['unknown'])

        for changes in (dict(origin=str(self.origin('clean'))), dict(worker='d' * 32),
                        dict(worker=None), dict(category='permission'), dict(delivery='pending'),
                        dict(reply=dict(reply, target=str(self.origin('clean')))),
                        dict(reply=dict(reply, worktree='/another'))):
            with self.subTest(changes=changes):
                self.assertFalse(inspect(dict(action, **changes), worker)['candidate'])
        for changes in (dict(ocp_origin=str(self.origin('clean'))), dict(finalized=None),
                        dict(finalized=dict(commit='abc')), dict(finalized=dict(receipt, commit=feature))):
            with self.subTest(changes=changes):
                self.assertFalse(inspect(action, dict(worker, **changes))['candidate'])
        decision = dict(action, id='b' * 32, category='decision')
        (folder / (decision['id'] + '.json')).write_text(json.dumps(decision))
        (folder / '.execution').write_text(json.dumps(dict(token='busy')))
        row = inspect(action, worker)
        self.assertFalse(row['candidate'])
        self.assertIn(decision['id'], ' '.join(row['deferred']))
        self.assertIn('execution lease held', ' '.join(row['deferred']))

    def test_only_selected_candidate_is_marked_done(self):
        result = self.plan('planner-done', 'bob', 'clean')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        value = json.loads(self.ledger.read_text())
        states = {item['session']: item['state'] for item in value['planners']}
        self.assertEqual(states['clean'], 'done')
        self.assertEqual(states['finished'], 'active', 'Unselected candidates must stay active')
        self.assertEqual(states['closed'], 'done')
        self.assertTrue(all(item['_comment'] == 'Section ' + item['session'] for item in value['planners']))
        before = self.ledger.read_text()
        for session in ('action', 'task', 'worker', 'missing', 'lease', 'closed', 'unknown'):
            result = self.plan('planner-done', 'bob', session)
            self.assertNotEqual(result.returncode, 0, session)
            self.assertEqual(self.ledger.read_text(), before, session)


if __name__ == '__main__':
    unittest.main()
