"""Workspace-scoped manual cleanup JSON compatibility interface."""
import argparse
import json
import os
from pathlib import Path
import sys

import action_cleanup
import action_transport
import action_web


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
    return action_cleanup.resolve(args, matches[0], request)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', required=True)
    parser.add_argument('--json', action='store_true', help='Read one cleanup JSON request from stdin')
    args = parser.parse_args(argv)
    if not args.json:
        parser.error('Interactive action-popup is retired; use the dotfiles prefix+a picker or --json')
    try:
        path = Path(args.workspace)
        if not path.is_absolute() or not path.is_dir():
            raise ValueError('Workspace must be an existing absolute directory')
        args.workspace = str(path.resolve())
        state = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
        args.origins = str(Path(os.environ.get('AGENT_CONFIG_OCP_ORIGINS') or
            state / (os.environ.get('NVIM_APPNAME') or 'nvim') / 'agent-config/cockpit/origins').resolve())
        print(json.dumps(command(args, json.load(sys.stdin)), ensure_ascii=False))
        return 0
    except (ValueError, KeyError, TypeError, OSError) as error:
        print(json.dumps(dict(error=str(error)), ensure_ascii=False))
        return 1
