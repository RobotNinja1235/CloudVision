# CLOUDVISION — PHASE 15.5 REMEDIATION CODEX RE-REVIEW CONTRACT

## Purpose
This is the narrow independent acceptance re-review after the Phase 15.5 freshness/concurrency remediation.

The previous checkpoint found three P1 defects:
- stale company-knowledge publisher regression
- company writes outside the shared source-publication barrier
- cmdb_ci_service changes not refreshing derived service-profile documents

Expected HEAD:
e4bab1aa6ccb5a034bca7a4babcbee81165984fa

The remediation report is context only, not proof.

## Read-only
Codex must not edit code/docs, create migrations, commit, push, run destructive DB operations, or mutate ServiceNow. Read-only DB queries and isolated test-database tests are allowed.

## Monotonic freshness invariant
For each company search-document identity:
authoritative_revision > indexed_revision means work is owed.

Incoming revision < indexed revision must be rejected.
Equal revision with different content must not replace the current document.
Equal revision with identical content may be an idempotent no-op.

## Snapshot invariant
A worker must not build old text and later stamp it with a newer revision. Verify where revision is captured relative to loading/building the document and whether transaction/snapshot semantics truly bind content to the claimed revision.

## Shared publication invariant
All company authoritative writes that affect searchable company knowledge must join the same source-publication coordination domain as ServiceNow/WhatsApp and generation cutover.

Cutover's final proof must be exclusive against those commits.
Embedding/indexing remains post-commit and must not hold the source-publication lock.

## Complete write-entry coverage
Audit all company write paths:
- customer create/update/delete
- system create/update/delete
- system-service add/update/delete
- dependency add/delete
- service-knowledge upsert

Each must join publication coordination and advance the correct document-revision closure.

## ServiceNow service-profile invariant
cmdb_ci_service remains a ServiceNow mirror/source table, not a direct RAG document.

A normal mirror change to searchable service facts must make affected company profile documents owed and refresh them incrementally.

The design must survive:
mirror commit -> process dies before refresh

without permanent staleness.

## Closure correctness
Check whether revisions/refreshes cover all documents whose text changes.

Examples:
- service rename can affect service profile, consuming system profiles, and customer profiles
- customer rename can affect customer, systems, and consuming service profiles
- dependency changes can affect both outgoing and reverse dependency profiles

The revision closure and refresh closure must agree.

## Rollback invariant
If an older compatible generation becomes active again, its lower indexed revisions must remain detectable against authoritative revisions. Rollback must not reset authoritative revision history merely to look fresh.

## Delete invariant
Deleted identities may lose their revision rows only if reverse reconciliation can deterministically retire stale search identities from persisted live-source state after a missed hook/crash.

## ServiceNow GET-only
The remediation must not add any ServiceNow mutation path. Verify structurally and through transport tests.

## Compatibility
Adding metadata/revision ordering alone should not require an embedding/query/chunking compatibility bump. If generation 5 remains active, verify this is valid and the backfill did not falsely mark stale documents fresh.

## Severity
P0: source mutation/security/destructive corruption.
P1: stale company truth can be served indefinitely, stale worker can overwrite newer truth, or cutover can permanently omit committed truth.
P2: important recoverability/integrity defect blocking Phase 15.6.
P3: minor non-blocking issue.

## Acceptance
PASS — READY FOR PHASE 15.6 requires:
- CV-15.5-001 CLOSED
- CV-15.5-002 CLOSED
- CV-15.5-003 CLOSED
- no new P0/P1/P2
- ServiceNow GET-only intact
- RAG contracts intact
- cmdb_ci_service authority intact
- no later-phase leakage

Otherwise:
CORRECTIONS REQUIRED — DO NOT START PHASE 15.6
