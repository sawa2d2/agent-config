import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
from delegate_registry import branch_key
import worker_log


class WorkerLog(unittest.TestCase):
    def test_current_selection_guard_and_compatibility(self):
        import work_continuation
        with tempfile.TemporaryDirectory() as directory:
            origin = str(Path(directory) / 'origin.json')
            actions = Path(origin + '.actions'); actions.mkdir()
            path = actions / '.execution'
            selected, redirected = 'a' * 32, 'b' * 32
            pid = os.getpid()
            started = work_continuation.process_evidence()[pid][1]
            lease = dict(plan_targets=[selected], acp_pid=pid, processes={str(pid): started})
            path.write_text(json.dumps(lease))
            for targets in (None, [], [redirected], [selected, redirected]):
                with self.assertRaisesRegex(ValueError, 'Selected plan kickoff'):
                    worker_log.validate_plan_kickoff(origin, targets)
            worker_log.validate_plan_kickoff(origin, [selected])
            path.write_text(json.dumps(dict(lease, plan_targets=[selected, redirected])))
            worker_log.validate_plan_kickoff(origin, [redirected])
            worker_log.validate_plan_kickoff(origin, [selected, redirected])
            worker_log.validate_plan_kickoff(None, None)  # direct CLI
            worker_log.validate_plan_kickoff(str(Path(directory) / 'other.json'), None)
            # Same origin alone, a dead/reused process, or a later plain chat turn
            # cannot make an old selection a permanent lock.
            for record in (None, dict(lease, plan_targets=None), dict(lease, plan_targets=[]),
                           dict(lease, processes={str(pid): 'old process'}),
                           dict(lease, acp_pid=999999, processes={'999999': 'gone'})):
                path.write_text(json.dumps(record))
                worker_log.validate_plan_kickoff(origin, None)
                worker_log.validate_plan_kickoff(origin, [redirected])
            path.write_text(json.dumps(lease))
            other = pid + 1
            with patch('work_continuation.process_evidence', return_value={pid: (0, started), other: (0, 'other')}):
                path.write_text(json.dumps(dict(lease, acp_pid=other, processes={str(other): 'other'})))
                worker_log.validate_plan_kickoff(origin, None)

    def test_bound_session_refresh_and_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            thread = '11111111-1111-1111-1111-111111111111'
            task = dict(worktree=directory, codex_session=dict(id=thread, home=directory))
            folder = home / 'sessions/2026/12/05'
            folder.mkdir(parents=True)
            path = folder / f'rollout-date-{thread}.jsonl'
            def record(kind, payload):
                return json.dumps(dict(type=kind, payload=payload)) + '\n'
            def message(text, role='assistant', **extra):
                return record('response_item', dict(type='message', role=role,
                    content=[dict(type='output_text', text=text)], **extra))
            meta = record('session_meta', dict(id=thread, cwd=directory))
            path.write_text(meta + message('hello user', 'user') + message('visible reply') +
                            message('hidden analysis', channel='analysis') + message('hidden developer', 'developer') +
                            record('response_item', dict(type='reasoning', summary='hidden reasoning')) +
                            record('response_item', dict(type='function_call', name='shell', arguments='ls', call_id='1')) +
                            record('response_item', dict(type='function_call_output', output='file.txt', call_id='1')) +
                            record('response_item', dict(type='custom_tool_call', name='apply_patch', input='patch', call_id='2')) +
                            record('response_item', dict(type='custom_tool_call_output', output='done', call_id='2')))
            # A newer session in the same cwd must never be selected.
            (folder / 'rollout-newest-22222222-2222-2222-2222-222222222222.jsonl').write_text(
                record('session_meta', dict(id='22222222-2222-2222-2222-222222222222', cwd=directory)) + message('other worker'))
            text = '\n'.join(worker_log.render(task))
            for expected in ('hello user', 'visible reply', 'shell', 'file.txt', 'apply_patch', 'patch', 'done'):
                self.assertIn(expected, text)
            for forbidden in ('hidden analysis', 'hidden developer', 'hidden reasoning', 'other worker'):
                self.assertNotIn(forbidden, text)
            partial = message('new persisted reply')
            with path.open('a') as stream:
                stream.write(partial[:30])
            self.assertIn('Incomplete trailing', '\n'.join(worker_log.render(task)))
            with path.open('a') as stream:
                stream.write(partial[30:])
            text = '\n'.join(worker_log.render(task))
            self.assertIn('new persisted reply', text)
            self.assertIn('visible reply', text)
            archive = home / 'archived_sessions'
            archive.mkdir()
            path = path.rename(archive / path.name)
            self.assertIn('new persisted reply', '\n'.join(worker_log.render(task)))
            path.write_text(meta + message('x' * worker_log.LIMIT) + message('tail'))
            text = '\n'.join(worker_log.render(task))
            self.assertIn('Viewer truncated', text)
            self.assertIn('tail', text)
            path.write_text(record('session_meta', dict(id=thread, cwd='/other')))
            self.assertIn('does not match', '\n'.join(worker_log.render(task)))
            path.unlink()
            self.assertIn('missing', '\n'.join(worker_log.render(task)))
            self.assertIn('no explicit', '\n'.join(worker_log.render({})))

    def test_launch_origin_association(self):
        # Exercise the real CLI up to worktree creation, which fails deliberately.
        # No real tmux, trust settings, worker, or model is touched.
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            subprocess.run(['git', 'init', '-q', '-b', 'main', directory], check=True)
            tools = base / 'bin'
            tools.mkdir()
            for command in ('tmux', 'gwt-path'):
                script = tools / command
                script.write_text('#!' + sys.executable + "\nimport sys;sys.exit(1)\n")
                script.chmod(0o755)
            origins = base / 'origins'
            origins.mkdir()
            identity = [directory, 'codex', '11111111-1111-1111-1111-111111111111']
            key = hashlib.sha256(json.dumps(identity, separators=(',', ':')).encode()).hexdigest()
            origin = origins / (key + '.json')
            origin.write_text(json.dumps(dict(zip(('workspace', 'adapter', 'session'), identity))))
            env = dict(os.environ, TMUX='fixture', CODEX_THREAD_ID=identity[2],
                       AGENT_CONFIG_OCP_ORIGINS=str(origins), AGENT_CONFIG_OCP_WORKSPACE=directory,
                       AGENT_CONFIG_OCP_ADAPTER='codex', PATH=str(tools) + os.pathsep + os.environ['PATH'])
            def cli(*args):
                return subprocess.run([str(ROOT / 'bin/codex-delegate'), *args], cwd=base,
                                      env=env, capture_output=True, text=True)
            for branch, options in [('feat/inherited', []), ('feat/explicit', ['--ocp-origin', str(origin)])]:
                result = cli(*options, branch, 'Exact delegated prompt')
                self.assertEqual(result.returncode, 1)
                self.assertIn('gwt-path', result.stderr)
                tasks = [json.loads(p.read_text()) for p in (base / '.codex-tasks').glob('*.json')]
                task = next(t for t in tasks if t['branch'] == branch)
                self.assertEqual(task['ocp_origin'], str(origin))
                self.assertEqual(task['prompt'], 'Exact delegated prompt')
                ref = json.loads((Path(str(origin) + '.workers') / (task['id'] + '.json')).read_text())
                self.assertEqual(ref, dict(repo=directory, id=task['id']))
            before = sorted((base / '.codex-tasks').glob('*.json'))
            env['CODEX_THREAD_ID'] = '22222222-2222-2222-2222-222222222222'
            self.assertNotEqual(cli('feat/unbound', 'No guessing').returncode, 0)
            self.assertEqual(before, sorted((base / '.codex-tasks').glob('*.json')))

    def test_report_binding_and_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            def git(*args):
                subprocess.run(['git', *args], cwd=base, check=True, capture_output=True)
            git('init', '-q', '-b', 'feat/log')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'fixture', '--allow-empty')
            ledger = base / '.codex-tasks'
            ledger.mkdir()
            task = branch_key(base, 'feat/log')
            path = ledger / (task + '.json')
            path.write_text(json.dumps(dict(id=task, repo=directory, branch='feat/log', worktree=directory,
                                           codex_session=dict(id='11111111-1111-1111-1111-111111111111', home=directory))))
            thread = '11111111-1111-1111-1111-111111111111'
            env = dict(os.environ, CODEX_THREAD_ID=thread, CODEX_HOME=directory)
            def cli(*args):
                p = subprocess.run([str(ROOT / 'bin/codex-delegate'), *args], cwd=base, env=env,
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, p.stderr)
                return p.stdout
            cli('--report', 'feat/log', 'running', '--summary', 'started')
            self.assertEqual(json.loads(path.read_text())['codex_session'], dict(id=thread, home=directory))
            env['CODEX_THREAD_ID'] = '22222222-2222-2222-2222-222222222222'
            before = path.read_bytes()
            rejected = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--report', 'feat/log',
                'running', '--summary', 'later report'], cwd=base, env=env, capture_output=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(json.loads(path.read_text())['codex_session']['id'], thread)
            before = path.read_bytes()
            self.assertIn('missing', '\n'.join(json.loads(cli('--log', 'feat/log'))))
            self.assertEqual(before, path.read_bytes())


if __name__ == '__main__':
    unittest.main()
