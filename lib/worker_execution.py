"""Exact worker transport evidence shared by human replies and continuation."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import uuid

import delegate_startup
import worker_log


ROUTE_FIELDS = ('branch', 'worktree', 'plan_tasks', 'codex_session', 'pane', 'pane_pid', 'tmux_server')


class LifecyclePending(ValueError):
    """The bound rollout has no complete lifecycle evidence in its current tail."""


def transferred(worker):
    return (worker.get('execution') or {}).get('owner') == 'worker'


def processes():
    from work_continuation import process_evidence
    return process_evidence()


def acknowledgment(worker, repo, session):
    if not session or (worker.get('codex_session') and worker['codex_session'] != session):
        raise ValueError('Worker acknowledgment requires its exact immutable Codex thread')
    pid = delegate_startup.agent_process(worker['pane'], 'codex')
    current = processes()
    ancestor = os.getpid()
    while ancestor in current and ancestor != pid:
        ancestor = current[ancestor][0]
    if not pid or ancestor != pid:
        raise ValueError('Acknowledgment must run inside the assigned worker Codex process')
    route = {key: worker.get(key) for key in ROUTE_FIELDS}
    route.update(repo=str(repo), codex_session=session,
                 process=dict(pid=pid, started=current[pid][1]))
    candidate = dict(worker, codex_session=session, execution=dict(owner='worker', route=route))
    evidence(candidate)
    return route


def reacknowledgment(worker, repo, session):
    """A resumed native Worker may replace only its dead process identity."""
    old = worker['execution']['route']
    process = old['process']
    if processes().get(process['pid'], (None, None))[1] == process['started']:
        raise ValueError('Recorded Worker process still exists; no replacement permitted')
    route = acknowledgment(worker, repo, session)
    if any(route[key] != value for key, value in old.items() if key != 'process'):
        raise ValueError('Recovery changed the immutable Worker route; no replacement permitted')
    # The report environment alone is not independent proof of a resumed thread.
    argv = shlex.split(subprocess.check_output(
        ['ps', '-p', str(route['process']['pid']), '-o', 'args='], text=True))
    if 'resume' not in argv or argv[argv.index('resume') + 1:][:1] != [session['id']]:
        raise ValueError('Native Worker process does not prove resume of the exact recorded thread')
    return route


def evidence(worker):
    """Missing/disconnected/uncertain is an error, never an idle result."""
    route = worker['execution']['route']
    if any(worker.get(key) != route.get(key) for key in ROUTE_FIELDS):
        raise ValueError('Worker execution identity changed; inspect the exact stored route')
    registry = Path(worker['ocp_origin'] + '.workers') / (worker['id'] + '.json')
    registered = json.loads(registry.read_text())
    if registered != dict(id=worker['id'], repo=route['repo']):
        raise ValueError('Worker repository registry changed; no send permitted')
    def git(directory, *args):
        return subprocess.check_output(['git', '-C', directory, *args], text=True).strip()
    if (git(route['repo'], 'rev-parse', '--path-format=absolute', '--git-common-dir') !=
            git(route['worktree'], 'rev-parse', '--path-format=absolute', '--git-common-dir')
            or git(route['worktree'], 'symbolic-ref', '--short', 'HEAD') != route['branch']):
        raise ValueError('Worker Git repository or branch binding changed; no send permitted')
    pane = route['pane']
    if not re.fullmatch(r'%[0-9]+', pane or ''):
        raise ValueError('Worker pane identity is unavailable')
    observed = delegate_startup.tmux('display-message', '-p', '-t', pane,
        '#{pid}\t#{@codex_delegate_task}\t#{pane_pid}\t#{pane_dead}')
    if observed.split('\t') != [str(route['tmux_server']), worker['id'], str(route['pane_pid']), '0']:
        raise ValueError('Worker tmux identity mismatch; no send permitted')
    process = route['process']
    current = processes()
    if current.get(process['pid'], (None, None))[1] != process['started']:
        session = route['codex_session']
        command = 'CODEX_HOME=' + shlex.quote(session['home']) + ' codex resume ' + shlex.quote(session['id'])
        raise ValueError('Worker process missing or replaced; inspect pane ' + pane +
            ' and resume only in the recorded worktree ' + route['worktree'] + ': ' + command +
            '. Then the resumed Worker must report --report ' + worker['id'] +
            ' running --ack-worker-ownership --summary "Resumed exact Worker". '
            'No send or uncertain delivery is replayed; a changed pane requires explicit recovery diagnosis.')
    if delegate_startup.agent_process(pane, 'codex') != process['pid']:
        raise ValueError('Worker process ownership changed; no send permitted')
    path, size, records = history(route)
    for record in reversed(records):
        payload = record.get('payload', {})
        if record.get('type') == 'event_msg' and payload.get('type') in ('task_started', 'task_complete', 'turn_aborted'):
            if not payload.get('turn_id'):
                raise ValueError('Worker lifecycle lacks an exact turn ID')
            return dict(state='busy' if payload['type'] == 'task_started' else 'idle',
                        turn=payload['turn_id'], lifecycle=payload['type'], path=str(path), offset=size)
    raise LifecyclePending('Worker lifecycle is unknown; no send permitted')


def history(route):
    session = route['codex_session']
    if not re.fullmatch(worker_log.THREAD_ID, session['id']):
        raise ValueError('Worker thread identity is invalid')
    paths = list(Path(session['home']).glob('sessions/*/*/*/rollout-*-' + session['id'] + '.jsonl'))
    if len(paths) != 1:
        raise ValueError('Worker thread lifecycle is missing or ambiguous')
    with paths[0].open('rb') as stream:
        first = json.loads(stream.readline())
        meta = first.get('payload', {})
        cwd, worktree = Path(meta['cwd']).resolve(), Path(route['worktree']).resolve()
        if (first.get('type') != 'session_meta' or meta.get('id') != session['id']
                or not (cwd == worktree or worktree in cwd.parents)):
            raise ValueError('Worker thread metadata disagrees with execution identity')
        stream.seek(0, 2)
        size = stream.tell()
        stream.seek(max(0, size - worker_log.LIMIT))
        if size > worker_log.LIMIT:
            stream.readline()
        records = []
        for raw in stream.read().splitlines(keepends=True):
            if not raw.endswith(b'\n'):
                raise LifecyclePending('Worker lifecycle write is incomplete; wait for exact evidence')
            records.append(json.loads(raw))
    return paths[0], size, records


def delivered_turn_finished(observed, reservation):
    """Require the exact submitted token and its terminal lifecycle, not paste success."""
    if observed['state'] != 'idle' or observed['offset'] <= reservation['offset']:
        return False
    seen = False
    with Path(observed['path']).open('rb') as stream:
        stream.seek(reservation['offset'])
        for raw in stream:
            if not raw.endswith(b'\n'):
                return False
            record = json.loads(raw)
            payload = record.get('payload', {})
            if record.get('type') == 'response_item' and payload.get('role') == 'user':
                seen = reservation['token'] in json.dumps(payload.get('content', []))
            if (seen and record.get('type') == 'event_msg' and payload.get('type') in ('task_complete', 'turn_aborted')
                    and payload.get('turn_id') == observed['turn']):
                return True
    return False


def send(worker, text):
    observed = evidence(worker)
    if observed['state'] != 'idle':
        raise ValueError('Exact worker is busy; input was not sent')
    route = worker['execution']['route']
    buffer = 'worker-send-' + uuid.uuid4().hex
    delegate_startup.tmux('load-buffer', '-b', buffer, '-', input=text)
    try:
        if evidence(worker)['state'] != 'idle':
            raise ValueError('Worker became busy before transport; input was not sent')
        # Recheck tmux ownership at the actual paste/Enter boundary too.
        condition = '#{&&:#{==:#{pid},' + str(route['tmux_server']) + '},#{&&:#{==:#{@codex_delegate_task},' + worker['id'] + '},#{==:#{pane_pid},' + str(route['pane_pid']) + '}}}'
        result = delegate_startup.tmux('if-shell', '-F', '-t', route['pane'], condition,
            'paste-buffer -p -r -t ' + route['pane'] + ' -b ' + buffer +
            ' ; send-keys -t ' + route['pane'] + ' Enter ; display-message -p sent',
            'display-message -p identity-changed')
        if result != 'sent':
            raise ValueError('Worker identity changed at transport boundary; delivery uncertain')
    finally:
        delegate_startup.tmux('delete-buffer', '-b', buffer)
    return observed
