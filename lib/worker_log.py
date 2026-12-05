"""Human-only persisted rollout rendering; never a prompt/history provider."""
import json
from pathlib import Path
import re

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
