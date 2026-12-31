#!/usr/bin/env python3
"""Deterministic failure boundaries plus real interactive-shell serialization."""
import importlib.util
from contextlib import nullcontext
import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('startup', Path(__file__).resolve().parents[1] / 'lib/delegate_startup.py')
startup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(startup)


class StartupTests(unittest.TestCase):
    def test_directory_git_authorization(self):
        prompt = startup.directory_prompt('Implement change')
        self.assertIn('authorized implementation', prompt)
        self.assertIn('verified assigned change on the checked-out development branch', prompt)
        self.assertIn('without separate commit permission', prompt)
        self.assertIn('default branch', prompt)
        self.assertIn('read-only investigations or reviews', prompt)
        self.assertIn('Git pushes require authorization in the task.', prompt)

    def test_launch_argv_in_real_login_shell(self):
        if not shutil.which('tmux') or not shutil.which('blesh-share'):
            self.skipTest('tmux and ble.sh required')
        tmux = shutil.which('tmux')
        share = subprocess.check_output(['blesh-share'], text=True).strip()
        root = Path(__file__).resolve().parents[1]
        for shell in ('bash', 'zsh'):
            executable = shutil.which(shell)
            if not executable:
                continue
            with self.subTest(shell=shell), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                install = home / 'install with spaces'
                (install / 'bin').mkdir(parents=True)
                (install / 'lib').mkdir()
                (home / '.cache').mkdir()
                shutil.copy2(root / 'bin/agent-delegate', install / 'bin')
                shutil.copy2(root / 'lib/delegate_startup.py', install / 'lib')
                worker = install / 'bin' / 'claude'
                worker.write_text(
                    '#!/usr/bin/env python3\nimport json, os, sys\n'
                    'with open("calls", "a") as f:\n'
                    '    print(json.dumps([sys.argv, os.getcwd(), os.environ.get("LAUNCH_RC"),\n'
                    '                      os.isatty(0), os.tcgetpgrp(0) == os.getpgrp()]), file=f)\n'
                    'os.execlp("sleep", "claude", "4")\n')
                worker.chmod(0o755)
                # Keep the old readiness probe in the foreground after its ack.
                # A slow return to ble.sh used to expose pasted launch lines to the tty.
                proxy = home / 'tmux'
                proxy.write_text(f'#!/bin/sh\n"{tmux}" "$@" || exit $?\n'
                                 'case "$1" in set-option) sleep 1;; esac\n')
                proxy.chmod(0o755)
                rc = 'export LAUNCH_RC=interactive\nalias claude=false\nexport PATH="$HOME:$PATH"\n'
                (home / '.bash_profile').write_text('source "$HOME/.bashrc"\n')
                (home / '.bashrc').write_text(
                    f'source "{share}/ble.sh" --attach=none\n'
                    'if type ble-attach >/dev/null 2>&1; then ble-attach; touch "$HOME/ble-loaded"; fi\n' + rc)
                (home / '.zshrc').write_text(rc)
                env = dict(os.environ, HOME=directory, SHELL=executable, ZDOTDIR=directory,
                           XDG_CACHE_HOME=str(home / '.cache'), AGENT_CONFIG_ACP_WORKER_MODEL='claude')
                env.pop('TMUX', None)
                socket = str(home / 'socket')
                def mux(*args):
                    return subprocess.check_output([tmux, '-S', socket, *args], env=env,
                                                   cwd=directory, text=True).strip()
                mux('-f', '/dev/null', 'new-session', '-d', '-x', '200', '-y', '50')
                try:
                    mux('set-option', '-g', 'default-shell', executable)
                    env.update(TMUX=mux('display-message', '-p', '#{socket_path},#{pid},0'),
                               TMUX_PANE='%0')
                    model = "model 'with spaces'"
                    prompt = ("日本語; quoted 'text'\r\n\t\x1b $(touch injected) " * 1000)
                    argv = [str(worker), '--model', model, startup.directory_prompt(prompt)]
                    result = subprocess.run([str(install / 'bin/agent-delegate'), '--cwd', directory,
                                             '--model', model, prompt], env=env, cwd=directory,
                                            capture_output=True, text=True, timeout=40)
                    self.assertEqual(result.returncode, 0, result.stderr + mux('capture-pane', '-p', '-t', '%1')[-1000:])
                    calls = (home / 'calls').read_text().splitlines()
                    self.assertEqual([json.loads(line) for line in calls],
                                     [[argv, directory, 'interactive', True, True]])
                    self.assertFalse((home / 'injected').exists())
                    if shell == 'bash':
                        self.assertTrue((home / 'ble-loaded').exists())
                finally:
                    mux('kill-server')

    def test_launch_arguments_with_optional_bob_turn_limit(self):
        for agent in ('bob', 'claude'):
            for no_limit in (False, True):
                for directory in (False, True):
                    with self.subTest(agent=agent, no_limit=no_limit, directory=directory):
                        options = (['--no-limit'] if no_limit else []) + (['--directory'] if directory else [])
                        argv = ['delegate_startup.py', *options, '--session', '$7', '--name', 'worker', '--', '/cwd', agent, 'task']
                        if agent == 'claude':
                            argv.append('sonnet')
                        prompt = startup.directory_prompt('task') if directory else 'task'
                        expected = [startup.launcher(agent)]
                        if agent == 'bob':
                            expected += ['chat'] + (['--no-limit'] if no_limit else []) + ['--auto-approve']
                        else:
                            expected += ['--model', 'sonnet', prompt]
                        with patch('sys.argv', argv), patch('builtins.print'), \
                             patch.object(startup, 'launch_pane', return_value=nullcontext('%9')) as launch, \
                             patch.object(startup, 'primary_worktree', return_value=Path('/primary')), \
                             patch.object(startup, 'register_seen_branch') as register, \
                             patch.object(startup, 'verify_process') as verify, \
                             patch.object(startup, 'bob_prompt') as paste:
                            self.assertEqual(startup.main(), 0)
                        launch.assert_called_once_with(['new-window', '-d', '-t', '$7', '-n', 'worker'], '/cwd', expected)
                        if directory:
                            register.assert_not_called()
                        else:
                            register.assert_called_once_with(Path('/primary'), 'worker')
                        verify.assert_called_once_with('%9', agent)
                        if agent == 'bob':
                            paste.assert_called_once_with('%9', prompt)
                        else:
                            paste.assert_not_called()

    def test_codex_requires_explicit_report(self):
        from contextlib import nullcontext, redirect_stdout
        from importlib.machinery import SourceFileLoader
        import sys
        import io
        import json
        loader = SourceFileLoader('codex_delegate', str(Path(__file__).resolve().parents[1] / 'bin/codex-delegate'))
        module_spec = importlib.util.spec_from_loader(loader.name, loader)
        codex = importlib.util.module_from_spec(module_spec)
        loader.exec_module(codex)
        for state in (None, 'running', 'completed', 'failed', 'needs-input'):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store = root / '.codex-tasks'
                store.mkdir()
                updates = []

                def run(*args):
                    if args[0] == 'gwt-path':
                        return directory
                    return '%9' if args[1] == 'new-window' else '123'

                def wait(check, seconds, description):
                    self.assertEqual(seconds, 90)
                    path = next(store.glob('*.json'))
                    data = json.loads(path.read_text())
                    if state:
                        data['report'] = dict(state=state, summary='Concrete fixture action')
                        path.write_text(json.dumps(data))
                    if not check():
                        raise startup.StartupError('report timeout')

                with patch.dict(sys.modules, {loader.name: codex}), \
                     patch('sys.argv', ['codex-delegate', 'fixture', 'Task']), \
                     patch.dict('os.environ', {'TMUX': 'fixture'}, clear=True), \
                     patch.object(codex, 'repository', return_value=(root, root, [])), \
                     patch.object(codex.shutil, 'which', return_value='fixture'), \
                     patch.object(codex, 'git', return_value=directory), \
                     patch.object(codex, 'run', side_effect=run), \
                     patch.object(codex, 'trust_worktree') as trust, \
                     patch.object(codex, 'writing', side_effect=lambda *args: nullcontext(store)), \
                     patch.object(codex, 'update', side_effect=lambda *args, **fields: updates.append(fields)), \
                     patch.object(codex, 'launch_pane', return_value=nullcontext('%9')) as launch, \
                     patch.object(codex, 'pane_alive'), \
                     patch.object(codex, 'wait_for', side_effect=wait), redirect_stdout(io.StringIO()):
                    if state in ('running', 'completed'):
                        codex.main()
                        self.assertEqual(updates[-1]['launch'], 'verified')
                    else:
                        with self.assertRaisesRegex(ValueError, 'No automatic retry'):
                            codex.main()
                        self.assertEqual(updates[-1]['launch'], 'failed')
                    launch.assert_called_once()
                    trust.assert_called_once_with(directory)
                    self.assertIn({'launch': 'sent'}, updates)

    def test_bob_failed_paste_never_submits(self):
        def tmux(*args, **kwargs):
            if args[0] == 'paste-buffer':
                raise startup.StartupError('paste failed')
            return '0'
        with patch.object(startup, 'wait_for'), patch.object(startup, 'tmux', side_effect=tmux) as calls:
            with self.assertRaisesRegex(startup.StartupError, 'paste failed'):
                startup.bob_prompt('%9', 'task')
        self.assertEqual([call.args[0] for call in calls.call_args_list],
                         ['load-buffer', 'paste-buffer', 'delete-buffer'])

    def test_bob_timeout_never_pastes(self):
        with patch.object(startup, 'wait_for', side_effect=startup.StartupError('timeout')), \
             patch.object(startup, 'tmux') as tmux:
            with self.assertRaises(startup.StartupError):
                startup.bob_prompt('%9', 'task\nsecond line')
            tmux.assert_not_called()

    def test_bob_bracketed_literal_paste(self):
        with patch.object(startup, 'wait_for'), patch.object(startup, 'tmux', return_value='0') as tmux:
            startup.bob_prompt('%9', 'task\nsecond line')
        calls = tmux.call_args_list
        self.assertEqual(calls[0].args[0], 'load-buffer')
        self.assertEqual(calls[0].kwargs['input'], 'task\nsecond line')
        self.assertEqual(calls[1].args[:2], ('paste-buffer', '-p'))
        self.assertEqual(calls[2].args[0], 'delete-buffer')
        self.assertEqual(calls[3].args, ('send-keys', '-t', '%9', 'Enter'))

    def test_process_evidence_excludes_wrappers_and_prompt_arguments(self):
        with patch.object(startup, 'tmux', side_effect=['0', '100']), \
             patch.object(startup.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0,
                 '100 1 bash bash\n101 100 bash bash /bin/codex\n102 100 sleep sleep codex\n103 1 codex codex\n')):
            self.assertIsNone(startup.agent_process('%9', 'codex'))
        with patch.object(startup, 'tmux', side_effect=['0', '100']), \
             patch.object(startup.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0,
                 '100 1 bash bash\n101 100 node node /cli/bob.js quote\"unbalanced\n')):
            self.assertEqual(startup.agent_process('%9', 'bob'), 101)


if __name__ == '__main__':
    unittest.main()
