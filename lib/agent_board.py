"""Workspace-scoped, persistent agent coordination; never an execution authority."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import sqlite3
import uuid

import cockpit_actions as api
import plan_completion as plans
import worker_notifications


def identity(origin, worker=None):
    origin = worker_notifications.origin(api, origin)
    record = api.read(Path(origin))
    if worker:
        api.worker(origin, worker)
    return dict(id='worker:' + worker if worker else 'planner:' + hashlib.sha256(origin.encode()).hexdigest(),
                origin=origin, worker=worker, workspace=record['workspace'])


def agents(origin):
    workspace = identity(origin)['workspace']
    for path in sorted(Path(origin).parent.glob('*.json')):
        if api.read(path).get('workspace') != workspace:
            continue
        yield identity(str(path))
        for ref in sorted(Path(str(path) + '.workers').glob('*.json')):
            agent = identity(str(path), ref.stem)
            worker = api.worker(str(path), ref.stem)
            yield dict(agent, branch=worker['branch'], finalized=bool(worker.get('finalized')))


def database():
    return plans.state(create=False).parent / 'agent-board.sqlite3'


@contextmanager
def db():
    path = database()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY, workspace TEXT NOT NULL, sender TEXT NOT NULL,
                recipient TEXT NOT NULL, topic TEXT NOT NULL, body TEXT NOT NULL,
                reply_to TEXT, created TEXT NOT NULL, delivery TEXT NOT NULL DEFAULT 'pending'
                CHECK (delivery IN ('pending','sending','delivered')))""")
            conn.execute("CREATE INDEX IF NOT EXISTS board_inbox ON messages(workspace, recipient, delivery)")
            yield conn
    finally:
        conn.close()


def pending(origin, worker=None):
    if not database().exists():
        return []
    actor = identity(origin, worker)
    with db() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT * FROM messages WHERE workspace=? AND recipient=? AND delivery='pending' ORDER BY rowid LIMIT 20",
            (actor['workspace'], actor['id']))]


def transition(origin, ids, state, worker=None):
    if not ids:
        return
    actor = identity(origin, worker)
    previous = 'pending' if state == 'sending' else 'sending'
    with db() as conn:
        for message in ids:
            changed = conn.execute("UPDATE messages SET delivery=? WHERE id=? AND workspace=? AND recipient=? AND delivery=?",
                                   (state, message, actor['workspace'], actor['id'], previous)).rowcount
            if changed != 1:
                # Explicit inbox acknowledgement may precede transport completion.
                current = conn.execute("SELECT delivery FROM messages WHERE id=? AND workspace=? AND recipient=?",
                                       (message, actor['workspace'], actor['id'])).fetchone()
                if not (state == 'delivered' and current and current['delivery'] == 'delivered'):
                    raise ValueError('Board delivery changed: ' + message)


def tasks(origin):
    """Read the canonical Plan registry, not a second claim/approval ledger."""
    import task_dag
    owners = {agent['origin'] for agent in agents(origin)}
    graph = task_dag.Graph()
    result = []
    for path in sorted(plans.state(create=False).glob('*.json')):
        task = api.read(path)
        if task.get('continuation_origin') not in owners:
            continue
        progress = task.get('progress') or {}
        status = graph.status(task['id'], 'execution') if task['id'] in graph.members() else (
            dict(state='satisfied', reason='Completed') if task.get('completed') or task.get('merged') else
            dict(state='ready', reason='No task dependencies'))
        result.append(dict(id=task['id'], origin=task['continuation_origin'], repo=task.get('repo'),
                           description=task.get('description'), progress=progress, dependency=status,
                           launchable=(status['state'] == 'ready' and not task.get('completed') and not task.get('merged')
                                       and not task.get('binding') and not task.get('branches')
                                       and progress.get('actor') == 'coordinator' and progress.get('authorized') is True
                                       and progress.get('state') in ('pending', 'running')
                                       and progress.get('scope', 'execute') == 'execute'
                                       and graph.saved(task))))
    return result


def command(request):
    origin = api.origin(request)
    actor = identity(origin, request.get('worker'))
    op = request['op']
    if op == 'agents':
        return list(agents(origin))
    if op == 'tasks':
        return tasks(origin)
    with db() as conn:
        if op == 'post':
            recipient = request.get('to')
            if recipient == actor['id'] or recipient not in {a['id'] for a in agents(origin) if not a.get('finalized')}:
                raise ValueError('Select a different registered agent in this workspace')
            body, topic = request.get('body'), request.get('topic', '')
            if not isinstance(body, str) or not body.strip() or len(body) > 12000 or not isinstance(topic, str) or len(topic) > 200:
                raise ValueError('Message body must contain 1–12000 characters; topic at most 200')
            reply = request.get('reply_to')
            if reply and not conn.execute("SELECT 1 FROM messages WHERE workspace=? AND id=?", (actor['workspace'], reply)).fetchone():
                raise ValueError('Unknown reply in this workspace')
            item = dict(id=uuid.uuid4().hex, workspace=actor['workspace'], sender=actor['id'], recipient=recipient,
                        topic=topic, body=body, reply_to=reply, created=plans.timestamp(), delivery='pending')
            conn.execute("INSERT INTO messages VALUES (:id,:workspace,:sender,:recipient,:topic,:body,:reply_to,:created,:delivery)", item)
            return item
        if op in ('inbox', 'search'):
            term = request.get('query', '')
            if not isinstance(term, str):
                raise ValueError('Query must be text')
            clause, args = (" AND recipient=?", [actor['id']]) if op == 'inbox' else (
                " AND (instr(body,?)>0 OR instr(topic,?)>0)", [term, term])
            return [dict(row) for row in conn.execute(
                "SELECT * FROM messages WHERE workspace=?" + clause + " ORDER BY rowid DESC LIMIT 100",
                [actor['workspace'], *args])]
        if op == 'ack':
            # Explicit acknowledgement also reconciles an uncertain transport; never
            # auto-replay a sending message or turn an acknowledgement into approval.
            changed = conn.execute("UPDATE messages SET delivery='delivered' WHERE workspace=? AND recipient=? AND id=?",
                                   (actor['workspace'], actor['id'], request['id'])).rowcount
            if not changed:
                raise ValueError('Unknown inbox message')
            return True
    raise ValueError('Board operation must be agents, tasks, post, inbox, search or ack')
