import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import worker_log


class WorkerLog(unittest.TestCase):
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

    @unittest.skipUnless(shutil.which('nvim'), 'requires Neovim')
    def test_human_only_ui(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            subprocess.run(['git', 'init', '-q', directory], check=True)
            ledger = base / '.codex-tasks'
            ledger.mkdir()
            thread = '11111111-1111-1111-1111-111111111111'
            folder = base / 'sessions/2026/12/05'
            folder.mkdir(parents=True)
            path = folder / f'rollout-date-{thread}.jsonl'
            records = [dict(type='session_meta', payload=dict(id=thread, cwd=directory)),
                       dict(type='response_item', payload=dict(type='message', role='assistant',
                            content=[dict(type='output_text', text='first reply')]))]
            path.write_text(''.join(json.dumps(r) + '\n' for r in records))
            task = dict(id='a' * 32, branch='feat/log', worktree=directory,
                        codex_session=dict(id=thread, home=directory), launch='verified',
                        updated_at='2026-12-05', report=None)
            (ledger / ('a' * 32 + '.json')).write_text(json.dumps(task))
            env = dict(os.environ, TASK_ROOT=str(ROOT), TASK_REPO=directory, LOG_PATH=str(path),
                       XDG_STATE_HOME=directory, XDG_CACHE_HOME=directory,
                       PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH'])
            p = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                str(ROOT / 'tests/worker_log_nvim.lua')], env=env,
                               capture_output=True, text=True, timeout=15)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_report_binding_and_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            def git(*args):
                subprocess.run(['git', *args], cwd=base, check=True, capture_output=True)
            git('init', '-q', '-b', 'feat/log')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'fixture', '--allow-empty')
            ledger = base / '.codex-tasks'
            ledger.mkdir()
            task = 'a' * 32
            path = ledger / (task + '.json')
            path.write_text(json.dumps(dict(id=task, branch='feat/log', worktree=directory)))
            thread = '11111111-1111-1111-1111-111111111111'
            env = dict(os.environ, CODEX_THREAD_ID=thread, CODEX_HOME=directory)
            def cli(*args):
                p = subprocess.run([str(ROOT / 'bin/codex-delegate'), *args], cwd=base, env=env,
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, p.stderr)
                return p.stdout
            cli('--report', task, 'running', '--summary', 'started')
            self.assertEqual(json.loads(path.read_text())['codex_session'], dict(id=thread, home=directory))
            env['CODEX_THREAD_ID'] = '22222222-2222-2222-2222-222222222222'
            cli('--report', task, 'running', '--summary', 'later report')
            self.assertEqual(json.loads(path.read_text())['codex_session']['id'], thread)
            before = path.read_bytes()
            self.assertIn('missing', '\n'.join(json.loads(cli('--log', task))))
            self.assertEqual(before, path.read_bytes())


if __name__ == '__main__':
    unittest.main()
