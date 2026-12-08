#!/usr/bin/env python3
"""Payload tests never execute the represented searches."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = os.environ.get('SEARCH_ROOT_GUARD', str(Path(__file__).resolve().parents[1] / 'scripts/guard-search-root'))


class SearchRoot(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.home = self.base / 'home'
        self.cwd = self.home / 'workspace'
        self.cwd.mkdir(parents=True)
        (self.cwd / 'safe space').mkdir()
        (self.cwd / 'escape').symlink_to(self.home / 'Library')
        (self.cwd / 'alias').symlink_to(self.cwd / 'safe space')

    def check(self, tool, data, blocked=False, cwd=None):
        payload = dict(hook_event_name='PreToolUse', tool_name=tool, tool_input=data,
                       cwd=str(cwd or self.cwd))
        result = subprocess.run([SCRIPT], input=json.dumps(payload), text=True,
                                capture_output=True, env=dict(os.environ, HOME=str(self.home)))
        self.assertEqual(result.returncode, 2 if blocked else 0, (payload, result.stderr))
        self.assertEqual(result.stdout, '')
        self.assertEqual(bool(result.stderr), blocked)

    def test_native_paths(self):
        for tool in ('grep', 'glob', 'list_files'):
            for path in ('.', 'safe space', 'alias', '~/repo', '~/worktrees', '~/dotfiles',
                         '~/.bob', '~/.local/share/agent-config', '/tmp', '~/Downloads'):
                with self.subTest(tool=tool, path=path):
                    self.check(tool, dict(path=path, pattern='**/*'))
            for path in ('~', '$HOME', '${HOME}', '~/Library', '~/Library/x', '/', '/Users',
                         '/etc', '/var/search-root-fixture-other', 'escape', '..', './safe space/../..'):
                with self.subTest(tool=tool, path=path):
                    self.check(tool, dict(path=path, pattern='x'), True)
            self.check(tool, {}, cwd=self.cwd)
            self.check(tool, {}, True, cwd=self.home)
            self.check(tool, {'path': '.'}, True, cwd=self.home / 'Library')

    def test_shell_searches(self):
        for command in ('find', 'find -P', 'rg --files', 'rg -n needle', 'rg -e needle',
                        'grep -r needle', 'grep -d recurse needle', 'grep --directories=recurse needle', 'ls -R', 'tree -L 2', 'du -sh', 'rtk rg needle',
                        'rtk grep needle', 'rtk ls -R', 'rtk proxy find'):
            for path, denied in [("'safe space'", False), ('alias', False), ('~', True),
                                 ('/Users', True), ('escape', True), ('/etc', True),
                                 ('"$HOME/Library"', True)]:
                with self.subTest(command=command, path=path):
                    self.check('execute_command', {'command': f'{command} {path}'}, denied)
        for command in ('rg --files', 'find .', 'ls -R', 'du', 'tree', 'grep -r x'):
            self.check('execute_command', {'command': command})
            self.check('execute_command', {'command': command, 'cwd': str(self.home)}, True)
        for command in ('cd .. && rg --files', 'rg x .; find /', 'echo ok | rg x ~',
                        'rg -g "*.py" x /', 'find / -name x', 'rtk proxy rg --files /', 'rg -I x /', 'rg -P x /',
                        'grep -r -L x /', 'tree -t /', "rg '|' /", 'pushd /; rg --files',
                        'rg -e / . /Users', 'rg x "$(pwd)"', 'bash -c "find /"', 'find -f / -name x', 'cd "safe space" && find .',
                        'cd /; cd /tmp/missing-search-root-fixture; rg --files'):
            self.check('execute_command', {'command': command}, True)
        for command in ('rg -g "*.py" x .', 'rg -e / .', "rg 'a|b' .",
                        'rg --files . && du -sh .', 'git status', 'ls /', 'printf hello'):
            self.check('execute_command', {'command': command})

    def test_tree_symlink_traversal(self):
        for command in ('tree -l .', 'tree -al .', 'rtk tree -l .', 'rtk proxy tree -l .'):
            with self.subTest(command=command):
                self.check('execute_command', {'command': command}, True)
        self.check('execute_command', {'command': 'tree -L 2 .'})

    def test_multiple_roots_and_unrelated_tools(self):
        self.check('execute_command', {'command': 'find . /Users -name x'}, True)
        self.check('execute_command', {'command': 'rg --files . /Users'}, True)
        self.check('grep', {'path': ' / ', 'pattern': 'x'}, True)
        self.check('read_file', {'path': '/'})
        self.check('listr_files', {'path': '/'})  # Not an actual Bob tool.


if __name__ == '__main__':
    unittest.main()
