import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class PlannerLedger(unittest.TestCase):
    def test_origin_registration_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            workspace = base / 'workspace'
            workspace.mkdir()
            script = base / 'test.lua'
            script.write_text('''
vim.opt.runtimepath:prepend(vim.env.TEST_REPO .. '/deploy/nvim')
local state = require('agent_config_planner_state')
assert(state.lookup({ workspace = vim.env.TEST_WORKSPACE, adapter = 'bob', session = 'retry' }) == nil)
local register = state.register
state.register = function() error('simulated ledger write failure') end
local chat = { adapter = { name = 'bob' }, acp_connection = {
  _agent_config_workspace = vim.env.TEST_WORKSPACE, session_id = 'retry' }, _cockpit = { section_title = 'Example' } }
local progress = require('agent_config_progress')
assert(not pcall(progress.origin, chat), 'A failed ledger write must be reported')
state.register = register
progress.origin(chat)
local identity = { workspace = vim.env.TEST_WORKSPACE, adapter = 'bob', session = 'retry' }
assert(state.lookup(identity) == 'active', 'Retry must register the already-created origin')
state.set(identity, 'done')
progress.origin(chat)
assert(state.lookup(identity) == 'done', 'Opening an existing origin must preserve done')
chat.acp_connection.session_id = 'notification-retry'
state.register = function() error('simulated ledger write failure') end
local notifications = require('agent_config_worker_notifications')
assert(not pcall(notifications.origin, chat), 'Notification registration failure must be reported')
state.register = register
notifications.origin(chat)
identity.session = 'notification-retry'
assert(state.lookup(identity) == 'active', 'Notification origin registration must be retried')
vim.cmd('qa!')
''')
            env = dict(os.environ, HOME=tmp, XDG_STATE_HOME=str(base / 'state'),
                       TEST_REPO=str(ROOT), TEST_WORKSPACE=str(workspace))
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l', str(script)],
                                    env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_ledger_is_authoritative(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            workspace = str(base / 'workspace')
            Path(workspace).mkdir()
            state = base / 'state' / 'nvim' / 'agent-config' / 'cockpit'
            origins = state / 'origins'
            origins.mkdir(parents=True)
            identity = dict(workspace=workspace, adapter='bob', session='session-one')
            key = hashlib.sha256(json.dumps(list(identity.values()), separators=(',', ':')).encode()).hexdigest()
            origin = origins / (key + '.json')
            origin.write_text(json.dumps(identity))
            Path(str(origin) + '.planner-state').write_text(json.dumps(dict(identity=identity, state='active')))
            ledgers = state / 'planner-ledgers'
            ledgers.mkdir()
            old_ledger = ledgers / (hashlib.sha256(workspace.encode()).hexdigest() + '.json')
            old_ledger.write_text(json.dumps(dict(workspace=workspace, planners=[dict(adapter='bob', session='session-one', state='active')])))
            ledger = Path(workspace) / 'planner-ledger.json'
            ledger.write_text(json.dumps(dict(workspace=workspace, planners=[dict(adapter='bob', session='session-one', state='done', _comment='Example section')])))
            script = base / 'test.lua'
            script.write_text('''
vim.opt.runtimepath:prepend(vim.env.TEST_REPO .. '/deploy/nvim')
local m = require('agent_config_planner_state')
local id = {workspace=vim.env.TEST_WORKSPACE, adapter='bob', session='session-one'}
assert(m.get(id) == 'done', 'Ledger must override retained legacy sidecar')
m.set(id, 'active')
assert(m.get(id) == 'active')
local ledger = vim.env.TEST_LEDGER
local value = vim.json.decode(table.concat(vim.fn.readfile(ledger), '\\n'))
assert(value.planners[1]._comment == 'Example section', 'State changes must preserve comments')
value.planners = {}
vim.fn.writefile({vim.json.encode(value)}, ledger)
assert(not pcall(m.get, id), 'Missing entry must fail closed')
value.planners = {{adapter='bob',session='session-one',state='done'}, {adapter='bob',session='session-one',state='active'}}
vim.fn.writefile({vim.json.encode(value)}, ledger)
assert(not pcall(m.get, id), 'Duplicate entry must fail closed')
vim.cmd('qa!')
''')
            env = dict(os.environ, HOME=tmp, XDG_STATE_HOME=str(base / 'state'), TEST_REPO=str(ROOT),
                       TEST_WORKSPACE=workspace, TEST_LEDGER=str(ledger))
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l', str(script)],
                                    env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(Path(str(origin) + '.planner-state').read_text())['state'], 'active')

    def test_existing_ledger_is_migrated_without_removing_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            workspace = base / 'workspace'
            workspace.mkdir()
            cockpit = base / 'state/nvim/agent-config/cockpit'
            origins = cockpit / 'origins'
            origins.mkdir(parents=True)
            identity = dict(workspace=str(workspace), adapter='bob', session='one')
            key = hashlib.sha256(json.dumps(list(identity.values()), separators=(',', ':')).encode()).hexdigest()
            (origins / (key + '.json')).write_text(json.dumps(identity))
            ledgers = cockpit / 'planner-ledgers'
            ledgers.mkdir()
            source = ledgers / (hashlib.sha256(str(workspace).encode()).hexdigest() + '.json')
            content = json.dumps(dict(workspace=str(workspace), planners=[dict(adapter='bob', session='one', state='done')]))
            source.write_text(content)
            script = base / 'test.lua'
            script.write_text("""
vim.opt.runtimepath:prepend(vim.env.TEST_REPO .. '/deploy/nvim')
local state = require('agent_config_planner_state')
local id = {workspace=vim.env.TEST_WORKSPACE, adapter='bob', session='one'}
assert(state.get(id) == 'done')
assert(vim.fn.filereadable(vim.env.TEST_WORKSPACE .. '/planner-ledger.json') == 1, 'Workspace ledger missing')
state.set(id, 'active')
assert(state.get(id) == 'active')
vim.cmd('qa!')
""")
            env = dict(os.environ, HOME=tmp, XDG_STATE_HOME=str(base / 'state'), TEST_REPO=str(ROOT), TEST_WORKSPACE=str(workspace))
            result = subprocess.run(['nvim', '--headless', '-u', 'NONE', '-i', 'NONE', '-l', str(script)],
                                    env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(source.read_text(), content)
            self.assertEqual(json.loads((workspace / 'planner-ledger.json').read_text())['planners'][0]['state'], 'active')
