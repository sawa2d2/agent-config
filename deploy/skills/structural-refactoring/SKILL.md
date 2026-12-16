---
name: structural-refactoring
description: Refactor module boundaries when a change spans callers or unrelated changes interfere, while preserving observable behavior.
---

Pick one change worth making easier. Within scope, look for repeated edits in recent history or trace a concrete requested change through its callers. Favor the boundary where the most coordination would disappear. Name the exact edits the change requires today.

Trace the operation from each affected entry point. Identify who makes each decision, who creates and mutates state, and who controls each dependency and its lifetime. Note what callers must know about ordering and failure.

- Consolidate a scattered rule or state transition behind one operation when callers can shed that knowledge.
- Split responsibilities that change independently when each can own its decisions without sharing mutable internals.
- Consider deleting a layer. If doing so spreads its logic across callers, keep the protection it provides. Retain the current design if moving the boundary only relocates complexity.

Before editing, run success and failure cases through the normal entry points. Record inputs, starting state, outputs, errors or exit status, and the target, order and count of side effects, including writes that must never happen. Add focused characterization checks where coverage is missing.

Move one responsibility or caller at a time. Repeat the same checks from equivalent starting states after each step. Investigate any difference before proceeding. Keep behavior changes separate. Remove superseded paths once all callers have moved.

Trace the same representative change again without shipping it. Show the edit sites and ownership before and after, including any new dependencies. Reconsider the design if callers still coordinate the same details. Report observed results, fixtures and unverified paths.
