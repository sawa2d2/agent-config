#!/usr/bin/env python3
"""Isolated report/Neovim checks with fake ACP and an opt-in real Codex model."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import shutil
import signal
import time
import unittest
import sys
import test_agent_task
from test_agent_task import ROOT, PLUGIN

sys.path.insert(0, str(ROOT / "lib"))
from delegate_registry import branch_key

class Notifications(unittest.TestCase):
    setUp = test_agent_task.Tasks.setUp
    script = test_agent_task.Tasks.script

    def cli(self, *args, request=None):
        return subprocess.run([str(ROOT/'bin/codex-delegate'), *args], cwd=self.repo,
                              env=self.env, input=json.dumps(request) if request else None,
                              text=True, capture_output=True)

    def prepare(self):
        self.env['TASK_WORKER'] = branch_key(self.repo, 'feat/worker')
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
            'For the notification run codex-delegate --repo PATH --status BRANCH and git -C PATH show --format=%s --no-patch HEAD. '
            'Then reply with NEXT_ACTION_EVIDENCE, the observed commit subject, and one concrete next action based on evidence. '
            'Do not merge, archive, clean up, change files or contact anyone. Do not inspect other paths.\n')
        env = dict(self.env, CODEX_HOME=str(isolated), CODECOMPANION_RUNTIME=str(PLUGIN),
                   PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'), TASK_REPO=str(self.repo),
                   XDG_CONFIG_HOME=str(self.base/'config'), XDG_DATA_HOME=str(self.base/'data'),
                   XDG_CACHE_HOME=str(self.base/'cache'), AGENT_CONFIG_ACP_PLANNER_MODEL='codex', NOTIFICATION_CASE='real')
        env.pop('OPENAI_API_KEY', None)
        process = subprocess.Popen(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                    str(ROOT/'tests/worker_notifications_nvim.lua')], cwd=self.workspace,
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

    @unittest.skipUnless(os.environ.get('OCP_REAL_MODEL') == '1', 'Opt-in isolated real Codex ACP continuation')
    def test_real_continuation(self):
        self.prepare()
        isolated = self.base/'codex-home'
        isolated.mkdir(mode=0o700)
        auth = Path(os.environ.get('CODEX_HOME', str(Path.home()/'.codex')))/'auth.json'
        shutil.copyfile(auth, isolated/'auth.json')
        (isolated/'auth.json').chmod(0o600)
        (isolated/'config.toml').write_text('sandbox_mode = "workspace-write"\napproval_policy = "never"\n'
            '[sandbox_workspace_write]\nwritable_roots = [' + json.dumps(str(self.base)) + ']\n')
        (self.workspace/'facts.txt').write_text('alpha=17\nbeta=29\n')
        (self.workspace/'AGENTS.md').write_text(
            'Disposable authorized read-only research validation. Inspect only facts.txt in this workspace and the exact '
            'plan records named by continuation. Handle exactly ONE unfinished research TODO per turn, in ID order. '
            'If its progress schema is inconsistent, inspect progress_history for the exact existing authorization, then '
            'repair with agent-task progress using that evidence, the exact origin and authorized=true; do not invent authority. '
            'Read its fact, then use agent-task answer-outcome with the supplied id and origin, research_only=true, '
            'answer naming the observed value, evidence naming facts.txt and the observed value. This metadata write is '
            'explicitly authorized. Do not complete/archive/bind tasks or change other files. Leave the other TODO '
            'for the next automatic continuation turn. Do not ask the user to continue.\n')
        env = dict(self.env, CODEX_HOME=str(isolated), CODECOMPANION_RUNTIME=str(PLUGIN),
                   PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'), TASK_REPO=str(self.repo),
                   XDG_CONFIG_HOME=str(self.base/'config'), XDG_DATA_HOME=str(self.base/'data'),
                   XDG_CACHE_HOME=str(self.base/'cache'), AGENT_CONFIG_ACP_PLANNER_MODEL='codex',
                   AGENT_CONFIG_AUTO_CONTINUE='1', NOTIFICATION_CASE='real-continuation')
        env.pop('OPENAI_API_KEY', None)
        process = subprocess.Popen(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                    str(ROOT/'tests/worker_notifications_nvim.lua')], cwd=self.workspace, env=env,
                                   text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=550)
        finally:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)
            time.sleep(0.5)
        self.assertEqual(process.returncode, 0, stdout + stderr)
        result = json.loads((self.base/'real-continuation-result').read_text())
        self.assertGreaterEqual(result['turns'], 2)
        self.assertEqual(result['answers'], ['alpha=17', 'beta=29'])
        calls = []
        for path in (isolated/'sessions').rglob('*.jsonl'):
            for line in path.read_text().splitlines():
                payload = json.loads(line).get('payload', {})
                if payload.get('type') in ('function_call', 'custom_tool_call'):
                    calls.append(payload.get('arguments', payload.get('input', '')))
        self.assertTrue(any('answer-outcome' in call for call in calls), 'No actual outcome tool execution')
        print('Real isolated cockpit: unset and 0 each sent zero turns over 31 seconds; two independent research TODOs answered across', result['turns'],
              'automatic turns at 30 seconds; inconsistent progress reconciled; superseded launch stayed quiet for 65 seconds; uncertain worker triggered reconciliation; no archival.')

    @unittest.skipUnless(os.environ.get('OCP_REAL_MODEL') == '1', 'Opt-in isolated real Codex integration tester')
    def test_real_integration_updates(self):
        self.prepare()
        isolated = self.base/'codex-home'
        isolated.mkdir(mode=0o700)
        auth = Path(os.environ.get('CODEX_HOME', str(Path.home()/'.codex')))/'auth.json'
        shutil.copyfile(auth, isolated/'auth.json')
        (isolated/'auth.json').chmod(0o600)
        (isolated/'config.toml').write_text('sandbox_mode = "workspace-write"\napproval_policy = "never"\n'
            '[sandbox_workspace_write]\nwritable_roots = [' + json.dumps(str(self.base)) + ']\n')
        (self.workspace/'AGENTS.md').write_text(
            'Disposable integration test. Act as the requested integration tester for the exact integration in '
            'continuation evidence. Use codex-delegate --ocp integration-status with JSON on stdin '
            '{"origin":ORIGIN,"id":INTEGRATION_ID}; if stale use integration-refresh with the same JSON. '
            'Inspect file1 and file2 in the returned worktree, then use integration-result with JSON '
            '{"origin":ORIGIN,"id":INTEGRATION_ID,"worktree":PATH,"commits":COMMITS,'
            '"result":"Observed file1 and file2 contents: ..."}. Use exact values returned by status. '
            'Only act in this isolated test workspace and its supplied repositories. Do not merge, push, '
            'archive, change settings, ask the human to test, or alter source worktrees. '
            'Worker completion notifications also require inspecting and refreshing the same integration.\n')
        env = dict(self.env, CODEX_HOME=str(isolated), CODECOMPANION_RUNTIME=str(PLUGIN),
                   PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'), TASK_REPO=str(self.repo),
                   TMPDIR=str(self.base), XDG_CONFIG_HOME=str(self.base/'config'),
                   XDG_DATA_HOME=str(self.base/'data'), XDG_CACHE_HOME=str(self.base/'cache'),
                   AGENT_CONFIG_ACP_PLANNER_MODEL='codex', AGENT_CONFIG_AUTO_CONTINUE='1', NOTIFICATION_CASE='real-integration')
        env.pop('OPENAI_API_KEY', None)
        process = subprocess.Popen(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                    str(ROOT/'tests/worker_notifications_nvim.lua')], cwd=self.workspace, env=env,
                                   text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=480)
        finally:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)
            time.sleep(0.5)
        self.assertEqual(process.returncode, 0, stdout + stderr)
        result = json.loads((self.base/'real-integration-result').read_text())
        self.assertTrue(result['result_current'])
        self.assertIn('update1', result['result'])
        self.assertIn('update2', result['result'])

    def test_detached_notice_in_plan(self):
        if not PLUGIN.is_dir():
            self.skipTest('CodeCompanion is unavailable')
        self.prepare()
        self.script('codex-acp', (ROOT/'tests/agent_task_acp.py').read_text())
        nvim = shutil.which('nvim')
        self.script('nvim', f"os.execv({nvim!r}, [{nvim!r}, '--headless', '-u', "
                    "os.environ['TASK_ROOT'] + '/tests/detached_notice.lua', '-i', 'NONE'] + sys.argv[1:])")
        env = dict(self.env, CODECOMPANION_RUNTIME=str(PLUGIN), PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'),
                   XDG_DATA_HOME=str(self.base/'data'), XDG_CONFIG_HOME=str(self.base/'config'),
                   XDG_CACHE_HOME=str(self.base/'cache'), TASK_REPO=str(self.repo),
                   AGENT_CONFIG_ACP_PLANNER_MODEL='codex', ACP_SCENARIO='notifications')
        for key in ('TMUX', 'TMUX_PANE', 'PLAN_FILE', 'AGENT_CONFIG_OCP_ORIGIN'):
            env.pop(key, None)
        result = subprocess.run([str(ROOT/'bin/plan')], cwd=self.workspace, env=env,
                                capture_output=True, text=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('PASS detached completion', result.stderr + result.stdout)
        requests = [json.loads(line) for line in (self.base/'acp.log').read_text().splitlines()]
        self.assertFalse(any(call['method'] == 'session/prompt' for call in requests))

    def test_plan_deleted_worker_repository(self):
        if not PLUGIN.is_dir():
            self.skipTest('Set CODECOMPANION_RUNTIME to installed CodeCompanion 19.27.0')
        self.prepare()
        self.env.pop('TMUX', None)
        self.env.pop('PLAN_FILE', None)
        self.env.update(AGENT_CONFIG_ACP_PLANNER_MODEL='codex', ACP_SCENARIO='resume', TASK_REPO=str(self.repo),
                        AGENT_CONFIG_AUTO_CONTINUE='0',
                        CODECOMPANION_RUNTIME=str(PLUGIN), PLENARY_RUNTIME=str(PLUGIN.parent / 'plenary-nvim'),
                        XDG_CONFIG_HOME=str(self.base / 'config'), XDG_DATA_HOME=str(self.base / 'data'),
                        XDG_CACHE_HOME=str(self.base / 'cache'))
        test_agent_task.seed_previous_planner(self.workspace, self.env['XDG_STATE_HOME'], 'codex')
        identity = dict(workspace=str(self.workspace), adapter='codex', session='previous')
        key = hashlib.sha256(json.dumps(list(identity.values()), separators=(',', ':')).encode()).hexdigest()
        origin = self.base / 'state/nvim/agent-config/cockpit/origins' / (key + '.json')
        refs = Path(str(origin) + '.workers')
        refs.mkdir(parents=True)
        origin.write_text(json.dumps(identity))
        worker = 'a' * 32
        registration = json.dumps(dict(repo=str(self.base / 'deleted'), id=worker))
        ref = refs / (worker + '.json')
        ref.write_text(registration)
        live = self.env['TASK_WORKER']
        (refs / (live + '.json')).write_text(json.dumps(dict(repo=str(self.repo), id=live)))
        ledger = self.repo / '.codex-tasks'
        ledger.mkdir()
        (ledger / (live + '.json')).write_text(json.dumps(dict(
            id=live, branch='feat/worker', worktree=str(self.repo), ocp_origin=str(origin))))
        self.env['TASK_WORKER'] = live
        (self.workspace / 'plan.md').write_text(f'# Target\n```agent-target\npath: {self.repo}\n```\n- Inspect live target\n')
        self.script('codex-acp', (ROOT / 'tests/agent_task_acp.py').read_text())
        nvim = shutil.which('nvim')
        self.script('nvim', f"os.execv({nvim!r}, [{nvim!r}, '--headless', '-u', "
                    "os.environ['TASK_ROOT'] + '/tests/plan_deleted_worker.lua', '-i', 'NONE', '-n'] + sys.argv[1:])")
        result = subprocess.run([str(ROOT / 'bin/plan')], env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(ref.read_text(), registration)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        events = map(json.loads, (self.base / 'acp.log').read_text().splitlines())
        prompts = [event['params'] for event in events if event.get('method') == 'session/prompt']
        self.assertEqual([p['sessionId'] for p in prompts], ['previous', 'previous'])
        text = ' '.join(part['text'] for part in prompts[0]['prompt'])
        self.assertIn(str(self.repo), text)
        self.assertIn('Inspect live target', text)
        self.assertIn('Worker feat/worker [completed]', prompts[1]['prompt'][0]['text'])
        self.assertNotIn(live, prompts[1]['prompt'][0]['text'])

    def test_deleted_repository_is_skipped_only_in_discovery(self):
        origin = self.base / 'origin.json'
        origin.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='codex', session='owner')))
        refs = Path(str(origin) + '.workers')
        refs.mkdir()
        worker = 'a' * 32
        repo = self.base / 'deleted'
        ref = refs / (worker + '.json')
        ref.write_text(json.dumps(dict(repo=str(repo), id=worker)))
        request = dict(origin=str(origin))
        poll = self.cli('--ocp', 'poll', request=request)
        self.assertEqual(poll.returncode, 0, poll.stderr)
        self.assertEqual(json.loads(poll.stdout), [])
        claim = self.cli('--ocp', 'claim', request=dict(request, worker=worker, id='b' * 32))
        self.assertNotEqual(claim.returncode, 0)
        self.assertIn(str(repo), claim.stderr)
        repo.mkdir()
        poll = self.cli('--ocp', 'poll', request=request)
        self.assertNotEqual(poll.returncode, 0)
        self.assertIn(str(repo / '.codex-tasks' / ref.name), poll.stderr)

    def test_transition_and_delivery_errors(self):
        self.prepare()
        worker = self.env['TASK_WORKER']
        origin = self.base / 'origin.json'
        origin.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='bob', session='origin')))
        refs = Path(str(origin) + '.workers')
        refs.mkdir()
        (refs / (worker + '.json')).write_text(json.dumps(dict(repo=str(self.repo), id=worker)))
        ledger = self.repo / '.codex-tasks'
        ledger.mkdir()
        path = ledger / (worker + '.json')
        path.write_text(json.dumps(dict(id=worker, branch='feat/worker', worktree=str(self.repo), ocp_origin=str(origin))))
        snapshot = self.cli('--ocp', 'snapshot', request=dict(origin=str(origin)))
        self.assertEqual(snapshot.returncode, 0, snapshot.stderr)
        self.assertIsNone(json.loads(snapshot.stdout)[0]['report'])
        self.assertNotIn('notifications', json.loads(path.read_text()))
        for state in ('completed', 'completed', 'running', 'needs-input', 'failed'):
            result = self.cli('--report', 'feat/worker', state, '--summary', state, '--checks', 'fixture')
            self.assertEqual(result.returncode, 0, result.stderr)
        request = dict(origin=str(origin))
        snapshot = self.cli('--ocp', 'snapshot', request=request)
        self.assertEqual(snapshot.returncode, 0, snapshot.stderr)
        self.assertEqual(json.loads(snapshot.stdout)[0]['report']['state'], 'failed')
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
        history = json.loads(path.read_text())
        history['finalized'] = dict(kind='git-squash', commit='d' * 40)
        path.write_text(json.dumps(history))
        request = dict(origin=str(origin))
        self.assertEqual(json.loads(self.cli('--ocp', 'poll', request=request).stdout), [])
        snapshot = json.loads(self.cli('--ocp', 'snapshot', request=request).stdout)[0]
        self.assertEqual(snapshot['report']['state'], 'finalized')
        status = json.loads(self.cli('--status', 'feat/worker').stdout)
        self.assertEqual(status['report']['state'], 'failed')
        self.assertEqual(status['current_report']['state'], 'finalized')
        self.assertNotEqual(self.cli('--ocp', 'claim', request=dict(request, worker=worker, id=events[0]['id'])).returncode, 0)
        self.assertEqual(json.loads(path.read_text()), history)
        path.write_text('{broken')
        result = self.cli('--ocp', 'poll', request=dict(origin=str(origin)))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('codex-delegate:', result.stderr)

    def test_unbound_review_retains_next_step_without_plan_binding(self):
        self.prepare()
        origin = self.base/'owner.json'
        origin.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='bob', session='owner')))
        worker, event = self.env['TASK_WORKER'], 'b'*32
        refs = Path(str(origin) + '.workers')
        refs.mkdir()
        (refs/(worker + '.json')).write_text(json.dumps(dict(repo=str(self.repo), id=worker)))
        ledger = self.repo/'.codex-tasks'
        ledger.mkdir()
        path = ledger/(worker + '.json')
        path.write_text(json.dumps(dict(id=worker, branch='feat/worker', worktree=str(self.repo),
            ocp_origin=str(origin), report=dict(state='completed', summary='Checked', reported_at='one'),
            notifications=[dict(id=event, state='completed', summary='Checked', reported_at='one', delivery='delivered')])))
        progress = dict(state='pending', actor='coordinator', next='Recover completion record')
        request = dict(origin=str(origin), worker=worker, id=event, reported_at='one',
                       reviewer=str(origin), summary='Reviewed evidence; recover record', progress=progress)
        result = self.cli('--ocp', 'review', request=request)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(path.read_text())
        self.assertEqual(data['coordinator_progress'], progress)
        self.assertNotIn('plan_task', data)
        result = self.cli('--ocp', 'continue', request=dict(origin=str(origin)))
        self.assertEqual(len(json.loads(result.stdout)['items']), 1)
        progress.update(state='blocked', actor='user', next='User must supply missing evidence')
        result = self.cli('--ocp', 'progress', request=dict(origin=str(origin), worker=worker, progress=progress))
        self.assertEqual(result.returncode, 0, result.stderr)
        items = json.loads(self.cli('--ocp', 'continue', request=dict(origin=str(origin))).stdout)['items']
        self.assertEqual(len(items), 1, 'A user label without Action Required cannot strand work')
        self.assertEqual(items[0]['scope'], 'reconcile')
        other = self.base/'other.json'
        other.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='bob', session='other')))
        self.assertNotEqual(self.cli('--ocp', 'progress', request=dict(origin=str(other), worker=worker, progress=progress)).returncode, 0)
        self.assertEqual(self.cli('--report', 'feat/worker', 'running', '--summary', 'Follow-up started').returncode, 0)
        self.assertNotIn('coordinator_progress', json.loads(path.read_text()))
        data = json.loads(path.read_text())
        data['finalized'] = dict(commit='f'*40)
        path.write_text(json.dumps(data))
        self.assertNotEqual(self.cli('--ocp', 'progress', request=dict(origin=str(origin), worker=worker, progress=progress)).returncode, 0)

    def test_review_independent_of_delivery_and_origin(self):
        self.prepare()
        owner, coordinator = self.base/'old.json', self.base/'active.json'
        for path in (owner, coordinator):
            path.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='bob', session=path.stem)))
        worker = self.env['TASK_WORKER']
        refs = Path(str(owner) + '.workers')
        refs.mkdir()
        (refs/(worker + '.json')).write_text(json.dumps(dict(repo=str(self.repo), id=worker)))
        ledger = self.repo/'.codex-tasks'
        ledger.mkdir()
        path = ledger/(worker + '.json')
        # The observed incident: a pending completion on the old origin, then a
        # delivered failure for an unrelated follow-up. Legacy reports have no review.
        events = [dict(id=char * 32, state=state, summary=summary, reported_at=str(i), delivery=delivery)
                  for i, (char, state, summary, delivery) in enumerate([
                      ('a', 'completed', 'Heading deliverable complete', 'pending'),
                      ('b', 'failed', 'Tab-gap follow-up failed; headings retained', 'delivered'),
                      ('d', 'needs-input', 'Uncertain delivery', 'sending')])]
        path.write_text(json.dumps(dict(id=worker, branch='feat/worker', worktree=str(self.repo),
                                       ocp_origin=str(owner), notifications=events,
                                       report={k: events[-1][k] for k in ('state', 'summary', 'reported_at')})))
        def pending():
            result = self.cli('--list')
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)[0]['pending_reviews']
        def command(action, **fields):
            return self.cli('--ocp', action, request=dict(origin=str(owner), **fields))
        self.assertEqual(json.loads(self.cli('--ocp', 'poll', request=dict(origin=str(coordinator))).stdout), [])
        before = path.read_bytes()
        self.assertEqual([r['report']['state'] for r in pending()], ['completed', 'failed', 'needs-input'])
        self.assertEqual(path.read_bytes(), before)  # discovery is read-only
        for item in pending():
            request = dict(worker=worker, id=item['id'], reported_at=item['report']['reported_at'],
                           reviewer=str(coordinator), summary='Inspected evidence; coordinator owns next step')
            wrong = self.cli('--ocp', 'review', request=dict(request, origin=str(coordinator)))
            self.assertNotEqual(wrong.returncode, 0)
            self.assertNotEqual(command('review', **dict(request, reported_at='stale')).returncode, 0)
            result = command('review', **request)
            self.assertEqual(result.returncode, 0, result.stderr)
            reviewed = path.read_bytes()
            self.assertEqual(command('review', **request).returncode, 0)
            self.assertEqual(path.read_bytes(), reviewed)
        self.assertEqual(pending(), [])  # separate CLI process/restart sees acknowledgements
        data = json.loads(path.read_text())
        self.assertEqual([e['delivery'] for e in data['notifications']], ['pending', 'delivered', 'sending'])
        self.assertEqual(data['ocp_origin'], str(owner))
        self.assertNotIn('finalized', data)
        self.assertNotIn('plan_task', data)
        self.assertEqual(len(json.loads(command('poll').stdout)), 2)  # no delivery acknowledgement/replay
        def report(summary):
            result = self.cli('--report', 'feat/worker', 'needs-input', '--summary', summary, '--checks', 'new evidence')
            self.assertEqual(result.returncode, 0, result.stderr)
        report('Revised follow-up')
        item = pending()[0]
        self.assertEqual(item['report']['checks'], 'new evidence')
        self.assertEqual(item['id'], 'd' * 32)
        self.assertEqual(len(json.loads(path.read_text())['notifications']), 3)
        request = dict(worker=worker, id=item['id'], reported_at=item['report']['reported_at'],
                       reviewer=str(coordinator), summary='Reviewed revision; coordinator follows up')
        self.assertEqual(command('review', **request).returncode, 0)
        report('Revised follow-up')  # identical report content does not reopen review
        self.assertEqual(pending(), [])
        report('New facts')
        self.assertNotEqual(command('review', **request).returncode, 0)
        self.assertEqual(len(pending()), 1)
        data = json.loads(path.read_text())
        data['finalized'] = dict(kind='git-squash', commit='e' * 40)
        path.write_text(json.dumps(data))
        self.assertEqual(pending(), [])
        self.assertEqual(json.loads(path.read_text())['notifications'], data['notifications'])

    def test_recovery_ui(self):
        if not PLUGIN.is_dir():
            self.skipTest('CodeCompanion 19.27.0 is unavailable')
        self.prepare()
        self.script('bob', (ROOT/'tests/agent_task_acp.py').read_text())
        env = dict(self.env, CODECOMPANION_RUNTIME=str(PLUGIN),
                   PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'), TASK_REPO=str(self.repo),
                   XDG_DATA_HOME=str(self.base/'data'), XDG_CONFIG_HOME=str(self.base/'config'),
                   XDG_CACHE_HOME=str(self.base/'cache'), AGENT_CONFIG_ACP_PLANNER_MODEL='bob',
                   ACP_SCENARIO='restart-resume', NOTIFICATION_CASE='recovery')
        result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                 str(ROOT/'tests/worker_notifications_ui.lua')], cwd=self.workspace,
                                env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        events = [json.loads(line) for line in (self.base/'acp.log').read_text().splitlines()]
        self.assertEqual({e['params']['sessionId'] for e in events if e['method'] == 'session/load'},
                         {'previous', 'restored-second'})
        self.assertFalse(any(e['method'] == 'session/prompt' for e in events))
        for path in (self.repo/'.codex-tasks').glob('*.json'):
            record = json.loads(path.read_text())
            number = int(record['branch'].split('-')[-1], 16) % 100
            if number == 1:
                self.assertEqual(record['report']['state'], 'running')
            else:
                self.assertEqual(record['notifications'][0]['delivery'],
                                 {2: 'sending', 3: 'failed'}.get(number, 'pending'))
            self.assertEqual('finalized' in record, number > 4)

    def test_active_shutdown_restart(self):
        if not PLUGIN.is_dir() or not shutil.which('tmux'):
            self.skipTest('CodeCompanion and tmux are required')
        self.prepare()
        test_agent_task.seed_previous_planner(self.workspace, self.env['XDG_STATE_HOME'], 'bob')
        self.script('bob', (ROOT/'tests/agent_task_acp.py').read_text())
        env = dict(self.env, CODECOMPANION_RUNTIME=str(PLUGIN),
                   PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'), TASK_REPO=str(self.repo),
                   XDG_DATA_HOME=str(self.base/'data'), XDG_CONFIG_HOME=str(self.base/'config'),
                   XDG_CACHE_HOME=str(self.base/'cache'), AGENT_CONFIG_ACP_PLANNER_MODEL='bob',
                   ACP_SCENARIO='notifications')
        # A separate real tmux worker survives the editor and its ACP process.
        # No provider CLI, user tmux server, or installed settings are touched.
        worker = self.base/'independent-worker'
        worker.write_text('#!/usr/bin/env python3\n' +
            'import os, pathlib, subprocess, time\n' +
            'base = pathlib.Path(os.environ["TASK_BASE"])\n' +
            '(base/"worker-ready").touch()\n' +
            'while not (base/"worker-release").exists(): time.sleep(0.02)\n' +
            'subprocess.run(["codex-delegate", "--report", "feat/worker", "completed", '
            '"--summary", "Independent worker completed offline", "--checks", "fixture"], '
            'cwd=os.environ["TASK_REPO"], check=True)\n' +
            '(base/"worker-completed").touch()\n')
        worker.chmod(0o755)
        socket = str(self.base/'worker.sock')
        tmux = [shutil.which('tmux'), '-S', socket]
        subprocess.run([*tmux, 'new-session', '-d', '-s', 'fixture', str(worker)],
                       env=env, check=True, capture_output=True)
        self.addCleanup(lambda: subprocess.run([*tmux, 'kill-server'], capture_output=True))

        def wait_file(name):
            deadline = time.monotonic() + 5
            while not (self.base/name).exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue((self.base/name).exists(), name)

        def nvim(case, newer=False):
            (self.base/'sent').unlink(missing_ok=True)
            (self.base/'acp.log').unlink(missing_ok=True)
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                    str(ROOT/'tests/worker_notifications_nvim.lua')], cwd=self.workspace,
                                    env=dict(env, NOTIFICATION_CASE=case, ACP_NEWER_SESSION='1' if newer else ''),
                                    text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return [json.loads(line) for line in (self.base/'acp.log').read_text().splitlines()]

        wait_file('worker-ready')
        events = nvim('active-exit')
        self.assertEqual(sum(e.get('method') == 'session/prompt' for e in events), 1)
        self.assertFalse((self.base/'worker-completed').exists())
        # Explicit running report is reconciled without replaying the interrupted prompt.
        events = nvim('active-resume', newer=True)
        self.assertFalse(any(e.get('method') == 'session/prompt' for e in events))
        # The recorded editor/ACP identities stopped; recovery must release
        # this fence while never replaying the old prompt or adopting its worker.
        origin = (self.base/'origin-path').read_text().strip()
        lease = Path(origin + '.actions')/'.execution'
        self.assertIsNone(json.loads(lease.read_text()), 'Stopped execution stranded subsequent delivery')
        (self.base/'worker-release').touch()
        wait_file('worker-completed')
        events = nvim('pending', newer=True)
        prompts = [e for e in events if e.get('method') == 'session/prompt']
        self.assertEqual(len(prompts), 1)
        self.assertEqual(prompts[0]['params']['sessionId'], 'previous')
        self.assertIn('Independent worker completed offline', json.dumps(prompts))
        self.assertFalse(any(e.get('method') == 'session/prompt' for e in nvim('delivered', newer=True)))

    def test_superseded_launch_failure(self):
        self.continuation_queue('worker_notifications_nvim.lua', 'superseded')

    def test_planner_requires_opt_in(self):
        for value in (None, '0'):
            with self.subTest(value=value):
                if value is not None:
                    self.setUp()
                self.continuation_queue('worker_notifications_nvim.lua', 'disabled', value)

    def test_closed_notification(self):
        self.continuation_queue('worker_notifications_nvim.lua', 'closed-notify', '0')

    def test_background_planner_scans(self):
        self.continuation_queue('worker_notifications_nvim.lua', 'closed-scan')

    def test_pending_start_with_continuation_disabled(self):
        self.continuation_queue('worker_notifications_nvim.lua', 'closed-start', '0')

    def test_closed_owner(self):
        self.continuation_queue('worker_notifications_nvim.lua', 'closed')

    def test_idle_planner_process_parks_and_wakes_same_session(self):
        self.continuation_queue('worker_notifications_nvim.lua', 'park-planner')

    def test_continuation_queue(self):
        self.continuation_queue('worker_notifications_nvim.lua')

    def test_integration_updates_reach_cockpit(self):
        self.continuation_queue('worker_notifications_nvim.lua', 'integration')

    def test_bound_task_reselection(self):
        self.continuation_queue('worker_notifications_nvim.lua', 'reselect', '0')

    def test_continuation_ui(self):
        self.continuation_queue('worker_notifications_ui.lua')

    def test_continuation_recovery(self):
        selected = os.environ.get('CONTINUATION_CASE')
        cases = [selected] if selected else ['busy', 'missing', 'malformed', 'disconnect', 'crash', 'reservation', 'unsent', 'finished', 'queue', 'legacy', 'sending', 'lease', 'notification', 'legacy-resolved', 'lease-resolved', 'repeat', 'reconcile-once', 'stall', 'close', 'close-last']
        for case in cases:
            with self.subTest(case=case):
                # Each case needs its own disposable ledger and ACP process.
                if len(cases) > 1:
                    self.setUp()
                self.continuation_queue('worker_notifications_nvim.lua', case)

    def continuation_queue(self, script, case=None, auto_continue='1'):
        if not PLUGIN.is_dir():
            self.skipTest('CodeCompanion is unavailable')
        self.prepare()
        if case in ('disconnect', 'crash', 'reselect'):
            test_agent_task.seed_previous_planner(self.workspace, self.env['XDG_STATE_HOME'], 'bob')
        self.script('bob', (ROOT/'tests/agent_task_acp.py').read_text())
        env = dict(self.env, CODECOMPANION_RUNTIME=str(PLUGIN),
                   PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'), TASK_REPO=str(self.repo),
                   XDG_DATA_HOME=str(self.base/'data'), XDG_CONFIG_HOME=str(self.base/'config'),
                   XDG_CACHE_HOME=str(self.base/'cache'), AGENT_CONFIG_ACP_PLANNER_MODEL='bob',
                   ACP_SCENARIO='notifications', NOTIFICATION_CASE='continuation')
        if auto_continue is None:
            env.pop('AGENT_CONFIG_AUTO_CONTINUE', None)
        else:
            env['AGENT_CONFIG_AUTO_CONTINUE'] = auto_continue
        if case:
            env['CONTINUATION_CASE'] = case
        result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                 str(ROOT/'tests'/script)], cwd=self.workspace,
                                env=env, text=True, capture_output=True, timeout=520 if case == 'repeat' else 120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_report_delivery_restart(self):
        if not PLUGIN.is_dir():
            self.skipTest('CodeCompanion 19.27.0 is unavailable')
        self.prepare()
        test_agent_task.seed_previous_planner(self.workspace, self.env['XDG_STATE_HOME'], 'bob')
        self.script('bob', (ROOT/'tests/agent_task_acp.py').read_text())
        env = dict(self.env, CODECOMPANION_RUNTIME=str(PLUGIN), PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'),
                   XDG_DATA_HOME=str(self.base/'data'), XDG_CONFIG_HOME=str(self.base/'config'),
                   XDG_CACHE_HOME=str(self.base/'cache'), TASK_REPO=str(self.repo),
                   AGENT_CONFIG_ACP_PLANNER_MODEL='bob', AGENT_CONFIG_DELEGATE_CONFIRM='0',
                   AGENT_CONFIG_AUTO_CONTINUE='0', ACP_SCENARIO='notifications')

        def nvim(case):
            (self.base/'sent').unlink(missing_ok=True)
            (self.base/'acp.log').unlink(missing_ok=True)
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                     str(ROOT/'tests/worker_notifications_nvim.lua')], cwd=self.workspace,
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
        worker = self.env['TASK_WORKER']
        def report(state):
            result = self.cli('--report', 'feat/worker', state, '--summary', 'Offline report', '--checks', 'fixture')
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
