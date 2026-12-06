"""Real CLI, isolated durable origins; no live worker or user settings."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Actions(unittest.TestCase):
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
            item = call(op='set', title='Before implementation', category='permission', request='May I implement export?')
            self.assertEqual(item['origin'], first)
            self.assertNotIn('worker', item)
            self.assertNotIn('plan', item)
            other = call(op='set', origin=second, title='Design', category='decision', request='CSV or JSON?')
            self.assertEqual([x['id'] for x in call(op='list', origin=first)], [item['id']])
            for category in ('merge', 'verification'):
                item = call(op='set', id=item['id'], title='Export', category=category, request='Exact operation and expected result')
                self.assertEqual(len(listing()), 2)
            call(False, op='resolve', origin=second, id=item['id'], resolution='Wrong conversation')
            call(False, op='set', title='Invalid', category='running', request='Not user action')
            call(False, op='resolve', id=item['id'])
            call(op='resolve', id=item['id'], resolution='Handled verification result')
            self.assertEqual([x['id'] for x in listing()], [other['id']])
            self.assertEqual(listing()[0]['destination']['adapter'], 'claude_code')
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



if __name__ == '__main__':
    unittest.main()
