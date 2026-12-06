#!/usr/bin/env python3
"""Plan launch, inspection and rejected commands, using only temporary notes."""
import os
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

    def test_bare_launch_forwards_to_agent_task_without_changing_plan(self):
        self.plan.write_text('# Plan\n')
        result = self.call()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.base / 'invoked').read_text(), 'edit\n')
        self.assertEqual(self.plan.read_text(), '# Plan\n')
        self.env['PLAN_FILE'] = str(self.base / 'different.md')
        self.assertNotEqual(self.call().returncode, 0)

    def test_show_and_path_allow_override_without_writing(self):
        other = self.base / 'other.md'
        other.write_text('# Other\n')
        self.env['PLAN_FILE'] = str(other)
        result = self.call('show')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '# Other\n')
        self.assertEqual(self.call('path').stdout, str(other) + '\n')
        self.assertEqual(other.read_text(), '# Other\n')
        self.assertFalse(self.plan.exists())
        self.assertFalse((self.base / 'invoked').exists())

    def test_no_llm_forwarding(self):
        result = self.call('--no-llm')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.base / 'invoked').read_text(), 'edit\n--no-llm\n')
        self.assertNotEqual(self.call('--no-llm', 'show').returncode, 0)

    def test_removed_commands_are_rejected_without_writes(self):
        commands = (('add', 'new task'), ('add', '--section', 'Tasks', 'new task'),
                    ('done', 'keep'), ('edit',), ('edit', '--no-llm'), ('--no-llm', 'edit'))
        for original in (None, '', '# Plan\n', '## Tasks\n- [ ] keep\n'):
            if original is not None:
                self.plan.write_text(original)
            for history in (None, '# History\n'):
                if history is not None:
                    self.done.write_text(history)
                for args in commands:
                    with self.subTest(original=original, history=history, args=args):
                        result = self.call(*args)
                        self.assertEqual(result.returncode, 2, result.stderr)
                        removed = next(arg for arg in args if arg in ('add', 'done', 'edit'))
                        self.assertIn(f"invalid choice: '{removed}'", result.stderr)
                        self.assertEqual(self.plan.read_text() if self.plan.exists() else None, original)
                        self.assertEqual(self.done.read_text() if self.done.exists() else None, history)
                        self.assertFalse((self.base / 'invoked').exists())
                if history is not None:
                    self.done.unlink()
        help_result = self.call('--help')
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn('{show,path}', help_result.stdout)


if __name__ == '__main__':
    unittest.main()
