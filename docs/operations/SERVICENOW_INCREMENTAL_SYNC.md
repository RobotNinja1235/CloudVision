# Runbook: ServiceNow incremental synchronisation

Keeps the PostgreSQL mirror current by re-reading only what changed in
ServiceNow, every 10 minutes.

```bash
cd backend
python -m app.jobs.servicenow_sync_scheduler          # the recurring process
python -m app.jobs.servicenow_sync --dry-run          # inspect without writing
python -m app.jobs.servicenow_sync --once             # one cycle by hand
curl http://localhost:8000/api/sync/servicenow/status # is the mirror current?
```

---

## 1. Purpose

Phase 04 loaded a year of history once. This keeps it current: every cycle
re-reads the records whose `sys_updated_on` has advanced since the last
successful window, upserts them into the mirror, and records any observed
`change_request` state transition.

It **does** compute the Change derived values, in the same transaction as the
source write: `db_duration`, `db_actual_start_date`, `db_actual_end_date`,
`db_actual_duration`, `db_actual_unused_percents`, `db_actual_percents_exceeded`
and `db_delay_duration`.

That is a change from the Phase 06 design this runbook used to describe, where
a separate timing pass owned those columns and the sync left them NULL. The
ChangeForge lifecycle engine compares the persisted **old** source row against
the incoming **new** one, and that comparison is only possible inside the page
transaction, before the upsert overwrites the old row. A later pass would have
nothing left to compare.

`change_state_history` is still written, for audit. It is no longer the
authority for derived timing: a table of observed transitions cannot express
"the planner moved `start_date` yesterday", which under this contract
overrides an observed Implement timestamp.

The retired column names — `date_start_actual_db`, `date_end_actual_db`,
`duration_actual_db`, `duration_delay_db`, `unused_percent_actual_db`,
`exceeded_percent_actual_db`, `change_type_db` and `calendar_duration` — do not
exist in the database. Nothing reads or writes them.

## 2. The window is never "now minus 10 minutes"

This is the single most important property of the design.

```
watermark_from = sync_state.last_successful_watermark   ← persisted
query_from     = watermark_from - SERVICENOW_SYNC_OVERLAP_SECONDS
sync_to        = one timestamp captured once per cycle
```

A window of `now - 10 minutes` looks equivalent and is not. If the process is
down for two hours, or a cycle fails, or the machine is rebooted mid-run, that
window silently skips everything in the gap — and nothing about the next run
looks unhealthy. The watermark window simply covers more ground instead:

| Scenario | `now - 10m` window | Watermark window |
|---|---|---|
| Normal cycle | correct | correct |
| Process down 2 hours | **2 hours of records lost forever** | one cycle covers the whole gap |
| Cycle fails halfway | **that window's records lost** | window re-read next cycle |
| Cycle takes 25 minutes | **15-minute hole** | next window starts where this one ended |

`sync_to` is captured **once** and shared by every table in the cycle, so the
run describes one coherent moment of the source rather than a smear across
however long it took.

### Why the overlap exists

`SERVICENOW_SYNC_OVERLAP_SECONDS` (default 300) is applied when the window is
*read*, never when the watermark is *stored*. Doing both would compound, and
each cycle would reach further back than the one before it.

It is not there to rescue records updated after the boundary — those are newer
than the stored watermark and the next cycle picks them up naturally. It
covers boundary precision: inclusive/exclusive comparison at the edge, and
clock or query-timing tolerance between CloudVision and the instance. It is
safe because every write is an idempotent upsert keyed on `sys_id`.

### A table with no watermark fails loudly

There is no default. "Now" would skip every record since the last real sync;
the epoch would re-read the entire instance. Both hide the actual problem,
which is that the historical import never established a baseline:

```
python -m app.jobs.initial_servicenow_import --confirm
```

## 3. What one cycle does

```
cycle_sync_to = now()                      one boundary for every table
  └─ per table (problems → changes → incidents → request_items)
       watermark_from = sync_state         fails the table if absent
       query_from     = watermark - overlap
       └─ page: GET → convert
                → read every incoming sys_id's stored row in ONE query
                → classify inserted / updated / unchanged / stale
                → record observed state transitions
                → upsert mirror + source_records
                → commit
       watermark ← cycle_sync_to           only after every page succeeded
```

The query sent per table:

```
sys_updated_on>=<query_from>^sys_updated_on<=<sync_to>^ORDERBYsys_updated_on^ORDERBYsys_id
```

Both bounds are inclusive — verified against the instance. The ordering is
what makes offset pagination correct: without it ServiceNow may return rows in
an order that shifts between pages, silently skipping or repeating records.

### Record classification

| Outcome | Meaning |
|---|---|
| `inserted` | `sys_id` was not in the mirror |
| `updated` | incoming `sys_updated_on` is newer than the stored one |
| `unchanged` | same `sys_updated_on` — the overlap window replays these every cycle |
| `stale` | incoming version is **older** than the stored one; ignored, never written |

`stale` matters: writing an older version would move the mirror backwards and,
worse, record a reversed state transition that never happened in ServiceNow.

### State transitions

> **Change source realignment.** `change_request` is read with
> `sysparm_display_value=all`. Every field keeps its raw value except
> `assignment_group` and `business_service`, which are stored as the
> reference's display name - they are dashboard dimensions, and a `sys_id` is
> unreadable on an axis. `u_state` and `u_type` stay raw numbers; taking their
> Hebrew labels would replace the comparison authority with a string.
>
> `u_state` is validated at the boundary against its six accepted values
> (-5, -3, -2, -1, 3, 4). A non-null value outside them fails the table for
> that cycle and leaves its watermark untouched, so the window is re-read
> rather than skipped. A genuinely absent `u_state` is stored as NULL: the
> column is nullable by design and the analytics use `IS DISTINCT FROM` so an
> unknown state is not dropped from every chart.
>
> The other three mirrors are unaffected: they are fetched raw, store
> reference `sys_id`s, and keep ServiceNow's built-in `state`.

Every `change_request` whose `u_state` changed between the stored row and the
incoming one produces a row in `change_state_history`:

```
change_sys_id, previous_state, new_state, source_sys_updated_on, sync_run_id, observed_at
```

- A record seen for the **first time** produces no transition. The previous
  state is genuinely unknown, and `NULL → state` would be a fabricated
  observation.
- Replays cannot duplicate. The classification skips records whose stored
  version has not advanced, and the insert additionally defers to
  `uq_change_state_history_transition` (`NULLS NOT DISTINCT`).

## 4. Failure isolation

| Failure | Scope | Effect |
|---|---|---|
| 401 rejected credentials | **global** | cycle aborts; remaining tables `skipped`, never contacted |
| connection / timeout | **global** | cycle aborts |
| 429 throttling | **global** | cycle aborts rather than making it worse |
| 5xx instance unavailable | **global** | cycle aborts |
| 403 forbidden | table | read access is per table; the others still sync |
| 404 table missing | table | that table fails, the others still sync |
| schema drift | table | that table fails loudly; re-run discovery |
| conversion error | table | that table fails; the others still sync |
| no watermark | table | that table fails; needs the historical import |

A table that does not complete keeps its previous watermark, so the next cycle
re-reads the same window. The cycle status is `partial` when some tables
succeeded, `failed` when none did.

### Page-level failures

Pages commit individually, but the watermark advances only after the **whole
table** succeeds. If page 5 of 10 fails:

- pages 1–4 stay committed
- the watermark stays where it was
- the next cycle re-reads pages 1–4 — the idempotent upsert prevents
  duplicates, and transition uniqueness prevents duplicate history

Advancing per page would be the alternative, and it would make the records on
the failed page unreachable forever.

## 5. Overlap prevention

Two independent guards, because they cover different failures:

| Guard | Covers |
|---|---|
| APScheduler `max_instances=1` | a cycle in **this process** overrunning its interval |
| PostgreSQL `pg_try_advisory_lock` | a **second process** — a manual `--once`, a second host, a stale container |

The advisory lock is non-blocking: a cycle that cannot take it reports
`already_running` and exits 0. Queueing behind the active run would just stack
up work that run is already doing. The lock lives on its own connection and is
released when that session ends, so a killed process cannot block
synchronisation permanently.

A `--dry-run` deliberately takes no lock. It writes nothing, and blocking it
would make the diagnostic unavailable exactly when an operator wants it.

## 6. The scheduler process

```bash
cd backend
python -m app.jobs.servicenow_sync_scheduler
```

It is a **separate process**, deliberately not started by the FastAPI
application:

- uvicorn with several workers would start one scheduler per worker, and each
  would think it was the only one
- a development reload would restart the scheduler mid-cycle
- an API restart (deploy, crash, config change) must not be a synchronisation
  event

`coalesce=True` matters after downtime: APScheduler would otherwise fire once
for every interval that elapsed while the process was down, and all of those
runs would read from the same watermark and do identical work. One catch-up
cycle covers the whole gap.

`SERVICENOW_SYNC_RUN_ON_START` (default `true`) runs one cycle immediately at
start-up rather than waiting a full interval.

The interval is **10 minutes** (`SERVICENOW_SYNC_INTERVAL_MINUTES`), on an
APScheduler `IntervalTrigger`. Fire times follow the schedule rather than the
previous cycle's completion: an overrunning cycle does not push the next one
back, it causes the next fire to be **skipped** by `max_instances=1`. The
window is watermark-driven, so a skipped fire loses nothing — the following
cycle reads from the same stored watermark and covers both.

Each cycle records why it ran, as `trigger` on its log events: `startup` for
the run-on-start catch-up, `interval` for a scheduled fire, `manual` for
`python -m app.jobs.servicenow_sync`. See
[`DEVELOPMENT_PROCESSES.md`](DEVELOPMENT_PROCESSES.md).

`SIGINT`/`SIGTERM` shut down with `wait=True`, letting an in-flight cycle
finish its current page and release the lock.

## 7. Manual cycle

```bash
cd backend
python -m app.jobs.servicenow_sync --dry-run              # nothing written
python -m app.jobs.servicenow_sync --once                 # all four tables
python -m app.jobs.servicenow_sync --once --table changes # one dataset
```

`--table` accepts either the logical dataset (`problems`, `changes`,
`incidents`, `request_items`) or the internal ServiceNow table name
(`change_request`, `sc_req_item`, …), so an operator reading a failure log can
paste back exactly what they saw.

There is no `--confirm`: syncing is the routine operation. The
destructive-sounding step — the year-wide read — belongs to the historical
import.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | the cycle succeeded, or another cycle already held the lock |
| 1 | the cycle failed or partially failed |
| 4 | preflight failed (configuration or schema artifacts) |

`already_running` exits 0 on purpose: another run is covering the same window,
and a monitoring script must not start alerting because of it.

## 8. Status endpoint

```bash
curl http://localhost:8000/api/sync/servicenow/status
```

```json
{
  "source": "servicenow",
  "generated_at": "2026-08-19T12:31:04.812Z",
  "overall": "ok",
  "interval_minutes": 10,
  "overlap_seconds": 300,
  "delayed_after_minutes": 45,
  "stale_after_minutes": 90,
  "last_cycle": { "run_id": 91, "status": "succeeded", "records_seen": 12, "...": "..." },
  "tables": [
    {
      "dataset": "changes",
      "source_table": "change_request",
      "last_successful_watermark": "2026-08-19T12:30:00Z",
      "lag_seconds": 64.8,
      "freshness": "fresh",
      "last_run": { "run_id": 92, "status": "succeeded", "...": "..." }
    }
  ]
}
```

Read-only. There is deliberately **no** endpoint that triggers a sync: the API
has no authentication yet, so an unauthenticated trigger would let anyone who
can reach CloudVision drive request traffic at the ServiceNow instance.

The endpoint never contacts ServiceNow — everything comes from `sync_state`
and `sync_runs`. A source outage must not also make the endpoint that reports
the outage unavailable.

| Freshness | Lag | Meaning |
|---|---|---|
| `fresh` | ≤ `SERVICENOW_SYNC_DELAYED_AFTER_MINUTES` | keeping up |
| `delayed` | ≤ `SERVICENOW_SYNC_STALE_AFTER_MINUTES` | a cycle or two behind; check the scheduler |
| `stale` | beyond that | synchronisation is not running |
| `never_synced` | no watermark at all | needs the **historical import**, not the scheduler |

`never_synced` is kept distinct from `stale` on purpose: they send an operator
to two different places. `overall` is the worst case across tables — a reader
looking at changes does not care that incidents are current.

`/api/health` stays green while ServiceNow is unreachable. Serving slightly
old data is a very different failure from being down, and this endpoint is
where lag surfaces.

## 9. Configuration

```dotenv
SERVICENOW_SYNC_INTERVAL_MINUTES=30
SERVICENOW_SYNC_OVERLAP_SECONDS=300
SERVICENOW_SYNC_RUN_ON_START=true
SERVICENOW_SYNC_DELAYED_AFTER_MINUTES=45
SERVICENOW_SYNC_STALE_AFTER_MINUTES=90
SERVICENOW_IMPORT_PAGE_SIZE=500
```

The freshness thresholds only classify lag for the status endpoint. They never
change what is queried or when.

## 10. Audit trail

Each cycle writes one parent `sync_runs` row (`run_type = 'incremental_sync'`,
`source_table IS NULL`) plus one child per table, linked by `parent_run_id`.

```sql
-- the last cycle and its tables
SELECT id, source_table, status, records_seen, records_inserted,
       records_updated, records_unchanged, watermark_from, watermark_to
FROM sync_runs
WHERE run_type = 'incremental_sync'
ORDER BY id DESC
LIMIT 10;

-- what each table is caught up to
SELECT source_table, last_successful_watermark, last_successful_run_id
FROM sync_state
WHERE source_name = 'servicenow'
ORDER BY source_table;

-- the exact query a run sent
SELECT source_table, metadata->>'query'
FROM sync_runs
WHERE run_type = 'incremental_sync' AND source_table IS NOT NULL
ORDER BY id DESC LIMIT 4;

-- recently observed transitions
SELECT change_sys_id, previous_state, new_state, source_sys_updated_on
FROM change_state_history
ORDER BY observed_at DESC
LIMIT 20;
```

Child runs also carry `pages`, `records_stale` and `transitions_recorded` in
`metadata`.

## 11. Troubleshooting

**A table is `stale` but runs keep succeeding.** Check whether the scheduler
process is actually running. The status endpoint reads the watermark, not the
last run's status, precisely because a cycle can succeed while a table is
skipped.

**Every cycle reports `already_running`.** A previous process is holding the
advisory lock. Confirm nothing legitimate is running, then look for the holder:

```sql
SELECT pid, granted, objid, classid
FROM pg_locks
WHERE locktype = 'advisory';
```

An advisory lock is released when its session ends, so terminating the stale
backend releases it.

**`updated` is 0 but `unchanged` is high.** Expected. The overlap window
re-serves the same records every cycle, and they are correctly recognised as
already current.

**`stale` is non-zero.** The source returned a version older than the stored
one — usually an out-of-order read across a page boundary. Nothing was
overwritten. Persistently high counts are worth investigating.

**A table fails with a schema-drift message.** The instance no longer returns
a field the mapping expects. Re-run `python -m app.jobs.servicenow_discover`
and review the differences before syncing that table again.

## 12. Safety guarantees

| Guarantee | How |
|---|---|
| ServiceNow is never modified | Every request is a GET; the Phase 02 transport refuses any other method before network I/O |
| No window is ever skipped | The window comes from the persisted watermark, never from the clock |
| A failed table never advances its watermark | The watermark is written in the same transaction that marks the table run succeeded |
| Two cycles never overlap | `max_instances=1` in-process, `pg_try_advisory_lock` cross-process |
| A rerun cannot duplicate | Rows are upserted on `sys_id`; transitions are unique on `(change_sys_id, source_sys_updated_on, previous_state, new_state)` |
| Local work is never lost | Only source columns are written; `*_db` columns are excluded from the update set |
| The mirror never moves backwards | Older incoming versions are counted as `stale` and ignored |
| No unauthenticated trigger exists | The API exposes status only; sync is started by the scheduler or by hand |
| Credentials never reach a log or the API | Every message passes through the Phase 02 sanitiser |
