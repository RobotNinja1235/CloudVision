# CLOUDVISION — PHASE 15.7 PROMPT

## Phase
**15.7 — ServiceNow Incremental Watermark Optimization**

## Repository
`C:\VSCode Projects\CloudVision`

## Accepted baseline
Phase 15.6 is complete.

Expected baseline commit:

`5056abba5c25842f2e86ca84a1ef7f06ba3868fe`

Before modifying anything, confirm:

- repository is `C:/VSCode Projects/CloudVision`
- branch is `main`
- `HEAD == origin/main`
- tracked worktree is clean
- current HEAD matches the accepted baseline unless a newer explicitly approved commit exists

Read completely:

`docs/phases/15.7/PHASE_15.7_PROMPT.implementation.md`

---

## Objective

Optimize ServiceNow incremental synchronization around a correct, persisted **`sys_updated_on` watermark**.

This phase is backend/data-synchronization work.

The goals are:

- avoid unnecessary historical re-fetching
- resume safely after restart
- preserve correctness when multiple records share the same `sys_updated_on`
- handle ServiceNow timestamp formatting/timezone consistently
- keep each dataset independently resumable
- preserve GET-only ServiceNow transport
- preserve the accepted source-publication / RAG freshness model

Do not redesign frontend UI in this phase.

---

## Binding source tables

Audit the actual existing ServiceNow dataset registry.

The accepted mirrored datasets include:

- `change_request`
- `problem`
- `incident`
- `sc_req_item`
- `cmdb_ci_service`

Use the existing dataset architecture.

Do not build a separate sync client for any one table.

---

## Core watermark contract

A watermark is a persisted cursor describing the greatest **fully committed** source position already processed for one dataset.

The watermark must be based on ServiceNow `sys_updated_on`.

Do not advance a watermark:

- before the database transaction commits
- because a page was fetched but failed to persist
- because downstream RAG/index refresh succeeded/failed
- because the process merely observed a newer timestamp

The mirror DB commit is authoritative.

Search/index work remains derivative.

---

## Tie handling

`sys_updated_on` is not unique.

Multiple records may have the exact same timestamp.

Therefore a timestamp-only cursor is unsafe.

Use a stable compound ordering/cursor, conceptually:

`(sys_updated_on, sys_id)`

or an equally strong repository-compatible mechanism.

Required property:

- no record is skipped when several records share the same `sys_updated_on`
- rerunning the final boundary page is idempotent
- no duplicate mirror rows are created
- restart from the persisted cursor is deterministic

Do not use wall-clock "now" as a tie breaker.

---

## ServiceNow query semantics

Use ServiceNow query/order semantics correctly.

The incremental query must be deterministic and must preserve the compound cursor ordering.

Conceptually, the next page must represent records after the persisted cursor.

Do not assume simple:

`sys_updated_on > last_timestamp`

is sufficient.

If ServiceNow encoded-query syntax requires a boundary such as:

- `sys_updated_on > T`
- OR `sys_updated_on = T AND sys_id > S`

implement it safely and test exact query generation.

Do not guess API behavior: inspect the existing client/query builder and current ServiceNow discovery/sync tests.

---

## Timezone / timestamp normalization

Audit every place that:

- parses ServiceNow timestamps
- serializes timestamps back into ServiceNow queries
- stores watermark values
- compares source timestamps
- displays/logs sync timestamps

Use one canonical internal representation.

Requirements:

- preserve the actual ServiceNow timestamp meaning
- avoid naive/local-time reinterpretation
- avoid DST-dependent behavior
- do not surface raw `Asia/Jerusalem` in user-facing UI
- do not convert source order using machine-local timezone assumptions

Prefer UTC-aware internal timestamps if consistent with existing DB schema.

If ServiceNow's wire format is timezone-naive but semantically instance/system UTC according to the existing architecture, document and enforce that exact contract.

Do not silently change user-facing business-date semantics from Phase 15.6.

---

## Baseline / first-run behavior

Incremental sync must fail closed if a required baseline does not exist, unless the existing explicit historical-import workflow is invoked.

Preserve the accepted behavior where historical import establishes the baseline before incremental sync.

Do not make incremental sync silently perform a full historical import.

Do not reset DEVELOPMENT.

---

## Per-dataset state

Watermarks must remain dataset-scoped.

A successful `incident` page must never advance `problem`, `change_request`, `sc_req_item`, or `cmdb_ci_service`.

If the current schema already stores dataset-specific sync state, reuse it.

Avoid introducing duplicate cursor tables.

---

## Pagination and crash safety

Required sequence per page/batch:

1. read persisted cursor
2. fetch deterministic next page from ServiceNow
3. transform/validate
4. join existing source-publication coordination
5. persist mirror changes and any required derived revision marks in one authoritative transaction
6. persist the new cursor in that same commit boundary
7. commit
8. perform derivative post-commit indexing/refresh work

A crash:

- before commit → old cursor remains
- after commit but before indexing → new cursor remains and indexing is still recoverable from persisted source state

Do not hold the source-publication barrier during network fetch or embedding/index work.

---

## `cmdb_ci_service` integration

Preserve the Phase 15.5 accepted freshness model.

When a service row changes:

- mirror write
- company-document revision closure
- watermark advancement

must be transactionally consistent.

Post-commit company-profile refresh remains derivative.

Do not reintroduce the previously fixed gap where `cmdb_ci_service` changes fail to become searchable.

---

## Change classification integration

Preserve existing ChangeForge behavior.

If changed `change_request` rows require classification refresh under the existing architecture:

- do not regress its cadence/ordering
- do not make watermark advancement depend on classifier availability
- classification/search work remains recoverable and derivative according to current contracts

Do not alter category definitions.

---

## Source publication barrier

Preserve the accepted shared source-publication coordination domain.

The watermark transaction belongs to the same authoritative source write.

Do not introduce a second lock/barrier.

Do not widen lock scope around HTTP fetch.

---

## Sync run status

Audit `sync_runs` and `/api/knowledge/sources`.

The status endpoint must remain truthful.

A failed incremental run must not make a failed attempt look like the newest successful synchronization.

Preserve:

- latest successful ServiceNow sync semantics
- safe error reporting
- no credentials
- no auth headers
- no secrets

---

## Backfill / migration

If the current watermark schema is timestamp-only and needs a `sys_id` tie-breaker:

- add the smallest additive Alembic migration
- preserve existing dataset state
- backfill safely
- do not reset DEVELOPMENT
- do not discard existing successful cursor history

If a clean compound cursor can be represented in existing persisted metadata without schema change, prefer reuse.

Explain the choice in the report.

---

## Compatibility / RAG

This phase should not change:

- retrieval query semantics
- embedding model
- search document format
- source taxonomy
- generation compatibility

No RAG rebuild should be needed.

If a code path changes because more precise sync catches previously skipped records, use normal incremental refresh/reconciliation.

Do not create a new generation merely because the sync cursor changed.

---

## Performance

The optimization should reduce redundant ServiceNow reads while remaining correct.

Measure/report at least:

- number of rows fetched for an empty/no-change incremental run
- behavior when one record changes
- behavior when multiple records share one timestamp
- page-count behavior at a cursor boundary

Do not optimize by increasing skip risk.

---

## Required failure cases

Test at minimum:

- no baseline watermark
- exactly one changed record
- multiple records with identical `sys_updated_on`
- cursor record deleted from ServiceNow after previous sync
- page fetch failure
- DB commit failure
- process crash before commit
- process crash after commit before derivative refresh
- restarted sync
- empty page/no changes
- final page smaller than page size
- same boundary replayed twice
- dataset A succeeds while dataset B fails
- `cmdb_ci_service` update still refreshes derived company profiles

---

## ServiceNow boundary

ServiceNow remains strictly GET-only.

No POST/PUT/PATCH/DELETE.

No new mutation endpoint.

No credential exposure.

---

## Phase boundaries

Do NOT start:

- Phase 15.8 integration closure
- Phase 16
- Phase 21

Do not:

- redesign frontend
- implement Grafana ingestion
- retrain models
- rebuild RAG
- reset DEVELOPMENT
- create fake production data

---

## Preserve accepted contracts

Preserve all accepted Phase 15.1–15.6 behavior, especially:

- E5 query semantics
- raw question preservation
- fail-closed RAG compatibility
- ServiceNow GET-only
- `cmdb_ci_service` authority
- WhatsApp/offline knowledge
- company/general precedence
- company revision ordering
- source-publication barrier
- dependency freshness
- targeted/full materialization equivalence
- Phase 15.6 visual design

---

## Required tests

Add focused DB-backed tests for the compound watermark/cursor.

Then run:

### Backend

```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
```

Run the full PostgreSQL-backed suite with the repository's correct isolated test DB configuration using both:

- `DATABASE_URL`
- `TEST_DATABASE_URL`

Also run:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

If migration/schema changed:

- migration suite
- downgrade/upgrade checks
- regenerate data dictionary

Repository:

```powershell
git diff --check
```

Frontend should remain untouched unless a minimal truthful status-field adaptation is unavoidable. If touched, run the full frontend validation.

Do not claim tests that did not run.

---

## Commit / push

After validation:

1. inspect final diff
2. verify watermark correctness
3. verify tie handling
4. verify crash/restart safety
5. verify ServiceNow GET-only
6. verify no later-phase leakage
7. commit
8. push
9. confirm `HEAD == origin/main`
10. confirm worktree clean

Suggested commit:

`feat: harden servicenow incremental watermarks`

---

## Required final report

Return exactly:

# CLOUDVISION PHASE 15.7 REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- branch
- worktree

## Existing sync audit
- prior cursor model
- prior timestamp parsing/serialization
- prior pagination/query behavior
- issues found

## Watermark design
- persisted fields
- dataset scope
- compound ordering
- tie handling
- baseline behavior

## Query semantics
- exact incremental boundary logic
- ordering
- pagination
- empty/no-change behavior

## Timestamp/timezone handling
- ServiceNow wire contract
- internal representation
- serialization back to ServiceNow
- DST/local-time safety

## Transaction / crash safety
- fetch
- source-publication barrier
- mirror commit
- watermark commit
- post-commit refresh
- restart behavior

## cmdb_ci_service
- mirror update
- company revision closure
- profile refresh
- watermark consistency

## Migration
- files
- schema changes
- backfill
- DEVELOPMENT state

## Performance
- no-change run
- one-change run
- same-timestamp batch
- page-boundary behavior

## Boundaries
PASS/FAIL:
- ServiceNow GET-only
- cmdb_ci_service authoritative
- no RAG compatibility change
- no RAG rebuild
- no frontend redesign
- no Grafana ingestion
- no DEVELOPMENT reset
- no Phase 15.8+
- no Phase 16
- no Phase 21
- Phase 15.1–15.6 preserved
- no secrets exposed

## Tests
Exact commands and exact results.

## Final status

End exactly:

`CLOUDVISION PHASE 15.7 COMPLETE — SERVICENOW WATERMARKS HARDENED`
