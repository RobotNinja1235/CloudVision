# CLOUDVISION — PHASE 15 FINAL CHECKPOINT REMEDIATION IMPLEMENTATION CONTRACT

## Purpose
Close all findings from the final Codex Phase 15.6–15.8 checkpoint.

No Phase 16 work is allowed.

## Baseline
Expected baseline:
11524fbf94c184e28bb7a92de7b56d8a393376ae

Verify clean main and HEAD == origin/main before edits.

## P1 cursor defect
The current keyset cursor is correct only for a source second whose membership can no longer change.

Defect:
CloudVision may save an exact position (T, high_sys_id) while ServiceNow can later expose (T, lower_sys_id). That lower ID is then behind the exact cursor forever.

Mandatory property:
Do not exactify a timestamp second until it is safe to treat that second as closed.

Preserve strict (timestamp, sys_id) ordering for closed history.

Use conservative behavior only for the newest potentially-open boundary.

## Safe source boundary
Audit how sync_to is currently produced.

Preferred shape:
1. choose one run-level upper bound
2. convert it to a source-second-safe boundary
3. never persist an exact sys_id for the open/unsafe boundary
4. replay that boundary conservatively next cycle
5. once safely behind the boundary, drain and exactify normally

If a safety lag is needed, make it explicit/configured or derive it from source precision. Do not hide a magic number.

## Cursor state
Prefer preserving:
- exact cursor = timestamp + sys_id
- inexact cursor = timestamp + NULL sys_id

Use inexact state for unsealed boundaries if compatible with current model.

Avoid schema changes unless necessary.

## Query behavior
For closed exact cursor (T,S), preserve keyset semantics.

For inexact/open T, replay enough of T to guarantee late lower IDs cannot be skipped.

Tests must assert production encoded query output.

## Two-cycle late-arrival test
Mandatory:
- cycle 1 imports (T, ffff)
- between cycles source gains (T, aaaa)
- cycle 2 imports aaaa
- both rows durable
- no duplicate logical rows
- fresh service/session between cycles for restart proof

## AI source canonical payload
Audit the live source object.

Define one canonical serializable contract used by both live and replay.

Do not maintain two manual field lists.

Preserve all currently user-visible/routing/provenance fields.

## AI persistence
Reuse existing persisted JSON/metadata if it can represent the full payload safely.

Otherwise use the smallest additive migration.

Rules:
- no reset
- old rows remain readable
- historical sparse rows do not invent values
- new rows preserve full payload
- downgrade safe/truthful

## Replay equality test
Compare canonical live payload to reopened payload.

Use two answers with different, nonempty evidence.

Do not assert a reduced dictionary copied from current replay code.

## Frontend source fallback
If historical sparse evidence lacks a field:
- omit it or show honest unavailable state
- do not convert missing count to zero unless semantically correct

## Rolling ranges
last_week:
from = now - 7 days
to = now

last_month:
from = now - 30 days
to = now

Use the same captured now.

Do not day-align these presets.

## Stable clock snapshot
Prefer resolver functions accepting now explicitly.

At React/provider layer, capture one stable snapshot for one resolved request/range state.

Routine re-rendering must not alter query keys by milliseconds unless a semantic refresh occurs.

## DST tests
A rolling duration is an instant-duration contract.

Test around DST boundaries using existing timezone utilities.

## Atomicity test
Use actual transaction failure.

Pre-commit:
- source mutation not durable
- cursor not durable

Post-commit before derivative hook:
- source durable
- cursor durable
- fresh restart can reconcile derivatives

Use a fresh DB session for durability assertions.

## Knowledge Sources async test
Use Testing Library async primitives:
1. open dialog
2. assert loading state if exposed
3. resolve mocked request
4. await source rows with findBy/waitFor
5. assert final statuses

Add delayed-response coverage.
No sleeps.

## Regression suites
Re-run all Phase 15.7 cursor safety tests and Phase 15.8 AI session/source tests.

If AI persistence schema changes, run migration/API suites.

Run all dashboards using shared time range provider after range changes.

## Full validation
Backend:
- focused tests
- pytest -m "not integration"
- full PostgreSQL suite

Frontend:
- Vitest
- typecheck
- lint
- build

Quality:
- ruff check
- ruff format check
- git diff check
- migration/data dictionary checks if applicable

## No scope expansion
No:
- Phase 16
- Phase 21
- UI redesign
- new source integration
- ServiceNow writes
- RAG rebuild unless compatibility truly changes

## Acceptance
All three correctness findings and both P3 test-quality findings must be closed, committed, pushed, and ready for final narrow Codex re-review.
