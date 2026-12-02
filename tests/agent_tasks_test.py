"""Real Git fixtures for shared notes, selection, safe import and permission boundaries."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys

cli, base = sys.argv[1], Path(sys.argv[2])


def run(cwd, *args, ok=True, data=None):
    result = subprocess.run(args, cwd=cwd, input=data, capture_output=True)
    assert (result.returncode == 0) == ok, (args, result.returncode, result.stderr)
    return result.stdout


def task(cwd, *args, **kwargs):
    return run(cwd, cli, *args, **kwargs)


def fixture(name, separate=False):
    root = base / name
    root.mkdir()
    args = ['git', 'init', '-q', '-b', 'main']
    if separate:
        args += ['--separate-git-dir', str(base / (name + ' metadata'))]
    run(root, *args)
    run(root, 'git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
        'commit', '-qm', 'initial', '--allow-empty')
    linked = base / (name + ' linked')
    run(root, 'git', 'worktree', 'add', '-qb', 'feature', str(linked))
    return root, linked


root, linked = fixture('original with spaces False')
notes = root / '.agent-tasks'
assert task(linked, 'root').strip() == os.fsencode(notes)
assert task(root, 'list') == b'' and task(linked, 'selected') == b''
assert not notes.exists()
task(root, 'path', ok=False)
one = task(root, 'add', 'First task').decode().strip()
two = task(linked, 'add', 'Second task').decode().strip()
task(root, 'select', one)
task(linked, 'select', two)
assert task(root, 'selected').decode().strip() == one
assert task(linked, 'selected').decode().strip() == two
task(linked, 'select', one[:5], ok=False)
assert task(root, 'list') == task(linked, 'list')
assert not (linked / '.agent-tasks').exists()
# No remote is configured: saving needs no successful commit or push.
body = b'# Goal\nBroader task\n# State\nCommit/push blocked\n# Checks\nUnrun\n# Next steps\nSecond segment\n'
task(linked, 'save', two, data=body)
saved = task(root, 'show', two)
assert saved.split(b'\n', 1)[1] == body
assert json.loads(saved.splitlines()[0][5:-4])['git']['branch'] == 'feature'
task(linked, 'check', two)
(linked / 'change').write_text('unfinished')
task(linked, 'check', two, ok=False)
task(linked, 'save', two, data=body)
task(linked, 'check', two)
assert b'\topen\tSecond task' in task(root, 'list')
task(root, 'complete', two)
assert task(root, 'show', two).split(b'\n', 1)[1] == body
task(root, 'reopen', two)
# Large invalid UTF-8 bodies are not decoded or loaded for list summaries.
with (notes / (one + '.md')).open('ab') as out:
    out.write(b'\xff' * 2_000_000)
assert b'First task' in task(root, 'list')
# Import byte-for-byte without guessing checklist/prose or removing the source.
for owner, filename in ((root, '.backlog.md'), (linked, '.agent-handoff.md')):
    source = owner / filename
    legacy = b'# Existing prose\r\n- [ ] a\r\n- [x] b\nUser text\xff'
    source.write_bytes(legacy)
    imported = task(linked, 'migrate', str(source), 'Legacy').decode().strip()
    assert task(root, 'show', imported).split(b'\n', 1)[1] == legacy
    assert source.read_bytes() == legacy
    assert task(root, 'migrate', str(source), 'Legacy').decode().strip() == imported
    task(root, 'check', imported, ok=False)
assert task(linked, 'selected').decode().strip() == two
# Shared locking serializes creation and exclusion updates.
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    ids = list(pool.map(lambda i: task(root if i % 2 else linked, 'add', f'Concurrent {i}'), range(20)))
assert len(set(ids)) == 20
exclude = root / '.git/info/exclude'
assert exclude.read_bytes().splitlines().count(b'/.agent-tasks/') == 1
assert run(root, 'git', 'check-ignore', '.agent-tasks/x').strip() == b'.agent-tasks/x'
# Tracked storage anywhere blocks all mutations; never untrack it automatically.
tracked = linked / '.agent-tasks'
tracked.mkdir()
(tracked / 'user.md').write_text('user data')
run(linked, 'git', 'add', '-f', '.agent-tasks/user.md')
task(root, 'add', 'blocked', ok=False)
run(linked, 'git', 'reset', '-q', '--', '.agent-tasks')
# Symlink storage/selection never redirects writes.
binding = root / '.git/agent-task'
binding.unlink()
binding.symlink_to(root / 'user-data')
(root / 'user-data').write_text('keep')
task(root, 'select', one, ok=False)
assert (root / 'user-data').read_text() == 'keep'
binding.unlink()
task(root, 'select', one)
assert os.geteuid() != 0, 'permission fixture requires unprivileged user'
notes.chmod(0o555)
try:
    task(linked, 'save', two, data=b'blocked', ok=False)
    assert task(root, 'show', two).split(b'\n', 1)[1] == body
finally:
    notes.chmod(0o755)
# Removing a linked worktree leaves all shared notes, readable by ID.
run(root, 'git', 'worktree', 'remove', '--force', str(linked))
assert task(root, 'show', two).split(b'\n', 1)[1] == body
task(root, 'check', two, ok=False)
# Recreate fixture path for installer/discovery checks in the shell test.
run(root, 'git', 'worktree', 'add', '-q', str(linked), 'feature')
assert task(linked, 'selected') == b''
for cwd in fixture('separate', separate=True):
    task(cwd, 'add', 'ambiguous original root', ok=False)
bare = base / 'bare.git'
run(base, 'git', 'init', '--bare', '-q', str(bare))
task(bare, 'add', 'bare', ok=False)
task(base, 'root', ok=False)
# An unborn repository can still save a handoff before any commit succeeds.
unborn = base / 'unborn'
unborn.mkdir()
run(unborn, 'git', 'init', '-q')
new = task(unborn, 'add', 'Before first commit').decode().strip()
task(unborn, 'save', new, data=b'# State\nNo commit yet\n')
assert b'(unborn)' in task(unborn, 'show', new)
print('PASS: shared task notes and explicit legacy migration')
