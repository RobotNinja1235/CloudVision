# CLOUDVISION — CODEX FINAL REMEDIATION RE-REVIEW

## Mode
**INDEPENDENT READ-ONLY NARROW RE-REVIEW**

This is the final Codex verification after the Phase 15 final checkpoint remediation.

Repository:
`C:\VSCode Projects\CloudVision`

Expected remediation HEAD:
`796a1bb172ee9e11d330272f23edc46e635aa481`

Before reviewing, verify:
- repository root is correct
- branch is `main`
- `HEAD == origin/main`
- tracked and untracked worktree is clean
- current HEAD matches the expected remediation HEAD unless explicitly approved otherwise
- `git diff --check` is clean

Read completely:

`docs/phases/15.8/CODEX_PHASE_15_FINAL_REMEDIATION_REREVIEW_CONTRACT.md`

Treat this prompt and the contract as binding.

## Scope

Do NOT repeat the full Phase 15 review.

Review only the five findings from the previous final checkpoint and verify that their remediation is correct and did not regress the surrounding contracts.

Previous findings:

1. `CV-15.7-CP-001` — P1 — late same-second ServiceNow records could be permanently skipped
2. `CV-15.8-CP-001` — P2 — reopened AI sources did not preserve the full live source contract
3. `CV-15.6-CP-001` — P2 — last-week/month filters did not implement rolling instant windows
4. `CV-15-TEST-001` — P3 — atomicity test did not exercise a real commit failure
5. `CV-15-TEST-002` — P3 — Knowledge Sources test raced asynchronous loading

Do not modify files, tests, migrations, or data.

Do not commit or push.

Do not start Phase 16.

## A. CV-15.7-CP-001 — late same-second records

Independently verify the new closed-second/inexact-boundary design.

Audit:
- `backend/app/services/sync/cursor.py`
- `backend/app/services/sync/servicenow_sync.py`
- `backend/app/core/config.py`
- relevant sync/watermark code
- new regression tests

Prove:

- the newest unsealed source second cannot be persisted as an exact `(timestamp, sys_id)` cursor
- inexact `(T, NULL)` replay is sufficient to rediscover a late lower `sys_id`
- a late higher `sys_id` is also found
- a later cycle can exactify the second once it is truly closed
- keyset pagination remains intact
- no offset paging was reintroduced
- no global cursor was introduced
- per-dataset isolation remains
- no-change runs remain non-writing
- restart between cycles remains safe
- GET-only remains intact

Run an independent two-cycle probe against the real production sync path:

Cycle 1:
- `(T, ffff...)` exists and is imported
- persisted boundary must remain safe if T is not sealed

Between cycles:
- `(T, aaaa...)` appears

Cycle 2:
- `aaaa...` must be imported

Also verify the production encoded query for the inexact boundary.

Do not accept a test that only exercises a pre-populated same-second corpus.

## B. CV-15.8-CP-001 — AI source replay parity

Audit:
- canonical live source serialization
- persistence mapping
- transcript/session replay mapping
- frontend `SourceCard`
- new replay tests

Prove:

For newly persisted assistant answers:

`reopened_source_payload == original_live_source_payload`

for every canonical user-visible/source-routing/provenance field.

At minimum verify:
- `source_kind`
- title
- metadata
- timestamp
- document/chunk identifiers
- score
- structured value
- contributing count
- filters/details
- source identity

Use one real persisted session with two different nonempty answers.

Verify:
- sources stay attached to their original assistant message
- no cross-message leakage
- no duplicate message/source rows on reopen
- historical sparse rows do not invent values
- frontend does not convert unknown historical contributing count to zero

Check whether storing the full payload in existing JSONB creates any conflict with existing metadata semantics.

## C. CV-15.6-CP-001 — rolling ranges

Audit the production resolver/provider.

Prove:

`last_week = now - 7 days -> now`

`last_month = now - 30 days -> now`

with:
- one stable captured `now`
- no tomorrow-midnight upper bound
- no day alignment for these two presets
- exact 168h / 720h instant durations
- correct behavior around DST
- no future rows enter because of the upper bound
- URL/query serialization remains stable
- dashboard API requests and ServiceNow links consume the same resolved range
- ordinary React re-render does not churn the range/query key by milliseconds

Use a fixed/injected time independent of the implementation's own expected constants.

## D. CV-15-TEST-001 — real atomicity test

Inspect and independently validate the new PostgreSQL-backed atomicity test.

Prove it actually exercises database transaction durability, not a later HTTP failure.

Required:

Pre-commit failure:
- mirror row is not durable
- cursor is not durable
- verification uses a fresh DB connection/session

Post-commit interruption before derivative refresh:
- mirror row is durable
- cursor is durable
- derivative work remains owed
- normal reconciliation can recover it

Assess whether the failure injection is realistic enough to catch a future split-transaction regression.

## E. CV-15-TEST-002 — async popup race

Inspect the Knowledge Sources test changes.

Verify:
- loading state is tested
- loaded state is awaited independently
- no arbitrary sleeps
- no synchronous assertion races after only dialog appearance
- delayed-response behavior is covered
- the test is deterministic across repeated runs

Run the test repeatedly.

## F. Regression guard

Only around the remediated areas, confirm:
- ServiceNow GET-only
- compound cursor/keyset pagination
- per-dataset cursor isolation
- `cmdb_ci_service` freshness path intact
- source-publication barrier intact
- no RAG compatibility/version change
- exact E5/raw-question contracts intact
- no user-facing `לא סווג`
- fallback `תחזוקה`
- accepted Changes visual parity unchanged
- no Phase 16
- no Phase 21
- no DEVELOPMENT reset
- no secret exposure

## Required test execution

Use repository venv and isolated PostgreSQL test database.

Run at minimum:

### Backend focused
- late same-second cursor regression tests
- sync cursor boundary tests
- sync commit atomicity tests
- incremental sync tests
- ServiceNow read-only tests
- AI source replay tests
- AI session/session API tests

### Frontend focused
- time-range preset/provider tests
- Changes page tests
- KnowledgeSources tests
- SourceCard tests

### Sanity
- `pytest -m "not integration"`
- full PostgreSQL-backed pytest suite
- Vitest
- typecheck
- lint
- build
- ruff check
- ruff format --check
- `git diff --check`

Do not claim anything not actually run.

## Findings

If a previous finding is still not fully closed, keep its original ID.

If a new regression is discovered, use:
- `CV-15-RR-001`
- `CV-15-RR-002`
etc.

For each issue give:
- severity
- exact file/function
- proof
- user/runtime impact
- smallest remediation direction

## Verdict

Final verdict must be exactly one of:

`PASS — PHASE 15 CLOSED, READY FOR PHASE 16`

or

`CORRECTIONS REQUIRED — DO NOT START PHASE 16`

PASS requires:
- all five previous findings CLOSED
- no new P0/P1/P2
- no regression of the listed surrounding contracts

## Required final report

# CLOUDVISION FINAL CODEX REMEDIATION RE-REVIEW

## 1. VERDICT
...

## 2. REPOSITORY
- HEAD
- origin/main
- branch
- worktree
- diff check

## 3. CV-15.7-CP-001
- status
- independent reproduction/proof
- sealed/inexact boundary assessment
- keyset/restart/dataset-isolation assessment

## 4. CV-15.8-CP-001
- status
- live vs reopened payload parity
- cross-message isolation
- historical sparse-row behavior

## 5. CV-15.6-CP-001
- status
- 7-day proof
- 30-day proof
- stable-now proof
- URL/API consistency

## 6. CV-15-TEST-001
- status
- pre-commit durability proof
- post-commit interruption proof

## 7. CV-15-TEST-002
- status
- async loading assessment
- repeated-run result

## 8. REGRESSION GUARDS
PASS/FAIL:
- ServiceNow GET-only
- compound cursor/keyset
- per-dataset isolation
- cmdb_ci_service freshness
- source-publication barrier
- RAG/E5 contracts
- no user-facing `לא סווג`
- fallback `תחזוקה`
- visual parity unchanged
- no Phase 16/21 leakage
- no DEVELOPMENT reset
- no secrets

## 9. FINDINGS
If none: `None`.

## 10. TESTS
Exact commands and exact results.

## 11. REQUIRED REMEDIATIONS
If none: `None`.

## 12. FINAL RECOMMENDATION
State explicitly whether Phase 16 may begin.

Do not edit, commit, or push anything during this review.
