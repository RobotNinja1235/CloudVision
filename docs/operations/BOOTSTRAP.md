# The first load of a table (bootstrap)

**What this is.** The hourly round (the *delta*) reads what **changed** since a position. It never reads
what was there before it. A database that starts at "now" holds nothing older, and "there are no old
requests" cannot be concluded from a new database. The first load reads the whole of a chosen scope once,
however old, and hands it over to the delta. It is a separate job with its own state, its own position and
its own counters, and it is **off until an operator plans a load** (`python -m
app.jobs.servicenow_bootstrap`).

It is not a mirror of ServiceNow, not a backfill that runs by itself, and not a way around the hourly
budget: each way in below says exactly what it costs, and the one that exceeds the budget needs an explicit
exception.

## 1. Three ways in

| Way | Requests to ServiceNow | What must be true | What it proves |
|---|---|---|---|
| `offline_import` | **none** | an export taken inside the network (JSON files of Table API rows, ideally with `manifest.json`) | the export is whole (checksums, row counts) - not that the export tool saw everything the instance holds |
| `staged_api` | `ceil(rows / page_limit)` - **one per table per hourly slot**, inside the ordinary budget | nothing beyond the schedule's own budget | each batch is complete up to the anchor; slow by design (hours, sometimes days) |
| `api_exception` | the same batches without the budget | an explicit exception from the owner, with ceilings on batches and rows | the same; every request is recorded as unbudgeted |

`--plan` makes **no request**. It records the load and prints each way's cost from the figures the
operator gives (a list view's count, an export's row count):

```bash
cd backend
python -m app.jobs.servicenow_bootstrap --plan incident --rows 120000 --changes-per-day 3000
```

The plan says, for the staged way, how many batches and hours the load takes - and **whether the catch-up
can converge at all**. If more rows change per slot than a batch holds, the delta can never read the gap
since the anchor inside one request (it would be `blocked_capacity` every hour). Then the plan says so, and
the options are a larger page limit, the exception way, or an offline snapshot taken closer to the
hand-over.

## 2. The states

```text
NOT_STARTED -> PLANNED -> RUNNING <-> PAUSED | BLOCKED
                            |
                            v
                     BASELINE_LOADED -> CATCHING_UP -> VERIFIED
```

* `PLANNED -> RUNNING` (`--start`) fixes the **anchor**: the moment the pass began, which is the upper bound
  of everything it reads. A snapshot's anchor is the moment it was *taken*.
* A **scope that has begun cannot be changed** (`ScopeChanged`): the scope is a fingerprint of the table,
  the date field, the lower bound, the columns written and the contract version. Pause and plan again.
* `BLOCKED` carries the reason (`blockage`); `--resume` continues after the last batch that committed.
* `BASELINE_LOADED` means the pass reached its anchor. It does **not** mean the table is current.
* `VERIFIED` is a statement with evidence (section 5), never a default.

## 3. Batches (the staged and exception ways)

```bash
python -m app.jobs.servicenow_bootstrap --start incident
python -m app.jobs.servicenow_bootstrap --run-batch incident      # one request, on the hourly budget
# only with an exception granted by the owner:
python -m app.jobs.servicenow_bootstrap --run incident --unbudgeted --confirm-exception \
    --max-batches 200 --max-rows 400000
```

* A batch reads up to `page_limit` rows **after the last row it read** - `(sys_updated_on, sys_id)`, the same
  compound position the delta keeps - up to the anchor. **It is not an offset.** A table that is edited
  while it is read shifts under an offset: a row that leaves the window moves the rest up one place, the
  one the page boundary skips is never read and, being unchanged, never picked up by the delta either.
* The instance's `X-Total-Count` on a batch is the number of rows still to come: `0` remaining, or fewer
  rows than the limit, ends the pass. The first batch's count is kept as `expected_rows`. The rows received
  can be fewer than that count: a row edited after the anchor left the window and is read by the delta.
* The budgeted batch claims the table's request in the slot like every other reader; a second batch in the
  same slot (or after the scheduler's own request) sends nothing (`slot_claimed`). While a table is loading
  it has no delta position on a new database, so the delta does not read it.
* A row that cannot be converted is **kept apart**, not dropped: it is counted in `rows_failed` and listed
  (up to 200) in `failures`, and it stops the hand-over until someone has looked at it.
* A failure (authentication, a 5xx, an answer without a required field) blocks the load; nothing is retried
  in the slot.

## 4. The offline way

```bash
python -m app.jobs.servicenow_bootstrap --plan incident --rows 120345 --strategy offline_import
python -m app.jobs.servicenow_bootstrap --start incident
python -m app.jobs.servicenow_bootstrap --import-dir D:\export\incident --table incident
```

The directory holds `*.json` (`{"result": [...]}` or a bare list) or `*.jsonl` files and, ideally, a
`manifest.json`:

```json
{"table": "incident", "exported_at": "2026-10-20T09:00:00+00:00", "row_count": 120345,
 "files": [{"name": "incident-0001.json", "rows": 50000, "sha256": "..."}]}
```

With a manifest, every file's checksum and row count and the total are checked **before anything is
written** (a mismatch blocks the load with the reason). Without one, `--exported-at` must say when the
snapshot was taken - it is never guessed from file times - and the load can show only that it read what was
in the files. The import is resumable (after the last committed batch) and idempotent (a row written twice
is the same row). A snapshot's anchor is `exported_at`; Table API rows are written through the same
conversion as every other path.

## 5. Hand-over, catch-up, verification

```bash
python -m app.jobs.servicenow_bootstrap --hand-over incident     # BASELINE_LOADED -> CATCHING_UP
# ... the hourly delta runs ...
python -m app.jobs.servicenow_bootstrap --verify incident        # CATCHING_UP -> VERIFIED
```

* **The hand-over places the delta's position at the anchor** - not at the end of the load, not at "now",
  and never backwards (a position already past the anchor stays). Whatever changed after the anchor,
  including rows already loaded and edited again, is what the delta reads next. It is refused while rows
  could not be loaded.
* **If the gap is larger than one request holds** the delta is `blocked_capacity`. `--new-pass` starts a
  further pass of the same engine from the delta's position to a new anchor, in batches, until the gap
  fits.
* **`--verify` requires evidence**: the delta's position is at or past the anchor; a delta round completed
  after the hand-over over a window that reaches the anchor; nothing the load could not take is
  outstanding (or the operator accepted it with `--accept-failures`, and the evidence says so). The
  evidence (`delta_run_id`, local row count, expected and received rows, failures) is stored on the load.

## 6. What it does not do

* It does not reset a position, delete a row, or read a table it was not asked to.
* It does not load the activity-children tables, attachments, the request variables or the Urgent
  journal. The variables take a baseline of their own (`servicenow_feed --bootstrap`) and read their
  history in the first round's one request; a history larger than one request needs a later `--since` or a
  larger answer (the pull sends no `sysparm_limit`; the instance's own default page of 10000 rows is the
  ceiling, so a window that holds more is read by a bootstrap, not by a schedule). The children have their own explicit catch-up.
* It does not make a second database a second budget. A clone or a replay has a ledger of its own, and two
  schedulers asking one instance would each think they are within budget: run a clone with the network to
  ServiceNow blocked, or under a single authority.
* It does not decide what "the whole scope" is. The scope is the operator's (`--since`, the datasets in the
  schema); a table older than the scope is simply not there.
* A table's history of *changes* (states, journal entries) is not in the Table API's current state. A
  baseline gives the current rows; it does not reconstruct what happened before.

## 7. Moving from the demonstration to the company

Start the company from an **empty database**. `servicenow_instance --adopt` only changes which instance the
database says it belongs to; it moves no data, no position and no claim, so adopting would leave the
demonstration's rows and positions among the company's. The sequence: empty database -> migrations -> plan
each table -> offline import (preferred) or staged batches -> hand-over -> the delta runs -> verify.
`historical_coverage` stays partial until a table is `VERIFIED`; a dashboard must not read "no old
requests" from a table that is not.
