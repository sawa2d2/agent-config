"""Action Required interface in the current terminal; fzf owns its refresh lifetime."""
import argparse
import base64
import json
import fcntl
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

import cockpit_actions

REVALIDATION_FIELDS = ('origin', 'id', 'worker', 'destination', 'category', 'title', 'request',
                       'candidates', 'reply', 'delivery', 'response', 'response_revision')

HEADER = 'Action Required | Enter/a: category action | Space: worker | H/L: Vim tabs | Esc: close'


def clean(value):
    return ' '.join(str(value).split()).translate({n: None for n in range(32)})


def listing(args, include_sent=False):
    items = cockpit_actions.command(dict(op='list', directory=args.origins, workspace=args.workspace))
    # Match Neovim's durable visibility rule for both rows and jump revalidation.
    return [item for item in items if include_sent or item.get('delivery') != 'sent' or (
        item['category'] == 'verification' and item.get('response') in ('I will do it now', 'これからやる'))]


def identity(item):
    return [item['origin'], item['id'], item.get('worker')]


def rows(args):
    try:
        for item in sorted(listing(args), key=lambda item: (item['created_at'], item['id'])):
            token = base64.urlsafe_b64encode(json.dumps(identity(item)).encode()).decode()
            owner = item['destination']
            display = f"[{item['category']}] {item['title']} | {item['request']} | {owner['adapter']}:{owner['session']}"
            snapshot = base64.urlsafe_b64encode(json.dumps(item).encode()).decode()
            print(token + '\t' + snapshot + '\t' + clean(display))
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        # Replace stale results with a visible, non-actionable error row.
        print('-\t-\tCannot refresh: ' + clean(error))


def jump(args):
    try:
        selected = json.loads(base64.urlsafe_b64decode(args.token))
        item = next((item for item in listing(args) if identity(item) == selected), None)
        if item is None:
            raise ValueError('Action disappeared or worker association changed; wait for refresh')
        cockpit_actions.command(dict(op='jump', origin=item['origin'], id=item['id'], worker=item.get('worker')))
        print(HEADER)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        print('Cannot jump: ' + clean(error))


def detail(args):
    try:
        item = json.loads(base64.urlsafe_b64decode(args.expected))
        print(f"[{item['category']}] {item['title']}\n{item['request']}")
        if item.get('delivery'):
            print('Delivery: ' + item['delivery'])
        if item.get('response'):
            print('Response: ' + item['response'])
        for candidate in item.get('candidates') or []:
            print('Choice: ' + candidate)
        if item['category'] in ('merge', 'permission') and item.get('reply'):
            print('Registered reply:\n' + item['reply']['content'])
    except (ValueError, KeyError, TypeError) as error:
        print('Cannot preview: ' + clean(error))


def choose(title, choices, cancel_default=False):
    result = subprocess.run(['fzf', '--layout=reverse', '--no-multi', '--no-sort',
                             '--prompt', title + ': ', '--header', 'Enter: choose | Esc: cancel',
                             *(['--bind', 'load:pos(3)'] if cancel_default else [])],
                            input='\n'.join(choices), text=True, stdout=subprocess.PIPE,
                            env=dict(os.environ, FZF_DEFAULT_OPTS='', FZF_DEFAULT_OPTS_FILE=''))
    return result.stdout.rstrip('\n') if result.returncode == 0 else None


def editor_action(args):
    try:
        item = None
        request = dict(workspace=args.workspace, key=args.key)
        if args.key in ('enter', 'a'):
            selected = json.loads(base64.urlsafe_b64decode(args.token))
            item = next((item for item in listing(args) if identity(item) == selected), None)
            expected = json.loads(base64.urlsafe_b64decode(args.expected))
            if item is None or any(item.get(key) != expected.get(key) for key in REVALIDATION_FIELDS):
                raise ValueError('Action changed or disappeared; wait for refresh and select again')
            request['item'] = item
            category = item['category']
            if item.get('delivery') and not (category == 'verification' and item.get('delivery') == 'sent'
                    and item.get('response') in ('I will do it now', 'これからやる')):
                raise ValueError('Reply already pending or sent')
            if category in ('decision', 'verification'):
                choices = ['It worked', 'I will do it now'] if category == 'verification' else item.get('candidates')
                response = choose(item['title'], [*choices, 'Other (describe)', 'Cancel']) if choices else 'Other (describe)'
                if response is None or response == 'Cancel':
                    return HEADER
                if response == 'Other (describe)':
                    response = input('Response (Ctrl-C cancels): ')
                if not response.strip():
                    return HEADER
                request['response'] = response
            elif category == 'manual':
                choice = choose('Close request: ' + item['title'], ['Done', 'No longer needed', 'Cancel'], True)
                if choice is None or choice == 'Cancel':
                    return HEADER
                detail = input('Result (optional): ' if choice == 'Done' else 'Reason (optional): ')
                request['resolution'] = choice + (': ' + detail if detail.strip() else '')
            elif not item.get('reply'):
                raise ValueError('No registered reply')
        editor_call(cockpit_owner(args.workspace), request)
        return HEADER
    except (EOFError, KeyboardInterrupt):
        return HEADER
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        return 'Cannot act: ' + clean(error)


def cockpit_owner(workspace, current_server=True):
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
                if current_server and (owner.get('tmux') or '').split(',')[:2] != os.environ['TMUX'].split(',')[:2]:
                    continue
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
    if result.returncode or (request.get('op') != 'titles' and result.stdout.strip() != 'ok'):
        raise ValueError(result.stdout + result.stderr)
    return result.stdout.strip()


def main(mode=None, argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    if mode is None:
        parser.add_argument('mode', choices=('run', 'rows', 'jump', 'act', 'detail'))
        # Internal refresh/action subprocesses retain the already resolved workspace.
        parser.add_argument('--workspace', default=Path.home() / 'cockpit-workspace')
        parser.add_argument('--token', default='-')
        parser.add_argument('--expected', default='-')
        parser.add_argument('--key', choices=('enter', 'a', 'H', 'L'), default='enter')
    else:
        parser.set_defaults(workspace=Path.home() / 'cockpit-workspace')
    args = parser.parse_args(argv)
    mode = mode or args.mode
    args.workspace = str(Path(args.workspace).expanduser().resolve())
    state = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
    app = os.environ.get('NVIM_APPNAME') or 'nvim'
    args.origins = str(Path(os.environ.get('AGENT_CONFIG_OCP_ORIGINS') or
                           state / app / 'agent-config/cockpit/origins').expanduser().resolve())
    if mode == 'status':
        # Path.glob in the shared listing treats unavailable directories as empty.
        with os.scandir(args.origins) as entries:
            list(entries)
        count = len(listing(args))
        if count:
            print(f'● {count}')
        return 0
    if mode == 'rows':
        rows(args)
        return 0
    if mode == 'jump':
        jump(args)
        return 0
    if mode == 'detail':
        detail(args)
        return 0
    if mode == 'act':
        status = editor_action(args)
        if os.environ.get('ACTION_FZF_STATUS'):
            Path(os.environ['ACTION_FZF_STATUS']).write_text(status)
        print(status)
        return 0
    if not os.environ.get('TMUX'):
        raise ValueError('actions requires tmux')
    if not Path(args.workspace).is_dir() or not Path(args.origins).is_dir():
        raise ValueError('Workspace and origins must be existing directories')
    common = ['--workspace', args.workspace]
    helper = [sys.executable, str(Path(__file__).resolve())]
    # Ignore user fzf defaults so accept/execute bindings cannot change this UI.
    env = dict(os.environ, AGENT_CONFIG_OCP_ORIGINS=args.origins,
               FZF_DEFAULT_OPTS='', FZF_DEFAULT_OPTS_FILE='')
    if mode == 'open':
        probe = subprocess.run(['fzf', '--bind', 'every(3):ignore', '--id-nth', '1', '--filter', ''],
                               input='', capture_output=True, text=True, env=env)
        if probe.returncode != 1 or probe.stderr:
            raise ValueError('fzf with every(...) and --id-nth support is required: ' + probe.stderr.strip())
    reload_command = shlex.join([*helper, 'rows', *common])
    jump_command = shlex.join([*helper, 'jump', *common]) + ' --token {1}'
    action_command = shlex.join([*helper, 'act', *common]) + ' --token {1} --expected {2}'
    preview_command = shlex.join([*helper, 'detail']) + ' --expected {2}'
    bindings = []
    for key in ('enter', 'a', 'H', 'L'):
        command = action_command if key in ('enter', 'a') else shlex.join([*helper, 'act', *common])
        bindings.extend(['--bind', f'{key}:execute({command} --key {key})+transform-header(cat \"$ACTION_FZF_STATUS\")+reload-sync({reload_command})'])
    with tempfile.TemporaryDirectory(prefix='action-fzf-') as temporary:
        env['ACTION_FZF_STATUS'] = str(Path(temporary) / 'status')
        return subprocess.call(['fzf', '--layout=reverse', '--no-sort', '--no-multi', '--track', '--id-nth=1',
                      '--delimiter=\t', '--with-nth=3..', '--pointer=>', '--header', HEADER,
                      '--preview', preview_command, '--preview-window', 'right,45%,wrap',
                      '--bind', f'start,every(3):reload-sync({reload_command})',
                      '--bind', f'space:transform-header({jump_command})',
                      '--bind', 'j:down,k:up,double-click:ignore', *bindings],
               env=dict(env, FZF_DEFAULT_COMMAND=''))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
