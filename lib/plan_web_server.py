"""Plan Web: standalone authenticated HTTP interface for the plan cockpit."""
import argparse
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading

ROOT = Path(__file__).resolve().parents[1]
STATUS = {'stale': 409, 'pending': 409, 'unavailable': 503, 'invalid': 400}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    editor = None

    def __init__(self, bind, port, host, workspace):
        ipaddress.IPv4Address(bind)
        path = Path(workspace)
        if not path.is_absolute() or not path.is_dir():
            raise ValueError('Workspace must be an existing absolute directory')
        path = path.resolve()
        if path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o022:
            raise ValueError('Workspace must be same-owner and not group/world writable')
        # An explicit advertised host prevents Host-header/DNS-rebinding fallbacks.
        if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?', host):
            raise ValueError('Host must be an explicit IPv4 address or DNS hostname')
        self.workspace = str(path)
        self.token = os.environ.get('AGENT_CONFIG_PLAN_WEB_TOKEN')
        if self.token is None:
            self.token = secrets.token_urlsafe(32)
        elif not re.fullmatch(r'[!-~]+', self.token):
            raise ValueError('AGENT_CONFIG_PLAN_WEB_TOKEN must be nonempty printable ASCII without spaces')
        self.busy = set()
        self.lock = threading.Lock()
        super().__init__((bind, port), Handler)
        self.authority = host + ':' + str(self.server_port)
        self.origin = 'http://' + self.authority

    async def invoke(self, request):
        process = await asyncio.create_subprocess_exec(
            str(ROOT/'bin/agent-task'), 'action-web', '--workspace', self.workspace,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
        try:
            output, _ = await asyncio.wait_for(process.communicate(json.dumps(request).encode()), 20)
        except BaseException:
            if process.returncode is None:
                process.kill()
            await process.wait()
            raise
        result = json.loads(output)
        if not isinstance(result, dict):
            raise ValueError('Invalid bridge response')
        if isinstance(result.get('code'), str) and result['code'] in STATUS and isinstance(result.get('error'), str):
            return dict(code=result['code'], error=result['error'])
        if process.returncode or 'error' in result or 'code' in result:
            raise ValueError('Bridge failed')
        if request['op'] == 'submit':
            if result != {'ok': True}:
                raise ValueError('Missing acknowledgement')
        else:
            if not isinstance(result.get('items'), list):
                raise ValueError('Missing items')
            clean = []
            for item in result['items']:
                if not isinstance(item, dict) or any(not isinstance(item.get(k), str)
                        for k in ('id', 'revision', 'category', 'title', 'request')):
                    raise ValueError('Invalid item')
                row = {k: item[k] for k in ('id', 'revision', 'owner', 'category', 'title', 'request',
                                          'delivery', 'response') if isinstance(item.get(k), str)}
                if isinstance(item.get('candidates'), list):
                    row['candidates'] = [v for v in item['candidates'] if isinstance(v, str)]
                if isinstance(item.get('reply'), dict) and isinstance(item['reply'].get('content'), str):
                    row['reply'] = {'content': item['reply']['content']}
                clean.append(row)
            result = dict(items=clean)
        return result

    def call(self, request):
        if request['op'] in ('sections', 'task'):
            from agent_cockpit import plan_rpc
            note = (Path(self.workspace) / 'plan.md').resolve()
            result = json.loads(plan_rpc(self.editor, 'web', dict(request, source=str(note))))
            if result.pop('processed', False):
                from plan_completion import record
                try:
                    task = json.loads(record(result['id'], create=False).read_text())
                except FileNotFoundError:
                    return result
                if task.get('id') != result['id'] or task.get('source') != str(note):
                    raise ValueError('Task identity changed')
                if task.get('binding'):
                    result['status'] = 'Task bound to ' + task['branch']
                if task.get('progress', {}).get('summary'):
                    result['status'] = task['progress']['summary']
            return result
        result = asyncio.run(self.invoke(request))
        if self.editor and request['op'] == 'list' and 'items' in result:
            result['task_requests'] = True
        return result


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(25)

    def log_message(self, *args):
        pass  # Do not log credentials, request bodies or registered content.

    def respond(self, status, body, content_type='application/json'):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def error(self, status, code, message):
        self.respond(status, dict(code=code, error=message))

    def boundary(self):
        if self.headers.get_all('Host') != [self.server.authority]:
            self.error(403, 'invalid', 'Host is not allowed')
            return False
        origins = self.headers.get_all('Origin')
        if origins is not None and origins != [self.server.origin]:
            self.error(403, 'invalid', 'Origin is not allowed')
            return False
        return True

    def do_GET(self):
        if not self.boundary():
            return
        assets = {'/': ('index.html', 'text/html; charset=utf-8'),
                  '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                  '/style.css': ('style.css', 'text/css; charset=utf-8')}
        if self.path not in assets:
            self.error(404, 'invalid', 'Not found')
            return
        name, kind = assets[self.path]
        self.respond(200, (ROOT/'lib/plan_web_static'/name).read_bytes(), kind)

    def do_POST(self):
        if not self.boundary():
            return
        if self.path != '/api':
            self.error(404, 'invalid', 'Not found')
            return
        if self.headers.get_all('Origin') != [self.server.origin]:
            self.error(403, 'invalid', 'Exact Origin is required')
            return
        authorization = self.headers.get_all('Authorization') or []
        if len(authorization) != 1 or not secrets.compare_digest(authorization[0].encode(), ('Bearer '+self.server.token).encode()):
            self.error(401, 'unavailable', 'Owner token required')
            return
        if (self.headers.get_all('Content-Type') != ['application/json'] or
                self.headers.get('Transfer-Encoding') is not None):
            self.error(400, 'invalid', 'Expected application/json without transfer encoding')
            return
        lengths = self.headers.get_all('Content-Length') or []
        if len(lengths) != 1 or not re.fullmatch(r'[0-9]{1,5}', lengths[0]) or not 0 < int(lengths[0]) <= 65536:
            self.error(400, 'invalid', 'Invalid body size')
            return
        try:
            data = json.loads(self.rfile.read(int(lengths[0])))
            # Local action-web also supports cleanup; never proxy it over HTTP.
            operations = ('list', 'submit', 'sections', 'task') if self.server.editor else ('list', 'submit')
            if not isinstance(data, dict) or data.get('op') not in operations:
                raise ValueError()
            allowed = {'op'} if data['op'] in ('list', 'sections') else {'op', 'id', 'revision', 'choice', 'answer'}
            if data['op'] == 'task':
                allowed = {'op', 'id', 'section', 'text'}
                if (set(data) != allowed or any(not isinstance(v, str) for v in data.values())
                        or not re.fullmatch('[0-9a-f]{32}', data['id'])
                        or not re.fullmatch('[0-9a-f]{64}', data['section'])
                        or not data['text'].strip() or any(c in data['text'] for c in ('\r', '\0'))):
                    raise ValueError()
            if set(data) - allowed or (data['op'] == 'submit' and
                    (any(not isinstance(data.get(k), str) or not data[k] for k in ('id', 'revision', 'choice')) or
                     not isinstance(data.get('answer', ''), str))):
                raise ValueError()
        except (ValueError, UnicodeError):
            self.error(400, 'invalid', 'Invalid JSON request')
            return
        key = data.get('id')
        with self.server.lock:
            if key and key in self.server.busy:
                self.error(409, 'pending', 'Delivery pending; refresh before retrying')
                return
            if key:
                self.server.busy.add(key)
        try:
            result = self.server.call(data)
            self.respond(STATUS.get(result.get('code'), 200), result)
        except (OSError, ValueError, TypeError, asyncio.TimeoutError, subprocess.SubprocessError):
            self.error(503, 'unavailable', 'Bridge unavailable; delivery may have occurred. Refresh before retrying.')
        finally:
            with self.server.lock:
                self.server.busy.discard(key)


def announce(server):
    print('Plan Web: '+server.origin, flush=True)
    print('Owner token: '+(server.token if 'AGENT_CONFIG_PLAN_WEB_TOKEN' not in os.environ
                          else 'configured via AGENT_CONFIG_PLAN_WEB_TOKEN'), flush=True)
    print('HTTP is plaintext. Use only a trusted LAN; keep this token private. Ctrl+C stops hosting.', flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', required=True)
    parser.add_argument('--bind', default='127.0.0.1', help='Local IPv4 bind address; use 0.0.0.0 for trusted LAN')
    parser.add_argument('--host', required=True, help='Exact browser hostname or IPv4 address, without port')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args(argv)
    try:
        server = Server(args.bind, args.port, args.host, args.workspace)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    announce(server)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
