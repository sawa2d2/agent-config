"""Read one exact Bob ACP root task; never select a task by recency.

Bob 2.1.0 session/new returns taskState.rootTaskId. Its tasks.costs.cost is
cumulative Bobcoins (including subagents); assistant _meta.spend.contextTokens
is the last request's context, not a current occupancy or a session token total.
Neither is an account balance. See docs/markdown-delegation.md.
"""
import json
import math
import os
from pathlib import Path
import sqlite3


def measured(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def read(request):
    session, workspace = request['session'], request['workspace']
    if not isinstance(session, str) or not session or not isinstance(workspace, str) or not workspace:
        raise ValueError('Bob usage requires an exact session and workspace')
    result = dict(session=session)
    directory = 'dev-db' if os.environ.get('NODE_ENV') == 'development' else 'db'
    path = Path.home() / '.bob' / directory / 'bob.db'
    if not path.is_file():
        return result
    try:
        db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1)
        try:
            db.execute('BEGIN')
            task = db.execute('SELECT parent_id, project_id, costs FROM tasks WHERE id = ?', (session,)).fetchone()
            if not task or task[0] is not None or task[1] not in (workspace, f"file:{workspace}"):
                return result
            costs = json.loads(task[2] or '{}')
            if isinstance(costs, dict) and measured(costs.get('cost')):
                result['cost'] = dict(amount=costs['cost'], currency='Bobcoins')
            message = db.execute("SELECT data FROM messages WHERE task_id = ? AND role = 'assistant' "
                                 'ORDER BY created_at DESC, rowid DESC LIMIT 1', (session,)).fetchone()
            if message:
                data = json.loads(message[0])
                meta = data.get('_meta') if isinstance(data, dict) else None
                spend = meta.get('spend') if isinstance(meta, dict) else None
                if isinstance(spend, dict) and measured(spend.get('contextTokens')):
                    result['used'] = spend['contextTokens']
            return result
        finally:
            db.close()
    except sqlite3.Error as error:
        raise ValueError('Cannot read Bob usage: ' + str(error)) from error
