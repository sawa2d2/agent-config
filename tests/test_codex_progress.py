"""Durable reports and cleanup against an isolated real tmux server."""
import json
import os
from pathlib import Path
import subprocess
import shutil
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('nvim') and shutil.which('tmux'), 'requires Neovim and tmux')
class Progress(unittest.TestCase):
    def test_editor_restart(self):
        with tempfile.TemporaryDirectory(prefix='codex progress ') as directory:
            base = Path(directory)
            subprocess.run(['git', 'init', '-q', directory], check=True)
            ledger = base / '.codex-tasks'
            ledger.mkdir()
            data = dict(id='a' * 32, branch='feat/persist', launch='verified',
                        updated_at='2026-01-01T00:00:00+00:00',
                        report=dict(state='running', reported_at='2026-01-01T00:00:00+00:00'))
            env = dict(os.environ, TASK_ROOT=str(ROOT), TASK_REPO=directory,
                       HOME=directory, XDG_STATE_HOME=directory, XDG_CACHE_HOME=directory,
                       PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH'])
            for summary, cleanup in [('First persisted summary', '0'), ('Latest summary after editor exit', '1')]:
                data['report']['summary'] = summary
                (ledger / ('a' * 32 + '.json')).write_text(json.dumps(data))
                result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                         str(ROOT / 'tests/cockpit_progress_nvim.lua')],
                                        env=dict(env, EXPECT_SUMMARY=summary, CLEANUP=cleanup),
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_persistence_and_cleanup(self):
        with tempfile.TemporaryDirectory(prefix='codex progress ') as directory:
            base = Path(directory)
            socket = str(base / 'tmux.sock')
            def tmux(*args, ok=True):
                p = subprocess.run(['tmux', '-S', socket, *args], text=True, capture_output=True)
                if ok:
                    self.assertEqual(p.returncode, 0, p.stderr)
                return p.stdout.strip()
            tmux('new-session', '-d', '-s', 'fixture')
            self.addCleanup(lambda: tmux('kill-server', ok=False))
            env = dict(os.environ, TMUX=socket + ',0,0')
            subprocess.run(['git', 'init', '-q', directory], check=True)
            ledger = base / '.codex-tasks'
            ledger.mkdir()
            def cli(*args):
                p = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--repo', directory, *args], env=env, text=True, capture_output=True)
                self.assertEqual(p.returncode, 0, p.stderr)
                return json.loads(p.stdout)
            def task(state='completed'):
                pane = tmux('new-window', '-d', '-P', '-F', '#{pane_id}')
                identity = tmux('display-message', '-p', '-t', pane, '#{pid}\t#{window_id}\t#{pane_pid}').split('\t')
                task_id = uuid.uuid4().hex
                tmux('set-option', '-p', '-t', pane, '@codex_delegate_task', task_id)
                data = dict(id=task_id, branch='feat/' + task_id, worktree=directory,
                            pane=pane, tmux_server=identity[0], window=identity[1], pane_pid=identity[2],
                            launch='verified', updated_at='2026-01-01T00:00:00+00:00',
                            report=dict(state=state, summary='Persisted summary 日本語', checks='fixture passed',
                                        commits=[], reported_at='2026-01-01T00:00:00+00:00'))
                if state == 'completed': data['finalized'] = dict(kind='git-squash', commit='f' * 40)
                def save():
                    (ledger / (task_id + '.json')).write_text(json.dumps(data))
                save()
                return data, save
            complete, _ = task()
            completed_only, save = task()
            completed_only.pop('finalized')
            save()
            no_report, save = task()
            no_report['report'] = None
            no_report.pop('finalized')
            save()
            split_delegate, save = task()
            split_delegate['window'] = None
            save()
            protected = [no_report, split_delegate, completed_only]
            for state in ('running', 'needs-input', 'failed'):
                data, _ = task(state)
                tmux('set-option', '-w', '-t', data['pane'], '@agent_status', 'done')
                protected.append(data)
            split, _ = task()
            peer = tmux('split-window', '-d', '-t', split['pane'], '-P', '-F', '#{pane_id}')
            protected.append(split)
            reused, _ = task()
            tmux('respawn-pane', '-k', '-t', reused['pane'])
            protected.append(reused)
            token, _ = task()
            tmux('set-option', '-p', '-t', token['pane'], '@codex_delegate_task', 'someone-else')
            protected.append(token)
            server, save = task()
            server['tmux_server'] = '0'
            save()
            protected.append(server)
            moved, _ = task()
            tmux('move-pane', '-s', moved['pane'], '-t', token['pane'])
            protected.append(moved)
            legacy, save = task()
            del legacy['window']
            save()
            protected.append(legacy)
            vanished, _ = task()
            tmux('kill-pane', '-t', vanished['pane'])
            before = cli('--list')
            # The cockpit's automatic refresh invokes cleanup before rendering.
            viewer_env = dict(env, TASK_ROOT=str(ROOT), TASK_REPO=directory,
                              HOME=directory, XDG_STATE_HOME=directory, XDG_CACHE_HOME=directory,
                              PATH=str(ROOT / 'bin') + os.pathsep + os.environ['PATH'],
                              EXPECT_SUMMARY=complete['report']['summary'], EXPECT_BRANCH=complete['branch'],
                              EXPECT_STATE='completed', CLEANUP='1', CLEANUP_ONLY='1')
            viewer = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                     str(ROOT / 'tests/cockpit_progress_nvim.lua')], env=viewer_env,
                                    text=True, capture_output=True, timeout=15)
            self.assertEqual(viewer.returncode, 0, viewer.stdout + viewer.stderr)
            stored = json.loads((ledger / (complete['id'] + '.json')).read_text())
            self.assertEqual(stored['cleanup'], 'closed')
            panes = tmux('list-panes', '-a', '-F', '#{pane_id}').splitlines()
            self.assertNotIn(complete['pane'], panes)
            self.assertIn(peer, panes)
            for data in protected:
                self.assertIn(data['pane'], panes)
            after = cli('--list')
            self.assertEqual(len(before), len(after))
            for data in after:
                original = next(t for t in before if t['id'] == data['id'])
                self.assertEqual(data['report'], original['report'])
                self.assertEqual(data['updated_at'], original['updated_at'])
            self.assertNotIn(complete['id'], [r['id'] for r in cli('--cleanup-completed')])
            tmux('kill-server')
            self.assertEqual(cli('--list'), after, 'Records survive server/session termination')


if __name__ == '__main__':
    unittest.main()
