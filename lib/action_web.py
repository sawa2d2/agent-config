"""Action Required JSON interface over durable records and exact-owner transports."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import action_cleanup
import action_transport
import cockpit_actions


class Error(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def revision(item):
    snapshot = {key: item.get(key) for key in action_transport.REVALIDATION_FIELDS}
    if item.get('native'):
        snapshot['accepts_custom'] = item.get('accepts_custom', False)
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def display_owner(item):
    if item.get('execution'):
        return cockpit_actions.worker(item['origin'], item['worker']).get('branch') or 'Worker'
    try:
        return cockpit_actions.read(Path(item['origin'] + '.display')).get('name')
    except FileNotFoundError:
        return None


def command(args, request):
    if not isinstance(request, dict) or request.get('op') not in ('list', 'submit', 'cleanup'):
        raise Error('invalid', 'Expected list, submit or cleanup')
    allowed = {'op'} if request['op'] == 'list' else {'op', 'id', 'revision', 'choice', 'answer'}
    if set(request) - allowed:
        raise Error('invalid', 'Unexpected request field')
    items = action_transport.listing(args, include_sent=request['op'] != 'list', include_prompts=True)
    if request['op'] == 'list':
        titles = [display_owner(item) for item in items]
        missing = [index for index, title in enumerate(titles) if not title]
        if missing:
            for index in missing:
                titles[index] = 'Owning conversation unavailable'
            try:
                owner = action_transport.cockpit_owner(args.workspace)
                live_titles = json.loads(action_transport.editor_call(owner, dict(
                    op='titles', workspace=args.workspace,
                    destinations=[items[index]['destination'] for index in missing])))
                for index, title in zip(missing, live_titles):
                    titles[index] = title
            except (ValueError, KeyError, OSError, subprocess.SubprocessError):
                pass  # Durable requests remain visible when their editor is unavailable.
        display = []
        for item, title in zip(items, titles):
            row = {key: item[key] for key in ('id', 'category', 'title', 'request', 'candidates',
                                              'delivery', 'response') if key in item}
            row.update(revision=revision(item), owner=title)
            if item.get('native'):
                row['accepts_custom'] = item.get('accepts_custom', False)
            if item['category'] in ('merge', 'permission') and item.get('reply'):
                row['reply'] = dict(content=item['reply']['content'])
            display.append(row)
        return dict(items=display)
    if any(not isinstance(request.get(key), str) for key in ('id', 'revision', 'choice')):
        raise Error('invalid', 'An action ID, revision and choice are required')
    matches = [item for item in items if item['id'] == request['id']]
    if len(matches) != 1:
        raise Error('stale', 'Action disappeared or ID is ambiguous; refresh')
    item = matches[0]
    if revision(item) != request['revision']:
        raise Error('stale', 'Action changed; refresh')
    if request['op'] == 'cleanup':
        if item.get('native'):
            raise Error('invalid', 'Choose a native prompt response')
        return action_cleanup.resolve(args, item, request)
    category = item['category']
    if item.get('delivery') and not (category == 'verification' and item['delivery'] == 'sent'
            and item.get('response') in ('I will do it now', 'これからやる')):
        raise Error('pending', 'Reply already pending or sent')
    payload = dict(workspace=args.workspace, key='enter', item=item)
    choice, answer = request['choice'], request.get('answer', '')
    if not isinstance(answer, str):
        raise Error('invalid', 'Answer must be text')
    if category in ('decision', 'verification'):
        if category == 'decision' and choice == 'candidate' and answer in (item.get('candidates') or []):
            payload['response'] = answer
        elif choice == 'other' and answer.strip() and (not item.get('native') or item.get('accepts_custom')):
            payload['response'] = answer
        elif category == 'verification' and choice == 'verify-failed':
            payload['response'] = 'It failed' + (': ' + answer if answer.strip() else '')
        elif category == 'verification' and choice in ('verify-worked', 'verify-defer'):
            payload['response'] = 'It worked' if choice == 'verify-worked' else 'I will do it now'
        else:
            raise Error('invalid', 'Choice or answer is not valid for this action')
    elif category == 'manual':
        if choice not in ('manual-done', 'manual-unneeded'):
            raise Error('invalid', 'Expected a manual result')
        payload['resolution'] = ('Done' if choice == 'manual-done' else 'No longer needed') + (
            ': ' + answer if answer.strip() else '')
    else:
        if choice != 'registered' or answer:
            raise Error('invalid', 'Only the registered reply may be submitted')
        if not item.get('reply'):
            raise Error('unavailable', 'No registered reply; send unavailable')
    try:
        if item.get('native'):
            action_transport.editor_call(action_transport.cockpit_owner(args.workspace),
                dict(op='prompt-answer', workspace=args.workspace, item=item, choice=choice, answer=answer))
        else:
            action_transport.send(payload)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        # Transports perform final snapshot/connection/claim checks. Do not expose
        # internal paths or registered authority metadata.
        message = str(error)
        if 'Invalid native response' in message:
            raise Error('invalid', 'Choice or answer is not valid for this prompt') from error
        if 'pending' in message or 'already pending or sent' in message:
            raise Error('pending', 'Delivery pending; inspect the owning conversation') from error
        if 'Action changed' in message or 'Action disappeared' in message or 'activation changed' in message:
            raise Error('stale', 'Action changed; refresh') from error
        raise Error('unavailable', 'Owning conversation unavailable; inspect the cockpit') from error
    return dict(ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', required=True)
    args = parser.parse_args(argv)
    try:
        if not Path(args.workspace).is_absolute() or not Path(args.workspace).is_dir():
            raise Error('invalid', 'Workspace must be an existing absolute directory')
        args.workspace = str(Path(args.workspace).resolve())
        state = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
        args.origins = str(Path(os.environ.get('AGENT_CONFIG_OCP_ORIGINS') or
            state / (os.environ.get('NVIM_APPNAME') or 'nvim') / 'agent-config/cockpit/origins').resolve())
        try:
            request = json.load(sys.stdin)
        except ValueError as error:
            raise Error('invalid', 'Expected one JSON request') from error
        result = command(args, request)
    except (Error, cockpit_actions.CleanupError) as error:
        result = dict(error=str(error), code=error.code)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        result = dict(error='Cockpit unavailable or ambiguous; inspect the owning cockpit', code='unavailable')
    print(json.dumps(result, ensure_ascii=False))
    return 1 if 'error' in result else 0
