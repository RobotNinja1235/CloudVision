# CLOUDVISION — PHASE 15.8 PROMPT

## Phase
**15.8 — Integration Closure & Release Gate**

## Repository
`C:\VSCode Projects\CloudVision`

## Start gate — mandatory
Do **not** begin Phase 15.8 while the tracked worktree is dirty.

The latest committed circular-import fix baseline is:
`693f70669c5073a7d1b1f6168982484a0481eafc`

The previous report disclosed two user-owned frontend modifications still present in the worktree.

Before Phase 15.8:
1. inspect those modifications
2. either commit them intentionally in a separate pre-15.8 commit, or restore them
3. verify the tracked worktree is clean
4. verify `HEAD == origin/main`
5. record the resulting clean HEAD as the **actual Phase 15.8 baseline**

Do not absorb unrelated user edits into the Phase 15.8 implementation commit.

Read completely:
`docs/phases/15.8/PHASE_15.8_PROMPT.implementation.md`

## Objective
Close the entire Phase 15 integration bundle by proving that the accepted subsystems work together end-to-end.

This is primarily an **integration, verification, hardening, and closure phase**.

Do not introduce new product features.

Do not redesign architecture unless an actual integration defect is reproduced.

The goal is to leave CloudVision in a clean, reproducible, demo-ready state before Phase 16.

## Binding accepted scope
Preserve all accepted behavior from Phases 15.1–15.7 plus the pre-15.8 Changes visual-parity work and circular-import fix.

At minimum this includes:

### AI / RAG
- raw user question preservation
- exact E5 query semantics
- unprefixed document embeddings
- fail-closed generation compatibility
- persisted AI sessions/history
- exact per-message sources
- source taxonomy
- company-over-general precedence
- no user-facing `לא סווג`
- effective Change fallback `תחזוקה`

### ServiceNow
- GET-only transport
- `cmdb_ci_service` authoritative
- no create-service path
- dataset-scoped incremental sync
- compound cursor `(sys_updated_on, sys_id)`
- keyset pagination
- transactionally committed cursor + mirror writes
- restart/crash safety
- truthful sync status

### Company knowledge
- customer/system/service relationships
- service knowledge
- directional dependencies
- persisted company revisions
- stale-worker rejection
- shared source-publication barrier
- dependency-aware revision propagation
- targeted/full materialization equivalence
- restart/reconciliation safety

### Frontend
- Phase 15.6 visual system
- final Changes / פעילויות visual-parity page
- correct RTL
- no raw `Asia/Jerusalem`
- no `(חדשות)`
- no user-facing `לא סווג`
- Knowledge Management under Cloud Teams
- AI title exactly `AI`
- truthful knowledge-source status

## Phase 15.8 is not a feature phase
Do not:
- build Phase 16 functionality
- build Phase 21 team/org management
- add ServiceNow writes
- add Grafana ingestion
- retrain models
- rebuild RAG without a demonstrated compatibility requirement
- reset DEVELOPMENT
- fabricate demo data
- add placeholder backend APIs
- redesign the Changes page again
- create a new sync architecture
- change source-of-truth ownership

## Required integration gates

### 1. Repository gate
Verify:
- correct repository
- `main`
- `HEAD == origin/main`
- clean tracked worktree
- no unintended generated files
- no secrets
- `git diff --check`

### 2. Import/startup gate
Prove from a clean Python process that these imports succeed independently:
- `app.main`
- `app.services.servicenow.importer`
- `app.services.search.freshness`
- `app.services.company_knowledge.publication`
- `app.services.source_publication`
- `app.services.sync.locking`
- `app.jobs.servicenow_sync_scheduler`

This specifically guards the circular-import regression that escaped the full suite before.

Start the FastAPI app safely and prove readiness.

Start the ServiceNow scheduler safely, prove initialization, then terminate it cleanly.

Do not leave background processes running after validation.

### 3. Database/migration gate
Verify:
- Alembic at head
- expected latest migration includes the Phase 15.7 watermark change
- DEVELOPMENT schema matches migration head
- no reset performed
- no pending migration drift
- data dictionary is current
- core mirror counts are plausible/non-destructive

### 4. ServiceNow sync gate
Using GET-only transport:
- inspect all configured datasets
- verify each dataset has valid persisted sync state
- run one safe incremental synchronization cycle against the configured DEVELOPMENT instance if credentials are available
- prove only GET requests are issued
- prove successful datasets advance only their own cursors
- prove no-change datasets do not generate source rewrites
- verify latest successful sync reporting remains truthful
- verify scheduler uses the same shared sync service

Do not mutate ServiceNow.

### 5. Cursor/watermark gate
Verify current persisted state for each dataset:
- timestamp
- tie-breaker sys_id or conservative inexact boundary
- monotonic progression
- no global cursor sharing

Re-run the same-timestamp, restart, rollback, dataset-isolation, and boundary-replay tests.

### 6. `cmdb_ci_service` integration gate
Prove the accepted chain remains intact:
`ServiceNow mirror update`
→ `company revision closure`
→ `cursor commit`
→ `post-commit company profile refresh`
→ `search reconciliation`

No direct generic `cmdb_ci_service` RAG document.

### 7. RAG corpus gate
Verify current database truth rather than hard-coding historical counts:
- active generation
- active documents
- active chunks
- vector dimensions
- embedding model
- document compatibility version
- retrieval semantics version
- source population by source kind/table
- no outstanding company knowledge work after reconciliation
- no materialization hash disagreement

Do not rebuild merely to make counts match an old report.

### 8. AI runtime gate
If the configured local AI/embedding services are available:
- verify `/api/ai/readiness`
- run representative AI smoke questions against real DEVELOPMENT data
- verify the assistant returns normally
- verify persisted conversation/message rows
- verify exact per-message sources
- verify source kinds render correctly
- verify company knowledge wins over conflicting general knowledge where the accepted precedence contract applies

If a local model dependency is unavailable, do not fake success. Report the exact unavailable dependency.

### 9. Knowledge Management gate
Verify through real API/database behavior:
- customer CRUD
- system CRUD
- usage links
- directional dependencies
- structured service knowledge
- ServiceNow service facts read-only
- no create-service route
- general knowledge remains read-only
- company revision/refresh/reconciliation after writes
- delete/rollback recovery

Use isolated test DB for destructive test cases.

Do not mutate real DEVELOPMENT data unnecessarily.

### 10. Changes / פעילויות gate
Verify the final accepted page still has:
- screenshot-parity architecture
- correct filter behavior
- connected lifecycle strip
- real lifecycle counts
- Top Overrun
- Top Delay
- ServiceNow record links
- real API values
- no `(חדשות)`
- no raw `Asia/Jerusalem`
- no user-facing `לא סווג`
- fallback category `תחזוקה`
- real category taxonomy
- no fake screenshot values

Perform a rendered-page smoke check if browser capability is already available.

### 11. Cross-page frontend gate
Smoke-check:
- AI
- פעילויות
- טיקטים
- Requests if implemented
- Teams / Knowledge Management
- knowledge-source popup
- navigation

Verify no shared-style regression or horizontal overflow at accepted desktop widths.

### 12. Source-status gate
`/api/knowledge/sources` must remain truthful.

Verify:
- WhatsApp status from latest successful import
- ServiceNow status from latest successful sync
- Grafana remains explicitly not connected unless there is real ingestion support

Do not fake freshness.

### 13. Security/secrets gate
Verify:
- no credentials committed
- no Basic Auth header logged
- no API key exposed
- readiness/status endpoints redact credentials
- ServiceNow links contain no credentials
- logs added in Phase 15.7 expose only acceptable source metadata

### 14. Test gate
Run the complete validation matrix in the companion implementation spec.

A green narrow test set is not enough for Phase 15.8.

## Defect policy
If an integration defect is found:
1. reproduce it
2. identify the smallest correct architectural seam
3. fix only that defect
4. add a regression test that would have caught it
5. rerun the affected focused suite
6. rerun the required Phase 15.8 full gates

Do not work around defects in test fixtures.
Do not hide failures in the final report.

## Commit / push
After all gates pass:
1. inspect final diff
2. verify only integration closure/fixes are present
3. verify no Phase 16/21 leakage
4. commit
5. push
6. verify `HEAD == origin/main`
7. verify tracked worktree clean

Suggested commit:
`chore: close phase 15 integration`

If no code changes are required, do not create an empty commit merely to mark completion. Report the clean existing HEAD instead.

## Required final report
Return exactly:

# CLOUDVISION PHASE 15.8 REPORT

## Repository
- baseline HEAD
- final HEAD
- origin/main
- branch
- worktree

## Pre-flight
- user-owned worktree changes resolution
- import graph
- FastAPI startup
- scheduler startup/clean shutdown

## Database / migrations
- Alembic head
- DEVELOPMENT revision
- schema/data dictionary
- no reset
- mirror counts

## ServiceNow integration
- configured datasets
- GET-only proof
- sync cycle result
- cursor state by dataset
- keyset/tie handling
- scheduler integration
- source-status truthfulness

## cmdb_ci_service / company knowledge
- authority
- transactional revision marking
- dependency closure
- post-commit refresh
- outstanding reconciliation
- no direct cmdb RAG doc

## RAG / AI
- generation
- documents/chunks
- vector model/dimension
- compatibility
- source taxonomy
- readiness
- AI smoke results
- exact message sources
- precedence

## Knowledge Management
- customers
- systems
- usage
- dependencies
- service knowledge
- read-only ServiceNow facts
- no create-service path
- general knowledge read-only

## Frontend integration
- navigation
- AI
- Changes visual parity
- Tickets/Requests
- Teams/Knowledge Management
- RTL/responsive
- knowledge-source popup

## Security / boundaries
PASS/FAIL:
- no secrets
- ServiceNow GET-only
- no Grafana ingestion
- no DEVELOPMENT reset
- no RAG rebuild unless explicitly justified
- no Phase 16
- no Phase 21
- no source-of-truth regression
- no user-facing `לא סווג`
- fallback `תחזוקה`

## Defects found and fixed
List each defect, root cause, fix, and regression test.
If none, state `None`.

## Tests
Exact commands and exact results.

## Final status
End exactly:
`CLOUDVISION PHASE 15.8 COMPLETE — PHASE 15 INTEGRATION CLOSED`
