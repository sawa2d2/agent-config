#!/usr/bin/env node
import { registerApprovalAdapter } from '../lib/bob_approval.mjs';

const check = process.argv[2] === '--check';
let url;
try {
  url = registerApprovalAdapter(process.argv[check ? 3 : 2]);
} catch (error) {
  console.error(`bob: ${error.message}; raw approval adaptation unavailable${check ? '; starting original Bob' : ''}`);
  process.exitCode = 1;
}
if (url && !check) {
  // Preserve Bob's native argv, module URL and relative dependency resolution.
  process.argv.splice(1, 1);
  // Ordinary delegates identify their running agent by its process name.
  process.title = 'bob';
  await import(url);
}
