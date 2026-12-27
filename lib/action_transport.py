"""Action Required transports; optional legacy Planner editor and exact Worker send."""
import fcntl
import json
import os
from pathlib import Path
import subprocess

import cockpit_actions

REVALIDATION_FIELDS = ('origin', 'id', 'worker', 'destination', 'category', 'title', 'request',
                       'candidates', 'reply', 'delivery', 'response', 'response_revision', 'execution')


def clean(value):
    return ' '.join(str(value).split()).translate({n: None for n in range(32)})


def listing(args, include_sent=False, include_prompts=False):
    items = cockpit_actions.command(dict(op='list', directory=args.origins, workspace=args.workspace))
    if include_prompts:
        items.extend(live_prompts(args))
    return [item for item in items if include_sent or cockpit_actions.visible(item)]


def live_prompts(args):
    try:
        owner = cockpit_owner(args.workspace)
        return json.loads(editor_call(owner, dict(op='prompts', workspace=args.workspace, origins=args.origins)))
    except (ValueError, KeyError, OSError, subprocess.SubprocessError):
        # Native callbacks exist only in an identifiable, connected editor.
        return []


def prompt_count(state, origins, workspace):
    """Only a unique, still-held editor lease can contribute native prompts."""
    directory = state / 'agent-config/cockpit'
    published = directory / 'prompts' / cockpit_actions.workspace_key(workspace)
    counts = []
    for path in published.glob('*.lock'):
        lock = directory / path.name
        try:
            if lock.is_symlink() or lock.stat().st_uid != os.getuid():
                continue
            with lock.open() as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    try:
                        owner = json.load(stream)
                    except json.JSONDecodeError:
                        continue  # A replacement owner is starting.
                    snapshot = cockpit_actions.read(path)
                    if any(owner.get(k) != snapshot[k] for k in ('server', 'tmux', 'pane')):
                        continue
                    socket = Path(owner['server']).stat()
                    if socket.st_uid == os.getuid() and socket.st_ino == snapshot['inode']:
                        counts.append(snapshot['count'] if snapshot['origins'] == str(origins) else 0)
        except FileNotFoundError:
            continue  # Editor exited during the read.
    return counts[0] if len(counts) == 1 else 0


def status():
    """Print the legacy tmux badge without opening any action interface."""
    workspaces = set()
    for entry in os.environ.get('AGENT_CONFIG_ACTIONS_WORKSPACES', '').split(os.pathsep):
        if entry:
            path = Path(entry)
            if not path.is_absolute():
                raise ValueError('AGENT_CONFIG_ACTIONS_WORKSPACES requires absolute paths')
            workspaces.add(str(path.resolve()))
    if not workspaces:
        return 0
    state = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
    app = os.environ.get('NVIM_APPNAME') or 'nvim'
    origins = Path(os.environ.get('AGENT_CONFIG_OCP_ORIGINS') or
                   state / app / 'agent-config/cockpit/origins').expanduser().resolve()
    count = sum(cockpit_actions.badge_count(origins, workspace) +
                prompt_count(state, origins, workspace) for workspace in workspaces)
    if count:
        print(f'● {count}')
    return 0


def send(request):
    item = request['item']
    current = next((entry for entry in cockpit_actions.command(dict(op='list', origin=item['origin']))
                    if entry['id'] == item['id']), None)
    if current is None or any(current.get(key) != item.get(key) for key in REVALIDATION_FIELDS):
        raise ValueError('Action changed; refresh before sending')
    if item['destination']['workspace'] != request['workspace']:
        raise ValueError('Action workspace changed')
    if item.get('execution'):
        return cockpit_actions.command(dict(op='worker-send', origin=item['origin'], id=item['id'],
            execution=item['execution'], reply=item.get('reply'),
            response=request.get('resolution') if item['category'] == 'manual' else request.get('response'),
            response_revision=item.get('response_revision', 0),
            expected={key: item.get(key) for key in ('category', 'request', 'candidates', 'reply')}))
    # Planner's live FIFO and ACP stdio connection are owned by CodeCompanion.
    # Do not start a competing owner or infer a new session when it is absent.
    return editor_call(cockpit_owner(request['workspace']), request)


def cockpit_owner(workspace):
    state = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
    owners = []
    unavailable = []
    for path in (state / 'agent-config/cockpit').glob('*.lock'):
        if path.is_symlink() or path.stat().st_uid != os.getuid():
            continue
        with path.open() as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                owner = json.load(stream)
                try:
                    socket_owner = Path(owner['server']).stat().st_uid
                except FileNotFoundError:
                    unavailable.append('Editor socket unavailable')
                    continue
                if socket_owner != os.getuid():
                    continue
                expression = "luaeval(\"package.loaded.agent_config_delegate ~= nil and " + \
                    "vim.uv.fs_realpath(vim.env.AGENT_CONFIG_DELEGATE_WORKSPACE or vim.fn.expand('~/cockpit-workspace')) == _A\", " + json.dumps(workspace) + ')'
                expression = expression + ' && luaeval("vim.env.TMUX == _A[1] and vim.env.TMUX_PANE == _A[2]", ' + json.dumps([owner['tmux'], owner['pane']]) + ')'
                probe = subprocess.run(['nvim', '--headless', '--server', owner['server'], '--remote-expr', expression],
                                       capture_output=True, text=True, timeout=5)
                if probe.returncode == 0 and probe.stdout.strip() == '1':
                    owners.append(owner)
                else:
                    unavailable.append(clean(probe.stdout + probe.stderr))
    if len(owners) != 1:
        raise ValueError('Expected one connected cockpit for this workspace; found ' + str(len(owners)) + (' (editor unavailable)' if unavailable else ''))
    owner = owners[0]
    command = ['tmux', '-S', owner['tmux'].split(',')[0]]
    pid = subprocess.check_output(command + ['display-message', '-p', '-t', owner['pane'], '#{pid}\t#{pane_id}\t#{pane_dead}'], text=True).strip()
    if pid.split('\t') != [owner['tmux'].split(',')[1], owner['pane'], '0']:
        raise ValueError('Cockpit tmux server identity changed')
    return owner


def editor_call(owner, request):
    request = dict(request, owner={key: owner[key] for key in ('server', 'tmux', 'pane')})
    helper = str(Path(__file__).resolve().parents[1] / 'deploy/nvim/lua/agent_config_action_reply.lua')
    expression = 'luaeval("assert(loadfile(_A[1]))().call(_A[2])", ' + json.dumps([helper, json.dumps(request)]) + ')'
    result = subprocess.run(['nvim', '--headless', '--server', owner['server'], '--remote-expr', expression],
                            capture_output=True, text=True, timeout=10)
    if result.returncode or (request.get('op') not in ('titles', 'prompts') and result.stdout.strip() != 'ok'):
        raise ValueError(result.stdout + result.stderr)
    return result.stdout.strip()

