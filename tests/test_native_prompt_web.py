"""Exercise the unmodified dotfiles picker in a private tmux and cockpit."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import unittest

import test_action_web as fixture

CLIENT = Path(os.environ.get('TMUX_ACTIONS_CLIENT') or shutil.which('tmux-actions') or '/nonexistent')


@unittest.skipUnless(CLIENT.is_file() and shutil.which('fzf'), 'dotfiles tmux-actions and fzf required')
class Prompts(fixture.Cockpit):
    def exercise_prompts(self, base, env, tmux, wait, rpc, web, submit):
        def lua(expression):
            return rpc('luaeval(' + json.dumps(expression) + ')')

        def status():
            return subprocess.check_output([fixture.ROOT/'bin/agent-task', 'actions-status'],
                                           env=dict(env, AGENT_CONFIG_ACTIONS_WORKSPACES=str(base/'cockpit-workspace')),
                                           text=True).strip()

        def rows():
            return web(op='list')['items']

        binary = base/'.local/bin'
        binary.mkdir(parents=True)
        (binary/'agent-task').symlink_to(fixture.ROOT/'bin/agent-task')
        for key, color in [('white', '#ffffff'), ('fg', '#eeeeee'), ('accent', '#334455')]:
            tmux('set', '-g', '@color_'+key, color)

        lua("require('agent_config_delegate').enqueue(action_web_targets[1], 'Exercise fixture permission', action_web_targets[1].acp_connection.session_id)")
        wait(lambda: lua("#require('agent_config_prompt_choices').items()") == '1')
        lua("require('codecompanion.interactions.chat.helpers.question_prompt').ask(action_web_targets[2], "
            "{index=1,total=1,question={question='Which format?',options={{label='CSV'},{label='JSON'}}},"
            "callback=function(a) _G.format_answers=(_G.format_answers or '')..a end})")
        self.assertEqual(lua("#require('agent_config_prompt_choices').items()"), '2')

        def client():
            command = shlex.join(['env', 'HOME='+str(base), 'XDG_STATE_HOME='+env['XDG_STATE_HOME'],
                                  'AGENT_CONFIG_OCP_ORIGINS='+env['AGENT_CONFIG_OCP_ORIGINS'],
                                  'TERM=xterm-256color', 'python3', str(CLIENT)])
            return tmux('new-window', '-dP', '-F', '#{pane_id}', command)

        def screen(pane):
            return tmux('capture-pane', '-p', '-t', pane)

        pane = client()
        wait(lambda: any(text in screen(pane) for text in ('No current Action Required', 'Wire permission')))
        initial = rows()
        self.assertEqual((len(initial), status(), 'Wire permission' in screen(pane)), (2, '● 2', True))
        permission, question = sorted(initial, key=lambda row: 'Wire permission' not in row['title'])
        self.assertFalse(permission['accepts_custom'])
        self.assertEqual(submit(permission, 'other', 'Accept')['code'], 'invalid')
        self.assertEqual(permission['owner'], 'Mobile owner')
        self.assertEqual(question['owner'], 'Other conversation')
        for row, choice in [(permission, 'Reject'), (question, 'JSON')]:
            # Select the matching row, then the actual native response in fzf.
            listing = rows()
            for _ in range(next(i for i, entry in enumerate(listing) if entry['id'] == row['id'])):
                tmux('send-keys', '-t', pane, 'Down')
            tmux('send-keys', '-t', pane, 'Enter')
            wait(lambda: 'Choose response' in screen(pane) and choice in screen(pane))
            for _ in range(row['candidates'].index(choice)):
                tmux('send-keys', '-t', pane, 'Down')
            tmux('send-keys', '-t', pane, 'Enter')
            wait(lambda: all(entry['id'] != row['id'] for entry in rows()))
            self.assertEqual(submit(row, 'candidate', choice)['code'], 'stale')
            if row == permission:
                wait(lambda: (base/'wire-permission').is_file())
                self.assertEqual(json.loads((base/'wire-permission').read_text())['result']['outcome']['optionId'], 'deny-31')
                self.assertEqual(status(), '● 1')
                pane = client()
                wait(lambda: 'Which format?' in screen(pane))
        self.assertEqual(lua('format_answers'), 'JSON')
        self.assertEqual(status(), '')
        self.assertEqual(lua("#require('agent_config_prompt_choices').items()"), '0')

        def ask(text, options):
            lua("require('codecompanion.interactions.chat.helpers.question_prompt').ask(action_web_targets[2], "
                "{index=1,total=1,question={question=" + json.dumps(text) + "," + options + "},"
                "callback=function(a) _G.format_answers=(_G.format_answers or '')..(a or 'Skipped') end})")

        ask('Formats', "multiSelect=true,options={{label='A'},{label='B'}}")
        first, = rows()
        self.assertEqual(first['request'], "Include 'A'?")
        self.assertEqual(submit(first, 'candidate', 'Yes'), dict(ok=True))
        self.assertEqual(submit(first, 'candidate', 'Yes')['code'], 'stale')
        second, = rows()
        self.assertEqual(second['request'], "Include 'B'?")
        self.assertEqual(submit(second, 'candidate', 'No'), dict(ok=True))
        self.assertEqual(lua('format_answers'), 'JSONA')

        ask('Custom format?', "options={}")
        stale, = rows()
        lua("vim.api.nvim_buf_call(action_web_targets[2].bufnr, function() vim.fn.maparg('gs','n',false,true).callback() end)")
        ask('Custom format?', "options={}")
        self.assertEqual(submit(stale, 'other', 'Wrong')['code'], 'stale')
        replacement, = rows()
        self.assertTrue(replacement['accepts_custom'])
        self.assertEqual(submit(replacement, 'other', 'Parquet'), dict(ok=True))
        self.assertEqual(lua('format_answers'), 'JSONASkippedParquet')
        self.assertEqual(status(), '')
        self.assertFalse(list((base/'approvals').glob('*')))


if __name__ == '__main__':
    unittest.main()
