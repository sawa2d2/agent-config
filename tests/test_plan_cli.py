#!/usr/bin/env python3
"""Plan entry point and subtree completion, using only temporary notes."""
from datetime import datetime
import os
import fcntl
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PlanCLI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.workspace = self.base / 'workspace'
        self.workspace.mkdir()
        self.plan = self.workspace / 'plan.md'
        self.done = self.base / 'done.md'
        self.env = dict(os.environ, HOME=str(self.base), PLAN_FILE=str(self.plan),
                        XDG_STATE_HOME=str(self.base / "state"),
                        DONE_FILE=str(self.done), AGENT_CONFIG_DELEGATE_WORKSPACE=str(self.workspace),
                        PATH=str(self.base) + os.pathsep + os.environ['PATH'])
        command = self.base / 'agent-task'
        command.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/invoked"\n')
        command.chmod(0o755)

    def call(self, *args):
        return subprocess.run([str(ROOT / 'bin/plan'), *args], env=self.env,
                              capture_output=True, text=True)

    def test_bare_and_edit_open_editor_without_reading_or_changing_plan(self):
        self.plan.write_text('# Plan\n')
        for args in ((), ('edit',)):
            result = self.call(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((self.base / 'invoked').read_text(), 'edit\n')
            self.assertEqual(self.plan.read_text(), '# Plan\n')
        self.assertEqual(self.call('show').stdout, '# Plan\n')
        self.assertEqual(self.call('path').stdout, str(self.plan) + '\n')
        self.env['PLAN_FILE'] = str(self.base / 'different.md')
        self.assertNotEqual(self.call().returncode, 0)

    def test_no_llm_forwarding(self):
        for args in (('--no-llm',), ('edit', '--no-llm'), ('--no-llm', 'edit')):
            result = self.call(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((self.base / 'invoked').read_text(), 'edit\n--no-llm\n')
        self.assertNotEqual(self.call('--no-llm', 'add', 'task').returncode, 0)

    def test_add_does_not_fall_back_from_unavailable_editor(self):
        self.plan.write_text('# Keep disk unchanged\n')
        state = self.base / 'state/agent-config/cockpit'
        state.mkdir(parents=True)
        with (state / 'owner.lock').open('w') as owner:
            json.dump(dict(source=str(self.plan), server=str(self.base / 'missing.sock')), owner)
            owner.flush()
            fcntl.flock(owner, fcntl.LOCK_EX)
            result = self.call('add', 'accepted')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Plan editor recording failed', result.stderr)
            self.assertEqual(self.plan.read_text(), '# Keep disk unchanged\n')

    def test_add_skips_existing_identity(self):
        original = '- [ ] same <!-- agent-task:' + 'a' * 32 + ' -->\n'
        self.plan.write_text(original)
        self.assertEqual(self.call('add', 'same').returncode, 0)
        self.assertEqual(self.plan.read_text(), original)

    def test_done_preserves_subtree_and_moves_only_first_exact_match(self):
        before = '# Plan\n\n## Next\n'
        subtree = '  details 日本語\n\n  - [ ] child\n    - [x] grandchild\n'
        after = '\n- [ ] same task\n- [ ] unrelated\n'
        self.plan.write_text(before + '- [ ] same task\n' + subtree + after)
        self.done.write_text('# Done')
        result = self.call('done', 'same task')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.plan.read_text(), before + after)
        entry = self.done.read_text().removeprefix('# Done\n- [x] ')
        stamp, text = entry.split(': ', 1)
        self.assertIsNotNone(datetime.fromisoformat(stamp).utcoffset())
        self.assertEqual(text, 'same task\n' + subtree)
        original = self.plan.read_bytes(), self.done.read_bytes()
        self.assertNotEqual(self.call('done', 'missing').returncode, 0)
        self.assertEqual((self.plan.read_bytes(), self.done.read_bytes()), original)

    def test_completion_preserves_symlink_targets_and_child_line_endings(self):
        cloud = self.base / 'cloud.md'
        cloud.write_bytes(b'- [ ] task\r\n  - [ ] child\r\n\r\n# Keep\r\n')
        self.plan.symlink_to(cloud)
        result = self.call('done', 'task')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.plan.is_symlink())
        self.assertEqual(cloud.read_bytes(), b'\r\n# Keep\r\n')
        self.assertTrue(self.done.read_bytes().endswith(b'  - [ ] child\r\n'))
        self.env['DONE_FILE'] = str(cloud)
        original = cloud.read_bytes()
        self.assertNotEqual(self.call('done', 'missing').returncode, 0)
        self.assertEqual(cloud.read_bytes(), original)

    def test_default_history_ignores_plan_workspace_override(self):
        self.env.pop('DONE_FILE')
        self.plan.write_text('- [ ] task\n')
        result = self.call('done', 'task')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(': task', (self.base / 'cockpit-workspace/done.md').read_text())
        self.assertFalse(self.done.exists())

    def test_add_keeps_next_section_convention(self):
        self.plan.write_text('# Plan\n\n## Next\n\n## Later\n')
        result = self.call('add', 'new task')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.plan.read_text(), '# Plan\n\n## Next\n\n- [ ] new task\n## Later\n')

    def test_done_matches_visible_text_and_preserves_selection_identity(self):
        marker = ' <!-- agent-task:' + 'a' * 32 + ' -->'
        self.plan.write_text('- [ ] selected' + marker + '\n- [ ] unrelated\n')
        result = self.call('done', 'selected')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.plan.read_text(), '- [ ] unrelated\n')
        self.assertIn('selected' + marker, self.done.read_text())


if __name__ == '__main__':
    unittest.main()
