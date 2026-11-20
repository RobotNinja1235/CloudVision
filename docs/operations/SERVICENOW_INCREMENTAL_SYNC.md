# Runbook: ServiceNow incremental synchronisation

Keeps the PostgreSQL mirror current by re-reading only what changed in
ServiceNow, once an hour: **one request per source table per round**
(`docs/operations/HOURLY_SYNC.md`).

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
re-reads the records that sort after the last source row committed for that
table, upserts them into the mirror, and records any observed `change_request`
state transition.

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
cursor  = (sync_state.last_successful_watermark,   ← persisted, per table
           sync_state.watermark_sys_id)
sync_to = one timestamp captured once per cycle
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

### The cursor names a row, not a second

`sys_updated_on` has one-second resolution and is **not unique**. A bulk
update, a workflow or an integration stamps hundreds of rows with the same
second. A boundary that remembers only the second has to choose between two
wrong answers:

| Choice | Consequence |
|---|---|
| Re-read the whole second next cycle | the same rows are re-fetched for ever, and with enough of them the cycle never gets past that second |
| Step past the second | every row in it that the page did not reach is **lost permanently** |

With a page size of 500 and 700 rows sharing a second, stepping past loses 200
records, and nothing about the next run looks unhealthy.

`sys_id` is unique, immutable and orderable, so `(sys_updated_on, sys_id)` is a
total order over the table and names exactly one row. Reading resumes strictly
after it.

`watermark_sys_id` is nullable, and the null means *this second is a boundary,
no row inside it is claimed*. It is what the historical import's `import_to`
leaves, and what a pre-Phase-15.7 watermark was migrated to. Such a cursor is
re-read **inclusively**, so nothing in that second is assumed done.

### Why the overlap exists

`SERVICENOW_SYNC_OVERLAP_SECONDS` (default 300) is applied when the window is
*read*, never when the watermark is *stored*. Doing both would compound, and
each cycle would reach further back than the one before it.

It is applied only to an **inexact** cursor — one naming a second rather than a
row. That is the only case where it is needed: it covers boundary precision,
inclusive/exclusive comparison at an edge, and clock or query-timing tolerance
between CloudVision and the instance. An exact cursor has none of those
problems, because it names a row that either exists in the ordering or does
not, so no overlap is applied and the same records stop being re-fetched every
cycle. Where it is applied it is safe, because every write is an idempotent
upsert keyed on `sys_id`.

It has never been there to rescue records updated after the boundary — those
are newer than the stored cursor and the next cycle picks them up naturally.

**Since 2026-10-23 a window read to its end is closed.** The cursor of a table whose walk reached
the end of its window (no cut-off answer) moves to the newest closed second of it
(`closed_through(sync_to, clock skew)`), so the next read starts at `closed - overlap` and a table
that did not change answers with nothing. Before, a quiet table's window started at its newest row for
ever and every cycle handed that row back (counted `unchanged`). The cost is bounded by the overlap:
rows edited in the last `overlap` seconds before a cycle come back once.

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
       cursor = sync_state pair            fails the table if absent
       └─ page: GET from the cursor → convert
                → drop rows at or before the cursor
                → read every incoming sys_id's stored row in ONE query
                → classify inserted / updated / unchanged / stale
                → record observed state transitions
                → upsert mirror + source_records
                → advance the cursor to the last row of the page
                → commit
```

### One query per page

Paging is **keyset**, not offset. `sysparm_offset` counts from the start of a
result set that is still changing underneath the walk: a record updated while
paging moves within the ordering, every row behind it shifts by one, and the
next offset steps straight over whichever row moved into the gap. Nothing
detects it - the page looks full and correctly ordered.

Asking for "everything after the row I last committed" cannot skip, because the
boundary travels with the data. "After the row" is
`sys_updated_on > T OR (sys_updated_on = T AND sys_id > S)`, bounded above by the
cycle's moment, and it is **one request**: the two halves are two branches of one
query, joined by ServiceNow's `^NQ` (new query) separator, and the result is their union:

```
sys_updated_on><cursor_ts>^sys_updated_on<=<sync_to>[^<scope>]
^NQsys_updated_on=<cursor_ts>^sys_id><cursor_sys_id>^sys_updated_on<=<sync_to>[^<scope>]
^ORDERBYsys_updated_on^ORDERBYsys_id
```

* **The upper bound and the scope are on both branches.** `^NQ` starts a new query:
  a condition written on one side does not apply to the other. (The scope is a table filter,
  e.g. the attachment stream's `table_nameIN...`.)
* **The ordering is global**, `sys_updated_on` then `sys_id`, so a page that ends full - possibly
  in the middle of a shared second - ends on an exact row, and the next page is the same query
  from that row. A short page ends the walk.
* **A cursor that names only a second** (migrated, or sealed because the second was still
  open) needs no `OR`: it is one branch, `sys_updated_on>=<ts>`, as it always was.
* **Before, this was two requests** - `sys_updated_on=<ts>^sys_id><id>` (the rest of the second),
  then `sys_updated_on><ts>` (everything later) - so every idle cycle paid two for each table
  whose cursor was exact. They are now one. The union form was **verified against the
  development instance before it replaced the pair**: for `incident`, `change_request` and
  `sys_attachment` (with its table filter on both branches), from a cursor on the first row of a
  second that holds several, it returned exactly the rows of the pair in the same order, and its
  first page for small limits was the first rows of the pair.

Every page is re-filtered in memory against the cursor after it arrives, so a
page that comes back broader than asked for — an inclusive first query, a
retry, a re-read — cannot process the same row twice. If an entire page falls
at or before the cursor the table **fails loudly** rather than re-requesting:
the instance did not honour the boundary, and repeating the request would spin
for ever.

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

### Record facts

After a cycle, a second scheduled job (`record_facts`, on its own offset so it never overlaps the
mirror cycle) fills the three tables the Tickets, Requests and Problems dashboards read that
ServiceNow does not hold (`DATABASE_MODEL.md` 4.6). Each step reads only what is missing or whose
`sys_updated_on` moved since it was read, so a quiet cycle asks ServiceNow, and the model, for
nothing.

| Step | Reads from ServiceNow | Writes locally |
|---|---|---|
| `first_response` | nothing: the **first-response plan** of the source round reads the journal of the Urgent tickets with no answer yet, once per round, and stores only the result (`HOURLY_SYNC.md` §4) - the demonstration's. The company's first answer is the first-answer SLA read of the same round (`task_sla`, one row per ticket: `HOURLY_SYNC.md`, "First response of every ticket") | `incident_first_responses` (demonstration), `incident_sla_responses` (company) |
| `request_variables` | nothing: the **variables plan** reads `sc_item_option_mtom` once per round with the answer and the question dot-walked in, into `request_variables`; this step turns that table into facts | `request_item_variables` |
| `sla_matches` | nothing: the SLA pull (`task_sla`, `contract_sla`) is switched off by the owner; when enabled, the generic window plan reads each table once per round | `sla_definitions`, `incident_slas`, `incident_sla_checks` |
| `problem_nature` | nothing - it reads the mirrored problem and asks the classifier model | `record_classifications` |

None of these steps asks ServiceNow. What is read, when, and under which slot budget is in
[`HOURLY_SYNC.md`](HOURLY_SYNC.md).

Every request of the source round is a GET inside the access policy's `scheduled` context under its own
purpose (`first_response`, `request_variables`), so ServiceNow's log can attribute it; nothing is written to
ServiceNow, not a ticket, not `u_new_status`, not `state`, and no business rule is installed. The
model's choice of a problem's nature never leaves CloudVision.

```dotenv
RECORD_FACTS_ENABLED=true
RECORD_FACTS_LOOKBACK_DAYS=400
RECORD_FACTS_BATCH_SIZE=50
RECORD_FACTS_CLASSIFIER_CONCURRENCY=4
PROBLEM_NATURE_MIN_CONFIDENCE=0.70
SUPPORT_PARENT_GROUP_NAME=Compute-Switch-CTS
# INCIDENT_IMPACT_URGENT_VALUE=
FALSE_URGENT_SLA_NAME=Priority Critical - Iron Swords
# FALSE_URGENT_SLA_SYS_ID=
```

`SUPPORT_PARENT_GROUP_NAME` is the group whose children are the *supporters* on the Requests dashboard
(every other team is a customer's). `INCIDENT_IMPACT_URGENT_VALUE` is the stored value of "Urgent" in
`incident.impact`, when the instance has one - read its own choice list (`sys_choice`, table `task`,
element `impact`) and never guess it. The False Urgent card counts the tickets that carry the SLA named
`FALSE_URGENT_SLA_NAME` and whose Impact is not Urgent - there is no date condition - and says so
when that SLA is not in ServiceNow, when the read failed (instance unreachable) or was
refused (the integration user cannot read `contract_sla` / `task_sla`), or when two definitions share
the name. `FALSE_URGENT_SLA_SYS_ID` names the definition by its exact id, per environment (NP, PREP
and PROD each have their own); it wins over the name, and with it set the `contract_sla` table is not read at all (`HOURLY_SYNC.md`). A new `task_sla` row does not change its
ticket, so each run also looks for `task_sla` rows created in the last three days. The urgent checkbox is also re-read when its *answer* changed (the answer has its
own `sys_updated_on`), by a poll of the last three days of answers: two small GET reads, none when
nothing changed.

`config/request_form_variables.toml` says what this instance calls the catalogue variables a
request's facts come from; `is_an_urgent_production_issue` is the product's definition of an urgent
request. By hand: `python -m app.jobs.refresh_record_facts [--only first_response|
request_variables|problem_nature]` (exit 0 every step finished, 1 one failed, 2 nothing can run
here). With the classifier unreachable, `problem_nature` records `model_unavailable` and the
dashboard says how many problems it could not place; nothing is guessed.

### 3.x The owner's updated fields travel on the existing reads

The incident, problem and request-item reads of a cycle ask for the owner's added fields - the
incident's `u_project` and `u_first_response_at`, the problem's `closed_at`, the request item's
`u_project`, `u_cpu`, `u_memory`, `u_object`, `u_block` and the catalogue variable
`variables.is_an_urgent_production_issue` - by being **in the `sysparm_fields` of the read that is
already made** (and with `sysparm_display_value=all` on the incident and request-item reads, so a
reference arrives as identity and display text together). No read is added, none per record, project
or variable, no reference link is followed and no cycle runs more often. An empty value returned
clears the stored one; a field the response did not contain leaves it alone; a failed cycle changes
nothing. Records synchronised before the change hold NULL until they are read again. The mapping and
the inventory of reads: [`../servicenow/FIELD_MAPPING.md`](../servicenow/FIELD_MAPPING.md).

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

The cursor advances **inside each page's transaction**, to the last row of that
page. If page 5 of 10 fails:

- pages 1–4 stay committed, and the cursor sits on the last row of page 4
- page 5 was never committed, so nothing it carried was written
- the next cycle resumes at page 5

The mirror write and the cursor advance are the same commit, so they cannot
disagree. A crash between them is not a state the database can be in.

This is a change from the pre-Phase-15.7 design, where the watermark moved only
after the whole table finished. That was forced by the old boundary: a
timestamp alone could not name a position part-way through a second, so a
per-page advance risked stepping over the rest of it. A compound cursor names
the exact row, so resuming from it is exact, and the work already committed is
not re-read on the next attempt.

Re-reading remains harmless where it happens — upserts are idempotent on
`sys_id` and transition uniqueness prevents duplicate history — but it is no
longer the routine case.

## 5. Overlap prevention

Two independent guards, because they cover different failures:

| Guard | Covers |
|---|---|
| APScheduler `max_instances=1` | a cycle in **this process** overrunning its interval |
| PostgreSQL `pg_try_advisory_lock` | a **second process** — a manual `--once`, a second host, a stale container |
| Fencing token (`servicenow_fences`) | a worker that **lost** its lock (its connection dropped) and goes on: its next dispatch and its next position write find a newer token and stop (`docs/operations/HOURLY_SYNC.md`, 6.3) |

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

The interval is **60 minutes** (`SERVICENOW_SYNC_INTERVAL_MINUTES`; it was 10), on an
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

**A manual cycle is on the hourly budget.** `--once` claims a table's request in
the current slot like the scheduler does, so running it twice, or right after the
scheduler, asks ServiceNow nothing the second time (`slot_claimed`); the transport
refuses any request that holds no claim (`docs/operations/HOURLY_SYNC.md`, 6.1).
There is no "force". Two ways out exist, both explicit and both recorded as
unbudgeted in `servicenow_dispatches` (and logged as `servicenow_manual_unbudgeted`):
`--dry-run` (it asks for a first page the schedule may already have asked for) and
`--unbudgeted` (page after page, no claims — one catch-up after a long outage).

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
      "last_successful_sync_at": "2026-08-19T12:30:04Z",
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

The response carries **two dates, and they answer different questions**:

| Field | Question |
|---|---|
| `last_successful_watermark` | how far into ServiceNow has this table been read? |
| `last_successful_sync_at` | when did CloudVision last finish reading it? |

Before Phase 15.7 those were the same number by accident, because the watermark
was the cycle's clock reading. It is now a source position, so they come apart:
a table nobody has changed for a week has a week-old watermark however
diligently it is synchronised.

**Freshness is measured from `last_successful_sync_at`**, taken from the most
recent succeeded run for that table. Measuring it from the watermark would
report a perfectly healthy quiet dataset as stale and send an operator hunting
a failure that is not there.

| Freshness | Since the last successful run | Meaning |
|---|---|---|
| `fresh` | ≤ `SERVICENOW_SYNC_DELAYED_AFTER_MINUTES` | keeping up |
| `delayed` | ≤ `SERVICENOW_SYNC_STALE_AFTER_MINUTES` | a cycle or two behind; check the scheduler |
| `stale` | beyond that | synchronisation is not running |
| `never_synced` | no successful run at all | needs the **historical import**, not the scheduler |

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

-- what each table is caught up to: the last source row committed
SELECT source_table, last_successful_watermark, watermark_sys_id,
       last_successful_run_id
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

Child runs also carry `pages`, `records_stale`, `transitions_recorded`,
`http_requests` (every attempt the transport counted for the table in that run,
a failed one included) and `blockage` (`blocked_capacity` when the answer may have
been cut off, otherwise null) in `metadata`. Runs recorded before `http_requests`
was stored have none; `python -m app.jobs.servicenow_metrics` reports those as
"not recorded", not as zero.

## 11. Troubleshooting

**A table is `stale` but runs keep succeeding.** Check whether runs are
succeeding *for that table*. Freshness comes from the most recent **succeeded**
run for the table itself, so a cycle that completes while one table fails or is
skipped every time leaves that table stale — which is the point.

**A table's watermark is days old but it reports `fresh`.** That is correct and
not a bug. The watermark is a position in ServiceNow, so a dataset nobody has
changed for days has a days-old watermark. `last_successful_sync_at` in the
same payload is the reading that says whether synchronisation is running.

**Every cycle reports `already_running`.** A previous process is holding the
advisory lock. Confirm nothing legitimate is running, then look for the holder:

```sql
SELECT pid, granted, objid, classid
FROM pg_locks
WHERE locktype = 'advisory';
```

An advisory lock is released when its session ends, so terminating the stale
backend releases it.

**`updated` is 0 but `unchanged` is high.** Expected while a table's cursor is
still inexact — immediately after the historical import, or on the first cycle
after migration `0023`. The overlap window re-serves the same records and they
are correctly recognised as already current. Once the first page commits, the
cursor becomes exact, the overlap stops being applied, and a no-change cycle
settles to a single empty page per table.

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
| No window is ever skipped | The window starts at the persisted cursor, never at the clock |
| Rows sharing one `sys_updated_on` cannot be skipped | The cursor is `(sys_updated_on, sys_id)`, a total order, and every query asks for the rest of the cursor's second *and* everything after it (the two branches of one `^NQ` query), so a page that ends inside a shared second resumes from the exact row |
| Committed work and the cursor cannot disagree | Both are written in the same page transaction; no crash can land one without the other |
| A failed page never advances the cursor | The transaction that would have advanced it is the one that rolled back |
| Two cycles never overlap | `max_instances=1` in-process, `pg_try_advisory_lock` cross-process |
| A rerun cannot duplicate | Rows are upserted on `sys_id`; transitions are unique on `(change_sys_id, source_sys_updated_on, previous_state, new_state)` |
| Local work is never lost | Only source columns are written; `*_db` columns are excluded from the update set |
| The mirror never moves backwards | Older incoming versions are counted as `stale` and ignored |
| No unauthenticated trigger exists | The API exposes status only; sync is started by the scheduler or by hand |
| Credentials never reach a log or the API | Every message passes through the Phase 02 sanitiser |
| ServiceNow is read only by the three authorized executions | Default deny at the transport: a request leaves only from code that entered the `startup`, `scheduled`, `nightly` or `manual` context (this scheduled cycle, the 03:00 comparison, an operator's command); an HTTP request, a background task or any other thread is refused with `ServiceNowPolicyViolation` before any I/O. Nothing a person does on the coordination page - not even its filters - makes a request: the files of the activities from last week to next month are listed by this cycle, in one request (`ACTIVITY_RECORD_SYNC.md` "The rule: who may read ServiceNow" and "The files window") |
| A request can be attributed in ServiceNow's own log | Each carries `User-Agent: CloudVision-sync/1 (context=...; run=...; purpose=...)`; CloudVision's request log carries the same fields |
