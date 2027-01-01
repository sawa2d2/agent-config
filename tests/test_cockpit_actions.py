"""Real CLI, isolated durable origins; no live worker or user settings."""
import hashlib
import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Actions(unittest.TestCase):
    def test_context_from_active_adapter_process(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            env = dict(os.environ, AGENT_CONFIG_OCP_ORIGINS=directory, AGENT_CONFIG_OCP_WORKSPACE=directory,
                       AGENT_CONFIG_OCP_ADAPTER='bob')
            def context():
                return subprocess.run([str(ROOT / 'bin/agent-task'), 'action'], input='{"op":"context"}',
                                      capture_output=True, text=True, env=env)
            pid = os.getpid()
            started = subprocess.check_output(['ps', '-p', str(pid), '-o', 'lstart='], text=True).strip()
            for session in ('current', 'previous'):
                path = base / (session + '.json')
                path.write_text(json.dumps(dict(workspace=directory, adapter='bob', session=session)))
                folder = base / (path.name + '.actions')
                folder.mkdir()
                lease = dict(acp_pid=pid, processes={str(pid): started if session == 'current' else 'old start'})
                (folder / '.execution').write_text(json.dumps(lease))
            result = context()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), dict(origin=str(base / 'current.json'), actions=[]))
            (base / 'current.json.actions/.execution').unlink()
            self.assertNotEqual(context().returncode, 0)

    def test_explicit_lifecycle_and_origins(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            origins = base / 'origins'
            origins.mkdir()
            def origin(session, adapter='codex'):
                identity = [directory, adapter, session]
                key = hashlib.sha256(json.dumps(identity, separators=(',', ':')).encode()).hexdigest()
                path = origins / (key + '.json')
                path.write_text(json.dumps(dict(zip(('workspace', 'adapter', 'session'), identity))))
                return str(path)
            first = origin('11111111-1111-1111-1111-111111111111')
            second = origin('22222222-2222-2222-2222-222222222222', 'claude_code')
            env = dict(os.environ, AGENT_CONFIG_OCP_ORIGINS=str(origins),
                       AGENT_CONFIG_OCP_WORKSPACE=directory, AGENT_CONFIG_OCP_ADAPTER='codex',
                       CODEX_THREAD_ID='11111111-1111-1111-1111-111111111111')
            def call(ok=True, **request):
                result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'], input=json.dumps(request),
                                        capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0 if ok else 1, result.stdout + result.stderr)
                return json.loads(result.stdout)
            def listing():
                return call(op='list', directory=str(origins), workspace=directory, adapter='codex')
            self.assertEqual(listing(), [])
            self.assertEqual(call(op='context'), {'origin': first, 'actions': []})
            item = call(op='set', title='Before implementation', category='permission', request='May I implement export?')
            self.assertEqual(item['origin'], first)
            registered = item['created_at']
            self.assertGreater(registered, 0)
            self.assertNotIn('worker', item)
            self.assertNotIn('plan', item)
            other = call(op='set', origin=second, title='Design', category='decision', request='CSV or JSON?')
            other = call(op='set', origin=second, id=other['id'], title='Design', category='decision',
                         request='CSV or JSON?', candidates=['CSV', 'JSON'])
            self.assertEqual(call(op='list', origin=second)[0]['candidates'], ['CSV', 'JSON'])
            self.assertEqual([row['id'] for row in call(op='context')['actions']], [item['id']])
            self.assertNotIn('reply', other)
            expected = {key: other.get(key) for key in ('category', 'request', 'candidates', 'reply')}
            response = dict(origin=second, id=other['id'], response='Other free text', expected=expected)
            call(False, op='claim', **dict(response, expected=dict(expected, request='Stale')))
            self.assertEqual(call(op='claim', **response)['response'], 'Other free text')
            call(False, op='claim', **response)
            call(False, op='sent', **dict(response, response='Changed response'))
            self.assertEqual(call(op='sent', **response)['status'], 'open')
            refreshed = call(op='set', origin=second, id=other['id'], title='Design', category='decision',
                             request='CSV or JSON?', candidates=['CSV', 'JSON'])
            self.assertEqual(refreshed['response'], 'Other free text')
            self.assertEqual(refreshed['delivery'], 'sent')
            call(False, op='claim', **response)
            verify = call(op='set', origin=first, title='Deferred verification', category='verification', request='Run the real operation')
            verify_expected = {key: verify.get(key) for key in ('category', 'request', 'candidates', 'reply')}
            activation = dict(origin=first, id=verify['id'], expected=verify_expected, response_revision=0, response='I will do it now')
            call(op='claim', **activation)
            call(False, op='claim', **dict(activation, response_revision=1))
            call(op='sent', **activation)
            call(False, op='claim', **activation)
            # Two processes race the same new activation; only one atomic claim wins.
            activation['response_revision'] = 1
            processes = []
            for value in ('I will do it now', 'It worked'):
                process = subprocess.Popen([str(ROOT / 'bin/agent-task'), 'action'], stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
                process.stdin.write(json.dumps(dict(activation, op='claim', response=value)))
                process.stdin.close()
                processes.append(process)
            for process in processes:
                process.wait(timeout=10)
            self.assertEqual(sorted(process.returncode for process in processes), [0, 1])
            for process in processes:
                process.stdout.close()
                process.stderr.close()
            pending = next(value for value in call(op='list', origin=first) if value['id'] == verify['id'])
            self.assertEqual(pending['delivery'], 'pending')
            self.assertEqual(pending['response_revision'], 2)
            call(False, op='claim', **dict(activation, response_revision=2))
            call(op='sent', **dict(activation, response=pending['response']))
            call(False, op='claim', **activation)
            call(op='resolve', origin=first, id=verify['id'], resolution='Fixture handled deferred result')
            for invalid in ('CSV', [''], ['CSV\nJSON'], [1]):
                call(False, op='set', origin=second, title='Design', category='decision',
                     request='Choose', candidates=invalid)
            call(False, op='set', title='Verify', category='verification', request='Check real export', candidates=['Passed'])
            call(False, op='set', title='Save plan', category='manual', request='Save the plan buffer', human_reason='Only you own the editor', expected='Draft saved', candidates=['Saved'])
            other = call(op='set', origin=second, id=other['id'], title='Design', category='decision', request='Free text')
            self.assertNotIn('candidates', other, 'Omitted candidates restore ordinary free text')
            self.assertEqual([x['id'] for x in call(op='list', origin=first)], [item['id']])
            for category in ('merge', 'verification', 'manual'):
                item = call(op='set', id=item['id'], title='Export', category=category, request='Exact operation and expected result',
                            human_reason='Private device', expected='Export visible')
                self.assertEqual(len(listing()), 2)
                if category != 'verification':
                    call(False, op='claim', id=item['id'], response='Unregistered answer',
                         expected={key: item.get(key) for key in ('category', 'request', 'candidates', 'reply')})
            self.assertEqual(item['created_at'], registered)
            reply = dict(target=first, content='Checked export: CSV contains headers and all rows.')
            item = call(op='set', id=item['id'], title='Export', category='verification',
                        request='Export CSV and check headers and all rows.', reply=reply)
            call(False, op='claim', id=item['id'], reply=dict(reply, target=second))
            self.assertEqual(call(op='claim', id=item['id'], reply=reply)['delivery'], 'pending')
            call(False, op='claim', id=item['id'], reply=reply)
            self.assertEqual(call(op='sent', id=item['id'], reply=reply)['status'], 'open')
            call(False, op='claim', id=item['id'], reply=reply)
            item = call(op='set', id=item['id'], title='Export', category='verification',
                        request='Export CSV and check headers and all rows.', reply=reply)
            self.assertEqual(item['delivery'], 'sent', 'Refresh must not allow duplicate replies')
            for invalid in (dict(target=second, content='yes'), dict(target=first, content='yes')):
                call(False, op='set', title='Merge', category='merge', request='Review', reply=invalid)
            call(False, op='set', title='Implement', category='permission', request='Review',
                 reply=dict(target=first, content='yes'))
            for content in ('A', 'A "/exact/worktree path"'):
                call(False, op='set', title='Implement', category='permission', request='Review',
                     reply=dict(target=first, task='A', content=content))
            for content in ('A', 'A "/wrong"', 'A "/exact/worktree path" please merge', '$a "/exact/worktree path"'):
                call(False, op='set', origin=second, title='Merge', category='merge', request='Review',
                     reply=dict(target=second, content=content, worktree='/exact/worktree path'))
            merge = call(op='set', origin=second, title='Merge', category='merge', request='Review exact branch',
                         reply=dict(target=second, content='A "/exact/worktree path"', worktree='/exact/worktree path'))
            self.assertEqual(merge['reply']['content'], 'A "/exact/worktree path"')
            # A pre-upgrade reply stays open until its owner registers the new command.
            stored = Path(second + '.actions') / (merge['id'] + '.json')
            legacy_reply = dict(merge['reply'], content='$a "/exact/worktree path"')
            stored.write_text(json.dumps(dict(merge, reply=legacy_reply)))
            call(False, op='claim', origin=second, id=merge['id'], reply=legacy_reply)
            self.assertNotIn('delivery', json.loads(stored.read_text()))
            call(op='resolve', origin=second, id=merge['id'], resolution='Withdraw fixture')
            call(False, op='resolve', origin=second, id=item['id'], resolution='Wrong conversation')
            call(False, op='set', title='Invalid', category='running', request='Not user action')
            call(False, op='resolve', id=item['id'])
            call(op='resolve', id=item['id'], resolution='Handled verification result')
            self.assertEqual([x['id'] for x in listing()], [other['id']])
            self.assertEqual(listing()[0]['destination']['adapter'], 'claude_code')
            legacy_path = Path(second + '.actions') / (other['id'] + '.json')
            legacy = json.loads(legacy_path.read_text())
            del legacy['created_at']
            legacy_path.write_text(json.dumps(legacy))
            os.utime(legacy_path, (1000000000, 1000000000))
            before = legacy_path.read_bytes()
            self.assertEqual(listing()[0]['created_at'], 1000000000)
            self.assertEqual(legacy_path.read_bytes(), before, 'Listing legacy timestamps must not rewrite records')
            call(False, op='claim', origin=second, id=other['id'])
            # A new process restores persisted state; no status/log inference.
            record = json.loads((Path(first + '.actions') / (item['id'] + '.json')).read_text())
            self.assertEqual(record['status'], 'resolved')
            self.assertTrue(Path(first).exists())

    def test_worker_binding_and_window(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            origin = base / 'origin.json'
            origin.write_text(json.dumps(dict(workspace=directory, adapter='codex', session='discussion')))
            ledger = base / '.codex-tasks'
            ledger.mkdir()
            refs = Path(str(origin) + '.workers')
            refs.mkdir()
            task_id = 'a' * 32
            (refs / (task_id + '.json')).write_text(json.dumps(dict(repo=directory, id=task_id)))
            task = dict(id=task_id, ocp_origin=str(origin), pane='%7', tmux_server='123', report=dict(state='completed'))
            path = ledger / (task_id + '.json')
            path.write_text(json.dumps(task))
            tmux = base / 'tmux'
            tmux.write_text('#!/bin/sh\nprintf "123\\t' + task_id + '\\t8\\n"\n')
            tmux.chmod(0o755)
            env = dict(os.environ, PATH=directory + os.pathsep + os.environ['PATH'])
            def call(**request):
                result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'], input=json.dumps(request),
                                        capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return json.loads(result.stdout)
            listing = dict(op='list', directory=directory, workspace=directory, adapter='codex')
            self.assertEqual(call(**listing), [], 'Completion alone must not register an action')
            call(op='set', origin=str(origin), worker=task_id, title='Merge', category='merge', request='Review branch')
            self.assertEqual(call(**listing)[0]['window'], '8')
            task['report']['state'] = 'running'
            path.write_text(json.dumps(task))
            self.assertEqual(len(call(**listing)), 1, 'Worker activity must not clear an action')
            tmux.write_text('#!/bin/sh\nprintf "999\\twrong\\t8\\n"\n')
            self.assertIsNone(call(**listing)[0]['window'])
            records = {p.name: p.read_bytes() for p in Path(str(origin) + '.actions').glob('*.json')}
            task['finalized'] = dict(kind='git-squash', commit='b' * 40)
            path.write_text(json.dumps(task))
            self.assertEqual(call(**listing), [])
            self.assertEqual({p.name: p.read_bytes() for p in Path(str(origin) + '.actions').glob('*.json')}, records)

    @unittest.skipUnless(shutil.which('tmux'), 'tmux is required')
    def test_jump_exact_action_worker_pane(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            socket = str(base / 'tmux.sock')
            def tmux(*args):
                return subprocess.check_output(['tmux', '-S', socket, *args], text=True).strip()
            tmux('new-session', '-d', '-s', 'actions')
            self.addCleanup(subprocess.run, ['tmux', '-S', socket, 'kill-server'], capture_output=True)
            client = subprocess.Popen(['tmux', '-S', socket, '-C', 'attach-session', '-t', 'actions'],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.addCleanup(client.stdin.close)
            self.addCleanup(client.stdout.close)
            self.addCleanup(client.stderr.close)
            self.addCleanup(client.wait)
            self.addCleanup(client.terminate)
            while not client.stdout.readline().startswith('%session-changed'):
                self.assertIsNone(client.poll())
            original = tmux('display-message', '-p', '-t', 'actions', '#{pane_id}')
            tmux('new-session', '-d', '-s', 'worker')
            pane = tmux('split-window', '-d', '-t', 'worker', '-P', '-F', '#{pane_id}')
            task_id = 'a' * 32
            tmux('set-option', '-p', '-t', pane, '@codex_delegate_task', task_id)
            server = tmux('display-message', '-p', '-t', pane, '#{pid}')
            pane_pid = tmux('display-message', '-p', '-t', pane, '#{pane_pid}')
            origin = base / 'origin.json'
            origin.write_text(json.dumps(dict(workspace=directory, adapter='codex', session='owner')))
            refs = Path(str(origin) + '.workers')
            refs.mkdir()
            (refs / (task_id + '.json')).write_text(json.dumps(dict(repo=directory, id=task_id)))
            ledger = base / '.codex-tasks'
            ledger.mkdir()
            task = dict(id=task_id, ocp_origin=str(origin), pane=pane, tmux_server=server, pane_pid=pane_pid)
            task_path = ledger / (task_id + '.json')
            task_path.write_text(json.dumps(task))
            env = dict(os.environ, TMUX=socket + ',' + server + ',0')
            def call(ok=True, **request):
                result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action'], input=json.dumps(dict(origin=str(origin), **request)),
                                        capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0 if ok else 1, result.stdout + result.stderr)
                return json.loads(result.stdout)
            item = call(op='set', title='Open worker', category='manual', request='Inspect worker', human_reason='Only you can see the display', expected='Worker visible', worker=task_id)
            call(False, op='jump', id=item['id'], worker='b' * 32)
            before = (Path(str(origin) + '.actions') / (item['id'] + '.json')).read_bytes()
            self.assertTrue(call(op='jump', id=item['id'], worker=task_id)['opened'])
            self.assertEqual(tmux('display-message', '-p', '-t', 'worker', '#{pane_id}'), pane)
            self.assertEqual(tmux('list-clients', '-F', '#{session_name}'), 'worker')
            def rejected():
                tmux('switch-client', '-t', 'actions')
                tmux('select-window', '-t', original)
                call(False, op='jump', id=item['id'], worker=task_id)
                self.assertEqual(tmux('display-message', '-p', '-t', 'actions', '#{pane_id}'), original)
                self.assertEqual(tmux('list-clients', '-F', '#{session_name}'), 'actions')
            for key, value in (('tmux_server', '0'), ('pane_pid', '0'), ('pane', '%99999999'), ('ocp_origin', '/wrong/origin'), ('finalized', True)):
                task_path.write_text(json.dumps(dict(task, **{key: value})))
                rejected()
            task_path.write_text(json.dumps(task))
            tmux('set-option', '-p', '-t', pane, '@codex_delegate_task', 'b' * 32)
            rejected()
            tmux('set-option', '-p', '-t', pane, '@codex_delegate_task', task_id)
            tmux('set-option', '-w', '-t', pane, 'remain-on-exit', 'on')
            tmux('respawn-pane', '-k', '-t', pane, 'exit 0')
            task['pane_pid'] = tmux('display-message', '-p', '-t', pane, '#{pane_pid}')
            task_path.write_text(json.dumps(task))
            rejected()
            self.assertEqual((Path(str(origin) + '.actions') / (item['id'] + '.json')).read_bytes(), before)
            absent = call(op='set', title='No worker', category='manual', request='No association', human_reason='Only you own the editor', expected='Draft saved')
            self.assertIn('No explicitly associated worker', call(False, op='jump', id=absent['id'])['error'])



if __name__ == '__main__':
    unittest.main()
