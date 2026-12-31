"""Human-only persisted rollout rendering; never a prompt/history provider."""
import hashlib
import json
from pathlib import Path
import re
from delegate_registry import valid_key

LIMIT = 2 * 1024 * 1024
THREAD_ID = r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'


def binding(environ):
    thread = environ.get('CODEX_THREAD_ID', '')
    if not re.fullmatch(THREAD_ID, thread):
        return None
    return dict(id=thread, home=str(Path(environ.get('CODEX_HOME') or Path.home() / '.codex').resolve()))


def render(task):
    lines = ['Persisted worker log (human only).',
             'Only saved user/assistant messages and tool activity; no internal reasoning.',
             'Tool output may be truncated by Codex. Unpersisted terminal output is unavailable.']
    session = task.get('codex_session')
    if not session:
        return lines + ['Unavailable: no explicit worker Codex session binding.']
    thread = session['id']
    if not re.fullmatch(THREAD_ID, thread):
        return lines + ['Unavailable: invalid session binding.']
    home = Path(session['home'])
    paths = [*home.glob(f'sessions/*/*/*/rollout-*-{thread}.jsonl'),
             *home.glob(f'archived_sessions/rollout-*-{thread}.jsonl')]
    if len(paths) != 1:
        return lines + ['Unavailable: bound rollout missing or ambiguous.']
    try:
        with paths[0].open('rb') as stream:
            meta = json.loads(stream.readline())
            payload = meta.get('payload', {})
            cwd = Path(payload.get('cwd', '')).resolve()
            worktree = Path(task['worktree']).resolve()
            if (meta.get('type') != 'session_meta' or payload.get('id') != thread or
                    not (cwd == worktree or worktree in cwd.parents)):
                return lines + ['Unavailable: session metadata does not match bound worker.']
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - LIMIT))
            if size > LIMIT:
                stream.readline()
                lines.append('Viewer truncated: showing the last 2 MiB of persisted records.')
            raw = stream.read()
    except (OSError, ValueError) as error:
        return lines + [f'Unavailable: {error}']
    lines += [f'Session: {thread}', f'Source: {paths[0]}', '']
    for record in raw.splitlines(keepends=True):
        if not record.endswith(b'\n'):
            lines.append('[Incomplete trailing record; waiting for the next refresh.]')
            break
        try:
            item = json.loads(record)
        except ValueError:
            lines.append('[Malformed persisted record omitted.]')
            continue
        p = item.get('payload', {})
        if item.get('type') != 'response_item':
            continue
        kind = p.get('type')
        text = None
        if kind == 'message' and p.get('role') in ('user', 'assistant') and p.get('channel') not in ('analysis', 'justify', 'confidence'):
            parts = []
            for part in p.get('content', []):
                if part.get('type') in ('input_text', 'output_text', 'text'):
                    parts.append(part.get('text', ''))
                else:
                    parts.append('[Non-text content omitted]')
            text = '\n'.join(parts)
            label = p['role']
        elif kind in ('function_call', 'custom_tool_call'):
            label = f"tool {p.get('name', '')} ({p.get('call_id', '')})"
            text = p.get('arguments', p.get('input', ''))
        elif kind in ('function_call_output', 'custom_tool_call_output'):
            label = f"tool result ({p.get('call_id', '')})"
            text = p.get('output', '')
        if text is not None:
            if not isinstance(text, str):
                text = json.dumps(text, ensure_ascii=False)
            lines += [f"[{item.get('timestamp', '')}] {label}", *text.splitlines(), '']
    return lines


def origin(api, name):
    path = Path(name)
    if not path.is_absolute():
        raise ValueError('OCP origin must be an absolute identity file')
    identity = api.read(path)
    if not isinstance(identity, dict) or any(not isinstance(identity.get(k), str) or not identity[k]
                                           for k in ('workspace', 'adapter', 'session')):
        raise ValueError('Invalid OCP origin identity')
    return str(path.resolve())


def inherited_origin(api, environ):
    # The ACP process supplies workspace/adapter; Codex supplies its exact parent
    # session to tool subprocesses. No model prompt or newest-session lookup.
    directory = environ.get('AGENT_CONFIG_OCP_ORIGINS')
    if not directory:
        return None
    identity = [environ['AGENT_CONFIG_OCP_WORKSPACE'], environ['AGENT_CONFIG_OCP_ADAPTER'],
                environ.get('CODEX_THREAD_ID', '')]
    if identity[1] != 'codex' or not re.fullmatch(THREAD_ID, identity[2]):
        raise ValueError('OCP delegation has no exact Codex conversation identity; use --ocp-origin')
    key = hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    return origin(api, str(Path(directory) / (key + '.json')))


def register(api, name, root, task_id):
    directory = Path(name + '.workers')
    api.no_symlink(directory)
    directory.mkdir(mode=0o700, exist_ok=True)
    api.replace(directory / (task_id + '.json'), dict(repo=str(root), id=task_id))


def conversation(api, name):
    name = origin(api, name)
    lines = ['Worker logs (human only; refresh every 3 seconds).']
    for ref in sorted(Path(name + '.workers').glob('*.json')):
        binding = api.read(ref)
        if not valid_key(binding['id']):
            raise ValueError('Invalid worker task binding')
        task = api.read(Path(binding['repo']) / '.codex-tasks' / (binding['id'] + '.json'))
        if task.get('ocp_origin') != name or task['id'] != binding['id']:
            raise ValueError('Worker origin association changed')
        lines += ['', task['branch'] + ' [' + (task.get('report') or {}).get('state', 'unreported') + ']',
                  'Task: ' + task['id'], *render(task)]
    if len(lines) == 1:
        lines.append('Unavailable: no workers explicitly associated with this conversation.')
    return lines


def owns_acp_process(lease, processes):
    import os
    acp = lease.get('acp_pid')
    if not acp or processes.get(acp, (None, None))[1] != lease.get('processes', {}).get(str(acp)):
        return False
    pid = os.getpid()
    seen = set()
    while pid in processes and pid not in seen and pid != acp:
        seen.add(pid)
        pid = processes[pid][0]
    return pid == acp


def validate_plan_kickoff(name, targets):
    """Enforce only the selection attached to this caller's live execution lease.

    An origin's historical selection is not current-turn authorization. In
    particular, independent chat, continuations and legacy editors have no such proof.
    """
    if not name:
        return
    import orchestrator_handoff
    import work_continuation
    lease = orchestrator_handoff.read_execution(name)
    if not lease or not lease.get('plan_targets'):
        return
    processes = work_continuation.process_evidence()
    if not owns_acp_process(lease, processes):
        return  # An explicit origin alone cannot identify the caller's turn.
    import task_dag
    if not targets or not all(task_dag.selected_by(i, lease['plan_targets'], name) for i in targets):
        raise ValueError('Selected plan kickoff requires --plan-task from the current submitted selection: '
                         + ', '.join(lease['plan_targets']) + '; no worker launched')
