# CLOUDVISION — FINAL CODEX NARROW RE-REVIEW AFTER PHASE 15.5 REMEDIATION 2

## Mode
INDEPENDENT READ-ONLY FINAL ACCEPTANCE RE-REVIEW.

Do not modify files, create migrations, fix code, commit, push, mutate ServiceNow, or start Phase 15.6.

Repository:
C:/VSCode Projects/CloudVision

Expected HEAD:
8fe71258e0824a69506e411cf0e77ff7ff2edb34

Before reviewing verify:
- repository root
- branch main
- HEAD == origin/main
- tracked worktree clean
- HEAD matches expected baseline unless explicitly approved otherwise

Read completely:
docs/phases/15.5/CODEX_PHASE_15.5_REMEDIATION_2_FINAL_REREVIEW_CONTRACT.md

## Scope
This is the final narrow acceptance re-review before Phase 15.6.

Previously accepted and must remain closed:
- CV-15.5-001 — stale-worker publisher ordering
- CV-15.5-002 — shared source-publication/cutover coordination

Remediation 2 claims to close:
- CV-15.5-003 — dependency-connected profiles missed revision propagation on cmdb_ci_service changes
- CV-15.5-RR-001 — targeted/full service-profile materialization differed

Do not trust Claude's report. Verify actual code, migrations, tests, route table, and database behavior.

## CV-15.5-003
Verify:
- resolve_company_closure traverses cloud_service_dependencies in both directions required by the builder
- traversal stops at one hop unless transitive facts are actually rendered
- source service changes advance revisions for every company document whose rendered text changes
- revision advancement happens transactionally with the source change
- post-commit refresh uses the same logical closure
- historical import and incremental sync use equivalent closure semantics
- missed refresh remains recoverable after restart
- repeated reconciliation converges to zero outstanding work
- cmdb_ci_service is still not a direct generic ServiceNow RAG document
- ServiceNow remains GET-only

Run/inspect DB-backed tests for:
- dependent profile revision on referenced-service rename
- reverse-dependent profile revision where applicable
- updated dependency name published
- restart/no-hook recovery
- repeated reconciliation convergence
- one-hop and unconnected-service boundaries

## CV-15.5-RR-001
Verify:
- target filtering does not restrict dependency endpoint name lookup
- dependency names are loaded independently of selected output subset
- outgoing and reverse labels resolve consistently
- targeted and full materialization produce identical text and document_hash for same DB state
- existing referenced services do not degrade to raw sys_id in targeted mode
- broken-reference fallback is deterministic in both modes
- targeted materialization stays batched / no N+1
- targeted refresh followed by full reconciliation reaches zero outstanding
- repeated reconciliation is idempotent

Run/inspect DB-backed tests for:
- targeted == full outgoing dependency
- targeted == full reverse dependency
- no raw sys_id regression
- all fixture profiles same text/hash targeted vs full
- query-count bound
- targeted -> full reconcile -> zero outstanding
- repeated reconcile -> no-op

## Existing bad-document repair
Verify migration 0022_dependency_revision_repair:
- advances revisions for dependency-connected service-profile identities that could have been polluted
- does not rebuild the corpus
- is safe in environments with dependency edges
- does not touch unrelated profiles unnecessarily
- does not weaken equal-revision/different-content rejection
- does not require a compatibility bump
- safely no-ops in DEVELOPMENT if there are zero dependency edges

## Preserve prior fixes
Re-verify minimum regression:
- CV-15.5-001 remains CLOSED
  - older revision rejected
  - equal revision + different content rejected
  - equal revision + identical content idempotent
  - newer revision eligible
  - A-late/B-new stale worker test passes
- CV-15.5-002 remains CLOSED
  - every company write still joins shared source-publication barrier
  - no second lock
  - DB commit remains inside writer window
  - embedding remains post-commit
  - cutover race passes

## Closure consistency
Verify the same logical closure drives revision advancement and refresh targeting for:
- service source facts
- customer changes
- customer-system changes
- usage-link changes
- dependency-edge changes
- service-knowledge changes

Follow actual builder semantics and flag any omitted document whose content changes.

## RAG regression
Verify actual current state:
- active generation
- documents/chunks
- compatibility
- retrieval semantics
- embedding model/dimension
- source taxonomy

Expected unless repository truth differs:
- generation 5 active
- 125 documents
- 125 chunks
- search-documents-v2
- retrieval-e5-instruct-v1
- intfloat/multilingual-e5-large-instruct
- 1024 dimensions
- no rebuild
- source kinds: servicenow, whatsapp, company_knowledge, general_knowledge

Also verify:
- exact E5 query wrapper unchanged
- raw question preservation unchanged
- document embeddings unprefixed
- fail-closed compatibility unchanged

## Source/API boundaries
Verify:
- ServiceNow GET-only
- cmdb_ci_service remains authoritative
- no direct generic cmdb_ci_service search document
- no cloud_services
- no local placeholder service
- no create-service path
- general knowledge remains read-only
- no Phase 15.6/15.7/15.8/16/21 leakage
- no frontend regression from this remediation

## Testing
Run focused remediation-2 suites first:
- tests/schema/search/test_dependency_freshness.py
- tests/schema/test_service_sync_refreshes_profile.py
- company freshness/indexing tests
- source-publication/cutover tests
- rollback/delete recovery tests
- ServiceNow read-only tests

Where practical run full PostgreSQL-backed backend suite using correct isolated test DB environment.

Also run:
- ruff check .
- ruff format --check .
- git diff --check

Verify no frontend files changed.

Do not edit files to make checks pass.

## Findings
If any issue remains, report:
- ID
- severity P0/P1/P2/P3
- exact file/function
- failure mode
- why tests do/do not prove safety
- minimum remediation direction

Reuse original IDs if original defect remains.

## Verdict
Use exactly one:
PASS — READY FOR PHASE 15.6
or
CORRECTIONS REQUIRED — DO NOT START PHASE 15.6

PASS requires:
- CV-15.5-001 CLOSED
- CV-15.5-002 CLOSED
- CV-15.5-003 CLOSED
- CV-15.5-RR-001 CLOSED
- no new P0/P1/P2

## Required final report

# CLOUDVISION PHASE 15.5 FINAL CODEX RE-REVIEW

## 1. VERDICT
...

## 2. REPOSITORY
- HEAD
- origin/main
- branch
- worktree
- diff check

## 3. CV-15.5-001
- status: CLOSED / OPEN
- regression evidence

## 4. CV-15.5-002
- status: CLOSED / OPEN
- regression evidence

## 5. CV-15.5-003
- status: CLOSED / OPEN
- dependency closure evidence
- sync/revision evidence
- restart/reconciliation evidence

## 6. CV-15.5-RR-001
- status: CLOSED / OPEN
- targeted/full equivalence evidence
- dependency lookup evidence
- convergence evidence

## 7. EXISTING-STATE REPAIR
- migration 0022 behavior
- current DEVELOPMENT effect
- deployment safety

## 8. RAG / GENERATION
- active generation
- documents/chunks
- compatibility
- E5 contracts
- source taxonomy
- rebuild yes/no

## 9. SOURCE / API BOUNDARIES
- ServiceNow GET-only
- cmdb_ci_service authority
- no direct cmdb RAG doc
- no cloud_services
- no create-service path
- no later-phase leakage

## 10. FINDINGS
If none, state None.

## 11. TESTS
Exact commands and exact results.

## 12. REQUIRED REMEDIATIONS
If none, state None.

## 13. FINAL RECOMMENDATION
State whether Phase 15.6 may begin.

Do not edit, commit, or push anything during this review.
