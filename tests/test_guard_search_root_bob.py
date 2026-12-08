#!/usr/bin/env python3
"""Opt-in integration with the installed Bob 2.1.0 bundle, no login/model calls.

Usage: python3 tests/test_guard_search_root_bob.py /absolute/path/to/dist/bob.js
Copies the bundle and replaces only its CLI entry point with internal exports.
Runs Bob's actual hook executor, exit handling and filesystem/shell tools.
This does not test the authenticated CLI agent loop or its approval UI.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
bundle = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory(prefix='bob-root-integration-') as temporary, \
        tempfile.TemporaryDirectory(prefix='bob-root-outside-', dir='/var/tmp') as outside:
    base = Path(temporary)
    home, workspace = base / 'home', base / 'workspace'
    home.mkdir()
    workspace.mkdir()
    (workspace / 'marker.txt').write_text('search-root-integration-marker\n')
    (Path(outside) / 'marker.txt').write_text('search-root-integration-marker\n')
    source = bundle.read_text()
    entry = 'hhc().then(async e=>{PQe(),await lwt(),process.exit(e)});'
    assert source.count(entry) == 1, 'Unsupported Bob bundle: CLI entry changed'
    source = source.replace(entry, 'export {q4,mir,Cir,xir,j5e,iA};')
    (base / 'bob.mjs').write_text(source)
    (base / 'node_modules').symlink_to(bundle.parent.parent / 'node_modules', target_is_directory=True)
    env = dict(os.environ, HOME=str(home), SHELL='/bin/bash', OUTSIDE=outside,
               WORKSPACE=str(workspace), RG=shutil.which('rg'))
    for key in ('TMUX', 'TMUX_PANE', 'CODEX_HOME', 'AGENT_APPROVAL_DIR', 'XDG_STATE_HOME'):
        env.pop(key, None)
    subprocess.run(['bash', str(root / 'scripts/install-agent-hooks')], env=env,
                   check=True, capture_output=True)
    (base / 'run.mjs').write_text(r'''
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {q4,mir,Cir,xir,j5e,iA} from './bob.mjs';
const workspace = process.env.WORKSPACE;
const outside = process.env.OUTSIDE;
const config = JSON.parse(fs.readFileSync(process.env.HOME+'/.bob/settings/settings.json'));
const hooks = config.hooks.PreToolUse;
assert(hooks.some(g=>g.hooks.some(h=>h.command==='rtk hook claude')), 'Real RTK required');
const fileSystem = new iA(workspace);
const tools = {
  list_files: new mir(fileSystem),
  glob: new Cir(process.env.RG, ()=>({respectGitIgnore:false})),
  grep: new xir(process.env.RG, ()=>({respectGitIgnore:false})),
  execute_command: new j5e({}, fileSystem),
};
// Plain grep reads explicit files without recursion. RTK changes this to a
// managed command: validate the updated input, not only the original command.
async function execute(input) {
  const output=[], errors=[];
  await tools.execute_command.call({parameters:input,env:{workspace,scheme:'file',id:'grep-followup'},
    pushResult:v=>output.push(v), pushError:v=>errors.push(v), setMetadata:()=>{}});
  return {output:output.join('\n'), errors:errors.join('\n')};
}
let plainAllowed=0, plainBlocked=0;
for (const rtk of [false,true]) {
  const selected = hooks.filter(g=>rtk || !g.hooks.some(h=>h.command==='rtk hook claude'));
  for (const denied of [false,true]) {
    for (const directory of [false,true]) {
      const path = (denied?outside:workspace)+(directory?'':'/marker.txt');
      const input = {command:`grep search-root-integration-marker '${path}'`};
      const payload = {hook_event_name:'PreToolUse',tool_name:'execute_command',tool_input:input,cwd:workspace};
      const control = await q4({PreToolUse:selected.filter(g=>!g.hooks.some(h=>h.command.includes('guard-search-root')))},payload);
      assert.equal(control.blocked,false);
      const baseline = await execute(control.updatedInput??input);
      if (directory) {
        assert.match(baseline.errors,/directory/i);
        assert.doesNotMatch(baseline.output,/search-root-integration-marker/);
      } else {
        assert.equal(baseline.errors,'');
        assert.match(baseline.output,/search-root-integration-marker/);
      }
      const result = await q4({PreToolUse:selected},payload);
      assert.equal(Boolean(result.updatedInput),rtk);
      if (rtk) assert.match(result.updatedInput.command,/^rtk grep /);
      if (!result.blocked) {
        const actual = await execute(result.updatedInput??input);
        if (directory) {
          assert.match(actual.errors,/directory/i);
          assert.doesNotMatch(actual.output,/search-root-integration-marker/);
        } else {
          assert.equal(actual.errors,'');
          assert.match(actual.output,/search-root-integration-marker/);
        }
        plainAllowed++;
      } else {
        assert.match(result.reason,/guard-search-root: search root outside allowlist/);
        plainBlocked++;
      }
      assert.equal(result.blocked,rtk && denied,JSON.stringify(result));
    }
  }
}
console.log('PASS: 8 actual plain-grep no-guard controls: 4 file reads, 4 directory errors');
console.log(`PASS: plain grep: ${plainAllowed} permitted calls (including 3 nonrecursive directory errors), ${plainBlocked} RTK blocks`);
let calls=0, blocks=0, rewrites=0, controls=0;
const commands=['find {path} -name marker.txt', 'rg search-root-integration-marker {path}',
  'grep -r search-root-integration-marker {path}', 'ls -R {path}', 'tree {path}', 'tree -L 2 {path}', 'du -sh {path}'];
for (const rtk of [false,true]) {
  const selected = hooks.filter(g=>rtk || !g.hooks.some(h=>h.command==='rtk hook claude'));
  const treeResult = await q4({PreToolUse:selected},
    {hook_event_name:'PreToolUse',tool_name:'execute_command',tool_input:{command:'tree -l .'},cwd:workspace});
  assert.equal(treeResult.blocked,true);
  assert.match(treeResult.reason,/following descendant symlinks/);
  for (const [name, tool] of Object.entries(tools)) {
    assert(tool.getParameters({workspace}).some(p=>p.name===(name==='execute_command'?'cwd':'path')));
    for (const command of name==='execute_command'?commands:[null]) {
    for (const denied of [false,true]) {
      const path = denied ? outside : workspace;
      const input = name==='execute_command' ? {command:command.replace('{path}', `'${path}'`)} :
        {path, pattern:name==='glob'?'*.txt':'search-root-integration-marker', recursive:true};
      const payload = {hook_event_name:'PreToolUse',tool_name:name,tool_input:input,cwd:workspace};
      const result = await q4({PreToolUse:selected},payload);
      assert.equal(result.blocked,denied,JSON.stringify(result));
      if (denied) {
        assert.match(result.reason,/guard-search-root: search root outside allowlist/);
        blocks++;
      } else {
        const output=[], errors=[];
        if(result.updatedInput) {rewrites++; assert.match(result.updatedInput.command,/^rtk /);}
        await tool.call({parameters:result.updatedInput??input,env:{workspace,scheme:'file',id:'guard-integration'},
          pushResult:v=>output.push(v), pushError:v=>errors.push(v), setMetadata:()=>{}});
        assert.deepEqual(errors,[]);
        assert.match(output.join('\n'),command?.startsWith('du ')?/workspace/:/marker/);
        calls++;
      }
      // Baseline: no guard means Bob's hook runner does not cancel this request.
      const control=await q4({PreToolUse:selected.filter(g=>!g.hooks.some(h=>h.command.includes('guard-search-root')))},payload);
      assert.equal(control.blocked,false); controls++;
    }
    }
  }
}
assert(rewrites>0);
console.log('PASS: tree -l exit-2 cancellation with and without RTK');
console.log(`PASS: Bob 2.1.0 actual tools: ${calls} allowed executions, ${blocks} exit-2 blocks; ${rewrites} RTK rewrites and ${controls} no-guard controls`);
process.exit(0);
''')
    subprocess.run(['node', str(base / 'run.mjs')], cwd=workspace, env=env, check=True)
