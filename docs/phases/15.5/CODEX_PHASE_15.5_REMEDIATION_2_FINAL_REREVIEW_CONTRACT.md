# CLOUDVISION — PHASE 15.5 REMEDIATION 2 FINAL CODEX RE-REVIEW CONTRACT

## Purpose
This is the final independent acceptance gate before Phase 15.6.

The first remediation closed:
- stale-worker ordering
- source-publication barrier integration

The second remediation claims to close:
- dependency-aware revision propagation for ServiceNow service changes
- targeted/full service-profile materialization inconsistency

Codex must independently verify both.

## Baseline
Expected HEAD:
8fe71258e0824a69506e411cf0e77ff7ff2edb34

Claude's remediation report is context only, not proof.

## Read-only
No code/doc edits, migrations, commits, pushes, destructive DEVELOPMENT actions, or ServiceNow mutations. Read-only DEVELOPMENT queries and isolated test-database execution are allowed.

## Canonical materialization invariant
For same committed DB state and same company document identity:
targeted_materialization == full_materialization
for text, document hash, and semantically relevant metadata.

Target filtering may restrict returned documents, never reference data required to render them.

## Dependency freshness invariant
If service B changes and service A's rendered profile contains B's identity/name through a direct dependency relation, A's authoritative company revision must advance.

Same applies in reverse direction if A renders reverse dependents.

No transitive recursion is required unless transitive facts are rendered.

## Revision/refresh closure invariant
For searchable company knowledge:
content-changing closure <= revision-advance closure <= refresh-target closure.

A harmless refresh superset is acceptable. Omitting a content-changing document from revision advancement is not.

## Restart invariant
A source-service transaction may commit and process may die before refresh. Persisted revisions must still expose owed work to a fresh process.

## Equal-revision invariant
Keep:
- lower revision rejected
- equal revision + different content rejected
- equal revision + same content idempotent
- higher revision eligible

Do not weaken this.

## Publication barrier invariant
All searchable CloudVision-owned writes remain enrolled in the same shared source-publication coordinator used by cutover. Embedding remains post-commit.

## Repair invariant
Migration 0022_dependency_revision_repair must make already-polluted dependency-connected service profiles eligible for canonical republishing by advancing authoritative revisions.

It must not reset DEVELOPMENT, rebuild whole RAG corpus, touch unrelated profiles unnecessarily, or require a compatibility bump merely to bypass equality protection.

## ServiceNow invariant
cmdb_ci_service remains:
- authoritative service catalog
- mirrored/read-only source
- GET-only transport
- not a direct generic ServiceNow RAG document

## Acceptance bar
PASS — READY FOR PHASE 15.6 requires:
- CV-15.5-001 CLOSED
- CV-15.5-002 CLOSED
- CV-15.5-003 CLOSED
- CV-15.5-RR-001 CLOSED
- no new P0/P1/P2
- RAG contracts preserved
- ServiceNow/source authority preserved
- no later-phase leakage

Otherwise:
CORRECTIONS REQUIRED — DO NOT START PHASE 15.6
