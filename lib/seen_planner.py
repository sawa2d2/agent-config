"""Ephemeral ACP conversation and isolated Git index for seen integration."""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile


class Session:
    def __init__(self, provider, model):
        self.model = model
        self.session = None
        self.context = None
        self.serial = 0
        self.temp = tempfile.TemporaryDirectory(prefix='seen-planner-')
        home = Path(self.temp.name)
        self.workspace = home / 'workspace'
        self.workspace.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith(('AGENT_CONFIG_', 'GIT_', 'XDG_'))
               and k not in ('TMUX', 'TMUX_PANE', 'CODEX_THREAD_ID', 'CODEX_HOME', 'CLAUDE_CONFIG_DIR')}
        # Keep provider histories, hooks and databases out of the user's home.
        env['HOME'] = str(home)
        if provider == 'codex':
            command = ['codex-acp']
            source = Path(os.environ.get('CODEX_HOME', Path.home()/'.codex'))
            target = home/'.codex'
            files = ['auth.json']
        elif provider == 'bob':
            # The interactive wrapper installs settings and hooks.
            wrapper = Path(__file__).resolve().parents[1] / 'bin'
            env['PATH'] = os.pathsep.join(p for p in env['PATH'].split(os.pathsep)
                                          if Path(p).resolve() != wrapper)
            command = ['bob', 'acp']
            source = Path.home()/'.bob/settings'
            target = home/'.bob/settings'
            files = ['auth-secrets.json', 'secrets.enc', 'kr_secrets.enc']
        else:
            command = ['claude-agent-acp']
            source = Path(os.environ.get('CLAUDE_CONFIG_DIR', Path.home()/'.claude'))
            target = home/'.claude'
            files = ['.credentials.json']
        target.mkdir(parents=True)
        for name in files:
            if (source/name).is_file():
                shutil.copy(source/name, target/name)
        self.process = subprocess.Popen(command, cwd=self.workspace, env=env, start_new_session=True,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def close(self):
        process = self.process
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        process.stdin.close()
        process.stdout.close()
        self.temp.cleanup()

    def send(self, **message):
        self.process.stdin.write(json.dumps(dict(jsonrpc='2.0', **message)) + '\n')
        self.process.stdin.flush()

    def call(self, method, **params):
        self.serial += 1
        self.send(id=self.serial, method=method, params=params)
        for response in self.process.stdout:
            packet = json.loads(response)
            if 'method' in packet:
                if 'id' in packet:
                    if packet['method'] == 'session/request_permission':
                        self.send(id=packet['id'], result=dict(outcome=dict(outcome='cancelled')))
                    else:
                        self.send(id=packet['id'], error=dict(code=-32601, message='Unsupported'))
                elif packet['method'] == 'session/update' and method == 'session/prompt':
                    event = packet['params']
                    update = event['update']
                    if (event['sessionId'] == self.session and update['sessionUpdate'] == 'agent_message_chunk'
                            and update['content']['type'] == 'text'):
                        self.answer.append(update['content']['text'])
            elif packet.get('id') == self.serial:
                if 'error' in packet:
                    raise ValueError(f"ACP {method}: {packet['error']}")
                return packet['result']
        raise ValueError(f'ACP disconnected during {method}')

    def prompt(self, text, context=None):
        if not self.session:
            self.call('initialize', protocolVersion=1, clientCapabilities={})
            created = self.call('session/new', cwd=str(self.workspace), mcpServers=[])
            if self.model:
                option = next((item for item in created.get('configOptions', [])
                               if item.get('category') == 'model' or item['id'] == 'model'), None)
                if not option:
                    raise ValueError('ACP adapter did not offer model selection')
                self.call('session/set_config_option', sessionId=created['sessionId'],
                          configId=option['id'], value=self.model)
            self.session = created['sessionId']
        self.answer = []
        result = self.call('session/prompt', sessionId=self.session, prompt=[dict(type='text', text=text)])
        if result['stopReason'] != 'end_turn':
            raise ValueError(f"ACP stopped: {result['stopReason']}")
        # A completed turn received its input even if its decision is invalid or stale.
        self.context = context
        return json.loads(''.join(self.answer))


HUNK = re.compile(r'^<<<<<<< [^\n]*\n.*?^=======\r?\n.*?^>>>>>>> [^\n]*(?:\n|$)', re.M | re.S)
MARKER = re.compile(r'^(?:<{7}|={7}|>{7}|\|{7})(?:\s|$)', re.M)


class Conflict:
    def __init__(self, repo, snapshot):
        self.repo = repo
        self.args = snapshot.split()[2:]
        candidate, _, tip = self.args
        result = subprocess.run(['git', 'merge-tree', '--write-tree', '--name-only', '--no-messages', '-z', candidate, tip],
                                cwd=repo, stdout=subprocess.PIPE)
        if result.returncode != 1:
            raise ValueError('Cannot reproduce candidate conflict')
        self.tree, *paths = result.stdout.decode().rstrip('\0').split('\0')
        self.files = {}
        self.modes = {}
        for path in paths:
            mode = subprocess.check_output(['git', '--literal-pathspecs', 'ls-tree', '-z', self.tree, '--', path],
                                           cwd=repo).split(b' ', 1)[0].decode()
            if mode not in ('100644', '100755'):
                raise ValueError(f'Unsupported conflict mode for {path}')
            content = subprocess.check_output(['git', 'cat-file', 'blob', self.tree + ':' + path], cwd=repo).decode()
            if '\0' in content or not HUNK.search(content):
                raise ValueError(f'Expected text conflict in {path}')
            self.files[path] = content
            self.modes[path] = mode

    def resolve(self, replacements):
        if not isinstance(replacements, dict) or replacements.keys() != self.files.keys():
            raise ValueError('Expected exactly the conflicted paths')
        with tempfile.TemporaryDirectory(prefix='seen-index-') as folder:
            env = dict(os.environ, GIT_INDEX_FILE=str(Path(folder)/'index'))
            def git(*args, data=None):
                return subprocess.check_output(['git', *args], cwd=self.repo, env=env, input=data).rstrip(b'\n')
            git('read-tree', self.tree)
            for path, content in self.files.items():
                parts = replacements[path]
                if (not isinstance(parts, list) or len(parts) != len(HUNK.findall(content))
                        or any(not isinstance(part, str) or not part.strip() or not part.endswith('\n') or '\0' in part for part in parts)):
                    raise ValueError(f'Invalid hunk replacements in {path}')
                values = iter(parts)
                merged = HUNK.sub(lambda _: next(values), content)
                if MARKER.search(merged):
                    raise ValueError(f'Unresolved conflict in {path}')
                blob = git('hash-object', '-w', '--stdin', data=merged.encode()).decode()
                git('update-index', '--cacheinfo', self.modes[path], blob, path)
            tree = git('write-tree').decode()
            git('diff', '--check', self.tree, tree)
            changed = git('diff', '--name-only', '--no-renames', '-z', self.tree, tree)
            if set(changed.decode().rstrip('\0').split('\0')) != self.files.keys():
                raise ValueError('Resolution changed unexpected paths')
            return tree
