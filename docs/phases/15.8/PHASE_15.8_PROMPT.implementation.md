# CLOUDVISION — PHASE 15.8 IMPLEMENTATION SPECIFICATION

## 1. Purpose
Phase 15.8 is the final integration closure for Phase 15.

It is not a feature-building phase.

Its job is to prove that the accepted backend, ServiceNow sync, RAG, AI, company knowledge, and redesigned frontend operate together from a clean repository and reproducible runtime.

## 2. Start-state hygiene
The latest committed circular-import fix is:
`693f70669c5073a7d1b1f6168982484a0481eafc`

The report for that fix disclosed two user-owned frontend modifications still present in the tracked worktree.

Before any 15.8 work:
```powershell
cd "C:\VSCode Projects\CloudVision"
git status --short
git diff -- frontend/src/features/changes/formatting.ts
git diff
```

Resolve user-owned changes separately.

If intentional:
- validate them
- commit them separately
- push
- confirm clean

If not intentional:
- restore them deliberately

Do not silently discard user changes.

The clean HEAD after this step is the Phase 15.8 baseline.

## 3. Import graph regression gate
Use fresh subprocesses.

At minimum:
```powershell
cd "C:\VSCode Projects\CloudVision\backend"

.\.venv\Scripts\python.exe -c "import app.main"
.\.venv\Scripts\python.exe -c "import app.services.servicenow.importer"
.\.venv\Scripts\python.exe -c "import app.services.search.freshness"
.\.venv\Scripts\python.exe -c "import app.services.company_knowledge.publication"
.\.venv\Scripts\python.exe -c "import app.services.source_publication"
.\.venv\Scripts\python.exe -c "import app.services.sync.locking"
.\.venv\Scripts\python.exe -c "import app.jobs.servicenow_sync_scheduler"
```

Also run the import-graph regression tests.

Do not rely on one long-lived pytest process where `sys.modules` can hide order-dependent import cycles.

## 4. FastAPI startup
Start the backend:
```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Verify:
- process starts
- readiness/liveness endpoints respond
- no import error
- no migration mismatch error
- no secret is printed

Then shut it down cleanly.

If port 8000 is occupied by an existing CloudVision backend, inspect rather than killing unrelated processes.

## 5. Scheduler startup
Start:
```powershell
.\.venv\Scripts\python.exe -m app.jobs.servicenow_sync_scheduler
```

Verify startup and at least one safe initialization/sync cycle if configuration allows.

Then terminate cleanly.

Confirm no scheduler Python process remains.

Do not validate by leaving it running indefinitely.

## 6. Migration state
Check:
```powershell
alembic current
alembic heads
```

Use the venv executable/module form appropriate to the repository.

Expected current schema includes the Phase 15.7 compound-watermark migration.

Verify:
- one intended head
- DEVELOPMENT at head
- no destructive reset
- no schema drift

Run migration tests.

Regenerate the data dictionary and require no unintended diff.

## 7. DEVELOPMENT database audit
Use read-only queries to record:
- mirror row counts by ServiceNow table
- sync-state rows
- cursor timestamp/sys_id fields
- active RAG generation
- active documents/chunks
- company knowledge revision state
- outstanding knowledge work

Do not reset data.

Do not treat old historical counts as a required target if live GET-only sync legitimately changed the dataset.

## 8. ServiceNow dataset registry
Inspect the actual registry and assert accepted datasets remain present:
- change_request
- problem
- incident
- sc_req_item
- cmdb_ci_service

Do not duplicate dataset definitions.

## 9. GET-only proof
Run repository read-only transport tests.

For a real sync cycle, inspect recorded request methods.

Required:
`methods == {"GET"}`

No POST/PUT/PATCH/DELETE.

## 10. Cursor audit
For every dataset verify:
- source name/table
- persisted timestamp
- exact `watermark_sys_id` or documented inexact NULL boundary
- comparator semantics
- no cursor regression
- no cross-dataset advancement

Run focused tests for:
- same timestamp
- deleted cursor record
- rollback
- restart
- replay
- per-dataset isolation
- short final page
- empty run

## 11. Safe live incremental cycle
If DEVELOPMENT ServiceNow credentials are configured and valid, run one normal incremental cycle.

Capture:
- tables attempted
- rows fetched
- rows changed
- success/failure per table
- old/new cursor
- request methods

Do not perform historical reset/import.
Do not mutate ServiceNow.

## 12. Sync-status truthfulness
Check persisted sync-runs and `/api/knowledge/sources`.

The latest successful ServiceNow status must describe a successful run, not the most recent failed attempt.

Failure details must not leak credentials.

## 13. `cmdb_ci_service` chain
Re-run real-sync-path tests proving:
`source row -> mirror update -> company revision closure -> same transaction cursor commit -> post-commit profile refresh -> reconciliation`

Include:
- outgoing dependency neighbour
- reverse dependency neighbour
- missed-hook/restart recovery
- repeated reconciliation to zero

## 14. Company publication consistency
Re-run:
- stale-worker ordering tests
- equal-revision/different-content rejection
- shared publication barrier tests
- cutover race
- rollback/delete recovery
- targeted/full materialization equivalence
- dependency lookup batching

Do not relax accepted invariants.

## 15. RAG corpus audit
Read actual state.

Record:
- active generation
- document count
- chunk count
- dimensions
- model
- compatibility version
- retrieval semantics version
- source population

Run reconciliation.

Require:
- no unexpected outstanding company knowledge
- no materialization/hash disagreement

Do not rebuild to force historical counts.

## 16. AI dependency readiness
If Ollama/embedding services are configured:
- check assistant endpoint/model slot
- classifier endpoint/model slot
- embedding endpoint/model slot
- readiness endpoint redaction

Do not print API keys.
Do not weaken local-only policy.

## 17. AI smoke
Use real DEVELOPMENT data.

Run a small representative matrix:
- a Change question
- a customer-ticket/incident question
- a problem question
- a company-service knowledge question
- a question whose answer should cite WhatsApp when evidence exists

Verify:
- response succeeds
- persisted conversation/message
- message source rows
- source kind labels
- no raw internal metadata leak

Do not grade factual answer quality from invented expected text. Verify source grounding and runtime behavior.

## 18. Precedence smoke
Where a controlled isolated test fixture is needed, verify company knowledge outranks conflicting general knowledge under the accepted precedence contract.

Use test DB/fixtures, not destructive DEVELOPMENT edits.

## 19. Knowledge Management API
Run contract/API tests for:
- customer CRUD
- system CRUD
- system-service usage
- directional dependency CRUD
- service knowledge update
- service catalog read-only
- general knowledge read-only
- no create-service route

Verify publication/reconciliation follows writes.

## 20. Changes page integration
Run accepted visual-contract tests.

Rendered check where browser support exists.

Verify:
- title `פעילויות`
- filters
- lifecycle
- Top Overrun
- Top Delay
- activity type chart
- ServiceNow links
- no `(חדשות)`
- no raw timezone key
- no `לא סווג`
- canonical fallback `תחזוקה`
- no hard-coded screenshot values

Do not redesign it.

## 21. AI page integration
Verify:
- title exactly `AI`
- no `בית / AI`
- sidebar/history
- source badges
- source popup
- rename/delete/new chat/reopen
- no duplicate sessions

## 22. Teams / Knowledge Management frontend
Verify:
- route works
- current accepted navigation wording
- tabs work
- keyboard behavior
- ServiceNow facts read-only
- no create-service button
- no Phase 21 CRUD controls

## 23. Cross-page shared styles
Render/check at accepted desktop widths if browser support exists.

Verify no regression on:
- AI
- פעילויות
- טיקטים
- Requests
- Teams

Check horizontal overflow and popup positioning.

## 24. Knowledge-source popup
Verify exact title:
`מקורות הידע של CloudVision`

Rows:
- Whatsapp
- ServiceNow
- Grafana DCI Dashboard

Grafana must remain truthful.

No fake connected state.

## 25. Security
Search repository/runtime logs for accidental:
- passwords
- Basic Auth headers
- API keys
- tokens

Do not echo secrets while searching.

Readiness/status responses must redact credentials.

ServiceNow record/list URLs must not embed credentials.

## 26. Full backend validation
Use project venv.

First:
```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
```

Then run the complete PostgreSQL-backed suite with both:
- `DATABASE_URL`
- `TEST_DATABASE_URL`

pointing at the isolated test database.

Also:
```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

Do not use DEVELOPMENT as the test database.

## 27. Frontend validation
Run from:
`C:\VSCode Projects\CloudVision\frontend`

Using actual package scripts:
- Vitest
- TypeScript
- ESLint
- production build

Also run existing Changes/visual-contract focused suites.

## 28. Repository validation
Run:
```powershell
cd "C:\VSCode Projects\CloudVision"
git diff --check
git status --short
```

If documentation/data dictionary generation is part of repository checks, run it.

No unintended generated files.

## 29. Defect handling
For any new defect:
- reproduce from accepted baseline
- describe root cause
- fix smallest seam
- add regression test
- rerun focused tests
- rerun full required gate affected by the fix

Do not silently expand scope.

## 30. No-feature rule
Do not start:
- Phase 16
- Phase 21
- Grafana ingestion
- ServiceNow writes
- new dashboards
- new AI features

## 31. Acceptance bar
Phase 15.8 passes only when:
- repository starts clean
- imports/startup are order-safe
- migrations are at head
- ServiceNow sync is GET-only and cursor-safe
- scheduler starts
- company freshness/reconciliation is healthy
- RAG state is compatible
- AI runtime/source persistence works when dependencies are available
- Knowledge Management contracts hold
- final frontend integration is healthy
- complete backend and frontend validation are green
- no secrets are exposed
- repository is clean and pushed

## 32. Final report
Use the exact format required by the Phase 15.8 prompt.

End exactly:
`CLOUDVISION PHASE 15.8 COMPLETE — PHASE 15 INTEGRATION CLOSED`
