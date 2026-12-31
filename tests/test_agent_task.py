#!/usr/bin/env python3
"""Public cockpit CLI tests. Isolated HOME, fake tmux/agents, real Git and Neovim."""
import fcntl
import hashlib
import json
import os
import runpy
import shutil
import shlex
import sqlite3
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'bin/agent-task'
PLUGIN = Path(os.environ.get('CODECOMPANION_RUNTIME', str(Path.home() / '.local/share/agent-config/nix/codecompanion-nvim')))


def seed_previous_planner(workspace, state_home, adapter):
    workspace = str(workspace)
    cockpit = Path(state_home) / 'nvim/agent-config/cockpit'
    defaults = cockpit / 'defaults' / hashlib.sha256(adapter.encode()).hexdigest()
    defaults.mkdir(parents=True, exist_ok=True)
    (defaults / (hashlib.sha256(workspace.encode()).hexdigest() + '.json')).write_text(
        json.dumps(dict(key=workspace, cwd=workspace, sessionId='previous')))
    (Path(workspace) / 'planner-ledger.json').write_text(json.dumps(dict(workspace=workspace,
        planners=[dict(adapter=adapter, session='previous', state='active')])))


class Tasks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.repo = self.base / 'repo with spaces'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        (self.repo / 'docs').mkdir()
        (self.repo / 'scratch').mkdir()
        (self.repo / '.gitignore').write_text('scratch/\n')
        self.workspace = self.base / 'cockpit-workspace'
        self.workspace.mkdir()
        self.env = dict(os.environ, COCKPIT_WORKSPACE='', HOME=str(self.base), PATH=str(self.base) + os.pathsep + os.environ['PATH'],
                        XDG_STATE_HOME=str(self.base / 'state'), AGENT_CONFIG_ACP_WORKER_MODEL='codex',
                        TMUX='fake', TMUX_PANE='%1', TASK_ROOT=str(ROOT), TASK_BASE=str(self.base),
                        TASK_LOG=str(self.base / 'sent'), AGENT_CONFIG_DELEGATE_WORKSPACE=str(self.workspace))
        self.env.pop('AGENT_CONFIG_ACP_PLANNER_EFFORT', None)
        self.script('tmux', """
a = sys.argv[1:]
with open(os.environ['TASK_BASE'] + '/tmux.log', 'a') as stream:
    stream.write(json.dumps(a) + '\\n')
sys.exit(1)
""")

    def script(self, name, body):
        p = self.base / name
        p.write_text('#!/usr/bin/env python3\nimport json, os, sys\n' + body + '\n')
        p.chmod(0o755)

    def request(self, config=None, prompt='日本語 $(touch NEVER) `literal` "quoted"'):
        lines = ['# Target', '```agent-target', *(config if config is not None else [f'path: {self.repo}', 'branch: feat/task']), '```', prompt]
        return dict(lines=lines, start=[len(lines)-1, 0], end=[len(lines)-1, len(prompt.encode())],
                    kind='line')

    def call(self, request, action='prepare', **extra):
        proc = subprocess.run([str(CLI), action], input=json.dumps(dict(request=request, **extra)),
                              text=True, capture_output=True, env=self.env)
        return proc.returncode, json.loads(proc.stdout)

    def good(self, request):
        code, value = self.call(request)
        self.assertEqual(code, 0, value)
        return value

    def bad(self, request, message):
        code, value = self.call(request)
        self.assertNotEqual(code, 0)
        self.assertIn(message, value['error'])

    def test_scope_inheritance_sibling_and_fences(self):
        r = self.request()
        r['lines'] += ['## Child', '```python', '# fake heading', '```', 'child text', '# Sibling', 'unconfigured']
        r.update(start=[10, 0], end=[10, 10])
        self.assertEqual(self.good(r)['path'], str(self.repo))
        r.update(start=[12, 0], end=[12, 12])
        self.assertEqual(self.good(r)['path'], str(self.workspace))
        r.update(start=[10, 0], end=[12, 12])
        self.bad(r, 'different target scopes')

    def test_session_field_is_unsupported(self):
        for value in ('2', '$42'):
            self.bad(self.request(['session: ' + value]), 'Malformed agent-target field at line 3')
        self.assertFalse((self.base / 'tmux.log').exists())

    def isolated_tmux(self):
        (self.base / 'tmux').unlink()  # Use the real tmux binary.
        socket = str(self.base / 'socket')

        def tmux(*args):
            return subprocess.check_output(['tmux', '-S', socket, *args], env=self.env, text=True).rstrip('\n')

        pane = tmux('-f', '/dev/null', 'new-session', '-d', '-s', '0', '-P', '-F', '#{pane_id}')
        self.addCleanup(tmux, 'kill-server')
        self.env.update(TMUX=tmux('display-message', '-p', '-t', pane, '#{socket_path},#{pid},0'), TMUX_PANE=pane)
        return tmux, socket, pane

    def test_live_tmux_session_routing(self):
        tmux, socket, pane = self.isolated_tmux()
        other = tmux('new-session', '-d', '-s', 'other', '-P', '-F', '#{session_id}')
        current = tmux('display-message', '-p', '-t', pane, '#{session_id}')
        request = self.request()
        task = self.good(request)
        self.assertNotIn('session', task)
        code, sent = self.call(request, 'send', confirmed=True, reviewed=task)
        self.assertEqual(code, 0, sent)
        route = json.loads(sent['content'].split('Routing (keep the specified working directory):\n')[1].splitlines()[0])
        self.assertNotIn('session', route)

        delegate = runpy.run_path(str(ROOT / 'bin/codex-delegate'))
        for session, expected in [(None, current), (other, other)]:
            with self.subTest(session=session), patch.dict(os.environ, self.env):
                delegate['validate_session'](SimpleNamespace(session=session, pane=False))
                options = delegate['pane_options'](False, session, 'worker')
                command = ['tmux', 'wait-for', '-S', 'worker-started']
                with delegate['launch_pane'](options, route['path'], command) as worker_pane:
                    subprocess.run(['tmux', '-S', socket, 'wait-for', 'worker-started'],
                                   env=self.env, check=True, timeout=5)
                    self.assertEqual(tmux('display-message', '-p', '-t', worker_pane, '#{session_id}'), expected)

    def test_branch_git_authorization(self):
        task = self.good(self.request())
        self.assertIn('verified assigned branch commit/push', task['git_authorization'])
        delegate = runpy.run_path(str(ROOT / 'bin/codex-delegate'))
        prompt = delegate['worker_prompt']('Implement change', 'task')
        self.assertIn('commit and push verified changes', prompt)
        self.assertIn('Never commit to the default branch', prompt)
        ignored = self.good(self.request([f'path: {self.repo}/scratch']))
        self.assertEqual(ignored['git_authorization'], 'No delegated commit or push')

    def test_use_checked_out_worktree(self):
        def git(*args):
            return subprocess.check_output(['git', '-C', str(self.repo), *args], text=True)

        (self.repo / 'docs/file').touch()
        git('add', 'docs/file')
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'Seed')
        target = self.base / 'existing checkout'
        git('worktree', 'add', '-qb', 'feat/temp', str(target))
        git('branch', 'unmatched')
        before = git('worktree', 'list', '--porcelain'), git('branch', '--list')
        config = [f'path: {self.repo}/docs', 'use: feat/temp']
        request = self.request(config, '## Child')
        request['lines'].append('Inspect docs')
        request.update(start=[6, 0], end=[6, 12])
        task = self.good(request)
        self.assertEqual((task['path'], task['use'], task['branch'], task['mode']),
                         (str(target / 'docs'), 'feat/temp', None, 'directory'))
        code, sent = self.call(request, 'send', confirmed=True, reviewed=task)
        self.assertEqual(code, 0, sent)
        self.assertEqual(sent['plan_targets'], [])
        self.assertIn('codex-delegate --cwd', sent['content'])
        route = json.loads(sent['content'].split('Routing (keep the specified working directory):\n')[1].splitlines()[0])
        self.assertIn('checked-out development branch', route['git_authorization'])
        self.assertIn('No delegated push', route['git_authorization'])
        self.assertIn('Pass the routed git_authorization to the worker', sent['content'])
        self.assertIn('without separate commit permission', route['git_authorization'])
        self.assertIn('create worktrees, push or finalize', sent['content'])
        self.assertNotIn('infer commit/push authorization', sent['content'])
        self.assertEqual(route['mode'], 'directory')

        # Stand in for the authorizing Planner and the worker process.
        _, socket, _ = self.isolated_tmux()
        delegate = runpy.run_path(str(ROOT / 'bin/codex-delegate'))
        command = ['sh', '-c', 'pwd > "$TASK_LOG" && tmux wait-for -S recorded']
        with patch.dict(os.environ, self.env), patch.dict(delegate['main'].__globals__,
                worker_command=lambda model: command, trust_worktree=lambda path: None,
                verify_process=lambda *args: subprocess.run(['tmux', '-S', socket, 'wait-for', 'recorded'],
                                                            check=True, timeout=5)), patch('sys.argv',
                ['codex-delegate', '--cwd', route['path'], task['prompt']]):
            delegate['main']()
        self.assertEqual(Path(self.env['TASK_LOG']).read_text().strip(), str(target / 'docs'))
        self.assertEqual(before, (git('worktree', 'list', '--porcelain'), git('branch', '--list')))
        self.bad(self.request(config + ['branch: other']), 'branch and use')
        self.bad(self.request([config[0], 'use: unmatched']), 'No matching checkout')
        (self.repo / 'other').mkdir()
        self.bad(self.request([f'path: {self.repo}/other', config[1]]), 'existing directory')
        target.rename(self.base / 'moved')
        git('init', '-q', str(target))
        (target / 'docs').mkdir()
        code, error = self.call(request, 'send', confirmed=True, reviewed=task)
        self.assertNotEqual(code, 0)
        self.assertIn('outside the matching checkout', error['error'])

    def test_target_whitespace_and_default_push_deny(self):
        request = self.request(['', f'  path : {self.repo}  ', ' \t', ' push : deny ', ''])
        task = self.good(request)
        self.assertEqual(task['default_push'], 'deny')
        code, sent = self.call(request, 'send', reviewed=task, confirmed=True)
        self.assertEqual(code, 0, sent)
        self.assertIn('push: deny', sent['content'])
        self.assertIn('feature', sent['content'])
        request['lines'] += ['## Child', '```agent-target', f'path: {self.repo}/docs', '```', 'child task']
        row = len(request['lines']) - 1
        request.update(start=[row, 0], end=[row, 0])
        self.assertEqual(self.good(request)['default_push'], 'deny')
        for fields in (['push: maybe'], ['default-push: deny'], ['path:  '], ['path: /tmp', ' path : /tmp'], ['  ']):
            self.assertNotEqual(self.call(self.request(fields))[0], 0, fields)

    def test_config_validation(self):
        for config in (['repo: /tmp'], ['mode: directory'], ['cwd: /tmp'], ['path: relative'],
                       ['path: /tmp/$HOME'], ['unknown: nope'], ['path: /tmp', 'path: /tmp']):
            self.assertNotEqual(self.call(self.request(config))[0], 0, config)
        r = self.request()
        r.update(start=[2, 0], end=[2, 5])
        self.bad(r, 'includes agent-target')
        r = self.request()
        r['lines'] += ['```agent-target', 'path: /tmp', '```']
        self.bad(r, 'Multiple')
        r = self.request()
        r['lines'] += ['# New', '```agent-target']
        self.bad(r, 'Unclosed')

    def test_ignore_directive_uses_shared_selection_parser(self):
        request = self.request([f'path: {self.repo}', '  ignore  ', ''])
        self.assertEqual(self.good(request)['path'], str(self.repo))
        request['lines'] += ['# Public', 'visible task']
        row = len(request['lines']) - 1
        request.update(start=[row, 0], end=[row, 0])
        self.assertEqual(self.good(request)['path'], str(self.workspace))
        for fields in (['ignore', 'ignore'], ['ignore: yes'], ['ignore', 'unknown: value'], ['ignore', 'path: ']):
            self.assertNotEqual(self.call(self.request(fields))[0], 0, fields)

    def test_routing_preserves_subdirectory_and_ignored_paths(self):
        for path, mode, subdir in ((self.repo, 'worktree', '.'), (self.repo/'docs', 'worktree', 'docs'),
                                   (self.repo/'scratch', 'directory', None), (self.workspace, 'directory', None)):
            task = self.good(self.request([f'path: {path}']))
            self.assertEqual((task['path'], task['mode'], task['subdir']), (str(path), mode, subdir))
            self.assertIsNone(task['branch'])
        self.bad(self.request([f'path: {self.base}/missing']), 'existing directory')
        self.bad(self.request([f'path: {self.workspace}', 'branch: feat/task']), 'branch requires')

    def test_no_block_defaults_to_cockpit_not_editor_cwd(self):
        r = dict(lines=['# Task', 'Selected task'], start=[1, 0], end=[1, 13], kind='line',
                 working_directory=str(self.repo))
        self.assertEqual(self.good(r)['path'], str(self.workspace))
        self.env['AGENT_CONFIG_DELEGATE_WORKSPACE'] = str(self.base / 'ignored-workspace')
        self.assertEqual(self.good(r)['path'], str(self.base / 'cockpit-workspace'))
        self.env['COCKPIT_WORKSPACE'] = str(self.repo)
        self.assertEqual(self.good(r)['path'], str(self.repo))

    def test_exact_character_selection(self):
        r = self.request(prompt='before 日本語 after')
        r.update(kind='character', start=[5, 7], end=[5, 16])
        self.assertEqual(self.good(r)['prompt'], '日本語')
        r['lines'].append('次の行 suffix')
        r.update(end=[6, 9])
        self.assertEqual(self.good(r)['prompt'], '日本語 after\n次の行')
        r['kind'] = 'block'
        self.bad(r, 'Block')

    def test_cancel_no_process_and_frozen_review(self):
        r = self.request()
        self.assertEqual(self.call(r, 'send')[1], {'cancelled': True})
        self.assertFalse((self.base / 'tmux.log').exists())
        task = self.good(r)
        r['lines'][-1] = 'changed'
        self.assertIn('changed', self.call(r, 'send', reviewed=task, confirmed=True)[1]['error'])
        self.assertFalse((self.base / 'sent').exists())

    def test_literal_payload_without_terminal_delivery(self):
        r = self.request()
        task = self.good(r)
        code, result = self.call(r, 'send', reviewed=task, confirmed=True)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['plan_targets'], [])
        text = result['content']
        self.assertTrue(text.endswith(task['prompt']))
        self.assertIn('read-only delegate when appropriate', text)
        self.assertIn('concrete implementation scope and executable verification plan', text)
        self.assertIn('one implementation Permit with a structured reply', text)
        self.assertIn('Decide', text)
        for heading in ('背景', '解決方法', '変更後の挙動'):
            self.assertIn(heading, text)
        self.assertIn('delegate once without a second permission', text)
        self.assertIn('For implementation-oriented requests explicitly scoped to research/discussion', text)
        self.assertIn('requiring neither a fix nor requested implementation planning', text)
        self.assertIn('When any investigation identifies a concrete defect requiring implementation', text)
        self.assertIn('Do not mark the selected question done merely because the defect was explained', text)
        self.assertIn('state=blocked, actor=user, actions=[that Permit ID]', text)
        self.assertIn('verification commands with expected results', text)
        self.assertIn('Do not reissue Permit for already authorized work', text)
        self.assertIn('can be answered without implementation Permits', text)
        self.assertNotIn('# Target', text)
        self.assertFalse((self.base / 'tmux.log').exists())
        self.assertFalse((self.repo / 'NEVER').exists())

    def test_adapter_specific_delegation_payload(self):
        request = self.request()
        task = self.good(request)
        for worker, command in (('bob', 'bob-delegate'), ('codex', 'codex-delegate'),
                                ('claude:sonnet', 'agent-delegate'), (None, 'bob-delegate')):
            with self.subTest(worker=worker):
                self.env.pop('AGENT_CONFIG_ACP_WORKER_MODEL', None)
                if worker:
                    self.env['AGENT_CONFIG_ACP_WORKER_MODEL'] = worker
                planner = 'bob' if worker == 'codex' else 'codex'
                code, result = self.call(request, 'send', reviewed=task, confirmed=True, adapter=planner)
                self.assertEqual(code, 0, result)
                text = result['content']
                self.assertIn('use `' + command + '`', text)
                if command == 'bob-delegate':
                    self.assertIn('bob-delegate --repo ROOT --worktree-subdir RELATIVE BRANCH PROMPT', text)
                    self.assertIn('omit execute_command.cwd or keep it at that workspace', text)
                else:
                    self.assertNotIn('bob-delegate --repo', text)
                self.assertEqual(result['plan_targets'], [])
                self.assertTrue(text.endswith(task['prompt']))
                for common in ('agent-task action', 'agent-task progress', 'agent-task finish',
                               'codex-delegate --ocp progress'):
                    self.assertIn(common, text)
                if command != 'codex-delegate':
                    self.assertNotIn('--plan-task', text)
                    self.assertNotIn('--user-request', text)
                    self.assertNotIn('--task-description', text)
                    self.assertIn('agent-task bind ID', text)

    def test_edit_opens_codecompanion_without_tmux_and_preserves_cloud_note(self):
        cloud = self.base / 'cloud note.md'
        cloud.write_text('# My unchanged plan\n')
        (self.workspace / 'plan.md').symlink_to(cloud)
        self.script('nvim', """
with open(os.environ['TASK_BASE'] + '/editor', 'w') as stream:
    json.dump([sys.argv[1:], os.getcwd(), os.environ['AGENT_CONFIG_DELEGATE_RUNTIME']], stream)
""")
        self.env.pop('TMUX', None)
        self.env.pop('TMUX_PANE', None)
        result = subprocess.run([str(CLI), 'edit'], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        args, cwd, runtime = json.loads((self.base/'editor').read_text())
        self.assertEqual(args[-1], str(self.workspace/'plan.md'))
        self.assertEqual(cwd, str(self.workspace))
        self.assertEqual(runtime, str(ROOT/'deploy/nvim'))
        self.assertIn("autocmd VimEnter * ++once lua vim.schedule(function() require('agent_config_delegate').start() end)", args)
        self.assertEqual(cloud.read_text(), '# My unchanged plan\n')
        self.assertFalse((self.base/'tmux.log').exists())
        cloud.unlink()
        result = subprocess.run([str(CLI), 'edit'], env=self.env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Broken plan.md symlink', result.stdout)

    def test_display_refresh(self):
        result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                 str(ROOT / 'tests/ocp_display_refresh.lua')],
                                cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_notes_only_cli(self):
        result = subprocess.run(['python3', str(ROOT / 'tests/test_plan_no_llm.py'), '-q'],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_headless_nvim(self):
        self.headless_nvim()

    def test_codex_orchestrator_model(self):
        self.env['AGENT_CONFIG_ACP_WORKER_MODEL'] = 'claude'
        self.env['AGENT_CONFIG_ACP_PLANNER_EFFORT'] = 'xhigh'
        self.headless_nvim([('codex', case) for case in ('new', 'model-resume', 'reset', 'model-failure')] +
                           [(agent, case) for agent in ('bob', 'claude') for case in ('new', 'model-resume')] +
                           [('claude', 'reset'), ('claude', 'model-failure'), (None, 'new')])

    def test_edit_opens_cockpit_after_session_restore(self):
        if not PLUGIN.is_dir():
            self.skipTest('Set CODECOMPANION_RUNTIME to installed CodeCompanion 19.27.0')
        # First editor lifetime creates parent and child associations, then renames/reorders headings.
        self.headless_nvim([('bob', 'restart-create')])
        nvim = shutil.which('nvim')
        self.script('nvim', f"os.execv({nvim!r}, [{nvim!r}, '--headless', '-u', "
                    "os.environ['TASK_ROOT'] + '/tests/agent_task_startup.lua', '-i', 'NONE', '-n'] + sys.argv[1:])")
        self.script('bob', (ROOT/'tests/agent_task_acp.py').read_text())
        plan = self.workspace / 'plan.md'
        plan.write_text(plan.read_text() + '### Never opened\nText\n### Marker only <!-- ocp:unassociated -->\n')
        # Exact anonymous/deleted-section origins survive independently of Plan headings.
        origins = self.base / 'state/nvim/agent-config/cockpit/origins'
        for session_id in ('anonymous-unfinished', 'deleted-section-unfinished'):
            identity = dict(workspace=str(self.workspace), adapter='bob', session=session_id)
            key = hashlib.sha256(json.dumps(list(identity.values()), separators=(',', ':')).encode()).hexdigest()
            origin = origins / (key + '.json')
            origin.write_text(json.dumps(identity))
            folder = Path(str(origin) + '.actions')
            folder.mkdir(exist_ok=True)
            question = key[:32]
            (folder / '.questions').write_text(json.dumps({question: dict(id=question, origin=str(origin),
                delivery='delivered', state='pending', actor='coordinator', reason='Unanswered', text='Read notes')}))
            (folder / '.recovery').write_text(json.dumps(dict(manual=True, latest_user=dict(id='unfinished'))))
        unlisted = dict(workspace=str(self.workspace), adapter='bob', session='unlisted-origin')
        unlisted_key = hashlib.sha256(json.dumps(list(unlisted.values()), separators=(',', ':')).encode()).hexdigest()
        (origins / (unlisted_key + '.json')).write_text(json.dumps(unlisted))
        ledger = self.workspace / 'planner-ledger.json'
        entries = json.loads(ledger.read_text())
        entries['planners'].extend(dict(adapter='bob', session=session_id, state='active')
                                   for session_id in ('anonymous-unfinished', 'deleted-section-unfinished'))
        ledger.write_text(json.dumps(entries))
        session_ids = self.base / 'section-sessions'
        session_ids.write_text(json.dumps(json.loads(session_ids.read_text()) +
                                         ['anonymous-unfinished', 'deleted-section-unfinished']))
        saved_plan = plan.read_text()
        session = self.base / 'session.vim'
        session.write_text('silent only\nsilent tabonly\nedit ' + str(plan) + '\n')
        env = dict(self.env, CODECOMPANION_RUNTIME=str(PLUGIN),
                   PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'),
                   XDG_DATA_HOME=str(self.base/'data'), XDG_CONFIG_HOME=str(self.base/'config'),
                   XDG_CACHE_HOME=str(self.base/'cache'), AGENT_CONFIG_ACP_PLANNER_MODEL='bob',
                   TASK_REPO=str(self.repo), TASK_SESSION=str(session), ACP_SCENARIO='restart-resume',
                   ACP_LOAD_LATE_HISTORY='1')
        env.pop('TMUX', None)
        env.pop('TMUX_PANE', None)
        for restore in ('0', '1', 'plain', 'zero', 'fresh'):
            with self.subTest(restore=restore):
                marker = self.base / 'startup-checked'
                marker.unlink(missing_ok=True)
                selected_env = dict(env, TASK_RESTORE=restore,
                                    ACP_SCENARIO='new' if restore == 'fresh' else 'restart-resume')
                if restore == 'fresh':
                    selected_env['XDG_STATE_HOME'] = str(self.base / 'fresh-state')
                    (self.base / 'sent').unlink(missing_ok=True)
                prior_events = len((self.base / 'acp.log').read_text().splitlines())
                result = subprocess.run([str(CLI), 'edit'], env=selected_env,
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(marker.exists(), 'Editor exited before checking the restored cockpit')
                self.assertEqual(plan.read_text(), saved_plan)
                events = [json.loads(line)['method'] for line in
                          (self.base / 'acp.log').read_text().splitlines()[prior_events:]]
                self.assertEqual(events.count('session/new'), 1 if restore == 'fresh' else 0,
                                 'Only a fresh Default may create a session')
                self.assertEqual(events.count('session/load'), 0 if restore == 'fresh' else 3)
                self.assertEqual(events.count('session/prompt'), int(restore in ('zero', 'fresh')))
                self.assertEqual(session.read_text(), 'silent only\nsilent tabonly\nedit ' + str(plan) + '\n')

    def test_edit_initializes_plan_without_acp(self):
        nvim = shutil.which('nvim')
        self.script('nvim', f"os.execv({nvim!r}, [{nvim!r}, '--headless', '-u', "
                    "os.environ['TASK_ROOT'] + '/tests/agent_task_startup.lua', '-i', 'NONE', '-n'] + sys.argv[1:])")
        plan = self.workspace / 'plan.md'
        plan.write_text('# Fresh\n- [ ] Unassigned\n')
        env = dict(self.env, CODECOMPANION_RUNTIME=str(PLUGIN),
                   PLENARY_RUNTIME=str(PLUGIN.parent / 'plenary-nvim'),
                   XDG_DATA_HOME=str(self.base / 'data'), XDG_CONFIG_HOME=str(self.base / 'config'),
                   XDG_CACHE_HOME=str(self.base / 'cache'))
        for key in ('TMUX', 'TMUX_PANE', 'AGENT_CONFIG_ACP_PLANNER_MODEL', 'AGENT_CONFIG_ACP_WORKER_MODEL'):
            env.pop(key, None)
        for mode in ('unconfigured', 'missing-plugin'):
            with self.subTest(mode=mode):
                marker = self.base / 'startup-checked'
                marker.unlink(missing_ok=True)
                selected_env = dict(env, TASK_RESTORE=mode)
                if mode == 'missing-plugin':
                    selected_env['AGENT_CONFIG_ACP_PLANNER_MODEL'] = 'bob'
                result = subprocess.run([str(CLI), 'edit'], env=selected_env,
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                if mode == 'unconfigured':
                    for role in ('PLANNER', 'WORKER'):
                        self.assertIn(f'AGENT_CONFIG_ACP_{role}_MODEL is unset; using bob', result.stderr)
                self.assertTrue(marker.exists(), 'Editor exited before checking Plan initialization')
                self.assertEqual(plan.read_text(), '# Fresh\n- [ ] Unassigned\n')

    def test_section_identities(self):
        result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                 str(ROOT/'tests/ocp_sections.lua')], env=self.env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_action_required(self):
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Test', '-c',
                        'user.email=test@example.com', 'commit', '-qm', 'base', '--allow-empty'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'add', '-qb', 'feat/approval',
                        str(self.base / 'development target')], check=True, capture_output=True)
        self.stage_approval_hook()
        self.env['AGENT_APPROVAL_DIR'] = str(self.base / 'action-approvals')
        self.headless_nvim([('codex', 'actions')])

    def test_action_required_waiting(self):
        self.env['TASK_ACTION_CASE'] = 'waiting'
        self.env['TASK_SEED_PLANNER'] = '1'
        self.test_action_required()

    def test_action_required_choices(self):
        self.env['TASK_ACTION_CASE'] = 'choices'
        self.test_action_required()

    def test_action_owner_navigation(self):
        (self.base / 'tmux').unlink()
        socket = str(self.base / 'actions.sock')
        command = ['tmux', '-S', socket, '-f', '/dev/null']
        with subprocess.Popen(command + ['-C', 'new-session', '-s', 'plan'],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as client:
            try:
                while not client.stdout.readline().startswith('%session-changed'):
                    self.assertIsNone(client.poll())
                pane, server = subprocess.check_output(
                    command + ['display-message', '-p', '-t', 'plan', '#{pane_id} #{pid}'],
                    text=True).split()
                self.env.update(TMUX=f'{socket},{server},0', TMUX_PANE=pane, TASK_ACTION_CASE='navigation')

                def run_in_pane(argv, env, timeout, **kwargs):
                    editor_socket = str(self.base / 'owner.sock')
                    state = Path(env['XDG_STATE_HOME']) / 'agent-config/cockpit'
                    state.mkdir(parents=True)
                    output = self.base / 'nvim-output'
                    status = self.base / 'nvim-status'
                    # Pass only fixture overrides to the isolated server's pane.
                    overrides = [f'{key}={value}' for key, value in env.items()
                                 if os.environ.get(key) != value and key not in ('TMUX', 'TMUX_PANE')]
                    launch = shlex.join(['env', *overrides, *argv, '--listen', editor_socket])
                    with (state / 'test.lock').open('w') as lock:
                        json.dump(dict(pane=pane, tmux=env['TMUX'], server=editor_socket), lock)
                        lock.flush()
                        fcntl.flock(lock, fcntl.LOCK_EX)
                        subprocess.run(command + ['respawn-pane', '-k', '-t', pane,
                            f'{launch} >{shlex.quote(str(output))} 2>&1; echo $? >{shlex.quote(str(status))}; '
                            'tmux wait-for -S editor-done'], check=True)
                        subprocess.run(command + ['wait-for', 'editor-done'], check=True, timeout=timeout)
                        return subprocess.CompletedProcess(argv, int(status.read_text()), output.read_text(), '')

                self.headless_nvim([('codex', 'actions')], run_editor=run_in_pane)
            finally:
                client.terminate()
                subprocess.run(command + ['kill-server'], capture_output=True)

    def test_automatic_worker_logs(self):
        self.headless_nvim([('codex', 'worker-logs')])

    def test_panel_placement(self):
        self.headless_nvim([('bob', 'panel-layout')])

    def test_ocp_session_usage(self):
        database = self.base / '.bob/db/bob.db'
        database.parent.mkdir(parents=True)
        with sqlite3.connect(database) as db:
            db.executescript('''CREATE TABLE tasks (id TEXT PRIMARY KEY, parent_id TEXT,
                project_id TEXT, costs TEXT, env TEXT);
                CREATE TABLE messages (id TEXT PRIMARY KEY, task_id TEXT, role TEXT,
                data TEXT, created_at INTEGER);''')
            for session, parent, cost in [('previous', None, 1.25), ('fresh', None, 2.5),
                                           ('child', 'previous', 99), ('unrelated', None, 999)]:
                db.execute('INSERT INTO tasks VALUES (?, ?, ?, ?, ?)',
                           (session, parent, ('file:' if session in ('fresh', 'child') else '') + str(self.workspace),
                            json.dumps(dict(cost=cost, contextTokens=9999)), '{}'))
                for timestamp, tokens in [(1, 800), (2, 123)]:
                    db.execute('INSERT INTO messages VALUES (?, ?, ?, ?, ?)',
                               (session + str(timestamp), session, 'assistant',
                                json.dumps({'_meta': {'spend': {'contextTokens': tokens, 'cost': 0.25}}}), timestamp))
        before = database.read_bytes()
        def read_usage(session, workspace=None):
            result = subprocess.run([str(CLI), 'bob-usage'],
                                    input=json.dumps(dict(session=session, workspace=workspace or str(self.workspace))),
                                    env=self.env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)
        self.assertEqual(read_usage('previous'), dict(session='previous', used=123,
                                                     cost=dict(amount=1.25, currency='Bobcoins')))
        self.assertEqual(read_usage('fresh'), dict(session='fresh', used=123,
                                                  cost=dict(amount=2.5, currency='Bobcoins')))
        for session, workspace in [('child', None), ('missing', None), ('previous', str(self.repo)),
                                   ('fresh', str(self.repo)), ('fresh', str(self.workspace) + '-other')]:
            self.assertEqual(read_usage(session, workspace), dict(session=session))
        self.assertEqual(database.read_bytes(), before, 'Read-only access must not change the source DB')
        self.headless_nvim([(agent, 'tab-usage') for agent in ('bob', 'codex', 'claude')]
                           + [('bob', 'tab-bob-usage')])
        with sqlite3.connect(database) as db:
            for value, expected in [(0, True), (-1, False), (True, False), ('123', False), (None, False)]:
                db.execute('UPDATE tasks SET costs = ? WHERE id = ?', (json.dumps(dict(cost=value)), 'previous'))
                db.execute('UPDATE messages SET data = ? WHERE id = ?',
                           (json.dumps({'_meta': {'spend': {'contextTokens': value}}}), 'previous2'))
                db.commit()
                usage = read_usage('previous')
                self.assertEqual('used' in usage, expected)
                self.assertEqual('cost' in usage, expected)

    def test_duplicate_section_startup(self):
        self.headless_nvim([('bob', 'duplicate-start'), ('bob', 'duplicate-open')])

    def test_section_navigation(self):
        self.env['TASK_SEED_PLANNER'] = '1'
        self.headless_nvim([('bob', 'section-navigation-cursor'), ('bob', 'section-navigation-tab')])

    def test_plan_refresh_cleanup(self):
        self.headless_nvim([('bob', 'tab-refresh-cleanup')])

    def test_ocp_tab_navigation(self):
        self.env['TASK_SEED_PLANNER'] = '1'
        self.headless_nvim([('bob', case) for case in ('tab-navigation', 'tab-plan-view', 'tab-preserve-views')])

    def test_ocp_tab_spinner(self):
        self.env['TASK_SEED_PLANNER'] = '1'
        self.headless_nvim([('bob', case) for case in ('tabs', 'activity', 'prompt-error', 'cancel-normal', 'cancel-insert')]
                           + [(agent, 'prompt-error') for agent in ('codex', 'claude')])

    def test_conversation_tabs(self):
        self.headless_nvim([('bob', 'tabs'), ('bob', 'message-boundaries')])

    def test_clear_context_delegate(self):
        self.headless_nvim([(agent, 'clear-delegate-' + case)
                            for agent in ('codex', 'bob') for case in ('success', 'cancel', 'failure')])

    def test_clear_context_delegate_enter(self):
        self.env['TASK_CLEAR_CONFIRM'] = '<CR>'
        self.headless_nvim([('codex', 'clear-delegate-success')])

    def test_clear_context_delegate_single_confirmation(self):
        self.env['TASK_CLEAR_CONFIRM'] = '<CR>'
        self.env['TASK_CLEAR_REVIEW'] = '1'
        self.headless_nvim([('codex', 'clear-delegate-success')])

    def test_delegate_terminal_single_confirmation(self):
        """Actual terminal UI must reach fixture ACP with just the original Enter."""
        tmux_binary = shutil.which('tmux', path=os.environ['PATH'])
        if not PLUGIN.is_dir() or not tmux_binary or not shutil.which('nvim'):
            self.skipTest('CodeCompanion, tmux and Neovim are required')
        (self.base / 'agent-task').symlink_to(CLI)
        (self.base / 'codex-delegate').symlink_to(ROOT / 'bin/codex-delegate')
        self.script('codex-acp', (ROOT / 'tests/agent_task_acp.py').read_text())
        for mode in ('current', 'clear'):
            for shape, selection in (
                    ('multiline', ['- selected 日本語', '  child details', '  final detail']),
                    ('long', ['- ' + '長い選択 text ' * 80]),
                    ('label', ['- short selection'])):
                with self.subTest(mode=mode, shape=shape):
                    case = self.base / (mode + '-' + shape)
                    case.mkdir()
                    (case / 'workspace').mkdir()
                    (case / 'selection').write_text(json.dumps(selection))
                    socket = str(case / 'tmux')
                    editor_socket = str(case / 'nvim')
                    env = dict(self.env, TASK_BASE=str(case), TASK_LOG=str(case / 'sent'),
                               TASK_REPO=str(self.repo), CODECOMPANION_RUNTIME=str(PLUGIN),
                               PLENARY_RUNTIME=str(PLUGIN.parent / 'plenary-nvim'),
                               AGENT_CONFIG_ACP_PLANNER_MODEL='codex', AGENT_CONFIG_DELEGATE_CONFIRM='1',
                               AGENT_CONFIG_DELEGATE_WORKSPACE=str(case / 'workspace'),
                               TASK_TERMINAL_SHAPE=shape,
                               ACP_SCENARIO='clear-delegate-success',
                               XDG_STATE_HOME=str(case / 'state'), XDG_DATA_HOME=str(case / 'data'),
                               XDG_CONFIG_HOME=str(case / 'config'), XDG_CACHE_HOME=str(case / 'cache'))
                    env.pop('TMUX', None)
                    env.pop('TMUX_PANE', None)

                    def tmux(*args):
                        return subprocess.check_output([tmux_binary, '-S', socket, *args],
                                                       env=env, text=True)

                    def screen():
                        return tmux('capture-pane', '-p')

                    def wait(test, description):
                        deadline = time.monotonic() + 10
                        while time.monotonic() < deadline:
                            self.assertFalse((case / 'error').exists(),
                                             (case / 'error').read_text() if (case / 'error').exists() else '')
                            if test():
                                return
                            time.sleep(0.03)
                        self.fail(description + '\n' + screen())

                    command = shlex.join(['nvim', '-u', 'NONE', '-i', 'NONE', '--listen', editor_socket,
                                          '-c', 'luafile ' + str(ROOT / 'tests/delegate_terminal.lua')])
                    tmux('new-session', '-d', '-s', 'delegate', '-x', '80', '-y', '24', command)
                    try:
                        wait(lambda: (case / 'ready').exists(), 'Terminal did not become ready')
                        tmux('send-keys', '-l', 'V' + 'j' * (len(selection) - 1) +
                             (' aD' if mode == 'current' else ' ad'))
                        confirmation = ('Delegate to current Planner?' if mode == 'current'
                                        else 'Clear context and delegate?')
                        wait(lambda: confirmation in screen(), 'Missing original confirmation')
                        self.assertFalse((case / 'sent').exists(), 'Must wait for real confirmation')
                        tmux('send-keys', 'Enter')

                        def delivered():
                            self.assertNotIn('Press ENTER', screen(), 'Unexpected second Enter wait')
                            if not (case / 'sent').exists():
                                return False
                            expression = "luaeval('(function() local c = require(\"codecompanion\").last_chat(); return not c.current_request and #c._cockpit.queue == 0 end)()')"
                            result = subprocess.run(['nvim', '--server', editor_socket, '--remote-expr', expression],
                                                    env=env, capture_output=True, text=True, timeout=3)
                            return result.returncode == 0 and result.stdout.strip() == 'true'

                        wait(delivered, 'One confirmation did not complete ACP submission')
                        events = [json.loads(line) for line in (case / 'acp.log').read_text().splitlines()]
                        prompts = [event['params'] for event in events if event.get('method') == 'session/prompt']
                        self.assertEqual(len(prompts), 1, 'Full payload must be delivered exactly once')
                        payload = '\n'.join(part['text'] for part in prompts[0]['prompt'])
                        self.assertEqual(payload.count('Selected text:\n' + '\n'.join(selection)), 1)
                        self.assertNotIn('Unsent Planner draft', payload)
                        self.assertEqual(prompts[0]['sessionId'], 'previous' if mode == 'current' else 'fresh')
                    finally:
                        subprocess.run([tmux_binary, '-S', socket, 'kill-server'], capture_output=True)

    def test_plan_delegate_mappings(self):
        result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                 str(ROOT / 'tests/plan_delegate_mappings.lua')],
                                cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_plan_normal_delegate(self):
        self.headless_nvim([(agent, 'clear-delegate-normal') for agent in ('codex', 'bob')])

    def test_plan_normal_delegate_review(self):
        self.env['TASK_NORMAL_REVIEW'] = '1'
        self.headless_nvim([('codex', 'clear-delegate-normal')])

    def test_plan_normal_delegate_cancel(self):
        self.env['TASK_NORMAL_CANCEL'] = '1'
        self.headless_nvim([('codex', 'clear-delegate-normal')])

    def test_saved_default_reset(self):
        self.headless_nvim([('bob', 'reset'), ('bob', 'reset-failure'), ('codex', 'reset'), ('claude', 'reset')])

    def test_section_restart(self):
        self.headless_nvim([('bob', case) for case in ('restart-create', 'restart-resume', 'restart-failure')])

    def test_empty_ledger_starts_only_default(self):
        self.env['TASK_LEDGER_START'] = '1'
        self.headless_nvim([('bob', 'new')])

    def test_restore_multiple_planners(self):
        self.script('tmux', """
if sys.argv[1:5] == ['display-message', '-p', '-t', '%8']:
    print('7 %8 42 ' + 'b'*32 + ' 17')
else:
    sys.exit(1)
""")
        self.env['TASK_MULTIPLE_PLANNERS'] = '1'
        self.headless_nvim([('bob', 'restart-create'), ('bob', 'restart-resume')])

    def test_finish_planner_layout(self):
        self.headless_nvim([('bob', case) for case in ('finish-success', 'finish-failure', 'finish-protect', 'finish-view', 'finish-last')])

    def test_cleanup_planners(self):
        rules = self.base / '.claude/CLAUDE.md'
        rules.parent.mkdir()
        rules.write_text('Fixture rule.\n')
        (self.base / 'plan').symlink_to(ROOT / 'bin/plan')
        self.headless_nvim([('bob', 'finish-cleanup')])

    def test_done_planners_restart(self):
        self.env['TASK_MULTIPLE_PLANNERS'] = '1'
        self.env['TASK_PLANNER_STATES'] = '1'
        self.headless_nvim([('bob', 'restart-create'), ('bob', 'restart-resume')])

    def test_request_queue(self):
        self.env['TASK_SEED_PLANNER'] = '1'
        self.headless_nvim([('bob', case) for case in ('request-queue', 'request-rapid', 'queue-cli-error', 'queue-submit-error', 'queue-acp-error', 'queue-session-change')])

    def test_queue_cancel_recovery(self):
        self.env['TASK_SEED_PLANNER'] = '1'
        self.headless_nvim([('bob', case) for case in ('recovery-failed', 'cancel-recovery', 'cancel-normal', 'cancel-insert')])

    def test_execution_release(self):
        self.env['TASK_SEED_PLANNER'] = '1'
        self.headless_nvim([('codex', 'execution-release')])

    def test_live_input_queue(self):
        self.env['TASK_SEED_PLANNER'] = '1'
        self.headless_nvim([('bob', 'live-input')])

    def stage_approval_hook(self):
        hook = self.base / '.local/share/agent-config/hooks/agent-approval-marker'
        hook.parent.mkdir(parents=True)
        hook.symlink_to(ROOT / 'scripts/agent-approval-marker')

    def test_improve_cli(self):
        repo = self.base / 'agent-config'
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        note = self.workspace / 'plan.md'
        section = f'## Project\n```agent-target\npath: {repo}\n```\n- unrelated task\n'
        self.env.pop('TMUX', None)
        self.env.pop('TMUX_PANE', None)
        self.env.update(AGENT_CONFIG_ACP_PLANNER_MODEL='codex', ACP_SCENARIO='improve',
                        CODECOMPANION_RUNTIME=str(PLUGIN), PLENARY_RUNTIME=str(PLUGIN.parent / 'plenary-nvim'),
                        XDG_CONFIG_HOME=str(self.base / 'config'), XDG_DATA_HOME=str(self.base / 'data'),
                        XDG_CACHE_HOME=str(self.base / 'cache'))
        seed_previous_planner(self.workspace, self.env['XDG_STATE_HOME'], 'codex')
        self.script('codex-acp', (ROOT / 'tests/agent_task_acp.py').read_text())
        nvim = shutil.which('nvim')
        self.script('nvim', f"""
args = [] if '--server' in sys.argv else ['--headless', '-u', os.environ['TASK_BASE'] + '/init.lua', '-i', 'NONE', '-n']
os.execv({nvim!r}, [{nvim!r}, *args, *sys.argv[1:]])
""")
        (self.base / 'init.lua').write_text("""
vim.opt.runtimepath:prepend(vim.env.CODECOMPANION_RUNTIME)
vim.opt.runtimepath:prepend(vim.env.PLENARY_RUNTIME)
vim.defer_fn(function() vim.cmd('cquit') end, 18000)
local function invoke_again()
  local function sent() return vim.fn.filereadable(vim.env.TASK_LOG) == 1 end
  if not sent() then return vim.defer_fn(invoke_again, 100) end
  vim.fn.delete(vim.env.TASK_LOG)
  local plan = vim.fn.bufnr(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE .. '/plan.md')
  vim.api.nvim_buf_set_lines(plan, 0, 0, false, { '# Unsaved', '', '', '', '' })
  local response
  vim.system({'improve', 'agent-config'}, {text=true}, function(result) response = result end)
  if not vim.wait(9000, function() return response ~= nil end) or response.code ~= 0 then
    print(vim.inspect(response))
    vim.cmd('cquit')
  end
  if not vim.wait(5000, sent) then vim.cmd('cquit') end
  vim.cmd('qa!')
end
vim.defer_fn(invoke_again, 100)
""")
        def invoke():
            return subprocess.run([str(ROOT / 'bin/improve'), 'agent-config'], env=self.env,
                                  text=True, capture_output=True, timeout=25)
        note.write_text(section + section)
        result = invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('found 2', result.stderr)
        note.write_text(section)
        result = invoke()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        events = map(json.loads, (self.base / 'acp.log').read_text().splitlines())
        prompts = [event['params'] for event in events if event['method'] == 'session/prompt']
        self.assertEqual([p['sessionId'] for p in prompts], ['fresh', 'fresh'])
        for prompt in prompts:
            text = ' '.join(part['text'] for part in prompt['prompt'])
            self.assertIn('improve agent-config', text)
            self.assertNotIn('unrelated task', text)
        self.assertNotIn('Unsaved', note.read_text())

    def test_improve_scope(self):
        other = self.base / 'agent-config'
        subprocess.run(['git', 'init', '-q', str(other)], check=True)
        lines = ['## First', '```agent-target', f'path: {self.repo}', '```', '### Child',
                 '### Second', '```agent-target', f'path: {other}', '```', '## Outside']
        def cursor(row):
            return dict(lines=lines, kind='improve', start=[row, 0], end=[row, 0])
        self.assertEqual(self.good(cursor(4))['repo'], str(self.repo))
        task = self.good(cursor(5))
        self.assertEqual(task['repo'], str(other))
        self.assertEqual(task['prompt'].splitlines()[0], 'improve agent-config')
        self.assertIsNone(task['completion'])
        self.bad(cursor(9), 'requires a repository path')

    def test_improve(self):
        self.env['TASK_SEED_PLANNER'] = '1'
        self.headless_nvim([('codex', 'improve')])

    def test_approval_submission(self):
        self.env["TASK_SEED_PLANNER"] = "1"
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Test', '-c',
                        'user.email=test@example.com', 'commit', '-qm', 'base', '--allow-empty'], check=True)
        target = self.base / 'development target'
        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'add', '-qb', 'feat/approval', str(target)], check=True)
        self.stage_approval_hook()
        self.env.pop('AGENT_APPROVAL_DIR', None)
        self.env.pop('XDG_RUNTIME_DIR', None)
        self.headless_nvim([('codex', 'approval')])

    def test_next_message_draft(self):
        self.stage_approval_hook()
        self.headless_nvim([(agent, 'next-message') for agent in ('bob', 'claude', 'codex')])

    def test_input_protection(self):
        self.headless_nvim([('bob', 'input-protection'), ('bob', 'input-protection-empty')])

    def test_plan_close(self):
        self.headless_nvim([('bob', case) for case in (
            'close-plan', 'close-plan-window', 'close-acp', 'close-acp-window', 'close-acp-chat',
            'close-plan-tabs-first', 'close-plan-tabs-last',
            'close-plan-tabs-unsaved', 'close-plan-tabs-unsaved-other')])

    def test_queue_send_now(self):
        self.env['TASK_SEED_PLANNER'] = '1'
        self.headless_nvim([('codex', 'steering-' + case) for case in (
            'injected', 'unsupported', 'old-version', 'idle', 'completion', 'error', 'barriers',
            'unexpected', 'timeout')] + [('claude', 'steering-injected')])

    def test_owner_routing_queue(self):
        self.env['TASK_SEED_PLANNER'] = '1'
        self.headless_nvim([('codex', 'owner-routing')])
        self.assertEqual((self.base / 'owner-routing-verified').read_text(), 'verified\n')

    def test_multi_plan_queue(self):
        self.env['TASK_SEED_PLANNER'] = '1'
        self.headless_nvim([('bob', case) for case in ('multi-plan', 'multi-plan-dirty')])

    def test_plan_scope_later_me_launch(self):
        self.script('gwt-path', "from pathlib import Path\nPath(os.environ['TASK_BASE'] + '/launch-boundary').write_text('reached')\nsys.exit('fixture worktree boundary')")
        self.headless_nvim([('codex', 'plan-scope')])

    def test_selection_timer_close(self):
        self.headless_nvim([('bob', 'selection-timer-' + case) for case in ('ready', 'cancel', 'timeout')])

    def headless_nvim(self, selected_cases=None, run_editor=subprocess.run):
        (self.base / 'agent-task').symlink_to(CLI)
        (self.base / 'codex-delegate').symlink_to(ROOT / 'bin/codex-delegate')
        if not PLUGIN.is_dir():
            self.skipTest('Set CODECOMPANION_RUNTIME to installed CodeCompanion 19.27.0')
        fake = "with open(os.environ['TASK_BASE'] + '/started', 'w') as stream: stream.write(sys.argv[0])\n"
        fake += (ROOT/'tests/agent_task_acp.py').read_text()
        for command in ('bob', 'codex-acp', 'claude-agent-acp'):
            self.script(command, fake)
        env = dict(self.env, TASK_REPO=str(self.repo), CODECOMPANION_RUNTIME=str(PLUGIN),
                   PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'),
                   XDG_STATE_HOME=str(self.base/'state'), XDG_DATA_HOME=str(self.base/'data'),
                   XDG_CONFIG_HOME=str(self.base/'config'), XDG_CACHE_HOME=str(self.base/'cache'))
        cases = [('bob', scenario) for scenario in (
            'resume', 'new', 'editor-prefix', 'auto-send', 'auto-send-zero',
            'load-failure', 'list-failure', 'close-plan', 'close-plan-window',
            'close-acp', 'close-acp-window', 'close-acp-chat', 'cancel-normal', 'cancel-insert',
            'reset', 'reset-failure', 'login', 'login-failure', 'login-unsupported', 'activity', 'prompt-error')]
        cases += [(choice, 'new') for choice in ('codex', 'claude', 'claude_code')]
        cases += [(choice, scenario) for choice in ('codex', 'claude') for scenario in ('reset', 'login', 'login-failure', 'login-unsupported')]
        cases += [('claude', scenario) for scenario in ('login-remote', 'login-cancel')]
        cases += [('invalid', 'no-agent')]
        if selected_cases is not None:
            cases = selected_cases
        if any(scenario == 'restart-create' for _, scenario in cases):
            # Existing restart coverage starts from a recorded Default, not ACP discovery.
            workspace = str(self.workspace)
            cockpit = self.base / 'state/nvim/agent-config/cockpit'
            identity = dict(workspace=workspace, adapter='bob', session='previous')
            origin_key = hashlib.sha256(json.dumps(list(identity.values()), separators=(',', ':')).encode()).hexdigest()
            origins = cockpit / 'origins'
            origins.mkdir(parents=True, exist_ok=True)
            (origins / (origin_key + '.json')).write_text(json.dumps(identity))
            defaults = cockpit / 'defaults' / hashlib.sha256(b'bob').hexdigest()
            defaults.mkdir(parents=True, exist_ok=True)
            (defaults / (hashlib.sha256(workspace.encode()).hexdigest() + '.json')).write_text(
                json.dumps(dict(key=workspace, cwd=workspace, sessionId='previous')))
            (self.workspace / 'planner-ledger.json').write_text(json.dumps(dict(workspace=workspace,
                planners=[dict(adapter='bob', session='previous', state='active')])))
        for choice, scenario in cases:
            with self.subTest(choice=choice, scenario=scenario):
                log = self.base/'acp.log'
                log.unlink(missing_ok=True)
                started = self.base/'started'
                started.unlink(missing_ok=True)
                for marker in ('closed', 'sent', 'cancelled', 'terminal', 'continue-1', 'continue-2', 'release-previous', 'release-second'):
                    (self.base/marker).unlink(missing_ok=True)
                selected_env = dict(env, ACP_SCENARIO=scenario)
                if choice == 'bob' and scenario == 'resume':
                    selected_env['ACP_LOAD_LATE_HISTORY'] = '1'
                if choice == 'claude' and scenario == 'model-failure':
                    selected_env['AGENT_CONFIG_ACP_PLANNER_EFFORT'] = 'unsupported'
                if scenario == 'next-message':
                    selected_env['AGENT_APPROVAL_DIR'] = str(self.base / ('approval-' + choice))
                if not scenario.startswith('restart-'):
                    selected_env['XDG_STATE_HOME'] = str(self.base / ('state-' + str(choice) + '-' + scenario))
                if self.env.get('TASK_SEED_PLANNER') or scenario in ('reset', 'reset-failure', 'clear-delegate-normal'):
                    # These scenarios exercise an existing Planner conversation.
                    adapter = 'claude_code' if choice == 'claude' else choice
                    seed_previous_planner(self.workspace, selected_env['XDG_STATE_HOME'], adapter)
                selected_env.pop('AGENT_CONFIG_ACP_PLANNER_MODEL', None)
                if scenario == 'clear-delegate-normal':
                    selected_env['AGENT_CONFIG_ACP_WORKER_MODEL'] = 'bob' if choice == 'codex' else 'codex'
                if choice is not None:
                    selected_env['AGENT_CONFIG_ACP_PLANNER_MODEL'] = choice
                    if choice in ('bob', 'claude') and scenario == 'model-resume':
                        selected_env['AGENT_CONFIG_ACP_PLANNER_MODEL'] += ':fixture-model'
                    if choice == 'codex' and scenario in ('model-resume', 'reset', 'model-failure'):
                        selected_env['AGENT_CONFIG_ACP_PLANNER_MODEL'] += ':gpt-6.2-astra'
                script = ROOT / 'tests' / ('agent_task_close_ui.lua' if 'unsaved' in scenario else 'agent_task_nvim.lua')
                # -l exits on EOF when a real insert/completion input loop starts.
                entry = ['-l', str(script)]
                if scenario == 'actions':
                    entry = ['-c', 'lua local ok, err = xpcall(function() dofile(' + json.dumps(str(script)) +
                             ') end, debug.traceback); if not ok then vim.api.nvim_err_writeln(err); vim.cmd("cquit") end']
                result = run_editor(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', *entry],
                                        cwd=self.repo if scenario == 'finish-cleanup' else None, env=selected_env,
                                        capture_output=True, text=True, timeout=60 if scenario == 'actions' else 30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                if scenario == 'editor-prefix':
                    self.assertTrue((self.base/'prefix-completed').exists(), 'Editor exited at the partial <Space>a sequence')
                if scenario == 'no-agent':
                    self.assertFalse(started.exists(), 'No agent process may start')
                    self.assertFalse(log.exists())
                    self.assertFalse((self.base/'sent').exists())
                    continue
                if scenario.startswith('close-'):
                    self.assertTrue((self.base/'closed').exists(), result.stdout + result.stderr)
                    self.assertEqual((self.base/'closed').read_text(), 'closed\n')
                    tmux_log = self.base / 'tmux.log'
                    if tmux_log.exists():
                        for line in tmux_log.read_text().splitlines():
                            self.assertIn(json.loads(line)[0], ('display-message', 'list-sessions'),
                                             'Closing the editor must not control tmux workers')
                command = {'bob': 'bob', 'codex': 'codex-acp', 'claude': 'claude-agent-acp',
                           'claude_code': 'claude-agent-acp'}[choice or 'bob']
                self.assertEqual(Path(started.read_text()).name, 'claude-agent-acp' if scenario == 'actions' and not self.env.get('TASK_ACTION_CASE') else command)
                events = [json.loads(line) for line in log.read_text().splitlines()]
                methods = [event['method'] for event in events]
                if self.env.get('TASK_LEDGER_START'):
                    self.assertNotIn('session/list', methods, 'An empty ledger must not discover ACP sessions')
                    self.assertEqual(methods.count('session/new'), 1)
                    self.assertNotIn('session/load', methods)
                settings = [event['params'] for event in events if event['method'] == 'session/set_config_option']
                if choice == 'codex' and scenario in ('new', 'model-resume', 'reset', 'model-failure'):
                    sessions = [event['params'].get('sessionId', 'first' if scenario == 'new' else 'fresh')
                                for event in events if event['method'] in ('session/new', 'session/load')]
                    model = selected_env['AGENT_CONFIG_ACP_PLANNER_MODEL'].partition(':')[2]
                    expected = [dict(sessionId=session, configId=key, value=value) for session in sessions
                                for key, value in (('model', model), ('reasoning_effort', 'medium')) if value]
                    self.assertEqual(settings, expected[:1] if scenario == 'model-failure' else expected)
                elif choice != 'codex':
                    expected = []
                    if scenario == 'model-resume':
                        expected.append(dict(sessionId='previous', configId='provider-model', value='fixture-model'))
                    effort = selected_env.get('AGENT_CONFIG_ACP_PLANNER_EFFORT')
                    if choice in ('claude', 'claude_code') and effort:
                        sessions = {'new': ['first'], 'model-resume': ['previous'], 'reset': ['previous', 'fresh'],
                                    'model-failure': ['previous']}
                        expected.extend(dict(sessionId=session, configId='effort', value=effort)
                                        for session in sessions[scenario])
                    self.assertEqual(settings, expected)
                if scenario == 'improve':
                    prompts = [event['params'] for event in events if event['method'] == 'session/prompt']
                    self.assertEqual([p['sessionId'] for p in prompts], ['previous'] + ['fresh'] * 4)
                    texts = ['\n'.join(part['text'] for part in p['prompt']) for p in prompts]
                    self.assertEqual(texts[0], 'improve agent-config')
                    for text in texts[1:]:
                        self.assertIn(str(self.repo), text)
                        self.assertIn('"default_push": "deny"', text)
                        self.assertNotIn('unrelated task', text)
                        self.assertNotIn('keep draft', text)
                        for phrase in ('one cycle', 'improve repo with spaces', 'baseline', 'acceptance criteria',
                                       'independent task', 'corrective human interventions', 'required approvals',
                                       'tokens', 'unknown', 'human review', 'no candidate', 'Worker'):
                            self.assertIn(phrase, text)
                    continue
                if scenario == 'plan-scope':
                    self.assertEqual(methods.count('session/prompt'), 11)
                    self.assertEqual(methods.count('session/new'), 1)
                    continue
                if scenario.startswith('steering-'):
                    self.assertNotIn('session/cancel', methods)
                    continue
                if scenario == 'actions':
                    self.assertEqual(methods.count('session/new'), 1)
                    self.assertEqual(methods.count('session/load'), 1 if self.env.get('TASK_ACTION_CASE') in ('choices', 'navigation') else 2, events)
                    self.assertEqual(methods.count('session/prompt'), {'waiting': 2, 'choices': 10, 'navigation': 0}.get(self.env.get('TASK_ACTION_CASE'), 9), events)
                    continue
                if scenario.startswith('section-navigation-'):
                    self.assertEqual(methods.count('session/new'), 3)
                    self.assertEqual(methods.count('session/load'), 1)
                    self.assertNotIn('session/prompt', methods)
                    continue
                if scenario.startswith('restart-'):
                    if scenario == 'restart-resume' and self.env.get('TASK_PLANNER_STATES'):
                        self.assertEqual(methods.count('session/new'), 2)
                        self.assertEqual(methods.count('session/load'), 4)
                        self.assertNotIn('session/prompt', methods)
                        continue
                    self.assertEqual(methods.count('session/new'), (4 if self.env.get('TASK_MULTIPLE_PLANNERS') else 3) if scenario == 'restart-create' else 0)
                    self.assertEqual(methods.count('session/load'), {'restart-create': 1, 'restart-resume': 5 if self.env.get('TASK_MULTIPLE_PLANNERS') else 4, 'restart-failure': 2}[scenario])
                    if scenario == 'restart-create' and self.env.get('TASK_MULTIPLE_PLANNERS'):
                        self.assertEqual(methods.count('session/prompt'), 1)
                    else:
                        self.assertNotIn('session/prompt', methods)
                    if scenario == 'restart-resume' and self.env.get('TASK_MULTIPLE_PLANNERS'):
                        expected = ['previous'] + json.loads((self.base / 'expected-sections').read_text())
                        loaded = [event['params']['sessionId'] for event in events if event['method'] == 'session/load']
                        self.assertCountEqual(loaded, expected)
                    continue
                if scenario == 'finish-cleanup':
                    self.assertEqual(methods.count('session/new'), 7)
                    continue
                if scenario.startswith('finish-'):
                    self.assertEqual(methods.count('session/new'), 1 if scenario == 'finish-last' else 2)
                    continue
                self.assertEqual(methods.count('session/new'), (7 if scenario == 'tab-refresh-cleanup' else 2 if scenario.startswith('close-plan-tabs') or scenario in ('tab-navigation', 'tab-plan-view', 'panel-layout') else 4 if scenario == 'tabs' else int(scenario in ('clear-delegate-success', 'clear-delegate-failure', 'new', 'reset', 'reset-failure', 'worker-logs', 'live-input', 'tab-usage', 'tab-bob-usage'))))
                self.assertEqual(methods.count('session/load'), (2 if scenario == 'clear-delegate-success' else int(scenario not in ('new', 'list-failure'))))
                self.assertEqual(methods.count('authenticate'), (2 if choice == 'codex' else 1) * int(choice in ('bob', 'codex') and scenario in ('login', 'login-failure')))
                expected_prompts = (1 if scenario == 'recovery-failed' else 2) if scenario in ('recovery-failed', 'cancel-recovery') else (2 if scenario == 'queue-acp-error' else 1) if scenario.startswith('queue-') else 3 if scenario in ('request-queue', 'request-rapid', 'live-input', 'multi-plan', 'multi-plan-dirty') else 2 if scenario == 'tabs' else int(scenario.startswith(('cancel-', 'auto-send', 'input-protection', 'message-boundaries')) or scenario in ('resume', 'reset', 'activity', 'prompt-error'))
                if scenario == 'execution-release':
                    expected_prompts = 2
                if scenario == 'approval':
                    expected_prompts = 11
                if scenario == 'next-message':
                    expected_prompts = 8
                if scenario == 'model-resume':
                    expected_prompts = 1
                if scenario in ('selection-timer-ready', 'clear-delegate-normal'):
                    expected_prompts = 1
                if scenario == 'clear-delegate-normal' and self.env.get('TASK_NORMAL_CANCEL') == '1':
                    expected_prompts = 0
                if scenario == 'clear-delegate-success':
                    expected_prompts = 2
                    prompts = [event['params'] for event in events if event['method'] == 'session/prompt']
                    self.assertEqual([prompt['sessionId'] for prompt in prompts], ['fresh', 'previous'])
                    self.assertNotIn('Old origin report after clear', json.dumps(prompts[0]))
                    self.assertIn('Old origin report after clear', json.dumps(prompts[1]))
                    self.assertEqual([event['params']['sessionId'] for event in events if event['method'] == 'session/load'], ['previous', 'fresh'])
                self.assertEqual(methods.count('session/prompt'), expected_prompts)
                self.assertEqual(methods.count('session/cancel'), int(scenario.startswith('cancel-')))
                for event in events:
                    if event['method'] in ('session/new', 'session/load', 'session/list'):
                        self.assertEqual(event['params']['cwd'], str(self.workspace))


if __name__ == '__main__':
    unittest.main()
