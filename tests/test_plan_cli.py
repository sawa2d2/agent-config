#!/usr/bin/env python3
"""Plan launch, inspection and rejected commands, using only temporary notes."""
import os
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import pty
import select
import sys

ROOT = Path(__file__).resolve().parents[1]


sys.path.insert(0, str(ROOT / 'lib'))
from delegate_registry import branch_key


class PlanCLI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.workspace = self.base / 'cockpit-workspace'
        self.workspace.mkdir()
        self.plan = self.workspace / 'plan.md'
        self.done = self.base / 'done.md'
        self.env = dict(os.environ, COCKPIT_WORKSPACE='', HOME=str(self.base), PLAN_FILE=str(self.plan),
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

    def test_workspace_path_and_launch_validation(self):
        del self.env['PLAN_FILE']
        self.env['PLAN_WORKSPACE'] = '~/legacy'
        self.assertEqual(self.call('path').stdout.strip(), str(self.plan))
        self.env['COCKPIT_WORKSPACE'] = '~/custom workspace'
        custom = self.base / 'custom workspace'
        self.assertEqual(self.call('path').stdout.strip(), str(custom / 'plan.md'))
        custom.mkdir()
        self.plan.write_text('# Linked plan\n')
        (custom / 'plan.md').symlink_to(self.plan)
        self.env['PLAN_FILE'] = str(self.plan)
        self.assertEqual(self.call().returncode, 0)
        self.env['PLAN_FILE'] = str(self.base / 'other.md')
        self.assertEqual(self.call('path').stdout.strip(), self.env['PLAN_FILE'])
        self.assertIn('differs from cockpit plan', self.call().stderr)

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

    def test_web_launch(self):
        result = self.call('--web', '--host', 'plan.local', '--port', '0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.base / 'invoked').read_text().splitlines(),
                         ['edit', '--web', '--bind', '127.0.0.1', '--host', 'plan.local', '--port', '0'])
        self.assertNotEqual(self.call('--web', 'show').returncode, 0)

    def test_no_llm_forwarding(self):
        result = self.call('--no-llm')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.base / 'invoked').read_text(), 'edit\n--no-llm\n')
        self.assertNotEqual(self.call('--no-llm', 'show').returncode, 0)

    def test_worker_log_reads_existing_renderer_without_editor(self):
        subprocess.run(['git', 'init', '-q', str(self.base)], check=True)
        state = self.base / '.codex-tasks'
        state.mkdir()
        task_id = branch_key(self.base, 'feat/example')
        thread = '11111111-1111-1111-1111-111111111111'
        task = dict(id=task_id, branch='feat/example', worktree=str(self.base),
                    codex_session=dict(id=thread, home=str(self.base)))
        task_path = state / (task_id + '.json')
        task_path.write_text(json.dumps(task))
        archive = self.base / 'archived_sessions'
        archive.mkdir()
        records = [dict(type='session_meta', payload=dict(id=thread, cwd=str(self.base))),
                   dict(type='response_item', payload=dict(type='message', role='assistant',
                        content=[dict(type='output_text', text='Saved worker answer')]))]
        (archive / f'rollout-test-{thread}.jsonl').write_text(
            ''.join(json.dumps(row) + '\n' for row in records))
        def run(*args):
            return subprocess.run([str(ROOT / 'bin/plan'), 'worker-log', *args],
                                  cwd=self.base, env=self.env, capture_output=True, text=True)
        old = subprocess.run([str(ROOT / 'bin/codex-delegate'), '--log', task['branch']],
                             cwd=self.base, env=self.env, capture_output=True, text=True, check=True)
        result = run(task['branch'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '\n'.join(json.loads(old.stdout)) + '\n')
        all_logs = run()
        self.assertEqual(all_logs.returncode, 0, all_logs.stderr)
        self.assertIn('feat/example', all_logs.stdout)
        self.assertIn(thread, all_logs.stdout)
        self.assertIn(result.stdout, all_logs.stdout)
        self.assertFalse((self.base / 'invoked').exists())
        self.assertEqual(json.loads(task_path.read_text()), task)
        self.assertNotEqual(run('b' * 32).returncode, 0)
        task_path.unlink()
        self.assertIn('No workers', run().stdout)

    def test_read_filters_heading_subtrees_without_writes(self):
        original = ('# Plan\n```agent-target\n  path : /missing/path  \n\n```\n'
                    '- keep\n## Private\n```agent-target\nignore\n```\n- hidden\n### Nested\n- hidden too\n'
                    '## Visible\n```text\n# ignore\n```\n- visible\n'
                    '# Inbox\n- later\n# More private\n```agent-target\nignore\n```\n- hidden again\n# End\n- end\n')
        self.plan.write_text(original)
        result = self.call('read')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('hidden', result.stdout)
        self.assertNotIn('later', result.stdout)
        self.assertIn('# ignore\n```', result.stdout)
        self.assertIn('- end', result.stdout)
        self.assertEqual(self.plan.read_text(), original)

    def test_inventory_reports_missing_paths(self):
        self.plan.write_text(f'# Exists\n```agent-target\n path : {self.workspace} \n\n```\n'
                             '# Missing\n```agent-target\npath: /absent-plan-fixture\n```\n')
        result = self.call('inventory')
        self.assertEqual(result.returncode, 0, result.stderr)
        import json
        paths = json.loads(result.stdout)['paths']
        self.assertEqual([p['exists'] for p in paths], [True, False])
        self.assertEqual(paths[1]['path'], '/absent-plan-fixture')
        self.assertEqual(paths[1]['line'], 8)

    def test_ignore_heading_without_directive_stays_visible(self):
        import json
        original = '# ignore\n```agent-target\npath: /visible-ignore-heading\n```\n- keep\n## Child\n- keep child\n'
        self.plan.write_text(original)
        view = self.call('read')
        self.assertEqual(view.returncode, 0, view.stderr)
        self.assertEqual(view.stdout, original)
        audit = self.call('inventory')
        self.assertEqual(audit.returncode, 0, audit.stderr)
        self.assertEqual(json.loads(audit.stdout)['paths'], [dict(
            field='path', path='/visible-ignore-heading', line=3, exists=False, directory=False)])
        self.assertEqual(self.plan.read_text(), original)

    def test_ignore_directive_filters_read_and_inventory(self):
        import json
        fixtures = [
            '# Private\n```agent-target\nignore\n```\n- concealed\n# Public\n- visible\n',
            '# Private\n```agent-target\n  ignore  \n\npath: /hidden-parent\n```\n- concealed\n'
            '## Child\n```agent-target\npath: /hidden-child\n```\n- child secret\n'
            '# Public\n```agent-target\n path : /visible-missing-target \n```\n- visible\n'
            '# Inbox\n```agent-target\npath: /hidden-later\n```\n- later\n'
            '# More private\n```agent-target\nignore\npath: /hidden-heading\n```\n- hidden\n',
        ]
        for original in fixtures:
            with self.subTest(original=original):
                source = original.replace('\n', '\r\n').encode()
                self.plan.write_bytes(source)
                view = self.call('read')
                self.assertEqual(view.returncode, 0, view.stderr)
                self.assertEqual(view.stdout, '# Public' + original.split('# Public', 1)[1].split('# Inbox', 1)[0])
                audit = self.call('inventory')
                self.assertEqual(audit.returncode, 0, audit.stderr)
                paths = json.loads(audit.stdout)['paths']
                expected = [] if '/visible-missing-target' not in original else [dict(
                    field='path', path='/visible-missing-target', line=15, exists=False, directory=False)]
                self.assertEqual(paths, expected)
                self.assertNotIn('/hidden', audit.stdout)
                self.assertEqual(self.plan.read_bytes(), source)

    def test_add_appends_in_literal_inbox_section(self):
        self.plan.write_text('# Plan\n- keep\n## Inbox\n- old\n## Other\n- other\n')
        result = self.call('add', 'new task')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.plan.read_text(), '# Plan\n- keep\n## Inbox\n- old\n- new task\n## Other\n- other\n')

    def test_legacy_uncategorized_stays_hidden_and_accepts_additions(self):
        self.plan.write_text('# Plan\n- visible\n# Uncategorized\n- old\n')
        self.assertEqual(self.call('read').stdout, '# Plan\n- visible\n')
        self.assertEqual(self.call('add', 'new').returncode, 0)
        self.assertEqual(self.plan.read_text(), '# Plan\n- visible\n# Uncategorized\n- old\n- new\n')
        original = '# Inbox\n- one\n# Uncategorized\n- two\n'
        self.plan.write_text(original)
        self.assertNotEqual(self.call('add', 'new').returncode, 0)
        self.assertEqual(self.plan.read_text(), original)

    def test_interactive_add_multiline(self):
        self.plan.write_text('# Plan\n')
        master, slave = pty.openpty()
        try:
            process = subprocess.Popen([str(ROOT / 'bin/plan'), 'add'], env=self.env,
                                       stdin=slave, stdout=subprocess.PIPE, stderr=slave)
            os.close(slave)
            ready, _, _ = select.select([master], [], [], 5)
            self.assertTrue(ready, 'input prompt did not appear')
            os.read(master, 4096)
            os.write(master, b'first\nsecond\r')
            stdout, _ = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 0)
            self.assertEqual(stdout.decode(), 'first\nsecond\n')
            self.assertEqual(self.plan.read_text(), '# Plan\n\n# Inbox\n- first\n  second\n')
        finally:
            os.close(master)

    def test_add_creates_section_and_rejects_ambiguous_or_empty_input(self):
        self.plan.write_text('# Plan')
        self.assertEqual(self.call('add', 'first').returncode, 0)
        self.assertEqual(self.plan.read_text(), '# Plan\n\n# Inbox\n- first\n')
        for original, item in [('# Inbox\n# Inbox\n', 'task'), ('# Plan\n', '  '), ('# Plan\n', 'one\ntwo')]:
            self.plan.write_text(original)
            self.assertNotEqual(self.call('add', item).returncode, 0)
            self.assertEqual(self.plan.read_text(), original)

    def test_unavailable_owner_never_falls_back_to_disk(self):
        import fcntl
        import json
        self.plan.write_text('# Plan\n')
        state = self.base / 'state/agent-config/cockpit'
        state.mkdir(parents=True)
        with (state / 'owner.lock').open('w+') as owner:
            fcntl.flock(owner, fcntl.LOCK_EX)
            json.dump(dict(source=str(self.plan), server=str(self.base / 'missing.sock')), owner)
            owner.flush()
            for args in [('add', 'task'), ('read',), ('inventory',)]:
                result = self.call(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Owning plan editor', result.stderr)
                self.assertEqual(self.plan.read_text(), '# Plan\n')

    def test_removed_commands_are_rejected_without_writes(self):
        commands = (('done', 'keep'), ('edit',), ('edit', '--no-llm'), ('--no-llm', 'edit'))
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
        self.assertIn('worker-log', help_result.stdout)


if __name__ == '__main__':
    unittest.main()
