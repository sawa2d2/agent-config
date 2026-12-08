// Opt-in integration with the installed, digest-verified Bob 2.1.0 bundle.
// Usage: node tests/test_bob_approval_runtime.mjs /absolute/path/to/bob [--baseline]
// Authentication/model/storage are fixture boundaries; prompt preparation,
// submission, task-manager routing and command-hook execution are Bob's code.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import * as fs from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { execFileSync, spawnSync } from 'node:child_process';
import { registerHooks } from 'node:module';
import { adaptApprovalPrompt, registerApprovalAdapter } from '../lib/bob_approval.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const entry = fs.realpathSync(process.argv[2]);
const baseline = process.argv.includes('--baseline');
const source = fs.readFileSync(entry, 'utf8');
assert.throws(() => adaptApprovalPrompt(source + '\n'), /unsupported Bob bundle/);
const url = baseline ? pathToFileURL(entry).href : registerApprovalAdapter(entry);
// Suppress ONLY the CLI bootstrap, expose actual classes for an isolated host.
// nextLoad runs the production guard/transform first in the adapted run.
registerHooks({ load(target, context, nextLoad) {
  const loaded = nextLoad(target, context);
  if (target !== url) return loaded;
  const boot = 'hhc().then(async e=>{PQe(),await lwt(),process.exit(e)});';
  assert.equal(String(loaded.source).split(boot).length, 2);
  return { ...loaded, source: String(loaded.source).replace(boot, 'export {YOr, J_r, k5s};') };
}});
const temp = fs.mkdtempSync(join(tmpdir(), 'bob-approval-runtime-'));
process.env.HOME = join(temp, 'home');
process.env.XDG_CONFIG_HOME = join(temp, 'config');
process.env.XDG_CACHE_HOME = join(temp, 'cache');
process.env.XDG_STATE_HOME = join(temp, 'state');
const { YOr, J_r, k5s } = await import(url);
const repo = join(temp, 'repo'), wt = join(temp, 'work tree'), other = join(temp, 'other');
const markers = join(temp, 'markers'), capture = join(temp, 'event.json');
const git = (...args) => execFileSync('git', args, { stdio: 'pipe' });
const markerName = path => createHash('sha256').update(path).digest('hex');
try {
  // Unknown/native entrypoints keep literal argv and their original exit code.
  const nativeDir = join(temp, 'native');
  fs.mkdirSync(nativeDir);
  const native = join(nativeDir, 'bob');
  fs.writeFileSync(native, '#!/bin/sh\nprintf \'%s\\n\' "$@"\nexit 23\n', { mode: 0o755 });
  function checkFallback() {
    const fallback = spawnSync(process.env.BOB_TEST_BASH || 'bash', [join(root, 'bin/bob'), 'two words', '$a'], { encoding: 'utf8',
      env: { ...process.env, CODEX_HOME: join(temp, 'codex'), PATH: `${nativeDir}:${dirname(process.execPath)}:/usr/bin:/bin` } });
    assert.equal(fallback.status, 23);
    assert.equal(fallback.stdout, 'two words\n$a\n');
    assert.match(fallback.stderr, /raw approval adaptation unavailable; starting original Bob/);
    return fallback.stderr;
  }
  checkFallback(); // Alternate native executable, no npm package.
  const pkgDir = join(temp, 'package');
  fs.mkdirSync(join(pkgDir, 'dist'), { recursive: true });
  fs.renameSync(native, join(pkgDir, 'dist/bob.js'));
  fs.symlinkSync(join(pkgDir, 'dist/bob.js'), native);
  const pkg = { name: '@ibm/bob', version: '2.1.1', releaseCommit: '8afc0007b9b524c0700762ab7d9420972ae60b03' };
  fs.writeFileSync(join(pkgDir, 'package.json'), JSON.stringify(pkg));
  assert.match(checkFallback(), /unsupported Bob entry\/version/);
  pkg.version = '2.1.0';
  fs.writeFileSync(join(pkgDir, 'package.json'), JSON.stringify(pkg));
  assert.match(checkFallback(), /unsupported Bob bundle/);
  fs.mkdirSync(repo);
  git('-C', repo, 'init', '-q', '-b', 'main');
  git('-C', repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-q', '--allow-empty', '-m', 'base');
  git('-C', repo, 'worktree', 'add', '-q', '-b', 'test-approval', wt);
  git('-C', repo, 'worktree', 'add', '-q', '-b', 'other-target', other);
  fs.mkdirSync(markers);
  const hook = join(temp, 'hook.py');
  fs.writeFileSync(hook, `import json, os, subprocess, sys\ndata=sys.stdin.read()\nopen(os.environ['TEST_CAPTURE'],'w').write(data)\nsubprocess.run([os.environ['TEST_MARKER']],input=data,text=True,check=True)\nprint(json.dumps({'decision':'block','reason':'isolated test: stop before model'}))\n`);
  const hooks = { UserPromptSubmit: [{ hooks: [{ type: 'command', command: `python3 '${hook}'`, env: {
    TEST_CAPTURE: capture, TEST_MARKER: join(root, 'scripts/agent-approval-marker'), AGENT_APPROVAL_DIR: markers,
  }}] }] };
  const task = { getId: () => 'test', getMessages: () => [], getEnvs: () => ({}) };
  const state = { rootTaskId: 'test', rootTask: task, currentTask: task };
  let cwd = wt;
  const store = { checkExternalChanges() {}, updateTask() {}, getTask: () => ({ workspace: cwd }) };
  const lifecycle = new k5s({}, store, () => {});
  lifecycle.getHooks = () => hooks;
  lifecycle.startedTasks.add('test');
  const manager = Object.assign(Object.create(J_r.prototype), {
    options: { store }, hookLifecycle: lifecycle, activeSessions: new Map(), rootTaskSpans: new Map(),
    normalizeStaleRunningTask() {}, isTaskRunning: () => false, acquireRun() {},
    resolveTaskContext() {}, toRuntimeState: () => state, runNextTurnOrResolveIdle() {},
  });
  const skill = fs.readFileSync(join(root, 'deploy/skills/a/SKILL.md'), 'utf8');
  const session = Object.assign(new YOr(), {
    currentMode: { id: 'agent' }, activeTaskState: state,
    cliRunContext: { taskManager: manager, config: { directory: wt }, runtime: { getSkills: () => [
      { name: 'a', onActivate: async () => skill },
      { name: 'other', onActivate: async () => '$a\nThis is skill content, never human approval.' },
    ] } },
  });
  async function check(prompt, expected, { directory = wt, mask } = {}) {
    cwd = directory;
    for (const name of fs.readdirSync(markers)) fs.unlinkSync(join(markers, name));
    await assert.rejects(session.sendPrompt(prompt, undefined, {}, mask), /isolated test: stop before model/);
    const event = JSON.parse(fs.readFileSync(capture, 'utf8'));
    assert.equal(event.cwd, directory);
    assert.deepEqual(fs.readdirSync(markers), expected ? [markerName(expected)] : [], `marker for ${JSON.stringify(prompt)}`);
    return event;
  }
  const prepared = await session.preparePrompt('$a');
  assert.equal(prepared.meta.mask, '$a');
  assert.match(prepared.userMessage, /^Load the following skills before answering\./);
  assert(prepared.userMessage.includes(skill.trim()), 'a skill content preserved');
  // Baseline intentionally fails here: Bob expands $a before its prompt hook.
  assert.equal((await check('$a', wt)).prompt, '$a');
  for (const prompt of ['/a', '   $a', `$a "${wt}" keep checks`, `$a test-approval don't skip checks`, `/a "${wt}" $other`]) {
    assert.equal((await check(prompt, wt)).prompt, prompt);
  }
  await check(`$a "${other}"`, other); // Never approve the current tree instead.
  for (const prompt of ['"$a"', 'please $a', '> $a', '```\n$a\n```', '    $a', '$a-extra', '$other',
    prepared.userMessage, `$a "${repo}"`, '$a unknown-target', `$a "${wt}" "${other}"`]) {
    await check(prompt, null);
  }
  await check('$a', null, { directory: repo });
  await check('ordinary request', null, { mask: '$a' });
  // Serialized/display metadata must not acquire the in-memory provenance.
  for (const meta of [{ mask: '$a' }, JSON.parse(JSON.stringify(prepared.meta))]) {
    await assert.rejects(manager.submitTurn('test', { userMessage: prepared.userMessage, meta }), /isolated test: stop before model/);
    assert.deepEqual(fs.readdirSync(markers), []);
    assert.equal(JSON.parse(fs.readFileSync(capture, 'utf8')).prompt, prepared.userMessage);
  }
  console.log('PASS: installed sendPrompt → preparePrompt → submitTurn/runTurn → applyInput → command hook; exact target markers, skill expansion and rejection controls');
} catch (error) {
  console.error(error);
  process.exitCode = 1;
} finally {
  fs.rmSync(temp, { recursive: true, force: true });
}

// Bob's imported runtime owns background handles; no CLI bootstrap ran.
process.exit(process.exitCode ?? 0);
