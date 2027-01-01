"""Noninteractive tmux badge compatibility, using isolated durable state."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

import test_action_web
import delegate_registry

ROOT = Path(__file__).resolve().parents[1]


class Status(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.state = self.base / 'state'
        self.origins = self.state / 'nvim/agent-config/cockpit/origins'
        # No external programs (fzf, editor, tmux or model) are available.
        self.env = dict(os.environ, COCKPIT_WORKSPACE='', HOME=str(self.base), XDG_STATE_HOME=str(self.state),
                        AGENT_CONFIG_ACTIONS_WORKSPACES=str(self.base / 'cockpit-workspace'),
                        NVIM_APPNAME='nvim', AGENT_CONFIG_OCP_ORIGINS='', PATH='')

    def run_status(self):
        return subprocess.run([sys.executable, str(ROOT / 'bin/agent-task'), 'actions-status'],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, env=self.env,
                              timeout=10)

    def assert_status(self, expected):
        result = self.run_status()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, expected)
        self.assertEqual(result.stderr, '')

    def add_origin(self, workspace, session):
        self.origins.mkdir(parents=True, exist_ok=True)
        identity = dict(workspace=str(workspace), adapter='codex', session=session)
        key = hashlib.sha256(json.dumps(list(identity.values()), separators=(',', ':')).encode()).hexdigest()
        origin = self.origins / (key + '.json')
        origin.write_text(json.dumps(identity))
        return origin

    def add_action(self, origin, number, **fields):
        folder = Path(str(origin) + '.actions')
        folder.mkdir(exist_ok=True)
        item = dict(id=f'{number:032x}', origin=str(origin), status='open', category='decision',
                    title='Fixture', request='Choose', created_at=1)
        item.update(fields)
        (folder / (item['id'] + '.json')).write_text(json.dumps(item))

    def test_never_used_host(self):
        self.assert_status('')
        self.assertFalse(self.state.exists())
        self.assertFalse((self.base / 'cockpit-workspace').exists())

    def test_explicit_missing_origins(self):
        self.env['AGENT_CONFIG_OCP_ORIGINS'] = str(self.base / 'override/origins')
        self.assert_status('')
        self.assertFalse((self.base / 'override').exists())

    def test_empty_and_active_status(self):
        origin = self.add_origin(self.base / 'cockpit-workspace', 'fixture')
        self.add_action(origin, 1)
        self.add_action(origin, 2, delivery='pending')
        self.add_action(origin, 3, delivery='sent')
        for number, response in ((4, 'I will do it now'), (5, 'これからやる'), (6, 'It worked')):
            self.add_action(origin, number, category='verification', delivery='sent', response=response)
        self.add_action(origin, 7, status='resolved')
        other = self.add_origin(self.base / 'other-workspace', 'other')
        self.add_action(other, 8)
        before = {p: p.read_bytes() for p in self.state.rglob('*') if p.is_file()}
        self.assert_status('● 4\n')
        self.env.pop('AGENT_CONFIG_ACTIONS_WORKSPACES')
        self.assert_status('')
        self.env['AGENT_CONFIG_ACTIONS_WORKSPACES'] = ':'.join(str(self.base / name) for name in
            ('cockpit-workspace', 'other-workspace', 'cockpit-workspace'))
        self.assert_status('● 5\n')
        self.env['COCKPIT_WORKSPACE'] = str(self.base / 'other-workspace')
        self.assert_status('● 5\n')
        self.assertEqual({p: p.read_bytes() for p in before}, before)

    def action(self, origin, **request):
        env = dict(self.env)
        env.pop('PREPARED', None)
        return json.loads(subprocess.check_output([sys.executable, ROOT/'bin/agent-task', 'action'],
            input=json.dumps(dict(request, origin=str(origin))), env=env, text=True))

    def test_manual_registration(self):
        origin = self.add_origin(self.base / 'cockpit-workspace', 'manual')
        fields = dict(op='set', origin=str(origin), title='Save', category='manual',
                      request='Save plan.md', human_reason='Only your editor owns the draft',
                      expected='The saved plan contains the edits')
        for key in ('request', 'human_reason', 'expected', 'expire_on_archive'):
            with self.subTest(key=key):
                result = subprocess.run([sys.executable, ROOT/'bin/agent-task', 'action'],
                    input=json.dumps(dict(fields, **{key: ' '})), env=self.env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(key, result.stdout)
        self.assert_status('')

    def test_manual_archive(self):
        workspace = self.base / 'cockpit-workspace'
        workspace.mkdir()
        subprocess.run(['git', 'init', '-q', workspace], check=True)
        origin = self.add_origin(workspace, 'manual')
        tasks = self.state / 'agent-config/plan-tasks'
        tasks.mkdir(parents=True)
        plan, done = workspace/'plan.md', workspace/'done.md'
        first, second = 'a'*32, 'b'*32
        plan.write_text(''.join(f'- Task <!-- agent-task:{key} -->\n' for key in (first, second)))
        for key in (first, second):
            (tasks/(key+'.json')).write_text(json.dumps(dict(id=key, source=str(plan), done=str(done),
                merged=True, receipt='fixture', binding=str(workspace/'binding'), repo=str(workspace))))
        def register(**extra):
            return self.action(origin, op='set', title='Save', category='manual', request='Save plan.md',
                               human_reason='Only your editor owns the draft', expected='Edits saved', **extra)
        matching = register(expire_on_archive=first)
        other = register(expire_on_archive=second)
        explicit = register()
        self.assert_status('● 3\n')
        folder = Path(str(origin) + '.actions')
        before = {path: path.read_bytes() for path in folder.glob('*.json')}
        subprocess.run([sys.executable, ROOT/'bin/agent-task', 'complete', first],
                       env=dict(self.env, PATH=os.environ['PATH']), cwd=workspace, check=True)
        self.assertIn(first, done.read_text())
        self.assertNotIn(first, plan.read_text())
        with self.subTest('warm badge'):
            self.assert_status('● 2\n')
        remaining = self.action(origin, op='list')
        self.assertEqual({row['id'] for row in remaining}, {other['id'], explicit['id']})
        self.assertEqual({path: path.read_bytes() for path in folder.glob('*.json')}, before)
        self.assertIn('Only your editor', matching['request'])
        self.assertIn('Edits saved', matching['request'])
        self.action(origin, op='resolve', id=explicit['id'], resolution='Saved')
        self.assert_status('● 1\n')

    def test_existing_workspace_and_changes_need_no_history_or_rpc_on_redisplay(self):
        workspace = self.base / 'cockpit-workspace'
        origin = self.add_origin(workspace, 'existing')
        self.add_action(origin, 1)
        for i in range(493):
            self.add_origin(workspace, str(i))
        # A held owner would trigger synchronous discovery in the old command.
        lock = self.state/'agent-config/cockpit/owner.lock'
        lock.parent.mkdir(parents=True)
        owner = lock.open('w')
        self.addCleanup(owner.close)
        fcntl.flock(owner, fcntl.LOCK_EX)
        json.dump(dict(server=str(lock), tmux='socket,1,0', pane='%1'), owner)
        owner.flush()
        self.env['PYTHONPATH'] = str(self.base)
        (self.base/'sitecustomize.py').write_text('''
import os, sys
def audit(event, args):
    if event == 'subprocess.Popen':
        raise AssertionError('external probe')
    if os.getenv('PREPARED') and event in ('open', 'os.scandir', 'os.listdir'):
        path = str(args[0])
        origins = os.environ['ORIGINS']
        if (path == origins and event != 'open') or (path.startswith(origins) and '.json' in path):
            raise AssertionError('conversation read: ' + path)
sys.addaudithook(audit)
''')
        self.assert_status('● 1\n')
        self.env.update(PREPARED='1', ORIGINS=str(self.origins))
        self.assert_status('● 1\n')
        self.assert_status('● 1\n')
        item = self.action(origin, op='set', title='Verify', category='verification', request='Report')
        for response in ('I will do it now', 'It worked'):
            fields = dict(id=item['id'], response=response, response_revision=item.get('response_revision', 0),
                          expected={k: item.get(k) for k in ('category', 'request', 'candidates', 'reply')})
            self.action(origin, op='claim', **fields)
            self.assert_status('● 2\n')
            item = self.action(origin, op='sent', **fields)
            self.assert_status('● 2\n' if response == 'I will do it now' else '● 1\n')
        self.action(origin, op='set', id=item['id'], title='Again', category='verification', request='Retry')
        self.assert_status('● 2\n')
        self.action(origin, op='resolve', id=item['id'], resolution='Handled')
        self.assert_status('● 1\n')

    def test_worker_session_change_and_stale_saved_count(self):
        workspace = self.base / 'cockpit-workspace'
        workspace.mkdir()
        origin = self.add_origin(workspace, 'planner')
        worker = 'a' * 32
        ref = Path(str(origin) + '.workers') / (worker + '.json')
        ref.parent.mkdir()
        ref.write_text(json.dumps(dict(id=worker, repo=str(self.base))))
        path = self.base / '.codex-tasks' / ref.name
        path.parent.mkdir()
        task = dict(id=worker, ocp_origin=str(origin), codex_session={'id': 'first'})
        delegate_registry.replace(path, task)
        for number in range(4):
            self.add_action(origin, number)
        for number in range(4, 10):
            self.add_action(origin, number, worker=worker, worker_session=task['codex_session'])

        def check_counts(expected):
            output = subprocess.check_output(
                [sys.executable, ROOT/'bin/agent-task', 'action-web', '--workspace', workspace],
                input=json.dumps(dict(op='list')), env=self.env, text=True)
            self.assertEqual(len(json.loads(output)['items']), expected)
            self.assert_status(f'● {expected}\n')

        check_counts(10)
        delegate_registry.replace(path, dict(task, codex_session={'id': 'second'}))
        with self.subTest('session change'):
            check_counts(4)
        with self.subTest('previously saved count'):
            for badge in self.origins.glob('.badge-*'):
                badge.unlink()
            old = self.origins / ('.badge-' + hashlib.sha256(str(workspace).encode()).hexdigest())
            old.write_text(json.dumps({origin.name: 10}))
            check_counts(4)

    def test_empty_then_worker_finalized(self):
        origin = self.add_origin(self.base/'cockpit-workspace', 'worker')
        self.assert_status('')
        worker = 'a' * 32
        ref = Path(str(origin) + '.workers') / (worker + '.json')
        ref.parent.mkdir()
        ref.write_text(json.dumps(dict(id=worker, repo=str(self.base))))
        path = self.base/'.codex-tasks'/ref.name
        path.parent.mkdir()
        task = dict(id=worker, ocp_origin=str(origin))
        delegate_registry.replace(path, task)
        self.action(origin, op='set', title='Choose', category='decision', request='Pick', worker=worker)
        self.assert_status('● 1\n')
        delegate_registry.replace(path, dict(task, finalized={'commit': 'fixture'}))
        self.assert_status('')

    @unittest.skipIf(os.geteuid() == 0, 'Root bypasses directory permissions')
    def test_inaccessible_origins_is_an_error(self):
        self.origins.mkdir(parents=True)
        self.origins.chmod(0)
        try:
            result = self.run_status()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Permission denied', result.stdout + result.stderr)
        finally:
            self.origins.chmod(0o700)

    def test_invalid_directory_is_an_error(self):
        self.origins.parent.mkdir(parents=True)
        self.origins.write_text('not a directory')
        result = self.run_status()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Not a directory', result.stdout + result.stderr)

    def test_malformed_origin_is_an_error(self):
        self.origins.mkdir(parents=True)
        (self.origins / 'bad.json').write_text('{')
        result = self.run_status()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Expecting', result.stdout + result.stderr)


class CockpitBadge(test_action_web.Cockpit):
    def exercise_prompts(self, base, env, tmux, wait, rpc, web, submit):
        live_workspace = base / 'cockpit-workspace'
        other = base / 'other'
        other.mkdir()
        origin = Path(env['AGENT_CONFIG_OCP_ORIGINS']) / 'other.json'
        origin.write_text(json.dumps(dict(workspace=str(other), adapter='codex', session='other')))

        def action(**request):
            return json.loads(subprocess.check_output([ROOT / 'bin/agent-task', 'action'],
                input=json.dumps(dict(request, origin=str(origin))), text=True, env=env))

        def badges(*configured):
            output = base / 'badge'
            values = []
            for workspace in (live_workspace, other):
                command = ['env', 'HOME='+str(base), 'XDG_STATE_HOME='+env['XDG_STATE_HOME'],
                           'AGENT_CONFIG_ACTIONS_WORKSPACES='+':'.join(map(str, configured)),
                           'COCKPIT_WORKSPACE='+str(workspace), 'AGENT_CONFIG_OCP_ORIGINS='+str(origin.parent),
                           str(ROOT / 'bin/agent-task'), 'actions-status']
                tmux('run-shell', shlex.join(command) + ' > ' + shlex.quote(str(output)))
                values.append(output.read_text())
            return values

        decision = action(op='set', category='decision', title='Choose', request='Pick one')
        rpc('luaeval(' + json.dumps(
            "require('codecompanion.interactions.chat.helpers.question_prompt').ask(action_web_targets[1], "
            "{index=1,total=1,question={question='Format?',options={{label='CSV'}}},callback=function() end})") + ')')
        prompt, = web(op='list')['items']
        self.assertEqual(badges(), ['', ''])
        self.assertEqual(badges(other), ['● 1\n', '● 1\n'])
        self.assertEqual(badges(live_workspace), ['● 1\n', '● 1\n'])
        self.assertEqual(badges(live_workspace, other), ['● 2\n', '● 2\n'])
        # Disconnect and reconnect without a native answer event.
        rpc("execute('lua saved_connection = action_web_targets[1].acp_connection; action_web_targets[1].acp_connection = nil')")
        wait(lambda: badges(live_workspace) == ['', ''])
        rpc("execute('lua action_web_targets[1].acp_connection = saved_connection')")
        wait(lambda: badges(live_workspace) == ['● 1\n', '● 1\n'])
        self.assertEqual(submit(prompt, 'candidate', 'CSV'), dict(ok=True))
        action(op='resolve', id=decision['id'], resolution='Handled')
        self.assertEqual(badges(live_workspace, other), ['', ''])
        # Simulate an abrupt owner exit with an unanswered question on disk.
        rpc('luaeval(' + json.dumps(
            "require('codecompanion.interactions.chat.helpers.question_prompt').ask(action_web_targets[1], "
            "{index=1,total=1,question={question='Again?'},callback=function() end})") + ')')
        self.assertEqual(badges(live_workspace), ['● 1\n', '● 1\n'])
        Path(env['AGENT_CONFIG_COCKPIT_LOCK']).unlink()
        self.assertEqual(badges(live_workspace), ['', ''])


if __name__ == '__main__':
    unittest.main()
