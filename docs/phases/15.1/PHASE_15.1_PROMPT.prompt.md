# 15.1 EXECUTION PROMPT

You are the implementation agent for CloudVision.

Repository:

```text
C:/VSCode Projects/CloudVision
```

Implement **Phase 15.1 only**.

Before changing anything:

1. Read this file completely:
   `PHASE_15.1_PROMPT.implementation.md`
2. Inspect the current repository and existing migrations/services/tests/components before designing changes.
3. Reuse existing architecture wherever the implementation specification says to audit/reuse.
4. Check current `main`, HEAD, origin/main, and worktree status.
5. If the repository already contains a newer correct implementation of a requirement, verify it with tests instead of duplicating it.

The adjacent implementation document is the authoritative scope and acceptance contract for this run.

Important execution rules:

- This is an IMPLEMENTATION task, not a review-only task.
- Do not start later Phase 15.x work.
- Do not start Phase 16.
- ServiceNow is GET-only. Never mutate ServiceNow.
- Do not reset/drop/recreate DEVELOPMENT.
- Do not silently change accepted business calculations outside this phase.
- Preserve existing real local AI configuration unless the phase explicitly requires a config change.
- Run focused tests first, then the broader suites required by the implementation document.
- Do not claim tests passed if they were not run.
- Commit and push `main` only after the required tests pass.
- Finish with a concise report that follows the implementation document's required final-report structure.
