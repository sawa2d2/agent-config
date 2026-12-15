"""Real public CLI and isolated Neovim, with no model/plugin runtime."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class NoModel(unittest.TestCase):
    def test_cli_editor_with_task_addition(self):
        self.check_editor(None)

    def test_custom_workspace(self):
        self.check_editor('custom workspace')

    def check_editor(self, selected):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            workspace = base / (selected or 'cockpit-workspace')
            workspace.mkdir()
            (workspace / 'plan.md').write_text('# Original\n')
            config = base / 'init.lua'
            config.write_text("_G.plan_test_timers = 0; local timer = vim.uv.new_timer; vim.uv.new_timer = function(...) _G.plan_test_timers = _G.plan_test_timers + 1; return timer(...) end\n"
                              "package.preload.codecompanion = function() error('Unexpected model startup') end\n"
                              "vim.api.nvim_create_autocmd('VimEnter', {once=true, callback=function() vim.schedule(function() vim.schedule(function() local ok, err = pcall(dofile, vim.env.TASK_ROOT .. '/tests/plan_no_llm.lua'); if not ok then print(err); vim.cmd('cquit') end end) end) end})\n")
            wrapper = base / 'nvim'
            # Remote RPC uses the real executable too; startup alone gets the isolated init.
            wrapper.write_text('#!/bin/sh\ncase "$1" in --server) exec "' + shutil.which('nvim') + '" "$@";; esac\nexec "' + shutil.which('nvim') + '" --headless -u "' + str(config) + '" -i NONE "$@"\n')
            wrapper.chmod(0o755)
            env = dict(os.environ, HOME=str(base), XDG_STATE_HOME=str(base / 'state'),
                       EXPECTED_PLAN=str(workspace / 'plan.md'), TASK_ROOT=str(ROOT),
                       PATH=str(base) + os.pathsep + str(ROOT / 'bin') + os.pathsep + os.environ['PATH'])
            for key in ('TMUX', 'TMUX_PANE', 'PLAN_FILE', 'AGENT_CONFIG_DELEGATE_WORKSPACE', 'COCKPIT_WORKSPACE'):
                env.pop(key, None)
            if selected:
                env['COCKPIT_WORKSPACE'] = '~/' + selected
            result = subprocess.run([str(ROOT / 'bin/plan'), '--no-llm'], env=env,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('PASS: no-model', result.stdout + result.stderr)

if __name__ == '__main__':
    unittest.main()
