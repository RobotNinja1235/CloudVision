# CLOUDVISION — PHASE 15 FINAL REMEDIATION 2

## Mode
IMPLEMENTATION / CORRECTION TASK FOR CLAUDE

The latest independent Codex re-review returned:

`CORRECTIONS REQUIRED — DO NOT START PHASE 16`

Three previous findings are CLOSED. Two findings remain OPEN:

1. `CV-15.6-CP-001` — P2 — lifecycle ServiceNow links discard the rolling-window time boundaries.
2. `CV-15-TEST-001` — P3 — the committed atomicity regression guard still passes under split mirror/cursor commits.

There is also one process requirement:

3. Re-establish a stable Phase 15 review workspace and complete full validation without concurrent Phase 16 edits.

Do not reopen the three findings Codex already closed unless your changes directly affect them.

---

# 1. Repository / workspace isolation — mandatory

The normal repository worktree is currently being used for Phase 16 work:

`C:\VSCode Projects\CloudVision`

Do NOT switch branches, reset, stash, clean, modify, or commit that Phase 16 worktree as part of this remediation.

Do NOT discard any Phase 16 work.

Create a separate Git worktree for the Phase 15 correction from the accepted remediation baseline:

`796a1bb172ee9e11d330272f23edc46e635aa481`

Recommended:

```powershell
cd "C:\VSCode Projects\CloudVision"

git worktree add -b phase-15-final-remediation-2 `
  "C:\VSCode Projects\CloudVision-phase15-final" `
  796a1bb172ee9e11d330272f23edc46e635aa481
```

Perform ALL Phase 15 remediation work only in:

`C:\VSCode Projects\CloudVision-phase15-final`

Before editing, verify in that worktree:

- branch = `phase-15-final-remediation-2`
- HEAD = `796a1bb172ee9e11d330272f23edc46e635aa481`
- tracked worktree clean
- `git diff --check` clean

Read completely:

`docs/phases/15.8/PHASE_15_FINAL_REMEDIATION_2_PROMPT.implementation.md`

Treat both files as binding.

The Phase 16 feature work may remain preserved in the original worktree, but it must not modify this isolated worktree during validation/re-review.

---

# 2. CV-15.6-CP-001 — lifecycle ServiceNow link boundary parity

## Reproduce before fixing

Use a fixed rolling range such as:

- from = `2026-08-05T09:30:17.123Z`
- to = `2026-08-12T09:30:17.123Z`

Confirm current behavior:

API request uses the exact rolling instants.

Lifecycle ServiceNow URL reduces them to calendar dates such as:

- `start_date>=2026-08-05`
- `start_date<2026-08-12`

This is wrong because the linked ServiceNow list no longer represents the same population as the dashboard lifecycle count.

## Required invariant

For the same lifecycle filter state:

**dashboard API population == lifecycle ServiceNow-link population**

with respect to:

- lower time boundary
- upper time boundary
- lifecycle state
- team filter when present
- any other shared population filter

The link must preserve the rolling instant boundaries, not only the calendar dates.

## Implementation requirements

Audit:

- `frontend/src/features/changes/ChangeLifecycleFlow.tsx`
- `frontend/src/features/changes/serviceNowLinks.ts`
- shared time-range serialization
- existing ServiceNow link helpers
- accepted timezone/source-precision conventions

Do not invent a second time-range resolver.

Pass the already-resolved `from` and `to` instants into ServiceNow-link generation.

Generate a ServiceNow query that preserves the actual instant boundaries using the existing instance/source timezone semantics.

Important:

- do not silently truncate to dates
- do not extend to tomorrow midnight
- do not change the API range
- do not change rolling last-week/month semantics
- do not weaken lifecycle state/team filtering
- do not expose raw `Asia/Jerusalem` in visible UI
- do not put credentials in URLs
- preserve safe public ServiceNow base URL handling

If ServiceNow query syntax has one-second precision, normalize both API/link parity comparisons to the source precision deliberately and document the rule. Do not accidentally lose an entire day or current-day activity.

## Required tests

Add tests that inspect actual boundary VALUES, not only operators.

At minimum:

- `last_week` exact from/to
- `last_month` exact from/to
- custom range with non-midnight time
- current-day upper boundary
- lower-bound activity just before selected instant is excluded
- activity at/after lower bound follows the same inclusion rule as API
- upper-bound inclusion/exclusion matches the backend contract
- state filter preserved
- team filter preserved
- ServiceNow base URL sanitization preserved
- no credentials

The test must compare the API-request boundaries and ServiceNow-link boundaries derived from the SAME fixed range.

A test that only asserts `>=` / `<` operators is insufficient.

---

# 3. CV-15-TEST-001 — split-transaction-sensitive atomicity guard

## Current gap

The production implementation is currently atomic.

The remaining defect is the regression guard.

Codex inserted a process-local negative control equivalent to:

`session.commit()`

immediately after mirror upsert and before cursor advancement.

All six committed atomicity tests still passed.

That means a future regression could split mirror and cursor commits while the tests remain green.

## Required invariant for the test suite

The committed regression test must FAIL if either logical write is made durable independently:

### Bad mutation A
mirror commit first, cursor later.

### Bad mutation B
cursor commit first, mirror later.

The healthy production implementation must pass.

## Required test design

Do not merely fail "the first commit that can see a Change row".

Inject failure only AFTER the test can establish that both logical writes should belong to the same atomic unit, while still before the legitimate authoritative commit becomes durable.

A strong design may:

- hook/patch the cursor persistence seam so the original cursor write is staged and then an exception is raised before transaction exit; and/or
- instrument the authoritative transaction boundary directly; and/or
- add an explicit mutation/negative-control harness proving both split orders are caught

The exact implementation should match repository architecture.

Required durability assertions must use a fresh PostgreSQL connection/session.

## Required proof

The final report must show:

1. healthy production implementation -> atomicity tests PASS
2. temporary mirror-first split-commit negative control -> relevant test FAILS
3. temporary cursor-first split-commit negative control -> relevant test FAILS
4. negative controls reverted
5. healthy implementation -> tests PASS again

Do not commit the negative-control mutations.

Also preserve the existing useful post-commit derivative-recovery test.

---

# 4. Preserve already-closed findings

Codex already CLOSED:

- `CV-15.7-CP-001` late same-second ServiceNow cursor
- `CV-15.8-CP-001` AI source replay parity
- `CV-15-TEST-002` Knowledge Sources async race

Your changes must not regress them.

Run focused guards for these areas, but do not redesign them.

Preserve:

- ServiceNow GET-only
- compound `(sys_updated_on, sys_id)` cursor
- sealed/inexact newest-second behavior
- keyset pagination
- per-dataset cursor isolation
- `cmdb_ci_service` freshness
- source-publication barrier
- AI canonical source payload replay
- exact per-message source isolation
- RAG/E5 contracts
- no user-facing `לא סווג`
- fallback `תחזוקה`
- accepted Changes visual parity

---

# 5. Phase boundary

Do NOT implement Phase 16 in the isolated Phase 15 worktree.

Do NOT merge the existing Phase 16 feature branch.

Do NOT modify:

`C:\VSCode Projects\CloudVision`

as part of this task.

Do NOT start Phase 17+ or Phase 21.

No DEVELOPMENT reset.
No ServiceNow mutation.
No RAG rebuild required.

---

# 6. Validation — stable snapshot required

All tests must run from:

`C:\VSCode Projects\CloudVision-phase15-final`

No concurrent code changes are allowed in that worktree during validation.

Do not run multiple pytest processes concurrently against the same `cloudvision_test` database.

## Backend focused

Run at minimum:

- sync cursor boundary tests
- sync commit atomicity tests
- incremental sync tests
- AI source replay/session tests
- ServiceNow read-only tests

## Frontend focused

Run at minimum:

- time range preset/provider tests
- Change lifecycle/Change Activity tests
- ServiceNow-link tests
- Knowledge Sources tests
- SourceCard tests

## Full

Run:

- `pytest -m "not integration"`
- full PostgreSQL-backed pytest suite with both DATABASE_URL and TEST_DATABASE_URL validated to isolated `cloudvision_test`
- frontend full Vitest
- typecheck
- lint
- build
- Ruff check
- Ruff format check
- `git diff --check`

Do not claim full-suite success if the worktree changes while it runs.

---

# 7. Commit / push

After all validation passes:

Commit on:

`phase-15-final-remediation-2`

Suggested commit:

`fix: close final phase 15 review gaps`

Push that branch.

Do NOT merge to `main` yet.

The branch will receive one final Codex narrow re-review first.

Confirm:

- feature remediation branch pushed
- HEAD == origin/phase-15-final-remediation-2
- isolated worktree clean

---

# 8. Required report

Return exactly:

# CLOUDVISION PHASE 15 FINAL REMEDIATION 2 REPORT

## Repository / isolation
- source baseline
- remediation worktree path
- remediation branch
- final HEAD
- origin branch
- worktree
- original Phase 16 worktree untouched confirmation

## CV-15.6-CP-001
- baseline reproduction
- root cause
- ServiceNow instant-query design
- timezone/source-precision behavior
- API/link parity proof
- last-week proof
- last-month proof
- custom-range proof
- status: RESOLVED / OPEN

## CV-15-TEST-001
- final atomicity test design
- healthy implementation result
- mirror-first split negative-control result
- cursor-first split negative-control result
- fresh-connection durability assertions
- post-commit derivative recovery
- status: RESOLVED / OPEN

## Closed-finding regression guards
PASS/FAIL:
- late same-second cursor
- AI replay parity
- Knowledge Sources async behavior
- ServiceNow GET-only
- compound cursor/keyset
- per-dataset isolation
- cmdb_ci_service freshness
- source-publication barrier
- RAG/E5
- no user-facing `לא סווג`
- fallback `תחזוקה`
- Changes visual parity

## Tests
Exact commands and exact results.

## Boundaries
PASS/FAIL:
- no Phase 16 implementation in remediation worktree
- original Phase 16 worktree untouched
- no DEVELOPMENT reset
- no ServiceNow mutation
- no RAG rebuild
- no secrets

## Final status

End exactly:

`CLOUDVISION PHASE 15 FINAL REMEDIATION 2 COMPLETE — READY FOR CODEX RE-REVIEW`
