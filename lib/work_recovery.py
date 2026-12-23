"""Bounded content analysis within the existing continuation reservation lifecycle.

This ledger is scheduling evidence, never a completion or authority attestation.
"""
import hashlib
import json

import cockpit_actions


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def read(api, folder):
    path = folder / '.recovery'
    return api.read(path) if path.exists() else {}


def save(folder, data):
    cockpit_actions.save(folder / '.recovery', data)


def conversation(api, folder, request):
    data = read(api, folder)
    turn = request['turn']
    if not isinstance(turn, dict) or not all(isinstance(turn.get(k), str) for k in ('id', 'input', 'answer')):
        raise ValueError('Submitted turn requires ID, input and answer')
    if turn['id'] == data.get('last_turn'):
        return True
    turn = {k: turn[k] for k in ('id', 'input', 'answer', 'human', 'at')}
    # Explicit truncation retains both beginning and latest correction of long input.
    for key in ('input', 'answer'):
        if len(turn[key]) > 12000:
            turn[key] = turn[key][:6000] + '\n[truncated]\n' + turn[key][-6000:]
    data['last_turn'] = turn['id']
    data['turns'] = (data.get('turns', []) + [turn])[-6:]
    if turn['human']:
        data['latest_user'] = turn
        if request.get('manual'):
            data['manual'] = True  # A manual conversation is never auto-closed.
    save(folder, data)
    return True


def decorate(api, folder, result, actions):
    data = read(api, folder)
    latest = data.get('latest_user', {})
    # Identity/report changes can justify fresh analysis; prose, timestamps of
    # progress, transport success and model-generated wording cannot.
    identities = [{k: i[k] for k in ('origin', 'worker', 'plan', 'question', 'record', 'reviews', 'gbatch', 'board') if k in i}
                  for i in result['items']]
    key = digest(dict(identities=identities, user=latest.get('id')))
    result['recovery'] = dict(key=key, mode='continue', user=latest.get('id'))
    if data.get('normal') == key:
        result['recovery']['mode'] = 'followup' if key in data.get('analyses', {}) else 'analysis'
    if result['recovery']['mode'] != 'continue':
        result['recovery'].update(latest_user=latest, turns=data.get('turns', []), actions=actions,
                                  foothold=data.get('foothold', ''))
    # A wait stays quiet unless a *new submitted user turn* postdates it. One
    # state-only observation precedes the inspection; no inferred permission.
    if not result['items'] and latest and actions and any(
            s['actor'] == 'user' and s['state'] != 'done' for s in result['status']):
        wait_key = digest(dict(user=latest['id'], actions=[a['id'] for a in actions]))
        if latest.get('at', 0) > max(a.get('created_at', 0) for a in actions):
            if data.get('wait_observed') == wait_key and wait_key not in data.get('analyses', {}):
                result['items'] = [dict(origin=str(folder).removesuffix('.actions'), record=str(folder), scope='reconcile',
                    reason='Submitted user correction/question after existing wait: analyze relevance, preserve genuine waits',
                    revision=wait_key)]
                result['recovery'] = dict(key=wait_key, mode='analysis', user=latest.get('id'), latest_user=latest,
                    turns=data.get('turns', []), actions=actions)
            elif data.get('wait_observed') != wait_key:
                data['wait_observed'] = wait_key
                save(folder, data)
    # No capture means historical manual input cannot be ruled out.
    result['finished'] = bool(latest and result['status'] and not result['items'] and not result['missing'] and not actions
                              and not data.get('manual') and
                              all(s['state'] == 'done' for s in result['status']) and
                              any(s.get('worker') or s.get('plan') for s in result['status']))


def started(api, folder, recovery):
    if recovery['mode'] == 'analysis':
        data = read(api, folder)
        data.setdefault('analyses', {})[recovery['key']] = True
        save(folder, data)


def released(api, folder, flight, completed):
    if not completed or not flight.get('recovery'):
        return
    data = read(api, folder)
    recovery = flight['recovery']
    if recovery['mode'] == 'continue':
        data['normal'] = recovery['key']
    elif recovery['mode'] == 'analysis':
        turns = data.get('turns', [])
        data['foothold'] = turns[-1]['answer'] if turns else 'Analysis result unavailable; inspect owning session evidence.'
    save(folder, data)
