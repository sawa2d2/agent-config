#!/usr/bin/env python3
"""Post-merge plan lifecycle in isolated notes, Git repositories and Neovim."""
from datetime import datetime
import json
import os
import pty
import select
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
from delegate_registry import branch_key
from plan_completion import move, subtree, worker_description


class Completion(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        self.workspace = self.base / 'cockpit-workspace'
        self.workspace.mkdir()
        self.plan = self.workspace / 'plan.md'
        self.done = self.base / 'done.md'
        self.plan.write_text('## Plan\n- [ ] same task\n  details\n\n- [ ] same task\n- [ ] other\n')
        self.done.write_text('# Done\n')
        self.bin = self.base / 'bin'
        self.bin.mkdir()
        self.env = dict(os.environ, COCKPIT_WORKSPACE='', HOME=str(self.base), XDG_STATE_HOME=str(self.base / 'state'),
                        AGENT_CONFIG_DELEGATE_WORKSPACE=str(self.workspace), DONE_FILE=str(self.done),
                        PATH=str(self.bin) + os.pathsep + str(ROOT / 'bin') + os.pathsep + os.environ['PATH'],
                        AGENT_CONFIG_ACP_WORKER_MODEL='codex', GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'user.name', 'Fixture')
        (self.repo / 'file').write_text('base\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.git('switch', '-qc', 'fix/fixture')
        (self.repo / 'file').write_text('change\n')
        self.git('commit', '-qam', 'change')
        # External gfinish is deliberately mocked: no real approval marker is
        # created or consumed. Only disposable fixture branches are merged.
        command = self.bin / 'gfinish'
        command.write_text('''#!/usr/bin/env python3
import os, subprocess, sys
if '--fail' in sys.argv: sys.exit(7)
if '--cancel' in sys.argv: sys.exit(0)
def git(*a):
    return subprocess.check_output(['git', *a], text=True).strip()
branch = git('branch', '--show-current')
current = os.getcwd()
primary = git('worktree', 'list', '--porcelain').splitlines()[0][9:]
os.chdir(primary)
git('switch', '-q', 'main')
git('merge', '--squash', branch)
git('commit', '-qm', 'fixture squash')
if current != primary:
    git('worktree', 'remove', current)
git('branch', '-D', branch)
''')
        command.chmod(0o755)

    def git(self, *args, cwd=None):
        return subprocess.run(['git', *args], cwd=cwd or self.repo, env=self.env,
                              text=True, capture_output=True, check=True).stdout.strip()

    def cli(self, *args, data=None, ok=True):
        result = subprocess.run([str(ROOT / 'bin/agent-task'), *args], cwd=self.repo, env=self.env,
                                input=json.dumps(data) if data is not None else None,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result

    def selected(self, index=1, server=None):
        lines = [f'# Repository', '```agent-target', f'path: {self.repo}', '```']
        # Routing configuration is part of the actual fixture buffer.
        if not self.plan.read_text().startswith('# Repository'):
            self.plan.write_text('\n'.join(lines) + '\n' + self.plan.read_text())
        request = dict(lines=self.plan.read_text().splitlines(), kind='line',
                       start=[index + 4, 0], end=[subtree(self.plan.read_text().splitlines(), index + 4) - 1, 0], source=str(self.plan), server=server)
        task = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        sent = json.loads(self.cli('send', data=dict(request=request, reviewed=task, confirmed=True)).stdout)
        metadata = sent['completion']
        return request, metadata

    def mark(self, metadata):
        lines = self.plan.read_text().splitlines(keepends=True)
        i = metadata['start']
        lines[i] = lines[i].rstrip('\n') + ' <!-- agent-task:' + metadata['id'] + ' -->\n'
        self.plan.write_text(''.join(lines))

    def test_three_branches_one_selection(self):
        from unittest.mock import patch
        import plan_completion
        self.git('switch', '-q', 'main')
        _, task = self.selected()
        self.mark(task)
        identity = task['id']
        origin = str(self.base / 'origin.json')
        Path(origin).write_text(json.dumps(dict(workspace=str(self.workspace), adapter='codex', session='planner')))
        registry = Path(origin + '.workers')
        ledger = self.repo / '.codex-tasks'
        registry.mkdir()
        ledger.mkdir()
        self.env.update(AGENT_APPROVAL_DIR=str(self.base / 'approvals'), CODEX_HOME=str(self.base / 'codex'))
        branches = ['one', 'two', 'three']
        workers = []
        def ocp(action, ok=True, **values):
            result = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--ocp', action], cwd=self.repo,
                env=dict(self.env, TMPDIR=str(self.base)), input=json.dumps(dict(origin=origin, **values)),
                text=True, capture_output=True)
            self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
            if ok:
                return json.loads(result.stdout)
        base = self.git('rev-parse', 'HEAD')
        for index, branch in enumerate(branches):
            worker = branch_key(self.repo, branch)
            self.env['CODEX_THREAD_ID'] = f'11111111-0000-0000-0000-{index:012d}'
            workers.append(worker)
            tree = self.base / branch
            self.git('worktree', 'add', '-qb', branch, str(tree))
            scope = dict(origin=origin, branches=sorted(branches), branch=branch)
            with patch.dict(os.environ, self.env):
                plan_completion.validate_delegation(identity, self.repo, scope)
                plan_completion.bind(identity, tree, scope, worker)
                for changed in [dict(origin='other'), dict(branches=branches + ['four']), {}]:
                    with self.assertRaises(ValueError):
                        plan_completion.validate_delegation(identity, self.repo, dict(scope, **changed))
            (tree / branch).write_text(branch)
            self.git('add', branch, cwd=tree)
            self.git('commit', '-qm', branch, cwd=tree)
            (registry / (worker + '.json')).write_text(json.dumps(dict(repo=str(self.repo), id=worker)))
            (ledger / (worker + '.json')).write_text(json.dumps(dict(id=worker, branch=branch,
                worktree=str(tree), plan_task=identity, ocp_origin=origin)))
            subprocess.run([str(ROOT / 'bin/codex-delegate'), '--report', branch, 'completed', '--summary', branch,
                '--checks', 'checked ' + branch, '--commit', self.git('rev-parse', branch)], cwd=tree,
                env=self.env, check=True, capture_output=True)
            notice = json.loads((ledger / (worker + '.json')).read_text())['notifications'][0]
            ocp('review', worker=worker, id=notice['id'], reviewer=origin, reported_at=notice['reported_at'],
                summary='Verified ' + branch)
        _, routed = self.selected()
        self.assertEqual(routed['id'], identity)
        self.cli('complete', identity, ok=False)
        started = ocp('integration-start', workers=[dict(repo=str(self.repo), branch=b) for b in branches], base=base)
        result = {key: started[key] for key in ('id', 'worktree', 'commits')}
        for branch in branches:
            self.assertEqual((Path(started['worktree']) / branch).read_text(), branch)
        ocp('integration-result', **result, plan_task=identity, passed=True, result='Initial pass')
        ocp('integration-result', **result, plan_task=identity, passed=False, result='failed')
        primary = self.repo
        self.repo = self.base / 'one'
        self.cli('finish-binding', ok=False)
        self.repo = primary
        ocp('integration-result', **result, plan_task=identity, passed=True, result='All three files match')
        dirty = self.base / 'three' / 'unreviewed'
        dirty.write_text('pending')
        self.cli('finish', '--worktree', str(self.base / 'one'), '-y', ok=False)
        dirty.unlink()
        # Exercise the external helper's three callbacks and the wrapper retry.
        helper = self.bin / 'gfinish'
        script = helper.read_text().replace("branch = git('branch', '--show-current')", """
os.chdir(sys.argv[sys.argv.index('--worktree') + 1])
token = subprocess.check_output(['agent-task', 'finish-binding'], text=True).strip()
branch = git('branch', '--show-current')""").replace('if current != primary:', """
subprocess.run(['agent-task', 'finish-record', token, 'refs/heads/main', git('rev-parse', 'HEAD')], check=True)
if current != primary:""")
        helper.write_text(script + "subprocess.run(['agent-task', 'finish-success', token], check=True)\n")
        for index, branch in enumerate(branches):
            self.repo = self.base / branch
            token = self.cli('finish-binding').stdout.strip()
            self.assertEqual(token, identity + ':' + workers[index])
            subprocess.run([ROOT / 'scripts/agent-approval-marker'], env=self.env, check=True,
                           input=json.dumps(dict(prompt='A', cwd=str(self.repo))), text=True)
            self.repo = primary
            self.cli('finish', '--worktree', str(self.base / branch), '-y')
            saved = json.loads(self.cli('list').stdout)[0]
            member = saved['branches'][branch]
            self.assertEqual(member['receipt']['feature'], started['commits'][workers[index]])
            self.assertEqual(json.loads((ledger / (workers[index] + '.json')).read_text())['finalized'], member['receipt'])
            self.assertEqual(identity in self.plan.read_text(), index < 2)
            self.assertEqual(self.done.read_text().count(identity), int(index == 2))
        self.cli('complete', token)
        self.assertEqual(self.done.read_text().count(identity), 1)

    def bound(self):
        _, data = self.selected()
        self.mark(data)
        self.cli('bind', data['id'])
        return data

    @unittest.skipUnless(shutil.which('nvim'), 'Neovim unavailable')
    def test_selected_question_closes_research_without_progress_preseed(self):
        self.start_editor()
        self.lua("vim.opt.runtimepath:prepend(" + json.dumps(str(ROOT / 'deploy/nvim')) + ")")
        request, data = self.selected(server=str(self.base / 'nvim.sock'))
        self.lua("require('agent_config_plan').mark(vim.json.decode(" + json.dumps(json.dumps(request)) +
                 "), vim.json.decode(" + json.dumps(json.dumps(data)) + "))")
        origin = self.base / 'origin.json'
        origin.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='codex', session='research')))
        # The actual selection hook uses the prepared send result's exact plan
        # targets. Stub only conversation lookup, not question storage or CLI.
        self.lua("(function() package.loaded.agent_config_worker_notifications = {origin=function() return " + json.dumps(str(origin)) + " end} end)()")
        self.lua("(function() _G.entry = {plan_targets={" + json.dumps(data['id']) + "}} end)()")
        self.lua("require('agent_config_continuation').selection({}, _G.entry, 'Investigate selected task')")
        self.lua('_G.entry.claim()')
        self.lua('_G.entry.complete()')
        questions = json.loads(Path(str(origin) + '.actions/.questions').read_text())
        question = next(iter(questions))
        self.assertEqual(questions[question].get('plan_targets'), [data['id']])
        record = self.base / 'state/agent-config/plan-tasks' / (data['id'] + '.json')
        def question_update():
            result = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--ocp', 'continue-question'],
                                    input=json.dumps(dict(origin=str(origin), id=question, op='update',
                                    state='done', actor='none', reason='Existing behavior is sufficient; no development needed.',
                                    plan_targets=['e' * 32])),
                                    env=self.env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        close = dict(id=data['id'], origin=str(origin), question=question, no_development=True,
                     user_request='Close this selected investigation; no development needed.')
        self.cli('close-research', data=close, ok=False)  # no answer yet
        question_update()
        # Updating the answer cannot retarget the original selection.
        self.assertEqual(json.loads(Path(str(origin) + '.actions/.questions').read_text())[question]['plan_targets'], [data['id']])
        saved = json.loads(record.read_text())
        self.assertNotIn('progress', saved)
        self.assertNotIn('continuation_origin', saved)
        self.assertNotIn('answer_outcome', saved)
        self.assertIn(data['id'], self.plan.read_text())
        self.assertNotIn(data['id'], self.done.read_text())
        self.cli('close-research', data=dict(close, question='f' * 32), ok=False)
        original_record = record.read_text()
        for changes in (dict(binding='/fixture/bound'), dict(continuation_origin='/different/origin.json')):
            record.write_text(json.dumps(dict(saved, **changes)))
            self.cli('close-research', data=close, ok=False)
        record.write_text(original_record)
        other = self.base / 'other-origin.json'
        other.write_text(origin.read_text())
        self.cli('close-research', data=dict(close, origin=str(other)), ok=False)
        # A valid selected question cannot close another existing plan ID.
        other_id = 'e' * 32
        other_record = record.with_name(other_id + '.json')
        other_record.write_text(json.dumps(dict(saved, id=other_id)))
        self.cli('close-research', data=dict(close, id=other_id), ok=False)
        # Reject dirty done as well as dirty plan, without touching either side.
        self.lua("vim.fn.bufload(vim.fn.bufadd(" + json.dumps(str(self.done)) + "))")
        b = 'vim.fn.bufnr(' + json.dumps(str(self.done)) + ')'
        self.lua("vim.api.nvim_buf_set_lines(" + b + ", -1, -1, false, {'unrelated unsaved done'})")
        before = self.plan.read_text(), self.done.read_text()
        plan_live = self.lua('vim.json.encode(vim.api.nvim_buf_get_lines(vim.fn.bufnr(' + json.dumps(str(self.plan)) + '), 0, -1, false))')
        live = self.lua('vim.json.encode(vim.api.nvim_buf_get_lines(' + b + ', 0, -1, false))')
        rejected = self.cli('close-research', data=close, ok=False)
        self.assertIn('unsaved edits', rejected.stdout)
        self.assertEqual((self.plan.read_text(), self.done.read_text()), before)
        self.assertEqual(self.lua('vim.json.encode(vim.api.nvim_buf_get_lines(vim.fn.bufnr(' + json.dumps(str(self.plan)) + '), 0, -1, false))'), plan_live)
        self.assertEqual(self.lua('vim.json.encode(vim.api.nvim_buf_get_lines(' + b + ', 0, -1, false))'), live)
        self.assertNotIn('completed', json.loads(record.read_text()))
        self.lua("vim.api.nvim_buf_call(" + b + ", function() vim.cmd('write') end)")
        self.cli('close-research', data=close)
        self.cli('close-research', data=close)
        self.assertNotIn(data['id'], self.plan.read_text())
        self.assertEqual(self.done.read_text().count(data['id']), 1)
        self.assertIn('  details', self.done.read_text())
        self.assertIn('unrelated unsaved done', self.done.read_text())
        saved = json.loads(record.read_text())
        self.assertTrue(saved['completed'])
        self.assertNotIn('progress', saved)
        self.assertNotIn('continuation_origin', saved)
        self.assertNotIn('binding', saved)
        self.assertNotIn('merged', saved)

    def test_closed_research_cannot_be_bound_for_development(self):
        _, data = self.selected()
        self.mark(data)
        path = self.base / 'state/agent-config/plan-tasks' / (data['id'] + '.json')
        saved = json.loads(path.read_text())
        saved.update(completed=True, research_closure=dict(no_development=True))
        path.write_text(json.dumps(saved))
        result = self.cli('bind', data['id'], ok=False)
        self.assertIn('completed', result.stdout)
        self.assertNotIn('binding', json.loads(path.read_text()))
        result = self.cli('complete', data['id'], ok=False)
        self.assertIn('verified merge receipt', result.stdout)

    def test_confirmed_plan_auto_merge_policy_is_explicit_and_frozen(self):
        self.plan.write_text(
            f'# Repo\n```agent-target\npath: {self.repo}\nmerge: auto\nverify: make check\n```\n- task\n')
        lines = self.plan.read_text().splitlines()
        request = dict(lines=lines, kind='line', start=[6, 0], end=[6, 0], source=str(self.plan))
        task = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        self.assertEqual(task['completion']['auto_merge'], ['make', 'check'])
        selected = json.loads(self.cli('send', data=dict(request=request, reviewed=task, confirmed=True)).stdout)
        record = json.loads((self.base/'state/agent-config/plan-tasks'/(selected['completion']['id']+'.json')).read_text())
        self.assertEqual(record['auto_merge'], ['make', 'check'])
        request['lines'].insert(5, 'push: deny')
        request.update(start=[7, 0], end=[7, 0])
        denied = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        self.assertNotIn('auto_merge', denied['completion'])

    def test_default_push_deny_refuses_finish_and_allows_feature_push(self):
        self.plan.write_text(f'# Repository\n```agent-target\npath: {self.repo}\npush: deny\n```\n- task\n')
        lines = self.plan.read_text().splitlines()
        request = dict(lines=lines, kind='line', start=[5, 0], end=[5, 0], source=str(self.plan))
        task = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        sent = json.loads(self.cli('send', data=dict(request=request, reviewed=task, confirmed=True)).stdout)
        data = sent['completion']
        self.mark(data)
        self.cli('bind', data['id'])
        remote = self.base / 'remote.git'
        self.git('init', '--bare', '-q', str(remote))
        self.git('symbolic-ref', 'HEAD', 'refs/heads/main', cwd=remote)
        self.git('remote', 'add', 'origin', str(remote))
        self.git('push', '-q', 'origin', 'main')
        before = self.git('rev-parse', 'main')
        for args in [('finish-binding',), ('finish', '-y'), ('finish', '--offline', '-y')]:
            result = self.cli(*args, ok=False)
            self.assertIn('push: deny', result.stdout + result.stderr)
            self.assertEqual(self.git('rev-parse', 'main'), before)
            self.assertEqual(self.git('branch', '--show-current'), 'fix/fixture')
            self.assertEqual(self.git('rev-parse', 'refs/heads/main', cwd=remote), before)
        self.git('push', '-q', 'origin', 'fix/fixture')
        self.assertEqual(self.git('rev-parse', 'refs/heads/fix/fixture', cwd=remote), self.git('rev-parse', 'HEAD'))
        self.assertEqual(self.git('rev-parse', 'HEAD', cwd=remote), before)

    def test_finish_binding_rejects_persisted_deny_before_gfinish(self):
        data = self.bound()
        path = self.base / 'state/agent-config/plan-tasks' / (data['id'] + '.json')
        record = json.loads(path.read_text())
        record['default_push'] = 'deny'
        path.write_text(json.dumps(record))
        before = self.git('show-ref')
        for args in [('finish-binding',), ('finish', '-y'), ('finish', '--offline', '-y')]:
            result = self.cli(*args, ok=False)
            self.assertIn('push: deny', result.stdout + result.stderr)
            self.assertEqual(self.git('show-ref'), before)

    @unittest.skipUnless(shutil.which('nvim'), 'Neovim unavailable')
    def test_plan_add_read_inventory_use_dirty_owning_editor(self):
        import fcntl
        self.start_editor()
        self.lua("vim.opt.runtimepath:prepend(" + json.dumps(str(ROOT / 'deploy/nvim')) + ")")
        self.lua("vim.cmd.edit(" + json.dumps(str(self.plan)) + ")")
        self.lua("vim.api.nvim_buf_set_lines(0, 0, -1, false, {'# Dirty', '```agent-target', ' path : /missing-dirty-target ', '', '```', '- unsaved', '# Inbox', '- old'})")
        original = self.plan.read_bytes()
        state = self.base / 'state/agent-config/cockpit'
        state.mkdir(parents=True)
        with (state / 'fixture.lock').open('w+') as owner:
            fcntl.flock(owner, fcntl.LOCK_EX)
            json.dump(dict(source=str(self.plan), server=str(self.base / 'nvim.sock')), owner)
            owner.flush()
            def plan(*args):
                result = subprocess.run([str(ROOT / 'bin/plan'), *args], env=self.env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout
            plan('add', 'new task')
            # Simulate an editor and PATH still running the installed single-line version.
            self.lua("(function() require('agent_config_plan').add = function() return 'error: add requires one nonempty line' end end)()")
            old_command = self.bin / 'agent-task'
            old_command.write_text('#!/bin/sh\necho "old agent-task called" >&2\nexit 1\n')
            old_command.chmod(0o755)
            master, slave = pty.openpty()
            try:
                process = subprocess.Popen([str(ROOT / 'bin/plan'), 'add'], env=self.env,
                                           stdin=slave, stdout=subprocess.PIPE, stderr=slave)
                os.close(slave)
                self.assertTrue(select.select([master], [], [], 5)[0])
                os.read(master, 4096)
                os.write(master, b'first\nsecond\r')
                stdout, _ = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0)
                self.assertEqual(stdout.decode(), 'first\nsecond\n')
            finally:
                os.close(master)
            old_command.unlink()
            self.lua("(function() package.loaded['agent_config_plan'] = nil; require('agent_config_plan') end)()")
            live = self.lua("table.concat(vim.api.nvim_buf_get_lines(0, 0, -1, false), '\\n')")
            self.assertIn('- unsaved', live)
            self.assertIn('- old\n- new task', live)
            self.assertIn('- first\n  second', live)
            self.assertEqual(self.lua('vim.bo.modified'), 'true')
            self.assertEqual(self.plan.read_bytes(), original)
            self.assertIn('- unsaved', plan('read'))
            self.assertNotIn('- new task', plan('read'))
            self.assertFalse(json.loads(plan('inventory'))['paths'][0]['exists'])
            self.assertEqual(self.plan.read_bytes(), original)
            # A clean owning buffer is saved, following the existing marker/progress policy.
            self.lua("vim.cmd('write')")
            plan('add', 'saved task')
            self.assertIn('- saved task', self.plan.read_text())
            self.assertEqual(self.lua('vim.bo.modified'), 'false')

    def test_reselect_bound_work_uses_explicit_owner_not_launch_instructions(self):
        task = self.bound()
        origin = self.base / 'origin.json'
        identity = dict(workspace=str(self.workspace), adapter='codex', session='original')
        origin.write_text(json.dumps(identity))
        worker_path = self.worker(task['id'])
        worker = json.loads(worker_path.read_text())
        worker['ocp_origin'] = str(origin)
        worker_path.write_text(json.dumps(worker))
        references = Path(str(origin) + '.workers')
        references.mkdir()
        (references / (worker['id'] + '.json')).write_text(json.dumps(dict(id=worker['id'], repo=str(self.repo))))
        request, _ = self.selected()
        prepared = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        result = json.loads(self.cli('send', data=dict(request=request, reviewed=prepared, confirmed=True)).stdout)
        route = result['continuations'][0]
        self.assertEqual({key: route[key] for key in ('plan', 'origin', 'identity')},
                         dict(plan=task['id'], origin=str(origin), identity=identity))
        self.assertTrue(route['content'].endswith(json.dumps(prepared['prompt'], ensure_ascii=False)))
        self.assertIn('existing scope', route['content'])
        self.assertTrue(route['reselection'])
        partial = dict(request, start=[6, 0], end=[6, 0])
        followup = json.loads(self.route_selection(partial).stdout)['continuations'][0]
        self.assertFalse(followup['reselection'])
        self.assertTrue(followup['content'].endswith(json.dumps('  details')))
        self.assertNotIn('content', result)
        self.assertEqual(json.loads(worker_path.read_text()), worker)
        self.assertEqual(result['completion']['branch'], 'refs/heads/fix/fixture')
        self.assertTrue(Path(result['completion']['binding']).is_file())
        worker['branch'] = 'fix/other'
        worker_path.write_text(json.dumps(worker))
        failed = self.cli('send', data=dict(request=request, reviewed=prepared, confirmed=True), ok=False)
        self.assertIn('Worker repository or branch changed', failed.stdout)
        worker['branch'] = 'fix/fixture'
        worker_path.write_text(json.dumps(worker))
        (references / (worker['id'] + '.json')).write_text(json.dumps(dict(id=worker['id'], repo='/another/repo')))
        failed = self.cli('send', data=dict(request=request, reviewed=prepared, confirmed=True), ok=False)
        self.assertIn('Worker origin association changed', failed.stdout)

    def test_bound_reselection_retains_default_push_restriction(self):
        task = self.bound()
        origin = self.base / 'owner.json'
        origin.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='codex', session='owner')))
        path = self.base / 'state/agent-config/plan-tasks' / (task['id'] + '.json')
        saved = json.loads(path.read_text())
        saved['continuation_origin'] = str(origin)
        path.write_text(json.dumps(saved))
        lines = self.plan.read_text().splitlines()
        lines.insert(3, ' push : deny ')
        request = dict(lines=lines, kind='line', start=[saved['start'] + 1, 0], end=[saved['end'], 0], source=str(self.plan))
        result = json.loads(self.route_selection(request).stdout)
        self.assertIn('"default_push": "deny"', result['continuations'][0]['content'])
        self.assertEqual(json.loads(path.read_text())['default_push'], 'deny')
        lines.pop(3)
        request.update(lines=lines, start=[saved['start'], 0], end=[saved['end'] - 1, 0])
        result = json.loads(self.route_selection(request).stdout)
        self.assertIn('"default_push": "deny"', result['continuations'][0]['content'])
        self.cli('finish-binding', ok=False)

    def test_shifted_bound_reselection_uses_current_coordinates_without_rewriting_owner(self):
        task = self.bound()
        origin = self.base / 'owner.json'
        origin.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='codex', session='owner')))
        record = self.base / 'state/agent-config/plan-tasks' / (task['id'] + '.json')
        saved = json.loads(record.read_text())
        saved['continuation_origin'] = str(origin)
        record.write_text(json.dumps(saved))
        lines = ['', ''] + self.plan.read_text().splitlines()
        request = dict(lines=lines, kind='line', start=[saved['start'] + 2, 0],
                       end=[saved['end'] + 1, 0], source=str(self.plan))
        result = json.loads(self.route_selection(request).stdout)
        self.assertTrue(result['continuations'][0]['reselection'])
        self.assertEqual(result['completion'], dict(saved, start=saved['start'] + 2, end=saved['end'] + 2))
        self.assertEqual(json.loads(record.read_text()), saved)
        partial = dict(request, start=[saved['start'] + 3, 0], end=[saved['start'] + 3, 0])
        self.assertFalse(json.loads(self.route_selection(partial).stdout)['continuations'][0]['reselection'])

    def test_adapter_specific_plan_binding_payload(self):
        for grouped in (False, True):
            for adapter in ('bob', 'codex', None):
                with self.subTest(grouped=grouped, adapter=adapter):
                    request, _ = self.selected()
                    if grouped:
                        request['end'] = [8, 0]
                    prepared = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
                    payload = dict(request=request, reviewed=prepared, confirmed=True)
                    payload['adapter'] = 'claude_code'
                    self.env.pop('AGENT_CONFIG_ACP_WORKER_MODEL', None)
                    if adapter:
                        self.env['AGENT_CONFIG_ACP_WORKER_MODEL'] = adapter
                    result = json.loads(self.cli('send', data=payload).stdout)
                    completion = result['completion']
                    ids = [item['id'] for item in completion] if isinstance(completion, list) else [completion['id']]
                    self.assertEqual(result['plan_targets'], ids)
                    text = result['content']
                    if adapter != 'codex':
                        self.assertIn('use `bob-delegate`', text)
                        self.assertIn('bob-delegate --repo ROOT --worktree-subdir RELATIVE BRANCH PROMPT', text)
                        self.assertIn('from the current plan workspace', text)
                        self.assertIn('omit execute_command.cwd or keep it at that workspace', text)
                        self.assertNotIn('use `bob-delegate` from the target repository', text)
                        self.assertNotIn('--plan-task', text)
                        self.assertIn('agent-task bind ' + ' '.join(ids), text)
                        self.assertIn('assigned branch', text)
                    else:
                        self.assertIn('use `codex-delegate`', text)
                        for identity in ids:
                            self.assertIn('--plan-task ' + identity, text)

    def test_reselect_id_without_binding_remains_new_selection(self):
        _, task = self.selected()
        self.mark(task)
        request, _ = self.selected()
        prepared = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        result = json.loads(self.cli('send', data=dict(request=request, reviewed=prepared, confirmed=True)).stdout)
        self.assertNotIn('continuations', result)
        self.assertIn('--plan-task ' + task['id'], result['content'])

    def test_coordinator_owned_research_task_routes_without_binding_or_scope_upgrade(self):
        _, task = self.selected()
        self.mark(task)
        origin = self.base / 'research-owner.json'
        origin.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='codex', session='research')))
        record = self.base / 'state/agent-config/plan-tasks' / (task['id'] + '.json')
        saved = json.loads(record.read_text())
        saved.update(continuation_origin=str(origin), progress=dict(authorized=True, actor='coordinator', scope='reconcile'))
        record.write_text(json.dumps(saved))
        request = dict(lines=self.plan.read_text().splitlines(), kind='line', start=[6, 0], end=[6, 0], source=str(self.plan))
        result = json.loads(self.route_selection(request).stdout)
        self.assertEqual(result['continuations'][0]['origin'], str(origin))
        self.assertFalse(result['continuations'][0]['reselection'])
        self.assertEqual(json.loads(record.read_text()), saved)
        self.assertNotIn('binding', saved)

    def test_reselect_branch_binding_without_worker_requires_existing_owner(self):
        task = self.bound()
        request = dict(lines=self.plan.read_text().splitlines(), kind='line', start=[5, 0], end=[6, 0], source=str(self.plan))
        prepared = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        result = self.cli('send', data=dict(request=request, reviewed=prepared, confirmed=True), ok=False)
        self.assertIn('no matching continuation owner', result.stdout)
        record = self.base / 'state/agent-config/plan-tasks' / (task['id'] + '.json')
        saved = json.loads(record.read_text())
        origin = self.base / 'owner.json'
        identity = dict(workspace=str(self.workspace), adapter='codex', session='coordinator')
        origin.write_text(json.dumps(identity))
        saved['continuation_origin'] = str(origin)
        record.write_text(json.dumps(saved))
        result = json.loads(self.cli('send', data=dict(request=request, reviewed=prepared, confirmed=True)).stdout)
        self.assertEqual(result['continuations'][0]['identity'], identity)

    def routing_worker(self, repo, label):
        origin = self.base / (label + '.json')
        identity = dict(workspace=str(self.workspace), adapter='codex', session=label)
        origin.write_text(json.dumps(identity))
        worker_id = branch_key(repo, 'fix/fixture')
        ledger = repo / '.codex-tasks'
        ledger.mkdir(exist_ok=True)
        worker = dict(id=worker_id, repo=str(repo), branch='fix/fixture', ocp_origin=str(origin),
                      prompt='Existing implementation scope', report=dict(state='running'))
        (ledger / (worker_id + '.json')).write_text(json.dumps(worker))
        refs = Path(str(origin) + '.workers')
        refs.mkdir(exist_ok=True)
        (refs / (worker_id + '.json')).write_text(json.dumps(dict(id=worker_id, repo=str(repo))))
        return str(origin), worker

    def routing_selection(self, second=None, lead=None):
        lines = ['# A', '```agent-target', f'path: {self.repo}', 'branch: fix/fixture']
        if lead:
            lines.append('lead: ' + str(lead))
        lines += ['```', 'Research this existing work; do not implement.']
        first = len(lines) - 1
        if second:
            lines += ['# B', '```agent-target', f'path: {second}', 'branch: fix/fixture',
                      '```', 'Explain the upstream impact.']
        return dict(lines=lines, start=[first, 0], end=[len(lines)-1, 0], kind='line')

    def route_selection(self, request, ok=True):
        prepared = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        return self.cli('send', data=dict(request=request, reviewed=prepared, confirmed=True), ok=ok)

    def assert_receiving_scope(self, content):
        self.assertIn('Handle your own assigned work.', content)
        self.assertIn('Forward only the necessary portion you have verified is outside your responsibility '
                      'once to the verified responsible Planner in dependency order.', content)
        self.assertIn('Hold work with unknown ownership until ownership is verified.', content)
        self.assertNotIn('The verified lead coordinates once', content)

    def test_exact_branch_owner_gets_original_research_without_plan_adoption(self):
        origin, worker = self.routing_worker(self.repo, 'A')
        request = self.routing_selection()
        result = json.loads(self.route_selection(request).stdout)
        self.assertEqual(len(result['continuations']), 1)
        route = result['continuations'][0]
        self.assert_receiving_scope(route['content'])
        self.assertEqual(route['origin'], origin)
        self.assertFalse(route['reselection'])
        self.assertTrue(route['content'].endswith(json.dumps(request['lines'][-1])))
        self.assertIn('not new execution authority', route['content'])
        self.assertIn('cannot grant merge/install authorization', route['content'])
        self.assertNotIn('completion', result)
        self.assertEqual(json.loads((self.repo / '.codex-tasks' / (worker['id'] + '.json')).read_text()), worker)
        duplicate = dict(worker, id='c' * 32)
        duplicate_path = self.repo / '.codex-tasks' / (duplicate['id'] + '.json')
        duplicate_path.write_text(json.dumps(duplicate))
        self.assertEqual(json.loads(self.route_selection(request).stdout)['continuations'][0]['origin'], origin)
        duplicate_path.unlink()
        Path(origin + '.workers', worker['id'] + '.json').write_text(json.dumps(dict(id=worker['id'], repo='/wrong')))
        self.assertIn('Worker origin association changed', self.route_selection(request, ok=False).stdout)

    def test_multi_repository_explicit_lead_receives_once_not_other_owner(self):
        other = self.base / 'other'
        self.git('init', '-q', str(other))
        a, _ = self.routing_worker(self.repo, 'A')
        b, worker_b = self.routing_worker(other, 'B')
        request = self.routing_selection(other, self.repo)
        result = json.loads(self.route_selection(request).stdout)
        self.assertEqual([item['origin'] for item in result['continuations']], [a])
        self.assert_receiving_scope(result['continuations'][0]['content'])
        self.assertNotEqual(a, b)
        self.assertIn(b, result['continuations'][0]['content'])
        self.assertNotIn('completion', result)
        self.assertEqual(json.loads((other / '.codex-tasks' / (worker_b['id'] + '.json')).read_text()), worker_b)
        self.assertFalse((self.base / 'state/agent-config/plan-tasks').exists())

    def test_multi_repository_shared_owner_is_unique_lead(self):
        other = self.base / 'other'
        self.git('init', '-q', str(other))
        a, _ = self.routing_worker(self.repo, 'A')
        _, worker_b = self.routing_worker(other, 'B')
        worker_b['ocp_origin'] = a
        (other / '.codex-tasks' / (worker_b['id'] + '.json')).write_text(json.dumps(worker_b))
        Path(a + '.workers', worker_b['id'] + '.json').write_text(json.dumps(dict(id=worker_b['id'], repo=str(other))))
        result = json.loads(self.route_selection(self.routing_selection(other)).stdout)
        self.assertEqual([item['origin'] for item in result['continuations']], [a])
        self.assert_receiving_scope(result['continuations'][0]['content'])

    def test_multi_repository_ambiguous_or_unverified_lead_fails_before_delivery(self):
        other = self.base / 'other'
        self.git('init', '-q', str(other))
        a, _ = self.routing_worker(self.repo, 'A')
        b, worker_b = self.routing_worker(other, 'B')
        request = self.routing_selection(other)
        result = self.route_selection(request, ok=False)
        self.assertIn('No unique multi-repository lead', result.stdout)
        self.assertIn(a, result.stdout)
        self.assertIn(b, result.stdout)
        request = self.routing_selection(other, self.repo)
        request['lines'].insert(-2, 'lead: ' + str(other))
        request['end'][0] += 1
        self.assertIn('Conflicting explicit integration leads', self.cli('prepare', data=dict(request=request), ok=False).stdout)
        (other / '.codex-tasks' / (worker_b['id'] + '.json')).unlink()
        self.assertIn('no verified owner', self.route_selection(self.routing_selection(other), ok=False).stdout)
        forwarded = json.loads(self.route_selection(self.routing_selection(other, self.repo)).stdout)
        self.assertEqual([item['origin'] for item in forwarded['continuations']], [a])
        self.assert_receiving_scope(forwarded['continuations'][0]['content'])
        self.assertIn('Unassigned secondary scopes', forwarded['continuations'][0]['content'])
        self.assertIn(str(other), forwarded['continuations'][0]['content'])
        self.assertFalse((other / '.codex-tasks' / (worker_b['id'] + '.json')).exists())
        self.assertFalse((self.base / 'state/agent-config/plan-tasks').exists())
        # A stale assignment is not an unassigned scope.
        (other / '.codex-tasks' / (worker_b['id'] + '.json')).write_text(json.dumps(worker_b))
        Path(b + '.workers', worker_b['id'] + '.json').unlink()
        self.route_selection(self.routing_selection(other, self.repo), ok=False)

    def worker(self, task_id=None):
        ledger = self.repo / '.codex-tasks'
        ledger.mkdir(exist_ok=True)
        exclude = self.repo / self.git('rev-parse', '--git-path', 'info/exclude')
        with exclude.open('a') as stream:
            stream.write('\n.codex-tasks/\n')
        data = dict(id=branch_key(self.repo, 'fix/fixture'), repo=str(self.repo), branch='fix/fixture', worktree=str(self.repo),
                    prompt='履歴の作業説明を読みやすくする。\n\nTechnical implementation instructions.',
                    plan_task=task_id, pane='%22', window='@8', pane_pid='456', tmux_server='123',
                    report=dict(state='completed', summary='Worker done, not merged'))
        path = ledger / (data['id'] + '.json')
        path.write_text(json.dumps(data))
        tmux = self.bin / 'tmux'
        tmux.write_text("#!/usr/bin/env python3\nimport json, os, sys\n"
                        "from pathlib import Path\n"
                        "Path(os.environ['HOME'], 'cleanup.json').write_text(json.dumps(sys.argv[1:]))\n"
                        "print('closed')\n")
        tmux.chmod(0o755)
        return path

    def test_reconcile_stale_worker_from_completed_plan_receipt(self):
        task = self.bound()
        path = self.worker(task['id'])
        data = json.loads(path.read_text())
        data['report'] = dict(state='needs-input', summary='Await deployment')
        data['notifications'] = [dict(state='needs-input', delivery='pending')]
        path.write_text(json.dumps(data))
        self.cli('reconcile-worker', data['branch'], ok=False)
        self.assertEqual(json.loads(path.read_text()), data)
        self.cli('finish', '-y')
        completed = json.loads(path.read_text())
        self.assertEqual(completed['report'], data['report'])
        self.assertEqual(completed['notifications'], data['notifications'])
        self.assertEqual(completed['finalized']['commit'], self.git('rev-parse', 'main'))
        # Reproduce the historical discrepancy after branch/worktree deletion.
        stale = dict(completed, worktree=str(self.base / 'deleted-worktree'))
        del stale['finalized']
        path.write_text(json.dumps(stale))
        before = self.plan.read_bytes(), self.done.read_bytes()
        self.cli('reconcile-worker', data['branch'])
        repaired = path.read_bytes()
        self.cli('reconcile-worker', data['branch'])
        self.assertEqual(path.read_bytes(), repaired)
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.assertEqual(json.loads(repaired)['report'], data['report'])
        # Different explicit identity and corrupted Git evidence fail closed.
        record = self.base / 'state/agent-config/plan-tasks' / (task['id'] + '.json')
        evidence = json.loads(record.read_text())
        for change in (dict(branch='refs/heads/other'), dict(repo=str(self.base)),
                       dict(completed=False), dict(receipt=dict(evidence['receipt'], feature=self.git('rev-parse', 'main^')))):
            record.write_text(json.dumps(dict(evidence, **change)))
            self.cli('reconcile-worker', data['branch'], ok=False)
            self.assertEqual(path.read_bytes(), repaired)
        record.write_text(json.dumps(evidence))
        # The existing completion retry also repairs older records, without archival.
        path.write_text(json.dumps(stale))
        self.cli('complete', task['id'])
        self.assertIn('finalized', json.loads(path.read_text()))
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)

    def test_transferred_finish_preflight_without_review_or_merge_action(self):
        for bound in (False, True):
            with self.subTest(bound=bound):
                task_id = self.bound()['id'] if bound else None
                path = self.worker(task_id)
                worker = json.loads(path.read_text())
                worker['execution'] = dict(owner='worker', route=dict(worker))
                # No Merge action: direct explicit approval must reach the same
                # existing gfinish approval boundary, with no Reviewer gate.
                path.write_text(json.dumps(worker))
                self.assertEqual(self.cli('finish-binding').stdout.strip(), task_id or '')
                before = self.git('show-ref')
                result = self.cli('finish', '--fail', '-y', ok=False)
                self.assertEqual(result.returncode, 7, result.stdout + result.stderr)
                self.assertEqual(self.git('show-ref'), before)
                self.assertEqual(json.loads(path.read_text()), worker)
                self.assertFalse((self.base / 'cleanup.json').exists())

    def test_worker_cleanup_only_after_successful_finish(self):
        task = self.bound()
        path = self.worker(task['id'])
        # Completed worker reports, failed merges and cancelled merges cannot clean.
        result = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--cleanup-completed'],
                                cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [])
        self.cli('finish', '--fail', ok=False)
        self.cli('finish', '--cancel')
        self.assertFalse((self.base / 'cleanup.json').exists())
        self.assertNotIn('finalized', json.loads(path.read_text()))
        # An unrelated finalized worker must not be included in targeted cleanup.
        other = dict(json.loads(path.read_text()), id='b' * 32, branch='other', pane='%33',
                     finalized=dict(kind='git-squash', commit='c' * 40))
        other_path = path.parent / ('b' * 32 + '.json')
        other_path.write_text(json.dumps(other))
        self.cli('finish', '-y')
        saved = json.loads(path.read_text())
        self.assertEqual(saved['cleanup'], 'closed')
        self.assertEqual(saved['finalized']['commit'], self.git('rev-parse', 'HEAD'))
        self.assertEqual(saved['report']['state'], 'completed')
        self.assertEqual(json.loads(other_path.read_text()), other)
        args = json.loads((self.base / 'cleanup.json').read_text())
        self.assertEqual(args[:4], ['if-shell', '-F', '-t', '%22'])
        for guard in ('#{pid},123', '#{@codex_delegate_task},' + path.stem,
                      '#{window_id},@8', '#{pane_pid},456'):
            self.assertIn(guard, args[4])
        self.assertIn('#{window_panes},1', args[5])

    def test_unbound_worker_cleanup_uses_explicit_launch_identity(self):
        path = self.worker()
        self.cli('finish', '-y')
        self.assertEqual(json.loads(path.read_text())['cleanup'], 'closed')
        self.assertIn('delegated work (no plan linkage): delegation prompt excerpt: 履歴の作業説明を読みやすくする。', self.done.read_text())
        self.assertEqual(self.done.read_text().count('agent-worker:'), 1)
        stamp = self.done.read_text().split('- [x] ')[1].split(': ', 1)[0]
        self.assertIsNotNone(datetime.fromisoformat(stamp).utcoffset())
        self.cli('complete-worker', 'fix/fixture')
        self.assertEqual(self.done.read_text().count('agent-worker:'), 1)
        self.assertIn('- [ ] same task', self.plan.read_text())

    def test_worker_history_description_provenance(self):
        path = self.worker()
        data = json.loads(path.read_text())
        data['task_description'] = '完了履歴に作業説明と出典を残す'
        path.write_text(json.dumps(data))
        plan_before = self.plan.read_bytes()
        self.cli('finish', '-y')
        self.assertIn('delegation summary: 完了履歴に作業説明と出典を残す', self.done.read_text())
        self.assertNotIn('Technical implementation', self.done.read_text())
        # Recovery uses the persisted original wording when explicitly supplied.
        self.done.write_text('# Done\n')
        data = json.loads(path.read_text())
        data['user_request'] = '完了した作業が何だったか読めるようにしてくれないか？'
        path.write_text(json.dumps(data))
        self.cli('complete-worker', data['branch'])
        self.cli('complete-worker', data['branch'])
        self.assertIn('user request: ' + data['user_request'], self.done.read_text())
        self.assertNotIn('delegation summary:', self.done.read_text())
        self.assertEqual(self.done.read_text().count('agent-worker:'), 1)
        self.assertEqual(self.plan.read_bytes(), plan_before)

    def test_worker_description_bounds_and_legacy_fallback(self):
        description = worker_description(dict(prompt='作業を修正\n' + 'technical ' * 1000))
        self.assertTrue(description.startswith('delegation prompt excerpt (truncated): 作業を修正 '))
        self.assertLess(len(description), 250)
        self.assertNotIn('\n', description)
        self.assertNotIn('<!--', worker_description(dict(prompt='修正 <!-- agent-task:' + 'a' * 32 + ' -->')))
        self.assertEqual(worker_description(dict(branch='fix/legacy')),
                         'description unavailable; branch: fix/legacy')

    def test_worker_recovery_requires_finalized_evidence(self):
        path = self.worker()
        before = self.plan.read_bytes(), self.done.read_bytes()
        self.cli('complete-worker', 'fix/fixture', ok=False)
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.cli('finish', '-y')
        self.done.write_text('# Done\n')
        self.cli('complete-worker', 'fix/fixture')
        self.cli('complete-worker', 'fix/fixture')
        self.assertEqual(self.done.read_text().count('historical completion time unknown'), 1)
        self.assertEqual(self.plan.read_bytes(), before[0])
        data = json.loads(path.read_text())
        data['finalized']['feature'] = self.git('rev-parse', 'HEAD^')
        path.write_text(json.dumps(data))
        self.cli('complete-worker', 'fix/fixture', ok=False)

    def test_unbound_worker_finish_after_source_worktree_removal(self):
        # Run the CLI from tracked source that gfinish actually removes.
        for name in ('bin/agent-task', 'bin/codex-delegate'):
            target = self.repo / name
            target.parent.mkdir(exist_ok=True)
            shutil.copy2(ROOT / name, target)
        # The source checkout actually disappears; retain production imports
        # rather than using a stale hand-maintained transitive module list.
        shutil.copytree(ROOT / 'lib', self.repo / 'lib', dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        self.git('add', 'bin', 'lib')
        self.git('commit', '-qm', 'fixture source')
        feature = self.git('rev-parse', 'HEAD')
        self.git('switch', '-q', 'main')
        linked = self.base / 'linked'
        self.git('worktree', 'add', '-q', str(linked), 'fix/fixture')
        path = self.worker()
        data = json.loads(path.read_text())
        data['worktree'] = str(linked)
        path.write_text(json.dumps(data))
        other = dict(data, id='b' * 32, branch='other', pane='%33',
                     finalized=dict(kind='git-squash', commit='c' * 40))
        other_path = path.with_name(other['id'] + '.json')
        other_path.write_text(json.dumps(other))
        plan_before = self.plan.read_bytes()

        result = subprocess.run(['./bin/agent-task', 'finish', '-y'], cwd=linked,
                                env=dict(self.env, PYTHONDONTWRITEBYTECODE='1'),
                                text=True, capture_output=True)
        self.assertFalse(linked.exists(), result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        saved = json.loads(path.read_text())
        self.assertEqual(saved['finalized'], dict(kind='git-squash', feature=feature,
                         default_ref='refs/heads/main', commit=self.git('rev-parse', 'main')))
        self.assertEqual(saved['cleanup'], 'closed')
        self.assertIn('delegated work (no plan linkage): delegation prompt excerpt: 履歴の作業説明を読みやすくする。', self.done.read_text())
        self.assertEqual(self.done.read_text().count('agent-worker:' + data['id']), 1)
        self.cli('complete-worker', data['branch'])
        self.assertEqual(self.done.read_text().count('agent-worker:' + data['id']), 1)
        self.assertEqual(self.plan.read_bytes(), plan_before)
        self.assertEqual(json.loads(other_path.read_text()), other)
        args = json.loads((self.base / 'cleanup.json').read_text())
        self.assertEqual(args[:4], ['if-shell', '-F', '-t', '%22'])
        for guard in ('#{pid},123', '#{@codex_delegate_task},' + data['id'],
                      '#{window_id},@8', '#{pane_pid},456'):
            self.assertIn(guard, args[4])
        self.assertIn('#{window_panes},1', args[5])

    def test_bound_worker_finish_after_source_worktree_removal(self):
        task = self.bound()
        for name in ('bin/agent-task', 'bin/codex-delegate'):
            target = self.repo / name
            target.parent.mkdir(exist_ok=True)
            shutil.copy2(ROOT / name, target)
        # The source checkout actually disappears; retain production imports
        # rather than using a stale hand-maintained transitive module list.
        shutil.copytree(ROOT / 'lib', self.repo / 'lib', dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        self.git('add', 'bin', 'lib')
        self.git('commit', '-qm', 'fixture source')
        self.git('switch', '-q', 'main')
        linked = self.base / 'linked'
        self.git('worktree', 'add', '-q', str(linked), 'fix/fixture')
        path = self.worker(task['id'])
        data = json.loads(path.read_text())
        data['worktree'] = str(linked)
        path.write_text(json.dumps(data))
        result = subprocess.run(['./bin/agent-task', 'finish', '-y'], cwd=linked,
                                env=dict(self.env, PYTHONDONTWRITEBYTECODE='1'),
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(linked.exists())
        self.assertEqual(json.loads(path.read_text())['finalized']['commit'], self.git('rev-parse', 'main'))
        self.assertEqual(self.done.read_text().count('agent-task:' + task['id']), 1)
        self.assertNotIn(task['id'], self.plan.read_text())

    def test_workspace_registration(self):
        custom = self.base / 'selected workspace'
        custom.mkdir()
        self.plan = self.plan.rename(custom / 'plan.md')
        self.env['COCKPIT_WORKSPACE'] = str(custom)
        del self.env['DONE_FILE']
        for destination in (custom / 'done.md', self.done):
            if destination == self.done:
                self.env['DONE_FILE'] = str(self.done)
            _, data = self.selected()
            record = self.base / 'state/agent-config/plan-tasks' / (data['id'] + '.json')
            saved = json.loads(record.read_text())
            self.assertEqual(saved['source'], str(self.plan))
            self.assertEqual(saved['done'], str(destination))

    def test_default_registration_and_pending_history_migration(self):
        self.env.pop('DONE_FILE')
        _, data = self.selected()
        target = self.base / 'cockpit-workspace/done.md'
        self.assertEqual(data['done'], str(target))
        record = self.base / 'state/agent-config/plan-tasks' / (data['id'] + '.json')
        old = self.base / '.local/share/Cryptomator/mnt/valut-e/done.md'
        old.parent.mkdir(parents=True)
        old.write_text('old history\n')
        saved = json.loads(record.read_text())
        saved['done'] = str(old)
        record.write_text(json.dumps(saved))
        isolated = record.with_name('b' * 32 + '.json')
        isolated.write_text(json.dumps(dict(saved, id='b' * 32, done=str(self.done))))
        target.parent.mkdir(exist_ok=True)
        target.write_text('existing target\n')
        self.cli('migrate-history')
        self.cli('migrate-history')
        self.assertEqual(json.loads(record.read_text())['done'], str(target))
        self.assertEqual(json.loads(isolated.read_text())['done'], str(self.done))
        self.assertEqual(old.read_text(), 'old history\n')
        self.assertEqual(target.read_text(), 'existing target\nold history\n')
        backups = list(target.parent.glob('done.md.before-migration-*'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), 'existing target\n')
        configured = self.base / 'configured-history.md'
        configured.write_text('configured history\n')
        self.cli('migrate-history', str(configured))
        self.assertIn('configured history', target.read_text())
        self.assertEqual(configured.read_text(), 'configured history\n')

    def test_historical_duplicate_does_not_override_branch_record(self):
        path = self.worker()
        duplicate = dict(json.loads(path.read_text()), id='b' * 32)
        (path.parent / ('b' * 32 + '.json')).write_text(json.dumps(duplicate))
        self.cli('finish', '-y')
        self.assertIn('finalized', json.loads(path.read_text()))
        self.assertEqual(json.loads((path.parent / (duplicate['id'] + '.json')).read_text()), duplicate)

    def test_finalization_failure_after_merge_retains_worker(self):
        task = self.bound()
        path = self.worker(task['id'])
        command = self.bin / 'gfinish'
        command.write_text(command.read_text() + "sys.exit(9)\n")
        self.cli('finish', '-y', ok=False)
        self.assertFalse((self.base / 'cleanup.json').exists())
        self.assertNotIn('finalized', json.loads(path.read_text()))

    def test_failed_plan_archive_retains_worker(self):
        task = self.bound()
        path = self.worker(task['id'])
        self.plan.write_text('Missing task marker\n')
        self.cli('finish', '-y', ok=False)
        self.assertFalse((self.base / 'cleanup.json').exists())
        self.assertNotIn('finalized', json.loads(path.read_text()))
        self.assertTrue(json.loads(self.cli('list').stdout)[0]['merged'])

    def test_selection_inside_bullet_retains_owning_identity(self):
        request, original = self.selected()
        self.mark(original)
        request['lines'] = self.plan.read_text().splitlines()
        for start, end, kind in [([6, 0], [6, 0], 'line'),
                                 ([5, 0], [5, 0], 'line'),
                                 ([5, 2], [6, 9], 'character'),
                                 ([5, 0], [6, 3], 'character')]:
            request.update(start=start, end=end, kind=kind)
            task = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
            self.assertEqual(task['completion']['id'], original['id'])
            self.assertEqual((task['completion']['start'], task['completion']['end']), (5, 7))
            self.assertTrue(task['prompt'])
            sent = json.loads(self.cli('send', data=dict(request=request, reviewed=task, confirmed=True)).stdout)
            self.assertEqual(sent['completion']['id'], original['id'])
            self.assertTrue(sent['content'].endswith(task['prompt']))
        request.update(start=[5, 0], end=[7, 0], kind='character')
        self.assertIsNotNone(json.loads(self.cli('prepare', data=dict(request=request)).stdout)['completion'])

    def test_nested_selection_owns_whole_bullet_and_adjacent_bullets_have_distinct_ids(self):
        for root in ('- task', '- [ ] task'):
            with self.subTest(root=root):
                self.plan.write_text('## Tasks\n' + root + '\n  continuation\n\n'
                                     '  - child\n    - grandchild\n  - child sibling\n' + root + '\n')
                # First submission starts on unmarked continuation text.
                request, original = self.selected(index=2)
                self.assertEqual((original['start'], original['end']), (5, 11))
                self.mark(original)
                request['lines'] = self.plan.read_text().splitlines()
                for line in (6, 8, 9, 10):
                    request.update(start=[line, 2], end=[line, 5], kind='character')
                    task = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
                    self.assertEqual(task['prompt'], request['lines'][line][2:5])
                    self.assertEqual(task['completion']['id'], original['id'])
                    self.assertEqual((task['completion']['start'], task['completion']['end']), (5, 11))
                # Half-open selection may end at the next root's first column.
                request.update(start=[9, 4], end=[11, 0])
                task = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
                self.assertEqual(task['completion']['id'], original['id'])
                request['end'] = [11, 1]
                crossed = json.loads(self.cli('prepare', data=dict(request=request)).stdout)['completion']
                self.assertEqual([item['start'] for item in crossed], [5, 11])
                self.assertEqual(crossed[0]['id'], original['id'])
                _, adjacent = self.selected(index=7)
                self.assertNotEqual(adjacent['id'], original['id'])
                self.assertEqual((adjacent['start'], adjacent['end']), (11, 12))
                new_plan, new_done = move(self.plan.read_text(), '', original['id'])
                self.assertTrue(new_plan.endswith(root + '\n'))
                self.assertNotIn('continuation', new_plan)
                self.assertIn('  - child\n    - grandchild\n  - child sibling\n', new_done)

    def test_multi_bullet_selection_reuses_ids_and_finalizes_only_bound_item(self):
        self.plan.write_text('## Tasks\n- one\n- [ ] two\n- three\n')
        request, first = self.selected()
        self.mark(first)
        request.update(lines=self.plan.read_text().splitlines(), start=[5, 0], end=[7, 0])
        def send():
            task = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
            sent = json.loads(self.cli('send', data=dict(request=request, reviewed=task, confirmed=True)).stdout)
            self.assertEqual(task['prompt'], '\n'.join(request['lines'][5:8]))
            self.assertTrue(sent['content'].endswith('Selected text:\n' + task['prompt']))
            for item in sent['completion']:
                self.assertIn(item['id'], sent['content'])
            self.assertIn('not branch mappings', sent['content'])
            return sent['completion']
        items = send()
        ids = [item['id'] for item in items]
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(ids[0], first['id'])
        for item in items[1:]:
            self.mark(item)
        marked = self.plan.read_text()
        request['lines'] = marked.splitlines()
        self.assertEqual([item['id'] for item in send()], ids)
        self.assertEqual(self.plan.read_text(), marked)
        self.assertEqual(self.cli('finish-binding').stdout.strip(), '')
        self.cli('complete', ids[1], ok=False)
        self.cli('bind', ids[0])
        self.cli('finish', '-y', '-m', 'selected first only')
        remaining = self.plan.read_text()
        self.assertNotIn(ids[0], remaining)
        for task_id in ids[1:]:
            self.assertIn(task_id, remaining)
            self.assertNotIn(task_id, self.done.read_text())
            self.cli('complete', task_id, ok=False)

    def grouped(self):
        self.plan.write_text('## Tasks\n- one\n- two\n- unrelated\n')
        items = []
        for index in (1, 2, 3):
            _, item = self.selected(index=index)
            self.mark(item)
            items.append(item['id'])
        self.cli('bind', *items[:2])
        self.cli('bind', items[1], items[0])  # Repeating does not reorder or duplicate.
        self.assertEqual(self.cli('finish-binding').stdout.strip(), items[0])
        return items

    def test_explicit_group_finalizes_only_associated_items(self):
        ids = self.grouped()
        before = self.plan.read_text()
        self.cli('complete', ids[1], ok=False)
        self.assertEqual(self.plan.read_text(), before)
        worker = self.worker(ids[0])
        data = json.loads(worker.read_text())
        data['plan_tasks'] = ids[:2]
        worker.write_text(json.dumps(data))
        self.cli('finish', '-y', '-m', 'grouped implementation')
        for identity in ids[:2]:
            self.assertNotIn(identity, self.plan.read_text())
            self.assertEqual(self.done.read_text().count(identity), 1)
            self.cli('complete', identity)
            self.cli('finish-success', identity)
        records = {item['id']: item for item in json.loads(self.cli('list').stdout)}
        self.assertEqual(records[ids[0]]['receipt'], records[ids[1]]['receipt'])
        self.assertTrue(records[ids[0]]['completed'] and records[ids[1]]['completed'])
        self.assertNotIn('binding', records[ids[2]])
        self.assertIn(ids[2], self.plan.read_text())
        self.assertNotIn(ids[2], self.done.read_text())
        self.assertIn('finalized', json.loads(worker.read_text()))
        for identity in ids[:2]:
            self.assertEqual(self.done.read_text().count(identity), 1)

    def test_group_archive_recovery_keeps_receipts_and_worker_pending(self):
        ids = self.grouped()
        worker = self.worker(ids[0])
        marker = ' <!-- agent-task:' + ids[1] + ' -->'
        self.plan.write_text(self.plan.read_text().replace(marker, ''))
        result = self.cli('finish', '-y', ok=False)
        self.assertIn('plan completion pending', result.stdout)
        records = {item['id']: item for item in json.loads(self.cli('list').stdout)}
        self.assertTrue(records[ids[0]]['completed'])
        self.assertNotIn('completed', records[ids[1]])
        self.assertEqual(records[ids[0]]['receipt'], records[ids[1]]['receipt'])
        self.assertTrue(Path(records[ids[0]]['binding']).exists())
        self.assertNotIn('finalized', json.loads(worker.read_text()))
        self.cli('reconcile-worker', 'fix/fixture', ok=False)
        self.plan.write_text(self.plan.read_text().replace('- two', '- two' + marker))
        self.cli('complete', ids[1])
        self.cli('complete', ids[0])
        self.cli('reconcile-worker', 'fix/fixture')
        self.assertFalse(Path(records[ids[0]]['binding']).exists())
        for identity in ids[:2]:
            self.assertEqual(self.done.read_text().count(identity), 1)
        self.assertIn(ids[2], self.plan.read_text())

    def test_group_receipts_retry_after_partial_recording_and_cleanup_failure(self):
        ids = self.grouped()
        merge = self.squash()
        # Simulate interruption between the durable writes for individual IDs.
        import plan_completion as plans
        from unittest.mock import patch
        original = plans.write
        def interrupted(path, data):
            if data.get('id') == ids[1] and data.get('merged'):
                raise OSError('interrupted receipt write')
            original(path, data)
        with patch.dict(os.environ, self.env), patch.object(plans, 'write', interrupted), patch.object(plans, 'git', side_effect=lambda *a, **kw: subprocess.run(['git', *a], cwd=self.repo, env=self.env, text=True, capture_output=True, check=kw.get('check', True))):
            with self.assertRaisesRegex(OSError, 'interrupted receipt'):
                plans.finish_record(ids[0], 'refs/heads/main', merge)
        self.cli('complete', ids[0], ok=False)
        self.cli('finish-record', ids[0], 'refs/heads/main', merge)
        self.cli('finish-record', ids[1], 'refs/heads/main', merge)
        self.git('switch', '-q', 'fix/fixture')
        self.cli('bind', ids[2], ok=False)
        self.git('switch', '-q', 'main')
        records = {item['id']: item for item in json.loads(self.cli('list').stdout)}
        binding = Path(records[ids[0]]['binding'])
        original_binding = binding.read_text()
        before = self.plan.read_text(), self.done.read_text()
        binding.write_text(json.dumps(dict(id=ids[0], ids=ids)))
        self.cli('complete', ids[1], ok=False)
        self.assertEqual((self.plan.read_text(), self.done.read_text()), before)
        binding.write_text(original_binding)
        self.cli('complete', ids[1])
        for identity in ids[:2]:
            self.assertEqual(self.done.read_text().count(identity), 1)
        self.assertIn(ids[2], self.plan.read_text())

    @unittest.skipUnless(os.environ.get('REAL_GFINISH'), 'set REAL_GFINISH')
    def test_real_external_finish_explicit_group(self):
        ids = self.grouped()
        (self.bin / 'gfinish').unlink()
        (self.bin / 'gfinish').symlink_to(os.environ['REAL_GFINISH'])
        remote = self.base / 'remote.git'
        self.git('init', '--bare', '-q', '-b', 'main', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        self.git('push', '-q', 'origin', 'main', 'HEAD')
        self.env['AGENT_APPROVAL_DIR'] = str(self.base / 'approval')
        self.cli('finish', '-y', ok=False)
        self.assertNotIn(ids[0], self.done.read_text())
        self.env.pop('AGENT_APPROVAL_DIR')
        # Isolated human CLI success; no agent approval marker is fabricated.
        self.cli('finish', '-y', '-m', 'grouped fixture squash')
        for identity in ids[:2]:
            self.assertEqual(self.done.read_text().count(identity), 1)
        self.assertIn(ids[2], self.plan.read_text())

    def test_pr_group_reconciles_together(self):
        self.github_fixture()
        ids = self.grouped()
        self.cli('bind-pr', ids[1], self.pr_url)
        self.cli('reconcile')
        self.assertNotIn(ids[0], self.done.read_text())
        self.pr.update(state='closed', merged=True, merged_at='2026-12-05T01:00:00Z', merge_commit_sha='a' * 40)
        self.pr_file.write_text(json.dumps(self.pr))
        # Recover an interruption after only the anchor receipt was persisted.
        path = self.base / 'state/agent-config/plan-tasks' / (ids[0] + '.json')
        first = json.loads(path.read_text())
        first.update(merged=True, receipt=dict(kind='github-pr', url=self.pr['html_url'],
                     id=self.pr['id'], merged_at=self.pr['merged_at'], commit=self.pr['merge_commit_sha']))
        path.write_text(json.dumps(first))
        self.cli('reconcile')
        self.cli('reconcile')
        for identity in ids[:2]:
            self.assertEqual(self.done.read_text().count(identity), 1)
        self.assertIn(ids[2], self.plan.read_text())

    def test_multi_selection_uses_owners_and_excludes_half_open_next_root(self):
        self.plan.write_text('## Tasks\n- one\n  continuation\n  - nested\n'
                             '- two\n  - child\n    detail\n- three\n')
        request, first = self.selected(index=2)
        self.mark(first)
        request.update(lines=self.plan.read_text().splitlines(), kind='character',
                       start=[6, 3], end=[11, 0])
        task = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        self.assertEqual([(item['start'], item['end']) for item in task['completion']], [(5, 8), (8, 11)])
        self.assertEqual(task['completion'][0]['id'], first['id'])
        self.assertEqual(task['prompt'], 'ontinuation\n  - nested\n- two\n  - child\n    detail\n')
        request['end'] = [11, 2]
        task = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        self.assertEqual([item['start'] for item in task['completion']], [5, 8, 11])

    def test_text_outside_eligible_bullet_has_no_task_identity(self):
        request, _ = self.selected()
        request['lines'] += ['# Outside', 'ordinary prose', '  indented prose',
                             '- [x] completed', '  completed detail']
        for line in (10, 11, 12, 13, 14):
            request.update(start=[line, 0], end=[line, 0])
            self.assertIsNone(json.loads(self.cli('prepare', data=dict(request=request)).stdout)['completion'])

    def squash(self):
        self.git('switch', '-q', 'main')
        self.git('merge', '--squash', 'fix/fixture')
        self.git('commit', '-qm', 'squash')
        return self.git('rev-parse', 'HEAD')

    def test_finish_receipt_precedes_cleanup_and_recovers(self):
        data = self.bound()
        before = self.plan.read_bytes(), self.done.read_bytes()
        self.cli('finish-record', data['id'], 'refs/heads/main', self.git('rev-parse', 'main'), ok=False)
        self.cli('finish-success', data['id'], ok=False)
        commit = self.squash()
        self.cli('finish-record', data['id'], 'refs/heads/main', commit)
        self.cli('finish-record', data['id'], 'refs/heads/main', commit)
        record = json.loads(self.cli('list').stdout)[0]
        self.assertTrue(Path(record['binding']).exists())
        self.assertEqual(record['receipt']['commit'], commit)
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        # Cleanup failed: the feature remains, but explicit archive recovery works.
        self.cli('complete', data['id'])
        self.cli('finish-success', data['id'])
        self.cli('finish-record', data['id'], 'refs/heads/main', commit)
        self.assertEqual(self.done.read_text().count(data['id']), 1)
        self.assertFalse(Path(record['binding']).exists())

    def test_branch_deletion_alone_is_not_merge_evidence(self):
        data = self.bound()
        self.git('switch', '-q', 'main')
        self.git('branch', '-D', 'fix/fixture')
        self.cli('finish-success', data['id'], ok=False)
        self.cli('complete', data['id'], ok=False)
        self.assertNotIn(data['id'], self.done.read_text())

    def test_explicit_retarget_preserves_identity_and_rejects_old_repo(self):
        _, data = self.selected()
        self.mark(data)
        other = self.base / 'other'
        self.git('clone', '-q', str(self.repo), str(other))
        self.cli('retarget', data['id'], str(other))
        record = json.loads(self.cli('list').stdout)[0]
        self.assertEqual(record['id'], data['id'])
        self.assertEqual(record['source'], data['source'])
        self.cli('bind', data['id'], ok=False)
        # Re-selecting the old routing target cannot silently undo correction.
        request = dict(lines=self.plan.read_text().splitlines(), start=[5, 0], end=[6, 0], kind='line', source=str(self.plan))
        task = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        self.cli('send', data=dict(request=request, reviewed=task, confirmed=True), ok=False)
        self.repo = other
        self.cli('bind', data['id'])
        self.cli('retarget', data['id'], str(other), ok=False)

    def test_pr_rejects_fork_stale_commit_and_already_merged(self):
        self.github_fixture()
        data = self.bound()
        original = json.loads(json.dumps(self.pr))
        for kind in ('fork', 'stale', 'merged'):
            self.pr = json.loads(json.dumps(original))
            if kind == 'fork':
                self.pr['head']['repo']['full_name'] = 'elsewhere/repo'
            elif kind == 'stale':
                self.pr['head']['sha'] = self.git('rev-parse', 'main')
            else:
                self.pr.update(merged=True, state='closed')
            self.pr_file.write_text(json.dumps(self.pr))
            self.cli('bind-pr', data['id'], self.pr_url, ok=False)
        self.pr_file.write_text(json.dumps(original))
        self.cli('bind-pr', data['id'], self.pr_url)
        original['head']['sha'] = 'a' * 40
        original.update(merged=True, state='closed', merged_at='today', merge_commit_sha='b' * 40)
        self.pr_file.write_text(json.dumps(original))
        self.cli('reconcile', ok=False)
        self.assertNotIn(data['id'], self.done.read_text())

    def test_old_integrated_callback_works_through_wrapper(self):
        data = self.bound()
        self.worker(data['id'])
        tmux = self.bin / 'tmux'
        tmux.write_text(tmux.read_text().replace(
            "print('closed')", "with Path(os.environ['HOME'], 'cleanup-calls').open('a') as stream: stream.write('cleanup\\n')\nprint('closed')"))
        command = self.bin / 'gfinish'
        script = command.read_text()
        script = script.replace("branch = git('branch', '--show-current')", "task = subprocess.check_output(['agent-task', 'finish-binding'], text=True).strip()\nbranch = git('branch', '--show-current')")
        script += "subprocess.run(['agent-task', 'finish-success', task], check=True)\n"
        command.write_text(script)
        self.cli('finish', '-y')
        self.assertEqual(self.done.read_text().count(data['id']), 1)
        self.assertEqual((self.base / 'cleanup-calls').read_text(), 'cleanup\n')

    def test_pr_explicit_refresh_and_legacy_association_guidance(self):
        self.github_fixture()
        data = self.bound()
        self.cli('bind-pr', data['id'], self.pr_url)
        (self.repo / 'file').write_text('additional work\n')
        self.git('commit', '-qam', 'additional')
        self.pr['head']['sha'] = self.git('rev-parse', 'HEAD')
        self.pr_file.write_text(json.dumps(self.pr))
        self.assertIn('refresh with agent-task bind-pr', self.cli('reconcile', ok=False).stdout)
        self.cli('bind-pr', data['id'], self.pr_url)
        record_path = Path(self.env['XDG_STATE_HOME']) / 'agent-config/plan-tasks' / (data['id'] + '.json')
        record = json.loads(record_path.read_text())
        record['pr'] = dict(url=self.pr_url, id=self.pr['id'])
        record_path.write_text(json.dumps(record))
        self.assertIn('refresh with agent-task bind-pr', self.cli('reconcile', ok=False).stdout)
        self.cli('bind-pr', data['id'], self.pr_url)
        self.pr.update(merged=True, state='closed', merged_at='today', merge_commit_sha='b' * 40)
        self.pr_file.write_text(json.dumps(self.pr))
        self.cli('reconcile')
        self.assertIn(data['id'], self.done.read_text())

    def test_plain_selection_children_and_persistent_recovery(self):
        self.plan.write_text('## Repository tasks\n- same task\n  - child\n    detail\n\n- same task\n')
        data = self.bound()
        # Fresh processes after losing all chat history use durable IDs only.
        records = json.loads(self.cli('list').stdout)
        self.assertEqual(records[0]['id'], data['id'])
        self.assertEqual(records[0]['branch'], 'refs/heads/fix/fixture')
        self.cli('finish', '-y')
        self.assertIn('- same task\n', self.plan.read_text())
        self.assertNotIn('child', self.plan.read_text())
        self.assertIn('  - child\n    detail', self.done.read_text())
        stamp = self.done.read_text().split('- [x] ')[1].split(': ', 1)[0]
        self.assertIsNotNone(datetime.fromisoformat(stamp).utcoffset())
        self.cli('complete', data['id'])
        self.assertEqual(self.done.read_text().count(data['id']), 1)

    @unittest.skipUnless(os.environ.get('REAL_GFINISH'), 'set REAL_GFINISH to test external implementation')
    def test_transferred_direct_finish_without_review_still_requires_approval_marker(self):
        (self.bin / 'gfinish').unlink()
        (self.bin / 'gfinish').symlink_to(os.environ['REAL_GFINISH'])
        path = self.worker()
        worker = json.loads(path.read_text())
        worker['execution'] = dict(owner='worker', route=dict(worker))
        path.write_text(json.dumps(worker))
        self.real_remote()
        self.env['AGENT_APPROVAL_DIR'] = str(self.base / 'missing-approval')
        before = self.git('show-ref'), self.plan.read_bytes(), self.done.read_bytes()
        result = self.cli('finish', '-y', ok=False)
        self.assertIn('exactly A', result.stderr)
        self.assertEqual((self.git('show-ref'), self.plan.read_bytes(), self.done.read_bytes()), before)
        self.assertEqual(json.loads(path.read_text()), worker)
        self.assertFalse((self.base / 'cleanup.json').exists())

    @unittest.skipUnless(os.environ.get('REAL_GFINISH'), 'set REAL_GFINISH to test external implementation')
    def test_real_external_finish_approval_denial_and_human_cli_merge(self):
        # Real Git + installed gfinish, local bare remote, disposable notes only.
        # No approval markers are manufactured. Success below is human CLI mode,
        # not an exact-approved agent session end-to-end test.
        (self.bin / 'gfinish').unlink()
        (self.bin / 'gfinish').symlink_to(os.environ['REAL_GFINISH'])
        data = self.bound()
        worker = self.worker(data['id'])
        remote = self.base / 'remote.git'
        self.git('init', '--bare', '-q', '-b', 'main', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        self.git('push', '-q', 'origin', 'main', 'HEAD')
        self.env['AGENT_APPROVAL_DIR'] = str(self.base / 'approval')
        before = self.plan.read_bytes(), self.done.read_bytes()
        result = self.cli('finish', '-y', ok=False)
        self.assertIn('exactly A', result.stderr)
        self.assertFalse((self.base / 'cleanup.json').exists())
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.env.pop('AGENT_APPROVAL_DIR')
        cancelled = subprocess.run([str(ROOT / 'bin/agent-task'), 'finish', '-m', 'cancelled'],
                                   cwd=self.repo, env=self.env, input='n\n', text=True, capture_output=True)
        self.assertEqual(cancelled.returncode, 0, cancelled.stdout + cancelled.stderr)
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.cli('complete', data['id'], ok=False)
        self.cli('finish', '-y', '-m', 'fixture real squash')
        self.assertEqual(self.git('branch', '--show-current'), 'main')
        self.assertIn(data['id'], self.done.read_text())
        self.assertNotIn(data['id'], self.plan.read_text())
        self.assertEqual(json.loads(worker.read_text())['cleanup'], 'closed')

    @unittest.skipUnless(os.environ.get('LEGACY_GFINISH'), 'set LEGACY_GFINISH')
    def test_installed_old_integrated_finish_through_wrapper(self):
        (self.bin / 'gfinish').unlink()
        (self.bin / 'gfinish').symlink_to(os.environ['LEGACY_GFINISH'])
        self.real_remote()
        data = self.bound()
        self.cli('finish', '-y', '-m', 'legacy integration')
        self.assertEqual(self.done.read_text().count(data['id']), 1)
        record = json.loads(self.cli('list').stdout)[0]
        self.assertEqual(record['receipt']['kind'], 'git-squash')

    @unittest.skipUnless(os.environ.get('REAL_GFINISH'), 'set REAL_GFINISH')
    def test_real_cleanup_failure_receipt_and_complete_recovery(self):
        self.real_remote()
        data = self.bound()
        hook = self.base / 'remote.git/hooks/pre-receive'
        hook.write_text("#!/bin/sh\nwhile read old new ref; do\n"
                        "  if test \"$new\" = 0000000000000000000000000000000000000000; then exit 1; fi\n"
                        "done\n")
        hook.chmod(0o755)
        before = self.plan.read_bytes(), self.done.read_bytes()
        result = self.real_direct('-y', '-m', 'cleanup failure')
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('agent-task complete ' + data['id'], result.stderr)
        record = json.loads(self.cli('list').stdout)[0]
        self.assertTrue(record['merged'])
        self.assertFalse(record.get('completed'))
        self.assertTrue(Path(record['binding']).exists())
        self.assertEqual(record['receipt']['commit'], self.git('rev-parse', 'main'))
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.cli('complete', data['id'])
        self.cli('complete', data['id'])
        self.assertEqual(self.done.read_text().count(data['id']), 1)

    def real_direct(self, *args, input=None):
        return subprocess.run([os.environ['REAL_GFINISH'], *args], cwd=self.repo,
                              env=self.env, input=input, text=True, capture_output=True)

    def real_remote(self):
        remote = self.base / 'remote.git'
        self.git('init', '--bare', '-q', '-b', 'main', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        self.git('push', '-q', 'origin', 'main', 'HEAD')
        self.env.pop('AGENT_APPROVAL_DIR', None)

    def real_tmux_finish(self, retained=False, peer_activity=False, wrapper=False,
                         unknown_activity=False, split_delegate=False, cache_renderer=None):
        """Installed gfinish in human CLI mode; no live pane or A marker."""
        self.real_remote()
        primary = self.repo
        linked = self.base / 'linked'
        self.git('worktree', 'add', '-q', '-b', 'fix/linked', str(linked))
        self.repo = linked
        data = self.bound()
        ledger = primary / '.codex-tasks'
        ledger.mkdir()
        socket = str(self.base / 'tmux.sock')
        executable = shutil.which('tmux')
        def tmux(*args, ok=True):
            result = subprocess.run([executable, '-S', socket, *args],
                                    capture_output=True, text=True)
            if ok:
                self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'fixture')
        self.addCleanup(lambda: tmux('kill-server', ok=False))
        pane = tmux('new-window', '-d', '-P', '-F', '#{pane_id}')
        server, window, pid = tmux('display-message', '-p', '-t', pane,
                                   '#{pid}\t#{window_id}\t#{pane_pid}').split('\t')
        worker_id = branch_key(primary, 'fix/linked')
        tmux('set-option', '-p', '-t', pane, '@codex_delegate_task', worker_id)
        worker = dict(id=worker_id, repo=str(primary), branch='fix/linked', worktree=str(linked),
                      plan_task=data['id'], pane=pane, window=window,
                      pane_pid=pid, tmux_server=server,
                      report=dict(state='completed', summary='fixture worker'))
        if split_delegate:
            worker['window'] = None
        path = ledger / (worker_id + '.json')
        path.write_text(json.dumps(worker))
        self.env.update(TMUX=socket + ',0,0', TMUX_PANE=pane)
        peer = tmux('split-window', '-d', '-t', pane, '-P', '-F', '#{pane_id}') if retained else None
        def status(target, state='working'):
            result = subprocess.run(['bash', str(ROOT / 'scripts/agent-tmux-status'), state],
                                    env=dict(self.env, TMUX_PANE=target), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        if cache_renderer:
            # A real control client gives --sync the client width it requires.
            # Load only the configured refresh, not the user's full tmux config.
            client = subprocess.Popen([executable, '-S', socket, '-C', 'attach-session', '-t', 'fixture'],
                                      stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            def detach():
                client.stdin.close()
                client.wait(timeout=5)
            self.addCleanup(detach)
            def wait_for(check):
                until = time.monotonic() + 3
                while time.monotonic() < until:
                    if check():
                        return
                    time.sleep(0.02)
                self.fail('timed out waiting for configured status refresh')
            wait_for(lambda: bool(tmux('list-clients', '-F', '#{client_width}')))
            tmux('rename-window', '-t', pane, 'finalized-worker')
            active_peer = tmux('new-window', '-d', '-n', 'active-peer', '-P', '-F', '#{pane_id}')
            tmux('set-option', '-g', '@tmux_spinner_frame', '0')
            refreshes = self.base / 'refreshes'
            hook = 'bash ' + shlex.quote(cache_renderer) + ' --sync; printf x >> ' + shlex.quote(str(refreshes))
            tmux('set-option', '-g', '@agent_status_hook', hook)
            status(active_peer)
        status(peer if peer_activity else pane)
        if unknown_activity:
            tmux('set-option', '-wu', '-t', pane, '@agent_status_pane')
        activity = tmux('show-options', '-w', '-t', pane)
        if cache_renderer:
            wait_for(lambda: refreshes.exists() and len(refreshes.read_text()) == 2)
            cached = lambda: '\n'.join(tmux('show-options', '-qv', '-t', 'fixture', '@tmux_window_row' + str(row))
                                       for row in range(5))
            rendered = lambda: '\n'.join(tmux('display-message', '-p', '-t', 'fixture', '#{E:@tmux_window_row' + str(row) + '}')
                                         for row in range(5))
            self.assertEqual(cached().count('@tmux_spinner_frame'), 2)
            self.assertIn('finalized-worker |', rendered())
            peer_options = tmux('show-options', '-w', '-t', active_peer)
            before_cache = cached()
        # Denied, cancelled and failed direct finalization must preserve activity.
        self.env['AGENT_APPROVAL_DIR'] = str(self.base / 'missing-approval')
        self.assertNotEqual(self.real_direct('-y').returncode, 0)
        self.env.pop('AGENT_APPROVAL_DIR')
        self.assertEqual(self.real_direct('-m', 'cancel', input='n\n').returncode, 0)
        original = (linked / 'file').read_text()
        (linked / 'file').write_text('uncommitted fixture change\n')
        self.assertNotEqual(self.real_direct('-y').returncode, 0)
        (linked / 'file').write_text(original)
        self.assertEqual(path.read_text(), json.dumps(worker))
        self.assertEqual(tmux('show-options', '-w', '-t', pane), activity)
        if cache_renderer:
            self.assertEqual(refreshes.read_text(), 'xx')
        if wrapper:
            (self.bin / 'gfinish').unlink()
            (self.bin / 'gfinish').symlink_to(os.environ['REAL_GFINISH'])
            result = self.cli('finish', '-y', '-m', 'real tmux wrapper')
        else:
            result = self.real_direct('-y', '-m', 'real tmux direct')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(linked.exists())
        self.repo = primary
        saved = json.loads(path.read_text())
        self.assertEqual(saved['finalized']['commit'], self.git('rev-parse', 'main'))
        self.assertEqual(saved['report'], worker['report'])
        self.assertEqual(self.done.read_text().count(data['id']), 1)
        panes = tmux('list-panes', '-a', '-F', '#{pane_id}').splitlines()
        if cache_renderer:
            if peer_activity or unknown_activity:
                self.assertEqual(refreshes.read_text(), 'xx')
                self.assertEqual(cached(), before_cache)
            else:
                self.assertIn(pane, panes)
                self.assertEqual(tmux('display-message', '-p', '-t', pane, '#{@agent_status}'), '')
                try:
                    wait_for(lambda: len(refreshes.read_text()) == 3)
                except AssertionError:
                    self.fail('status cleared but refresh count=' + str(len(refreshes.read_text()))
                              + ', cached spinners=' + str(cached().count('@tmux_spinner_frame')))
                self.assertEqual(cached().count('@tmux_spinner_frame'), 1)
                self.assertNotIn('finalized-worker |', rendered())
            self.assertIn('active-peer |', rendered())
            self.assertIn(active_peer, panes)
            self.assertEqual(tmux('show-options', '-w', '-t', active_peer), peer_options)
        if retained or split_delegate:
            self.assertIn(pane, panes)
            if peer:
                self.assertIn(peer, panes)
            if peer_activity or unknown_activity:
                self.assertEqual(tmux('show-options', '-w', '-t', pane), activity)
            else:
                self.assertEqual(tmux('display-message', '-p', '-t', pane,
                                      '#{@agent_status}#{@agent_attention}#{@agent_status_at}'), '')
                # A trailing completed-worker hook must not restart the spinner.
                status(pane)
                self.assertEqual(tmux('display-message', '-p', '-t', pane, '#{@agent_status}'), '')
                if peer:
                    status(peer)
                    self.assertEqual(tmux('display-message', '-p', '-t', pane, '#{@agent_status}'), 'working')
                status(pane, 'prompt')
                self.assertEqual(tmux('display-message', '-p', '-t', pane, '#{@agent_status}'), 'working')
        else:
            self.assertNotIn(pane, panes)
            self.assertEqual(saved['cleanup'], 'closed')
        self.cli('complete', data['id'])
        self.assertEqual(json.loads(path.read_text()), saved)

    @unittest.skipUnless(os.environ.get('REAL_GFINISH') and shutil.which('tmux'), 'requires REAL_GFINISH and tmux')
    def test_real_tmux_direct_finish_closes_worker(self):
        self.real_tmux_finish()

    @unittest.skipUnless(os.environ.get('REAL_GFINISH') and shutil.which('tmux'), 'requires REAL_GFINISH and tmux')
    def test_real_tmux_wrapper_finish_closes_worker(self):
        self.real_tmux_finish(wrapper=True)

    @unittest.skipUnless(os.environ.get('REAL_GFINISH') and shutil.which('tmux'), 'requires REAL_GFINISH and tmux')
    def test_real_tmux_direct_finish_clears_retained_worker_activity(self):
        self.real_tmux_finish(retained=True)

    @unittest.skipUnless(os.environ.get('REAL_GFINISH') and shutil.which('tmux'), 'requires REAL_GFINISH and tmux')
    def test_real_tmux_direct_finish_preserves_peer_activity(self):
        self.real_tmux_finish(retained=True, peer_activity=True)

    @unittest.skipUnless(os.environ.get('REAL_GFINISH') and shutil.which('tmux'), 'requires REAL_GFINISH and tmux')
    def test_real_tmux_direct_finish_preserves_unattributed_activity(self):
        self.real_tmux_finish(retained=True, unknown_activity=True)

    @unittest.skipUnless(os.environ.get('REAL_GFINISH') and shutil.which('tmux'), 'requires REAL_GFINISH and tmux')
    def test_real_tmux_direct_finish_retains_split_delegate_without_owned_window(self):
        self.real_tmux_finish(split_delegate=True)

    @unittest.skipUnless(os.environ.get('REAL_GFINISH') and os.environ.get('REAL_TMUX_STATUS_WINDOWS') and shutil.which('tmux'),
                         'requires REAL_GFINISH, REAL_TMUX_STATUS_WINDOWS and tmux')
    def test_real_tmux_finish_refreshes_cached_spinner(self):
        self.real_tmux_finish(retained=True, cache_renderer=os.environ['REAL_TMUX_STATUS_WINDOWS'])

    @unittest.skipUnless(os.environ.get('REAL_GFINISH') and os.environ.get('REAL_TMUX_STATUS_WINDOWS') and shutil.which('tmux'),
                         'requires REAL_GFINISH, REAL_TMUX_STATUS_WINDOWS and tmux')
    def test_real_tmux_finish_preserves_cached_peer_spinner(self):
        self.real_tmux_finish(retained=True, peer_activity=True, cache_renderer=os.environ['REAL_TMUX_STATUS_WINDOWS'])

    @unittest.skipUnless(os.environ.get('REAL_GFINISH') and os.environ.get('REAL_TMUX_STATUS_WINDOWS') and shutil.which('tmux'),
                         'requires REAL_GFINISH, REAL_TMUX_STATUS_WINDOWS and tmux')
    def test_real_tmux_finish_preserves_unattributed_cached_spinner(self):
        self.real_tmux_finish(retained=True, unknown_activity=True, cache_renderer=os.environ['REAL_TMUX_STATUS_WINDOWS'])

    @unittest.skipUnless(os.environ.get('REAL_GFINISH'), 'set REAL_GFINISH')
    def test_direct_linked_success_and_rejections(self):
        self.real_remote()
        primary = self.repo
        linked = self.base / 'linked'
        self.git('worktree', 'add', '-q', '-b', 'fix/linked', str(linked))
        self.repo = linked
        data = self.bound()
        before = self.plan.read_bytes(), self.done.read_bytes()
        self.env['AGENT_APPROVAL_DIR'] = str(self.base / 'missing-approval')
        denied = self.real_direct('-y')
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn('exactly A', denied.stderr)
        self.env.pop('AGENT_APPROVAL_DIR')
        cancelled = self.real_direct('-m', 'cancel', input='n\n')
        self.assertEqual(cancelled.returncode, 0, cancelled.stderr)
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.cli('complete', data['id'], ok=False)
        result = self.real_direct('-y')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(linked.exists())
        self.repo = primary
        self.assertIn(data['id'], self.done.read_text())
        self.assertNotIn(data['id'], self.plan.read_text())

    @unittest.skipUnless(os.environ.get('REAL_GFINISH'), 'set REAL_GFINISH')
    def test_direct_no_binding_and_absent_helper(self):
        self.real_remote()
        self.selected()
        before = self.plan.read_bytes(), self.done.read_bytes()
        result = self.real_direct('-y')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.git('switch', '-qc', 'fix/no-helper')
        (self.repo / 'file').write_text('no helper\n')
        self.git('commit', '-qam', 'no helper')
        # A minimal PATH exposes system tools but no optional agent-config.
        self.env['PATH'] = '/usr/bin:/bin'
        result = self.real_direct('-y')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)

    @unittest.skipUnless(os.environ.get('REAL_GFINISH'), 'set REAL_GFINISH')
    def test_direct_failed_merge_and_archive_retry(self):
        self.real_remote()
        data = self.bound()
        before = self.plan.read_bytes(), self.done.read_bytes()
        self.git('switch', '-q', 'main')
        (self.repo / 'file').write_text('conflict\n')
        self.git('commit', '-qam', 'conflict')
        self.git('push', '-q', 'origin', 'main')
        self.git('switch', '-q', 'fix/fixture')
        result = self.real_direct('-y')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('conflicts', result.stderr)
        self.cli('complete', data['id'], ok=False)
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.git('merge', '-s', 'ours', '--no-edit', 'main')
        original = self.plan.read_text()
        self.plan.write_text(original.replace(' <!-- agent-task:' + data['id'] + ' -->', ''))
        result = self.real_direct('-y')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('merge succeeded; plan completion pending', result.stdout)
        self.assertEqual(self.done.read_bytes(), before[1])
        self.plan.write_text(original)
        self.cli('complete', data['id'])
        self.assertIn(data['id'], self.done.read_text())

    @unittest.skipUnless(os.environ.get('REAL_GFINISH'), 'set REAL_GFINISH')
    def test_direct_invalid_binding_stops_before_merge(self):
        self.real_remote()
        data = self.bound()
        records = json.loads(self.cli('list').stdout)
        Path(records[0]['binding']).write_text('{broken')
        before = self.git('rev-parse', 'main')
        result = self.real_direct('-y')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.git('rev-parse', 'main'), before)
        self.assertIn('error', result.stderr)
        self.assertNotIn(data['id'], self.done.read_text())

    def github_fixture(self):
        self.git('remote', 'add', 'origin', 'https://github.com/fixture/repo.git')
        self.pr_url = 'https://github.com/fixture/repo/pull/42'
        self.pr = dict(id=4242, number=42, html_url=self.pr_url,
                       base=dict(repo=dict(full_name='fixture/repo')),
                       head=dict(ref='fix/fixture', sha=self.git('rev-parse', 'HEAD'), repo=dict(full_name='fixture/repo')), merged=False, state='open',
                       merged_at=None, merge_commit_sha=None)
        self.pr_file = self.base / 'pr.json'
        self.env['PR_RESPONSE'] = str(self.pr_file)
        self.env['PR_CALLS'] = str(self.base / 'pr-calls')
        helper = self.bin / 'gh'
        helper.write_text(r"""#!/usr/bin/env python3
import os, pathlib, sys
assert sys.argv[1:] == ['api', '--hostname', 'github.com', 'repos/fixture/repo/pulls/42'], sys.argv
with open(os.environ['PR_CALLS'], 'a') as log: log.write('GET PR\n')
if os.environ.get('PR_FAIL'):
    print('fixture network failure', file=sys.stderr)
    sys.exit(7)
print(pathlib.Path(os.environ['PR_RESPONSE']).read_text())
""")
        helper.chmod(0o755)
        self.pr_file.write_text(json.dumps(self.pr))

    def test_pr_reconcile_requires_explicit_binding_and_confirmed_merge(self):
        self.github_fixture()
        data = self.bound()
        before = self.plan.read_bytes(), self.done.read_bytes()
        self.cli('reconcile')
        self.assertFalse(Path(self.env['PR_CALLS']).exists())
        self.cli('bind-pr', data['id'], 'https://github.com/wrong/repo/pull/42', ok=False)
        self.cli('bind-pr', data['id'], self.pr_url)
        self.cli('reconcile')
        self.pr.update(state='closed')
        self.pr_file.write_text(json.dumps(self.pr))
        self.cli('reconcile')
        self.env['PR_FAIL'] = '1'
        result = self.cli('reconcile', ok=False)
        self.assertIn('fixture network failure', result.stdout)
        self.env.pop('PR_FAIL')
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.cli('complete', data['id'], ok=False)
        # Branch deletion alone does not complete a closed, unmerged PR.
        self.git('switch', '-q', 'main')
        self.git('branch', '-D', 'fix/fixture')
        self.cli('reconcile')
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.pr.update(merged=True, merged_at='2026-12-05T01:00:00Z', merge_commit_sha='a' * 40)
        self.pr_file.write_text(json.dumps(self.pr))
        # Existing Web UI merge needs no new exact-approval marker.
        self.env['AGENT_APPROVAL_DIR'] = str(self.base / 'missing-approval')
        self.cli('reconcile')
        self.assertNotIn(data['id'], self.plan.read_text())
        self.assertEqual(self.done.read_text().count(data['id']), 1)
        record = json.loads(self.cli('list').stdout)[0]
        self.assertEqual(record['receipt']['commit'], 'a' * 40)
        self.assertEqual(record['receipt']['url'], self.pr_url)
        self.env['PR_FAIL'] = '1'
        self.cli('reconcile')
        self.assertEqual(self.done.read_text().count(data['id']), 1)

    def test_pr_receipt_survives_archive_failure_and_worktree_deletion(self):
        self.github_fixture()
        primary = self.repo
        self.git('switch', '-q', 'main')
        linked = self.base / 'linked'
        self.git('worktree', 'add', '-q', str(linked), 'fix/fixture')
        self.repo = linked
        data = self.bound()
        self.cli('bind-pr', data['id'], self.pr_url)
        self.repo = primary
        self.git('worktree', 'remove', str(linked))
        self.git('branch', '-D', 'fix/fixture')
        self.pr.update(merged=True, state='closed', merged_at='2026-12-05T01:00:00Z',
                       merge_commit_sha='b' * 40)
        self.pr_file.write_text(json.dumps(self.pr))
        original = self.plan.read_text()
        self.plan.write_text(original.replace(' <!-- agent-task:' + data['id'] + ' -->', ''))
        result = self.cli('reconcile', ok=False)
        self.assertIn('PR merge verified; plan completion pending', result.stdout)
        record = json.loads(self.cli('list').stdout)[0]
        self.assertTrue(record['merged'])
        self.assertFalse(record.get('completed'))
        self.plan.write_text(original)
        self.env['PR_FAIL'] = '1'
        self.cli('reconcile')
        self.assertEqual(self.done.read_text().count(data['id']), 1)

    def test_pr_rejects_mismatched_and_incomplete_api_evidence(self):
        self.github_fixture()
        data = self.bound()
        self.pr['head']['ref'] = 'another-branch'
        self.pr_file.write_text(json.dumps(self.pr))
        self.cli('bind-pr', data['id'], self.pr_url, ok=False)
        self.pr['head']['ref'] = 'fix/fixture'
        self.pr_file.write_text(json.dumps(self.pr))
        self.cli('bind-pr', data['id'], self.pr_url)
        before = self.plan.read_bytes(), self.done.read_bytes()
        for changes in [dict(id=999), dict(merged=True, state='closed'),
                        dict(html_url='https://github.com/fixture/repo/pull/99')]:
            self.pr_file.write_text(json.dumps(dict(self.pr, **changes)))
            self.cli('reconcile', ok=False)
            self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.cli('complete', data['id'], ok=False)

    def test_success_moves_only_selected_identity_and_subtree_and_is_idempotent(self):
        data = self.bound()
        # Concurrent unrelated edits are preserved and equal task text is not
        # used for matching. The marked item may move anywhere in the plan.
        self.plan.write_text('unrelated new heading\n' + self.plan.read_text() + 'tail\n')
        before = self.plan.read_text()
        self.cli('finish', '-y', '-m', 'fixture')
        self.assertEqual(self.plan.read_text(), before.replace('- [ ] same task <!-- agent-task:' + data['id'] + ' -->\n  details\n', ''))
        self.assertEqual(self.plan.read_text().count('- [ ] same task'), 1)
        self.assertIn('  details\n', self.done.read_text())
        self.assertIn('same task <!-- agent-task:' + data['id'], self.done.read_text())
        original = self.plan.read_bytes(), self.done.read_bytes()
        self.cli('complete', data['id'])
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), original)

    def test_no_move_before_merge_on_commit_push_failure_or_cancel(self):
        data = self.bound()
        original = self.plan.read_bytes(), self.done.read_bytes()
        self.cli('complete', data['id'], ok=False)
        remote = self.base / 'remote.git'
        self.git('init', '--bare', '-q', str(remote))
        self.git('remote', 'add', 'origin', str(remote))
        (self.repo / 'file').write_text('verified worker change\n')
        self.git('commit', '-qam', 'verified worker completion')
        self.git('push', '-q', 'origin', 'HEAD')
        self.cli('finish', '--fail', ok=False)
        self.cli('finish', '--cancel')
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), original)
        self.cli('complete', data['id'], ok=False)

    def test_no_binding_does_not_guess_from_branch_or_prose(self):
        self.selected()
        original = self.plan.read_bytes(), self.done.read_bytes()
        self.cli('finish', '-y')
        self.assertEqual(self.git('branch', '--show-current'), 'main')
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), original)

    def test_only_real_plan_items_can_supply_identities(self):
        request, _ = self.selected()
        request.update(start=[5, 0], end=[8, 0])
        result = self.cli('prepare', data=dict(request=request))
        self.assertEqual([item['start'] for item in json.loads(result.stdout)['completion']], [5, 8])
        request.update(lines=request['lines'][:5] + ['```markdown', '- [ ] example', '```'],
                       start=[6, 0], end=[6, 0])
        result = self.cli('prepare', data=dict(request=request))
        self.assertIsNone(json.loads(result.stdout)['completion'])

    def test_success_after_linked_worktree_deletion(self):
        linked = self.base / 'linked'
        self.git('worktree', 'add', '-q', '-b', 'fix/linked', str(linked))
        self.repo = linked
        data = self.bound()
        self.cli('finish', '-y')
        self.assertFalse(linked.exists())
        self.assertNotIn(data['id'], self.plan.read_text())
        self.assertIn(data['id'], self.done.read_text())

    @unittest.skipUnless(os.environ.get('REAL_GFINISH'), 'set REAL_GFINISH to the matching dotfiles gfinish')
    def test_real_external_finish_explicit_worktree(self):
        (self.bin / 'gfinish').unlink()
        (self.bin / 'gfinish').symlink_to(os.environ['REAL_GFINISH'])
        self.real_remote()
        linked = self.base / 'linked feature'
        data = self.bound()
        worker = self.worker(data['id'])
        worker.write_text(json.dumps(dict(json.loads(worker.read_text()), worktree=str(linked))))
        self.git('switch', '-q', 'main')
        self.git('worktree', 'add', '-q', str(linked), 'fix/fixture')
        seen = self.repo / '.seen-branches.txt'
        with (self.repo / '.git/info/exclude').open('a') as stream:
            stream.write('/.seen-branches.txt\n')
        seen.write_bytes(b'fix/fixture-other\nfix/fixture\n')
        args = ['finish', '--worktree', str(linked), '-y', '-m', 'targeted squash']
        self.env['AGENT_APPROVAL_DIR'] = str(self.base / 'missing-approval')
        denied = self.cli(*args, ok=False)
        self.assertIn('exactly A', denied.stderr)
        self.assertIn(str(linked), denied.stderr)
        self.assertIn(data['id'], self.plan.read_text())
        self.assertFalse((self.base / 'cleanup.json').exists())
        self.assertEqual(seen.read_bytes(), b'fix/fixture-other\nfix/fixture\n')
        # Exercise success in disposable human CLI mode, without issuing an agent grant.
        self.env.pop('AGENT_APPROVAL_DIR')
        self.cli(*args)
        self.assertFalse(linked.exists())
        self.assertEqual(self.git('rev-parse', 'main'), self.git('rev-parse', 'origin/main'))
        self.assertEqual(json.loads(worker.read_text())['finalized']['commit'], self.git('rev-parse', 'main'))
        self.assertEqual(self.done.read_text().count(data['id']), 1)
        self.assertEqual(seen.read_bytes(), b'fix/fixture-other\n')
        self.assertEqual(json.loads(worker.read_text())['cleanup'], 'closed')

    def test_finish_explicit_worktree_from_primary(self):
        primary = self.repo
        linked = self.base / 'linked feature'
        self.git('switch', '-q', 'main')
        self.git('worktree', 'add', '-q', str(linked), 'fix/fixture')
        self.repo = linked
        data = self.bound()
        self.repo = primary
        command = self.bin / 'gfinish'
        script = command.read_text().replace("if '--fail' in sys.argv:", """assert sys.argv[1:3] == ['--worktree', os.environ['EXPECTED_TARGET']]
assert os.getcwd() == os.environ['EXPECTED_PRIMARY']
os.chdir(sys.argv[2])
if '--fail' in sys.argv:""")
        command.write_text(script)
        self.env.update(EXPECTED_TARGET=str(linked), EXPECTED_PRIMARY=str(primary))
        self.cli('finish', '--worktree', str(linked), '--fail', ok=False)
        self.assertIn(data['id'], self.plan.read_text())
        self.cli('finish', '--worktree', str(linked), '-y')
        self.assertFalse(linked.exists())
        self.assertIn(data['id'], self.done.read_text())
        self.assertNotIn(data['id'], self.plan.read_text())

    def test_finish_rejects_ambiguous_or_foreign_worktree_before_gfinish(self):
        foreign = self.base / 'foreign'
        self.git('init', '-q', str(foreign))
        linked = self.base / 'linked'
        self.git('worktree', 'add', '-qb', 'topic', str(linked))
        (linked / 'subdir').mkdir()
        command = self.bin / 'gfinish'
        log = self.base / 'called'
        command.write_text('#!/bin/sh\ntouch ' + shlex.quote(str(log)) + '\nexit 7\n')
        for args in [[], [str(foreign)], [str(linked / 'subdir')], ['../linked'],
                     [str(linked), '--worktree', str(foreign)]]:
            self.cli('finish', '--worktree', *args, ok=False)
            self.assertFalse(log.exists(), args)

    def test_branch_name_can_be_reused_without_inheriting_completed_task(self):
        data = self.bound()
        self.cli('finish', '-y')
        self.git('switch', '-qc', 'fix/fixture')
        _, second = self.selected(index=2)
        self.assertNotEqual(second['id'], data['id'])
        self.cli('bind', second['id'])

    def test_binding_rejects_other_repository_or_branch_and_accepts_explicit_addition(self):
        _, data = self.selected()
        self.mark(data)
        other = self.base / 'other'
        other.mkdir()
        self.git('init', '-q', str(other))
        result = subprocess.run([str(ROOT / 'bin/agent-task'), 'bind', data['id']], cwd=other,
                                env=self.env, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.cli('bind', data['id'])
        _, second = self.selected(index=4)
        self.cli('bind', second['id'])
        records = {item['id']: item for item in json.loads(self.cli('list').stdout)}
        self.assertEqual(records[data['id']]['bound_ids'], [data['id'], second['id']])
        self.git('switch', '-qc', 'fix/other')
        self.cli('bind', data['id'], ok=False)
        self.cli('bind', second['id'], ok=False)

    def test_reselection_retains_identity_after_unrelated_lines_move(self):
        data = self.bound()
        # Reselection now checks the existing owner instead of requesting another worker.
        record = self.base / 'state/agent-config/plan-tasks' / (data['id'] + '.json')
        saved = json.loads(record.read_text())
        origin = self.base / 'owner.json'
        origin.write_text(json.dumps(dict(workspace=str(self.workspace), adapter='codex', session='original')))
        saved['continuation_origin'] = str(origin)
        record.write_text(json.dumps(saved))
        lines = self.plan.read_text().splitlines(keepends=True)
        lines.insert(4, '\n')
        self.plan.write_text(''.join(lines))
        _, repeated = self.selected(index=2)
        self.assertEqual(repeated['id'], data['id'])
        self.assertEqual(repeated['start'], data['start'] + 1)
        self.cli('finish', '-y')
        self.assertEqual(self.done.read_text().count(data['id']), 1)

    def test_missing_or_duplicated_identity_preserves_notes_and_receipt_can_retry(self):
        data = self.bound()
        original = self.plan.read_text()
        self.plan.write_text(original.replace(' <!-- agent-task:' + data['id'] + ' -->', ''))
        before = self.plan.read_bytes(), self.done.read_bytes()
        result = self.cli('finish', '-y', ok=False)
        self.assertIn('merge succeeded', result.stdout)
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.plan.write_text(original + '- [ ] duplicate <!-- agent-task:' + data['id'] + ' -->\n')
        self.cli('complete', data['id'], ok=False)
        self.assertEqual(self.done.read_text(), '# Done\n')
        self.plan.write_text(original)
        self.cli('complete', data['id'])
        self.assertEqual(self.done.read_text().count(data['id']), 1)

    def test_interrupted_archive_is_idempotent_and_rejects_changed_subtree(self):
        data = self.bound()
        original = self.plan.read_text()
        _, archived = move(original, self.done.read_text(), data['id'])
        self.done.write_text(archived)
        self.plan.write_text(original.replace('  details', '  edited details'))
        self.cli('finish', '-y', ok=False)
        self.assertIn('edited details', self.plan.read_text())
        self.plan.write_text(original)
        self.cli('complete', data['id'])
        self.assertEqual(self.done.read_text(), archived)

    def start_editor(self):
        server = str(self.base / 'nvim.sock')
        process = subprocess.Popen(['nvim', '--headless', '-u', 'NONE', '--listen', server],
                                   cwd=self.workspace, env=self.env, stdin=subprocess.PIPE,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.addCleanup(lambda: process.wait(timeout=5))
        self.addCleanup(lambda: process.terminate() if process.poll() is None else None)
        self.addCleanup(process.stdin.close)
        self.addCleanup(process.stderr.close)
        for _ in range(100):
            if Path(server).exists():
                return process
            if process.poll() is not None:
                break
            time.sleep(.02)
        process.terminate()
        _, errors = process.communicate(timeout=5)
        self.fail("Neovim socket startup failed: " + errors.decode(errors="replace"))

    def lua(self, code):
        result = subprocess.run(['nvim', '--server', str(self.base / 'nvim.sock'), '--remote-expr', 'luaeval(' + json.dumps(code) + ')'],
                                env=self.env, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def snapshots(self):
        root = self.base / 'state/agent-config/plan-tasks/editor-snapshots'
        return [json.loads(path.read_text()) for path in root.glob('*/before.json')]

    def dirty_editor_task(self):
        self.start_editor()
        self.lua("vim.opt.runtimepath:prepend(" + json.dumps(str(ROOT / 'deploy/nvim')) + ")")
        request, data = self.selected(server=str(self.base / 'nvim.sock'))
        self.lua("require('agent_config_plan').mark(" + 'vim.json.decode(' + json.dumps(json.dumps(request)) + '), vim.json.decode(' + json.dumps(json.dumps(data)) + '))')
        for path, text in ((self.plan, 'unsaved plan'), (self.done, 'unsaved done')):
            self.lua("vim.fn.bufload(vim.fn.bufadd(" + json.dumps(str(path)) + "))")
            self.lua("vim.api.nvim_buf_set_lines(vim.fn.bufnr(" + json.dumps(str(path)) + "), -1, -1, false, {" + json.dumps(text) + "})")
        self.cli('bind', data['id'])
        return data

    @unittest.skipUnless(shutil.which('nvim'), 'Neovim unavailable')
    def test_editor_write_failure_retains_receipt_and_retries_without_remerge(self):
        data = self.dirty_editor_task()
        before = self.plan.read_bytes(), self.done.read_bytes()
        event = self.lua("vim.api.nvim_create_autocmd('BufWritePre', {buffer=vim.fn.bufnr(" + json.dumps(str(self.plan)) + "), callback=function() error('fixture write failure') end})")
        result = self.cli('finish', '-y', ok=False)
        self.assertIn('fixture write failure', result.stdout)
        self.assertIn('recovery snapshot:', result.stdout)
        self.assertEqual(self.plan.read_bytes(), before[0])
        self.assertIn('unsaved done', self.done.read_text())
        self.assertEqual(self.done.read_text().count(data['id']), 1)
        receipt = json.loads(self.cli('list').stdout)[0]
        self.assertTrue(receipt['merged'])
        self.assertFalse(receipt.get('completed'))
        head = self.git('rev-parse', 'HEAD')
        self.assertEqual(receipt['receipt']['commit'], head)
        self.cli('complete', data['id'], ok=False)
        self.lua('vim.api.nvim_del_autocmd(' + event + ')')
        self.cli('complete', data['id'])
        self.cli('complete', data['id'])
        self.assertEqual(self.git('rev-parse', 'HEAD'), head)
        self.assertNotIn(data['id'], self.plan.read_text())
        self.assertIn('unsaved plan', self.plan.read_text())
        self.assertEqual(self.done.read_text().count(data['id']), 1)
        snapshots = self.snapshots()
        self.assertTrue(any(snap['plan']['disk']['content'] == before[0].decode()
                            and snap['done']['disk']['content'] == before[1].decode()
                            and 'unsaved plan' in snap['plan']['buffer']
                            and 'unsaved done' in snap['done']['buffer'] for snap in snapshots))

    @unittest.skipUnless(shutil.which('nvim'), 'Neovim unavailable')
    def test_editor_disk_conflict_preserves_both_versions_until_reconciled(self):
        data = self.dirty_editor_task()
        original = self.plan.read_text()
        external = original + 'external disk edit\n'
        self.plan.write_text(external)
        # Ensure Neovim sees a real timestamp change, even on coarse filesystems.
        stat = self.plan.stat()
        os.utime(self.plan, (stat.st_atime, stat.st_mtime + 10))
        done_before = self.done.read_bytes()
        result = self.cli('finish', '-y', ok=False)
        self.assertIn('Disk conflict', result.stdout)
        self.assertEqual(self.plan.read_text(), external)
        self.assertEqual(self.done.read_bytes(), done_before)
        snap = self.snapshots()[0]
        self.assertEqual(snap['plan']['disk']['content'], external)
        self.assertEqual(snap['plan']['buffer'], original + 'unsaved plan\n')
        head = self.git('rev-parse', 'HEAD')
        self.cli('complete', data['id'], ok=False)
        self.assertEqual(self.plan.read_text(), external)
        # Explicit reconciliation in the owning editor releases the conflict.
        self.lua("vim.api.nvim_buf_call(vim.fn.bufnr(" + json.dumps(str(self.plan)) + "), function() vim.cmd('edit!') end)")
        self.lua("vim.api.nvim_buf_set_lines(vim.fn.bufnr(" + json.dumps(str(self.plan)) + "), -1, -1, false, {'unsaved plan'})")
        self.cli('complete', data['id'])
        self.assertEqual(self.git('rev-parse', 'HEAD'), head)
        self.assertIn('external disk edit', self.plan.read_text())
        self.assertIn('unsaved plan', self.plan.read_text())
        self.assertEqual(self.done.read_text().count(data['id']), 1)

    @unittest.skipUnless(shutil.which('nvim'), 'Neovim unavailable')
    def test_editor_readonly_done_is_not_forced_and_can_retry(self):
        data = self.dirty_editor_task()
        before = self.plan.read_bytes(), self.done.read_bytes()
        self.lua("(function() vim.bo[vim.fn.bufnr(" + json.dumps(str(self.done)) + ")].readonly = true end)()")
        result = self.cli('finish', '-y', ok=False)
        self.assertIn('readonly', result.stdout)
        self.assertIn('recovery snapshot:', result.stdout)
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.assertEqual(self.snapshots()[0]['done']['buffer'], before[1].decode() + 'unsaved done\n')
        self.lua("(function() vim.bo[vim.fn.bufnr(" + json.dumps(str(self.done)) + ")].readonly = false end)()")
        self.cli('complete', data['id'])
        self.assertIn('unsaved plan', self.plan.read_text())
        self.assertIn('unsaved done', self.done.read_text())
        self.assertEqual(self.done.read_text().count(data['id']), 1)

    @unittest.skipUnless(shutil.which('nvim'), 'Neovim unavailable')
    def test_editor_clean_autoread_buffer_does_not_lose_disk_changes(self):
        data = self.dirty_editor_task()
        # A clean buffer with autoread enabled must not silently reload after
        # the archive result has already been calculated from its old content.
        self.lua("vim.api.nvim_buf_call(vim.fn.bufnr(" + json.dumps(str(self.plan)) + "), function() vim.cmd('write'); vim.bo.autoread = true end)")
        external = self.plan.read_text() + 'external disk edit\n'
        self.plan.write_text(external)
        stat = self.plan.stat()
        os.utime(self.plan, (stat.st_atime, stat.st_mtime + 10))
        result = self.cli('finish', '-y', ok=False)
        self.assertIn('Disk conflict', result.stdout)
        self.assertEqual(self.plan.read_text(), external)
        self.assertEqual(self.done.read_text(), '# Done\n')
        self.assertEqual(self.lua("vim.bo[vim.fn.bufnr(" + json.dumps(str(self.plan)) + ")].autoread"), 'true')

    @unittest.skipUnless(shutil.which('nvim'), 'Neovim unavailable')
    def test_editor_snapshot_failure_does_not_change_buffers_or_files(self):
        data = self.dirty_editor_task()
        root = self.base / 'state/agent-config/plan-tasks/editor-snapshots'
        root.write_text('fixture blocks snapshot directory')
        before = self.plan.read_bytes(), self.done.read_bytes()
        result = self.cli('finish', '-y', ok=False)
        self.assertIn('editor completion failed', result.stdout)
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        for path, text in ((self.plan, 'unsaved plan'), (self.done, 'unsaved done')):
            live = self.lua("table.concat(vim.api.nvim_buf_get_lines(vim.fn.bufnr(" + json.dumps(str(path)) + "), 0, -1, false), '\\n')")
            self.assertIn(text, live)
        root.unlink()
        self.cli('complete', data['id'])
        self.assertEqual(self.done.read_text().count(data['id']), 1)

    @unittest.skipUnless(shutil.which('nvim'), 'Neovim unavailable')
    def test_editor_preserves_unsaved_plan_and_done_content(self):
        server = str(self.base / 'nvim.sock')
        start_editor, lua = self.start_editor, self.lua
        process = start_editor()
        lua("vim.opt.runtimepath:prepend(" + json.dumps(str(ROOT / 'deploy/nvim')) + ")")
        request, data = self.selected(server=server)
        lua("require('agent_config_plan').mark(" + 'vim.json.decode(' + json.dumps(json.dumps(request)) + '), vim.json.decode(' + json.dumps(json.dumps(data)) + '))')
        # Drop the entire editor (and therefore any chat) without reselecting.
        # The normal cockpit uses a stable socket path when reopened.
        process.terminate()
        process.wait(timeout=5)
        process = start_editor()
        lua("vim.opt.runtimepath:prepend(" + json.dumps(str(ROOT / 'deploy/nvim')) + ")")
        lua("vim.fn.bufload(vim.fn.bufadd(" + json.dumps(str(self.plan)) + "))")
        # The clean plan saved its marker. Add unrelated unsaved edits to both
        # files, then let completion use the live buffers exclusively.
        lua("vim.api.nvim_buf_set_lines(vim.fn.bufnr(" + json.dumps(str(self.plan)) + "), -1, -1, false, {'unsaved plan'})")
        lua("vim.fn.bufload(vim.fn.bufadd(" + json.dumps(str(self.done)) + "))")
        lua("vim.api.nvim_buf_set_lines(vim.fn.bufnr(" + json.dumps(str(self.done)) + "), -1, -1, false, {'unsaved done'})")
        disk = self.plan.read_bytes(), self.done.read_bytes()
        self.cli('bind', data['id'])
        original_plan = self.plan.read_text() + 'unsaved plan\n'
        original_done = self.done.read_text() + 'unsaved done\n'
        unrelated = self.base / 'unrelated.md'
        unrelated.write_text('saved unrelated\n')
        lua("vim.fn.bufload(vim.fn.bufadd(" + json.dumps(str(unrelated)) + "))")
        lua("vim.api.nvim_buf_set_lines(vim.fn.bufnr(" + json.dumps(str(unrelated)) + "), 0, -1, false, {'unsaved unrelated'})")
        self.cli('finish', '-y')
        snapshots = self.snapshots()
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0]['plan']['disk']['content'], disk[0].decode())
        self.assertEqual(snapshots[0]['done']['disk']['content'], disk[1].decode())
        self.assertEqual(snapshots[0]['plan']['buffer'], original_plan)
        self.assertEqual(snapshots[0]['done']['buffer'], original_done)
        self.assertEqual(unrelated.read_text(), 'saved unrelated\n')
        self.assertEqual(lua("vim.bo[vim.fn.bufnr(" + json.dumps(str(unrelated)) + ")].modified"), 'true')
        plan = lua("table.concat(vim.api.nvim_buf_get_lines(vim.fn.bufnr(" + json.dumps(str(self.plan)) + "), 0, -1, false), '\\n')")
        done = lua("table.concat(vim.api.nvim_buf_get_lines(vim.fn.bufnr(" + json.dumps(str(self.done)) + "), 0, -1, false), '\\n')")
        self.assertIn('unsaved plan', plan)
        self.assertNotIn(data['id'], plan)
        self.assertEqual(plan.count('- [ ] same task'), 1)
        self.assertIn('unsaved done', done)
        self.assertIn(data['id'], done)
        self.assertEqual(lua("vim.bo[vim.fn.bufnr(" + json.dumps(str(self.plan)) + ")].modified"), 'false')
        self.assertEqual(lua("vim.bo[vim.fn.bufnr(" + json.dumps(str(self.done)) + ")].modified"), 'false')
        before = self.plan.read_bytes(), self.done.read_bytes()
        self.cli('complete', data['id'])
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), before)
        self.assertIn('unsaved plan', self.plan.read_text())
        self.assertEqual(self.done.read_text().count(data['id']), 1)
        # Previously clean live buffers persist completion automatically.
        self.git('switch', '-qc', 'fix/second')
        (self.repo / 'file').write_text('second change\n')
        self.git('commit', '-qam', 'second')
        request, second = self.selected(index=2, server=server)
        lua("require('agent_config_plan').mark(" + 'vim.json.decode(' + json.dumps(json.dumps(request)) + '), vim.json.decode(' + json.dumps(json.dumps(second)) + '))')
        self.cli('bind', second['id'])
        self.cli('finish', '-y')
        self.assertNotIn(second['id'], self.plan.read_text())
        self.assertEqual(self.done.read_text().count(second['id']), 1)


if __name__ == '__main__':
    unittest.main()
