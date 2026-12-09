"""Authenticated HTTP boundary and async subprocess failure regressions."""
import asyncio
from contextlib import redirect_stdout
import io
import http.client
import json
import os
import pty
import shutil
import subprocess
import time
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'lib'))
from plan_web_server import Server, main


class Http(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.server = Server('127.0.0.1', 0, '127.0.0.1', self.directory.name)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.headers = {'Host': self.server.authority, 'Origin': self.server.origin,
                        'Authorization': 'Bearer '+self.server.token, 'Content-Type': 'application/json'}

    def request(self, data='{"op":"list"}', headers=None, method='POST', path='/api'):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        conn.request(method, path, data, self.headers if headers is None else headers)
        response = conn.getresponse()
        result = response.status, response.read()
        conn.close()
        return result

    def test_auth_host_origin_and_json(self):
        with patch.object(self.server, 'call', return_value={'items': []}) as call:
            self.assertEqual(self.request()[0], 200)
            call.reset_mock()
            for key, value in [('Host','evil.test'), ('Host',self.server.authority+'.evil'),
                               ('Origin','http://evil.test'), ('Origin','null'),
                               ('Authorization','Bearer wrong'), ('Content-Type','text/plain')]:
                self.assertIn(self.request(headers=dict(self.headers, **{key:value}))[0], (400,401,403))
            for key in ('Origin', 'Authorization'):
                headers = dict(self.headers); del headers[key]
                self.assertIn(self.request(headers=headers)[0], (401,403))
            for body in ('[]', 'null', '{', '{"op":"list","workspace":"/other"}',
                         '{"op":"submit","id":{},"revision":"r","choice":"other"}'):
                self.assertEqual(self.request(body)[0], 400)
            self.assertEqual(self.request('x'*65537)[0], 400)
            self.assertEqual(self.request(method='GET', path='/api')[0], 404)
            self.assertEqual(self.request(method='GET', path='/../bin/agent-task')[0], 404)
            self.assertEqual(self.request(method='OPTIONS')[0], 501)
            call.assert_not_called()

    @unittest.skipUnless(shutil.which('nvim'), 'Neovim required for owning-editor RPC')
    def test_task_retry_uses_saved_marker_and_preserves_dirty_editor(self):
        base = Path(self.directory.name)
        note = base / 'plan.md'
        note.write_text('## First\n## Second\n')
        socket = str(base/'editor.sock')
        root = Path(__file__).resolve().parents[1]
        editor = subprocess.Popen(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '--listen', socket,
                                   '--cmd', 'lua vim.opt.rtp:prepend(vim.env.RUNTIME)', str(note)],
                                  env=dict(os.environ, RUNTIME=str(root/'deploy/nvim'), XDG_STATE_HOME=str(base/'state'),
                                           AGENT_CONFIG_NO_LLM='1'), stderr=subprocess.DEVNULL)
        self.addCleanup(editor.wait, 5)
        self.addCleanup(editor.terminate)
        deadline = time.monotonic() + 5
        while not Path(socket).exists() and time.monotonic() < deadline:
            time.sleep(.02)
        def editor_call(expr):
            return subprocess.check_output(['nvim', '--server', socket, '--remote-expr', expr], text=True)
        def post(**body):
            status, result = self.request(json.dumps(body))
            return status, json.loads(result)
        self.assertEqual(post(op='sections')[0], 400)
        self.server.editor = socket
        # plan --web runs in a terminal. A graphical RPC client emits terminal
        # controls on stdout instead of the JSON consumed by the HTTP handler.
        master, terminal = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, terminal)
        run = subprocess.run
        with patch('agent_cockpit.subprocess.run', side_effect=lambda *args, **kw: run(*args, stdin=terminal, **kw)):
            status, response = post(op='sections')
        self.assertEqual(status, 200, response)
        second = response['sections'][1]
        data = dict(op='task', id='ab'*16, section=second['key'], text='First line\n日本語')
        self.assertEqual(self.request(json.dumps(data), headers=dict(self.headers, Authorization='Bearer wrong'))[0], 401)
        self.assertEqual(post(**dict(data, workspace='/other'))[0], 400)
        editor_call("append(0, 'Unsaved draft')")
        self.assertIn('draft', post(**data)[1]['error'])
        self.assertEqual(note.read_text(), '## First\n## Second\n')
        editor_call("execute('write')")
        for attempt in range(2):
            status, response = post(**data)
            self.assertEqual(status, 503)
            self.assertIn('Saved task', response['error'])
            self.assertIn('model-enabled cockpit', response['error'])
            self.assertEqual(note.read_text(), 'Unsaved draft\n## First\n## Second\n- First line <!-- agent-task:' +
                             response['id'] + ' -->\n    日本語\n')
        # A completed Planner turn can still leave a concrete delegation blocker.
        identity = response['id']
        state = base/'state'
        receipt = next((state/'nvim/agent-config/web-requests').iterdir())
        receipt.write_text(receipt.read_text().replace('saved\n', 'delivered\n'))
        records = state/'agent-config/plan-tasks'
        records.mkdir(parents=True)
        (records/(identity + '.json')).write_text(json.dumps(dict(
            id=identity, source=str(note), progress={'summary': 'Branch already exists'})))
        with patch.dict(os.environ, XDG_STATE_HOME=str(state)):
            self.assertEqual(post(**data), (200, dict(id=identity, status='Branch already exists')))

    def test_duplicate_headers(self):
        with patch.object(self.server, 'call') as call:
            for duplicate in ('Host', 'Origin', 'Authorization', 'Content-Type', 'Content-Length'):
                connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
                connection.putrequest('POST', '/api', skip_host=True)
                headers = dict(self.headers, **{'Content-Length':'13'})
                for key, value in headers.items():
                    connection.putheader(key, value)
                connection.putheader(duplicate, headers[duplicate])
                connection.endheaders(b'{"op":"list"}')
                response = connection.getresponse()
                self.assertIn(response.status, (400,401,403)); response.read(); connection.close()
            call.assert_not_called()

    def test_duplicate_in_flight_and_failure(self):
        entered, release = threading.Event(), threading.Event()
        def blocked(data):
            entered.set(); release.wait(3); return {'ok': True}
        data = json.dumps(dict(op='submit', id='id', revision='r', choice='other', answer='text'))
        with patch.object(self.server, 'call', side_effect=blocked):
            result = []
            thread = threading.Thread(target=lambda: result.append(self.request(data)))
            thread.start(); self.assertTrue(entered.wait(2))
            self.assertEqual(json.loads(self.request(data)[1])['code'], 'pending')
            release.set(); thread.join(3); self.assertEqual(result[0][0], 200)
        with patch.object(self.server, 'call', side_effect=ValueError('private path')):
            status, body = self.request()
            self.assertEqual(status, 503); self.assertNotIn(b'private path', body)

    def test_async_cli_validation_and_timeout(self):
        async def run(output, code=0, request=None):
            process = AsyncMock()
            process.returncode = code
            process.communicate.return_value = (output, None)
            with patch('plan_web_server.asyncio.create_subprocess_exec', return_value=process) as spawn:
                result = await self.server.invoke(request or {'op':'list'})
                self.assertEqual(spawn.call_args.args[1:], ('action-web', '--workspace', self.directory.name))
                self.assertNotIn('shell', spawn.call_args.kwargs)
                return result
        for output, code in [(b'[]',0), (b'null',0), (b'not json',0), (b'{}',0),
                             (b'{"items":[]}',1), (b'{"items":[null]}',0),
                             (b'{"error":"failed","code":"unknown"}',0), (b'{"code":[]}',0)]:
            with self.assertRaises(ValueError): asyncio.run(run(output, code))
        with self.assertRaises(ValueError):
            asyncio.run(run(b'{"ok":false}', request={'op':'submit'}))
        self.assertEqual(asyncio.run(run(b'{"items":[]}')), {'items':[]})
        self.assertEqual(asyncio.run(run(b'{"error":"changed","code":"stale"}',1))['code'], 'stale')
        process = AsyncMock(); process.returncode = None
        from unittest.mock import Mock
        process.kill = Mock()
        process.communicate.side_effect = asyncio.TimeoutError
        with patch('plan_web_server.asyncio.create_subprocess_exec', return_value=process):
            with self.assertRaises(asyncio.TimeoutError): asyncio.run(self.server.invoke({'op':'list'}))
        process.kill.assert_called_once(); process.wait.assert_awaited_once()

    def test_configured_token_and_empty_rejection(self):
        token = 'fixed-owner-token-for-http-regression'
        with patch.dict(os.environ, AGENT_CONFIG_PLAN_WEB_TOKEN=token):
            server = Server('127.0.0.1', 0, '127.0.0.1', self.directory.name)
        self.addCleanup(server.server_close)
        self.assertEqual(server.token, token)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start(); self.addCleanup(server.shutdown)
        with patch.object(server, 'call', return_value={'items': []}):
            for supplied, expected in ((token, 200), ('wrong-token', 401)):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                connection.request('POST', '/api', '{"op":"list"}',
                    {'Origin':server.origin, 'Authorization':'Bearer '+supplied, 'Content-Type':'application/json'})
                response = connection.getresponse()
                self.assertEqual(response.status, expected); response.read(); connection.close()
        for invalid in ('', 'has space', 'line\nbreak', '非ASCII'):
            with patch.dict(os.environ, AGENT_CONFIG_PLAN_WEB_TOKEN=invalid):
                with self.assertRaisesRegex(ValueError, 'AGENT_CONFIG_PLAN_WEB_TOKEN'):
                    Server('127.0.0.1', 0, '127.0.0.1', self.directory.name)

    def test_configured_token_is_not_printed(self):
        output = io.StringIO()
        with patch.dict(os.environ, AGENT_CONFIG_PLAN_WEB_TOKEN=self.server.token), \
                patch('plan_web_server.Server', return_value=self.server), \
                patch.object(self.server, 'serve_forever'), patch.object(self.server, 'server_close'), \
                redirect_stdout(output):
            self.assertEqual(main(['--workspace', self.directory.name, '--host', '127.0.0.1']), 0)
        self.assertNotIn(self.server.token, output.getvalue())
        self.assertIn('configured via AGENT_CONFIG_PLAN_WEB_TOKEN', output.getvalue())

    def test_unset_token_is_generated(self):
        with patch.dict(os.environ):
            os.environ.pop('AGENT_CONFIG_PLAN_WEB_TOKEN', None)
            first = Server('127.0.0.1', 0, '127.0.0.1', self.directory.name)
            self.addCleanup(first.server_close)
            second = Server('127.0.0.1', 0, '127.0.0.1', self.directory.name)
            self.addCleanup(second.server_close)
        self.assertGreaterEqual(len(first.token), 43)
        self.assertNotEqual(first.token, second.token)

    def test_workspace_and_host_validation(self):
        with self.assertRaises(ValueError): Server('127.0.0.1', 0, 'localhost', '.')
        with self.assertRaises(ValueError): Server('127.0.0.1', 0, 'evil/path', self.directory.name)
        os.chmod(self.directory.name, 0o777)
        with self.assertRaises(ValueError): Server('127.0.0.1', 0, 'localhost', self.directory.name)
        os.chmod(self.directory.name, 0o700)


if __name__ == '__main__': unittest.main()
