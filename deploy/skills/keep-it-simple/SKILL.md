---
name: keep-it-simple
description: Choose a simpler finished design when repairing a failing workflow or considering a new mechanism.
---

Follow the user's operation from its entry point to the component responsible for the result. Identify where the authorization, target and failure outcome must be preserved. Try the existing execution path first.

Compare what each design leaves the user and maintainer to do. Prefer the design with fewer steps, owners, paths, dependencies and ways to fail. A larger replacement can be simpler to operate. Before adding a component or fallback, name the requirement the existing path cannot meet. Consider deleting or replacing the failing mechanism when another workaround would keep it alive.

Reproduce the reported operation and observe the failure at the relevant boundary. Repeat it after the change and check the intended result, including which target was affected. State which parts ran in the real environment, which were fixtures, and what remains unverified when the real operation is unavailable.
