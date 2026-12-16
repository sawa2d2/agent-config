"""Noninteractive tmux badge compatibility, using isolated durable state."""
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
        self.assert_status('')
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
        self.assertEqual({p: p.read_bytes() for p in self.state.rglob('*') if p.is_file()}, before)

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
        self.assertEqual(submit(prompt, 'candidate', 'CSV'), dict(ok=True))
        action(op='resolve', id=decision['id'], resolution='Handled')
        self.assertEqual(badges(live_workspace, other), ['', ''])


if __name__ == '__main__':
    unittest.main()
