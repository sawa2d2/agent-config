#!/usr/bin/env python3
"""Post-merge plan lifecycle in isolated notes, Git repositories and Neovim."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
from plan_completion import move


class Completion(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        self.workspace = self.base / 'workspace'
        self.workspace.mkdir()
        self.plan = self.workspace / 'plan.md'
        self.done = self.base / 'done.md'
        self.plan.write_text('## Plan\n- [ ] same task\n  details\n\n- [ ] same task\n- [ ] other\n')
        self.done.write_text('# Done\n')
        self.bin = self.base / 'bin'
        self.bin.mkdir()
        self.env = dict(os.environ, HOME=str(self.base), XDG_STATE_HOME=str(self.base / 'state'),
                        AGENT_CONFIG_DELEGATE_WORKSPACE=str(self.workspace), DONE_FILE=str(self.done),
                        PATH=str(self.bin) + os.pathsep + str(ROOT / 'bin') + os.pathsep + os.environ['PATH'],
                        GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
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
                       start=[index + 4, 0], end=[index + 4, 0], source=str(self.plan), server=server)
        task = json.loads(self.cli('prepare', data=dict(request=request)).stdout)
        sent = json.loads(self.cli('send', data=dict(request=request, reviewed=task, confirmed=True)).stdout)
        metadata = sent['completion']
        return request, metadata

    def mark(self, metadata):
        lines = self.plan.read_text().splitlines(keepends=True)
        i = metadata['start']
        lines[i] = lines[i].rstrip('\n') + ' <!-- agent-task:' + metadata['id'] + ' -->\n'
        self.plan.write_text(''.join(lines))

    def bound(self):
        _, data = self.selected()
        self.mark(data)
        self.cli('bind', data['id'])
        return data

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
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), original)

    def test_only_one_real_plan_item_can_supply_an_identity(self):
        request, _ = self.selected()
        request.update(start=[5, 0], end=[8, 0])
        result = self.cli('prepare', data=dict(request=request))
        self.assertIsNone(json.loads(result.stdout)['completion'])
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

    def test_branch_name_can_be_reused_without_inheriting_completed_task(self):
        data = self.bound()
        self.cli('finish', '-y')
        self.git('switch', '-qc', 'fix/fixture')
        _, second = self.selected(index=2)
        self.assertNotEqual(second['id'], data['id'])
        self.cli('bind', second['id'])

    def test_binding_rejects_other_repository_and_different_task(self):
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
        self.cli('bind', second['id'], ok=False)

    def test_reselection_retains_identity_after_unrelated_lines_move(self):
        data = self.bound()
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

    @unittest.skipUnless(shutil.which('nvim'), 'Neovim unavailable')
    def test_editor_preserves_unsaved_plan_and_done_content(self):
        server = str(self.base / 'nvim.sock')
        process = subprocess.Popen(['nvim', '--headless', '-u', 'NONE', '--listen', server],
                                   cwd=self.workspace, env=self.env, stdin=subprocess.PIPE,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: process.wait(timeout=5))
        self.addCleanup(lambda: process.terminate() if process.poll() is None else None)
        self.addCleanup(process.stdin.close)
        for _ in range(100):
            if Path(server).exists():
                break
            time.sleep(.02)
        self.assertTrue(Path(server).exists())
        def lua(code):
            result = subprocess.run(['nvim', '--server', server, '--remote-expr', 'luaeval(' + json.dumps(code) + ')'],
                                    env=self.env, text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()
        lua("vim.opt.runtimepath:prepend(" + json.dumps(str(ROOT / 'deploy/nvim')) + ")")
        request, data = self.selected(server=server)
        lua("require('agent_config_plan').mark(" + 'vim.json.decode(' + json.dumps(json.dumps(request)) + '), vim.json.decode(' + json.dumps(json.dumps(data)) + '))')
        # The clean plan saved its marker. Add unrelated unsaved edits to both
        # files, then let completion use the live buffers exclusively.
        lua("vim.api.nvim_buf_set_lines(vim.fn.bufnr(" + json.dumps(str(self.plan)) + "), -1, -1, false, {'unsaved plan'})")
        lua("vim.fn.bufload(vim.fn.bufadd(" + json.dumps(str(self.done)) + "))")
        lua("vim.api.nvim_buf_set_lines(vim.fn.bufnr(" + json.dumps(str(self.done)) + "), -1, -1, false, {'unsaved done'})")
        disk = self.plan.read_bytes(), self.done.read_bytes()
        self.cli('bind', data['id'])
        self.cli('finish', '-y')
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), disk)
        plan = lua("table.concat(vim.api.nvim_buf_get_lines(vim.fn.bufnr(" + json.dumps(str(self.plan)) + "), 0, -1, false), '\\n')")
        done = lua("table.concat(vim.api.nvim_buf_get_lines(vim.fn.bufnr(" + json.dumps(str(self.done)) + "), 0, -1, false), '\\n')")
        self.assertIn('unsaved plan', plan)
        self.assertNotIn(data['id'], plan)
        self.assertEqual(plan.count('- [ ] same task'), 1)
        self.assertIn('unsaved done', done)
        self.assertIn(data['id'], done)
        self.cli('complete', data['id'])
        lua("vim.api.nvim_buf_call(vim.fn.bufnr(" + json.dumps(str(self.done)) + "), function() vim.cmd('write') end)")
        lua("vim.api.nvim_buf_call(vim.fn.bufnr(" + json.dumps(str(self.plan)) + "), function() vim.cmd('write') end)")
        self.cli('complete', data['id'])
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
