"""Own one branch ACP transport independently of any attached terminals."""
import asyncio
import fcntl
import json
import os
from pathlib import Path
import secrets
import select
import socket
import subprocess
import sys
import tempfile

import delegate_registry as registry


def record(common, key):
    return common / ('agent-worker-' + key.split(':')[1])


def read_identity(root, path, branch=None):
    identity = registry.read(path)
    if branch is None:
        branch = identity['branch']
    key = registry.branch_key(root, branch)
    if ((identity['id'], identity['repo'], identity['branch']) != (key, str(root), branch)
            or path != record(path.parent, key)):
        raise ValueError('Worker assignment changed')
    return identity


def lookup(branch, cwd=None):
    root, common, _ = registry.repository(cwd)
    return read_identity(root, record(common, registry.branch_key(root, branch)), branch)


def packet(data):
    return (json.dumps(data) + '\n').encode()


def socket_denial(operation, error):
    return (f'Worker Unix socket {operation} denied: {error}. '
            'In a Codex sandbox, request one-time network approval for this command only. '
            'Keep workspace restrictions and stop if denied.')


def contact(identity, text=None, *, idle=False, permission=None):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        try:
            sock.connect(identity['socket'])
        except PermissionError as error:
            # Only a failed connect proves that no input reached the owner.
            raise Rejected(socket_denial('connect', error)) from error
        sock.sendall(packet(dict(identity=identity, text=text, idle=idle, permission=permission)))
        with sock.makefile('rb') as stream:
            result = json.loads(stream.readline())
    if result['identity'] != identity:
        raise ValueError('Unexpected Worker identity (disconnected or replaced)')
    if 'error' in result:
        raise Rejected(result['error'])
    return result


class BeforePrompt(ValueError):
    """The child never received permission to submit the initial prompt."""


def start(directory, branch, agent, prompt, model, register=None):
    env = os.environ.copy()
    for name in ('TMUX', 'TMUX_PANE', 'CODEX_THREAD_ID'):
        env.pop(name, None)
    env['AGENT_APPROVAL_DIR'] = env.get('AGENT_APPROVAL_DIR') or str(
        Path(env.get('XDG_RUNTIME_DIR') or Path.home() / '.cache') / 'agent-approval')
    # Skip interactive wrappers (including their settings installers).
    wrappers = Path(__file__).resolve().parents[1] / 'bin'
    env['PATH'] = os.pathsep.join(p for p in os.get_exec_path() if Path(p).resolve() != wrappers)
    with tempfile.TemporaryFile() as errors:
        child = subprocess.Popen([sys.executable, str(Path(__file__).resolve())], cwd=directory,
                                 env=env, start_new_session=True, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=errors, bufsize=0)
        with child.stdin, child.stdout:
            child.stdin.write(packet(dict(branch=branch, agent=agent, model=model, prompt=prompt)))
            def receive():
                if not select.select([child.stdout], [], [], 60)[0]:
                    raise ValueError('Worker startup timed out')
                line = child.stdout.readline()
                if not line:
                    errors.seek(0)
                    raise ValueError('ACP startup failed: ' + errors.read().decode(errors='replace')[-1000:])
                return json.loads(line)
            try:
                identity = receive()
            except (OSError, ValueError) as error:
                raise BeforePrompt(str(error)) from error
            if register:
                register(identity)
            child.stdin.write(b'go\n')
            if receive() != identity:
                raise ValueError('Worker changed during startup')
            return identity


class Rejected(ValueError):
    """The input was verifiably rejected before queueing."""


class Owner:
    def __init__(self, identity, provider, history):
        self.identity = identity
        self.provider = provider
        self.history = history
        self.queue = asyncio.Queue()
        self.permission = None
        self.busy = True
        self.sequence = 0

    def validate(self):
        target = self.identity
        if (lookup(target['branch']) != target or
                registry.git('symbolic-ref', '--short', 'HEAD') != target['branch'] or
                registry.git('rev-parse', '--show-toplevel') != target['worktree']):
            raise ValueError('Worker branch or worktree changed')
        if target['agent'] == 'codex':
            task = registry.by_branch(Path(target['repo']), target['branch'])
            session = task.get('codex_session')
            if (task.get('finalized') or task.get('acp') != target or
                    task.get('worktree') != target['worktree'] or
                    (session and session['id'] != target['session'])):
                raise ValueError('Worker session or assignment changed')

    def log(self, text):
        self.history.write(''.join(c for c in text if c.isprintable() or c in '\n\t'))
        self.history.flush()

    async def client(self, reader, writer):
        try:
            request = json.loads(await asyncio.wait_for(reader.readline(), 5))
            if self.provider.returncode is not None or request['identity'] != self.identity:
                raise ValueError('Worker disconnected or replaced')
            self.validate()
            busy = self.busy
            if request['idle'] and busy:
                raise ValueError('Worker busy')
            if request['permission'] is not None:
                if not self.permission or request['permission'] not in self.permission[1]:
                    raise ValueError('Permission request has changed')
                self.permission[0].set_result(self.permission[1][request['permission']])
                self.permission = None
            elif request['text'] is not None:
                if not request['text'].strip():
                    raise ValueError('Empty Worker input')
                self.log('\n[queued] ' + request['text'] + '\n')
                self.busy = True
                self.queue.put_nowait(request['text'])
            response = dict(identity=self.identity, busy=busy, waiting=bool(self.permission))
            if self.permission:
                response['permission'] = self.permission[2]
        except (KeyError, OSError, ValueError, subprocess.SubprocessError, asyncio.TimeoutError) as error:
            response = dict(identity=self.identity, error=str(error))
        try:
            writer.write(packet(response))
            await writer.drain()
        finally:
            writer.close()

    async def rpc(self, method, **params):
        self.sequence += 1
        stream = self.provider.stdin
        stream.write(packet(dict(jsonrpc='2.0', id=self.sequence, method=method, params=params)))
        await stream.drain()
        if method == 'session/prompt' and self.sequence == self.first:
            print(json.dumps(self.identity), flush=True)
        while True:
            raw = await self.provider.stdout.readline()
            if not raw:
                raise ValueError('ACP provider disconnected')
            message = json.loads(raw)
            if 'method' not in message:
                if message['id'] != self.sequence:
                    raise ValueError('Unexpected ACP response')
                if 'error' in message:
                    if method == 'session/prompt':
                        self.log('\n[error] ' + str(message['error']) + '\n')
                        return dict(stopReason='failed')
                    raise ValueError(message['error'])
                return message['result']
            data = message.get('params', {})
            if message['method'] in ('session/update', 'session/request_permission') and (
                    data.get('sessionId') != self.identity.get('session')):
                raise ValueError('Unexpected ACP conversation')
            if message['method'] == 'session/update':
                update = data['update']
                kind = update['sessionUpdate']
                if kind == 'agent_message_chunk':
                    self.log(update['content'].get('text', ''))
                elif kind in ('tool_call', 'tool_call_update'):
                    self.log('\n[' + str(update.get('status', kind)) + '] ' + (update.get('title') or '') + '\n')
                elif kind == 'plan':
                    for entry in update['entries']:
                        self.log('\n[' + entry['status'] + '] ' + entry['content'] + '\n')
            elif 'id' in message:
                reply = dict(jsonrpc='2.0', id=message['id'])
                if message['method'] == 'session/request_permission':
                    choices = {}
                    request = dict(title=data['toolCall']['title'], options=[])
                    self.log('\nPermission requested: ' + data['toolCall']['title'] + '\n')
                    # Providers may reuse RPC IDs across Workers and requests.
                    for option in data['options']:
                        key = secrets.token_hex(12)
                        request['options'].append(dict(id=key, name=option['name'], kind=option['kind']))
                        choices[key] = option['optionId']
                        self.log('/permission ' + key + ' ' + option['name'] + '\n')
                    answer = asyncio.get_running_loop().create_future()
                    self.permission = (answer, choices, request)
                    reply['result'] = dict(outcome=dict(outcome='selected', optionId=await answer))
                else:
                    reply['error'] = dict(code=-32601, message='Unsupported client method')
                stream.write(packet(reply))
                await stream.drain()

    async def run(self, path, prompt, model):
        await self.rpc('initialize', protocolVersion=1, clientCapabilities={})
        session = (await self.rpc('session/new', cwd=os.getcwd(), mcpServers=[]))['sessionId']
        self.identity.update(session=session, pid=self.provider.pid)
        if self.identity['agent'] == 'codex':
            await self.rpc('session/set_mode', sessionId=session, modeId='agent-full-access')
        if model:
            await self.rpc('session/set_model', sessionId=session, modelId=model)
        try:
            server = await asyncio.start_unix_server(self.client, self.identity['socket'], limit=1024*1024)
        except PermissionError as error:
            raise PermissionError(socket_denial('bind', error)) from error
        async with server:
            registry.replace(path, self.identity)
            print(json.dumps(self.identity), flush=True)
            if sys.stdin.readline() != 'go\n':
                return
            self.queue.put_nowait(prompt)
            self.first = self.sequence + 1
            while True:
                try:
                    text = await asyncio.wait_for(self.queue.get(), 1)
                except asyncio.TimeoutError:
                    if self.provider.returncode is not None or not path.exists() or not Path(self.identity['worktree']).exists():
                        return
                    continue
                self.validate()
                self.log('\n[user] ' + text + '\n[working]\n')
                result = await self.rpc('session/prompt', sessionId=session, prompt=[dict(type='text', text=text)])
                self.log('\n[' + result['stopReason'] + ']\n')
                self.busy = not self.queue.empty()


async def serve(branch, agent, model, prompt):
    root, common, _ = registry.repository()
    key = registry.branch_key(root, branch)
    path = record(common, key)
    commands = dict(codex=['codex-acp'], claude=['claude-agent-acp'], bob=['bob', 'acp', '--auto-approve'])
    with Path(str(path) + '.lock').open('a') as lock, tempfile.TemporaryDirectory(dir='/tmp') as folder:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        identity = dict(id=key, repo=str(root), worktree=registry.git('rev-parse', '--show-toplevel'),
                        branch=branch, agent=agent, socket=folder + '/acp')
        with open(folder + '/history', 'w') as history:
            provider = await asyncio.create_subprocess_exec(*commands[agent], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, limit=16*1024*1024)
            try:
                await Owner(identity, provider, history).run(path, prompt, model)
            finally:
                if provider.returncode is None:
                    provider.terminate()
                    await provider.wait()


if __name__ == '__main__':
    try:
        asyncio.run(serve(**json.loads(sys.stdin.readline())))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
