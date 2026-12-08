// Bob's private call path is guarded by the complete reviewed bundle digest.
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { readFileSync, realpathSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import * as module from 'node:module';

const digest = 'aacb0eb6541cf9a79a778d39a884cf2e8aca34d379c1bc223a9f8a802f10f2d2';
const release = '8afc0007b9b524c0700762ab7d9420972ae60b03';
const preparation = 'return{userMessage:l.prompt,meta:r?{mask:r}:void 0}';
const submission = 'hook_event_name:"UserPromptSubmit",prompt:t.userMessage';
const execution = 'async applyInput(e,t){this.cancelIdlePrompt(e.rootTaskId);';

export function recordApprovalPrompt(prompt, cwd) {
  // Keep target resolution and the gfinish protocol in the shared recorder.
  // Preserve its fail-closed target checks and diagnostics on write failure.
  execFileSync(fileURLToPath(new URL('../scripts/agent-approval-marker', import.meta.url)), {
    input: JSON.stringify({ hook_event_name: 'UserPromptSubmit', prompt, cwd }),
    stdio: ['pipe', 'ignore', 'inherit'],
  });
}

export function adaptApprovalPrompt(source) {
  if (createHash('sha256').update(source).digest('hex') !== digest) {
    throw new Error('unsupported Bob bundle; approval adaptation requires the reviewed Bob 2.1.0 implementation');
  }
  for (const anchor of [preparation, submission, execution]) {
    if (source.split(anchor).length !== 2) throw new Error('unsupported Bob approval call path');
  }
  // Only preparePrompt's literal submitted text can populate this map. The same
  // meta object reaches applyInput before persistence or model execution. Neither
  // pasted expansions nor serialized/display metadata can recreate its identity.
  const provenance = `
import { recordApprovalPrompt as agentConfigBobRecordApproval } from ${JSON.stringify(import.meta.url)};
const agentConfigBobApprovalPrompts = new WeakMap();
function agentConfigBobApprovalMeta(meta, prompt) {
  if (/^ {0,3}(?:\\/a|\\$a)(?=$|[ \\t\\r\\n])/.test(prompt)) {
    meta ??= {};
    agentConfigBobApprovalPrompts.set(meta, prompt);
  }
  return meta;
}
`;
  return source.replace('\n', '\n' + provenance)
    .replace(preparation, 'return{userMessage:l.prompt,meta:agentConfigBobApprovalMeta(r?{mask:r}:void 0,t)}')
    // Approval is an execution fence, independent of optional Bob command hooks.
    // Retain the existing hook payload and behavior for configured hooks.
    .replace(execution, execution + 'if(e.scheme==="file"&&agentConfigBobApprovalPrompts.has(t?.meta))agentConfigBobRecordApproval(agentConfigBobApprovalPrompts.get(t.meta),e.cwd);')
    .replace(submission, 'hook_event_name:"UserPromptSubmit",prompt:agentConfigBobApprovalPrompts.get(t.meta)??t.userMessage');
}

export function registerApprovalAdapter(executable) {
  if (Number(process.versions.node.split('.')[0]) !== 24 || typeof module.registerHooks !== 'function') {
    throw new Error('Bob approval adaptation requires Node 24 with node:module.registerHooks');
  }
  const entry = realpathSync(executable);
  const packageFile = resolve(dirname(entry), '../package.json');
  const pkg = JSON.parse(readFileSync(packageFile, 'utf8'));
  if (pkg.name !== '@ibm/bob' || pkg.version !== '2.1.0' || pkg.releaseCommit !== release ||
      entry !== resolve(dirname(packageFile), 'dist/bob.js')) {
    throw new Error('unsupported Bob entry/version; expected the reviewed @ibm/bob 2.1.0 dist/bob.js');
  }
  const url = pathToFileURL(entry).href;
  // Validate before starting Bob; validate again at load to reject changed bytes.
  adaptApprovalPrompt(readFileSync(entry, 'utf8'));
  module.registerHooks({
    load(target, context, nextLoad) {
      const loaded = nextLoad(target, context);
      if (target !== url) return loaded;
      return { ...loaded, source: adaptApprovalPrompt(String(loaded.source)) };
    },
  });
  return url;
}
