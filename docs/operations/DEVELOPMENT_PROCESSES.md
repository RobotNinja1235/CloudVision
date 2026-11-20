# Runbook: the three development processes

CloudVision runs as three processes in development. Two of them are Python,
read the same settings and talk to the same database, which makes them easy to
confuse in a terminal — so each says what it is at startup.

## Backend API

```
cd backend
.venv\Scripts\activate.bat
python -m uvicorn app.main:app --reload
```

Serves the HTTP API. **It does not run the ServiceNow scheduler.** That is
deliberate rather than an omission: a scheduler started inside an ASGI app runs
once per worker, so two workers would mean two synchronisation cycles racing
for the same watermark.

Logs `cloudvision_api_starting` and then `cloudvision_api_ready`, the second
carrying `startup_elapsed_ms` and the safe settings summary. Both carry `role`
and `not_role`, so a glance at the window says which process it is.

## ServiceNow scheduler

```
cd backend
.venv\Scripts\activate.bat
python -m app.jobs.servicenow_sync_scheduler
```

The background ServiceNow synchronisation worker, and the only process that
synchronises anything. **GET only** — the transport permits no other method and
there is no write helper to call.

Runs one cycle immediately at startup (`SERVICENOW_SYNC_RUN_ON_START`), then
every **hour** (`SERVICENOW_SYNC_INTERVAL_MINUTES=60`) on an APScheduler `IntervalTrigger`.
See `docs/operations/HOURLY_SYNC.md`.

Fire times follow the schedule, **not** the previous cycle's completion. A
cycle that overruns does not push the next one back; the next fire time has
already been decided. What stops two cycles running at once is `max_instances=1`
on the job — APScheduler *skips* a fire whose predecessor is still running, and
the schedule carries on unchanged. `coalesce=True` means a gap (a suspended
laptop, a stopped process) produces one catch-up run rather than one per missed
slot, and `misfire_grace_time=None` lets a late fire still run, which is safe
because the read window starts at the persisted cursor rather than the clock -
and where that cursor names only a second rather than a row, 300 seconds
before it.

Every cycle records **why** it ran, as `trigger` on the cycle log events:

| `trigger` | The run |
|---|---|
| `startup` | the immediate catch-up at process start |
| `interval` | a scheduled 10-minute fire |
| `manual` | `python -m app.jobs.servicenow_sync`, or any other direct call |

Worth reading in a log because they have different expected costs: a startup
run after downtime may read hours of changes, an interval run usually reads
minutes. Until this was carried through, every automatic cycle was recorded as
`manual` and the two were indistinguishable.

All four tables move together — `change_request`, `problem`, `incident`,
`sc_req_item` — because there is one scheduler, one `run_cycle()` and one
interval setting. There is no per-dataset cadence to drift.

Logs `servicenow_sync_scheduler_started` with the interval, the run-on-start
flag, the watermark overlap and whether ServiceNow and the database are
configured.

## Frontend

```
cd frontend
npm run dev
```

The Vite development server. Its logging is intentionally unchanged.

## Timing

Every duration is measured with a monotonic clock. A wall clock can step
backwards across an NTP correction and produce a negative elapsed time in a log
nobody would think to distrust.

| Event | Answers |
|---|---|
| `servicenow_fetch_completed` | one HTTP page: `sn_table`, `query_shape` (`forward` or `boundary`), `records_returned`, `elapsed_ms` |
| `servicenow_sync_table_started` | which table is beginning |
| `servicenow_sync_table_completed` | `fetch_elapsed_ms` vs `processing_elapsed_ms` vs `total_elapsed_ms`, plus counts, pages, and the cursor before and after (`watermark_before`, `watermark_after`, `cursor_sys_id_after`) |
| `servicenow_sync_cycle_completed` | `cycle_id`, `trigger`, tables succeeded/failed, `records_seen_total`, `total_elapsed_ms` |
| `servicenow_sync_started` / `servicenow_sync_finished` | `run_id`, `trigger`, and on the second the record counts and `transitions` |

The fetch share is separated from the processing share because that is what
makes a slow cycle diagnosable rather than merely slow — waiting on ServiceNow
and converting records are different problems with different fixes.

A cycle that sees zero records is a success, not a warning. Nothing changed
since the last committed row is the normal state most of the time, and since
Phase 15.7 such a cycle also leaves the cursor exactly where it found it —
`watermark_after` equal to `watermark_before` is the healthy quiet case, not a
stalled one.

## What none of these log

No password, token, authorization header or database DSN. The ServiceNow
request log carries the path and the status code, never the query string's
credentials and never a response body — a change description is customer data.
