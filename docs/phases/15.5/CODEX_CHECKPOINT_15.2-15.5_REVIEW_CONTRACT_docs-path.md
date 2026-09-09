# CLOUDVISION — CODEX CHECKPOINT 15.2–15.5 REVIEW CONTRACT

## 1. Purpose
This is the independent acceptance gate between the AI/knowledge bundle and Phase 15.6. It is architectural and adversarial, not cosmetic.

## 2. No-write review
Codex must remain read-only. No edits, migrations, formatting fixes, commits, pushes, destructive DB changes, or ServiceNow mutations.

## 3. Baseline
Expected HEAD:
`74a8950abd6efa9d1509e49149bebd0789c4af7c`

This review contract is stored at:
`docs/phases/15.5/CODEX_CHECKPOINT_15.2-15.5_REVIEW_CONTRACT.md`

Claude reports are context only, not evidence.

## 4. Binding invariants

### ServiceNow
CloudVision never writes to ServiceNow. All source synchronization remains GET-only.

### Service catalog
`cmdb_ci_service` is the single authoritative service catalog. No duplicate local catalog or placeholder-service identity exists.

### Company knowledge
CloudVision may own customers, systems, system-service usage, service dependencies, and internal service knowledge. These attach to source service identity.

### General knowledge
General knowledge explains technologies and is not authoritative for company configuration.

### WhatsApp
WhatsApp is operational evidence and does not override authoritative ServiceNow Change lifecycle facts.

### Search/RAG
The index is derivative. DB writes survive indexing failure. Missed hooks/restarts must be repairable from persisted state. Compatibility remains fail-closed.

### AI query semantics
Phase 15.1 E5 query semantics remain binding.

## 5. Concurrency review

Reason through these interleavings using actual code and tests.

### A. Save vs stale refresh
1. knowledge revision A commits
2. refresh for A starts
3. revision B commits
4. refresh for A finishes after B

Can A overwrite B in active search state?

### B. Save vs generation cutover
1. generation N+1 build starts
2. company knowledge changes
3. cutover happens
4. refresh targets a generation

Can the write disappear from the newly active generation or land only in the old one?

### C. Delete vs crash
1. customer/system/dependency is removed
2. indexed identity becomes stale
3. process dies before reverse reconciliation

Does later persisted-state reconciliation always retire it?

### D. Rollback
1. N+1 contains fresher company knowledge
2. operator rolls back to N
3. reconciliation resumes

Can stale knowledge remain indefinitely or is owed freshness detectable?

### E. ServiceNow source change
`cmdb_ci_service` source data changes (name/status/assignment group/short description) without editing CloudVision-owned knowledge.

Does the corresponding service-profile document become owed for refresh?

## 6. RAG completeness
The report claims generation 5 contains 125 documents:
- 25 company service profiles
- 8 general knowledge
- 20 change
- 50 incident
- 20 problem
- 1 request item
- 1 WhatsApp conversation group

Independently verify live values and active generation status.

## 7. Source precedence
Inspect both deterministic evidence ordering and generation grounding instructions.

For company-specific questions, ServiceNow/company evidence must beat general knowledge. General knowledge may supplement but must not invent ownership, customer-system links, dependencies, or company configuration.

Prompt-only precedence is insufficient if deterministic evidence ordering contradicts it.

## 8. WhatsApp review
Check:
- fingerprint version transitions
- edited-marker normalization
- import idempotency
- provenance/occurrences
- latest-successful semantics
- NOC textual marker behavior
- no sender-only authority
- no Change lifecycle authority
- no guessed correlations

A fingerprint-version change must not silently orphan/duplicate prior canonical messages across reimports.

## 9. Offline knowledge review
Check:
- path traversal defense
- manifest unknown-key rejection
- UTF-8 handling
- transaction boundaries
- failed-import recording
- manifest/content hash determinism
- one-current-version DB guarantee
- explicit retirement
- unchanged reimport no-op
- no network access
- no sensitive local path leakage
- no operational content in migrations

## 10. API write-surface audit
Enumerate all `/api/knowledge` routes from actual route/OpenAPI metadata.

Prove:
- only customers/systems/links/dependencies/service knowledge are writable
- service catalog is GET-only
- general documents are GET-only
- no generic patch/mass-assignment reaches source service fields
- no create-service path
- no secret-bearing configuration fields

## 11. Database integrity
At migration head verify:
- all knowledge FKs target correct entities
- no destructive cascade into `cmdb_ci_service`
- unique system-service links
- unique directional dependency
- no self-dependency
- one service-knowledge profile
- one current general-knowledge version
- no `cloud_services`
- no local source-service mode

## 12. Frontend scope
Phase 15.5 was allowed to make `/teams` the host page for Knowledge Management.

Allowed:
- page host
- explanatory note
- Knowledge Management UI

Not allowed:
- team CRUD
- org-chart management
- manager/leader editing
- unrelated Phase 21 workflows

## 13. Severity
- P0: source mutation/security/destructive corruption
- P1: wrong company truth, lost authoritative knowledge, active-RAG corruption, ServiceNow boundary violation
- P2: important correctness/recoverability/API integrity defect that should be fixed before 15.6
- P3: minor issue that does not block unless compounded

## 14. Acceptance bar
`PASS — READY FOR PHASE 15.6` requires no open P0/P1/P2 and all major Phase 15.1–15.5 contracts to hold.

Any open P0/P1/P2 means:
`CORRECTIONS REQUIRED — DO NOT START PHASE 15.6`
