"""Explicit progress in existing plan records; editor-owned, disposable projection."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

import cockpit_actions
import plan_completion as plans

STATES = ('pending', 'running', 'needs-decision', 'needs-verification', 'blocked', 'withdrawn')
PROJECTION = re.compile(r'^(  Progress: .*?) <!-- agent-progress:(\{.*\}) -->$')


def answered(data):
    value = data.get('answer_outcome')
    if value is None:
        return False
    if (not isinstance(value, dict) or value.get('research_only') is not True or
            value.get('origin') != data.get('continuation_origin') or not value.get('origin') or
            any(data.get(key) for key in ('branches', 'binding', 'branch', 'bound_ids', 'merged', 'completed')) or
            any(not isinstance(value.get(key), str) or not value[key].strip() for key in ('answer', 'evidence'))):
        raise ValueError('Invalid read-only answer outcome; inspect original authorization and response evidence')
    return True


def answer_outcome(request):
    """Explicit coordinator attestation; never a Git completion or archive receipt."""
    with plans.locked():
        path = plans.record(request['id'], create=False)
        data = json.loads(path.read_text())
        import task_dag
        if data.get('dag_parent') or data['id'] in task_dag.Graph().children:
            raise ValueError('Expanded DAG tasks require verified child finalization')
        owner = cockpit_actions.origin(request)
        if owner != data.get('continuation_origin'):
            raise ValueError('Answer outcome requires the existing exact continuation owner')
        if any(data.get(key) for key in ('branches', 'binding', 'branch', 'bound_ids', 'merged', 'completed')):
            raise ValueError('Answer outcome cannot finish implementation or finalized tasks')
        previous = data.get('progress') or {}
        if previous.get('authorized') is not True or previous.get('actor') != 'coordinator':
            raise ValueError('Answer outcome requires existing explicit coordinator authorization')
        value = dict(origin=owner, research_only=request.get('research_only'),
                     answer=request.get('answer'), evidence=request.get('evidence'))
        data['answer_outcome'] = value
        answered(data)
        history = data.setdefault('answer_history', [])
        if not history or history[-1]['outcome'] != value:
            history.append(dict(at=plans.timestamp(), outcome=value))
        plans.write(path, data)
        return data


def close_research(request):
    """Attest an explicit user closure of one answered, unbound investigation.

    The owning editor supplies current content and the existing archive retry
    protocol. Never fall back to disk when that editor is unavailable.
    """
    if (request.get('no_development') is not True or not request.get('origin') or
            not isinstance(request.get('user_request'), str) or not request['user_request'].strip()):
        raise ValueError('Research closure requires explicit no-development approval and the exact user request/origin')
    with plans.locked():
        path = plans.record(request['id'], create=False)
        data = json.loads(path.read_text())
        import task_dag
        if data.get('dag_parent') or data['id'] in task_dag.Graph().children:
            raise ValueError('Expanded DAG tasks require verified child finalization')
        owner = cockpit_actions.origin(request)
        if data.get('id') != request['id'] or (data.get('continuation_origin') not in (None, owner)):
            raise ValueError('Research closure requires the exact plan ID and existing continuation owner')
        if any(data.get(key) for key in ('branches', 'binding', 'branch', 'bound_ids', 'merged', 'receipt', 'pr')):
            raise ValueError('Research closure cannot archive Git-bound tasks; use existing finalization')
        closure = dict(origin=owner, no_development=True, user_request=request['user_request'])
        question_id = request.get('question')
        if question_id is not None:
            questions = cockpit_actions.read(Path(owner + '.actions') / '.questions')
            question = questions.get(question_id, {})
            if (question.get('id') != question_id or question.get('origin') != owner or
                    data['id'] not in question.get('plan_targets', []) or
                    question.get('scope') != 'answer/investigate only' or
                    question.get('state') != 'done' or question.get('actor') != 'none' or
                    question.get('delivery') != 'delivered' or not question.get('reason')):
                raise ValueError('Research closure requires the exact answered selected question and plan ID')
            closure['question'] = question_id

        if data.get('completed'):
            if data.get('research_closure') != closure:
                raise ValueError('Task already completed with different closure evidence')
            return dict(id=data['id'], completed=True)
        if question_id is None:
            if owner != data.get('continuation_origin') or not answered(data):
                raise ValueError('Research closure requires an explicit read-only answer outcome and owner')
            previous = data.get('progress') or {}
            if previous.get('authorized') is not True or previous.get('actor') != 'coordinator':
                raise ValueError('Research closure requires existing explicit coordinator authorization')
        if not data.get('server') or not Path(data['server']).exists():
            raise ValueError('Research closure: owning editor unavailable; reopen/reselect the task and retry; plan untouched')
        expression = "luaeval(\"require('agent_config_plan').close_research(_A)\", " + json.dumps(json.dumps(data)) + ')'
        result = subprocess.run(['nvim', '--server', data['server'], '--remote-expr', expression],
                                capture_output=True, text=True, timeout=15)
        if result.returncode or result.stdout.strip() != 'ok':
            raise ValueError('Research editor completion failed; retry close-research: ' + result.stdout + result.stderr)
        data['research_closure'] = closure
        data['completed'] = True
        # Retain the answer in history; completed records no longer project an
        # answer-only state or qualify for resuming the investigation.
        data.pop('answer_outcome', None)
        plans.write(path, data)
        return dict(id=data['id'], completed=True)


def progress(data):
    if data.get('completed') and data.get('research_closure'):
        return dict(state='done', actor='none', summary=data['research_closure']['user_request'], next='None', actions=[])
    value = dict(data['progress'])
    if answered(data):
        return dict(state='answered', actor='none', summary=data['answer_outcome']['answer'], next='None', actions=[])
    if data.get('completed'):
        return dict(state='done', actor='none', summary=value['summary'], next='None', actions=[])
    actions = value.get('actions', [])
    if value['actor'] == 'user':
        available = {a['id']: a for a in cockpit_actions.command(dict(op='list', origin=value['origin']))}
        selected = []
        for identity in actions:
            if identity not in available:
                raise ValueError('Progress action is no longer open; update progress: ' + identity)
            action = available[identity]
            if action.get('worker'):
                worker = cockpit_actions.worker(value['origin'], action['worker'])
                plans.worker_task(data, worker)
                if not set(plans.worker_plan_ids(worker)).intersection(data.get('bound_ids', [data['id']])):
                    raise ValueError('Action worker belongs to a different plan task')
            selected.append(action)
        category = {'needs-decision': 'decision', 'needs-verification': 'verification'}.get(value['state'])
        if category and any(a['category'] != category for a in selected):
            raise ValueError('Progress state and Action Required category differ')
        value['next'] = ' / '.join(a['request'] for a in selected)
    return value


def set_progress(request):
    with plans.locked():
        path = plans.record(request['id'])
        data = json.loads(path.read_text())
        if data.get('merged') or data.get('completed'):
            raise ValueError('Finalization owns completed task state')
        if data.get('answer_outcome'):
            if request.get('authorized') is not True:
                raise ValueError('Resuming answered research requires explicit authorization')
            data.pop('answer_outcome')
        value = {key: request[key] for key in ('state', 'actor', 'summary')}
        if value['state'] not in STATES or value['actor'] not in ('coordinator', 'worker', 'user', 'none'):
            raise ValueError('Invalid progress state or next actor')
        if (value['state'] == 'withdrawn') != (value['actor'] == 'none'):
            raise ValueError('Withdrawal requires state withdrawn and actor none')
        summary = value['summary']
        if not isinstance(summary, str) or not summary.strip() or any(c in summary for c in '\r\n\0'):
            raise ValueError('Progress summary must be a nonempty single line')
        actions = request.get('actions', [])
        if not isinstance(actions, list) or any(not isinstance(a, str) for a in actions) or len(set(actions)) != len(actions):
            raise ValueError('actions must be distinct existing action IDs')
        if value['actor'] == 'user':
            if value['state'] not in ('needs-decision', 'needs-verification', 'blocked') or not actions:
                raise ValueError('User waiting requires real open actions and a waiting state')
            value.update(actions=actions, origin=cockpit_actions.origin(request))
        else:
            if actions or value['state'] in ('needs-decision', 'needs-verification'):
                raise ValueError('User decision/verification requires user actor and existing actions')
            next_action = request.get('next')
            if not isinstance(next_action, str) or not next_action.strip() or any(c in next_action for c in '\r\n\0'):
                raise ValueError('Describe the next coordinator/worker action on one line')
            value.update(actions=[], next=next_action)
        if 'authorized' in request:
            if value['actor'] != 'coordinator' or request['authorized'] is not True:
                raise ValueError('Continuation authorization requires the coordinator actor and literal true')
            # An explicit attestation for this next step, never inferred from prose.
            if not request.get('origin'):
                raise ValueError('Continuation authorization requires an explicit origin')
            owner = cockpit_actions.origin(dict(origin=request['origin']))
            if data.get('continuation_origin', owner) != owner:
                raise ValueError('Continuation owner cannot be transferred by progress')
            data['continuation_origin'] = owner
            value['authorized'] = True
        previous = data.get('progress')
        previous_fields = previous if isinstance(previous, dict) else {}
        scope = request.get('scope', previous_fields.get('scope'))
        if 'scope' in request and request.get('authorized') is not True:
            raise ValueError('Explicit continuation scope requires authorization')
        if 'scope' in request and scope not in ('reconcile', 'execute'):
            raise ValueError('Invalid continuation scope')
        if scope is not None:
            if scope == 'reconcile' and previous_fields.get('state') == 'withdrawn' and request.get('authorized'):
                raise ValueError('Reconciliation cannot revive a withdrawn task')
            # Scope survives blocked/wait updates; omission never upgrades an
            # inspection assignment into authority to execute the original task.
            value['scope'] = scope
        data['progress'] = value
        progress(data)  # Validate against authoritative action records before saving.
        history = data.setdefault('progress_history', [])
        if not history or previous != value:
            if previous is not None and (not history or history[-1]['progress'] != previous):
                history.append(dict(at=None, progress=previous))
            history.append(dict(at=plans.timestamp(), progress=value))
        plans.write(path, data)
        return data


def render(data):
    value = progress(data)
    # Requests can contain commands/newlines; keep one Markdown-owned line.
    visible = '  Progress: ' + value['state'] + ' — ' + value['summary'] + '; Next: ' + value['actor'] + ' — ' + value['next']
    visible = visible.replace('<!--', '&lt;!--').replace('-->', '--&gt;')
    visible = '<br>'.join(visible.splitlines())
    metadata = dict(id=data['id'], state=value['state'], actor=value['actor'], actions=value['actions'],
                    text=hashlib.sha256(visible.encode()).hexdigest())
    return visible + ' <!-- agent-progress:' + json.dumps(metadata, separators=(',', ':')) + ' -->'


def project(request):
    data = json.loads(plans.record(request['id']).read_text())
    text = request['plan']
    if not data.get('progress'):
        return text  # Legacy ID-only tasks convey no inferred progress.
    lines = text.splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if (plans.MARKER.search(line.rstrip('\r\n')) and
               plans.MARKER.search(line.rstrip('\r\n'))[1] == data['id'])]
    if len(matches) != 1 or not plans.ITEM.match(lines[matches[0]]):
        raise ValueError('Expected exactly one matching plan task bullet')
    start = matches[0]
    end = plans.subtree(lines, start)
    owned = [i for i in range(start + 1, end) if '<!-- agent-progress:' in lines[i]]
    if len(owned) > 1:
        raise ValueError('Duplicate progress projection; preserve and reconcile edits')
    newline = '\r\n' if lines[start].endswith('\r\n') else '\n'
    rendered = render(data) + newline
    if owned:
        match = PROJECTION.fullmatch(lines[owned[0]].rstrip('\r\n'))
        old = json.loads(match[2]) if match else {}
        if old.get('id') != data['id'] or old.get('text') != hashlib.sha256(match[1].encode()).hexdigest():
            raise ValueError('Progress projection was edited; preserve and reconcile edits')
        lines[owned[0]] = rendered
    else:
        if not lines[start].endswith('\n'):
            lines[start] += newline
        lines.insert(start + 1, rendered)
    return ''.join(lines)


def update(request):
    data = answer_outcome(request) if request.get("operation") == "answer-outcome" else set_progress(request)
    if data.get('dag_parent'):
        return dict(id=data['id'], progress=progress(data))
    if not data.get('server') or not Path(data['server']).exists():
        raise ValueError('Progress recorded; owning editor unavailable. Reopen/reselect this task and retry; plan untouched')
    expression = "luaeval(\"require('agent_config_plan').progress(_A)\", " + json.dumps(json.dumps(data)) + ')'
    result = subprocess.run(['nvim', '--server', data['server'], '--remote-expr', expression],
                            capture_output=True, text=True, timeout=15)
    if result.returncode or result.stdout.strip() != 'ok':
        raise ValueError('Progress recorded; editor projection failed: ' + result.stdout + result.stderr)
    return dict(id=data['id'], progress=progress(data))
