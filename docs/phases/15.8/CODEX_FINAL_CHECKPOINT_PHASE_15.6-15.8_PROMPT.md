# CLOUDVISION — FINAL CODEX CHECKPOINT FOR PHASE 15.6–15.8

## Mode
**INDEPENDENT READ-ONLY FINAL ACCEPTANCE REVIEW**

This is the final Codex checkpoint before Phase 16.

Do NOT:
- modify files
- fix code
- create migrations
- commit
- push
- reset DEVELOPMENT
- mutate ServiceNow
- start Phase 16
- start Phase 21

Repository:
`C:\VSCode Projects\CloudVision`

Expected accepted baseline HEAD:

`11524fbf94c184e28bb7a92de7b56d8a393376ae`

Before reviewing, verify:
- repository root is correct
- branch is `main`
- `HEAD == origin/main`
- tracked worktree is clean
- current HEAD matches the expected baseline unless the user explicitly approved a newer commit
- `git diff --check` is clean

Read completely:

`docs/phases/15.8/CODEX_FINAL_CHECKPOINT_PHASE_15.6-15.8_CONTRACT.md`

Treat this file and the contract as binding.

## Purpose
Independently review the work added from Phase 15.6 through Phase 15.8 and determine whether Phase 15 is truly closed and safe to hand off to Phase 16.

The earlier Codex reviews already deeply covered Phase 15.1–15.5.

Do not re-review all of 15.1–15.5 from scratch.

Instead:
1. verify that 15.6–15.8 did not regress accepted 15.1–15.5 contracts
2. deeply review new work introduced in 15.7 and 15.8
3. review final Changes visual-parity work at contract level
4. independently verify the circular-import fix
5. independently verify the AI session-source replay fix
6. look specifically for tests that can pass vacuously or through fixtures differing from production
7. return a final PASS/FAIL gate for Phase 16

Do not trust Claude reports as evidence. Use repository code, migrations, tests, runtime configuration, and database behavior.

# A. PHASE 15.6 — FRONTEND CONTRACT REGRESSION CHECK

This is not a pixel-perfect CSS review.

Verify:
- navigation labels are correct
- AI page title exactly `AI`
- no `בית / AI`
- Knowledge Management remains under Cloud Teams
- ServiceNow service facts remain read-only
- no create-service affordance/path
- source popup remains truthful
- no fake Grafana connectivity
- no frontend source-of-truth drift
- no Phase 21 controls
- no backend semantics changed merely for styling

For Changes / פעילויות verify:
- real data drives lifecycle, charts, and tables
- ServiceNow links use safe record URLs
- no fake screenshot values
- no `(חדשות)`
- no raw `Asia/Jerusalem`
- no user-facing `לא סווג`
- fallback remains `תחזוקה`
- valid categories remain unchanged
- time-window semantics match accepted implementation
- lifecycle counts/filters use the same filter state as the rest of the page
- Top Delay/Top Overrun formatting does not alter calculations

Do not fail on cosmetic differences unless they encode a product-contract bug.

# B. PHASE 15.7 — SERVICENOW WATERMARK / CURSOR DEEP REVIEW

This is the highest-priority review area.

Independently verify compound cursor:
`(sys_updated_on, sys_id)`

## Cursor correctness
Verify:
- `sys_updated_on` primary sort key
- `sys_id` stable tie-breaker
- total deterministic comparison
- no local-time conversion affects ordering
- wall-clock timestamps are not treated as processed source positions

## Query correctness
Verify:
- keyset pagination replaced offset pagination
- boundary is semantically equivalent to:
  - `sys_updated_on > T`
  - OR `sys_updated_on = T AND sys_id > S`
- exact/inexact cursor behavior is correct
- ordering explicit
- no `sysparm_offset` remains in incremental walk
- no query composition broadens/skips data
- request encoding cannot corrupt boundaries

## Same-timestamp safety
Reproduce multiple rows with identical `sys_updated_on`.

Prove:
- no row skipped
- no logical duplicate
- boundary replay idempotent
- restart after partial progress resumes correctly

## Migration 0023
Inspect `0023_watermark_sys_id`.

Verify:
- additive schema change
- conservative NULL backfill safe
- migration cannot skip same-timestamp rows
- downgrade behavior truthful
- DEVELOPMENT not reset
- no competing sync-state table

## Transaction atomicity
Verify mirror writes and cursor advancement commit together.

Crash:
- before commit -> neither durable
- after commit -> both durable
- derivative indexing may lag but remains recoverable

## Per-dataset isolation
Verify separate cursors for:
- change_request
- problem
- incident
- sc_req_item
- cmdb_ci_service

## Live-table mutation safety
Specifically reason/test the old offset-paging failure:
source rows may move while the walk runs; keyset pagination must not skip rows because another row updated mid-run.

## No-change behavior
Verify:
- no logical source rows processed if nothing changed
- no mirror rewrites
- no revision churn
- no embedding churn
- cursor does not drift

## GET-only
ServiceNow transport remains GET-only.

## Scheduler integration
Scheduler must use the shared sync service/cursor path.

# C. CIRCULAR-IMPORT REGRESSION FIX

Review:
- `servicenow/conversion.py`
- `servicenow/importer.py`
- `sync/cursor.py`
- `sync/__init__.py`
- `tests/test_import_graph.py`

Verify:
- timestamp conversion moved to a dependency-safe module
- cursor no longer imports a module that closes the cycle
- lighter/empty `sync/__init__.py` does not break supported public imports
- no hidden runtime code still depends on old eager re-exports
- import-order safety tested in fresh subprocesses
- scheduler and FastAPI imports succeed from clean processes
- test would catch the old cycle rather than passing because modules are already in `sys.modules`

Run fresh-process imports for:
- `app.main`
- `app.services.servicenow.importer`
- `app.services.search.freshness`
- `app.services.company_knowledge.publication`
- `app.services.source_publication`
- `app.services.sync.locking`
- `app.jobs.servicenow_sync_scheduler`

# D. PHASE 15.8 — INTEGRATION CLOSURE DEEP REVIEW

Verify:
- FastAPI starts
- scheduler imports/starts
- startup is order-safe
- no secret logged
- one Alembic head
- DEVELOPMENT at head
- data dictionary aligned
- no reset/schema drift
- actual RAG generation/doc/chunk/model/dimension/compatibility/source state
- no unexpected outstanding company knowledge
- no materialization hash disagreement

For `cmdb_ci_service` verify:
- authoritative mirror
- not direct generic ServiceNow RAG doc
- sync transaction marks company revisions
- dependency-connected profiles included
- cursor advancement in same authoritative commit
- post-commit refresh derivative
- missed-hook/restart recovery works

Re-verify company publication:
- stale-worker rejection
- equal revision + different content rejection
- equal revision + same content idempotent
- newer revision eligible
- one shared publication barrier
- cutover-race protection
- targeted/full materialization equivalence
- batched dependency endpoint resolution

# E. AI SESSION / SOURCE REPLAY FIX

Phase 15.8 fixed reopened history losing `source_kind`.

Independently verify:
- live `/api/ai/chat` source includes source kind
- `ai_message_sources` persists it
- transcript/reopen returns it
- exact per-message source identity preserved
- sources from answers do not bleed together
- reopen does not duplicate messages/sources
- frontend source badges use replayed source kind rather than guessed fallback

Test:
- two answers in one session with different evidence
- reopen
- exact sources stay on correct assistant message
- `source_kind` preserved
- no cross-message source sharing

Also look for any other persisted source field returned live but omitted on replay.

# F. AI / RAG REGRESSION CHECK

Re-verify only regressions relevant to later changes:
- raw question preserved
- exact E5 query wrapper unchanged
- document embeddings unprefixed
- fail-closed compatibility unchanged
- problem = `תקלות`
- incident = `טיקטים`
- Change fallback = `תחזוקה`
- no user-facing `לא סווג`
- company knowledge precedes general knowledge
- exact per-message sources
- no direct `cmdb_ci_service` RAG doc

# G. TEST QUALITY / VACUOUS PASS AUDIT

Explicitly review newly added/modified tests from 15.6–15.8 for:
- assertions against constants instead of user-visible literals where this can hide incorrect/blank values
- fixtures creating impossible production states
- import tests running after modules already loaded
- mocked query builders differing from production
- assertions only checking no exception while ignoring durable state
- tests asserting implementation output rather than contract
- empty arrays/zero rows making assertions trivially true

If production behavior is correct but a test is weak, report P2/P3 based on risk.

Do not modify tests during this review.

# H. SECURITY / BOUNDARIES

Verify:
- no ServiceNow write methods
- no credentials committed
- no Basic Auth headers in logs
- no secrets in readiness/status responses
- no credential-bearing ServiceNow links
- `.env` untracked
- no Grafana ingestion
- no DEVELOPMENT reset
- no RAG rebuild solely for cursor/UI work
- no Phase 16 implementation
- no Phase 21 implementation

# I. REQUIRED TEST EXECUTION

Use repository venv and isolated test database.

Backend focused:
- import graph
- sync cursor
- incremental sync
- read-only ServiceNow transport
- service-profile freshness
- company-knowledge freshness/indexing
- dependency freshness
- concurrency/publication barrier
- AI session continuation/replay
- exact message sources
- Change effective category contracts

Backend full:
- `pytest -m "not integration"`
- full PostgreSQL-backed suite with both `DATABASE_URL` and `TEST_DATABASE_URL` pointing to isolated test DB

Frontend:
- Vitest
- TypeScript
- ESLint
- production build

Repository:
- `git diff --check`
- migration head/current
- data dictionary generation if part of repository validation

Do not claim tests not run.

# J. FINDINGS FORMAT

For every issue:
- ID
- severity P0/P1/P2/P3
- phase introduced/affected
- exact file/function
- concrete failure mode
- reproduction/proof
- why tests did/did not catch it
- smallest correct remediation direction

Suggested IDs:
- `CV-15.7-CP-001`
- `CV-15.8-CP-001`
- `CV-15-TEST-001`

Do not create findings for cosmetic preference.

# K. VERDICT

Final verdict must be exactly one:

`PASS — PHASE 15 CLOSED, READY FOR PHASE 16`

or

`CORRECTIONS REQUIRED — DO NOT START PHASE 16`

PASS requires:
- no open P0
- no open P1
- no open P2
- cursor correctness proven
- circular-import regression closed
- source replay fix correct
- accepted 15.1–15.5 contracts preserved
- ServiceNow GET-only
- repository/test state healthy

P3 documentation/test-quality notes may remain if they do not create product/runtime risk, but must be listed.

# REQUIRED FINAL REPORT

# CLOUDVISION FINAL CODEX CHECKPOINT — PHASE 15.6–15.8

## 1. VERDICT
...

## 2. REPOSITORY
- HEAD
- origin/main
- branch
- worktree
- diff check

## 3. PHASE 15.6 CONTRACT REGRESSION CHECK
- visual/product contracts
- Changes page
- no user-facing `לא סווג`
- fallback `תחזוקה`

## 4. PHASE 15.7 WATERMARK REVIEW
- cursor model
- query boundary
- keyset pagination
- same-timestamp proof
- migration 0023
- transaction atomicity
- restart/replay
- dataset isolation
- GET-only
- scheduler path

## 5. CIRCULAR-IMPORT FIX
- root-cause assessment
- import graph
- fresh-process imports
- package-init/public-import compatibility

## 6. PHASE 15.8 INTEGRATION REVIEW
- startup
- migrations
- ServiceNow
- cmdb_ci_service chain
- company publication
- RAG state

## 7. AI SOURCE REPLAY
- persistence
- transcript/reopen
- exact per-message sources
- source_kind
- cross-message isolation

## 8. REGRESSION CONTRACTS
- E5/raw query
- RAG compatibility
- source precedence
- Change effective category
- source taxonomy

## 9. TEST QUALITY / VACUOUS PASS AUDIT
List weak/misleading tests, or `None`.

## 10. SECURITY / BOUNDARIES
PASS/FAIL:
- ServiceNow GET-only
- no secrets
- no Grafana ingestion
- no DEVELOPMENT reset
- no Phase 16 leakage
- no Phase 21 leakage

## 11. FINDINGS
If none: `None`.

## 12. TESTS
Exact commands and exact results.

## 13. REQUIRED REMEDIATIONS
If none: `None`.

## 14. FINAL RECOMMENDATION
State explicitly whether Phase 16 may begin.

Do not modify, commit, or push anything during this review.
