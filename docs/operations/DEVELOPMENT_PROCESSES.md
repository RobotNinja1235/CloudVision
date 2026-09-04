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
every **10 minutes**. An interval trigger, not a cron one: the gap is measured
from the end of the previous cycle, so a slow cycle delays the next rather than
stacking a second one on top of it.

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
| `servicenow_fetch_completed` | one HTTP page: `sn_table`, `offset`, `records_returned`, `elapsed_ms` |
| `servicenow_sync_table_started` | which table is beginning |
| `servicenow_sync_table_completed` | `fetch_elapsed_ms` vs `processing_elapsed_ms` vs `total_elapsed_ms`, plus counts, pages and both watermarks |
| `servicenow_sync_cycle_completed` | `cycle_id`, `trigger`, tables succeeded/failed, `records_seen_total`, `total_elapsed_ms` |

The fetch share is separated from the processing share because that is what
makes a slow cycle diagnosable rather than merely slow — waiting on ServiceNow
and converting records are different problems with different fixes.

A cycle that sees zero records is a success, not a warning. Nothing changed
since the last watermark is the normal state most of the time.

## What none of these log

No password, token, authorization header or database DSN. The ServiceNow
request log carries the path and the status code, never the query string's
credentials and never a response body — a change description is customer data.
