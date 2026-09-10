# CLOUDVISION — PHASE 15 FINAL CHECKPOINT REMEDIATION

## Mode
IMPLEMENTATION / CORRECTION TASK

This task exists because the final independent Codex checkpoint for Phase 15.6–15.8 returned:

CORRECTIONS REQUIRED — DO NOT START PHASE 16

Do not start Phase 16 until this remediation is complete, committed, pushed, and independently re-reviewed.

## Repository
C:\VSCode Projects\CloudVision

## Accepted starting baseline
Expected HEAD:
11524fbf94c184e28bb7a92de7b56d8a393376ae

Before changing anything verify:
- repository root is correct
- branch is main
- HEAD == origin/main
- tracked worktree is clean
- current HEAD matches the expected baseline unless explicitly approved otherwise
- git diff --check is clean

Read completely:
docs/phases/15.8/PHASE_15_FINAL_CHECKPOINT_REMEDIATION_PROMPT.implementation.md

Treat both files as binding.

## Objective

Correct all five findings from the final Codex checkpoint without expanding scope.

Blocking findings:
1. CV-15.7-CP-001 — P1 — late same-second ServiceNow records can be permanently skipped
2. CV-15.8-CP-001 — P2 — reopened AI sources do not preserve the full live source contract
3. CV-15.6-CP-001 — P2 — last-week/month filters do not implement the specified rolling windows

Test-quality findings:
4. CV-15-TEST-001 — P3 — atomicity regression test does not actually exercise commit failure
5. CV-15-TEST-002 — P3 — Knowledge Sources test races asynchronous loading

Do not treat green full-suite results as proof that these findings are invalid.

# 1. CV-15.7-CP-001 — late same-second ServiceNow records

Reproduce first.

Required baseline failure:
- cycle 1 starts during source second T
- source contains a row with sys_updated_on=T and sys_id=ffff...
- sync commits it
- later, another row appears with the same sys_updated_on=T and sys_id=aaaa...
- cycle 2 runs
- current broken behavior skips the late row permanently

Use the real production cursor/query path, not a toy comparator.

Required invariant:
CloudVision must never persist an exact cursor inside a source second that is not proven closed.

A late row in the same second must remain discoverable even if its sys_id sorts before an earlier row already seen.

Preserve:
- compound (sys_updated_on, sys_id) ordering
- keyset pagination
- per-dataset cursors
- atomic mirror/cursor commit
- GET-only ServiceNow
- restart safety
- no global cursor
- no offset paging

Correctness direction:
Choose the smallest robust design after auditing current code.

A valid solution may combine:
- a closed/safe source-time upper boundary
- a conservative inexact boundary for the newest potentially-open second
- replay of that boundary second on the next cycle

Do not fix by:
- returning to sysparm_offset
- using only timestamp cursor
- blindly increasing overlap
- using wall-clock now as proof that a source second is sealed
- weakening the tie-breaker for genuinely closed history

Required tests:
- late lower-sys_id row in same second
- late higher-sys_id row
- no skip on cycle 2
- no logical duplicate
- eventual exactification once the second is safely closed
- replay idempotency
- restart between cycles
- per-dataset isolation
- no-change run still performs no source rewrites
- exact outgoing encoded-query assertions

# 2. CV-15.8-CP-001 — complete AI source replay

Failure:
Live answer source payload is richer than the reopened session payload.

Codex observed loss of fields including:
- title
- metadata
- timestamp
- document/chunk identifiers
- score
- structured value
- contributing count
- filters
- result details

The frontend also substitutes zero when contributing count is missing.

Required invariant:
For a persisted assistant message:
reopened_source_payload == original_live_source_payload

for every field needed by rendering, routing, provenance, structured evidence, and source identity.

Required design:
- audit canonical live source serialization first
- create/reuse one canonical source payload seam for live and replay
- do not maintain divergent manual projections
- persist every required field

If ai_message_sources cannot store the full payload:
- add the smallest additive migration
- preserve existing rows
- historical sparse rows must remain readable
- do not invent missing historical values
- do not reset DEVELOPMENT

Frontend:
Do not fabricate 0 for genuinely unavailable historical fields unless zero is semantically correct.

Required proof:
- one session
- two nonempty assistant answers
- different evidence per answer
- at least one record/document source with title + metadata + score
- at least one structured source with nonzero value + nonzero contributing_count + filters/details
- persist
- reopen via real session-detail/transcript path
- compare all canonical user-visible/source-routing fields

Also prove:
- source_kind preserved
- sources remain attached to correct assistant message
- no duplicate messages/sources
- no cross-message leakage

# 3. CV-15.6-CP-001 — rolling last-week / last-month windows

Required semantics:

last_week:
now - 7 days -> now

last_month:
now - 30 days -> now

Do not use:
- start-of-day
- tomorrow midnight
- previous calendar week
- previous calendar month

Stable clock requirement:
Use one stable clock snapshot per range resolution.

Do not call Date.now independently for from, to, query keys, and labels.

Required proof with injected/frozen now:
- normal date
- month boundary
- year boundary
- DST transition dates
- exactly 7 days
- exactly 30 days
- to == now
- no future interval included
- URL/query round-trip remains canonical
- ServiceNow links and dashboard API requests use the same resolved range

Update tests that currently encode the wrong tomorrow-midnight behavior.

# 4. CV-15-TEST-001 — real commit-atomicity test

The existing test simulates a later HTTP failure, not DB commit failure.

Add a real PostgreSQL-backed test proving:

Pre-commit failure:
- mirror row not durable
- cursor not durable

Post-commit interruption before derivative refresh:
- mirror row durable
- cursor durable
- derivative work recoverable after restart

Do not simulate this only with HTTP 500.

# 5. CV-15-TEST-002 — Knowledge Sources async race

Fix the flaky frontend test.

Requirements:
- await source rows independently
- explicitly test loading state
- explicitly test loaded state
- no synchronous getByText immediately after only waiting for the dialog
- no arbitrary sleeps
- preserve current popup behavior

# Preserve accepted contracts

Do not regress:
- ServiceNow GET-only
- compound cursor/keyset
- per-dataset isolation
- cmdb_ci_service authority/freshness
- source-publication barrier
- stale-worker protection
- RAG compatibility
- exact E5 wrapper
- raw question preservation
- company-over-general precedence
- problem=תקלות
- incident=טיקטים
- fallback תחזוקה
- no user-facing לא סווג
- no (חדשות)
- no raw Asia/Jerusalem
- accepted Changes visual parity
- AI title exactly AI
- no Phase 21 controls

# Scope boundaries

Do NOT:
- start Phase 16
- start Phase 21
- add ServiceNow writes
- add Grafana ingestion
- reset DEVELOPMENT
- rebuild RAG unless demonstrated compatibility need
- redesign Changes page
- change source-of-truth semantics
- hide failures

# Validation

Focused backend:
- new late-arrival cursor tests
- cursor restart/replay
- commit atomicity
- AI live/replay source equality
- sync cursor suite
- incremental sync suite
- ServiceNow read-only suite
- cmdb_ci_service freshness
- company publication/concurrency
- AI sessions/session continuation

Full backend:
- pytest -m "not integration"
- full PostgreSQL-backed suite using isolated test DB with DATABASE_URL and TEST_DATABASE_URL

Frontend:
- Vitest
- TypeScript
- ESLint
- production build
- specifically time-range, Changes, and KnowledgeSources tests

Other:
- ruff check .
- ruff format --check .
- migration tests if schema changes
- data dictionary if schema changes
- git diff --check

Do not claim tests not run.

# Commit / push

After all corrections pass:
1. inspect full diff
2. verify no Phase 16/21 leakage
3. verify ServiceNow still GET-only
4. verify DEVELOPMENT not reset
5. commit
6. push
7. confirm HEAD == origin/main
8. confirm tracked worktree clean

Suggested commit:
fix: close final phase 15 correctness gaps

# Required final report

# CLOUDVISION PHASE 15 FINAL CHECKPOINT REMEDIATION REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- branch
- worktree

## CV-15.7-CP-001
- reproduced baseline failure
- root cause
- closed-second/inexact-boundary design
- exact cursor/query behavior
- late-arrival proof
- restart/replay proof
- status: RESOLVED / OPEN

## CV-15.8-CP-001
- live source contract
- persistence design
- replay design
- historical sparse-row behavior
- two-answer parity proof
- status: RESOLVED / OPEN

## CV-15.6-CP-001
- rolling clock design
- 7-day semantics
- 30-day semantics
- stable snapshot
- URL/API/ServiceNow consistency
- status: RESOLVED / OPEN

## CV-15-TEST-001
- real pre-commit failure proof
- post-commit interruption proof
- status: RESOLVED / OPEN

## CV-15-TEST-002
- async loading test design
- flake proof
- status: RESOLVED / OPEN

## Preserved contracts
PASS/FAIL:
- ServiceNow GET-only
- compound cursor/keyset
- per-dataset isolation
- cmdb_ci_service freshness
- source-publication barrier
- RAG compatibility
- exact E5/raw-question contracts
- company/general precedence
- no user-facing לא סווג
- fallback תחזוקה
- accepted Changes visual parity
- no Phase 16
- no Phase 21
- no DEVELOPMENT reset
- no secrets exposed

## Migration
If any:
- file
- schema
- backfill
- DEVELOPMENT effect
Otherwise state None.

## Tests
Exact commands and exact results.

## Final status
End exactly:

CLOUDVISION PHASE 15 FINAL REMEDIATION COMPLETE — READY FOR CODEX RE-REVIEW
