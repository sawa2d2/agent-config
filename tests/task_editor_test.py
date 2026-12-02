"""Human command entry points and editor preservation in isolated Git fixtures."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

bin_dir = Path(__file__).resolve().parents[1] / 'bin'
with tempfile.TemporaryDirectory() as name:
    root = Path(name)
    def run(command, *args, ok=True, env=None):
        result = subprocess.run([str(bin_dir / command), *args], cwd=root,
                                env=env, capture_output=True)
        assert (result.returncode == 0) == ok, (args, result.stderr)
        return result.stdout
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    assert run('backlog') == b''
    run('agent-backlog', 'show', ok=False)
    one = run('backlog', 'add', 'First').decode().strip()
    two = run('backlog', 'add', 'Second').decode().strip()
    run('backlog', 'select', one)
    original = run('handoff')
    assert original == run('agent-backlog', 'show', one)
    assert b'First' in run('backlog') and b'Second' in run('backlog')
    editor = root / 'editor with spaces.py'
    editor.write_text('''import json, pathlib, subprocess, sys
mode, note = sys.argv[1], pathlib.Path(sys.argv[2])
if mode == 'noop':
    sys.exit(0)
header, body = note.read_bytes().split(b'\\n', 1)
meta = json.loads(header[5:-4])
meta['title'] = 'Edited title'
if mode == 'invalid':
    meta['status'] = 'invalid'
if mode == 'git':
    meta['git'] = {'head': 'invented'}
note.write_bytes(('<!-- ' + json.dumps(meta) + ' -->\\n').encode() + b'# Goal\\nHuman prose\\n')
if mode == 'conflict':
    note.write_bytes(note.read_bytes() + b'Concurrent edit')
    subprocess.run([sys.argv[3], 'complete', sys.argv[4]], check=True)
if mode == 'failed':
    sys.exit(7)
''')
    def edit(command, mode, *ids, ok=True):
        env = dict(os.environ, EDITOR=shlex.join([sys.executable, str(editor), mode]))
        if mode == 'conflict':
            # Extra arguments follow the editor's filename, via a wrapper.
            wrapper = root / 'conflict.py'
            wrapper.write_text('import subprocess, sys\nsubprocess.run(' + repr(
                [sys.executable, str(editor), mode]) + ' + [sys.argv[1], ' + repr(str(bin_dir / 'agent-backlog')) + ', ' + repr(one) + '], check=True)\n')
            env['EDITOR'] = shlex.join([sys.executable, str(wrapper)])
        return run(command, 'edit', *ids, ok=ok, env=env)
    edit('handoff', 'noop')
    assert run('handoff') == original
    assert not list((root / '.agent-tasks').glob('.edit-*'))
    edit('backlog', 'normal', two)
    assert run('handoff') == original  # Explicit ID does not change selection.
    assert b'Human prose' in run('agent-backlog', 'show', two)
    assert b'Edited title' in run('backlog')
    edit('handoff', 'normal')
    saved = run('handoff')
    assert b'Human prose' in saved
    assert 'git' not in json.loads(saved.splitlines()[0][5:-4])
    run('agent-backlog', 'check', one, ok=False)
    for mode in ('failed', 'invalid', 'git'):
        edit('handoff', mode, ok=False)
        assert run('handoff') == saved
    edit('handoff', 'conflict', ok=False)
    assert b'"status": "done"' in run('handoff')
    assert len(list((root / '.agent-tasks').glob('.edit-*'))) == 4
    # Editing does not claim a new Git snapshot, even after the checkout changes.
    subprocess.run([str(bin_dir / 'agent-backlog'), 'save', one], cwd=root,
                   input=b'Prior handoff', check=True)
    recorded = json.loads(run('handoff').splitlines()[0][5:-4])['git']
    (root / 'new-change').write_text('unfinished')
    edit('handoff', 'normal')
    assert json.loads(run('handoff').splitlines()[0][5:-4])['git'] == recorded
    run('agent-backlog', 'check', one, ok=False)
    # Recovery files do not become tasks or appear in summaries.
    assert len(run('backlog').splitlines()) == 2
# The human commands bootstrap blank notes or import one legacy file, while
# machine-facing reads and existing unbound tasks keep explicit selection.
for command, args in (('backlog', []), ('handoff', []),
                      ('backlog', ['edit']), ('handoff', ['edit'])):
    for with_legacy in (False, True):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            legacy = root / '.backlog.md'
            if with_legacy:
                legacy.write_bytes(b'Old prose\xff')
            assert run('agent-backlog', 'list') == b''
            assert not (root / '.agent-tasks').exists()
            env = dict(os.environ, EDITOR='true')
            output = run(command, *args, env=env)
            selected = run('agent-backlog', 'selected').decode().strip()
            if not with_legacy and command == 'backlog' and not args:
                assert not selected and not (root / '.agent-tasks').exists()
                continue
            assert selected
            body = run('handoff').split(b'\n', 1)[1]
            assert body == (b'Old prose\xff' if with_legacy else b'')
            if with_legacy:
                assert legacy.read_bytes() == b'Old prose\xff'
            run(command, *args, env=env)
            assert len(run('backlog').splitlines()) == 1
            run('agent-backlog', 'check', ok=False)  # No invented Git snapshot.
            (root / '.git/agent-task').unlink()
            run('handoff', ok=False)  # An existing note is not silently selected.

with tempfile.TemporaryDirectory() as name:
    root = Path(name) / 'original'
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    subprocess.run(['git', '-C', str(root), '-c', 'user.name=Test', '-c',
                    'user.email=test@example.com', 'commit', '-qm', 'initial', '--allow-empty'], check=True)
    linked = Path(name) / 'linked'
    subprocess.run(['git', '-C', str(root), 'worktree', 'add', '-qb', 'linked', str(linked)], check=True)
    (root / '.backlog.md').write_bytes(b'Original backlog')
    (linked / '.agent-handoff.md').write_bytes(b'Local handoff')
    result = subprocess.run([str(bin_dir / 'handoff')], cwd=linked, capture_output=True)
    assert result.returncode == 1 and b'multiple legacy notes' in result.stderr
    assert not (root / '.agent-tasks').exists()
    assert not (linked / '.agent-tasks').exists()
    (linked / '.agent-handoff.md').unlink()
    result = subprocess.run([str(bin_dir / 'handoff')], cwd=linked, capture_output=True)
    assert result.returncode == 0 and result.stdout.endswith(b'Original backlog')
    assert (root / '.agent-tasks').is_dir() and not (linked / '.agent-tasks').exists()
    assert run('agent-backlog', 'selected') == b''  # Selection belongs to caller.
    assert (root / '.backlog.md').read_bytes() == b'Original backlog'

print('PASS: bootstrap, automatic import, display, editor arguments, explicit selection, no-op, failure and concurrent-write recovery')
