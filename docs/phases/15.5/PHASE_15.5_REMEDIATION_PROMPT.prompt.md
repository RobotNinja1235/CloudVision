# CLOUDVISION — PHASE 15.5 REMEDIATION PROMPT

## Status

The independent Codex checkpoint after Phase 15.5 returned:

`CORRECTIONS REQUIRED — DO NOT START PHASE 15.6`

Phase 15.2, Phase 15.3 + remediation, Phase 15.4, and the Phase 15.1 regression contracts passed.

Phase 15.5 has **three open P1 findings** that must all be resolved before Phase 15.6:

- `CV-15.5-001` — stale company-knowledge publisher can overwrite newer indexed content
- `CV-15.5-002` — company-knowledge writes are not enrolled in the shared source-publication/cutover barrier
- `CV-15.5-003` — `cmdb_ci_service` sync changes do not automatically refresh service-profile documents

This is an **implementation remediation task**.

Do not merely review the findings again.

---

## Repository

`C:\VSCode Projects\CloudVision`

Expected reviewed baseline:

`74a8950abd6efa9d1509e49149bebd0789c4af7c`

Before editing:

- verify repository root
- branch `main`
- `HEAD == origin/main`
- tracked worktree clean

The Codex checkpoint reported that the only non-clean items were the two review documents placed under `docs/phases/15.5/`.

Those review documents are expected artifacts, not product-code changes.

If they are still the only untracked files:
- do not treat them as an unexpected blocker
- do not rewrite their review conclusions
- if the user intentionally placed them in `docs/phases/15.5/`, include them in the final documentation commit only if they contain no secrets and are exactly the checkpoint artifacts

Read the companion remediation contract completely before changing code:

`docs/phases/15.5/PHASE_15.5_REMEDIATION_PROMPT.implementation.md`

If the remediation files are supplied outside the repo, read the supplied file completely and then place/copy them into the above phase folder only if the user's workflow expects phase documents to live there.

---

# PRIMARY GOAL

Resolve **all three P1 findings completely**, with persisted, concurrency-safe semantics.

The fix must not depend only on:
- process-local queues
- timing luck
- "best effort" hooks
- equal timestamps
- manual reconciliation as the normal correctness path

Manual/periodic reconciliation may remain a repair mechanism, but the normal architecture must be correct.

---

# CV-15.5-001 — MONOTONIC COMPANY-DOCUMENT REVISION

## Current defect

Service-profile search documents currently use `CmdbCiService.sys_updated_on` as `source_version`.

CloudVision-owned inputs can change without changing that ServiceNow timestamp:

- `cloud_service_knowledge`
- customer name/description
- customer-system name/description
- system ↔ service usage link
- usage note
- service dependency edge

Therefore two refresh workers can both have the same source version.

An older refresh can finish after a newer refresh and be accepted, overwriting newer searchable content.

## Required end state

Every company-knowledge search document must carry a **persisted monotonic revision/version** that advances whenever any authoritative input to that document changes.

For a service-profile document, the revision must cover all inputs that can change its searchable text, including at minimum:

- source `cmdb_ci_service` fields used in the document
- `cloud_service_knowledge`
- consuming customer systems
- customer identity/text included in the document
- system-service usage notes if indexed
- outgoing service dependencies
- incoming/reverse service dependencies

For customer/system documents, cover every authoritative input to their searchable representation.

## Rules

- revision must be persisted in PostgreSQL
- revision must survive process restart
- revision must be monotonic
- publication must reject a document whose incoming revision is older than the currently published revision
- equal revision must not allow semantically older content to replace newer content
- do not reuse Change-classification revision semantics unless a generic persisted revision abstraction is genuinely appropriate
- do not rely on second-resolution timestamps alone as the ordering authority

Add a real stale-worker concurrency test:

```text
revision A committed
worker A builds old content
revision B committed
worker B publishes B
worker A publishes late
final indexed document MUST remain B
```

---

# CV-15.5-002 — JOIN COMPANY WRITES TO SOURCE-PUBLICATION BARRIER

## Current defect

CloudVision-owned knowledge writes commit outside the shared source-publication barrier used to coordinate generation cutover.

A knowledge write can commit after the cutover's final completeness proof but before activation.

Its post-commit refresh can then wait/fail behind the exclusive cutover barrier, while the newly active generation omits the committed company fact.

## Required end state

Every authoritative company-knowledge write whose content participates in search/RAG must participate in the same source-publication coordination contract used by the other source publishers.

This includes all writes that can change searchable company knowledge:

- customer create/update/delete
- customer-system create/update/delete
- system ↔ service link add/update/delete
- service dependency add/delete
- service-knowledge create/update

Use the existing `source_publication` abstraction/barrier.

Do not create a second unrelated lock.

## Transaction ordering

The intended shape is conceptually:

```text
acquire shared/source-writer publication participation
    ↓
begin/perform authoritative DB transaction
    ↓
commit authoritative write
    ↓
release writer participation
    ↓
post-commit indexing/refresh
```

Follow the repository's actual accepted lock/transaction ordering to avoid deadlocks.

The important guarantee is:

**cutover's exclusive/final-proof window cannot miss a company-knowledge commit that should be represented in the generation it activates.**

Post-commit indexing remains derivative and must not roll back the DB write.

## Required concurrency test

Add a DB-backed test where:

1. generation cutover reaches its final coordinated window
2. a company-knowledge write races with it
3. the write is properly ordered by the shared barrier
4. activation cannot complete with an unaccounted committed write
5. once the write commits, the active generation is either already inclusive or deterministically owed/refreshed under the accepted publication contract

Do not weaken the cutover proof to make the test pass.

---

# CV-15.5-003 — SERVICENOW SERVICE CHANGES MUST REFRESH SERVICE PROFILES

## Current defect

Normal ServiceNow sync calls `refresh_targets()` for `cmdb_ci_service`.

`cmdb_ci_service` is intentionally not a direct `SERVICENOW_INDEXED_TABLES` document source.

Therefore `refresh_targets()` returns without rebuilding the derived `company_knowledge` service-profile document.

A ServiceNow change to:

- service name
- number if indexed
- short description
- operational status
- assignment group / ownership source fact

can update the mirror while the searchable service profile remains stale.

## Required end state

After a successful `cmdb_ci_service` sync update, the affected mirrored service(s) must cause their derived company service-profile document(s) to become owed for refresh.

Do this through the company-knowledge indexing path.

Do **not** add `cmdb_ci_service` as a generic direct ServiceNow RAG document just to make refresh happen.

`cmdb_ci_service` remains the source table; the RAG document remains `company_knowledge / cloud_service_profile`.

## Requirements

- track the exact changed service sys_ids from the sync page/batch where practical
- refresh only affected service-profile documents, not the entire corpus
- update the new monotonic company-document revision
- preserve post-commit/best-effort indexing semantics
- if indexing fails, persisted state must make the work discoverable after restart/reconciliation

## Required end-to-end test

Simulate/process a real `cmdb_ci_service` mirror update through the normal ServiceNow sync path.

Assert:

1. mirror source fact changes
2. service-profile document becomes owed/refreshes
3. updated text is published
4. active generation id does not require a full rebuild
5. no direct `servicenow/cmdb_ci_service` RAG document is created
6. ServiceNow remains GET-only

---

# CROSS-CUTTING REQUIREMENT — ONE GENERIC FRESHNESS MODEL

Do not fix the three findings with three unrelated flags.

Prefer one coherent persisted freshness/revision model for company-knowledge documents.

The architecture should make these questions answerable from DB state:

- what is the current authoritative revision of this company document?
- what revision is currently indexed in generation X?
- is work owed?
- can a stale publisher still publish?
- after restart, what needs refreshing?

If the existing search metadata/repository can support this cleanly, extend it.

If a small dedicated revision table is cleaner, use it.

Do not add speculative generic infrastructure beyond what the current company-knowledge document identities need.

---

# ROLLBACK / GENERATION REQUIREMENT

Review rollback semantics while implementing the revision fix.

A rollback to an older compatible generation may make company-knowledge documents stale.

That stale state must be **detectable from persisted state** and repairable by reconciliation.

Do not make rollback silently "fresh" merely because generation status changed.

Add a focused test if current coverage does not prove this.

---

# DELETE REQUIREMENT

Preserve the Phase 15.5 reverse-reconciliation behavior for deleted customer/system/relationship identities.

Ensure the new revision model does not make deleted identities impossible to retire.

Process crash after authoritative delete must still be repairable from persisted DB state.

---

# NO FULL REBUILD PER WRITE

Normal company-knowledge edits and `cmdb_ci_service` updates must remain incremental.

Do not solve these findings by rebuilding generation 5 on every save or sync.

A new generation/rebuild is only justified if the remediation changes the global search-document compatibility contract itself.

If compatibility changes:
- explain exactly why
- create/publish a new generation safely
- keep rollback semantics
- report it explicitly

Prefer avoiding a compatibility bump if the persisted metadata revision can be added without changing document semantic/chunk/embedding contracts.

---

# BOUNDARIES

Do NOT start:

- Phase 15.6
- Phase 15.7
- Phase 15.8
- Phase 16
- Phase 21 team/org management

Do not:

- write to ServiceNow
- recreate `cloud_services`
- add local placeholder services
- change E5 query semantics
- retrain/fine-tune models
- implement Grafana/DCI ingestion
- reset DEVELOPMENT
- redesign unrelated frontend pages

Frontend changes should be unnecessary unless an API contract genuinely requires a small adjustment.

---

# PRESERVE

Preserve all accepted contracts from Phase 15.1–15.4 and the accepted parts of 15.5:

- AI sessions/history
- message-level source provenance
- knowledge-source status
- `cmdb_ci_service` authority
- WhatsApp import/fingerprint/provenance
- offline/general knowledge
- company > general precedence
- Knowledge Management write boundaries
- ServiceNow GET-only
- no create-service API
- `problem` = `תקלות`
- `incident` = `טיקטים`
- Change fallback = `תחזוקה`
- exact E5 query wrapper
- raw query preservation
- unprefixed document embeddings
- fail-closed generation compatibility

---

# REQUIRED TESTS

At minimum add DB-backed tests for:

1. stale publisher A-late/B-new cannot regress a company document
2. equal/non-regressing revision publication semantics
3. company write racing with cutover final proof/activation
4. missed post-commit indexing hook remains owed after restart
5. rollback to older generation exposes owed company freshness
6. delete + crash before reconciliation remains repairable
7. `cmdb_ci_service` sync update refreshes only affected service profile
8. `cmdb_ci_service` direct RAG document is still not created
9. ServiceNow GET-only remains enforced

Then run:

### Backend

```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
```

Run the full PostgreSQL-backed suite with both `DATABASE_URL` and `TEST_DATABASE_URL` configured according to the repository's existing test contract.

Also:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

### Frontend

If no frontend files changed, state that explicitly and do not run unnecessary frontend tests unless repository-wide acceptance requires them.

If frontend files changed, run:
- Vitest
- TypeScript
- lint
- build

### Repository

```powershell
git diff --check
```

Run migration/data-dictionary verification if schema changes.

Do not claim a test that did not run.

---

# COMMIT / PUSH

Only after all findings are resolved and validation passes:

1. inspect final diff
2. verify no Phase 15.6+ leakage
3. verify ServiceNow GET-only
4. verify all three finding IDs are closed
5. commit
6. push
7. confirm `HEAD == origin/main`
8. confirm clean worktree

Suggested commit:

`fix: harden phase 15.5 knowledge freshness`

---

# REQUIRED FINAL REPORT

Return exactly:

# CLOUDVISION PHASE 15.5 REMEDIATION REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- branch
- worktree

## CV-15.5-001
- root cause
- persisted revision design
- stale-worker rejection
- concurrency test
- status: RESOLVED / OPEN

## CV-15.5-002
- publication-barrier integration
- transaction/lock ordering
- cutover race test
- status: RESOLVED / OPEN

## CV-15.5-003
- cmdb_ci_service sync integration
- affected-service detection
- company-profile refresh
- recovery after indexing failure
- status: RESOLVED / OPEN

## Company-document freshness model
- authoritative revision
- indexed revision
- owed-work detection
- restart behavior
- delete behavior
- rollback behavior

## RAG / generations
- active generation before/after
- compatibility change: yes/no
- rebuild: yes/no
- document/chunk counts

## Boundaries
PASS/FAIL:
- ServiceNow GET-only
- cmdb_ci_service authoritative
- no cloud_services
- no local placeholder service
- no Phase 15.6+
- no Phase 16
- no Phase 21 team/org management
- no model retraining
- no DEVELOPMENT reset
- Phase 15.1–15.4 preserved
- accepted Phase 15.5 API/UI boundaries preserved

## Tests
Exact commands and exact results.

## Final status

If all three findings are closed, end exactly:

`CLOUDVISION PHASE 15.5 REMEDIATION COMPLETE — KNOWLEDGE FRESHNESS GUARANTEED`

If any P1 remains open, end exactly:

`CLOUDVISION PHASE 15.5 REMEDIATION INCOMPLETE — DO NOT START PHASE 15.6`
