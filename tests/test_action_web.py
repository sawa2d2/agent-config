"""JSON bridge regression and real isolated cockpit/ACP delivery checks."""
from contextlib import ExitStack
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import action_transport
import action_web
PLUGIN = Path(os.environ.get('CODECOMPANION_RUNTIME', str(Path.home() / '.local/share/agent-config/nix/codecompanion-nvim')))


class Contract(unittest.TestCase):
    @unittest.skipUnless(shutil.which('nvim'), 'Neovim required to test name publication')
    def test_planner_name_publication_preserves_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary)/'publish.lua'
            script.write_text('''
vim.opt.runtimepath:prepend(vim.env.TASK_ROOT .. '/deploy/nvim')
local origin = require('agent_config_worker_notifications').origin
local target = { adapter = { name = 'codex' }, _cockpit = { number = 2 },
  acp_connection = { session_id = 'exact-session', _agent_config_workspace = vim.env.XDG_STATE_HOME } }
local path = origin(target)
local identity = table.concat(vim.fn.readfile(path), '\\n')
local function name()
  return vim.json.decode(table.concat(vim.fn.readfile(path .. '.display'), '\\n')).name
end
assert(name() == 'codex / exact-session')
target.title = 'Chat title'
assert(origin(target) == path and name() == 'Chat title')
target._cockpit.label = 'Section planner'
assert(origin(target) == path and name() == 'Section planner')
assert(table.concat(vim.fn.readfile(path), '\\n') == identity, 'Display changed identity')
assert(vim.fn.getfperm(path .. '.display') == 'rw-------')
vim.cmd('qa!')
''')
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l', str(script)],
                env=dict(os.environ, TASK_ROOT=str(ROOT), XDG_STATE_HOME=temporary),
                capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def test_fingerprint_covers_all_revalidation_fields(self):
        item = {key: 'old' for key in action_transport.REVALIDATION_FIELDS}
        for key in action_transport.REVALIDATION_FIELDS:
            self.assertNotEqual(action_web.revision(item), action_web.revision(dict(item, **{key: 'new'})), key)
        self.assertEqual(action_web.revision(item), action_web.revision(dict(item, window='99')))

    def test_unique_id_and_no_client_authority(self):
        args = SimpleNamespace(workspace='/configured', origins='/origins')
        item = dict(id='id', origin='/one', category='decision', candidates=['literal'])
        request = dict(op='submit', id='id', revision=action_web.revision(item), choice='candidate', answer='literal')
        with patch.object(action_transport, 'listing', return_value=[item, dict(item, origin='/two')]):
            with self.assertRaisesRegex(action_web.Error, 'ambiguous'):
                action_web.command(args, request)
        with patch.object(action_transport, 'listing', return_value=[item]):
            for op in ('submit', 'cleanup'):
                for key in ('origin', 'workspace', 'command', 'reply', 'runtime'):
                    with self.assertRaisesRegex(action_web.Error, 'Unexpected'):
                        action_web.command(args, dict(request, op=op, **{key: '/injected'}))
            with self.assertRaisesRegex(action_web.Error, 'not valid'):
                action_web.command(args, dict(request, answer='unregistered'))


@unittest.skipUnless(PLUGIN.is_dir() and shutil.which('tmux') and shutil.which('nvim'), 'real cockpit dependencies required')
class Cockpit(unittest.TestCase):
    http = False
    def test_json_delivery_and_boundaries(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as cleanup:
            base = Path(temporary)
            workspace = base / 'cockpit-workspace'
            workspace.mkdir()
            development = base/'development'
            subprocess.run(['git', 'init', '-q', '-b', 'main', str(development)], check=True)
            subprocess.run(['git', '-C', str(development), '-c', 'user.name=Test', '-c',
                            'user.email=test@example.com', 'commit', '-qm', 'base', '--allow-empty'], check=True)
            subprocess.run(['git', '-C', str(development), 'checkout', '-qb', 'feat/web-test'], check=True)
            subprocess.run(['git', '-C', str(development), 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main'], check=True)
            hook = base/'.local/share/agent-config/hooks/agent-approval-marker'
            hook.parent.mkdir(parents=True)
            hook.symlink_to(ROOT/'scripts/agent-approval-marker')
            binary = base / 'bin'
            binary.mkdir()
            acp = binary / 'codex-acp'
            acp.write_text('#!/usr/bin/env python3\n' + (ROOT / 'tests/agent_task_acp.py').read_text())
            acp.chmod(0o755)
            state = base / 'state'
            origins = state / 'nvim/agent-config/cockpit/origins'
            env = dict(os.environ, HOME=temporary, XDG_STATE_HOME=str(state), XDG_DATA_HOME=str(base/'data'),
                       XDG_CONFIG_HOME=str(base/'config'), XDG_CACHE_HOME=str(base/'cache'),
                       TASK_ROOT=str(ROOT), TASK_BASE=temporary, TASK_REPO=temporary, TASK_LOG=str(base/'sent'),
                       AGENT_CONFIG_DELEGATE_WORKSPACE=str(workspace), AGENT_CONFIG_ACP_PLANNER_MODEL='codex',
                       AGENT_CONFIG_OCP_ORIGINS=str(origins), ACP_SCENARIO='actions',
                       AGENT_CONFIG_COCKPIT_LOCK=str(state/'agent-config/cockpit/web.lock'),
                       CODECOMPANION_RUNTIME=str(PLUGIN), PLENARY_RUNTIME=str(PLUGIN.parent/'plenary-nvim'),
                       AGENT_APPROVAL_DIR=str(base/'approvals'),
                       PATH=str(binary)+os.pathsep+str(ROOT/'bin')+os.pathsep+os.environ['PATH'])
            for key in ('TMUX', 'TMUX_PANE', 'NVIM_APPNAME', 'AGENT_CONFIG_NO_LLM', 'AGENT_CONFIG_OCP_ORIGIN'):
                env.pop(key, None)
            socket = str(base / 'tmux')
            def tmux(*args):
                return subprocess.check_output(['tmux', '-S', socket, *args], text=True).strip()
            tmux('-f', '/dev/null', 'new-session', '-d', '-c', str(workspace), '-s', 'web', '-x', '160', '-y', '50')
            cleanup.callback(subprocess.run, ['tmux', '-S', socket, 'kill-server'], capture_output=True)
            pane = tmux('display-message', '-p', '#{pane_id}')
            server_pid = tmux('display-message', '-p', '#{pid}')
            editor_socket = str(base / 'nvim')
            command = shlex.join(['env', *[key+'='+value for key, value in env.items()], 'nvim', '--headless', '-u', 'NONE',
                                 '-i', 'NONE', '--listen', editor_socket, '-c', 'luafile '+str(ROOT/'tests/action_web_nvim.lua')])
            launcher = base/'launch'
            launcher.write_text('#!/bin/sh\nexec '+command+'\n')
            launcher.chmod(0o700)
            tmux('send-keys', '-t', pane, str(launcher), 'Enter')
            def wait(predicate):
                deadline = time.monotonic()+12
                while time.monotonic() < deadline:
                    if predicate(): return
                    time.sleep(.05)
                self.fail('Timed out: '+tmux('capture-pane', '-p', '-t', pane))
            wait(lambda: (base/'ready').exists())
            ready = json.loads((base/'ready').read_text())
            owner_dir = state/'agent-config/cockpit'
            owner_dir.mkdir(parents=True, exist_ok=True)
            owner = cleanup.enter_context((owner_dir/'web.lock').open('w+'))
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            ownership = dict(server=editor_socket, pane=pane, tmux=socket+','+server_pid+',0')
            json.dump(ownership, owner); owner.flush()
            def cli(operation, request):
                result = subprocess.run([str(ROOT/'bin/agent-task'), operation,
                    *(['--workspace', str(workspace)] if operation == 'action-web' else [])],
                    input=json.dumps(request), capture_output=True, text=True, env=env, timeout=15)
                value = json.loads(result.stdout)
                self.assertEqual(result.returncode, 1 if 'error' in value else 0, result.stderr+result.stdout)
                return value
            def action(**request):
                result = cli('action', dict(origin=ready['origin'], **request))
                self.assertNotIn('error', result)
                return result
            if self.http:
                host = subprocess.Popen([str(ROOT/'bin/agent-task'), 'plan-web',
                    '--workspace', str(workspace), '--host', '127.0.0.1', '--port', '0'],
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                def stop_host():
                    host.terminate(); host.wait(timeout=5)
                    host.stdout.close(); host.stderr.close()
                cleanup.callback(stop_host)
                url = host.stdout.readline().strip().removeprefix('Plan Web: ')
                token = host.stdout.readline().strip().removeprefix('Owner token: ')
                port = int(url.rsplit(':', 1)[1])
            def web(**request):
                if not self.http:
                    return cli('action-web', request)
                connection = http.client.HTTPConnection('127.0.0.1', port, timeout=25)
                connection.request('POST', '/api', json.dumps(request),
                    {'Origin': url, 'Content-Type': 'application/json', 'Authorization': 'Bearer '+token})
                response = connection.getresponse()
                result = json.loads(response.read())
                self.assertEqual(response.status, {'stale':409, 'pending':409, 'invalid':400,
                    'unavailable':503}.get(result.get('code'), 200))
                connection.close()
                return result
            def listed(item): return next(row for row in web(op='list')['items'] if row['id'] == item['id'])
            def submit(row, choice, answer=''):
                return web(op='submit', id=row['id'], revision=row['revision'], choice=choice, answer=answer)
            def prompts():
                return [e['params'] for e in map(json.loads, (base/'acp.log').read_text().splitlines()) if e['method']=='session/prompt']
            def rpc(expression):
                return subprocess.check_output(['nvim', '--server', editor_socket, '--remote-expr', expression], text=True).strip()
            if hasattr(self, 'exercise_prompts'):
                self.exercise_prompts(base, env, tmux, wait, rpc, web, submit)
                return
            decision = action(op='set', category='decision', title='Choose', request='Pick literal', candidates=['CSV', 'JSON'])
            row = listed(decision)
            if self.http:
                self.assertEqual(web(op='cleanup', id=row['id'], revision=row['revision'], choice='done')['code'], 'invalid')
                self.assertEqual(listed(decision), row, 'HTTP cleanup must not mutate the action')
            self.assertEqual(row['owner'], 'Mobile owner')
            self.assertNotIn(temporary, json.dumps(row))
            self.assertEqual(submit(row, 'candidate', 'not registered')['code'], 'invalid')
            action(op='set', id=decision['id'], category='decision', title='Changed', request='Pick literal', candidates=['CSV', 'JSON'])
            self.assertEqual(submit(row, 'candidate', 'CSV')['code'], 'stale')
            self.assertEqual(prompts(), [])
            row = listed(decision)
            self.assertEqual(submit(row, 'candidate', 'CSV'), dict(ok=True))
            wait(lambda: len(prompts()) == 1)
            self.assertEqual(prompts()[0]['sessionId'], ready['session'])
            self.assertNotEqual(ready['session'], ready['other'])
            self.assertIn('CSV', json.dumps(prompts()[0]))
            self.assertEqual(submit(row, 'candidate', 'CSV')['code'], 'stale')
            self.assertEqual(len(prompts()), 1)
            verify = action(op='set', category='verification', title='Check', request='Report result')
            self.assertEqual(submit(listed(verify), 'verify-defer'), dict(ok=True))
            deferred = listed(verify)
            self.assertEqual(deferred['response'], 'I will do it now')
            self.assertEqual(submit(deferred, 'verify-failed', 'Missing export'), dict(ok=True))
            wait(lambda: len(prompts()) == 3)
            self.assertIn('It failed: Missing export', prompts()[2]['prompt'][0]['text'])
            details = dict(op='set', category='manual', title='Manual', request='Close the editor',
                           human_reason='Only you control this desktop', expected='Editor closed')
            task_id = 'a' * 32
            task = state/'agent-config/plan-tasks'/(task_id + '.json')
            task.parent.mkdir(parents=True, exist_ok=True)
            task.write_text(json.dumps(dict(id=task_id, completed=False)))
            expiring = listed(action(**details, expire_on_archive=task_id))
            manual = action(**details)
            task.write_text(json.dumps(dict(id=task_id, completed=True)))
            self.assertNotIn(expiring['id'], {row['id'] for row in web(op='list')['items']})
            self.assertEqual(submit(expiring, 'manual-done')['code'], 'stale')
            self.assertEqual(len(prompts()), 3)
            self.assertEqual(submit(listed(manual), 'manual-unneeded', 'Already handled'), dict(ok=True))
            self.assertFalse(any(i['id'] == manual['id'] for i in action(op='list')))
            permit = action(op='set', category='permission', title='Permit', request='Registered only')
            self.assertNotIn('reply', listed(permit))
            self.assertEqual(submit(listed(permit), 'registered')['code'], 'unavailable')
            permit = action(op='set', id=permit['id'], category='permission', title='Permit', request='Registered only',
                            reply=dict(target=ready['origin'], task='fixture', content='Implement fixture only.'))
            self.assertEqual(listed(permit)['reply'], dict(content='Implement fixture only.'))
            self.assertEqual(submit(listed(permit), 'registered', 'Injected')['code'], 'invalid')
            self.assertEqual(submit(listed(permit), 'registered'), dict(ok=True))
            wait(lambda: len(prompts()) == 5)
            wait(lambda: rpc('luaeval("action_web_targets[1].current_request == nil and #action_web_targets[1]._cockpit.queue == 0")') == 'true')
            drafts = json.loads(rpc('luaeval("vim.json.encode(vim.tbl_map(function(t) return vim.api.nvim_buf_get_lines(t.bufnr, t.header_line, -1, false) end, action_web_targets))")'))
            self.assertEqual(drafts, [['Owner unsent draft'], ['Other unsent draft']])
            self.assertFalse(list((base/'approvals').glob('*')))
            merge = action(op='set', category='merge', title='Merge', request='Exact development only',
                           reply=dict(target=ready['origin'], worktree=str(development), content='A "'+str(development)+'"'))
            self.assertEqual(submit(listed(merge), 'registered'), dict(ok=True))
            wait(lambda: len(prompts()) == 6)
            self.assertTrue((base/'approvals'/hashlib.sha256(str(development).encode()).hexdigest()).exists())
            self.assertTrue(any(i['id']==merge['id'] and i['delivery']=='sent' for i in action(op='list')))
            pending = action(op='set', category='decision', title='Pending', request='Wait')
            expected = {key: pending.get(key) for key in ('category','request','candidates','reply')}
            action(op='claim', id=pending['id'], response='Uncertain', response_revision=0, expected=expected)
            self.assertEqual(submit(listed(pending), 'other', 'Retry')['code'], 'pending')
            # The recorded pane/server must identify the responding editor exactly.
            available = action(op='set', category='decision', title='Available', request='Wait')
            row = listed(available)
            owner.seek(0); owner.truncate()
            json.dump(dict(ownership, pane='%9999'), owner); owner.flush()
            self.assertEqual(submit(row, 'other', 'answer')['code'], 'unavailable')
            owner.seek(0); owner.truncate()
            json.dump(ownership, owner); owner.flush()
            duplicate = cleanup.enter_context((owner_dir/'duplicate.lock').open('w+'))
            fcntl.flock(duplicate, fcntl.LOCK_EX | fcntl.LOCK_NB)
            json.dump(dict(ownership, server=str(base/'missing-socket')), duplicate); duplicate.flush()
            self.assertEqual(listed(available)['owner'], 'Mobile owner')
            duplicate.seek(0); duplicate.truncate()
            json.dump(ownership, duplicate); duplicate.flush()
            row = listed(available)
            self.assertEqual(row['owner'], 'Mobile owner', 'Saved name survives ambiguous live owners')
            self.assertEqual(submit(row, 'other', 'answer')['code'], 'unavailable')
            fcntl.flock(duplicate, fcntl.LOCK_UN)
            fcntl.flock(owner, fcntl.LOCK_UN)
            self.assertEqual(submit(row, 'other', 'answer')['code'], 'unavailable')
            self.assertEqual(len(prompts()), 6)


class HttpCockpit(Cockpit):
    http = True


if __name__ == '__main__':
    unittest.main()
