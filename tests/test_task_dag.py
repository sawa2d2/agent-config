"""Real Git DAG prerequisites, ownership, scheduling and aggregate archival."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import cockpit_actions
import plan_completion as plans
import task_dag as dag
import work_continuation
import auto_integration


class TaskDAG(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        env = patch.dict(os.environ, XDG_STATE_HOME=str(self.root / 'state'),
                         GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1',
                         GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.invalid',
                         GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='test@example.invalid')
        env.start()
        self.addCleanup(env.stop)
        self.git('init', '-qb', 'main')
        self.git('commit', '--allow-empty', '-qm', 'base')
        self.source = self.root / 'plan.md'
        self.done = self.root / 'done.md'
        self.origin = str(self.root / 'origin.json')
        Path(self.origin).write_text(json.dumps(dict(workspace=str(self.root), adapter='codex', session='planner')))
        self.a, self.b, self.c, self.d = (char * 32 for char in 'abcd')
        self.source.write_text('# Target\n```agent-target\npath: ' + str(self.repo) +
                               '\nmerge: auto\nverify: true\n```\n' +
                               ''.join('- Task ' + i[0] + ' <!-- agent-task:' + i + ' -->\n'
                                       for i in (self.a, self.b, self.c, self.d)))
        for i in (self.a, self.b, self.c, self.d):
            self.save(dict(id=i, source=str(self.source), done=str(self.done), repo=str(self.repo),
                           continuation_origin=self.origin, auto_merge=['true'],
                           progress=dict(state='pending', actor='coordinator', scope='execute',
                                         authorized=True, summary='task', next='implement', actions=[])))

    def git(self, *args, cwd=None):
        return subprocess.check_output(['git', *args], cwd=cwd or self.repo, stderr=subprocess.PIPE, text=True).strip()

    def save(self, task):
        plans.write(plans.record(task['id']), task)

    def edit(self, identity, **values):
        self.save(dict(dag.load_task(identity), **values))

    def set(self, **nodes):
        return dag.command(dict(op='set', origin=self.origin, nodes=nodes, reason='Updated contract evidence'))

    def depend(self, identity):
        return [dict(id=identity, reason='Consumes prerequisite API')]

    def bind(self, identity, name, worker='f'*32):
        worktree = self.root / name
        self.git('worktree', 'add', '-b', name, str(worktree), 'main')
        plans.validate_delegation(identity, cwd=self.repo, origin=self.origin)
        plans.bind(identity, cwd=worktree, worker=worker, origin=self.origin)
        return worktree

    def merge(self, identity, worktree):
        (worktree / identity).write_text('implementation\n')
        self.git('add', identity, cwd=worktree)
        self.git('commit', '-qm', 'feature', cwd=worktree)
        feature = self.git('rev-parse', 'HEAD', cwd=worktree)
        self.git('merge', '--squash', feature)
        self.git('commit', '-qm', 'integrate')
        commit = self.git('rev-parse', 'HEAD')
        cwd = os.getcwd()
        try:
            os.chdir(self.repo)
            plans.finish_record(identity, 'refs/heads/main', commit, feature)
        finally:
            os.chdir(cwd)
        return commit

    def snapshot(self, selected=None):
        state = work_continuation.snapshot(cockpit_actions, self.origin, selected_plans=selected)
        return {item.get('plan'): item for item in state['items']}, state

    def test_diamond_blocks_launch_then_releases_on_verified_receipts(self):
        self.set(**{self.a: [], self.b: self.depend(self.a), self.c: self.depend(self.a),
                    self.d: self.depend(self.b) + self.depend(self.c)})
        self.assertEqual(dag.Graph().waves, [[self.a], [self.b, self.c], [self.d]])
        with self.assertRaisesRegex(ValueError, 'Waiting for verified'):
            plans.validate_delegation(self.b, cwd=self.repo, origin=self.origin)
        items, _ = self.snapshot()
        self.assertEqual(set(items), {self.a})
        a = self.bind(self.a, 'feature-a')
        self.assertEqual(dag.status(dag.load_task(self.b))['state'], 'waiting')
        self.merge(self.a, a)
        items, _ = self.snapshot()
        self.assertIn(self.b, items)
        self.assertIn(self.c, items)
        self.assertNotIn(self.d, items)
        b, c = self.bind(self.b, 'feature-b'), self.bind(self.c, 'feature-c')
        self.merge(self.b, b)
        self.assertEqual(dag.status(dag.load_task(self.d))['state'], 'waiting')
        self.merge(self.c, c)
        self.assertEqual(dag.status(dag.load_task(self.d))['state'], 'ready')
        self.bind(self.d, 'feature-d')

    def test_integration_dependency_starts_in_parallel_but_cannot_finish(self):
        self.set(**{self.a: [], self.b: [dict(id=self.a, reason='Agreed API', phase='integration')]})
        self.assertEqual(dag.Graph().execution_waves, [[self.a, self.b]])
        self.assertTrue({self.a, self.b}.issubset(self.snapshot()[0]))
        b = self.bind(self.b, 'parallel-b')
        cwd = os.getcwd()
        try:
            os.chdir(b)
            with self.assertRaisesRegex(ValueError, 'Waiting for verified'):
                plans.finish_binding()
            self.merge(self.a, self.bind(self.a, 'prerequisite-a'))
            with self.assertRaisesRegex(ValueError, 'not in assigned worktree'):
                plans.finish_binding()
            self.git('merge', '--ff-only', 'main', cwd=b)
            self.assertEqual(plans.finish_binding(), self.b)
        finally:
            os.chdir(cwd)

    def test_seen_conflict_evidence_identifies_owner_not_just_last_branch(self):
        import gbatch_watch
        (self.repo / 'shared').write_text('base')
        self.git('add', 'shared')
        self.git('commit', '-qm', 'shared')
        base = self.git('rev-parse', 'main')
        self.set(**{self.a: [], self.b: []})
        a, b = self.bind(self.a, 'a'), self.bind(self.b, 'b')
        for branch in (a, b):
            (branch / 'shared').write_text(branch.name)
            self.git('commit', '-qam', 'different change', cwd=branch)
        first, second = self.git('rev-parse', 'a'), self.git('rev-parse', 'b')
        lines = [f'Seen conflict: {first} b {second}', f'Seen source: main {base}',
                 f'Seen source: a {first}', f'Seen source: b {second}']
        evidence = gbatch_watch.seen_evidence(str(self.repo), self.origin, lines, 'b')
        self.assertTrue(evidence['current'])
        self.assertEqual(evidence['paths'], ['shared'])
        self.assertEqual([item['branch'] for item in evidence['overlaps']], ['a'])
        self.assertEqual({item['id'] for item in evidence['tasks']}, {self.a, self.b})
        self.set(**{self.b: [dict(id=self.a, reason='A defines shared contract', phase='integration')]})
        self.assertEqual(dag.status(dag.load_task(self.b), 'execution')['state'], 'ready')
        self.assertEqual(dag.status(dag.load_task(self.b))['state'], 'waiting')
        self.git('commit', '--allow-empty', '-qm', 'new revision', cwd=b)
        self.assertFalse(gbatch_watch.seen_evidence(str(self.repo), self.origin, lines, 'b')['current'])

    def test_cycle_rejected_atomically_and_replan_after_withdrawal(self):
        self.set(**{self.b: self.depend(self.a)})
        original = dag.graph_path().read_bytes()
        with self.assertRaisesRegex(ValueError, 'cycle'):
            self.set(**{self.a: self.depend(self.b)})
        self.assertEqual(original, dag.graph_path().read_bytes())
        self.edit(self.a, progress=dict(state='withdrawn', actor='none', next='Withdrawn'))
        items, _ = self.snapshot()
        self.assertEqual(items[self.b]['scope'], 'reconcile')
        self.set(**{self.b: []})
        self.assertEqual(dag.status(dag.load_task(self.b))['state'], 'ready')

    def test_no_success_from_report_or_unresolved_archive(self):
        self.set(**{self.b: self.depend(self.a)})
        self.edit(self.a, report=dict(state='completed'))
        self.assertEqual(dag.status(dag.load_task(self.b))['state'], 'waiting')
        self.edit(self.a, completed=True, manual_completion=True, outcome='ended_unresolved')
        self.assertEqual(dag.status(dag.load_task(self.b))['state'], 'replan')

    def test_stale_worktree_rejected_even_after_dependency_integrates(self):
        self.set(**{self.b: self.depend(self.a)})
        old = self.root / 'old'
        self.git('worktree', 'add', '-b', 'old', str(old), 'main')
        self.merge(self.a, self.bind(self.a, 'a'))
        with self.assertRaisesRegex(ValueError, 'not in assigned worktree'):
            plans.bind(self.b, cwd=old)
        self.git('merge', '--ff-only', 'main', cwd=old)
        plans.bind(self.b, cwd=old)

    def test_discovered_dependency_after_binding_is_fenced_by_finalization_lock(self):
        branch = self.bind(self.b, 'existing')
        lock = self.repo / '.git/gfinish.lock'
        lock.mkdir()
        try:
            with self.assertRaisesRegex(ValueError, 'finalizing'):
                self.set(**{self.b: self.depend(self.a)})
        finally:
            lock.rmdir()
        self.set(**{self.b: self.depend(self.a)})
        cwd = os.getcwd()
        try:
            os.chdir(branch)
            with self.assertRaisesRegex(ValueError, 'Waiting for verified'):
                plans.finish_binding()
            self.merge(self.a, self.bind(self.a, 'dependency'))
            with self.assertRaisesRegex(ValueError, 'not in assigned worktree'):
                plans.finish_binding()
            self.git('merge', '--ff-only', 'main', cwd=branch)
            self.assertEqual(plans.finish_binding(), self.b)
        finally:
            os.chdir(cwd)

    def test_transferred_worker_waits_then_resumes_on_next_poll(self):
        self.bind(self.b, 'worker')
        self.set(**{self.b: self.depend(self.a)})
        self.edit(self.b, progress=dict(state='pending', actor='worker', next='Implement', summary='Assigned'))
        worker_id = 'e' * 32
        ref = Path(self.origin + '.workers') / (worker_id + '.json')
        ref.parent.mkdir()
        ref.write_text('{}')
        worker = dict(id=worker_id, branch='worker', plan_tasks=[self.b], report=dict(state='running'))
        request = dict(directory=str(self.root), workspace=str(self.root), editor_pid=os.getpid())
        with patch.dict(os.environ, AGENT_CONFIG_AUTO_CONTINUE='1'), \
             patch.object(cockpit_actions, 'worker', return_value=worker), \
             patch.object(plans, 'continuation_owner', return_value=dict(origin=self.origin)), \
             patch.object(work_continuation.worker_execution, 'transferred', return_value=True), \
             patch.object(work_continuation.worker_execution, 'evidence', return_value=dict(state='idle')), \
             patch.object(work_continuation.worker_execution, 'send') as send:
            state = work_continuation.worker_tick(cockpit_actions, request)
            self.assertEqual(state[0]['state'], 'waiting')
            send.assert_not_called()
            self.merge(self.a, self.bind(self.a, 'prerequisite'))
            state = work_continuation.worker_tick(cockpit_actions, request)
            self.assertEqual(state[0]['state'], 'sent')
            send.assert_called_once()
            self.assertIn('verified default', send.call_args.args[1])

    def test_many_detached_workers_and_on_demand_coordinator(self):
        # One durable origin owns independent assignments; no live Planner
        # process/ACP is required to send to their exact idle routes.
        workers = {}
        for identity, worker_id, branch in ((self.a, 'e'*32, 'one'), (self.b, 'f'*32, 'two')):
            self.bind(identity, branch, worker=worker_id)
            self.edit(identity, progress=dict(state='pending', actor='worker', next='Implement', summary='Assigned'))
            worker = dict(id=worker_id, branch=branch, plan_tasks=[identity], ocp_origin=self.origin,
                          execution=dict(owner='worker'), report=dict(state='running'))
            workers[worker_id] = worker
            registry = Path(self.origin + '.workers') / (worker_id + '.json')
            registry.parent.mkdir(exist_ok=True)
            registry.write_text(json.dumps(dict(id=worker_id, repo=str(self.repo))))
            ledger = self.repo / '.codex-tasks' / (worker_id + '.json')
            ledger.parent.mkdir(exist_ok=True)
            ledger.write_text(json.dumps(worker))
        for identity in (self.c, self.d):
            self.edit(identity, progress=dict(state='withdrawn', actor='none', summary='Not selected', next='No work'))
        query = dict(origins=[self.origin], editor_pid=os.getpid(), mode='tick')
        request = dict(directory=str(self.root), workspace=str(self.root), editor_pid=os.getpid())
        with patch.dict(os.environ, AGENT_CONFIG_AUTO_CONTINUE='1'), \
             patch.object(work_continuation.worker_execution, 'evidence', return_value=dict(state='idle', offset=0)), \
             patch.object(work_continuation.worker_execution, 'send') as send:
            row, = work_continuation.planners(cockpit_actions, query)
            self.assertFalse(row.get('actionable'), work_continuation.command(cockpit_actions, 'continue', dict(origin=self.origin)))
            self.assertTrue(row.get('parkable'))
            result = work_continuation.worker_tick(cockpit_actions, request)
            self.assertEqual({r['worker'] for r in result if r['state'] == 'sent'}, set(workers))
            self.assertEqual(send.call_count, 2)
            # The next clock tick cannot duplicate uncertain sends.
            result = work_continuation.worker_tick(cockpit_actions, request)
            self.assertEqual({r['worker'] for r in result if r['state'] == 'waiting'}, set(workers))
            self.assertEqual(send.call_count, 2)
            # Coordinator-owned reconciliation must not disappear just because
            # implementation belongs to a transferred Worker.
            self.edit(self.a, progress=dict(state='pending', actor='coordinator', authorized=True,
                                            scope='reconcile', summary='Contract collision', next='Revise DAG'))
            row, = work_continuation.planners(cockpit_actions, query)
            self.assertTrue(row.get('actionable'))
            self.assertFalse(row.get('parkable'))
            items, _ = self.snapshot()
            self.assertEqual(items[self.a]['scope'], 'reconcile')
            self.assertNotIn(self.b, items)

    def test_expand_real_squashes_archive_only_root_and_keep_selection_scope(self):
        tasks = [dict(key='api', description='Implement API'),
                 dict(key='consumer', description='Implement consumer', dependencies=[
                     dict(id='api', reason='Compile against API')])]
        result = dag.command(dict(op='expand', origin=self.origin, parent=self.a, tasks=tasks))
        first, second = result['tasks'][self.a]['children']
        self.assertEqual(set(self.snapshot([self.a])[0]), {first})
        self.assertTrue(dag.selected_by(first, [self.a], self.origin))
        self.assertFalse(dag.selected_by(first, [self.b], self.origin))
        with self.assertRaises(ValueError):
            plans.validate_delegation(self.a, cwd=self.repo, origin=self.origin)
        with self.assertRaises(ValueError):
            plans.validate_delegation(first, cwd=self.repo, origin='other')
        with self.assertRaises(ValueError):
            plans.complete_one(self.a)
        self.assertEqual(auto_integration.policy(dag.load_task(first)), ['true'])
        one = self.bind(first, 'one')
        self.merge(first, one)
        plans.complete_one(first)
        self.assertFalse(self.done.exists())
        self.assertEqual(set(self.snapshot([self.a])[0]), {second})
        two = self.bind(second, 'two')
        self.merge(second, two)
        plans.complete_one(second)
        self.assertEqual(set(self.snapshot([self.a])[0]), {self.a})
        plans.complete(self.a)
        self.assertTrue(dag.load_task(self.a)['completed'])
        self.assertEqual(dag.status(dag.load_task(self.a))['state'], 'satisfied')
        self.assertEqual(self.done.read_text().count('agent-task:'), 1)
        self.assertNotIn(first, self.done.read_text())
        self.assertNotIn(self.a, self.source.read_text())
        plans.complete(self.a)
        self.assertEqual(self.done.read_text().count('agent-task:'), 1)

    def test_expansion_rejects_cycle_and_unapproved_scope(self):
        with self.assertRaisesRegex(ValueError, 'cycle'):
            dag.command(dict(op='expand', origin=self.origin, parent=self.a, tasks=[
                dict(key='a', description='API', dependencies=[dict(id='b', reason='B')]),
                dict(key='b', description='B', dependencies=[dict(id='a', reason='A')])]))
        self.assertEqual(len(list(plans.state().glob('*.json'))), 4)
        self.edit(self.a, progress=dict(actor='coordinator', state='pending', next='inspect',
                                        authorized=True, scope='reconcile'))
        with self.assertRaisesRegex(ValueError, 'authorized coordinator execution'):
            self.set(**{self.a: []})

    def test_rewritten_prerequisite_receipt_blocks_dependent(self):
        self.set(**{self.b: self.depend(self.a)})
        base = self.git('rev-parse', 'main')
        self.merge(self.a, self.bind(self.a, 'a'))
        self.git('reset', '--hard', base)
        self.assertEqual(dag.status(dag.load_task(self.b))['state'], 'replan')


if __name__ == '__main__':
    unittest.main()
