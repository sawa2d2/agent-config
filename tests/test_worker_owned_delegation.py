"""Isolated watcher-to-tmux delivery; a dummy is not a real Codex validation."""
import json
import os
import sys
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest

ROOT = Path(os.environ.get('WORKER_TEST_ROOT', Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT / 'lib'))
from delegate_registry import branch_key


class WorkerOwned(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-qb', 'feat/worker', str(self.repo)], check=True)
        self.socket = str(self.base / 'tmux.sock')
        self.env = dict(os.environ, AGENT_CONFIG_AUTO_CONTINUE='1', TMUX=self.socket + ',0,0',
                        XDG_STATE_HOME=str(self.base / 'state'))
        self.thread = '11111111-2222-3333-4444-555555555555'
        self.env.update(CODEX_THREAD_ID=self.thread, CODEX_HOME=str(self.base / 'codex-home'))
        self.rollout = self.base / 'codex-home/sessions/2026/12/07' / ('rollout-test-' + self.thread + '.jsonl')
        self.rollout.parent.mkdir(parents=True)
        self.rollout.write_text(json.dumps(dict(type='session_meta', timestamp='2026-12-07T11:00:00Z', payload=dict(
            id=self.thread, cwd=str(self.repo)))) + '\n')
        self.event('task_complete', 'initial')
        dummy = self.base / 'codex'
        dummy.write_text('import sys, json, os, subprocess\n'
            'from pathlib import Path\n'
            'path = Path(sys.argv[1])\n'
            'Path(sys.argv[2]).write_text(str(os.getpid()))\n'
            'for number, line in enumerate(sys.stdin):\n'
            ' if line.strip() == "RECOVER":\n'
            '  request=json.loads((Path(sys.argv[2]).parent/"recovery.json").read_text())\n'
            '  result=subprocess.run(request["args"],env=request["env"],capture_output=True,text=True)\n'
            '  (Path(sys.argv[2]).parent/"recovery-result").write_text(json.dumps({"code":result.returncode,"error":result.stderr}))\n'
            '  continue\n'
            ' with path.open("a") as stream:\n'
            '  stream.write(json.dumps({"type":"response_item","payload":{"role":"user","content":[{"type":"input_text","text":line}]}})+"\\n")\n'
            '  for kind in ("task_started", "task_complete"):\n'
            '   stream.write(json.dumps({"type":"event_msg","payload":{"type":kind,"turn_id":str(number)}})+"\\n")\n'
            ' with open(sys.argv[3], "a") as stream: stream.write(line)\n')
        cmd = shlex.join(['python3', str(dummy), str(self.rollout), str(self.base / 'pid'), str(self.base / 'received'), 'resume', self.thread])
        result = subprocess.run(['tmux', '-S', self.socket, 'new-session', '-d', '-s', 'isolated',
                                 '-c', str(self.repo), '-P', '-F', '#{pane_id}', cmd], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.addCleanup(lambda: subprocess.run(['tmux', '-S', self.socket, 'kill-server'], capture_output=True))
        self.pane = result.stdout.strip()
        self.wait(lambda: (self.base / 'pid').exists())
        pid = int((self.base / 'pid').read_text())
        started = subprocess.check_output(['ps', '-p', str(pid), '-o', 'lstart='], text=True).strip()
        self.origin = self.base / 'state/nvim/agent-config/cockpit/origins/planner.json'
        self.save(self.origin, dict(workspace=str(self.base), adapter='codex', session='planner'))
        self.identity = branch_key(self.repo, 'feat/worker')
        self.tmux('set-option', '-p', '-t', self.pane, '@codex_delegate_task', self.identity)
        self.worker = dict(id=self.identity, repo=str(self.repo), ocp_origin=str(self.origin), branch='feat/worker',
            worktree=str(self.repo), plan_tasks=[], prompt='Perform the authorized isolated task.',
            launch='verified', codex_session=dict(id=self.thread, home=str(self.base / 'codex-home')),
            pane=self.pane, pane_pid=self.tmux('display-message', '-p', '-t', self.pane, '#{pane_pid}'),
            tmux_server=self.tmux('display-message', '-p', '-t', self.pane, '#{pid}'),
            report=dict(state='running', reported_at='initial', summary='Working'), notifications=[])
        route = {key: self.worker[key] for key in ('branch', 'worktree', 'plan_tasks', 'codex_session', 'pane', 'pane_pid', 'tmux_server')}
        route.update(repo=str(self.repo), process=dict(pid=pid, started=started))
        self.worker['execution'] = dict(owner='worker', acknowledged_at='initial', route=route)
        self.ledger = self.repo / '.codex-tasks' / (self.identity + '.json')
        self.save(self.ledger, self.worker)
        self.save(Path(str(self.origin) + '.workers') / (self.identity + '.json'), dict(repo=str(self.repo), id=self.identity))

    def save(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def tmux(self, *args):
        return subprocess.check_output(['tmux', '-S', self.socket, *args], text=True).strip()

    def event(self, kind, turn):
        with self.rollout.open('a') as stream:
            stream.write(json.dumps(dict(type='event_msg', payload=dict(type=kind, turn_id=turn))) + '\n')

    def wait(self, predicate):
        until = time.monotonic() + 5
        while not predicate() and time.monotonic() < until:
            time.sleep(.01)
        self.assertTrue(predicate(), 'Isolated dummy did not produce expected evidence')

    def tick(self, **extra):
        result = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--ocp', 'worker-tick'],
            input=json.dumps(dict(directory=str(self.origin.parent), workspace=str(self.base),
                                 editor_pid=os.getpid(), **extra)), env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def received(self):
        path = self.base / 'received'
        return len(path.read_text().splitlines()) if path.exists() else 0

    def bind_todo(self):
        import hashlib
        identity = 'c' * 32
        branch = 'refs/heads/feat/worker'
        binding = self.repo / '.git' / ('plan-task-' + hashlib.sha256(branch.encode()).hexdigest() + '.json')
        self.save(binding, dict(id=identity))
        self.worker['plan_tasks'] = [identity]
        self.worker['execution']['route']['plan_tasks'] = [identity]
        self.save(self.ledger, self.worker)
        task_path = self.base / 'state/agent-config/plan-tasks' / (identity + '.json')
        task = dict(id=identity, repo=str(self.repo), binding=str(binding), branch=branch,
                    continuation_origin=str(self.origin), progress=dict(state='pending', actor='worker', next='Perform authorized work'))
        self.save(task_path, task)
        return task_path, task

    def test_spec_completion(self):
        spec = self.ledger.with_suffix('.spec')
        requirements = dict(alpha=dict(requirement='Write alpha', expected='alpha contains A'),
                            beta=dict(requirement='Write beta', expected='beta contains B'))
        self.save(spec, dict(revision='v1', requirements=requirements))
        self.worker['spec'] = str(spec)
        self.save(self.ledger, self.worker)

        def complete(revision, results):
            checks = json.dumps(dict(revision=revision, results=results))
            return subprocess.run([str(ROOT/'bin/codex-delegate'), '--report', self.worker['branch'], 'completed',
                '--summary', 'Checked files', '--checks', checks], cwd=self.repo, env=self.env,
                text=True, capture_output=True)

        results = dict(alpha=dict(status='pass', evidence='cat alpha returned A'))
        self.assertNotEqual(complete('v1', results).returncode, 0)
        self.assertEqual(json.loads(self.ledger.read_text())['report']['state'], 'running')
        self.tick()
        self.wait(lambda: self.received() > 0)
        self.assertIn(str(spec), (self.base/'received').read_text())
        results['beta'] = dict(status='fail', evidence='cat beta missing')
        self.assertNotEqual(complete('v1', results).returncode, 0)
        results['beta'] = dict(status='pass', evidence='cat beta returned B')
        accepted = complete('v1', results)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        extra = self.base/'extra.json'
        self.save(extra, dict(gamma=dict(requirement='Write gamma', expected='gamma contains C')))
        command = [str(ROOT/'bin/agent-send'), '--origin', str(self.origin), '--repo', str(self.repo), '--revise-worker', 'feat/worker',
                   '--window', self.tmux('display-message', '-p', '-t', self.pane, '#{window_id}'),
                   '--add-requirements', str(extra), 'Add gamma']
        self.action(dict(op='set', worker=self.identity, title='Merge', category='merge', request='Ready'))
        self.assertEqual(self.tick()[0]['state'], 'waiting')
        sent = subprocess.run(command, env=self.env, text=True, capture_output=True)
        self.assertEqual(sent.returncode, 0, sent.stderr)
        self.wait(lambda: self.received() == 2)
        self.assertIn(str(spec), (self.base/'received').read_text().splitlines()[-1])
        self.assertEqual(self.action(dict(op='list')), [])
        revised = json.loads(spec.read_text())
        self.assertEqual(set(revised['requirements']), {'alpha', 'beta', 'gamma'})
        self.assertIsNone(json.loads(self.ledger.read_text())['report'])
        results['gamma'] = dict(status='pass', evidence='cat gamma returned C')
        self.assertIn('Stale spec revision', complete('v1', results).stderr)
        accepted = complete(revised['revision'], results)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)

    def test_worker_tick_requires_opt_in(self):
        self.bind_todo()
        for value in (None, '0'):
            with self.subTest(value=value):
                if value is None:
                    self.env.pop('AGENT_CONFIG_AUTO_CONTINUE')
                else:
                    self.env['AGENT_CONFIG_AUTO_CONTINUE'] = value
                self.assertEqual(self.tick(), [])
                self.assertEqual(self.received(), 0)

    def test_closed_planner_100_retriggers_and_wait_fences(self):
        task_path, task = self.bind_todo()
        # No Planner process or ACP exists. Only the plan watcher invokes ticks.
        for number in range(100):
            self.tick()
            self.wait(lambda: self.received() == number + 1)
        self.tick(paused=True)
        self.assertEqual(self.received(), 100)
        self.event('task_started', 'busy')
        self.tick()
        self.assertEqual(self.received(), 100)
        self.event('task_complete', 'busy')
        action = Path(str(self.origin) + '.actions') / ('b' * 32 + '.json')
        self.save(action, dict(id='b' * 32, origin=str(self.origin), worker=self.identity,
                              worker_session=self.worker['codex_session'], status='open',
                              category='merge', request='Exact human approval needed'))
        self.tick()
        self.assertEqual(self.received(), 100)

    def test_auto_merge_completed_report_retriggers_until_receipt(self):
        task_path, task = self.bind_todo()
        self.review_fixture()
        plan = self.base / 'plan.md'
        plan.write_text(f'# Repo\n```agent-target\npath: {self.repo}\nmerge: auto\nverify: make check\n```\n'
                        '- task <!-- agent-task:' + task['id'] + ' -->\n')
        task.update(source=str(plan), auto_merge=['make', 'check'])
        self.save(task_path, task)
        self.worker['spec'] = str(self.ledger.with_suffix('.spec'))
        self.save(self.ledger, self.worker)
        for count in (1, 2):
            self.assertEqual(self.tick()[0]['state'], 'sent')
            self.wait(lambda: self.received() == count)
        self.assertIn('agent-task finish --auto', (self.base / 'received').read_text())
        self.assertFalse(json.loads(task_path.read_text()).get('completed'))

    def test_completed_report_handoff_wait_and_new_assignment(self):
        task_path, task = self.bind_todo()
        self.review_fixture()
        self.tick()
        self.wait(lambda: self.received() == 1)
        self.assertIn('actual next owner', (self.base / 'received').read_text())
        # Repeating identical report content retains the notification revision.
        self.worker['report'] = dict(self.worker['report'], reported_at='repeated')
        self.save(self.ledger, self.worker)
        for _ in range(3):
            self.assertEqual(self.tick()[0]['state'], 'waiting')
        self.assertEqual(self.received(), 1)
        self.assertNotIn('finalized', json.loads(self.ledger.read_text()))
        self.assertFalse(json.loads(task_path.read_text()).get('completed'))
        task['progress']['next'] = 'Verify the newly assigned correction'
        self.save(task_path, task)
        for count in (2, 3):
            self.assertEqual(self.tick()[0]['state'], 'sent')
            self.wait(lambda: self.received() == count)

    def test_aborted_handoff_remains_actionable(self):
        self.review_fixture()
        self.assertEqual(self.tick()[0]['state'], 'sent')
        self.wait(lambda: self.received() == 1)
        self.event('turn_aborted', '0')
        self.assertEqual(self.tick()[0]['state'], 'sent')
        self.wait(lambda: self.received() == 2)
        self.assertEqual(self.tick()[0]['state'], 'waiting')

    def test_coordinator_next_step_waits_for_worker_assignment(self):
        task_path, task = self.bind_todo()
        task['progress'].update(actor='coordinator', next='Inspect the handoff')
        self.save(task_path, task)
        self.assertEqual(self.tick()[0]['state'], 'waiting')
        self.assertEqual(self.received(), 0)
        task['progress'].update(actor='worker', next='Implement the correction')
        self.save(task_path, task)
        self.assertEqual(self.tick()[0]['state'], 'sent')
        self.wait(lambda: self.received() == 1)

    def test_new_assignment_before_first_completed_report_tick(self):
        task_path, task = self.bind_todo()
        self.review_fixture()
        self.worker['report']['reported_at'] = '2026-12-09T10:00:00+00:00'
        self.save(self.ledger, self.worker)
        task['progress_history'] = [dict(progress=task['progress'], at='2026-12-09T19:01:00+09:00')]
        self.save(task_path, task)
        for count in (1, 2):
            self.assertEqual(self.tick()[0]['state'], 'sent')
            self.wait(lambda: self.received() == count)
        self.assertNotIn('actual next owner', (self.base / 'received').read_text())

    def test_changed_endpoint_is_not_idle(self):
        self.tmux('set-option', '-p', '-t', self.pane, '@codex_delegate_task', 'different')
        state = self.tick()
        self.assertEqual(self.received(), 0)
        self.assertIn('identity', json.dumps(state).lower())

    def action(self, request):
        result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'],
            input=json.dumps(dict(origin=str(self.origin), **request)), env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_manual_response_uses_exact_worker_and_remains_open(self):
        self.env.pop('AGENT_CONFIG_AUTO_CONTINUE')
        item = self.action(dict(op='set', worker=self.identity, title='Inspect result',
                                category='manual', request='Report the actual result', human_reason='Only you can see the device', expected='Device is online'))
        listed = self.action(dict(op='list'))[0]
        self.action(dict(op='worker-send', id=item['id'], execution=listed['execution'],
                         response='Observed expected result', response_revision=0,
                         expected=dict(category='manual', request=item['request'])))
        self.wait(lambda: self.received() == 1)
        self.assertEqual(self.action(dict(op='list'))[0]['status'], 'open')
        self.tick()
        self.assertEqual(self.received(), 1)

    def fail_transport(self, command):
        self.bind_todo()
        wrapper = self.base / 'tmux'
        wrapper.write_text(f'#!/bin/sh\nif [ "$1" = {command} ]; then exit 1; fi\nexec ' +
                           shlex.quote(shutil.which('tmux')) + ' "$@"\n')
        wrapper.chmod(0o755)
        self.env['PATH'] = str(self.base) + os.pathsep + self.env['PATH']
        self.assertIn(command, self.tick()[0]['reason'])
        self.assertEqual(self.received(), 0)
        wrapper.unlink()

    def test_uncertain_paste_waits_for_later_input(self):
        self.fail_transport('if-shell')
        path = Path(str(self.origin) + '.actions/.continuations-' + self.identity)
        flight = json.loads(path.read_text())
        self.assertEqual(flight['state'], 'sending')
        flight['expires'] = 0
        self.save(path, flight)
        with sqlite3.connect(self.base/'codex-home/queue_1.sqlite') as db:
            db.execute('CREATE TABLE queued_items(thread_id TEXT)')
        self.assertEqual(self.tick()[0]['state'], 'waiting')
        self.assertEqual(json.loads(path.read_text()), flight)
        self.assertEqual(self.received(), 0)

    def test_failed_buffer_releases_worker(self):
        self.fail_transport('load-buffer')
        self.assertEqual(self.tick()[0]['state'], 'sent')
        self.wait(lambda: self.received() == 1)

    def test_expired_reservation_recovers_and_process_loss_blocks(self):
        self.bind_todo()
        path = Path(str(self.origin) + '.actions/.continuations-' + self.identity)
        self.save(path, dict(state='queued', expires=time.time() + 120, token='reserved'))
        self.assertEqual(self.tick()[0]['state'], 'waiting')
        self.save(path, dict(state='queued', expires=0, token='expired'))
        self.assertEqual(self.tick()[0]['state'], 'sent')
        self.wait(lambda: self.received() == 1)
        self.tmux('kill-pane', '-t', self.pane)
        self.assertEqual(self.tick()[0]['state'], 'blocked')
        self.assertEqual(self.received(), 1)

    def test_disconnected_worker_exposes_exact_recovery_without_send(self):
        self.bind_todo()
        self.worker['execution']['route']['process']['started'] = 'stopped process'
        self.save(self.ledger, self.worker)
        result = self.tick()[0]
        self.assertEqual(result['state'], 'blocked')
        self.assertIn('resume ' + self.thread, result['reason'])
        self.assertIn('--ack-worker-ownership', result['reason'])
        self.assertIn(self.worker['worktree'], result['reason'])
        self.assertEqual(self.received(), 0)

    def test_late_first_ack_recovers_failed_start(self):
        self.bind_todo()
        self.worker['execution_policy'] = 'worker'
        self.worker['orchestration'] = dict(mode='detached')
        self.worker['role_sessions'] = {}
        self.worker['launch'] = 'failed'
        self.worker['launch_error'] = 'startup report timeout'
        self.worker['report'] = None
        del self.worker['execution']
        self.save(self.ledger, self.worker)
        self.save(self.base / 'recovery.json', dict(args=[str(ROOT / 'bin/codex-delegate'),
            '--report', self.worker['branch'], 'running', '--ack-worker-ownership', '--summary', 'Started'],
            env=dict(self.env, CODEX_THREAD_ID=self.thread, CODEX_HOME=str(self.base / 'codex-home'))))
        self.tmux('send-keys', '-t', self.pane, 'RECOVER', 'Enter')
        self.wait(lambda: (self.base / 'recovery-result').exists())
        result = json.loads((self.base / 'recovery-result').read_text())
        self.assertEqual(result['code'], 0, result['error'])
        updated = json.loads(self.ledger.read_text())
        self.assertEqual(updated['launch'], 'verified')
        self.assertEqual(updated['execution']['owner'], 'worker')
        self.assertEqual(updated['execution']['route']['plan_tasks'], self.worker['plan_tasks'])
        self.assertEqual(updated['id'], self.identity)
        self.assertEqual(self.received(), 0)

    def test_failed_start_rejects_uncertain_ownership(self):
        self.bind_todo()
        self.worker['execution_policy'] = 'worker'
        self.worker['orchestration'] = dict(mode='detached')
        self.worker['role_sessions'] = {}
        self.worker['launch'] = 'failed'
        self.worker['report'] = None
        del self.worker['execution']
        self.save(self.ledger, self.worker)
        self.tmux('set-option', '-p', '-t', self.pane, '@codex_delegate_task', 'different-worker')
        self.save(self.base / 'recovery.json', dict(args=[str(ROOT / 'bin/codex-delegate'),
            '--report', self.worker['branch'], 'running', '--ack-worker-ownership', '--summary', 'Started'],
            env=dict(self.env, CODEX_THREAD_ID=self.thread, CODEX_HOME=str(self.base / 'codex-home'))))
        self.tmux('send-keys', '-t', self.pane, 'RECOVER', 'Enter')
        self.wait(lambda: (self.base / 'recovery-result').exists())
        result = json.loads((self.base / 'recovery-result').read_text())
        self.assertNotEqual(result['code'], 0)
        self.assertIn('tmux identity mismatch', result['error'])
        self.assertEqual(json.loads(self.ledger.read_text()), self.worker)
        self.assertEqual(self.received(), 0)

    def test_resumed_exact_worker_reack_preserves_uncertain_delivery(self):
        self.bind_todo()
        self.worker['execution_policy'] = 'worker'
        self.worker['orchestration'] = dict(mode='detached')
        self.worker['role_sessions'] = dict(reviewers=[dict(id='retained-reviewer', home='/fixture')])
        self.worker['execution']['route']['process']['started'] = 'dead original process'
        self.save(self.ledger, self.worker)
        path = Path(str(self.origin) + '.actions/.continuations-' + self.identity)
        flight = dict(state='sending', token='unconfirmed', offset=self.rollout.stat().st_size)
        self.save(path, flight)
        self.assertEqual(self.tick()[0]['state'], 'blocked')
        self.save(self.base / 'recovery.json', dict(args=[str(ROOT / 'bin/codex-delegate'),
            '--report', self.worker['branch'], 'running', '--ack-worker-ownership', '--summary', 'Exact dummy resumed'],
            env=dict(self.env, CODEX_THREAD_ID=self.thread, CODEX_HOME=str(self.base / 'codex-home'))))
        self.tmux('send-keys', '-t', self.pane, 'RECOVER', 'Enter')
        self.wait(lambda: (self.base / 'recovery-result').exists())
        result = json.loads((self.base / 'recovery-result').read_text())
        self.assertEqual(result['code'], 0, result['error'])
        updated = json.loads(self.ledger.read_text())
        self.assertIn('recovered_at', updated['execution'])
        self.assertEqual(updated['role_sessions']['reviewers'], self.worker['role_sessions']['reviewers'])
        self.assertEqual(updated['role_sessions']['worker'], self.worker['codex_session'])
        self.assertEqual(json.loads(path.read_text()), flight)
        self.assertEqual(self.tick()[0]['state'], 'waiting')
        self.assertEqual(self.received(), 0)
        # Only independent delivery + terminal lifecycle evidence releases the fence.
        with self.rollout.open('a') as stream:
            stream.write(json.dumps(dict(type='response_item', payload=dict(role='user', content=['unconfirmed']))) + '\n')
        self.event('task_complete', 'recovered-turn')
        self.assertEqual(self.tick()[0]['state'], 'sent')
        self.wait(lambda: self.received() == 1)

    def test_action_resolution_unblocks_same_worker(self):
        self.bind_todo()
        item = self.action(dict(op='set', worker=self.identity, title='Fixture choice',
                                category='decision', request='Choose fixture option'))
        # A null released reservation must not block the ordinary human route.
        self.save(Path(str(self.origin) + '.actions/.continuations-' + self.identity), None)
        self.action(dict(op='worker-send', id=item['id'], execution=self.worker['execution'],
                         response='Option one', expected=dict(category='decision', request=item['request'])))
        self.wait(lambda: self.received() == 1)
        self.assertEqual(self.tick()[0]['state'], 'waiting')
        self.action(dict(op='resolve', id=item['id'], resolution='Fixture worker handled the supplied choice'))
        self.assertEqual(self.tick()[0]['state'], 'sent')
        self.wait(lambda: self.received() == 2)

    def test_incomplete_lifecycle_never_becomes_idle(self):
        with self.rollout.open('a') as stream:
            stream.write('{"type":')
        self.assertEqual(self.tick()[0]['state'], 'blocked')
        self.assertEqual(self.received(), 0)

    def test_uncertain_send_is_not_replayed(self):
        self.save(Path(str(self.origin) + '.actions/.continuations-' + self.identity),
                  dict(state='sending', token='unobserved-input', offset=self.rollout.stat().st_size))
        for _ in range(3):
            self.assertEqual(self.tick()[0]['state'], 'waiting')
        self.assertEqual(self.received(), 0)

    def test_pause_survives_new_poll_process_and_resume(self):
        self.tick(set_paused=True)
        self.assertIn('paused', self.tick()[0]['reason'])
        self.assertEqual(self.received(), 0)
        self.tick(set_paused=False)
        self.tick()
        self.wait(lambda: self.received() == 1)

    def test_transferred_report_never_enters_planner_delivery(self):
        self.worker['report'] = dict(state='completed', reported_at='one', summary='Finished turn')
        self.worker['notifications'] = [dict(id='b' * 32, report=self.worker['report'],
            state='completed', reported_at='one', delivery='pending')]
        self.save(self.ledger, self.worker)
        result = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--ocp', 'poll'],
            input=json.dumps(dict(origin=str(self.origin))), env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [])
        self.tick()
        self.wait(lambda: self.received() == 1)
        self.assertEqual(json.loads(self.ledger.read_text())['notifications'][0]['delivery'], 'pending')

    def test_transferred_action_rejects_planner_claim(self):
        item = self.action(dict(op='set', worker=self.identity, title='Choose',
                                category='decision', request='Choose the next authorized option'))
        result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'],
            input=json.dumps(dict(origin=str(self.origin), op='claim', id=item['id'],
                response='Option one', expected=dict(category='decision', request=item['request']))),
            env=self.env, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Planner delivery is forbidden', result.stdout + result.stderr)
        self.assertEqual(self.received(), 0)

    def test_bound_todo_withdrawal_completion_and_reconciliation(self):
        task_path, task = self.bind_todo()
        task['progress'] = dict(state='withdrawn', actor='none', next='Withdrawn')
        self.save(task_path, task)
        self.assertEqual(self.tick()[0]['state'], 'done')
        task['progress'] = dict(state='blocked', actor='user')
        self.save(task_path, task)
        self.tick()
        self.wait(lambda: self.received() == 1)
        self.assertIn('reconcile only', (self.base / 'received').read_text())
        task['completed'] = True
        self.save(task_path, task)
        self.assertEqual(self.tick()[0]['state'], 'done')
        self.assertEqual(self.received(), 1)

    def review_fixture(self):
        for key, value in [('user.name', 'Fixture'), ('user.email', 'fixture@example.invalid')]:
            subprocess.run(['git', '-C', str(self.repo), 'config', key, value], check=True)
        (self.repo / '.git/info/exclude').write_text('/.codex-tasks/\n')
        (self.repo / 'result.txt').write_text('Verified result\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'result.txt'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-qm', 'Fixture result'], check=True)
        commit = subprocess.check_output(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'], text=True).strip()
        report = dict(state='completed', reported_at='one', summary='Result', checks='Verified result', commits=[commit])
        review = dict(commit=commit, reported_at='one', notification='b' * 32, verdict='approved',
                      session=dict(id='22222222-2222-3333-4444-555555555555', home=str(self.base / 'reviewer')))
        self.worker.update(report=report, notifications=[dict(id='b' * 32, state='completed',
            report=report, reported_at='one', delivery='pending', review=review)])
        self.save(self.ledger, self.worker)

    def test_scoped_revision_refreshes_merge_without_mandatory_independent_review(self):
        self.review_fixture()
        self.assertEqual(self.tick()[0]['state'], 'sent')
        self.wait(lambda: self.received() == 1)
        stale = self.action(dict(op='set', worker=self.identity, title='Merge', category='merge', request='Ready'))
        self.assertEqual(self.tick()[0]['state'], 'waiting')
        window = self.tmux('display-message', '-p', '-t', self.pane, '#{window_id}')
        self.event('task_started', 'busy-correction')
        busy = subprocess.run([str(ROOT / 'bin/agent-send'), '--window', window,
            '--origin', str(self.origin), '--repo', str(self.repo), '--revise-worker', 'feat/worker', '--', 'Must not interrupt'],
            env=self.env, text=True, capture_output=True)
        self.assertNotEqual(busy.returncode, 0)
        self.assertEqual([item['id'] for item in self.action(dict(op='list'))], [stale['id']])
        self.assertEqual(self.received(), 1)
        self.event('task_complete', 'busy-correction')
        result = subprocess.run([str(ROOT / 'bin/agent-send'), '--window', window,
            '--origin', str(self.origin), '--repo', str(self.repo), '--revise-worker', 'feat/worker', '--', 'Accepted scoped correction'],
            env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.wait(lambda: self.received() == 2)
        self.assertEqual(self.action(dict(op='list')), [])
        self.assertEqual(self.tick()[0]['state'], 'sent')
        self.wait(lambda: self.received() == 3)
        # Worker ownership keeps its existing optional independent review policy.
        self.worker['report'] = dict(self.worker['report'], reported_at='revised', summary='Revised and verified')
        self.worker['notifications'][0]['report'] = self.worker['report']
        self.worker['notifications'][0].pop('review')
        self.save(self.ledger, self.worker)
        fresh = self.action(dict(op='set', worker=self.identity, title='Merge', category='merge', request='Revised ready'))
        self.assertNotEqual(fresh['id'], stale['id'])
        self.assertEqual([item['id'] for item in self.action(dict(op='list'))], [fresh['id']])

    def test_merge_registration_without_current_independent_verdict(self):
        self.review_fixture()
        reply = dict(target=str(self.origin), content='A "' + str(self.repo) + '"', worktree=str(self.repo))
        original_review = self.worker['notifications'][0]['review']
        for verdict in (None, 'changes-required', 'stale'):
            with self.subTest(verdict=verdict):
                notification = self.worker['notifications'][0]
                if verdict is None:
                    notification.pop('review')
                else:
                    notification['review'] = dict(original_review, **(
                        dict(commit='0' * 40) if verdict == 'stale' else dict(verdict=verdict)))
                self.save(self.ledger, self.worker)
                before = self.ledger.read_bytes()
                item = self.action(dict(op='set', worker=self.identity, title='Exact merge', category='merge',
                                        request='Approve this exact change', reply=reply))
                self.assertEqual(item['reply'], reply)
                self.assertEqual(self.ledger.read_bytes(), before, 'Keep optional review/report history')

    def test_merge_delivery_without_current_independent_verdict(self):
        self.review_fixture()
        reply = dict(target=str(self.origin), content='A "' + str(self.repo) + '"', worktree=str(self.repo))
        item = self.action(dict(op='set', worker=self.identity, title='Exact merge', category='merge',
                                request='Approve this exact reviewed change', reply=reply))
        subprocess.run(['git', '-C', str(self.repo), 'commit', '--allow-empty', '-qm', 'Changed commit'], check=True)
        result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'],
            input=json.dumps(dict(op='worker-send', origin=str(self.origin), id=item['id'],
                execution=self.worker['execution'], reply=reply)), env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.wait(lambda: self.received() == 1)
        self.assertEqual((self.base / 'received').read_text().strip(), reply['content'])
        self.assertEqual(self.action(dict(op='list'))[0]['delivery'], 'sent')
        duplicate = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'],
            input=json.dumps(dict(op='worker-send', origin=str(self.origin), id=item['id'],
                execution=self.worker['execution'], reply=reply)), env=self.env, text=True, capture_output=True)
        self.assertNotEqual(duplicate.returncode, 0)
        self.assertIn('already pending or sent', duplicate.stdout + duplicate.stderr)
        self.assertEqual(self.received(), 1)

    def test_merge_registration_rejects_wrong_worktree_without_review(self):
        reply = dict(target=str(self.origin), content='A "' + str(self.base) + '"', worktree=str(self.base))
        result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'],
            input=json.dumps(dict(origin=str(self.origin), op='set', worker=self.identity,
                title='Wrong target', category='merge', request='Approve', reply=reply)),
            env=self.env, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('exact assigned worker worktree', result.stdout + result.stderr)
        self.assertEqual(self.action(dict(op='list')), [])

    def test_reviewer_crash_recovery_and_running_fence(self):
        self.review_fixture()
        executable = self.base / 'reviewer'
        events = [dict(type='thread.started', thread_id='33333333-2222-3333-4444-555555555555'),
                  dict(type='item.completed', item=dict(type='agent_message', text=json.dumps(
                      dict(verdict='approved', summary='Independent fixture judgment'))))]
        executable.write_text('#!/usr/bin/env python3\nprint(' + repr('\n'.join(json.dumps(e) for e in events)) + ')\n')
        executable.chmod(0o755)
        script = ('import sys, runpy, types; sys.path.insert(0, ' + repr(str(ROOT / 'lib')) + '); '
            'import worker_review; api=types.SimpleNamespace(**runpy.run_path(' + repr(str(ROOT / 'bin/codex-delegate')) + ')); '
            'api.launcher=lambda name: ' + repr(str(executable)) + '; print(worker_review.run(api, ' +
            repr(dict(origin=str(self.origin), worker=self.identity)) + '))')
        current = subprocess.check_output(['ps', '-p', str(os.getpid()), '-o', 'lstart='], text=True).strip()
        for run, expected in [(dict(state='running', processes={str(os.getpid()): current}, launched=True), 'still running'),
                              (dict(state='running'), 'uncertain'),
                              (dict(state='running', processes={'99999999': 'dead'}, launched=True), None)]:
            self.worker['notifications'][0]['review_run'] = run
            self.save(self.ledger, self.worker)
            result = subprocess.run(['python3', '-c', script], env=self.env, cwd=self.repo, text=True, capture_output=True)
            if expected:
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)
            else:
                self.assertEqual(result.returncode, 0, result.stderr)
                saved = json.loads(self.ledger.read_text())
                self.assertEqual(saved['notifications'][0]['review_run']['state'], 'finished')
                self.assertEqual(saved['role_sessions']['reviewers'][0]['id'], events[0]['thread_id'])
        failed_thread = '44444444-2222-3333-4444-555555555555'
        executable.write_text('#!/usr/bin/env python3\nimport sys\nprint(' + repr(json.dumps(
            dict(type='thread.started', thread_id=failed_thread))) + ')\nsys.exit(1)\n')
        result = subprocess.run(['python3', '-c', script], env=self.env, cwd=self.repo, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        saved = json.loads(self.ledger.read_text())
        self.assertEqual(saved['notifications'][0]['review_run']['state'], 'failed')
        self.assertEqual(saved['role_sessions']['review_attempts'][-1]['session']['id'], failed_thread)
        self.assertIn(failed_thread, [row['id'] for row in saved['role_sessions']['reviewers']])

    def test_repository_route_mismatch_blocks_delivery(self):
        self.worker['execution']['route']['repo'] = str(self.base)
        self.save(self.ledger, self.worker)
        self.assertIn('repository registry changed', self.tick()[0]['reason'])
        self.assertEqual(self.received(), 0)

    def test_usage_keeps_unknown_and_incomplete_visible(self):
        def usage():
            result = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--ocp', 'worker-usage'],
                input=json.dumps(dict(origin=str(self.origin), worker=self.identity)),
                env=self.env, cwd=self.repo, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        result = usage()
        self.assertFalse(result['completed'])
        self.assertEqual(result['completed_groups'], 0)
        self.assertIsNone(result['per_completed_group']['requests'])

        self.worker['orchestration'] = dict(mode='managed', evaluation_owner='planner', reason='Compare output')
        self.worker['role_sessions'] = dict(review_attempts=[dict(attempt='unknown-startup')])
        self.save(self.ledger, self.worker)
        result = usage()
        self.assertEqual(result['roles']['reviewer']['unknown_attempts'], 1)
        self.assertIsNone(result['roles']['reviewer']['requests'])
        self.assertIsNone(result['requests'])
        self.assertEqual(result['attribution'], 'unknown: missing role records')
        self.worker['role_sessions'] = dict(worker=self.worker['codex_session'])
        self.save(self.ledger, self.worker)
        with self.rollout.open('a') as stream:
            stream.write(json.dumps(dict(timestamp='2026-12-07T12:00:00Z', type='token_usage_record',
                payload=dict(response_id='one', thread_id=self.thread,
                    usage=dict(input_tokens=100, cached_input_tokens=20, output_tokens=5)))) + '\n')
        result = usage()
        self.assertEqual(result['roles']['worker']['requests'], 1)
        self.assertEqual(result['roles']['worker']['weighted'], 122)
        self.assertEqual(result['mode'], 'managed')
        self.assertEqual(result['policy'], self.worker['orchestration'])
        self.assertIsNone(result['requests'])
        self.assertFalse(result['completed'])

    def test_plan_timer_survives_without_planner(self):
        task_path, task = self.bind_todo()
        # Real Neovim timer and CLI/tmux transport, shortened only in this test.
        script = self.base / 'timer.lua'
        script.write_text('package.path = ' + json.dumps(str(ROOT / 'deploy/nvim/lua/?.lua')) + ' .. ";" .. package.path\n' +
            'local new_timer = vim.uv.new_timer\n' +
            'vim.uv.new_timer = function() vim.uv.new_timer=new_timer; local timer = new_timer(); return {\n' +
            'start=function(_, delay, repeat_ms, cb) if delay==30000 and repeat_ms==30000 then delay, repeat_ms=1,20 end; timer:start(delay, repeat_ms, cb) end,\n' +
            'stop=function() timer:stop() end, close=function() timer:close() end } end\n' +
            'local m = require("agent_config_continuation")\n' +
            'local state = m.plan_watch(vim.api.nvim_get_current_buf(), ' + json.dumps(str(self.base)) + ')\n' +
            'assert(vim.wait(90000, function()\n' +
            ' local path = ' + json.dumps(str(self.base / 'received')) + '\n' +
            ' return vim.fn.filereadable(path)==1 and #vim.fn.readfile(path)>=100 end, 20), "100 automatic sends not observed: " .. vim.inspect(state.status))\n' +
            'm.pause(vim.api.nvim_get_current_buf(), true)\n' +
            'assert(vim.wait(3000, function() return not state.polling end, 20))\n' +
            'local count = #vim.fn.readfile(' + json.dumps(str(self.base / 'received')) + ')\n' +
            'vim.wait(200); assert(#vim.fn.readfile(' + json.dumps(str(self.base / 'received')) + ')==count)\n' +
            'vim.cmd("qa!")\n')
        env = dict(self.env, PATH=str(ROOT / 'bin') + ':' + os.environ['PATH'])
        result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-l', str(script)],
                                env=env, capture_output=True, text=True, timeout=100)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(self.received(), 100)
        self.assertEqual(json.loads(task_path.read_text()), task)

    def test_scan_error_does_not_suppress_managed_watcher(self):
        task_path, task = self.bind_todo()
        # A broken independent Worker must not prevent Managed restoration.
        self.save(Path(str(self.origin) + '.workers') / ('d' * 32 + '.json'), {})
        script = self.base / 'restore.lua'
        script.write_text('package.path = ' + json.dumps(str(ROOT / 'deploy/nvim/lua/?.lua')) + ' .. ";" .. package.path\n' +
            'vim.notify=function() end\n' +
            'local b=vim.api.nvim_get_current_buf()\n' +
            'vim.api.nvim_buf_set_lines(b,0,-1,false,{' + json.dumps('- Detached <!-- agent-task:' + task['id'] + ' -->') + '})\n' +
            'local plan=require("agent_config_plan")\n' +
            'assert(not plan.has_assigned_tasks(b), "Detached-only plan restored Planner")\n' +
            'vim.api.nvim_buf_set_lines(b,-1,-1,false,{' + json.dumps('- Managed <!-- agent-task:' + 'e' * 32 + ' -->') + '})\n' +
            'assert(plan.has_assigned_tasks(b), "Worker scan error suppressed unrelated Managed restoration")\n' +
            'local clock=require("agent_config_continuation").plan_watch(b,' + json.dumps(str(self.base)) + ')\n' +
            'clock.tick()\n' +
            'assert(vim.wait(5000,function() return clock.status ~= nil and not clock.polling end,20))\n' +
            'vim.cmd("qa!")\n')
        env = dict(self.env, PATH=str(ROOT / 'bin') + ':' + os.environ['PATH'],
                   AGENT_CONFIG_DELEGATE_WORKSPACE=str(self.base))
        result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-l', str(script)],
                                env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.wait(lambda: self.received() == 1)


if __name__ == '__main__':
    unittest.main()
