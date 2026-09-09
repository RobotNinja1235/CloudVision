# CLOUDVISION — PHASE 15.5 REMEDIATION IMPLEMENTATION CONTRACT

## 1. Purpose

This remediation closes the three P1 findings from the independent Codex checkpoint.

The defects all belong to one architectural area:

**persisted freshness and publication ordering for company-knowledge search documents.**

Do not solve them independently with local patches.

The accepted end state must make company-knowledge indexing:

- monotonic
- restart-safe
- stale-worker-safe
- cutover-safe
- rollback-detectable
- incrementally refreshable from ServiceNow source changes

---

## 2. Findings to close

### CV-15.5-001 — stale publisher
An older company-document refresh can overwrite newer content because the current source version does not cover CloudVision-owned inputs.

### CV-15.5-002 — cutover gap
Company-knowledge authoritative writes do not participate in the shared source-publication barrier, so cutover final proof can miss a committed write.

### CV-15.5-003 — ServiceNow source freshness
`cmdb_ci_service` mirror changes do not automatically refresh derived service-profile search documents.

All three are P1 and block Phase 15.6.

---

## 3. Baseline

Reviewed HEAD:

`74a8950abd6efa9d1509e49149bebd0789c4af7c`

The accepted current RAG state reported by Codex:

- generation 5 active
- 125 documents
- 125 chunks
- E5 1024
- source kinds:
  - servicenow
  - whatsapp
  - company_knowledge
  - general_knowledge

Do not trust counts blindly; verify before/after.

---

## 4. Persisted company-document revision

### 4.1 Required property

Each deterministic company-knowledge search identity needs an authoritative revision that strictly advances when its searchable content can change.

Examples of identities may include:

- service profile
- customer profile
- customer-system profile

Use the repository's actual document-key scheme.

### 4.2 What revision covers

For a service-profile document, revision advancement must account for every persisted input used by its builder:

- `cmdb_ci_service` source facts included in text
- `cloud_service_knowledge`
- consuming systems
- customers included through those systems
- usage notes
- outgoing dependencies
- incoming/reverse dependencies

For customer/system documents, include all persisted inputs used in their builders.

### 4.3 Preferred designs

Choose the smallest coherent design after inspecting current code.

Acceptable approaches include:

#### A. Dedicated persisted revision table
Conceptually:

```text
company_search_revisions
- document_key
- revision BIGINT
- updated_at
```

Writes affecting a document atomically increment its revision.

#### B. Existing generic persisted search-state extension
If the repository already has a persisted per-source revision mechanism that can correctly represent company document identities, extend it.

Do not create a process-local revision map.

### 4.4 Monotonicity

Revision must be monotonic across:

- simultaneous writes
- process restarts
- different API workers
- ServiceNow sync process
- reconciliation process

Use database atomicity.

Do not compute the authority from wall-clock timestamp alone.

---

## 5. Revision propagation / affected-document closure

Phase 15.5 already has `affected_company_documents`.

Audit it carefully.

For every authoritative mutation, determine the full document closure whose text can change.

At minimum:

### Customer update
May affect:
- customer profile
- its system profiles
- service profiles of services used by its systems if customer identity appears there

### Customer delete
May retire:
- customer profile
- system profiles
- links
and may update surviving service profiles that no longer list those systems/customers.

### System update
May affect:
- system profile
- customer profile
- all used service profiles

### System-service link add/update/delete
May affect:
- system profile
- customer profile if service list included
- linked service profile
- if moving/changing relation, every relevant old/new service profile

### Dependency add/delete
May affect:
- dependent service profile
- required service profile if reverse dependencies are rendered

### Service knowledge update
Affects:
- that service profile

### `cmdb_ci_service` source update
Affects:
- that service profile
- any other company document whose text embeds that service's name/metadata

Revision increments and refresh targets must use the same authoritative closure.

---

## 6. Build snapshot and publication check

A worker must not simply read "current revision" at publish time and attach it to old content.

Required flow:

1. resolve document identity
2. capture authoritative revision R for the content snapshot
3. build content corresponding to that snapshot
4. embed
5. publish with R
6. repository refuses publication if R is older than the currently indexed revision for that document/generation

If authoritative inputs change while building:
- either snapshot consistency guarantees content belongs to R
- or the worker detects revision changed and retries/skips

Do not label old text with a newer revision.

---

## 7. Strict stale-publisher rule

Inspect `_incoming_is_not_older` or equivalent.

For company knowledge:

- incoming revision < stored revision → reject
- incoming revision == stored revision:
  - identical semantic/content hash may be treated as no-op
  - different content must never replace the current document merely because revision is equal
- incoming revision > stored revision → eligible

The exact generic repository rule may need to support other source kinds without regression.

Add focused repository tests.

---

## 8. Shared source-publication barrier

### 8.1 Existing abstraction

Reuse:

`backend/app/services/source_publication.py`

and the same coordination domain used by ServiceNow/WhatsApp/search generation cutover.

Do not add a separate lock namespace that cutover does not know about.

### 8.2 Company authoritative writers

Enroll all knowledge write transactions whose committed result changes search authority.

Audit all write endpoints/services, including:

- customer POST/PATCH/DELETE
- system POST/PATCH/DELETE
- system-service POST/PATCH/DELETE
- dependency POST/DELETE
- service-knowledge PUT

If writes are implemented through a shared service helper, centralize participation there where safe.

### 8.3 Lock ordering

Avoid:
- holding publication lock over embeddings
- deadlocking DB transaction and advisory lock acquisition
- acquiring locks in different order across endpoints

Follow the existing writer/cutover contract.

The writer participation protects the authoritative commit boundary.

Embedding remains post-commit.

---

## 9. Owed-work semantics

A successful authoritative commit must leave enough persisted state that reconciliation can determine whether indexing is stale even if:

- post-commit hook throws
- embedding backend is down
- process dies
- worker is killed
- machine reboots

The persisted authoritative revision provides the source side.

The search document metadata/revision provides the indexed side.

Owed condition conceptually:

```text
authoritative_revision > indexed_revision
```

For nonexistent/deleted document identities, reverse reconciliation handles retirement.

Do not rely on an in-memory queue.

---

## 10. Generation cutover safety

The final proof/cutover must share the publication coordination domain with company writers.

Required property:

A company write cannot commit "invisibly" between the cutover's final source proof and activation.

Test a real interleaving with DB/advisory locks.

Do not mock away the publication coordinator in the key race test.

---

## 11. Rollback safety

When rolling back to an older compatible generation:

- its company-document indexed revisions may be behind authoritative revisions
- reconciliation must detect this from DB state

Do not mark freshness as satisfied merely because that generation is now active.

If current reconciliation only compares hashes/current source timestamps, extend it to compare company authoritative revision.

Add a focused rollback test if absent.

---

## 12. ServiceNow `cmdb_ci_service` sync integration

### 12.1 Keep source/index separation

Do not add `cmdb_ci_service` to the direct RAG `SERVICENOW_INDEXED_TABLES` if the desired user-facing document is the derived company service profile.

The source table and search document are intentionally different.

### 12.2 Capture changed rows

Audit the normal sync page processing.

Where it already knows inserted/updated record identities, collect changed `cmdb_ci_service.sys_id` values.

After the mirror transaction commits:

- bump/mark the corresponding company document revisions
- run/trigger `refresh_company_knowledge` for affected service-profile keys
- preserve best-effort embedding behavior

If revision bump must occur in the same authoritative transaction to close the restart gap, do so.

### 12.3 No-op source updates

Avoid bumping revisions for a source row when none of the searchable service-profile inputs actually changed, if the sync conversion layer can know that safely.

Correctness is more important than micro-optimization.

---

## 13. ServiceNow writer/cutover interaction

ServiceNow sync already participates in the source-publication barrier.

Ensure the new service-profile revision bump is committed inside the same authoritative source publication transaction/boundary as the mirrored service change where appropriate.

Do not create a second gap:

```text
cmdb row commits
process dies
revision never bumps
```

If the revision is derived deterministically from source persisted state rather than explicitly bumped, prove restart recovery.

---

## 14. Delete reconciliation

Preserve current `live_knowledge_keys`/reverse reconciliation semantics.

The new revision system must not require a live revision row for a document that should be deleted.

Test:

1. delete customer/system
2. authoritative DB commit completes
3. skip post-commit index hook
4. restart/new service instance
5. reconciliation retires stale search document

---

## 15. Compatibility

A monotonic metadata revision by itself should normally not require:
- embedding model change
- query semantics change
- chunking change
- searchable document-text version bump

If only metadata/publication ordering changes, prefer preserving generation/document compatibility.

If code changes searchable content format or document identity, reassess compatibility honestly.

Do not bump versions merely to hide stale data.

---

## 16. Migrations

If adding persisted revision state requires a migration:

- additive
- minimal
- Alembic
- no DEVELOPMENT reset
- backfill existing live company-document revision state deterministically

Backfill must ensure generation 5/current documents are not falsely considered permanently fresh if authoritative data is newer.

Explain the backfill.

If no schema change is needed, explain the existing persisted primitive reused.

---

## 17. API behavior

Do not change user-facing source-of-truth boundaries.

Service APIs stay:
- `cmdb_ci_service`: GET-only
- general knowledge: GET-only
- customers/systems/links/dependencies/service knowledge: CloudVision-owned writes

Do not expose raw revision internals unless needed for debugging and safe.

Indexing failure remains derivative:
- DB save can succeed
- response must not lie that DB save failed
- safe logging/retry status may be returned according to current API convention

---

## 18. Tests

### 18.1 CV-15.5-001

Required DB-backed stale-worker test:
- A builds revision 10
- B builds/publishes revision 11
- A publishes late
- final indexed content/revision remains 11

Also:
- equal revision + different hash cannot regress
- unchanged equal revision is harmless/no-op

### 18.2 CV-15.5-002

Required real publication-barrier/cutover test:
- coordinate company writer with exclusive cutover
- prove commit cannot slip into final proof/activation gap
- prove no omission after activation

### 18.3 CV-15.5-003

Required normal ServiceNow sync test:
- change mirrored service source field
- process through real sync page/service
- profile authoritative revision advances
- only affected company profile is refreshed/owed
- final searchable text changes
- no direct cmdb ServiceNow RAG doc created

### 18.4 Restart recovery

- commit authoritative change
- simulate refresh failure/no hook
- construct fresh service/process context
- reconciliation discovers owed revision and repairs

### 18.5 Rollback

- active newer generation has revision R2
- rollback to older compatible generation with R1
- reconciliation sees R2 authoritative > R1 indexed
- repairs active rolled-back generation or follows repository rollback policy deterministically

### 18.6 Delete

- delete authoritative local entity
- skip hook
- reconciliation retires vanished identity

---

## 19. Full regression

Run all accepted Phase 15.1–15.5 relevant tests.

The independent review previously passed:
- E5 wrapper/raw question contracts
- ServiceNow GET-only
- WhatsApp/offline ingestion
- sessions/history
- source status
- Knowledge Management API/frontend

Do not regress them.

---

## 20. Documentation

Update relevant architecture/project docs to explain:

- company-document authoritative revision
- source-publication coordination for local knowledge writes
- cmdb service change → derived profile freshness path
- restart/reconciliation semantics
- rollback freshness semantics

Do not rewrite historical completed-phase documentation as if the defect never existed.

Add remediation/amendment wording where repository conventions require it.

---

## 21. Required validation

Backend:

```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
```

For full PostgreSQL-backed suite, configure both database environment variables according to the current repository test rules:

- `DATABASE_URL`
- `TEST_DATABASE_URL`

Run full pytest.

Then:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

If migration/model docs change:
- migration round-trip tests
- data dictionary generation/verification

Frontend:
- if untouched, report zero frontend files changed
- if touched, run Vitest, TypeScript, lint, build

Repository:

```powershell
git diff --check
```

---

## 22. Acceptance bar

All three findings must be `RESOLVED`.

No open P0/P1/P2 may remain from this remediation.

Do not start Phase 15.6.

After Claude completes and reports, the repository must go back to **Codex for a narrow independent re-review** of the three findings before Phase 15.6 begins.

---

## 23. Final report

Use the exact report format required by the remediation prompt.

End only with one of:

`CLOUDVISION PHASE 15.5 REMEDIATION COMPLETE — KNOWLEDGE FRESHNESS GUARANTEED`

or

`CLOUDVISION PHASE 15.5 REMEDIATION INCOMPLETE — DO NOT START PHASE 15.6`
