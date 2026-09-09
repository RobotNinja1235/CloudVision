# CLOUDVISION — CODEX NARROW RE-REVIEW AFTER PHASE 15.5 REMEDIATION

## Mode
INDEPENDENT READ-ONLY RE-REVIEW.

Do not modify files, create migrations, fix code, commit, push, mutate ServiceNow, or start Phase 15.6.

Repository:
C:/VSCode Projects/CloudVision

Expected remediated HEAD:
e4bab1aa6ccb5a034bca7a4babcbee81165984fa

Before reviewing, verify:
- repository root
- branch main
- HEAD == origin/main
- tracked worktree clean
- HEAD matches the expected baseline unless the user explicitly approved a newer commit

Read completely:
docs/phases/15.5/CODEX_PHASE_15.5_REMEDIATION_REREVIEW_CONTRACT.md

## Scope
This is a narrow re-review of only:
- CV-15.5-001
- CV-15.5-002
- CV-15.5-003

Also perform the minimum regression checks needed for:
- Phase 15.1 E5/raw-query/fail-closed contracts
- ServiceNow GET-only
- cmdb_ci_service authority
- Phase 15.4 source taxonomy/corpus
- Phase 15.5 knowledge API boundaries

Do not trust Claude's remediation report as evidence. Inspect the actual code, migrations, tests, route table, and database behavior.

## CV-15.5-001
Verify the new persisted company-document revision mechanism.

Prove:
- company_search_revisions is persisted in PostgreSQL
- revisions are keyed by deterministic company document identity
- every authoritative input change advances the relevant revision in the same transaction
- the worker captures the revision associated with the content snapshot it builds
- old content cannot be stamped with a newer revision
- incoming older revision is rejected
- equal revision + different content is rejected
- equal revision + same content is idempotent
- newer revision publishes
- restart does not lose ordering state
- no process-local ordering state is required

Run/inspect a real DB-backed stale-worker test:
A builds revision N old content
B commits N+1
B publishes new content
A publishes late
Final indexed content must remain B.

## CV-15.5-002
Verify all company-knowledge authoritative writes participate in the SAME shared source-publication barrier used by cutover.

Audit all write entry points:
- customer create/update/delete
- system create/update/delete
- system-service add/update/delete
- dependency add/delete
- service-knowledge upsert

Prove:
- no entry point bypasses the shared barrier
- no second unrelated lock exists
- authoritative DB commit occurs inside the protected writer window
- embedding/indexing remains post-commit
- no embedding work is performed while holding the source-publication barrier
- cutover final proof/activation cannot miss a committed company write

Run/inspect the real DB-backed cutover race test using the real coordinator, not a mock.

## CV-15.5-003
Verify normal cmdb_ci_service ServiceNow sync now refreshes derived company service-profile knowledge.

Prove:
- cmdb_ci_service remains the authoritative ServiceNow mirror
- it is NOT added as a direct generic ServiceNow RAG document
- changed service rows advance the company document revision
- revision advancement is restart-safe with the source commit
- affected service-profile closure is correct
- consuming system/customer docs are included when their searchable text embeds changed service metadata
- failed post-commit indexing leaves persisted owed work
- a fresh process/reconciliation repairs it
- no full RAG rebuild is required
- ServiceNow remains GET-only

Run/inspect the end-to-end sync test:
source service changes -> mirror updates -> company profile owed/refreshes -> searchable text changes -> no direct servicenow/cmdb_ci_service document.

## Cross-cutting recovery
Verify from persisted state:
- authoritative revision
- indexed revision
- owed-work detection
- restart recovery
- delete recovery
- rollback recovery
- stale-worker rejection

Verify rollback to an older compatible generation exposes owed company freshness and reconciliation repairs it.

Verify a delete followed by missed hook/process restart still retires stale identities and repairs surviving related profiles.

## RAG regression
Independently verify:
- active generation is still correct
- document/chunk counts are coherent
- compatibility remains search-documents-v2 unless repo truth says otherwise
- embedding model remains intfloat/multilingual-e5-large-instruct
- dimension remains 1024
- no rebuild occurred solely for metadata freshness
- source kinds remain servicenow / whatsapp / company_knowledge / general_knowledge
- exact E5 query wrapper remains unchanged
- raw user query remains preserved
- document embeddings remain unprefixed
- fail-closed generation compatibility remains intact

## Source/API boundaries
Verify no remediation regression introduced:
- ServiceNow write path
- cloud_services
- local placeholder service
- create-service endpoint
- write access to general knowledge documents
- Phase 15.6/15.7/15.8/16/21 leakage

## Testing
Run focused remediation tests first:
- stale-worker freshness
- cutover race
- ServiceNow service sync -> profile refresh
- restart reconciliation
- rollback freshness
- delete recovery

Then run relevant regression tests.
Where practical, run the full PostgreSQL-backed backend suite using the repository's correct test DB environment.

Also run:
- ruff check .
- ruff format --check .
- git diff --check

Frontend need not be rerun if no frontend files changed, but independently verify that no frontend files changed.

## Findings
If anything remains open, report:
- ID
- severity P0/P1/P2/P3
- exact file/function
- failure mode
- why tests do/do not cover it
- minimum remediation direction

Reuse the original finding IDs if an original defect remains.

## Verdict
Use exactly one:
PASS — READY FOR PHASE 15.6
or
CORRECTIONS REQUIRED — DO NOT START PHASE 15.6

PASS requires CV-15.5-001, CV-15.5-002, and CV-15.5-003 all CLOSED and no new P0/P1/P2.

## Required report

# CLOUDVISION PHASE 15.5 REMEDIATION CODEX RE-REVIEW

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
- persisted revision evidence
- stale-worker evidence
- concurrency test evidence

## 4. CV-15.5-002
- status: CLOSED / OPEN
- shared barrier evidence
- write-entry-point coverage
- cutover race evidence

## 5. CV-15.5-003
- status: CLOSED / OPEN
- sync integration evidence
- derived profile refresh evidence
- restart/reconciliation evidence

## 6. FRESHNESS / RECOVERY
- authoritative revision
- indexed revision
- owed-work detection
- restart
- delete
- rollback
- stale-worker rule

## 7. RAG REGRESSION
- active generation
- document/chunk counts
- compatibility
- E5 contracts
- source taxonomy

## 8. SOURCE / API BOUNDARIES
- ServiceNow GET-only
- cmdb_ci_service authority
- no cloud_services
- no create-service path
- no later-phase leakage

## 9. FINDINGS
If none, state None.

## 10. TESTS
Exact commands and results.

## 11. REQUIRED REMEDIATIONS
If none, state None.

## 12. FINAL RECOMMENDATION
State whether Phase 15.6 may begin.

Do not edit, commit, or push anything during this review.
