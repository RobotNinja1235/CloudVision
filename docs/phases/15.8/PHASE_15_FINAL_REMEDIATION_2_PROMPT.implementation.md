# CLOUDVISION — PHASE 15 FINAL REMEDIATION 2 IMPLEMENTATION CONTRACT

## Purpose

Close exactly two remaining findings:

- CV-15.6-CP-001
- CV-15-TEST-001

and provide a stable isolated workspace for final Codex verification.

---

## Workspace contract

Do all work in:

`C:\VSCode Projects\CloudVision-phase15-final`

Branch:

`phase-15-final-remediation-2`

Base:

`796a1bb172ee9e11d330272f23edc46e635aa481`

The existing Phase 16 worktree at:

`C:\VSCode Projects\CloudVision`

is outside scope and must remain untouched.

---

## Lifecycle-link parity contract

A lifecycle count and its ServiceNow drill-down link must describe the same filtered population.

If the dashboard API uses:

`from = F`
`to = T`

then the ServiceNow link must preserve F/T at source-supported time precision.

Date-only conversion is forbidden for rolling/custom instant ranges.

The state and team filters must remain identical to the count population.

Use one shared resolved range; do not recompute time independently.

---

## Source precision

Audit the actual ServiceNow date-time query convention already used by the application.

If source query precision is one second:

- deliberately normalize instants to that precision
- document inclusive/exclusive behavior
- write tests at second boundaries

Do not turn an instant range into whole calendar days.

---

## Atomicity-test contract

The test suite must prove the source mirror mutation and cursor advancement cannot be independently durable.

The guard is only accepted if it detects BOTH negative controls:

A. mirror is committed before cursor write
B. cursor is committed before mirror write

A healthy single transaction passes.

Durability assertions must be made through a new database connection/session.

Do not commit mutation code used only as a negative control.

---

## Suggested robust failure injection

Prefer an injection seam that raises after the second logical write has been staged but before the authoritative transaction exits.

For example, if the cursor persistence function can be wrapped:

1. call original cursor persistence so cursor state is staged
2. raise an injected exception
3. transaction must roll back both mirror and cursor

If mirror had been prematurely committed, the fresh-connection assertion will expose it.

Add the complementary guard/negative control required to catch cursor-first splitting as well.

Do not tie the test to irrelevant HTTP fetch failure.

---

## Closed findings

The following are regression-only checks:

- late same-second row recovery
- AI source replay canonical parity
- Knowledge Sources async race

Do not change their design unless directly necessary.

---

## Full validation discipline

Run tests sequentially against one isolated PostgreSQL test database.

Do not run a second pytest process on that same DB.

Do not allow the remediation worktree to change during the full suite.

If the workspace changes, discard that run as certification evidence and rerun from a stable snapshot.

---

## Acceptance

Ready for Codex re-review only when:

- lifecycle API/link exact boundary parity is proven
- both split-transaction negative controls are caught
- full validation completes on an unchanged remediation worktree
- the remediation branch is pushed and clean
- Phase 16 worktree remains untouched
