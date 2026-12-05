#!/usr/bin/env python3
"""Isolated report/Neovim checks with fake ACP and an opt-in real Codex model."""
import json
import os
from pathlib import Path
import subprocess
import shutil
import signal
import time
import unittest
from test_agent_task import Tasks as TaskFixture, ROOT, PLUGIN


class Notifications(unittest.TestCase):
    setUp = TaskFixture.setUp
    script = TaskFixture.script

    def cli(self, *args, request=None):
        return subprocess.run([str(ROOT/'bin/codex-delegate'), *args], cwd=self.repo,
                              env=self.env, input=json.dumps(request) if request else None,
                              text=True, capture_output=True)

    def prepare(self):
        for args in (['config', 'user.name', 'Fixture'], ['config', 'user.email', 'fixture@example.invalid'],
                     ['checkout', '-qb', 'feat/worker'], ['commit', '--allow-empty', '-qm', 'fixture']):
            subprocess.run(['git', *args], cwd=self.repo, check=True, capture_output=True)
        (self.base/'codex-delegate').symlink_to(ROOT/'bin/codex-delegate')
        (self.base/'agent-task').symlink_to(ROOT/'bin/agent-task')

    @unittest.skipUnless(os.environ.get('OCP_REAL_MODEL') == '1', 'Opt-in isolated real Codex ACP check')
    def test_real_model(self):
        self.prepare()
        auth = Path(os.environ.get('CODEX_HOME', str(Path.home()/'.codex'))) / 'auth.json'
        isolated = self.base/'codex-home'
        isolated.mkdir(mode=0o700)
        shutil.copyfile(auth, isolated/'auth.json')
        (isolated/'auth.json').chmod(0o600)
        (isolated/'config.toml').write_text('sandbox_mode = "read-only"\napproval_policy = "never"\n')
        (self.workspace/'AGENTS.md').write_text(
            'This is a disposable automated integration check. Only inspect the worker repository named in the notification. '
            'For the notification run codex-delegate --repo PATH --status ID and git -C PATH show --format=%s --no-patch HEAD. '
            'Then reply with NEXT_ACTION_EVIDENCE, the observed commit subject, and one concrete next action based on evidence. '
            'Do not merge, archive, clean up, change files or contact anyone. Do not inspect other paths.\n')
        env = dict(self.env, CODEX_HOME=str(isolated), CODECOMPANION_RUNTIME=str(PLUGIN),
                   PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'), TASK_REPO=str(self.repo),
                   XDG_CONFIG_HOME=str(self.base/'config'), XDG_DATA_HOME=str(self.base/'data'),
                   XDG_CACHE_HOME=str(self.base/'cache'), AGENT_CONFIG_ACP_AGENT='codex', NOTIFICATION_CASE='real')
        env.pop('OPENAI_API_KEY', None)
        process = subprocess.Popen(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                    str(ROOT/'tests/worker_notifications_nvim.lua')],
                                   env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=120)
        finally:
            # ACP/plugin children can outlive Neovim and race temporary-home cleanup.
            # This group contains only processes started by this disposable test.
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)
            time.sleep(0.5)
        self.assertEqual(process.returncode, 0, stdout + stderr)
        response = (self.base/'real-response').read_text()
        self.assertIn('NEXT_ACTION_EVIDENCE', response)
        self.assertIn('fixture', response)
        # Inspect the isolated model rollout to prove tools actually ran.
        rollouts = list((isolated/'sessions').rglob('*.jsonl'))
        self.assertTrue(rollouts, 'No isolated persisted model session')
        calls = []
        for path in rollouts:
            for line in path.read_text().splitlines():
                record = json.loads(line)
                payload = record.get('payload', {})
                if payload.get('type') in ('function_call', 'custom_tool_call'):
                    calls.append(payload.get('arguments', payload.get('input', '')))
        self.assertTrue(any('--status' in call and 'codex-delegate' in call for call in calls), calls)
        self.assertTrue(any('git' in call and 'show' in call for call in calls), calls)

    def test_transition_and_delivery_errors(self):
        self.prepare()
        worker = 'c' * 32
        origin = self.base / 'origin.json'
        origin.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='bob', session='origin')))
        refs = Path(str(origin) + '.workers')
        refs.mkdir()
        (refs / (worker + '.json')).write_text(json.dumps(dict(repo=str(self.repo), id=worker)))
        ledger = self.repo / '.codex-tasks'
        ledger.mkdir()
        path = ledger / (worker + '.json')
        path.write_text(json.dumps(dict(id=worker, branch='feat/worker', worktree=str(self.repo), ocp_origin=str(origin))))
        for state in ('completed', 'completed', 'running', 'needs-input', 'failed'):
            result = self.cli('--report', worker, state, '--summary', state, '--checks', 'fixture')
            self.assertEqual(result.returncode, 0, result.stderr)
        request = dict(origin=str(origin))
        result = self.cli('--ocp', 'poll', request=request)
        self.assertEqual(result.returncode, 0, result.stderr)
        events = json.loads(result.stdout)
        self.assertEqual([e['state'] for e in events], ['completed', 'needs-input', 'failed'])
        request.update(worker=worker, id=events[0]['id'])
        self.assertNotEqual(self.cli('--ocp', 'complete', request=request).returncode, 0)
        self.assertEqual(self.cli('--ocp', 'claim', request=request).returncode, 0)
        self.assertNotEqual(self.cli('--ocp', 'claim', request=request).returncode, 0)
        self.assertEqual(self.cli('--ocp', 'fail', request=request).returncode, 0)
        self.assertNotEqual(self.cli('--ocp', 'claim', request=request).returncode, 0)
        request['id'] = events[1]['id']
        self.assertEqual(self.cli('--ocp', 'fail', request=request).returncode, 0)  # queued cancellation
        request['id'] = events[2]['id']
        self.assertEqual(self.cli('--ocp', 'claim', request=request).returncode, 0)
        self.assertEqual(self.cli('--ocp', 'complete', request=request).returncode, 0)
        remaining = json.loads(self.cli('--ocp', 'poll', request=dict(origin=str(origin))).stdout)
        self.assertEqual([e['delivery'] for e in remaining], ['failed', 'failed'])
        wrong = self.base / 'wrong.json'
        wrong.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='bob', session='different')))
        request['origin'] = str(wrong)
        self.assertNotEqual(self.cli('--ocp', 'claim', request=request).returncode, 0)
        self.assertEqual(json.loads(self.cli('--ocp', 'poll', request=dict(origin=str(wrong))).stdout), [])
        path.write_text('{broken')
        result = self.cli('--ocp', 'poll', request=dict(origin=str(origin)))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('codex-delegate:', result.stderr)

    def test_report_delivery_restart(self):
        if not PLUGIN.is_dir():
            self.skipTest('CodeCompanion 19.27.0 is unavailable')
        self.prepare()
        self.script('bob', (ROOT/'tests/agent_task_acp.py').read_text())
        env = dict(self.env, CODECOMPANION_RUNTIME=str(PLUGIN), PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'),
                   XDG_DATA_HOME=str(self.base/'data'), XDG_CONFIG_HOME=str(self.base/'config'),
                   XDG_CACHE_HOME=str(self.base/'cache'), TASK_REPO=str(self.repo),
                   AGENT_CONFIG_ACP_AGENT='bob', AGENT_CONFIG_DELEGATE_CONFIRM='0', ACP_SCENARIO='notifications')

        def nvim(case):
            (self.base/'sent').unlink(missing_ok=True)
            (self.base/'acp.log').unlink(missing_ok=True)
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                     str(ROOT/'tests/worker_notifications_nvim.lua')],
                                    env=dict(env, NOTIFICATION_CASE=case), text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return [json.loads(s) for s in (self.base/'acp.log').read_text().splitlines()
                    if json.loads(s).get('method') == 'session/prompt']

        prompts = nvim('first')
        self.assertEqual(len(prompts), 3)
        texts = ['\n'.join(p['text'] for p in r['params']['prompt']) for r in prompts]
        self.assertIn('Busy request', texts[0])
        self.assertIn('Selected first', texts[1])
        self.assertIn('--ocp-origin', texts[1])
        self.assertIn('Verified worker result', texts[2])
        self.assertTrue(all(r['params']['sessionId'] == 'previous' for r in prompts))
        self.assertEqual(nvim('delivered'), [])
        worker = 'a' * 32
        def report(state):
            result = self.cli('--report', worker, state, '--summary', 'Offline report', '--checks', 'fixture')
            self.assertEqual(result.returncode, 0, result.stderr)
        report('completed')  # same state is an edit, not a new transition
        self.assertEqual(nvim('delivered'), [])
        report('running')
        report('needs-input')
        self.assertEqual(nvim('queued-close'), [])
        self.assertEqual(len(nvim('pending')), 1)
        self.assertEqual(nvim('delivered'), [])
        report('failed')
        origin = (self.base/'origin-path').read_text().strip()
        request = dict(origin=origin)
        result = self.cli('--ocp', 'poll', request=request)
        self.assertEqual(result.returncode, 0, result.stderr)
        event = json.loads(result.stdout)[0]
        request.update(worker=worker, id=event['id'])
        self.assertEqual(self.cli('--ocp', 'claim', request=request).returncode, 0)
        self.assertNotEqual(self.cli('--ocp', 'claim', request=request).returncode, 0)
        self.assertEqual(nvim('uncertain'), [])


if __name__ == '__main__':
    unittest.main()
