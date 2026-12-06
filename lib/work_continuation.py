"""Read explicit assigned work and serialize in-flight continuation requests."""
import hashlib
import json
import time
import re
from pathlib import Path

import cockpit_actions
import plan_completion as plans
import plan_progress
import worker_notifications as notifications


def snapshot(api, name, selected=None, selected_plans=None, selected_questions=None):
    actions = []
    for path in sorted(Path(name + '.actions').glob('*.json')):
        item = api.read(path)
        if item['origin'] != name:
            raise ValueError('Action origin association changed')
        if item['status'] == 'open':
            actions.append(item)
    waiting = {a.get('worker') for a in actions if a.get('worker')}
    items, missing, status = [], [], []
    def observe(actor, state, reason, **identity):
        status.append(dict(actor=actor, state=state, reason=reason, **identity))
    def reconcile(task, reason, **identity):
        reason = 'Coordinator reconciliation required: ' + reason
        observe('coordinator', 'reconciliation', reason, plan=task['id'], **identity)
        missing.append(task['id'] + ': ' + reason)

    def task_wait(task, **identity):
        """Account for terminal/wait states without turning missing evidence into authority."""
        progress = task.get('progress') or {}
        if task.get('merged') or task.get('completed') or progress.get('state') == 'withdrawn':
            reason = ('Task completed or merged' if task.get('merged') or task.get('completed')
                      else progress.get('next', 'Explicitly withdrawn'))
            observe('none', 'done', reason, plan=task['id'], **identity)
            return True
        if progress.get('actor') == 'user':
            if not progress.get('actions') or not progress.get('origin'):
                reconcile(task, 'User wait lacks explicit action references', **identity)
            else:
                try:
                    value = plan_progress.progress(task)
                except ValueError as error:
                    reconcile(task, str(error), **identity)
                else:
                    observe('user', 'waiting', value['next'], plan=task['id'], **identity)
            return True
        if progress.get('state') == 'blocked' or progress.get('actor') == 'worker':
            if progress.get('actor') not in ('coordinator', 'worker') or not progress.get('next'):
                reconcile(task, 'Dependency wait needs a reason and responsible next actor', **identity)
            else:
                observe(progress['actor'], progress['state'], progress['next'], plan=task['id'], **identity)
            return True
        return False

    questions = Path(name + ".actions") / ".questions"
    for question in (api.read(questions) if questions.exists() else {}).values():
        if selected_questions is not None and question['id'] not in selected_questions:
            continue
        if question["origin"] != name:
            raise ValueError("Question origin association changed")
        if question["state"] == "done":
            continue
        if question["delivery"] != "delivered":
            observe("coordinator", "waiting", "Selected request delivery in flight or uncertain", question=question["id"])
            continue
        observe(question["actor"], question["state"], question["reason"], question=question["id"])
        if question["state"] == "pending" and question["actor"] == "coordinator":
            items.append(dict(question=question["id"], text=question["text"], scope="answer/investigate only",
                              progress=question))
    assigned = set()
    for ref in sorted(Path(name + '.workers').glob('*.json')):
        binding = api.read(ref)
        if selected is not None and binding['id'] not in selected:
            continue
        worker = api.read(Path(binding['repo']) / '.codex-tasks' / (binding['id'] + '.json'))
        identity = worker['id']
        assigned.update(plans.worker_plan_ids(worker))
        if identity != binding['id'] or worker.get('ocp_origin') != name:
            raise ValueError('Worker origin association changed')
        if worker.get('finalized'):
            observe('none', 'done', 'Finalized: ' + worker['finalized']['commit'], worker=identity)
            continue
        if identity in waiting:
            observe('user', 'waiting', 'Open Action Required', worker=identity)
            continue
        if (worker.get('report') or {}).get('state') == 'running':
            observe('worker', 'waiting', 'Worker running', worker=identity)
            continue
        tasks = []
        for task_id in plans.worker_plan_ids(worker):
            task = api.read(plans.record(task_id, create=False))
            if task.get('branch') != 'refs/heads/' + worker['branch'] or not task.get('binding'):
                raise ValueError('Plan worker binding changed')
            if not task.get('completed') and task_id not in plans.binding_ids(api.read(Path(task['binding']))):
                raise ValueError('Plan branch binding changed')
            tasks.append(task)
        def waiting_task(task):
            progress = task.get('progress') or {}
            return (task.get('completed') or task.get('merged') or
                    task.get('continuation_origin', name) != name or
                    progress.get('actor') == 'user' or progress.get('state') in ('blocked', 'withdrawn'))
        for task in tasks:
            progress = task.get('progress') or {}
            if not task_wait(task, worker=identity):
                observe(progress.get('actor', 'unknown'), progress.get('state', 'unknown'),
                        progress.get('next', progress.get('summary', 'No progress recorded')), plan=task['id'], worker=identity)
        if tasks and all(waiting_task(task) for task in tasks):
            continue
        if not tasks and any(not a.get('worker') for a in actions):
            observe('coordinator', 'blocked', 'Open action has no task/worker association', worker=identity)
            missing.append(identity + ': open action has no task/worker association')
            continue
        reviews = notifications.pending_reviews(worker)
        # Existing event delivery owns pending reports. Uncertain delivery must
        # never be retried by a different automatic message.
        if any(n['delivery'] != 'delivered' for n in notifications.review_reports(worker)):
            observe('coordinator', 'waiting', 'Notification pending or delivery uncertain', worker=identity)
            continue
        if reviews:
            observe('coordinator', 'actionable', 'Review delivered report', worker=identity)
            items.append(dict(worker=identity, repo=binding['repo'], reviews=[
                dict(id=n['id'], reported_at=n['report']['reported_at']) for n in reviews]))
            continue
        if (worker.get('report') or {}).get('state') not in ('completed', 'failed'):
            observe('coordinator', 'blocked', 'Worker state requires explicit review', worker=identity)
            continue
        if not tasks:
            progress = worker.get('coordinator_progress')
            if not progress:
                observe('coordinator', 'blocked', 'No explicit coordinator progress', worker=identity)
                missing.append(identity + ': no explicit coordinator progress')
            else:
                observe(progress['actor'], progress['state'], progress['next'], worker=identity)
                if progress['actor'] == 'coordinator' and progress['state'] in ('pending', 'running'):
                    items.append(dict(worker=identity, repo=binding['repo'], progress=progress))
        for task in tasks:
            task_id = task['id']
            if waiting_task(task):
                continue
            progress = task.get('progress')
            if not progress:
                missing.append(task_id + ': no explicit progress state')
                continue
            if progress['actor'] == 'coordinator' and progress['state'] in ('pending', 'running'):
                items.append(dict(worker=identity, repo=binding['repo'], plan=task_id, progress=progress,
                                  updated=(task.get('progress_history') or [None])[-1]))
    # Coordinator-only work has no worker registry entry. Only the explicit
    # progress attestation establishes its owner and authorized next step.
    for path in sorted(plans.state(create=False).glob('*.json')):
        task = api.read(path)
        if selected_plans is not None and task['id'] not in selected_plans:
            continue
        progress = task.get('progress') or {}
        if task['id'] in assigned:
            continue
        owner = task.get('continuation_origin')
        if owner and owner != name:
            continue
        if not owner:
            # Workspace is a visibility boundary, never evidence of ownership.
            # Truly ID-only records have no routable scope; expose only their ID.
            workspace = Path(api.read(Path(name))['workspace']).resolve()
            source = task.get('source')
            if source and Path(source).resolve().parent != workspace:
                continue
        if task_wait(task):
            continue
        if task.get('binding'):
            if task['id'] not in plans.binding_ids(api.read(Path(task['binding']))):
                raise ValueError('Plan branch binding changed')
            # A branch binding alone is not a worker assignment. Check the
            # authoritative original-root ledger, including other origins,
            # without adopting or executing any of their work.
            first = plans.git('worktree', 'list', '--porcelain', '-z', cwd=task['repo']).stdout.split('\0')[0]
            if not first.startswith('worktree '):
                raise ValueError('Original repository root unavailable')
            ledger = Path(first[len('worktree '):]) / '.codex-tasks'
            if any(task['id'] in plans.worker_plan_ids(api.read(ref)) for ref in ledger.glob('*.json')):
                observe('worker', 'waiting', 'Explicit worker association owns continuation; inspect its recorded origin', plan=task['id'])
                continue
        if not owner:
            reconcile(task, 'No continuation owner; verify exact ownership and authorization before recording progress')
            continue
        if (progress.get('authorized') is not True or progress.get('actor') != 'coordinator' or
                progress.get('state') not in ('pending', 'running')):
            reconcile(task, 'No explicit authorized coordinator next step')
            continue
        observe('coordinator', 'actionable', ('Reconcile only: ' if progress.get('scope') == 'reconcile' else '') + progress['next'], plan=task['id'])
        items.append(dict(plan=task['id'], progress=progress,
                          updated=(task.get('progress_history') or [None])[-1]))
    for item in items:
        if 'scope' in item.get('progress', {}):
            item['scope'] = item['progress']['scope']
        item['revision'] = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
    return dict(items=items, missing=missing, status=status)


def command(api, action, request):
    name = notifications.origin(api, request['origin'])
    import orchestrator_handoff as handoff
    recipient = notifications.origin(api, request.get('recipient', name))
    with handoff.locked(recipient):
        if action == 'continue-question':
            scopes = handoff.scopes(api, recipient, gate_actions=request.get('op') != 'delivered')
            scope = next((s for s in scopes if s['origin'] == name), None)
            if scope is None or (name != recipient and
                    (request.get('op') == 'start' or request.get('id') not in scope.get('questions', []))):
                raise ValueError('Conversation is not the active question recipient')
        elif recipient != name:
            raise ValueError('Continuation reservations belong to the recipient origin')
        return recipient_command(api, action, request, name, handoff)


def recipient_command(api, action, request, name, handoff):
    # Queued reservations expire safely: a stale editor must successfully start
    # its exact token before submitting. Sending/uncertain requests never expire.
    with cockpit_actions.locked(name) as folder:
        if action == 'continue-question':
            path = folder / '.questions'
            questions = api.read(path) if path.exists() else {}
            identity = request.get('id', '')
            if not re.fullmatch('[0-9a-f]{32}', identity):
                raise ValueError('Question requires an exact ID')
            previous = questions.get(identity)
            op = request['op']
            if op == 'start':
                if previous:
                    raise ValueError('Question already submitted; inspect delivery before retrying')
                text = request.get('text')
                if not isinstance(text, str) or not text.strip():
                    raise ValueError('Question requires selected text')
                value = dict(id=identity, origin=name, text=text, state='sending', delivery='sending', actor='coordinator',
                             reason='Selected request delivery in flight or uncertain', scope='answer/investigate only')
            else:
                if not previous or previous['origin'] != name:
                    raise ValueError('Unknown question for this origin')
                value = dict(previous)
                if op == 'delivered':
                    value['delivery'] = 'delivered'
                    if value['state'] == 'sending':
                        value.update(state='pending', reason='Selected question awaiting an answer')
                elif op == 'update':
                    state, actor, reason = request.get('state'), request.get('actor'), request.get('reason')
                    if state not in ('pending', 'blocked', 'done') or actor not in ('coordinator', 'user', 'none'):
                        raise ValueError('Invalid question state/actor')
                    if (state == 'pending' and actor != 'coordinator') or ((state == 'done') != (actor == 'none')):
                        raise ValueError('Invalid question state/actor')
                    if not isinstance(reason, str) or not reason.strip():
                        raise ValueError('Question update requires answer outcome or block reason')
                    value.update(state=state, actor=actor, reason=reason)
                else:
                    raise ValueError('Invalid question operation')
            questions[identity] = value
            cockpit_actions.save(path, questions)
            return value
        path = folder / '.continuations'
        flight = api.read(path) if path.exists() else None
        # The old revision list cannot prove whether a send happened. Do not
        # silently reinterpret it as a safely abandoned queued reservation.
        if isinstance(flight, list):
            return dict(items=[], status=[], missing=['Legacy continuation attempts require inspection']) if action == 'continue' else False
        now = time.time()
        if flight and flight['state'] == 'queued' and flight['expires'] <= now:
            flight = None
        token = request.get('token')
        owns = bool(flight and token and flight['token'] == token)
        if action == 'continue-release':
            if owns:
                cockpit_actions.save(path, None)
            return owns
        result = dict(items=[], missing=[], status=[])
        for scope in handoff.scopes(api, name):
            part = snapshot(api, scope['origin'], scope['workers'], scope.get('coordinator_plans'),
                            None if scope['origin'] == name else scope.get('questions', []))
            result['items'].extend(dict(item, origin=scope['origin']) for item in part['items'])
            result['status'].extend(dict(item, origin=scope['origin']) for item in part['status'])
            result['missing'].extend(part['missing'])
        expected = request.get('revisions', [])
        valid = bool(owns and expected == flight['revisions'] and
                     any(i['revision'] in expected for i in result['items']))
        if action == 'continue-check':
            return owns and flight['state'] == 'queued' and valid
        if action == 'continue-start':
            if not owns or flight['state'] != 'queued' or not valid:
                return False
            flight['state'] = 'sending'
            cockpit_actions.save(path, flight)
            return True
        if action == 'continue-claim':
            current = [i['revision'] for i in result['items']]
            if flight or not token or not expected or current != expected:
                return False
            cockpit_actions.save(path, dict(token=token, state='queued', revisions=current, expires=now + 120))
            return True
        if flight:
            result['status'].append(dict(origin=name, actor='coordinator', state='waiting', reason='Continuation ' + flight['state']))
            result['items'] = []
            if flight['state'] == 'sending':
                result['missing'].append('Continuation delivery is in flight or uncertain; inspect the owning conversation')
        return result
