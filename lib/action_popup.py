"""Workspace-scoped manual cleanup. Never activates or delivers replies."""
import argparse
import curses
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

import action_transport
import action_web
import cockpit_actions


def command(args, request):
    if not isinstance(request, dict):
        raise ValueError('Expected a cleanup JSON object')
    op = request.get('op')
    if op not in ('list', 'resolve') or set(request) - {'op', 'origin', 'id', 'revision', 'choice', 'answer'}:
        raise ValueError('Expected cleanup list or resolve')
    items = action_transport.listing(args, include_sent=True)
    if op == 'list':
        return dict(items=[dict(item, revision=action_web.revision(item)) for item in items])
    if request.get('choice') == 'cancel':
        return dict(cancelled=True)
    matches = [item for item in items if item['origin'] == request.get('origin') and item['id'] == request.get('id')]
    if len(matches) != 1:
        raise ValueError('Action disappeared or is outside this workspace; refresh')
    choice, answer = request.get('choice'), request.get('answer', '')
    labels = dict(withdraw='Withdrawn', done='Reported done', result='User result')
    if choice not in labels or not isinstance(answer, str) or (choice == 'result' and not answer.strip()):
        raise ValueError('Choose Withdraw, Report done or a nonempty Free-form result')
    result = cockpit_actions.command(dict(op='resolve', origin=request['origin'], id=request['id'],
        workspace=args.workspace, revision=request.get('revision'), cleanup=dict(choice=choice, answer=answer),
        resolution=labels[choice] + (': ' + answer if answer.strip() else '') +
        ' (manual cleanup; owner review required; no authorization or task completion)'))
    return dict(ok=True, item=result)


def ui(screen, args):
    selected, message = 0, ''
    def draw(lines, active=-1):
        screen.erase()
        height, width = screen.getmaxyx()
        for index, line in enumerate(lines[:height - 1]):
            screen.addnstr(index, 0, action_transport.clean(line), max(0, width - 1),
                           curses.A_REVERSE if index == active else curses.A_NORMAL)
        screen.refresh()
    while True:
        items = command(args, dict(op='list'))['items']
        selected = min(selected, max(0, len(items) - 1))
        height, _ = screen.getmaxyx()
        start = max(0, selected - max(1, height - 6) + 1)
        lines = ['Action Required cleanup | x: close selected | r: refresh | q: quit',
                 args.workspace, message]
        lines += [f"{item['category']} | {item['title']} | {Path(item['origin']).stem} / {item['id']}" for item in items[start:]]
        draw(lines, selected - start + 3 if items else -1)
        key = screen.getch()
        if key in (ord('q'), 27):
            return
        if key in (curses.KEY_DOWN, ord('j')):
            selected = min(selected + 1, len(items) - 1)
        elif key in (curses.KEY_UP, ord('k')):
            selected = max(0, selected - 1)
        elif key == ord('x') and items:
            item = items[selected]
            choices = ['Withdraw', 'Report done', 'Free-form result', 'Cancel']
            index = 3  # Cancel is the default; opening the menu changes nothing.
            while True:
                draw([item['title'], item['request'], *choices], index + 2)
                key = screen.getch()
                if key in (27, ord('q')):
                    index = 3
                    break
                if key in (curses.KEY_DOWN, ord('j')):
                    index = (index + 1) % 4
                elif key in (curses.KEY_UP, ord('k')):
                    index = (index - 1) % 4
                elif key in (10, 13, curses.KEY_ENTER):
                    break
            if index == 3:
                continue
            answer = ''
            if index == 2:
                draw(['Free-form result (Esc cancels, Enter records):'])
                while True:
                    key = screen.get_wch()
                    if key == '\x1b':
                        answer = ''
                        break
                    if key in ('\n', '\r'):
                        break
                    if key in (curses.KEY_BACKSPACE, '\x7f', '\b'):
                        answer = answer[:-1]
                    elif isinstance(key, str) and key.isprintable():
                        answer += key
                    draw(['Free-form result (Esc cancels, Enter records):', answer])
                if not answer.strip():
                    continue
            try:
                command(args, dict(op='resolve', origin=item['origin'], id=item['id'],
                    revision=item['revision'], choice=('withdraw', 'done', 'result')[index], answer=answer))
                message = 'Recorded for exact owner review; no reply sent.'
            except ValueError as error:
                message = str(error)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', required=True)
    parser.add_argument('--json', action='store_true', help='Read one cleanup JSON request from stdin')
    parser.add_argument('--inside', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        path = Path(args.workspace)
        if not path.is_absolute() or not path.is_dir():
            raise ValueError('Workspace must be an existing absolute directory')
        args.workspace = str(path.resolve())
        state = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
        args.origins = str(Path(os.environ.get('AGENT_CONFIG_OCP_ORIGINS') or
            state / (os.environ.get('NVIM_APPNAME') or 'nvim') / 'agent-config/cockpit/origins').resolve())
        if args.json:
            print(json.dumps(command(args, json.load(sys.stdin)), ensure_ascii=False))
        elif args.inside:
            curses.wrapper(ui, args)
        else:
            if not os.environ.get('TMUX'):
                raise ValueError('Run inside tmux')
            launcher = Path(__file__).resolve().parents[1] / 'bin/agent-task'
            return subprocess.run(['tmux', 'display-popup', '-E', '-w', '90%', '-h', '80%',
                shlex.join([sys.executable, str(launcher), 'action-popup', '--workspace', args.workspace, '--inside'])]).returncode
        return 0
    except (ValueError, KeyError, TypeError, OSError, curses.error) as error:
        print(json.dumps(dict(error=str(error)), ensure_ascii=False))
        return 1
