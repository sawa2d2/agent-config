"""Bounded isolated fake ACP, never live sessions or provider models."""
import os
import json
import subprocess
import unittest
from test_agent_task import seed_previous_planner
from test_worker_notifications import Notifications, ROOT, PLUGIN


class Integration(unittest.TestCase):
    setUp = Notifications.setUp
    script = Notifications.script
    prepare = Notifications.prepare

    def run_case(self, case):
        if not PLUGIN.is_dir():
            self.skipTest('CodeCompanion is unavailable')
        self.prepare()
        seed_previous_planner(self.workspace, self.env['XDG_STATE_HOME'], 'bob')
        self.script('bob', (ROOT/'tests/agent_task_acp.py').read_text())
        for args in (['init', '-q'], ['config', 'user.name', 'Fixture'],
                     ['config', 'user.email', 'fixture@example.invalid'], ['commit', '--allow-empty', '-qm', 'fixture']):
            subprocess.run(['git', *args], cwd=self.workspace, check=True, capture_output=True)
        cli = str(ROOT/'bin/agent-backlog')
        task = subprocess.check_output([cli, 'add', 'Explicit fixture task'], cwd=self.workspace, env=self.env, text=True).strip()
        subprocess.run([cli, 'select', task], cwd=self.workspace, env=self.env, check=True, capture_output=True)
        env = dict(self.env, CODECOMPANION_RUNTIME=str(PLUGIN),
                   PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'), TASK_REPO=str(self.repo),
                   XDG_DATA_HOME=str(self.base/'data'), XDG_CONFIG_HOME=str(self.base/'config'),
                   XDG_CACHE_HOME=str(self.base/'cache'), AGENT_CONFIG_ACP_PLANNER_MODEL='bob',
                   ACP_SCENARIO='notifications', NOTIFICATION_CASE='handoff', HANDOFF_CASE=case,
                   HANDOFF_TASK=task, AGENT_CONFIG_OCP_HANDOFF='1',
                   AGENT_CONFIG_AUTO_CONTINUE='0' if case == 'disabled' else '1')
        result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                 str(ROOT/'tests/worker_notifications_nvim.lua')],
                                env=env, text=True, capture_output=True, timeout=35)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        if case == 'success':
            # Simulate crash between durable activation and saved-route projection.
            defaults = list((self.base/'state'/'nvim'/'agent-config'/'cockpit'/'defaults').rglob('*.json'))
            self.assertTrue(defaults, 'No saved default route to exercise crash recovery')
            for path in defaults:
                data = json.loads(path.read_text())
                data['sessionId'] = 'previous'
                path.write_text(json.dumps(data))
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                     str(ROOT/'tests/worker_notifications_nvim.lua')],
                                    env=dict(env, HANDOFF_RESTART='1'), text=True, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_requires_auto_continue(self): self.run_case('disabled')
    def test_success(self): self.run_case('success')
    def test_draft_change(self): self.run_case('draft')
    def test_report_arrival(self): self.run_case('arrival')
    def test_missing_acknowledgement(self): self.run_case('noack')
    def test_session_new_failure(self): self.run_case('newfailure')


if __name__ == '__main__':
    unittest.main()
