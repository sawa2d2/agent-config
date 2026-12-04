#!/usr/bin/env python3
"""Public cockpit CLI tests. Isolated HOME, fake tmux/agents, real Git and Neovim."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'bin/agent-task'
TOKEN = 'a' * 32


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
        self.workspace = self.base / 'cockpit'
        self.workspace.mkdir()
        self.env = dict(os.environ, HOME=str(self.base), PATH=str(self.base) + os.pathsep + os.environ['PATH'],
                        TMUX='fake', TMUX_PANE='%1', TASK_ROOT=str(ROOT), TASK_BASE=str(self.base),
                        TASK_LOG=str(self.base / 'sent'), AGENT_CONFIG_DELEGATE_WORKSPACE=str(self.workspace))
        self.pair = dict(pane='%2', origin='%1', token=TOKEN, agent='codex', pid=101)
        self.env['AGENT_CONFIG_COCKPIT_PAIR'] = json.dumps(self.pair)
        self.script('ps', 'print("101 100 codex codex" if not os.environ.get("EXITED") else "100 1 bash bash")')
        self.script('tmux', """
a = sys.argv[1:]
with open(os.environ['TASK_BASE'] + '/tmux.log', 'a') as stream:
    stream.write(json.dumps(a) + '\\n')
if a[0] == 'display-message':
    values = {'#{pane_dead}': '0', '#{pane_pid}': '100', '#{window_id}': '@4',
              '#{session_id}': '$42',
              '#{pane_id} #{window_id} #{@agent_cockpit}': '%2 @4 ' + 'a' * 32}
    print('missing' if os.environ.get('MISSING_PANE') else values[a[-1]])
elif a[0] == 'split-window': print('%2')
elif a[0] == 'load-buffer':
    text = sys.stdin.read()
    with open(os.environ['TASK_LOG'], 'w') as stream: json.dump(text, stream)
elif a[0] == 'paste-buffer' and os.environ.get('FAIL_PASTE'): sys.exit(9)
""")

    def script(self, name, body):
        p = self.base / name
        p.write_text('#!/usr/bin/env python3\nimport json, os, sys\n' + body + '\n')
        p.chmod(0o755)

    def request(self, config=None, prompt='日本語 $(touch NEVER) `literal` "quoted"'):
        lines = ['# Target', '```agent-target', *(config if config is not None else [f'path: {self.repo}', 'branch: feat/task']), '```', prompt]
        return dict(lines=lines, start=[len(lines)-1, 0], end=[len(lines)-1, len(prompt.encode())],
                    kind='line', pair=self.pair)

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
        r['lines'] += ['```agent-target', 'session: $42', '```', 'session-only task']
        r.update(start=[16, 0], end=[16, 17])
        self.assertEqual(self.good(r)['session'], '$42')
        self.assertEqual(self.good(r)['path'], str(self.workspace))

    def test_config_validation(self):
        for config in (['repo: /tmp'], ['mode: directory'], ['cwd: /tmp'], ['path: relative'],
                       ['path: /tmp/$HOME'], ['unknown: nope'], ['path: /tmp', 'path: /tmp'],
                       ['session: name'], ['session: $41']):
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
                 pair=self.pair, working_directory=str(self.repo))
        self.assertEqual(self.good(r)['path'], str(self.workspace))
        del self.env['AGENT_CONFIG_DELEGATE_WORKSPACE']
        (self.base / 'cockpit-workspace').mkdir()
        self.assertEqual(self.good(r)['path'], str(self.base / 'cockpit-workspace'))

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

    def test_literal_send_and_transport_failure(self):
        r = self.request()
        task = self.good(r)
        code, result = self.call(r, 'send', reviewed=task, confirmed=True)
        self.assertEqual(code, 0, result)
        text = json.loads((self.base / 'sent').read_text())
        self.assertTrue(text.endswith(task['prompt']))
        self.assertNotIn('# Target', text)
        events = [json.loads(s) for s in (self.base/'tmux.log').read_text().splitlines()]
        self.assertIn(['send-keys', '-t', '%2', 'Enter'], events)
        self.assertFalse((self.repo / 'NEVER').exists())
        self.env['FAIL_PASTE'] = '1'
        (self.base/'tmux.log').unlink()
        code, result = self.call(r, 'send', reviewed=task, confirmed=True)
        self.assertNotEqual(code, 0)
        self.assertIn('uncertain', result['error'])
        events = [json.loads(s) for s in (self.base/'tmux.log').read_text().splitlines()]
        self.assertFalse(any(e[0] == 'send-keys' for e in events))
        self.assertEqual(sum(e[0] == 'paste-buffer' for e in events), 1)
        self.assertTrue(any(e[0] == 'delete-buffer' for e in events))

    def test_pairing_rejects_missing_replaced_or_other_editor(self):
        r = self.request()
        task = self.good(r)
        for var in ('MISSING_PANE', 'EXITED'):
            self.env[var] = '1'
            self.assertNotEqual(self.call(r, 'send', reviewed=task, confirmed=True)[0], 0)
            self.assertFalse((self.base/'sent').exists())
            del self.env[var]
        self.env['TMUX_PANE'] = '%3'
        self.bad(r, 'different editor')
        del r['pair']
        self.bad(r, 'plan edit')

    def test_edit_pairs_right_pane_and_preserves_cloud_note(self):
        cloud = self.base / 'cloud note.md'
        cloud.write_text('# My unchanged plan\n')
        (self.workspace / 'plan.md').symlink_to(cloud)
        self.script('nvim', """
with open(os.environ['TASK_BASE'] + '/editor', 'w') as stream:
    json.dump([sys.argv[1:], os.getcwd(), json.loads(os.environ['AGENT_CONFIG_COCKPIT_PAIR'])], stream)
""")
        result = subprocess.run([str(CLI), 'edit'], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        args, cwd, pair = json.loads((self.base/'editor').read_text())
        self.assertEqual(args[-1], str(self.workspace/'plan.md'))
        self.assertEqual(cwd, str(self.workspace))
        self.assertEqual(pair['pane'], '%2')
        self.assertEqual(cloud.read_text(), '# My unchanged plan\n')
        events = [json.loads(s) for s in (self.base/'tmux.log').read_text().splitlines()]
        split = next(e for e in events if e[0] == 'split-window')
        self.assertEqual(split[1:6], ['-h', '-d', '-t', '%1', '-c'])
        self.assertIn('_agent', split)
        cloud.unlink()
        result = subprocess.run([str(CLI), 'edit'], env=self.env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Broken plan.md symlink', result.stdout)

    def test_edit_agent_settings_and_uncertain_startup(self):
        for agent, model in (('other', ''), ('bob', 'unsupported')):
            env = dict(self.env, AGENT_CONFIG_DELEGATE_AGENT=agent,
                       AGENT_CONFIG_DELEGATE_MODEL=model)
            result = subprocess.run([str(CLI), 'edit'], env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((self.base/'tmux.log').exists())
        env = dict(self.env, MISSING_PANE='1', AGENT_CONFIG_DELEGATE_AGENT='codex',
                   AGENT_CONFIG_DELEGATE_MODEL='')
        result = subprocess.run([str(CLI), 'edit'], env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('startup unconfirmed', result.stdout)
        self.assertIn('retained pane %2', result.stdout)
        events = [json.loads(line) for line in (self.base/'tmux.log').read_text().splitlines()]
        splits = [e for e in events if e[0] == 'split-window']
        self.assertEqual(len(splits), 1)
        self.assertEqual(splits[0][-3:], ['_agent', 'codex', 'gpt-6.1-sol'])

    def test_headless_nvim(self):
        (self.base / 'agent-task').symlink_to(CLI)
        env = dict(self.env, TASK_REPO=str(self.repo))
        result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l',
                                 str(ROOT/'tests/agent_task_nvim.lua')], env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
