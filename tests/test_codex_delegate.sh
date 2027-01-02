#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap '[[ $? == 0 ]] || tail -c 1200 "$tmp/fixture.log" >&2 || true; rm -rf -- "$tmp"' EXIT
export HOME="$tmp/home"
unset CODEX_HOME
mkdir -p "$HOME/.codex"
printf 'model = "test"\n' > "$HOME/.codex/config.toml"
python3 - "$root" "$tmp" <<'PY'
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys

root, base = map(Path, sys.argv[1:])
cli = str(root / 'bin/codex-delegate')
fake = base / 'fake'
fake.mkdir()
# No real Codex or tmux process is started. Real Git worktrees exercise root
# resolution, branch results and reports across linked/deleted worktrees.
stub = fake / 'stub'
stub.write_text('''#!/usr/bin/env python3
import json, os
from pathlib import Path
import subprocess, sys, uuid
base = Path(os.environ['TEST_ROOT'])
name = Path(sys.argv[0]).name
a = sys.argv[1:]
if name == 'gwt-path':
    if os.environ.get('FAIL_GWT'):
        print('fixture worktree creation failed', file=sys.stderr)
        sys.exit(1)
    assert a[0] == '-b'
    directory = base / os.environ.get('TEST_TREES', 'worktrees with spaces') / a[1]
    subprocess.run(['git', 'worktree', 'add', '-qb', a[1], str(directory)], check=True)
    print(directory)
elif name == 'ps':
    if 'pid=,ppid=,lstart=' in a:
        subprocess.run(['/bin/ps', *a], check=True)
        sys.exit(0)
    print('100 1 bash bash')
    pid = (base / 'worker.pid').read_text()
    print(pid + ' 100 codex codex')
elif name == 'codex':
    if a == ['app-server']:
        for line in sys.stdin:
            message = json.loads(line)
            if message['method'] == 'initialize':
                print(json.dumps({'id': 1, 'result': {}}), flush=True)
            elif message['method'] == 'config/value/write':
                assert message['params']['value'] == 'trusted'
                assert message['params']['mergeStrategy'] == 'replace'
                if os.environ.get('FAIL_TRUST'):
                    print(json.dumps({'id': 2, 'error': {'message': 'fixture trust denied'}}), flush=True)
                else:
                    with (base / 'trust.log').open('a') as f:
                        f.write(json.dumps(message['params']) + '\\n')
                    print(json.dumps({'id': 2, 'result': {'status': 'ok'}}), flush=True)
        sys.exit(0)
    (base / 'codex.args').write_text(json.dumps(a))
    if os.environ.get('AUTO_REPORT') and not os.environ.get('NO_REPORT') and 'Delegated Git Worker:' in a[-1]:
        task = json.loads(a[-1].split('Delegated Git Worker: ')[-1].splitlines()[0])['branch']
        (base / 'worker.pid').write_text(str(os.getpid()))
        assert os.environ['CODEX_THREAD_ID']
        if os.environ.get('EXPECTED_PLAN_ID'):
            import hashlib
            common = Path(subprocess.check_output(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], text=True).strip())
            branch = subprocess.check_output(['git', 'symbolic-ref', 'HEAD'], text=True).strip()
            binding = common / ('plan-task-' + hashlib.sha256(branch.encode()).hexdigest() + '.json')
            assert json.loads(binding.read_text())['id'] == os.environ['EXPECTED_PLAN_ID']
        ack = []
        if os.environ.get('OWNED'):
            import time
            (base / 'worker.pid').write_text(str(os.getpid()))
            thread = os.environ['CODEX_THREAD_ID']
            folder = Path.home() / '.codex/sessions/2026/12/01'
            folder.mkdir(parents=True, exist_ok=True)
            (folder / ('rollout-test-' + thread + '.jsonl')).write_text(
                json.dumps(dict(type='session_meta', payload=dict(id=thread, cwd=os.getcwd()))) + '\\n' +
                json.dumps(dict(type='event_msg', payload=dict(type='task_started', turn_id='one'))) + '\\n')
            ack = ['--ack-worker-ownership']
        subprocess.run([os.environ['TEST_CLI'], '--report', task,
                        os.environ.get('WORKER_REPORT', 'running'), '--summary', 'Fixture worker acknowledged',
                        '--checks', 'fixture startup', *ack], check=True)
else:
    with (base / 'tmux.log').open('a') as f: f.write(json.dumps(a) + '\\n')
    if os.environ.get('FAIL_TMUX') == a[0]:
        print(os.environ.get('TMUX_ERROR', 'fixture permission denied'), file=sys.stderr)
        sys.exit(1)
    if a[0] == 'display-message':
        if a[-1] == '#{session_id}':
            if os.environ.get('TIMEOUT_SESSION'):
                import time
                time.sleep(6)
            if a[a.index('-t') + 1] == '$99': sys.exit(1)
            print('$42' if a[a.index('-t') + 1] == '$42' else os.environ.get('CURRENT_SESSION', '$7'))
        elif a[-1] == '#{session_id} #{pid}': print(os.environ.get('CURRENT_SESSION', '$7') + ' 123')
        elif a[-1] == '#{pid}':
            if os.environ.get('TIMEOUT_PID'):
                import time
                time.sleep(6)
            print('123')
        elif a[-1] == '#{window_id}': print('@1')
        elif a[-1] == '#{pane_pid}': print('100')
        elif a[-1] == '#{pane_dead}': print(os.environ.get('DEAD', '0'))
        else:
            pane = a[a.index('-t') + 1]
            token = (base / ('pane-' + pane)).read_text()
            if '#{pane_pid}' in a[-1]:
                print('123\\t' + token + '\\t100\\t0')
                sys.exit(0)
            print(os.environ.get('SERVER', '123') + '\\t' + token + '\\t' + os.environ.get('DEAD', '0'))
    elif a[0] in ('new-window', 'split-window'):
        directory = str(Path(a[a.index('-c') + 1]).resolve())
        root_result = subprocess.run(['git', '-C', directory, 'rev-parse', '--show-toplevel'], capture_output=True, text=True)
        trusted = {directory, root_result.stdout.strip()} if root_result.returncode == 0 else {directory}
        assert any(json.loads(line)['keyPath'] in {'projects.' + json.dumps(p, ensure_ascii=False) + '.trust_level' for p in trusted}
                   for line in (base / 'trust.log').read_text().splitlines())
        pane = '%' + str(uuid.uuid4().int)
        (base / ('dir-' + pane)).write_text(a[a.index('-c') + 1])
        if '--socket' in a:
            assert Path(a[-4]).name == 'agent-attach'
        else:
            receiver = [sys.executable, a[-2], '--exec-file', a[-1]]
            subprocess.Popen(receiver, cwd=directory, env=dict(os.environ, AUTO_REPORT='1'),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(pane)
    elif a[0] == 'set-option' and a[-2] == '@codex_delegate_task':
        (base / ('pane-' + a[a.index('-t') + 1])).write_text(a[-1])
''')
stub.chmod(0o755)
(fake / 'codex-acp').symlink_to(root / 'tests/fixture-worker-acp')
def turn():
    return json.loads((base / 'turns').read_text().splitlines()[-1])
for name in ('gwt-path', 'tmux', 'codex', 'ps'):
    (fake / name).symlink_to(stub)
env = dict(os.environ, AGENT_CONFIG_ACP_WORKER_MODEL='codex', PATH=str(fake) + ':' + os.environ['PATH'], TEST_ROOT=str(base), TEST_CLI=cli, TMUX='fake,123,0', TMUX_PANE='%1')
env['AGENT_CONFIG_ACP_PLANNER_MODEL'] = 'claude:planner-only'
primary = base / 'original $(touch injected) with spaces'
primary.mkdir()

def run(*args, cwd=primary, ok=True, extra=None):
    result = subprocess.run(args, cwd=cwd, env=env | (extra or {}), text=True, capture_output=True)
    assert (result.returncode == 0) == ok, (args, result.returncode, result.stdout, result.stderr)
    return result

def git(*args, cwd=primary):
    return run('git', *args, cwd=cwd).stdout.strip()

def call(*args, cwd=primary, ok=True, extra=None):
    return run(cli, *args, cwd=cwd, ok=ok, extra=extra)

def listing(cwd=primary):
    return json.loads(call('--list', cwd=cwd).stdout)

def status(task, **kw):
    return json.loads(call('--status', task['branch'], **kw).stdout)

def launch(branch, prompt='Task', *options, cwd=primary, **kw):
    before = {t['created_at'] for t in listing(cwd) if 'created_at' in t}
    result = call(*options, branch, prompt, cwd=cwd, **kw)
    if kw.get('ok', True):
        assert 'launch input sent' in result.stdout and 'verified worker startup' in result.stdout
    tasks = [t for t in listing(cwd) if t.get('created_at') and t['created_at'] not in before]
    assert len(tasks) == 1
    return tasks[0]

def report(task, state, *options, ok=True, cwd=None):
    return call('--report', task['branch'], state, *options, cwd=cwd or task['worktree'], ok=ok,
                extra=dict(CODEX_THREAD_ID=task['codex_session']['id']))

git('init', '-qb', 'main')
git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'initial', '--allow-empty')
config = (Path(env['HOME']) / '.codex/config.toml').read_bytes()
assert listing() == []
assert not (primary / '.codex-tasks').exists()
assert not (primary / '.git/codex-delegate.lock').exists()
call('feat/no-prompt', ok=False)
call('--pane', 'feat/outside', 'x', extra={'TMUX': ''}, ok=False)
call('-m', ok=False)
call('--report', '../../evil', 'running', '--summary', 'x', ok=False)
call('--user-request', 'original', '--task-description', 'derived', 'feat/ambiguous', 'Task', ok=False)
call('--task-description', ' ', 'feat/empty-description', 'Task', ok=False)
call('--user-request', 'original', '--list', ok=False)
assert not (base / 'worktrees with spaces').exists()

backlog = str(root / 'bin/agent-backlog')
note_id = run(backlog, 'add', 'Shared handoff').stdout.strip()
run(backlog, 'select', note_id)
note = Path(run(backlog, 'path').stdout.strip())
seen = primary / '.seen-branches.txt'
seen.write_bytes(b'feat/handoff-longer')
# Normal branch operations must never parse unrelated or historical records.
unrelated = primary / '.codex-tasks/unrelated.json'
unrelated.parent.mkdir(exist_ok=True)
unrelated.write_text('not JSON')
call('feat/handoff')
current = status(dict(branch='feat/handoff'))
report(current, 'running', '--summary', 'Direct lookup')
unrelated.unlink()
assert seen.read_bytes() == b'feat/handoff-longer\nfeat/handoff\n'
first = listing()[0]
assert turn()['mode'] == 'agent-full-access' and turn()['model'] is None
assert turn()['prompt'].startswith(f'Use the takeover skill for task {note_id}; verify Git state before continuing.')
worker = Path(first['worktree'])
assert run(root / 'bin/agent-list', cwd=worker).stdout.splitlines()[1].split()[:2] == [first['branch'], 'codex']
assert note.is_file()
assert run(backlog, 'selected', cwd=worker).stdout.strip() == note_id
assert first['launch'] == 'verified' and first['report']['state'] == 'running'
assert first['session'] == '$7' and first['tmux_server'] == '123'
assert status(first)['pane_observation'].startswith('present')
assert status(first, extra={'DEAD': '1'})['pane_observation'] == 'dead'
assert status(first, extra={'SERVER': '456'})['pane_observation'] == 'identity-mismatch'
# Pane reuse cannot masquerade as the original worker.
marker = base / ('pane-' + first['pane'])
marker.write_text('different-task')
assert status(first)['pane_observation'] == 'identity-mismatch'
marker.unlink()
assert status(first)['pane_observation'] == 'inaccessible'
denied = status(first, extra={'FAIL_TMUX': 'display-message', 'TMUX_ERROR': 'Operation not permitted'})
assert denied['pane_observation'] == 'inaccessible'
assert denied['pane_observation_error'] == 'Operation not permitted'

# Shell quoting, -m aliases, handoff prompt and wrapper argument compatibility.
prompt = "fix the build; $(touch injected) `touch injected2` 'quotes'\nsecond line\r\n日本語 \\n literal\n"
prompt += "\t\x1b[31m\x7f\\end"
model = "model;$(touch injected3) with spaces"
ocp_origin = base / 'origin.json'
ocp_origin.write_text(json.dumps(dict(workspace=str(base), adapter='codex', session='orchestrator')))
env['AGENT_CONFIG_ACP_WORKER_MODEL'] = 'codex:worker-default'
spec = base / 'requirements.json'
spec.write_text(json.dumps(dict(history=dict(requirement='Display history', expected='Shows the latest entry'))))
second = launch('feat/quote;literal', prompt, '-m', model, '--spec', str(spec), '--ocp-origin', str(ocp_origin), '--evaluation-owner', 'planner', '--orchestration-reason', 'Planner compares evidence across workers', '--user-request', '履歴を読みやすくしてほしい', cwd=worker)
assert second['user_request'] == '履歴を読みやすくしてほしい'
assert second['task_description'] is None
assert second['ocp_origin'] == str(ocp_origin)
assert second['orchestration'] == dict(mode='managed', evaluation_owner='planner', reason='Planner compares evidence across workers')
assert second['execution_policy'] == 'planner' and not second.get('execution')
assert not first.get('orchestration') and not first.get('execution')
reference = json.loads(Path(str(ocp_origin) + '.workers', second['id'] + '.json').read_text())
assert reference == dict(repo=str(primary), id=second['id'])
commands = [json.loads(line) for line in (base / 'tmux.log').read_text().splitlines()]
assert ['set-option', '-p', '-t', second['pane'], '@codex_delegate_planner_origin', str(ocp_origin)] in commands
assert not any(a[:4] == ['set-option', '-p', '-t', first['pane']] and a[-2] == '@codex_delegate_planner_origin' for a in commands)
permissions = ['--sandbox', 'danger-full-access', '--ask-for-approval', 'never']
assert turn()['model'] == model and turn()['mode'] == 'agent-full-access'
worker_text = turn()['prompt']
assert worker_text.startswith(prompt)
assert second['spec'] in worker_text
assert json.loads(Path(second['spec']).read_text())['requirements'] == json.loads(spec.read_text())
assert '--report ' + shlex.quote(second['branch']) in worker_text
report_line = next(line.strip() for line in worker_text.splitlines()
                   if ' running --summary ' in line)
report_args = shlex.split(report_line)
assert report_args[:4] == [cli, '--report', second['branch'], 'running']
run(*report_args[:4], '--summary', 'Reporting without installed PATH launcher', cwd=second['worktree'],
    extra=dict(CODEX_THREAD_ID=second['codex_session']['id']))
assert status(second)['report']['summary'] == 'Reporting without installed PATH launcher'
assert 'do not ask for conversational confirmation again' in worker_text
assert 'report any denial without bypassing it' in worker_text
assert not any(primary.glob('injected*'))
third = launch('feat/model', '--status is a literal prompt', '--model', 'gpt-6-luna',
               '--task-description', '委譲記録の説明を保持する')
assert third['task_description'] == '委譲記録の説明を保持する'
assert third['user_request'] is None
assert turn()['model'] == 'gpt-6-luna'

# The intended wrapper refreshes only the isolated HOME; repeated launches
# preserve the already installed configuration.
config = (Path(env['HOME']) / '.codex/config.toml').read_bytes()
launch('feat/no-settings')
assert turn()['model'] == 'worker-default'
assert (Path(env['HOME']) / '.codex/config.toml').read_bytes() == config

summary = "Done; $(touch injected)\nDetails with 'quotes'"
report(first, 'running', '--summary', 'Started')
report(first, 'needs-input', '--summary', 'Need decision')
assert status(first)['report']['state'] == 'needs-input'
report(first, 'completed', '--summary', summary, '--checks', 'fixture checks: passed', '--commit', git('rev-parse', 'HEAD', cwd=worker))
completed = status(first)
assert completed['report']['summary'] == summary
assert all(completed['reported_commits_on_branch'].values())
assert status(second)['report']['state'] == 'running'
snapshot = (primary / '.codex-tasks' / (first['id'] + '.json')).read_bytes()
for args in [('bogus', '--summary', 'x'), ('failed', '--summary', 'x'),
             ('running', '--summary', ' '), ('completed', '--summary', 'x', '--checks', ' '),
             ('running', '--summary', 'x', '--commit', 'HEAD'),
             ('running', '--summary', 'x', '--commit', 'a' * 40)]:
    report(first, *args, ok=False)
report(first, 'running', '--summary', 'wrong worker', cwd=second['worktree'], ok=False)
assert (primary / '.codex-tasks' / (first['id'] + '.json')).read_bytes() == snapshot
report(third, 'failed', '--summary', 'Cannot proceed', '--checks', 'Not run: fixture dependency missing')

# A worker cannot report after switching away from its assigned branch.
git('switch', '-qc', 'feat/wrong', cwd=second['worktree'])
report(second, 'running', '--summary', 'wrong branch', ok=False)
git('switch', '-q', second['branch'], cwd=second['worktree'])
# Independent reports/launches cannot lose another task's writes.
with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
    futures = [pool.submit(report, second if i % 2 else third, 'running', '--summary', str(i)) for i in range(12)]
    for future in futures: future.result()
assert status(second)['report'] and status(third)['report']
# Nested cwd resolves the same original root, and reads do not touch state/exclude/lock.
nested = worker / 'nested dir'; nested.mkdir()
assert listing(nested) == listing()
shared_files = [primary / '.git/info/exclude', primary / '.git/codex-delegate.lock', *sorted((primary / '.codex-tasks').glob('*.json'))]
before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in shared_files]
call('--list', cwd=nested)
status(first, cwd=nested)
assert before == [(p.read_bytes(), p.stat().st_mtime_ns) for p in shared_files]
assert git('check-ignore', '.codex-tasks/test') == '.codex-tasks/test'
assert not (worker / '.codex-tasks').exists()

# Stored completion survives worker deletion and missing tmux. Git refs are
# independently inspected, including missing branches and nonancestor commits.
git('worktree', 'remove', '--force', str(worker))
(fake / 'tmux').rename(fake / 'tmux.off')
# A minimal PATH proves stored reads do not require a tmux installation.
minimal = base / 'minimal-bin'; minimal.mkdir()
for tool in ('python3', 'git'):
    (minimal / tool).symlink_to(shutil.which(tool))
no_tmux = dict(PATH=str(minimal))
assert json.loads(call('--list', extra=no_tmux).stdout)
assert status(first, extra=no_tmux)['report']['state'] == 'completed'
assert not status(first)['worktree_exists']
git('branch', '-D', first['branch'])
assert status(first)['branch_head'] is None
assert not all(status(first)['reported_commits_on_branch'].values())
(fake / 'tmux.off').rename(fake / 'tmux')

seen_before = seen.read_bytes()
# Partial failure retains identifiable state and moved handoff, never cleanup.
tmux_before = (base / 'tmux.log').read_bytes()
failed = launch('feat/fail-trust', extra={'FAIL_TRUST': '1'}, ok=False)
assert failed['launch'] == 'failed' and failed['pane'] is None and Path(failed['worktree']).is_dir()
assert 'fixture trust denied' in failed['launch_error']
assert (base / 'tmux.log').read_bytes() == tmux_before
failed = launch('feat/fail-window', extra={'FAIL_TMUX': 'new-window'}, ok=False)
assert failed['launch'] == 'failed' and failed['pane'] is None and Path(failed['worktree']).is_dir()
(primary / '.agent-handoff.md').write_text('retained on failure')
for uncertain in (first, failed):
    path = primary / '.codex-tasks' / (uncertain['id'] + '.json')
    snapshot_before = path.read_bytes(), (base / 'tmux.log').read_bytes()
    call('--retry', uncertain['branch'], ok=False)
    assert snapshot_before == (path.read_bytes(), (base / 'tmux.log').read_bytes())
failed = launch('feat/fail-send', extra={'FAIL_TMUX': 'set-option'}, ok=False)
assert failed['launch'] == 'failed' and failed['pane']
assert (primary / '.agent-handoff.md').read_text() == 'retained on failure'
assert run(backlog, 'selected', cwd=failed['worktree']).stdout.strip() == ''
failed = launch('feat/fail-gwt', extra={'FAIL_GWT': '1'}, ok=False)
assert failed['launch'] == 'failed' and failed['worktree'] is None
assert 'fixture worktree creation failed' in failed['launch_error']
assert seen.read_bytes() == seen_before
# A prompt whose full worker instructions exceed MAX_ARG_STRLEN is rejected
# before task state, worktree or window exist.
before, tmux_before = listing(), (base / 'tmux.log').read_bytes()
result = call('feat/oversized', 'x' * 130000, ok=False)
assert 'MAX_ARG_STRLEN' in result.stderr, result.stderr
assert listing() == before and (base / 'tmux.log').read_bytes() == tmux_before
assert not (base / 'worktrees with spaces' / 'feat/oversized').exists()

# Missing task, symlink storage and tracked storage fail explicitly.
call('--status', 'a' * 32, ok=False)
state = primary / '.codex-tasks'
state.rename(primary / 'saved-tasks')
state.symlink_to(primary / 'saved-tasks', target_is_directory=True)
call('--list', ok=False)
state.unlink(); (primary / 'saved-tasks').rename(state)
git('add', '-f', '.codex-tasks')
report(second, 'running', '--summary', 'must fail', ok=False)
git('reset', '-q', '--', '.codex-tasks')
tracked_worker_state = Path(second['worktree']) / '.codex-tasks'
tracked_worker_state.mkdir()
(tracked_worker_state / 'tracked').write_text('preserve')
git('add', '-f', '.codex-tasks', cwd=second['worktree'])
report(third, 'running', '--summary', 'tracked in linked worker', ok=False)
git('reset', '-q', '--', '.codex-tasks', cwd=second['worktree'])
# Ordinary filesystem denial gives approval guidance; this is not a live sandbox test.
assert os.geteuid() != 0
lock = primary / '.git/codex-delegate.lock'
lock.chmod(0o400)
try:
    result = report(second, 'running', '--summary', 'denied', ok=False)
    assert 'Report the denied operation' in result.stderr
finally:
    lock.chmod(0o600)

# Unsupported roots never acquire state.
for separate in (False, True):
    directory = base / ('unsupported ' + str(separate)); directory.mkdir()
    if separate:
        git('init', '-q', '--separate-git-dir', str(base / 'separate metadata'), cwd=directory)
    else:
        git('init', '--bare', '-q', cwd=directory)
    call('--list', cwd=directory, ok=False)
    assert not (directory / '.codex-tasks').exists()
# Explicit selection isolates every mutation from the originating repository.
target = base / 'target repo with spaces'; target.mkdir()
git('init', '-qb', 'main', cwd=target)
(target / 'target-only').write_text('target commit')
git('add', 'target-only', cwd=target)
git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'target', cwd=target)
target_head = git('rev-parse', 'HEAD', cwd=target)
(primary / '.agent-handoff.md').write_text('origin must retain this note')

def snapshot(directory):
    return {str(p.relative_to(directory)): (p.read_bytes(), p.stat().st_mtime_ns)
            if p.is_file() else None for p in directory.rglob('*')}

origin_before = snapshot(primary)
target_before = snapshot(target)
assert json.loads(call('--repo', str(target), '--list').stdout) == []
assert snapshot(target) == target_before
# Missing, empty, file, non-Git and unsupported paths fail before any writes.
nonrepo = base / 'not a repository'; nonrepo.mkdir()
invalid_paths = ['', str(base / 'missing repo'), str(target / 'target-only'),
                 str(nonrepo), str(base / 'unsupported False'), str(base / 'unsupported True')]
tmux_before = (base / 'tmux.log').read_bytes()
for path in invalid_paths:
    for operation in [('feat/invalid-repo', 'Task'), ('--list',),
                      ('--status', second['branch']),
                      ('--report', second['branch'], 'running', '--summary', 'invalid')]:
        call('--repo', path, *operation, ok=False)
call('--repo', ok=False)
call('--repo=', 'feat/empty-repo', 'Task', ok=False)
assert (base / 'tmux.log').read_bytes() == tmux_before
assert snapshot(target) == target_before
assert not any(nonrepo.iterdir())

# A note in the origin cannot satisfy a missing target handoff.
call('--repo', str(target), 'feat/target-missing-note', ok=False)
assert snapshot(target) == target_before
target_id = run(backlog, 'add', 'Target handoff', cwd=target).stdout.strip()
run(backlog, 'select', target_id, cwd=target)
target_note = Path(run(backlog, 'path', cwd=target).stdout.strip())
target_nested = target / 'nested directory'; target_nested.mkdir()
call('--repo', os.path.relpath(target_nested, primary), 'feat/target-handoff')
selected = listing(target)[0]
selected_worker = Path(selected['worktree'])
assert git('rev-parse', 'HEAD', cwd=selected_worker) == target_head
assert (selected_worker / 'target-only').read_text() == 'target commit'
assert run(backlog, 'selected', cwd=selected_worker).stdout.strip() == target_id
assert target_note.is_file()
assert (target / '.git/codex-delegate.lock').is_file()
assert git('check-ignore', '.codex-tasks/test', cwd=target) == '.codex-tasks/test'
assert json.loads(call('--repo', str(target), '--list').stdout) == listing(target)
assert json.loads(call('--repo', str(target), '--status', selected['branch']).stdout)['branch_head'] == target_head
call('--status', selected['branch'], ok=False)
call('--repo', str(target), '--status', second['branch'], ok=False)

# Reporting still validates the selected worker and branch, even from elsewhere.
record = target / '.codex-tasks' / (selected['id'] + '.json')
record_before = record.read_bytes()
call('--repo', str(target), '--report', selected['branch'], 'running', '--summary', 'wrong checkout', ok=False)
call('--repo', second['worktree'], '--report', selected['branch'], 'running', '--summary', 'wrong repo', ok=False)
assert record.read_bytes() == record_before
selected_nested = selected_worker / 'worker subdirectory'; selected_nested.mkdir()
call('--repo', str(selected_nested), '--report', selected['branch'], 'completed',
     '--summary', 'selected worker', '--checks', 'fixture checks passed', '--commit', target_head, cwd=nonrepo,
     extra=dict(CODEX_THREAD_ID=selected['codex_session']['id']))
assert status(selected, cwd=target)['reported_commits_on_branch'] == {target_head: True}
git('switch', '-qc', 'feat/selected-wrong', cwd=selected_worker)
call('--repo', str(selected_worker), '--report', selected['branch'], 'running', '--summary', 'wrong branch', ok=False)
git('switch', '-q', selected['branch'], cwd=selected_worker)

# Both option orders and model spellings retain literal option-like prompts.
for index, options in enumerate([
    ['--repo', str(target), '-m', model],
    ['-m', model, '--repo', str(target)],
    ['--repo', str(target), '--model', model],
    ['--model', model, '--repo', str(target)],
    ['--repo=' + str(target), '--model=' + model],
]):
    literal = '--repo /ignored --status --model literal prompt'
    call(*options, f'feat/selected-grammar-{index}', literal)
    assert turn()['model'] == model
    assert turn()['prompt'].startswith(literal)

# A selected linked checkout supplies its own HEAD and note, not the main root.
git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'worker commit', '--allow-empty', cwd=selected_worker)
linked_head = git('rev-parse', 'HEAD', cwd=selected_worker)
(target / '.agent-handoff.md').write_text('main note stays')
call('--repo', str(selected_nested), 'feat/selected-linked')
linked = next(t for t in listing(target) if t['branch'] == 'feat/selected-linked')
assert git('rev-parse', 'HEAD', cwd=linked['worktree']) == linked_head
assert run(backlog, 'selected', cwd=linked['worktree']).stdout.strip() == target_id
assert target_note.is_file()
assert (target / '.agent-handoff.md').read_text() == 'main note stays'
assert not (selected_worker / '.codex-tasks').exists()
assert snapshot(primary) == origin_before
# Directory workers use process validation, no Git registry or branch instructions.
plain = base / 'plain directory'; plain.mkdir()
ignored = primary / 'ignored task'; ignored.mkdir()
(primary / '.gitignore').write_text('ignored task/\n')
(plain / '.agent-handoff.md').write_text('keep here')
before = listing()
for directory in (plain, ignored):
    model_args = ['-m', model] if directory == plain else []
    result = call('--cwd', str(directory), '--pane', *model_args, '--literal task', cwd=nonrepo, extra={'FAIL_GWT': '1'})
    assert 'verified agent process startup' in result.stdout
    command = json.loads((base / 'codex.args').read_text())
    assert command[:9] == ['-c', 'tui.animations=false', '--no-alt-screen', *permissions, '--model', model if model_args else 'worker-default'], command
    assert command[-1].endswith('--literal task')
    assert 'commit and push verified changes' not in command[-1]
    assert 'Delegated Codex task ID:' not in command[-1]
    assert not (directory / '.codex-tasks').exists()
    assert not (directory / '.git').exists()
    split = [json.loads(line) for line in (base / 'tmux.log').read_text().splitlines()
             if json.loads(line)[0] == 'split-window'][-1]
    assert split[:10] == ['split-window', '-d', '-b', '-t', '%1', '-c', str(directory), '-P', '-F', '#{pane_id}']
assert listing() == before
assert (plain / '.agent-handoff.md').read_text() == 'keep here'
call('--cwd', str(plain), 'default window', cwd=nonrepo)
for options in [('--cwd', ''), ('--cwd', str(base / 'missing')),
                ('--cwd', str(plain), '--repo', str(primary)),
                ('--cwd', str(plain), '--list')]:
    call(*options, 'task', ok=False)
call('--cwd', str(plain), ok=False)
call('--cwd', str(plain), 'extra', 'arguments', ok=False)
call('--cwd', str(plain / '.agent-handoff.md'), 'task', ok=False)
outside = launch('feat/outside', 'headless', extra={'TMUX': ''})
assert not outside.get('pane') and status(outside)['worker_observation'] in ('idle', 'busy')
# Remote uses ordinary local commands with neither a tmux client nor a terminal.
remote = dict(TMUX='', TMUX_PANE='')
failed_remote = launch('feat/remote', 'remote initial', extra=remote | dict(FAIL_ACP='1'), ok=False)
assert failed_remote['launch'] == 'failed' and not failed_remote.get('acp')
with concurrent.futures.ThreadPoolExecutor(2) as pool:
    attempts = [pool.submit(subprocess.run, [cli, '--retry', 'feat/remote'], cwd=primary,
                            env=env | remote, capture_output=True) for _ in range(2)]
    assert sum(f.result().returncode == 0 for f in attempts) == 1
restored = status(failed_remote, extra=remote)
assert restored['worktree'] == failed_remote['worktree'] and restored['launch'] == 'verified'
assert not restored['pane'] and restored['report']['state'] == 'running'
call('--retry', 'feat/remote', extra=remote, ok=False)
assert sum(json.loads(line)['prompt'].startswith('remote initial') for line in (base/'turns').read_text().splitlines()) == 1

uncertain = launch('feat/uncertain-remote', 'sent once', extra=remote | dict(FAIL_AFTER_PROMPT='1'), ok=False)
assert uncertain.get('acp') and uncertain['launch'] == 'failed'
call('--retry', uncertain['branch'], extra=remote, ok=False)
assert sum(json.loads(line)['prompt'].startswith('sent once') for line in (base/'turns').read_text().splitlines()) == 1

def ask_permission(task):
    import time
    run(root/'bin/agent-send', '--branch', task['branch'], 'approve', extra=remote)
    for _ in range(30):
        snapshot = status(task, extra=remote)
        if snapshot.get('permission'):
            assert snapshot['permission']['title'] == 'Test operation'
            return next(o['id'] for o in snapshot['permission']['options'] if o['kind'] == 'allow_once')
        time.sleep(.05)
    raise AssertionError('no live permission')

def answer(task, key, ok):
    result = subprocess.run([root/'bin/agent-attach', task['branch']], cwd=primary, env=env | remote,
                            text=True, input='/permission ' + key + '\n', capture_output=True)
    assert (result.returncode == 0) == ok, result
    assert 'Permission requested: Test operation' in result.stdout

one = ask_permission(outside)
two = ask_permission(restored)
answer(restored, one, False)
answer(restored, two, True)
answer(outside, one, True)
again = ask_permission(outside)
answer(outside, one, False)
answer(outside, again, True)
for task in (outside, restored):
    for _ in range(30):
        if status(task, extra=remote)['worker_observation'] == 'idle':
            break
    assert 'reply approve' in run(root/'bin/agent-attach', task['branch'], extra=remote).stdout
call('--pane', 'feat/pane', 'branch pane')
assert any(t['branch'] == 'feat/pane' for t in listing())
task = launch('feat/session', 'session task', '--session', '$42')
assert task['session'] == '$42'
events = [json.loads(line) for line in (base / 'tmux.log').read_text().splitlines()]
assert any(e[:5] == ['new-window', '-d', '-t', '$42', '-n'] for e in events)
before = listing()
for options in [('--session', '$99'), ('--session', 'name'), ('--session', '$42', '--pane')]:
    call(*options, 'feat/missing-session', 'Task', ok=False)
assert listing() == before
assert not (base / 'worktrees with spaces' / 'feat/missing-session').exists()
call('--session', '$42', '--list', ok=False)
(primary / 'docs with spaces').mkdir()
(primary / 'docs with spaces/readme').write_text('tracked')
git('add', 'docs with spaces/readme')
git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'docs')
task = launch('feat/subdir', 'task', '--worktree-subdir', 'docs with spaces')
events = [json.loads(line) for line in (base / 'tmux.log').read_text().splitlines()]
window = [e for e in events if e[0] == 'new-window'][-1]
assert window[window.index('-c') + 1] == str(Path(task['worktree']) / 'docs with spaces')
assert Path(task['worktree']).name == 'subdir'
before = len(events)
call('--worktree-subdir', 'missing', 'feat/missing-dir', 'task', ok=False)
call('--worktree-subdir', '../escape', 'feat/escape', 'task', ok=False)
call('--cwd', str(plain), '--worktree-subdir', 'docs', 'task', ok=False)
events = [json.loads(line) for line in (base / 'tmux.log').read_text().splitlines()][before:]
assert not any(e[0] in ('new-window', 'split-window') for e in events)
# Actual delegate CLI and real worktrees, with only tmux/Codex startup stubbed.
# Select from an independent cockpit, then use --repo with an explicit prompt.
plan_repo = base / 'plan target'
git('clone', '-q', '--no-hardlinks', str(primary), str(plan_repo))
cockpit = Path(env['HOME']) / 'cockpit-workspace'; cockpit.mkdir()
plan = cockpit / 'plan.md'
plan.write_text('# Target\n```agent-target\npath: ' + str(plan_repo) + '\n```\n- Update dependencies\n  detail\n- untouched\n')
env.update(XDG_STATE_HOME=str(base / 'plan-state'))
agent_task = str(root / 'bin/agent-task')
request = dict(lines=plan.read_text().splitlines(), source=str(plan), kind='line', start=[4, 0], end=[5, 0])
def task_command(action, data):
    result = subprocess.run([agent_task, action], cwd=cockpit, env=env, input=json.dumps(data), text=True, capture_output=True, check=True)
    return json.loads(result.stdout)
prepared = task_command('prepare', dict(request=request))
selection = task_command('send', dict(request=request, reviewed=prepared, confirmed=True))['completion']
identity = selection['id']
call('--repo', str(plan_repo), '--plan-task', identity, 'feat/unsaved-plan', 'explicit task', cwd=cockpit, ok=False)
assert not (base / 'worktrees with spaces/feat/unsaved-plan').exists()
plan.write_text(plan.read_text().replace('- Update dependencies', '- Update dependencies <!-- agent-task:' + identity + ' -->'))
# A nearby task mentioned in chat must not replace the selected task.
# The editor's exact live turn, not the origin's selection history, supplies proof.
sys.path.insert(0, str(root / 'lib'))
import work_continuation
origin = cockpit / 'selected-origin.json'
origin.write_text(json.dumps(dict(workspace=str(cockpit), adapter='codex', session='selected-update')))
actions = Path(str(origin) + '.actions'); actions.mkdir()
lease_path = actions / '.execution'
lease = dict(plan_targets=[identity], acp_pid=os.getpid(),
             processes={str(os.getpid()): work_continuation.process_evidence()[os.getpid()][1]})
lease_path.write_text(json.dumps(lease))
before_tasks = listing(plan_repo)
before_events = (base / 'tmux.log').read_bytes()
for options in ([], ['--plan-task', 'f' * 32]):
    result = call('--repo', str(plan_repo), '--ocp-origin', str(origin), *options,
                  'feat/search-filters', 'Implement the search filters discussed in chat', cwd=cockpit, ok=False)
    assert 'Selected plan kickoff requires --plan-task' in result.stderr, result.stderr
    assert not (base / 'worktrees with spaces/feat/search-filters').exists()
assert listing(plan_repo) == before_tasks
assert (base / 'tmux.log').read_bytes() == before_events
for subdir in ('.', 'docs with spaces'):
    if subdir != '.':
        lease_path.write_text('null')  # A later turn must not inherit the old selection.
        # A different selection ID, never implicitly reusing the latest selection.
        request['lines'] = plan.read_text().splitlines()
        request.update(start=[6, 0], end=[6, 0])
        prepared = task_command('prepare', dict(request=request))
        identity = task_command('send', dict(request=request, reviewed=prepared, confirmed=True))['completion']['id']
        plan.write_text(plan.read_text().replace('- untouched', '- untouched <!-- agent-task:' + identity + ' -->'))
    branch = 'feat/plan-root' if subdir == '.' else 'retry/' + '日本語' * 10
    before = plan.read_bytes()
    legacy = subdir == '.'
    options = [] if legacy else ['-m', 'original-model', '--pane']
    launch_args = ['--repo', str(plan_repo), '--ocp-origin', str(origin), '--plan-task', identity,
                   '--worker-owned', '--spec', str(spec), '--worktree-subdir', subdir, *options,
                   branch, 'explicit authorized prompt']
    start = (base / 'tmux.log').stat().st_size
    timeout = 'TIMEOUT_PID' if legacy else 'TIMEOUT_SESSION'
    result = call(*launch_args, cwd=cockpit, ok=False,
                  extra={timeout: '1', 'CURRENT_SESSION': '$1', 'AGENT_CONFIG_ACP_WORKER_MODEL': 'codex'})
    assert ('#{pid}' if legacy else '#{session_id}') in result.stderr and 'timed out after 5 seconds' in result.stderr, result.stderr
    failed = next(t for t in listing(plan_repo) if t['branch'] == branch)
    ledger = plan_repo / '.codex-tasks' / (failed['id'] + '.json')
    original = json.loads(ledger.read_text())
    if legacy:
        original.pop('failed_stage', None)
        original.pop('launch_options', None)  # Legacy records lack launch options.
        ledger.write_text(json.dumps(original))
    plan_record = base / 'plan-state/agent-config/plan-tasks' / (identity + '.json')
    binding = Path(json.loads(plan_record.read_text())['binding'])
    preserved = {p: p.read_bytes() for p in (plan_record, binding, Path(original['spec']))}
    retry = ['--repo', str(plan_repo), '--retry', failed['branch']]
    extra = dict(EXPECTED_PLAN_ID=identity, OWNED='1', AGENT_CONFIG_ACP_WORKER_MODEL='codex:changed')
    if legacy:
        extra.update(TMUX_PANE='%88', CURRENT_SESSION='$1')
        mismatch = call(*retry, cwd=cockpit, ok=False)
        assert 'recorded session' in mismatch.stderr and json.loads(ledger.read_text()) == original
        stale = call(*retry, cwd=cockpit, extra=extra | dict(TMUX='fake,456,0'), ok=False)
        assert 'recorded session' in stale.stderr and json.loads(ledger.read_text()) == original

    for change in (dict(launch='sent'), dict(pane='%12'), dict(report={'state': 'running'}),
                   dict(codex_session={'id': 'existing'}), dict(permissions=['--sandbox', 'read-only']),
                   dict(permissions=['--sandbox', 'danger-full-access', '--ask-for-approval', 'on-request']),
                   dict(launch_error=original['launch_error'].replace('#{pid}', '#{pane_pid}')) if legacy else dict(failed_stage=None)):
        ledger.write_text(json.dumps(dict(original, **change)))
        snapshot_before = ledger.read_bytes(), (base / 'tmux.log').read_bytes()
        call(*retry, cwd=cockpit, ok=False)
        assert snapshot_before == (ledger.read_bytes(), (base / 'tmux.log').read_bytes())
    ledger.write_text(json.dumps(original))
    poison = ledger.parent / 'unrelated.json'
    poison.write_text('not JSON')
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        attempts = list(pool.map(lambda _: subprocess.run([cli, *retry], cwd=cockpit, env=env | extra,
                                                          text=True, capture_output=True), range(2)))
    assert sorted(r.returncode for r in attempts) == [0, 1], attempts
    assert any('refusing retry' in r.stderr for r in attempts), attempts
    poison.unlink()
    verified = ledger.read_bytes()
    call(*retry, cwd=cockpit, ok=False)
    assert ledger.read_bytes() == verified
    assert all(p.read_bytes() == content for p, content in preserved.items())
    assert (plan_repo / '.seen-branches.txt').read_text().splitlines().count(branch) == 1
    commands = [json.loads(line) for line in (base / 'tmux.log').read_bytes()[start:].splitlines()]
    windows = [a for a in commands if a[0] in ('new-window', 'split-window')]
    assert len(windows) == 1 and windows[0][0] == ('new-window' if legacy else 'split-window')
    if legacy:
        assert windows[0][windows[0].index('-t') + 1] == '$1'
    assert Path(windows[0][windows[0].index('-c') + 1]) == Path(original['worktree']) / subdir
    assert original['spec'] in turn()['prompt'] and original['prompt'] in turn()['prompt']
    assert turn()['mode'] == 'agent-full-access' and original['permissions'] == permissions
    assert turn()['model'] == (None if legacy else 'original-model')
    recovered = json.loads(verified)
    assert recovered['launch'] == 'verified' and recovered['execution']['owner'] == 'worker'
    for key in ('id', 'branch', 'worktree', 'ocp_origin', 'plan_tasks', 'spec', 'orchestration', 'prompt', 'permissions'):
        assert original[key] == recovered[key]
    task = next(t for t in listing(plan_repo) if t['branch'] == branch)
    assert task['plan_task'] == identity
    assert plan.read_bytes() == before  # startup/report never archive
    call('--repo', str(plan_repo), '--plan-task', identity, 'feat/reused-plan', 'explicit task', cwd=cockpit, ok=False)
# Repeated explicit options associate multiple request identities to one worker.
plan.write_text(plan.read_text() + '- grouped one\n- grouped two\n')
request.update(lines=plan.read_text().splitlines(), start=[7, 0], end=[8, 0])
prepared = task_command('prepare', dict(request=request))
items = task_command('send', dict(request=request, reviewed=prepared, confirmed=True))['completion']
lines = plan.read_text().splitlines()
for item in items:
    lines[item['start']] += ' <!-- agent-task:' + item['id'] + ' -->'
plan.write_text('\n'.join(lines) + '\n')
ids = [item['id'] for item in items]
before = plan.read_bytes()
call('--repo', str(plan_repo), '--plan-task', ids[0], '--plan-task', ids[1],
     'feat/grouped-plan', 'explicit grouped task', cwd=cockpit, extra={'EXPECTED_PLAN_ID': ids[0]})
task = next(t for t in listing(plan_repo) if t['branch'] == 'feat/grouped-plan')
assert task['plan_task'] == ids[0] and task['plan_tasks'] == ids
records = {p.stem: json.loads(p.read_text()) for p in (base / 'plan-state/agent-config/plan-tasks').glob('*.json')}
assert all(records[i]['bound_ids'] == ids and not records[i].get('completed') for i in ids)
assert json.loads(Path(records[ids[0]]['binding']).read_text())['ids'] == ids
assert plan.read_bytes() == before
call('--cwd', str(cockpit), '--plan-task', identity, 'task', ok=False)

plan.write_text(plan.read_text() + '- parallel\n')
request.update(lines=plan.read_text().splitlines(), start=[9, 0], end=[9, 0])
prepared = task_command('prepare', dict(request=request))
identity = task_command('send', dict(request=request, reviewed=prepared, confirmed=True))['completion']['id']
plan.write_text(plan.read_text().rstrip() + ' <!-- agent-task:' + identity + ' -->\n')
lease_path.write_text(json.dumps(dict(lease, plan_targets=[identity])))
branches = ['feat/first', 'feat/second', 'feat/third']
options = ['--repo', str(plan_repo), '--ocp-origin', str(origin), '--plan-task', identity]
for branch in branches:
    options.extend(['--plan-branch', branch])
before = plan.read_bytes()
for branch in branches:
    call(*options, branch, 'Implement ' + branch, cwd=cockpit, extra={'EXPECTED_PLAN_ID': identity})
call(*options, 'feat/fourth', 'Outside scope', cwd=cockpit, ok=False)
members = json.loads((base / 'plan-state/agent-config/plan-tasks' / (identity + '.json')).read_text())['branches']
workers = {w['branch']: w['id'] for w in listing(plan_repo) if w.get('plan_task') == identity}
assert sorted(workers) == branches and len(set(workers.values())) == 3
assert workers == {branch: member['worker'] for branch, member in members.items()}
assert plan.read_bytes() == before
# The path and HEAD can both repeat. Only the new registered session may report.
# Git accepts this 94-byte branch. Escaping it as a basename exceeds NAME_MAX.
branch = 'fix/' + '日本語' * 10
options = ['--spec', str(spec), '--ocp-origin', str(ocp_origin), '--evaluation-owner', 'planner',
           '--orchestration-reason', 'Planner compares evidence across workers']
legacy = dict(id='f'*32, branch=branch, ocp_origin=str(ocp_origin), plan_task='e'*32,
              plan_tasks=['e'*32], finalized=dict(kind='git-squash', commit=git('rev-parse', 'HEAD')),
              report=None, worktree=None, launch='verified')
legacy_path = primary / '.codex-tasks' / (legacy['id'] + '.json')
legacy_path.write_text(json.dumps(legacy))
import hashlib
binding = primary / '.git' / ('plan-task-' + hashlib.sha256(('refs/heads/' + branch).encode()).hexdigest() + '.json')
binding.write_text(json.dumps(dict(id=legacy['plan_task'])))
call(*options, branch, 'Still bound', ok=False)
assert json.loads(legacy_path.read_text()) == legacy
binding.unlink()
old = launch(branch, 'First assignment', *options)
other = launch(branch, cwd=target, extra={'TEST_TREES': 'other trees'})
assert status(other, cwd=target)['codex_session'] == other['codex_session']
assert status(old)['codex_session'] != other['codex_session']
call(*options, branch, 'Duplicate', ok=False)
call('--status', old['id'], ok=False)
env['AGENT_APPROVAL_DIR'] = str(base / 'test-approvals')
tree = old['worktree']
reply = dict(target=str(ocp_origin), worktree=tree, content=f'A "{tree}"')
def action(task, ok=True, **fields):
    result = subprocess.run([agent_task, 'action'], cwd=tree, text=True, capture_output=True,
        env=dict(env, CODEX_THREAD_ID=task['codex_session']['id']),
        input=json.dumps(dict(origin=str(ocp_origin), reply=reply, **fields)))
    assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
    if ok:
        return json.loads(result.stdout)
def approve():
    subprocess.run([root / 'scripts/agent-approval-marker'], cwd=tree, env=env,
                   input=json.dumps(dict(prompt='A', cwd=tree)), text=True, check=True)
merge = dict(op='set', worker=dict(repo=str(primary), branch=branch), title='Merge',
             category='merge', request='Approve assignment')
action(old, ok=False, **dict(merge, worker=None))
pending = action(old, **merge)
approve()
ledger = primary / '.codex-tasks' / (old['id'] + '.json')
history = json.loads(ledger.read_text())
sidecars = [Path(str(ocp_origin) + '.actions') / (prefix + old['id'])
            for prefix in ('.continuations-', '.revision-')]
for path in sidecars:
    path.write_text(json.dumps(dict(session=old['codex_session'])))
git('worktree', 'remove', '--force', tree)
git('branch', '-D', branch)
report(old, 'running', '--summary', 'Deleted', cwd=primary, ok=False)
new = launch(branch, 'New assignment', *options)
assert new['worktree'] == tree and old['codex_session'] != new['codex_session']
assert json.loads(legacy_path.read_text()) == legacy
assert old['id'] == new['id'] != other['id']
assert not (Path(git('rev-parse', '--absolute-git-dir', cwd=tree)) / 'codex-assignment').exists()
assert json.loads(ledger.read_text())['codex_session'] == new['codex_session']
archived = next((ledger.parent / 'history').glob('*.json'))
saved = json.loads(archived.read_text())
assert dict(saved, spec=history['spec']) == history
assert Path(saved['spec']).is_file()
for path in sidecars:
    assert not path.exists()
    archived_sidecar = archived.parent / (path.name.removesuffix(old['id']) + archived.stem)
    assert json.loads(archived_sidecar.read_text()) == dict(session=old['codex_session'])
archived.write_text('not JSON')
assert status(new)['codex_session'] == new['codex_session']
report(old, 'running', '--summary', 'Stale session', ok=False)
report(other, 'running', '--summary', 'Wrong repository', cwd=tree, ok=False)
action(old, ok=False, **merge)
action(new, op='claim', id=pending['id'], ok=False)
fresh = action(new, **merge)
assert action(new, op='claim', id=fresh['id'])['delivery'] == 'pending'
report(new, 'running', '--summary', 'Current assignment')
assert status(new)['report']['summary'] == 'Current assignment'
assert status(other, cwd=target)['id'] == other['id']
finish = fake / 'gfinish'
finish.write_text('#!/bin/sh\ntouch "$TEST_ROOT/reached-gfinish"\nexit 42\n')
finish.chmod(0o755)
args = [agent_task, 'finish', '--worktree', tree, '-y', '-m', 'fixture']
missing = run(*args, ok=False, extra={'AGENT_APPROVAL_DIR': ''})
assert 'Missing approval directory' in missing.stdout + missing.stderr
stale = run(*args, ok=False)
assert 'different Worker assignment' in stale.stderr + stale.stdout, (stale.stderr, stale.stdout)
assert not (base / 'reached-gfinish').exists()
approve()
run(*args, ok=False)
assert (base / 'reached-gfinish').exists()
print('PASS: Codex delegation launch, explicit repository selection, lifecycle, shared state and failures (fake agents/tmux)')
PY
