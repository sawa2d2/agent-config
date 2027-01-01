import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import plan_completion as plans
import plan_progress as progress
import cockpit_actions


class Progress(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, XDG_STATE_HOME=str(self.root / 'state'))
        self.env.start()
        self.addCleanup(self.env.stop)
        self.identity = 'a' * 32
        self.source = self.root / 'plan.md'
        self.original = '- first <!-- agent-task:' + self.identity + ' -->\n  user details\n- neighbor <!-- agent-task:' + 'b' * 32 + ' -->\n'
        self.source.write_text(self.original)
        plans.write(plans.record(self.identity), dict(id=self.identity, source=str(self.source)))
        self.origin = self.root / 'origin.json'
        self.origin.write_text(json.dumps(dict(workspace=str(self.root), adapter='codex', session='discussion')))

    def set(self, **values):
        request = dict(id=self.identity, state='running', actor='coordinator', summary='Tests passed', next='Review results')
        request.update(values)
        return progress.set_progress(request)

    def project(self, text=None):
        return progress.project(dict(id=self.identity, plan=self.original if text is None else text))

    def action(self, **values):
        request = dict(op='set', origin=str(self.origin), title='Exact task', category='verification', request='Run preview; expect export button')
        request.update(values)
        return cockpit_actions.command(request)

    def test_explicit_continuation_authorization(self):
        for extra in (dict(authorized=True), dict(authorized=False),
                      dict(authorized=True, origin=str(self.origin), actor='worker')):
            with self.assertRaises(ValueError):
                self.set(**extra)
        data = self.set(authorized=True, origin=str(self.origin))
        self.assertEqual(data['continuation_origin'], str(self.origin))
        self.assertTrue(data['progress']['authorized'])
        self.assertNotIn('binding', data)
        data = self.set()
        self.assertNotIn('authorized', data['progress'])
        self.assertEqual(data['continuation_origin'], str(self.origin))

    def test_reconciliation_scope_requires_explicit_authority_and_preserves_history(self):
        original = self.set()
        for values in (dict(scope='reconcile'), dict(scope='typo', authorized=True, origin=str(self.origin)),
                       dict(scope=None, authorized=True, origin=str(self.origin))):
            with self.assertRaises(ValueError):
                self.set(**values)
        data = self.set(scope='reconcile', authorized=True, origin=str(self.origin))
        self.assertEqual(data['progress']['scope'], 'reconcile')
        self.assertEqual(data['progress_history'][0]['progress'], original['progress'])
        self.assertNotIn('binding', data)
        data = self.set(state='blocked', next='Coordinator needs the original transcript')
        self.assertEqual(data['progress']['scope'], 'reconcile')
        self.assertNotIn('authorized', data['progress'])
        data = self.set(authorized=True, origin=str(self.origin))
        self.assertEqual(data['progress']['scope'], 'reconcile')
        data = self.set(scope='execute', authorized=True, origin=str(self.origin))
        self.assertEqual(data['progress']['scope'], 'execute')

    def test_explicit_repair_of_invalid_progress_retains_original_evidence(self):
        data = self.set(authorized=True, origin=str(self.origin), scope='execute')
        data['progress'] = 'broken schema'
        plans.write(plans.record(self.identity), data)
        repaired = self.set(authorized=True, origin=str(self.origin), scope='execute')
        self.assertEqual(repaired['progress']['scope'], 'execute')
        self.assertIn('broken schema', [row['progress'] for row in repaired['progress_history']])
        self.assertEqual(repaired['continuation_origin'], str(self.origin))
        self.assertNotIn('completed', repaired)

    def test_answer_outcome_is_explicit_read_only_and_never_finalizes(self):
        original = self.set(authorized=True, origin=str(self.origin))
        request = dict(id=self.identity, origin=str(self.origin), research_only=True,
                       answer='The existing cockpit supports separate tabs.',
                       evidence='Owning conversation response with inspected file paths')
        for changes in (dict(research_only=False), dict(origin=str(self.root/'other.json')), dict(evidence='')):
            with self.assertRaises((ValueError, FileNotFoundError)):
                progress.answer_outcome(dict(request, **changes))
        data = dict(original, binding='/fixture/implementation-binding', branch='refs/heads/implementation')
        plans.write(plans.record(self.identity), data)
        with self.assertRaisesRegex(ValueError, 'implementation'):
            progress.answer_outcome(request)
        plans.write(plans.record(self.identity), original)
        data = progress.answer_outcome(request)
        self.assertEqual(progress.progress(data)['state'], 'answered')
        self.assertEqual(data['progress'], original['progress'])
        self.assertNotIn('completed', data)
        self.assertNotIn('merged', data)
        self.assertEqual(self.source.read_text(), self.original)
        self.assertIn('Progress: answered', self.project())
        with self.assertRaisesRegex(ValueError, 'explicit authorization'):
            self.set()
        data = self.set(authorized=True, origin=str(self.origin))
        self.assertNotIn('answer_outcome', data)
        self.assertEqual(len(data['answer_history']), 1)

    def research_request(self):
        self.set(authorized=True, origin=str(self.origin))
        progress.answer_outcome(dict(id=self.identity, origin=str(self.origin), research_only=True,
                                     answer='Existing behavior is sufficient.', evidence='Response in owning conversation'))
        data = json.loads(plans.record(self.identity).read_text())
        data['done'] = str(self.root / 'done.md')
        plans.write(plans.record(self.identity), data)
        return dict(id=self.identity, origin=str(self.origin), no_development=True,
                    user_request='No development needed; close this exact selected task.')

    def close_research(self, request):
        return subprocess.run([str(ROOT / 'bin/agent-task'), 'close-research'], input=json.dumps(request),
                              capture_output=True, text=True, timeout=20, env=dict(os.environ,
                              PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH']))

    def test_research_close_requires_exact_authorized_unbound_answer(self):
        request = self.research_request()
        original = json.loads(plans.record(self.identity).read_text())
        (self.root / 'other.json').write_text(self.origin.read_text())
        for changes in (dict(no_development=False), dict(user_request=''), dict(origin=''),
                        dict(origin=str(self.root / 'other.json')), dict(id='ambiguous')):
            result = self.close_research(dict(request, **changes))
            self.assertNotEqual(result.returncode, 0)
        for field, value in (('binding', '/binding'), ('branch', 'refs/heads/work'),
                             ('bound_ids', [self.identity]), ('merged', True), ('receipt', {'commit': 'abc'}),
                             ('completed', True), ('pr', {'id': 1}), ('id', 'b' * 32), ('answer_outcome', None),
                             ('progress', {'actor': 'coordinator', 'authorized': False})):
            plans.write(plans.record(self.identity), dict(original, **{field: value}))
            self.assertNotEqual(self.close_research(request).returncode, 0, field)
        plans.write(plans.record(self.identity), original)
        result = self.close_research(request)
        self.assertIn('owning editor unavailable', result.stdout)
        self.assertEqual(self.source.read_text(), self.original)
        self.assertFalse((self.root / 'done.md').exists())
        self.assertNotIn('completed', json.loads(plans.record(self.identity).read_text()))

    def test_research_close_editor_roundtrip_and_retry(self):
        request = self.research_request()
        server = self.root / 'editor.sock'
        env = dict(os.environ, PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH'])
        editor = subprocess.Popen(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '--listen', str(server),
                                   '--cmd', 'set runtimepath^=' + str(ROOT / 'deploy/nvim')],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
        def lua(code):
            result = subprocess.run(['nvim', '--server', str(server), '--remote-expr',
                                     'luaeval(' + json.dumps(code) + ')'], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()
        try:
            for _ in range(100):
                if server.exists():
                    break
                time.sleep(.01)
            data = json.loads(plans.record(self.identity).read_text())
            data['server'] = str(server)
            plans.write(plans.record(self.identity), data)
            lua('vim.cmd("edit " .. ' + json.dumps(str(self.source)) + ')')
            lua("vim.api.nvim_buf_set_lines(0, 2, 3, false, {'- neighbor unsaved'})")
            before_live = lua("vim.json.encode(vim.api.nvim_buf_get_lines(0, 0, -1, false))")
            result = self.close_research(request)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('unsaved edits', result.stdout)
            self.assertEqual(self.source.read_text(), self.original)
            self.assertEqual(lua("vim.json.encode(vim.api.nvim_buf_get_lines(0, 0, -1, false))"), before_live)
            self.assertFalse((self.root / 'done.md').exists())
            lua("vim.cmd('write')")
            # Answers alone never archive; the explicit close is separate.
            self.assertIn(self.identity, self.source.read_text())
            self.assertFalse((self.root / 'done.md').exists())
            lua("vim.api.nvim_buf_set_lines(0, -1, -1, false, {'- duplicate <!-- agent-task:" + self.identity + " -->'})")
            lua("vim.cmd('write')")
            result = self.close_research(request)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('duplicate task identity', result.stdout)
            lua('vim.api.nvim_buf_set_lines(0, -2, -1, false, {})')
            lua("vim.cmd('write')")
            event = lua("vim.api.nvim_create_autocmd('BufWritePre', {buffer=0, callback=function() error('fixture write failure') end})")
            result = self.close_research(request)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('fixture write failure', result.stdout)
            self.assertNotIn('completed', json.loads(plans.record(self.identity).read_text()))
            self.assertEqual((self.root / 'done.md').read_text().count(self.identity), 1)
            lua('vim.api.nvim_del_autocmd(' + event + ')')
            lua("vim.cmd('write')")
            for _ in range(2):
                result = self.close_research(request)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(self.source.read_text(), '- neighbor unsaved\n')
            archived = (self.root / 'done.md').read_text()
            self.assertEqual(archived.count(self.identity), 1)
            self.assertIn('  user details', archived)
            self.assertNotIn('neighbor', archived)
            data = json.loads(plans.record(self.identity).read_text())
            self.assertTrue(data['completed'])
            self.assertNotIn('merged', data)
            self.assertNotIn('binding', data)
            self.assertEqual(data['research_closure']['user_request'], request['user_request'])
            self.assertEqual(progress.progress(data)['state'], 'done')
            self.assertNotEqual(self.close_research(dict(request, user_request='Different request')).returncode, 0)
            # A research closure is never a Git finalization receipt.
            with self.assertRaisesRegex(ValueError, 'verified merge receipt'):
                plans.complete(self.identity)
            snapshots = list((self.root / 'state/agent-config/plan-tasks/editor-snapshots').glob('*/before.json'))
            self.assertTrue(any('neighbor unsaved' in json.loads(p.read_text())['plan']['buffer'] for p in snapshots))
        finally:
            editor.terminate()
            editor.communicate(timeout=5)

    def test_withdrawal_is_explicit_and_does_not_finalize_or_archive(self):
        data = self.set(state='withdrawn', actor='none', summary='User withdrew investigation',
                        next='Do not resume without a new request')
        self.assertNotIn('completed', data)
        self.assertNotIn('merged', data)
        self.assertIn('Progress: withdrawn', self.project())
        self.assertEqual(self.source.read_text(), self.original)
        for values in (dict(state='withdrawn'), dict(actor='none'),
                       dict(state='withdrawn', actor='none', authorized=True, origin=str(self.origin))):
            with self.assertRaises(ValueError):
                self.set(**values)

    def test_identity_roundtrip_and_neighbors(self):
        self.assertEqual(self.project(), self.original)
        self.set()
        projected = self.project()
        self.assertIn('Next: coordinator — Review results', projected)
        self.assertIn('  user details\n- neighbor <!-- agent-task:' + 'b' * 32 + ' -->\n', projected)
        selected = plans.selection(dict(source=str(self.source), lines=projected.splitlines(), start=[1, 0], end=[1, 0], kind='line'), self.root, set())
        self.assertEqual(selected['id'], self.identity)
        metadata = json.loads(progress.PROJECTION.fullmatch(projected.splitlines()[1])[2])
        self.assertEqual((metadata['id'], metadata['state'], metadata['actor'], metadata['actions']), (self.identity, 'running', 'coordinator', []))
        self.assertEqual(self.project(projected), projected)
        self.set(state='blocked', next='Diagnose CI failure')
        updated = self.project(projected)
        self.assertIn('Next: coordinator — Diagnose CI failure', updated)
        with self.assertRaisesRegex(ValueError, 'edited'):
            self.project(projected.replace('Tests passed', 'User correction'))
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            self.project(self.original + self.original)
        remaining, done = plans.move(updated, '', self.identity)
        self.assertEqual(remaining, self.original.split('  user details\n')[1])
        self.assertIn('agent-task:' + self.identity, done)

    def test_actions_updates_resolutions_and_no_synthetic_approval(self):
        for state in ('pending', 'running', 'blocked'):
            self.set(state=state)
            self.project()
        self.assertEqual(cockpit_actions.command(dict(op='list', origin=str(self.origin))), [])
        for state in ('pending', 'running', 'needs-decision', 'needs-verification', 'done'):
            with self.assertRaises(ValueError):
                self.set(state=state, actor='user')
        item = self.action()
        self.set(state='needs-verification', actor='user', actions=[item['id']], origin=str(self.origin))
        projected = self.project()
        self.assertIn('Next: user — ' + item['request'], projected)
        self.assertIn(item['id'], projected)
        item = self.action(id=item['id'], request='Run updated preview; expect CSV')
        self.assertIn(item['request'], self.project(projected))
        self.action(id=item['id'], request='Run command one\nRun command two; expect CSV')
        self.assertIn('Run command one<br>Run command two; expect CSV', self.project(projected))
        with self.assertRaisesRegex(ValueError, 'category differ'):
            self.set(state='needs-decision', actor='user', actions=[item['id']], origin=str(self.origin))
        self.action(op='resolve', id=item['id'], resolution='Verified CSV')
        with self.assertRaisesRegex(ValueError, 'no longer open'):
            self.project(projected)
        self.set()
        self.assertIn('Next: coordinator', self.project(projected))
        decision = self.action(category='decision', request='Choose CSV or JSON')
        self.set(state='needs-decision', actor='user', actions=[decision['id']], origin=str(self.origin))
        self.assertIn('Choose CSV or JSON', self.project())
        self.set(state='blocked', actor='user', actions=[decision['id']], origin=str(self.origin))
        self.assertIn('Progress: blocked', self.project())

    def test_manual_uses_existing_user_blocked_lifecycle(self):
        item = self.action(category='manual', request='Save the plan buffer; report when saved.', human_reason='Only your editor has the draft', expected='Draft saved')
        self.set(state='blocked', actor='user', actions=[item['id']], origin=str(self.origin))
        projected = self.project()
        self.assertIn('Next: user — ' + item['request'].replace('\n', '<br>'), projected)
        for state in ('needs-decision', 'needs-verification'):
            with self.assertRaisesRegex(ValueError, 'category differ'):
                self.set(state=state, actor='user', actions=[item['id']], origin=str(self.origin))
        self.action(op='resolve', id=item['id'], resolution='User saved plan')
        with self.assertRaisesRegex(ValueError, 'no longer open'):
            self.project(projected)
        self.set()
        self.assertIn('Next: coordinator', self.project(projected))
        self.assertNotIn('completed', json.loads(plans.record(self.identity).read_text()))

    def test_wrong_worker_and_no_inferred_done(self):
        worker = 'c' * 32
        ledger = self.root / '.codex-tasks'
        ledger.mkdir()
        refs = Path(str(self.origin) + '.workers')
        refs.mkdir()
        (refs / (worker + '.json')).write_text(json.dumps(dict(id=worker, repo=str(self.root))))
        path = ledger / (worker + '.json')
        data = dict(id=worker, ocp_origin=str(self.origin), plan_task='b' * 32, report=dict(state='completed'), pane=None)
        path.write_text(json.dumps(data))
        action = self.action(worker=worker)
        with self.assertRaisesRegex(ValueError, 'different plan'):
            self.set(state='needs-verification', actor='user', actions=[action['id']], origin=str(self.origin))
        data['plan_task'] = self.identity
        path.write_text(json.dumps(data))
        self.set(state='needs-verification', actor='user', actions=[action['id']], origin=str(self.origin))
        self.assertIn('Progress: needs-verification', self.project())
        self.assertNotIn('Progress: done', self.project())
        data['plan_task'] = 'b' * 32
        data['plan_tasks'] = ['b' * 32, self.identity]
        path.write_text(json.dumps(data))
        self.assertIn('Progress: needs-verification', self.project())
        data['plan_tasks'] = ['b' * 32]
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'different plan'):
            self.project()

    def test_done_requires_existing_completion_record(self):
        self.set()
        with self.assertRaises(ValueError):
            self.set(state='done')
        data = json.loads(plans.record(self.identity).read_text())
        data['merged'] = {'commit': 'd' * 40}
        plans.write(plans.record(self.identity), data)
        self.assertIn('Progress: running', self.project())
        with self.assertRaisesRegex(ValueError, 'Finalization owns'):
            self.set()
        data['completed'] = 'existing finalization receipt'
        plans.write(plans.record(self.identity), data)
        self.assertIn('Progress: done', self.project())
        self.assertIn('Next: none — None', self.project())

    def test_editor_unavailable_records_without_touching_plan(self):
        with self.assertRaisesRegex(ValueError, 'owning editor unavailable'):
            progress.update(dict(id=self.identity, state='running', actor='worker', summary='Implementing', next='Run focused tests'))
        self.assertEqual(self.source.read_text(), self.original)
        self.assertEqual(json.loads(plans.record(self.identity).read_text())['progress']['state'], 'running')

    def test_cli_roundtrip_through_owning_editor(self):
        server = self.root / 'editor.sock'
        env = dict(os.environ, PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH'])
        editor = subprocess.Popen(['nvim', '--headless', '-u', 'NONE', '--listen', str(server),
                                   '--cmd', 'set runtimepath^=' + str(ROOT / 'deploy/nvim')],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
        try:
            for _ in range(100):
                if server.exists():
                    break
                time.sleep(.01)
            data = json.loads(plans.record(self.identity).read_text())
            data['server'] = str(server)
            plans.write(plans.record(self.identity), data)
            request = dict(id=self.identity, state='running', actor='worker', summary='Implementing', next='Run tests')
            result = subprocess.run([str(ROOT / 'bin/agent-task'), 'progress'], input=json.dumps(request),
                                    capture_output=True, text=True, env=env, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)['id'], self.identity)
            self.assertIn('Next: worker — Run tests', self.source.read_text())
            self.assertIn('  user details\n- neighbor', self.source.read_text())
        finally:
            editor.terminate()
            editor.communicate(timeout=5)

    def test_live_editor_preserves_unsaved_content(self):
        self.set()
        script = self.root / 'test.lua'
        script.write_text('''vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
vim.cmd('edit ' .. vim.fn.fnameescape(vim.env.TASK_PLAN))
local b = vim.api.nvim_get_current_buf()
vim.api.nvim_buf_set_lines(b, 2, 3, false, { '- neighbor edited but unsaved' })
local task = { id = string.rep('a', 32), source = vim.env.TASK_PLAN }
local module = require('agent_config_plan')
assert(module.progress(vim.json.encode(task)) == 'ok')
local lines = vim.api.nvim_buf_get_lines(b, 0, -1, false)
assert(lines[2]:find('Next: coordinator', 1, true))
assert(lines[4] == '- neighbor edited but unsaved')
assert(vim.bo[b].modified)
assert(not table.concat(vim.fn.readfile(vim.env.TASK_PLAN), '\\n'):find('Progress:', 1, true))
lines[2] = lines[2]:gsub('Tests passed', 'User correction')
vim.api.nvim_buf_set_lines(b, 0, -1, false, lines)
assert(module.progress(vim.json.encode(task)):find('edited', 1, true))
assert(vim.deep_equal(lines, vim.api.nvim_buf_get_lines(b, 0, -1, false)))
vim.cmd('qa!')
''')
        result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-l', str(script)], capture_output=True, text=True,
                                env=dict(os.environ, TASK_ROOT=str(ROOT), TASK_PLAN=str(self.source), PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH']), timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.source.read_text(), self.original)


if __name__ == '__main__':
    unittest.main()
