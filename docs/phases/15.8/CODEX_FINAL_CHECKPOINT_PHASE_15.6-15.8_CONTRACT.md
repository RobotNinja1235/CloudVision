# CLOUDVISION — FINAL CODEX CHECKPOINT CONTRACT FOR PHASE 15.6–15.8

## Purpose
This contract defines the final independent acceptance gate before Phase 16.

Earlier Codex checkpoints deeply reviewed Phase 15.1–15.5.

This checkpoint focuses on:
- regressions introduced by 15.6–15.8
- ServiceNow cursor/watermark correctness
- import-graph safety
- integration closure
- AI source replay correctness
- test quality

## Baseline
Expected HEAD:
`11524fbf94c184e28bb7a92de7b56d8a393376ae`

Codex must verify actual repository state first.

## Read-only rule
No code/test/migration edits, commits, pushes, DEVELOPMENT reset, ServiceNow mutation, or Phase 16 work.

Read-only DEVELOPMENT inspection and isolated test-DB execution are allowed.

## Cursor invariant
For one dataset, persisted progress is a strict source-order position.

Canonical ordering:
`(sys_updated_on, sys_id)`

Cursor may be exact or conservatively inexact.

It must never claim a source position not fully committed.

## Same-timestamp invariant
When multiple records share `sys_updated_on`, none may be skipped.

Replay is acceptable.
Skip is not.

## Transaction invariant
Mirror writes and cursor advancement are one authoritative transaction.

If commit fails, neither becomes durable.

Derivative indexing/classification may run post-commit and must remain recoverable.

## Pagination invariant
Incremental sync must be keyset-based.

Offset-based walking over a live changing table is not acceptable.

## Time invariant
ServiceNow timestamps must be interpreted deterministically.

Machine-local timezone must not affect ordering.

## GET-only invariant
Allowed:
- GET

Forbidden:
- POST
- PUT
- PATCH
- DELETE

## cmdb_ci_service invariant
`cmdb_ci_service` remains authoritative, mirrored/read-only, and not a direct generic ServiceNow RAG document.

Committed source changes must leave persisted state sufficient for restart recovery of company-profile refresh.

## Publication invariant
Accepted company publication behavior remains:
- stale revision rejected
- equal revision + different content rejected
- equal revision + same content idempotent
- newer revision eligible
- one shared source-publication barrier
- embedding outside authoritative write transaction
- targeted/full materialization equivalent for same DB state

## AI replay invariant
For a persisted assistant answer:
`reopened_message_sources == original_message_sources`

for all user-visible/source-routing fields including `source_kind`.

Sources from one assistant message must not appear under another.

## Change category invariant
User-facing effective Change category never exposes `לא סווג`.

Fallback:
`תחזוקה`

Provenance remains separate.

## RAG invariant
Later phases must not regress:
- raw user question preservation
- exact E5 query wrapper
- unprefixed document embeddings
- fail-closed compatibility
- accepted source taxonomy
- company-over-general precedence

## Test-quality invariant
A passing test is insufficient if it does not prove the contract.

Detect:
- expected values imported from same constant under test
- empty fixtures causing trivial success
- import-cycle tests after modules are loaded
- mocks differing from production query path
- assertions ignoring durable cursor/source state
- fixtures impossible in production

## Security invariant
No:
- committed credentials
- logged auth headers
- readiness secret exposure
- credential-bearing links
- ServiceNow writes
- Grafana ingestion
- Phase 16/21 leakage

## Acceptance bar
`PASS — PHASE 15 CLOSED, READY FOR PHASE 16`

requires:
- no P0
- no P1
- no P2
- cursor model proven safe
- import graph proven safe
- replay source parity proven
- accepted 15.1–15.5 contracts preserved
- full validation green

Otherwise:
`CORRECTIONS REQUIRED — DO NOT START PHASE 16`
