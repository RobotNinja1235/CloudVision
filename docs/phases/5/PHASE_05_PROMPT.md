# CloudVision — PHASE_05_PROMPT.md

## Phase 05 — Incremental 30-Minute ServiceNow Synchronization

You are implementing **Phase 05 only** of the CloudVision project.

Before making any changes, read completely:

1. `PROJECT_SPEC.md`
2. `PHASES.md`
3. `PHASE_05_PROMPT.md`
4. `PHASE_05_IMPLEMENTATION.md`

Also inspect all implementation artifacts from Phases 01–04, especially:

- the read-only ServiceNow adapter
- resolved ServiceNow schema/discovery artifacts
- PostgreSQL mirror tables
- `sync_state`
- `sync_runs`
- `source_records`
- the one-time historical import implementation
- the initial import watermark handoff

Do not implement Phase 06 derived change metrics yet.

---

# 1. Objective

Implement the recurring ServiceNow synchronization mechanism that keeps CloudVision PostgreSQL aligned with ServiceNow.

The synchronization must run every 30 minutes and, for each configured source table:

- read only records created or updated since the last successful watermark
- safely upsert new and changed records
- preserve CloudVision-local derived fields
- update source identity/provenance
- advance the watermark only after successful database commit
- recover safely after temporary failures
- prevent overlapping sync executions

This phase turns the Phase 04 historical baseline into a continuously updated mirror.

---

# 2. Core Rule — Do Not Use `now - 30 minutes`

The scheduler cadence is every 30 minutes.

The data query must **not** be:

```text
sys_updated_on >= now - 30 minutes
```

because an outage or failed run could create gaps.

Instead:

```text
read persisted last successful watermark
query ServiceNow from that watermark
commit
advance watermark
```

This is mandatory.

---

# 3. Source Tables

Synchronize all ServiceNow logical datasets validated in Phase 02 and imported in Phase 04:

- Problems
- Change activities
- Incidents
- Request items

Use the actual internal table names from the resolved schema.

Do not hard-code planning-document aliases.

---

# 4. ServiceNow Is Still Read-Only

All ServiceNow network operations remain:

```text
GET
```

Never add:

```text
POST
PATCH
PUT
DELETE
```

CloudVision writes only to its own PostgreSQL database.

---

# 5. Scheduler

Add a lightweight scheduler suitable for a modular monolith.

Preferred options:

- APScheduler
- or an equivalent small scheduler if already present

Do not introduce:

- Celery
- Redis
- Kafka
- distributed worker infrastructure

The sync must be capable of:

1. scheduled execution every 30 minutes
2. manual execution for debugging/operations

---

# 6. Scheduler Process Design

Prefer a dedicated scheduler process/command rather than silently embedding the recurring job into every FastAPI worker.

Recommended:

```bash
python -m app.jobs.servicenow_sync_scheduler
```

This prevents multiple API workers from each starting duplicate schedulers.

The API server and scheduler should be independently runnable.

---

# 7. Manual Sync Command

Also create:

```bash
python -m app.jobs.servicenow_sync --once
```

or equivalent.

Optional useful flags:

```text
--table <logical dataset>
--dry-run
```

Manual execution must use the same synchronization service as scheduled execution.

Do not create a second implementation path.

---

# 8. Synchronization Watermark

For each ServiceNow source table use:

```text
sync_state
```

keyed by:

```text
source_name = servicenow
source_table = <internal table name>
```

Read:

```text
last_successful_watermark
```

before querying.

Never advance it before all corresponding batch commits and final table-run success are confirmed.

---

# 9. Initial Watermark Requirement

Phase 04 should have initialized the watermark after the one-year historical import.

If a table has no watermark:

- do not silently start from current time
- fail preflight with a clear message
- tell the operator that the initial historical import must be completed or an explicit starting watermark must be approved

This prevents missing history.

---

# 10. Safety Overlap

Use a configurable overlap window to reduce boundary-risk.

Recommended setting:

```text
SERVICENOW_SYNC_OVERLAP_SECONDS=300
```

Effective query start:

```text
query_from = last_successful_watermark - overlap
```

Because the database upsert is idempotent, re-reading a small overlap is safe.

Document this clearly.

---

# 11. Upper Boundary

At the beginning of each synchronization cycle capture a fixed:

```text
sync_to
```

timestamp.

Use the same upper boundary for all tables in that cycle if practical.

Query only records:

```text
sys_updated_on <= sync_to
```

Updates after `sync_to` belong to the next run.

Do not use command completion time as the watermark.

---

# 12. Query Condition

Conceptually:

```text
sys_updated_on >= query_from
AND
sys_updated_on <= sync_to
```

Use stable ordering:

```text
ORDERBYsys_updated_on
ORDERBYsys_id
```

The exact syntax must use the validated ServiceNow API conventions already implemented.

---

# 13. New and Updated Records

The same query handles:

- newly created records
- existing records updated since last sync

Use PostgreSQL upsert by:

```text
sys_id
```

Do not use separate "new" and "update" fetches unless there is a demonstrated need.

---

# 14. Preserve Local Fields

When an existing mirror row is updated from ServiceNow:

Update only source-owned columns.

Never overwrite:

```text
date_start_actual_db
date_end_actual_db
duration_actual_db
unused_percent_actual_db
exceeded_percent_actual_db
duration_delay_db
change_type_db
```

or future CloudVision-local fields.

Use the same source-column ownership rules established in Phase 04.

---

# 15. State Transition Detection Hook

Phase 06 will calculate actual execution times.

Phase 05 must create the correct input for that future logic.

Before overwriting an existing change activity row:

- know the previous source `state`
- know the incoming source `state`
- detect whether the raw state changed

If it changed, record a state transition in:

```text
change_state_history
```

using the incoming record's source update timestamp.

Do not calculate actual start/end yet.

---

# 16. Change State History Record

For each observed transition:

```text
change_sys_id
previous_state
new_state
source_sys_updated_on
observed_at
sync_run_id
```

Create the history row inside the same transaction as the source row update where practical.

Duplicate transition observations caused by overlap/rerun must not create duplicate rows.

Use database uniqueness.

---

# 17. First Observation Behavior

If CloudVision sees a change for the first time during incremental sync and it was not part of the initial import:

- insert the source row
- do not pretend a transition occurred unless previous state is known
- do not fabricate `previous_state`

---

# 18. Reopened Changes

Do not implement actual reopen-derived metrics yet.

But ensure transitions such as:

```text
Closed -> Implement
```

are captured in history.

Phase 06 will interpret them.

---

# 19. Cancelled Records

Synchronize cancelled records normally.

Do not delete them from PostgreSQL.

Do not hide them at ingestion.

UI/calendar filtering occurs later.

---

# 20. Deletions

The project requirement states ServiceNow workflow records are not physically deleted in the intended process.

Do not add delete reconciliation in this phase.

---

# 21. Locking — Prevent Overlapping Runs

Two ServiceNow sync runs must not execute simultaneously.

Use a robust database/process-safe lock.

Preferred:

```text
PostgreSQL advisory lock
```

Do not rely only on an in-memory Python boolean.

---

# 22. Lock Scope

Use one global ServiceNow synchronization lock.

If lock cannot be acquired:

- do not block forever
- report `already running`
- exit cleanly
- do not create duplicate work

---

# 23. Scheduler Misfire Behavior

If one run takes longer than 30 minutes:

- do not start another overlapping run
- coalesce missed executions
- run again after the active execution completes according to scheduler policy

Configure this explicitly.

---

# 24. Table Processing Strategy

Recommended sequential processing:

1. Problems
2. Change activities
3. Incidents
4. Request items

Parallel synchronization is not needed yet.

---

# 25. Failure Isolation

Use per-table watermark safety.

Recommended policy:

- continue independent remaining tables after a table-specific failure
- mark parent run `partial` if at least one table fails
- successful tables advance
- failed tables keep their old watermark

For global auth/connectivity failures, stop the cycle.

---

# 26. Table Run Audit

For every table, record:

```text
watermark_from
query_from_with_overlap
sync_to
records_seen
records_inserted
records_updated
records_unchanged
records_stale
transitions_recorded
status
error_summary
started_at
finished_at
```

Only report counts the implementation can calculate honestly.

---

# 27. Parent Sync Run

Create one parent run for each 30-minute cycle:

```text
source_name = servicenow
run_type = incremental_sync
```

Final status:

```text
succeeded
partial
failed
```

---

# 28. Watermark Transaction Rule

For a table, coordinate:

```text
source row upserts
source_records updates
state-history rows
table audit
watermark update
```

so that the watermark cannot advance past failed/uncommitted data.

---

# 29. Batch/Page Commit Strategy

Process one page at a time.

Do **not** advance the table watermark after each page.

Advance only after the entire bounded window succeeds.

If page 3 fails after pages 1–2 committed:

- watermark remains old
- next run rereads pages 1–2
- idempotent upsert prevents duplicates
- transition uniqueness prevents duplicate history

---

# 30. Source Record Registration

Maintain:

```text
source_records
```

for every synced ServiceNow row.

Update the record number if it changes or becomes available.

---

# 31. Schema Drift

If expected fields are missing or source schema changes:

- fail the affected table
- keep old watermark
- mark audit error
- recommend rerunning ServiceNow schema discovery
- do not auto-migrate schema

---

# 32. Authentication Failure

If ServiceNow returns 401/403:

- stop the ServiceNow cycle
- do not continue hammering other tables
- preserve not-yet-advanced watermarks
- sanitize logs

---

# 33. Rate Limits and Temporary Failures

Handle 429/502/503/504/timeouts with bounded safe retry.

Respect `Retry-After` when possible.

If retries are exhausted:

- fail the affected table/cycle appropriately
- keep watermark safe
- next cycle retries automatically

---

# 34. Scheduler Frequency

Default:

```text
SERVICENOW_SYNC_INTERVAL_MINUTES=30
```

The project production default must remain 30 minutes.

Tests/development may override it.

---

# 35. Timezone

Scheduling may use the configured application timezone.

Watermark/source comparisons must remain timezone-aware.

Never use naive datetime.

---

# 36. Startup Behavior

Starting FastAPI must not automatically start the scheduler.

Recommended scheduler config:

```text
SERVICENOW_SYNC_RUN_ON_START=true
```

When the dedicated scheduler starts:

- optionally run one immediate catch-up sync
- then continue every 30 minutes

If the immediate sync fails, keep scheduler alive for the next interval unless configuration is fatally invalid.

---

# 37. Scheduler Persistence

Do not require persistent scheduler job storage.

PostgreSQL watermarks are the authoritative synchronization state.

Restarting the scheduler must naturally catch up from the stored watermark.

---

# 38. Dry Run

A manual dry run may:

- calculate the sync window
- query ServiceNow
- validate conversion
- perform no mirror writes
- perform no transition writes
- perform no watermark update

Scheduled execution must never run as dry-run.

---

# 39. Sync Service API

Create one reusable service, conceptually:

```python
class ServiceNowSyncService:
    def sync_all(self) -> SyncResult:
        ...

    def sync_table(self, logical_dataset) -> TableSyncResult:
        ...
```

The scheduler and manual CLI must call the same service.

---

# 40. State Comparison

For each incoming page, fetch existing rows in one batch by incoming `sys_id` values.

For change activities include at least:

```text
sys_id
state
sys_updated_on
```

Do not query one row at a time.

---

# 41. Stale / Out-of-Order Source Protection

Only overwrite an existing mirror row when the incoming source version is not older.

Recommended:

```text
incoming.sys_updated_on >= stored.sys_updated_on
```

If incoming is older:

- skip overwrite
- increment stale count
- do not create a false transition

---

# 42. Equal Timestamp Behavior

If timestamps are equal:

- identical source fields => unchanged
- different source fields => deterministic update if justified, log anomaly
- state history only if state truly changed and the observation is valid

---

# 43. Sync Status API

Add a safe read-only endpoint:

```text
GET /api/sync/servicenow/status
```

Return DB-persisted status such as:

- last run
- last successful run
- table watermarks
- freshness
- last error summary if sanitized

Do not expose credentials.

---

# 44. Health vs Sync Status

Do not make:

```text
/api/health
```

unhealthy just because ServiceNow synchronization failed.

Application/database health and source freshness are different concepts.

---

# 45. Freshness

Calculate per-table freshness from:

```text
current_time - last_successful_watermark
```

Example states:

```text
fresh
delayed
stale
never_synced
```

Use configurable/documented thresholds.

---

# 46. No Unauthenticated Trigger API

Do **not** add:

```text
POST /api/sync/run
```

because project authentication/RBAC is not implemented yet.

Manual triggering remains CLI-only.

---

# 47. Tests

Implement tests for:

- persisted watermark usage
- overlap query
- fixed upper bound
- successful watermark advance
- failed watermark retention
- partial page failure
- rerun idempotency
- scheduler cadence
- duplicate-run prevention
- advisory lock
- inserted/updated/unchanged/stale records
- state transition
- duplicate transition prevention
- partial table failure
- auth failure
- rate limit
- schema drift
- freshness
- FastAPI startup does not start scheduler

Use PostgreSQL for integration tests.

---

# 48. Required Integration Scenario

With mocked ServiceNow and real PostgreSQL:

1. baseline rows exist
2. watermark = T1
3. source returns changes through T2
4. sync updates mirror
5. source_records update
6. state transition is captured
7. watermark becomes T2
8. overlap rereads same records
9. no duplicates or false transitions
10. a failed later page leaves watermark unchanged

---

# 49. Documentation

Create:

```text
docs/operations/SERVICENOW_INCREMENTAL_SYNC.md
```

Document:

- scheduler startup
- manual sync
- 30-minute cadence
- watermark model
- safety overlap
- advisory locking
- failure recovery
- freshness/status inspection
- restart behavior

Update README accordingly.

---

# 50. `.env.example`

Add:

```text
SERVICENOW_SYNC_INTERVAL_MINUTES=30
SERVICENOW_SYNC_OVERLAP_SECONDS=300
SERVICENOW_SYNC_RUN_ON_START=true
SERVICENOW_SYNC_STALE_AFTER_MINUTES=90
```

Backend environment only.

---

# 51. What NOT to Implement in Phase 05

Do not implement:

- actual start/end calculations
- actual duration calculations
- unused/exceeded percentages
- delay calculations
- AI activity classification
- WhatsApp ingestion
- correlation
- embeddings/RAG
- dashboards
- calendar
- Grafana/DCI
- organization editor

---

# 52. Required Final Response From Claude Code

Use:

```markdown
## Phase 05 completed

### Implemented
- ...

### Scheduler design
- ...

### Watermark strategy
- ...

### Safety overlap
- ...

### Locking / overlap prevention
- ...

### State transition capture
- ...

### Sync status API
- ...

### Failure recovery
- ...

### Tests
- ...

### Documentation
- ...

### Deferred to Phase 06
- actual start/end calculations
- duration/percentage calculations
- ...

### Blockers / assumptions
- ...
```

---

# 53. Definition of Done

Phase 05 is complete only when:

- synchronization can run manually
- synchronization can run every 30 minutes
- scheduler is a dedicated process
- every table uses persisted watermarks
- a bounded sync window is used
- safety overlap is idempotent
- local fields are preserved
- state transitions are captured
- concurrent runs are prevented
- failed tables do not advance watermarks
- partial failures are recoverable
- status/freshness is observable
- automated tests pass
- ServiceNow remains GET-only

After this phase, proceed to:

**Phase 06 — Change State History and Actual Timing Metrics**
