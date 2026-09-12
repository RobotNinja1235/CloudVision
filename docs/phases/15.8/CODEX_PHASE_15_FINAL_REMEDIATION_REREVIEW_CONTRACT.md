# CLOUDVISION — CODEX FINAL REMEDIATION RE-REVIEW CONTRACT

## Purpose
This is a narrow final acceptance contract for the five findings from the Phase 15 final checkpoint.

Expected HEAD:
`796a1bb172ee9e11d330272f23edc46e635aa481`

No full historical re-review is required.

## Read-only
Codex must not:
- edit code
- edit tests
- modify migrations
- reset DEVELOPMENT
- mutate ServiceNow
- commit
- push
- start Phase 16/21

Isolated test DB execution and read-only DEVELOPMENT inspection are allowed.

## Finding 1 — cursor
A source second may only be persisted with an exact sys_id tie-breaker once that second is safely closed.

A later row with the same timestamp and a lower sys_id must remain discoverable.

Replay is acceptable.
Permanent skip is not.

Keyset pagination and compound ordering remain mandatory.

## Finding 2 — AI replay
Newly persisted live source payload and reopened source payload must be canonically equivalent for all rendering/routing/provenance fields.

Sources must remain message-local.

Historical sparse rows must not fabricate missing values.

## Finding 3 — rolling time
`last_week` means exactly:
`now - 7 days -> now`

`last_month` means exactly:
`now - 30 days -> now`

One stable `now` must define both ends.

Routine re-render must not move the range.

## Finding 4 — atomicity test
The committed regression guard must fail if mirror writes and cursor advancement are split into separate durable transactions.

Durability must be checked from a fresh DB connection/session.

## Finding 5 — async popup test
The test must explicitly handle loading and loaded states and remain deterministic under delayed responses.

No sleeps.

## Surrounding invariants
Must remain intact:
- ServiceNow GET-only
- compound cursor/keyset
- dataset isolation
- cmdb_ci_service freshness
- source-publication barrier
- RAG compatibility
- E5/raw question semantics
- fallback `תחזוקה`
- no user-facing `לא סווג`
- no Phase 16/21 leakage
- no DEVELOPMENT reset
- no secret exposure

## Acceptance
PASS only if:
- CV-15.7-CP-001 CLOSED
- CV-15.8-CP-001 CLOSED
- CV-15.6-CP-001 CLOSED
- CV-15-TEST-001 CLOSED
- CV-15-TEST-002 CLOSED
- no new P0/P1/P2 findings

Final PASS wording:
`PASS — PHASE 15 CLOSED, READY FOR PHASE 16`

Otherwise:
`CORRECTIONS REQUIRED — DO NOT START PHASE 16`
