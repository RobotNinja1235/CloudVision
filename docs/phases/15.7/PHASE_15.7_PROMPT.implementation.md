# CLOUDVISION — PHASE 15.7 IMPLEMENTATION SPECIFICATION

## 1. Purpose

Phase 15.7 hardens and optimizes the ServiceNow incremental cursor.

The architectural goal is:

**process every committed source record exactly once logically, while allowing safe replay physically.**

The mirror is idempotent.

The cursor must never skip a valid record.

---

## 2. Baseline

Expected starting HEAD:

`5056abba5c25842f2e86ca84a1ef7f06ba3868fe`

Before edits:

```powershell
cd "C:\VSCode Projects\CloudVision"
git branch --show-current
git rev-parse HEAD
git rev-parse origin/main
git status --short
git diff --check
```

Require:

- `main`
- `HEAD == origin/main`
- tracked worktree clean

---

## 3. Audit first

Inspect actual code before changing architecture.

At minimum locate:

- dataset registry
- ServiceNow client/query builder
- historical importer
- incremental sync service/job
- sync scheduler
- sync run persistence
- watermark persistence
- timestamp parser/serializer
- source-publication coordinator
- post-commit search refresh
- `cmdb_ci_service` company-profile revision marking
- ChangeForge follow-up work
- related tests

Document current cursor semantics before replacing them.

---

## 4. Cursor identity

A safe cursor should be a strict total ordering over source rows.

Preferred:

```text
(sys_updated_on, sys_id)
```

Assumptions to verify:

- every mirrored dataset includes `sys_id`
- every mirrored dataset includes `sys_updated_on`
- `sys_id` is stable and unique
- lexical ordering is deterministic for ServiceNow sys_ids

Do not assume without checking discovery contracts/tests.

---

## 5. Cursor comparison

Define one canonical comparator.

Conceptually:

```text
A < B if:
  A.sys_updated_on < B.sys_updated_on
  OR
  A.sys_updated_on == B.sys_updated_on
  AND A.sys_id < B.sys_id
```

Use the same semantics for:

- persisted cursor
- ServiceNow query
- in-memory ordering validation
- tests

Do not let Python, SQL, and ServiceNow use subtly different ordering.

---

## 6. ServiceNow encoded query

Build deterministic incremental query semantics.

Conceptual predicate after cursor `(T, S)`:

```text
sys_updated_on > T
OR
(sys_updated_on = T AND sys_id > S)
```

and order:

```text
ORDERBYsys_updated_on
ORDERBYsys_id
```

Use the actual ServiceNow Table API encoded-query/order parameters supported by the existing client.

Test the exact outgoing query string/parameters.

Escaping/encoding must be correct.

---

## 7. Pagination

Page size remains bounded by existing configuration.

For each fetched page:

- validate source rows are in nondecreasing compound order
- derive candidate next cursor from the last successfully persisted row
- never advance from an empty/invalid row
- final short page terminates normally
- empty page terminates normally

Do not derive cursor from response metadata alone if row order is the actual authority.

---

## 8. Duplicate/replay safety

A page/boundary may be replayed because of:

- crash before commit
- retry
- network timeout ambiguity

Mirror upsert must remain idempotent.

A replay must not:

- duplicate source rows
- duplicate downstream knowledge identities
- incorrectly increment derived revisions when source content did not change, unless accepted harmless touch semantics apply

Prefer detecting actual writable/changed rows where existing sync architecture already does.

---

## 9. Cursor persistence

Reuse existing per-dataset state if possible.

If current schema has only a timestamp:

### Option A
Add `watermark_sys_id` (or repository-consistent name) next to existing timestamp.

### Option B
Persist a structured compound cursor in existing metadata if strongly typed and indexed enough for current usage.

Prefer explicit columns if they improve correctness/observability and match repository style.

Do not create a second competing sync-state table.

---

## 10. Backfill

For an existing timestamp-only cursor:

A naive backfill of `sys_id = MAX` could skip rows sharing that timestamp that were never processed.

A naive `sys_id = MIN` may replay the entire boundary.

Choose the conservative safe approach.

A valid conservative strategy may intentionally replay all rows at the stored timestamp once.

For example, represent the migrated cursor so the next query includes the whole timestamp boundary.

Because mirror writes are idempotent, replay is safer than skip.

Document the exact rule.

---

## 11. No-baseline behavior

Incremental sync without a valid baseline must continue to fail closed.

The historical importer establishes baseline state.

Do not silently start from the beginning of time in the incremental job.

Do not infer baseline from local MAX(sys_updated_on) unless the accepted architecture explicitly proves this is equivalent.

---

## 12. Timestamp parser

Centralize parsing.

Test:

- normal ServiceNow timestamp
- fractional seconds if source can emit them
- missing/null invalid values
- malformed values

Do not let different datasets use different parsing functions.

---

## 13. Timezone semantics

Determine the existing ServiceNow timestamp contract from current code/docs.

Then enforce one interpretation.

If wire timestamps are semantically UTC:
- attach/normalize UTC deliberately

If they are semantically instance timezone:
- convert deterministically using explicit configured source timezone

Do not use machine-local timezone.

Do not call `datetime.now()` to reinterpret source order.

Store/compare in a canonical timezone-aware form where schema supports it.

---

## 14. Query serialization

When serializing cursor timestamp back into the ServiceNow query:

- preserve sufficient precision
- use the exact format ServiceNow expects
- do not round/truncate in a way that changes ordering
- pair with the sys_id tie-breaker

Round-trip tests are mandatory:

```text
wire -> internal -> query
```

must preserve boundary meaning.

---

## 15. Authoritative page transaction

The source page transaction should conceptually be:

```text
source-publication writer participation
    ↓
mirror upserts
    ↓
derived company revision marks / other authoritative local source bookkeeping
    ↓
cursor update
    ↓
commit
```

Everything above commits together.

Do not commit cursor separately after mirror rows.

---

## 16. Network fetch boundary

Fetch ServiceNow page **before** taking the transaction-scoped source publication lock where possible.

Do not hold DB advisory/source barrier while waiting on external HTTP.

If current code architecture differs, preserve correctness and avoid expanding lock duration.

---

## 17. Post-commit derivative work

After authoritative commit:

- search refresh
- company-profile refresh
- classifier follow-up
- other derivative reconciliation

may run.

If they fail:

- cursor remains advanced because source mirror data is committed
- persisted source state/revisions must make derivative work recoverable

Do not roll back cursor because embedding backend is unavailable.

---

## 18. `cmdb_ci_service`

When a service page contains source changes:

Within the authoritative transaction:

- mirror row updates
- complete company-document revision closure advances
- dataset cursor advances

After commit:

- affected company profiles refresh

A process crash after commit must leave outstanding company knowledge detectable.

Re-run Phase 15.5 dependency freshness tests.

---

## 19. ChangeForge

Audit whether `change_request` source updates trigger classifier state.

Watermark optimization must not skip records that classification depends on.

Do not make source cursor dependent on classifier success.

Re-run relevant classification freshness/cadence tests.

---

## 20. Per-dataset isolation

Persist cursor keyed to dataset/table identity.

Test:

- incident advances
- problem fails
- incident cursor remains committed
- problem cursor remains unchanged

Do not use one global maximum timestamp.

---

## 21. Sync-run status

A sync attempt should have explicit success/failure.

Status consumers should use latest successful run when that is the accepted API contract.

If cursor state and sync_runs disagree because of a crash, transaction boundaries should prevent false success.

Audit and test.

---

## 22. Crash matrix

Test or reason explicitly:

### Crash before fetch
No state change.

### Crash after fetch before DB transaction
No state change.

### Crash during DB transaction
Rollback mirror/cursor together.

### Crash after commit before refresh
Mirror + cursor committed; derivative owed work remains detectable.

### Crash after refresh
Normal success.

---

## 23. Same-timestamp matrix

Build a fixture with several rows:

```text
T, sys_id A
T, sys_id B
T, sys_id C
T+1, sys_id D
```

Test cursors:

- before A
- exactly A
- exactly B
- exactly C
- after C

No row skipped, no row duplicated logically.

---

## 24. Cursor record deletion

The row whose sys_id appears in persisted cursor may later be deleted from ServiceNow.

The next query must still work because cursor is a value boundary, not a reference lookup.

Test this explicitly.

---

## 25. Empty/no-change optimization

A no-change run should issue the minimum expected reads:

- query after persisted cursor
- receive no rows
- no mirror writes
- no revision touches
- no embeddings
- no cursor drift

Report the behavior.

---

## 26. Performance observability

Use safe logs/metrics already available.

Useful fields:

- dataset
- rows fetched
- rows inserted/updated/unchanged
- old cursor timestamp
- new cursor timestamp
- page count
- duration

Do NOT log credentials or auth headers.

If logging sys_id cursor, ensure that is acceptable as non-secret source metadata under current logging conventions.

---

## 27. Migration

If schema changes, use additive Alembic migration.

Requirements:

- no reset
- safe conservative backfill
- downgrade behavior explicit
- migration tests
- data dictionary update

If downgrade would lose tie-breaker precision, document that downgrade re-enters timestamp-boundary replay mode rather than silently claiming exact cursor preservation.

---

## 28. Existing DEVELOPMENT state

Inspect current sync cursor state read-only before migration.

After migration:

- verify all datasets have valid cursor representation
- do not run destructive historical import
- do not reset existing mirror tables

A one-time conservative boundary replay after migration is acceptable if required for safety.

Report rows replayed/changed if executed.

---

## 29. Scheduler

Preserve scheduler separation from FastAPI.

Do not add in-process FastAPI scheduler.

The scheduler remains a separate process/job.

Ensure it uses the new cursor model through the shared sync service.

---

## 30. API/UI

Expected frontend changes: none.

The Phase 15.6 visual redesign should remain untouched.

If `/api/knowledge/sources` or another status endpoint must expose a more precise timestamp, keep response compatibility where practical and do not expose raw internal cursor sys_id unless useful and safe.

---

## 31. Tests

Add focused tests around:

- cursor comparator
- query generation
- timestamp round-trip
- tie boundaries
- replay
- transaction rollback
- restart
- per-dataset isolation
- cmdb profile refresh
- status semantics

Prefer real PostgreSQL-backed tests for transaction/cursor persistence.

Use mocked/read-only ServiceNow transport for remote pages.

No live ServiceNow mutation.

---

## 32. Full validation

Run:

```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
```

Then full isolated PostgreSQL suite with both DB environment variables.

Also:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

If migration:
- migration tests
- data dictionary

Repository:

```powershell
git diff --check
```

---

## 33. Acceptance bar

Phase 15.7 passes only if:

- compound cursor cannot skip same-timestamp rows
- cursor/mirror transaction is atomic
- restart is deterministic
- no-baseline behavior remains fail-closed
- per-dataset cursors are isolated
- timezone conversion is explicit and deterministic
- `cmdb_ci_service` derived freshness remains correct
- ServiceNow remains GET-only
- no RAG compatibility changes
- full backend regression is green

---

## 34. Final report

Use the exact report format required by the Phase 15.7 prompt.

End exactly:

`CLOUDVISION PHASE 15.7 COMPLETE — SERVICENOW WATERMARKS HARDENED`
