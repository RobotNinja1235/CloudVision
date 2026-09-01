# CloudVision — PHASE_05_IMPLEMENTATION.md

## Phase 05 — Incremental 30-Minute ServiceNow Synchronization

This document defines the technical implementation expectations for the recurring ServiceNow synchronization engine.

The goal is not merely to run every 30 minutes. The goal is a synchronization process that cannot silently lose ServiceNow updates after downtime, failure, restart, overlap, or partial execution.

---

# 1. Runtime Architecture

Recommended:

```text
FastAPI process
    |
    +--> read-only status APIs
    |
PostgreSQL
    |
Scheduler process
    |
    +--> ServiceNowSyncService
            |
            +--> ServiceNow GET-only adapter
            +--> mirror upsert
            +--> source_records
            +--> change_state_history
            +--> sync_runs
            +--> sync_state
```

Do not run one scheduler per FastAPI worker.

---

# 2. Recommended Files

```text
backend/app/jobs/
├─ servicenow_sync.py
├─ servicenow_sync_scheduler.py
└─ __init__.py

backend/app/services/sync/
├─ __init__.py
├─ servicenow_sync.py
├─ locking.py
├─ audit.py
├─ watermark.py
├─ results.py
└─ freshness.py

backend/app/api/routes/
└─ sync.py

backend/app/schemas/
└─ sync.py

backend/tests/
├─ jobs/
│  ├─ test_servicenow_sync.py
│  └─ test_servicenow_sync_scheduler.py
├─ services/sync/
│  ├─ test_watermark.py
│  ├─ test_locking.py
│  ├─ test_servicenow_sync.py
│  └─ test_freshness.py
└─ integration/
   └─ test_incremental_servicenow_sync_postgres.py

docs/operations/
└─ SERVICENOW_INCREMENTAL_SYNC.md
```

Preserve existing conventions if they differ cleanly.

---

# 3. Scheduler Choice

Preferred:

```text
APScheduler
```

if compatible with the supported Python environment.

Do not add Redis/Celery/Kafka.

If APScheduler introduces version instability, a small dedicated loop is acceptable:

```text
run sync
sleep until next scheduled interval
repeat
```

provided:

- failures are isolated
- timing is explicit
- overlap lock remains authoritative
- shutdown is handled safely

Document the decision.

---

# 4. Dedicated Scheduler Command

Recommended:

```bash
python -m app.jobs.servicenow_sync_scheduler
```

Responsibilities:

1. load settings
2. configure logs
3. validate DB
4. optionally perform startup catch-up
5. schedule every 30 minutes
6. remain running
7. shut down cleanly

It must not be imported as a side effect of FastAPI startup.

---

# 5. Manual Command

Recommended:

```bash
python -m app.jobs.servicenow_sync --once
```

Optional:

```text
--table
--dry-run
```

Manual and scheduled execution must use the same service implementation.

---

# 6. Service Interface

Conceptually:

```python
class ServiceNowSyncService:
    def sync_all(self, *, dry_run: bool = False) -> SyncResult:
        ...

    def sync_table(
        self,
        source: ResolvedSourceTable,
        *,
        parent_run_id=None,
        sync_to=None,
        dry_run: bool = False,
    ) -> TableSyncResult:
        ...
```

Avoid global mutable state.

---

# 7. Result Types

Create typed result objects.

Recommended:

```text
SyncResult
- run_id
- started_at
- finished_at
- status
- table_results

TableSyncResult
- table
- status
- watermark_from
- query_from
- sync_to
- pages
- records_seen
- records_inserted
- records_updated
- records_unchanged
- records_stale
- transitions_recorded
- error_summary
```

These can feed CLI output, API responses, tests, and logs.

---

# 8. Shared Sync Boundary

Recommended cycle behavior:

```python
cycle_sync_to = clock.now()
```

Capture once per full ServiceNow cycle.

Use the same `cycle_sync_to` for all tables.

This gives one coherent source-time boundary.

Each table still has its own lower watermark.

---

# 9. Query Window

For a table:

```python
watermark_from = load_watermark(table)
query_from = watermark_from - overlap
sync_to = cycle_sync_to
```

Query:

```text
sys_updated_on >= query_from
AND
sys_updated_on <= sync_to
ORDERBYsys_updated_on
ORDERBYsys_id
```

Inclusive lower bound is safe because overlap and upsert are intentionally idempotent.

---

# 10. Missing Watermark

Create:

```text
SyncWatermarkMissingError
```

Do not default to:

- current time
- one hour ago
- Unix epoch

Error should clearly say the initial historical import must be completed first.

---

# 11. Watermark Repository

Create a small repository/service:

```python
get_watermark(source_name, source_table)
set_watermark(source_name, source_table, timestamp, run_id)
```

Do not manipulate `sync_state` ad hoc across multiple modules.

---

# 12. PostgreSQL Advisory Lock

Use a process-safe global lock.

Recommended:

```sql
SELECT pg_try_advisory_lock(:key);
SELECT pg_advisory_unlock(:key);
```

Use a deterministic fixed lock key.

Do not use Python built-in `hash()` because it is process-randomized.

The lock must live on one dedicated DB connection for the duration of the sync.

---

# 13. Lock Context

Conceptual:

```python
with servicenow_sync_lock(engine) as acquired:
    if not acquired:
        return SyncResult.already_running()
    return service.sync_all_locked()
```

Always release in `finally`.

A process crash closes the DB session and releases the advisory lock.

---

# 14. Scheduler Lock vs APScheduler `max_instances`

If APScheduler is used, configure:

```text
max_instances = 1
coalesce = true
```

but PostgreSQL advisory lock remains authoritative across processes.

---

# 15. Parent Run Audit

Create one parent:

```text
source_name = servicenow
run_type = incremental_sync
status = running
```

At completion:

```text
succeeded
partial
failed
```

Reuse Phase 04 audit infrastructure.

Do not create competing run-history models.

---

# 16. Per-Table Audit

For each table record:

- old watermark
- overlap-adjusted query start
- fixed sync upper bound
- page count
- source counts
- transition counts
- status
- sanitized error

If Phase 04 already introduced child runs, reuse them.

---

# 17. Processing Order

Default deterministic sequence:

```text
problems
changes
incidents
request_items
```

Resolve to actual internal tables.

Do not hard-code common ServiceNow names if discovery differs.

---

# 18. Page Processing

For each source page:

1. validate/convert incoming records
2. fetch existing mirror rows for incoming sys_ids
3. classify inserted/updated/unchanged/stale
4. detect change-state transitions
5. write transitions
6. batch upsert source-owned columns
7. batch upsert `source_records`
8. commit

Keep memory bounded to one page.

---

# 19. Existing Row Query

Use one SQL query per page.

For change table:

```sql
SELECT sys_id, sys_updated_on, state
FROM <change_table>
WHERE sys_id IN (...)
```

If exact same-timestamp field equality must be checked, load the additional source fields needed.

Do not SELECT per record.

---

# 20. Classification

## Inserted
No existing `sys_id`.

## Stale
Incoming `sys_updated_on` is older than DB.

## Unchanged
Timestamp/source values equivalent.

## Updated
Incoming is newer or a legitimate same-timestamp difference exists.

Only inserted/updated records require mirror upsert.

---

# 21. Out-of-Order Protection

Never allow an older source page/result to revert a newer mirrored record.

Rule:

```text
incoming.sys_updated_on < existing.sys_updated_on
=> stale, skip overwrite
```

No false state transition should be created.

---

# 22. State Transition Capture

For existing change records:

```text
previous_state = existing.state
new_state = incoming.state
```

When they differ and incoming source version is accepted:

Create:

```text
change_sys_id
previous_state
new_state
source_sys_updated_on
observed_at
sync_run_id
```

Do not calculate actual metrics yet.

---

# 23. Transition Deduplication

Overlap can return the same state-changing record again.

The second pass should see the DB already in the new state and create no new transition.

Also rely on database uniqueness.

Test both layers.

---

# 24. Initial Insert State

Preferred behavior:

- insert source state
- create no transition row because previous state is unknown

Do not fabricate:

```text
NULL -> Implement
```

unless project docs explicitly define this as a separate observation type.

---

# 25. Page Transaction

Within one page transaction:

```text
transition inserts
mirror upsert
source_records upsert
```

must succeed together.

If any fail, roll back the page.

Audit counters can be updated after successful commit.

---

# 26. Why Watermark Is Not Page-Level

A table sync from T1 to T2 may require 10 pages.

If pages 1–4 commit and page 5 fails:

```text
watermark stays T1
```

Next run repeats pages 1–4.

This is correct because replay is idempotent.

Do not update watermark after page 4.

---

# 27. Successful Table Finalization

Only after every page completes:

```text
BEGIN
mark table run succeeded
set watermark = sync_to
COMMIT
```

If this commit fails, old watermark remains authoritative.

---

# 28. Failure Isolation

Classify errors.

## Global
- authentication
- base URL/DNS
- globally invalid source config

Stop cycle.

## Table-specific
- one-table schema mismatch
- one-table conversion failure

Mark that table failed and continue other independent tables when safe.

---

# 29. Parent Final Status

```text
all success -> succeeded
some success + some failure -> partial
all fail -> failed
```

Lock-not-acquired may return:

```text
already_running/skipped
```

without being considered a source failure.

---

# 30. Scheduler Settings

Backend settings:

```text
SERVICENOW_SYNC_INTERVAL_MINUTES=30
SERVICENOW_SYNC_OVERLAP_SECONDS=300
SERVICENOW_SYNC_RUN_ON_START=true
SERVICENOW_SYNC_STALE_AFTER_MINUTES=90
```

Validate positive/non-negative ranges.

---

# 31. Startup Catch-Up

If enabled:

```text
scheduler starts
-> immediate one-shot sync
-> regular interval schedule
```

This reduces stale time after downtime.

If immediate sync fails due to a temporary source error:

- log
- remain running
- retry on next schedule

---

# 32. Shutdown

Handle clean stop.

If a run is active:

- do not start another
- close scheduler safely
- DB connection closure releases advisory lock

Do not overengineer long graceful shutdown semantics.

---

# 33. Sync Status API

Add:

```text
GET /api/sync/servicenow/status
```

Suggested data:

```json
{
  "source": "servicenow",
  "last_run": {
    "status": "succeeded",
    "started_at": "...",
    "finished_at": "..."
  },
  "tables": [
    {
      "logical_dataset": "changes",
      "source_table": "...",
      "last_successful_watermark": "...",
      "freshness": "fresh"
    }
  ]
}
```

Only persisted DB state is required.

---

# 34. Freshness Calculation

Inject a clock.

Example default categories:

```text
<= 45 minutes  -> fresh
<= 90 minutes  -> delayed
> 90 minutes   -> stale
null           -> never_synced
```

Thresholds may be configurable.

Do not conflate freshness with API health.

---

# 35. Keep `/api/health` Independent

The DB/API may be healthy while ServiceNow is temporarily unreachable.

Therefore:

```text
/api/health
```

continues to report application/database availability.

ServiceNow state is exposed through sync status.

---

# 36. No Sync Trigger API

Do not add an unauthenticated write endpoint to trigger synchronization.

Until authentication/RBAC exists:

```text
manual sync = CLI
```

---

# 37. Retry Behavior

Reuse Phase 02 HTTP retry policy.

Do not add another conflicting retry implementation inside sync service.

On retry exhaustion:

- table/global failure
- watermark unchanged
- next scheduled cycle naturally catches up

---

# 38. Rate Limit

For 429:

- honor Retry-After where possible
- bounded attempts
- no busy loop

---

# 39. Schema Drift

If required source fields disappear:

Raise a clear schema mismatch.

Audit:

```text
failed
```

Recommendation:

```text
rerun ServiceNow schema discovery
```

Do not alter schema automatically.

---

# 40. Source Record Reuse

Reuse Phase 04 source-record batch upsert.

Do not create a duplicate implementation.

---

# 41. Conversion Reuse

Reuse the Phase 04 deterministic ServiceNow-to-database conversion functions.

The incremental sync should not have a different parsing interpretation from historical import.

---

# 42. Test Clock

Provide deterministic current time to:

- cycle upper boundary
- overlap window
- observed_at
- freshness

A small callable/protocol is enough.

---

# 43. Scheduler Tests

Do not sleep for real 30-minute intervals.

Test configuration and callback registration.

Verify:

- interval = configured 30
- immediate run behavior
- exceptions do not kill scheduling wrapper
- FastAPI app import does not start scheduler

---

# 44. Lock Integration Test

Real PostgreSQL:

1. connection A gets advisory lock
2. connection B cannot get it
3. B returns already-running result
4. A releases
5. B can then acquire

---

# 45. Basic Sync Integration Test

Baseline:

```text
watermark = T1
change row state = Implement
```

Incoming through T2:

```text
same change -> Closed
new incident
```

Expected:

- change source fields update
- one transition recorded
- incident inserted
- source_records registered
- table watermarks advance to T2

---

# 46. Overlap Replay Test

After successful run:

Next run's overlap returns same records.

Expected:

- row count unchanged
- no duplicate source_record
- no duplicate transition
- unchanged counter reflects replay
- watermark advances to new upper boundary

---

# 47. Failed Page Test

Page 1 commits.

Page 2 fails.

Expected:

- table run failed
- old watermark retained
- page 1 data may remain
- next run replays safely

---

# 48. Stale Record Test

DB source timestamp newer than incoming.

Expected:

- no overwrite
- no transition
- stale count increment

---

# 49. Partial Cycle Test

```text
problems success
changes success
incidents fail
request_items success
```

Expected:

- three watermarks advance
- incident watermark remains old
- parent partial

---

# 50. Auth Failure Test

401 on first source request.

Expected:

- cycle stops
- credentials absent from logs/errors
- no later tables contacted
- no unsafe watermark movement

---

# 51. Status API Tests

Test:

- no previous sync
- successful sync
- partial sync
- fresh/delayed/stale
- sanitized error summary

---

# 52. Migration Needs

Avoid new migration unless existing schema lacks essential audit/parent fields or indexes.

If needed, create one focused Phase 05 Alembic revision.

Do not redesign Phase 03.

---

# 53. Index Review

Ensure appropriate indexes for:

```text
<mirror>.sys_updated_on
sync_state(source_name, source_table)
sync_runs(source_name, started_at)
change_state_history(change_sys_id, source_sys_updated_on)
```

---

# 54. Operations Documentation

Create:

```text
docs/operations/SERVICENOW_INCREMENTAL_SYNC.md
```

Include:

- architecture
- starting scheduler
- one-shot manual sync
- watermark
- overlap
- fixed upper bound
- advisory lock
- failure/recovery
- partial sync
- freshness/status
- restarting after downtime

---

# 55. README

Add commands for PowerShell and Linux/macOS.

Example PowerShell:

```powershell
cd backend
.venv\Scripts\python -m app.jobs.servicenow_sync --once
.venv\Scripts\python -m app.jobs.servicenow_sync_scheduler
```

State clearly:

```text
Initial historical import must complete before incremental synchronization.
```

---

# 56. Security Verification

Confirm:

- ServiceNow client is still GET-only
- no Authorization/password logs
- status API contains no secrets
- no frontend source-system credentials
- no unauthenticated sync trigger endpoint
- scheduler configuration contains no secrets

---

# 57. Closed Network

Any new scheduler dependency must be added to the Python lock file and future wheelhouse workflow.

No cloud scheduler/service dependency.

---

# 58. Phase Boundary

Do not calculate the actual activity metrics yet.

Phase 05 only captures the reliable transition history that Phase 06 needs.

Do not populate:

```text
date_start_actual_db
date_end_actual_db
duration_actual_db
unused_percent_actual_db
exceeded_percent_actual_db
duration_delay_db
```

from state changes in this phase.

---

# 59. Acceptance Matrix

| Area | Requirement | Expected |
|---|---|---|
| Scheduler | Separate process | Yes |
| Scheduler | 30-minute default | Yes |
| Sync | Manual command | Yes |
| Sync | Persisted watermark | Yes |
| Sync | Safety overlap | Yes |
| Sync | Fixed upper boundary | Yes |
| DB | Idempotent upsert | Yes |
| DB | Local fields preserved | Yes |
| History | State transition capture | Yes |
| History | Replay dedupe | Yes |
| Concurrency | PostgreSQL lock | Yes |
| Failure | No watermark on failure | Yes |
| Recovery | Automatic catch-up | Yes |
| Partial | Per-table safety | Yes |
| API | Read-only status | Yes |
| Security | GET-only ServiceNow | Yes |
| Tests | PostgreSQL integration | Pass |
| Scope | Actual metrics | Deferred |

---

# 60. Completion Report

Claude Code must return:

```markdown
## Phase 05 completed

### Implemented
...

### Scheduler design
...

### Watermark strategy
...

### Safety overlap
...

### Locking / overlap prevention
...

### State transition capture
...

### Sync status API
...

### Failure recovery
...

### Tests
...

### Documentation
...

### Deferred to Phase 06
...

### Blockers / assumptions
...
```

---

# 61. Definition of Done

Phase 05 is accepted when missed schedules cannot create data gaps and replay cannot create duplicates.

The next phase is:

**Phase 06 — Change State History and Actual Timing Metrics**

---

## Superseded in part by the ChangeForge amendment

This phase remains **historically FINAL**. Specific Change-related contracts in
it are superseded by the accepted ChangeForge amendment:

[`docs/phases/fixservicenow/fixservicenow.implementation.md`](../fixservicenow/fixservicenow.implementation.md)

ChangeForge is **accepted and implemented**; its controlled cutover has not
been run against any environment. What it changes for this phase is listed in
the amendment matrix in `docs/PHASES.md`. Everything
here that ChangeForge does not name remains in force, and Incident, Problem and
Request Item behaviour is unaffected except where a shared structure was
refactored to leave them intact.
