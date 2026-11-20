# CloudVision

CloudVision is an internal, local-first cloud operations intelligence platform.
It consolidates operational knowledge from ServiceNow, WhatsApp exports and
Grafana into one PostgreSQL database and one web application, and is designed to
run in a closed network with no public internet access at runtime.

The authoritative project documents are:

- [`docs/PROJECT_SPEC.md`](docs/PROJECT_SPEC.md) - product and architecture specification
- [`docs/PHASES.md`](docs/PHASES.md) - phase-by-phase delivery plan
- `docs/phases/<n>/` - the prompt and implementation contract for each phase

---

## Current implementation status

**Phases 01-15 are complete.** The ServiceNow mirror is imported once and
kept current on a **10-minute** schedule. Change derived values are computed by
the ChangeForge lifecycle engine inside the sync transaction, and change
activities can be classified through the approved AI gateway; WhatsApp exports
are ingested without duplicate messages; the Change, Incident and Request
dashboards are live. No correlation dashboard exists yet.

**The Change contract below is ChangeForge's.** It supersedes the Phase 03-06
Change columns entirely: the derived columns are prefixed `db_`, the lifecycle
field is `u_state`, and the planned-duration source is `u_duration`. The
per-phase lists further down record what each phase delivered at the time and
are history, not current instructions - where one of them describes the Change
contract, this section and
[`docs/operations/SERVICENOW_INCREMENTAL_SYNC.md`](docs/operations/SERVICENOW_INCREMENTAL_SYNC.md)
are the authority.

The same applies to WhatsApp identity. Phase 08's list below describes a
**SHA-256 message fingerprint**; Phase 17.1 replaced it with `source_key`, and
[WhatsApp export ingestion](#whatsapp-export-ingestion) and
[`docs/operations/WHATSAPP_EXPORT_INGESTION.md`](docs/operations/WHATSAPP_EXPORT_INGESTION.md)
are the authority for what a message *is*, how a projection is published, and
how an export arrives.

Implemented in Phase 08:

- Streaming parser for exported WhatsApp chat history, bounded in memory
- Four explicit header formats; date order and timezone are configuration
- Multiline messages stay one message; Hebrew, emoji and URLs survive intact
- System events get no fabricated sender
- SHA-256 file identity, so a renamed export is not new content
- SHA-256 message fingerprint, so overlapping exports share canonical rows
- One occurrence row per appearance, per import
- Resumable after partial failure; nothing is ever deleted

Implemented in Phase 07:

- Local-only AI classification into the seven project change types
- Closed vocabulary: an invented category can never reach the database
- SHA-256 input fingerprint, so a sync calls no model unless the text changed
- Prompt-injection boundary, with fence tokens neutralised inside content
- Confidence threshold; a weak answer never overwrites a good label
- Full attempt provenance, including failures, with one current value
- Endpoint policy settled at start-up, with an explicit opt-in for a non-local endpoint
- Local backfill command with dry-run and forced reclassification

Implemented in Phase 06:

- Deterministic actual start/end derived from observed state transitions
- Reopen handling that keeps the original start and clears the stale end
- Planned/actual duration, unused and exceeded percentages, and finish delay
- Exact `Decimal` arithmetic with one documented rounding policy
- Strict NULL-vs-zero semantics, and no cap on the exceeded percentage
- Projection inside the existing sync page transaction - no second sync path

Superseded by ChangeForge: the column names, the lifecycle source (`u_state`,
not `state`), the planned-duration authority (`u_duration`, not
`end_date - start_date`), and the rebuild command, which no longer exists. The
reasoning above still holds; see "Change derived values" below for what runs
now.

Implemented in Phase 05:

- Watermark-driven incremental synchronisation - never `now - <interval>`
- One shared upper boundary per cycle, and a read-time overlap applied once
- Dedicated scheduler process, never started by the FastAPI application
- Overlap prevention in-process and across processes (advisory lock)
- Per-table failure isolation, with global failures aborting the cycle
- Observed `change_request` state transitions recorded without duplication
- Read-only `GET /api/sync/servicenow/status`; no sync-trigger endpoint

Implemented in Phase 04:

- Manual one-time historical import command, read-only toward ServiceNow
- Calendar-aware one-year ingestion window, recorded in the audit
- Stable paginated reads with batch upsert by `sys_id`
- CloudVision-derived columns preserved across re-imports
- Parent/child run audit and per-table watermark handoff

Implemented in Phase 03:

- Canonical PostgreSQL schema built from the verified ServiceNow discovery
- ServiceNow mirror tables using validated internal table and column names
- CloudVision-derived change columns, state history and classification model
- Provenance, synchronisation and cross-source identity tables
- WhatsApp canonical/occurrence split and pair-unique correlation
- One-person organisation model, and a DCI model allowing several links per
  site pair
- Duplicate protection enforced by PostgreSQL constraints

Implemented in Phase 02:

- Strictly read-only ServiceNow Table API adapter
- Manual schema discovery command and its report artifacts
- Validated source mapping consumed by later phases
- Tests proving CloudVision cannot write to ServiceNow

Implemented in Phase 01:

- FastAPI backend with a router layer and `GET /api/health`
- Centralised, typed configuration via `pydantic-settings`
- SQLAlchemy 2.x engine/session management with bounded connection timeouts
- Alembic migrations, with the local database made pgvector-ready
- Structured logging with request correlation and secret redaction
- React + TypeScript + Vite frontend that reports backend and database health
- Backend and frontend test suites, linting and formatting
- Docker Compose PostgreSQL for local development

Not implemented yet (later phases): WhatsApp conversation grouping and
correlation logic, embeddings and RAG, the Hebrew assistant, dashboards, the
activity coordination calendar, Grafana ingestion, and the cloud teams
editor. Their schema exists; their behaviour does not.

---

## Architecture

```text
Browser
   |
   v
React + TypeScript (Vite)
   |
   |  HTTP / JSON
   v
FastAPI  -->  PostgreSQL (pgvector-ready)
```

Source systems and AI gateways connect to the backend only. The browser never
receives credentials for ServiceNow, Grafana, PostgreSQL or an AI gateway
runtime.

---

## Prerequisites

- Python `>=3.12,<3.15`, as declared in `backend/pyproject.toml`.
  Currently developed and tested on **CPython 3.14.6**.
- Node.js 20 or newer. Currently tested on **Node 22.21** with npm 10.9.
- Docker Desktop, for the local PostgreSQL container
- `make` is optional; Windows users can use `scripts/dev.ps1` or the raw
  commands below

---

## Environment setup

CloudVision keeps **two separate environment scopes**, and this separation is a
security boundary rather than a convenience:

| File | Read by | Contains |
|---|---|---|
| `.env` (repository root) | backend, `docker compose` | database DSN, ServiceNow and Grafana credentials, app settings |
| `frontend/.env` | Vite | `VITE_*` only |

Vite inlines every `VITE_*` variable into the browser bundle and loads its env
file from the `frontend/` directory. It is therefore never pointed at the root
`.env`: doing so would pull `DATABASE_URL`, `SERVICENOW_PASSWORD` and
`GRAFANA_SERVICE_ACCOUNT_TOKEN` into the frontend build's environment scope.
Never give a backend secret a `VITE_` prefix.

Create both files:

```bash
cp .env.example .env
cp frontend/.env.example frontend/.env
```

```powershell
Copy-Item .env.example .env
Copy-Item frontend/.env.example frontend/.env
```

`.env` files are git-ignored and must never be committed. Only the
`.env.example` files are tracked, and they hold placeholders and clearly
non-production local development values.

`frontend/.env` is optional: the API client falls back to
`http://localhost:8000/api` when `VITE_API_BASE_URL` is unset.

The top of `.env.example` lists the few lines a company install changes. The company's own server,
step by step (in Hebrew): [`docs/operations/COMPANY_SETUP.he.md`](docs/operations/COMPANY_SETUP.he.md).

> **Database port.** The container publishes PostgreSQL on host port
> **5433** (`POSTGRES_HOST_PORT`), not 5432. A natively installed PostgreSQL
> commonly owns 5432, and the application would then silently connect to the
> wrong server.
>
> Inside Docker, PostgreSQL keeps its normal port. Processes on the **host**
> connect to `127.0.0.1:5433`; a future containerised service joining the
> compose network connects to `db:5432` and ignores the host port entirely.
>
> `DATABASE_URL` uses the IPv4 literal `127.0.0.1` rather than `localhost`.
> `localhost` resolves to both `::1` and `127.0.0.1`, so an unreachable
> database is attempted twice, doubling the time before `/api/health` reports
> it as down.

> **Password.** `POSTGRES_PASSWORD=local-development-only` is an illustrative
> value for a disposable local database. Change it for anything that is not
> throwaway local development.

---

## Start PostgreSQL

```bash
docker compose up -d db
docker compose ps
```

Wait until the service reports `healthy`.

The image is `pgvector/pgvector:pg16`, so the `vector` extension is available.
On first start the container also creates an empty `cloudvision_test` database
used by the opt-in integration tests.

Stop it with `docker compose down`, or `docker compose down -v` to also destroy
the data volume.

---

## Backend setup

```bash
cd backend
python -m venv .venv
```

Activate the environment:

```bash
source .venv/Scripts/activate
```

```powershell
.\.venv\Scripts\Activate.ps1
```

Install dependencies:

```bash
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

For a byte-for-byte reproducible environment, install from the pinned lock
instead:

```bash
python -m pip install -r requirements.lock.txt
python -m pip install --no-deps -e .
```

See [Dependency reproducibility](#dependency-reproducibility) for the
closed-network installation flow.

## Run database migrations

Migrations are always an explicit step. The application never runs them on
startup.

```bash
cd backend
alembic upgrade head
alembic current
```

`alembic current` should report `0001_enable_pgvector (head)`.

Verify that pgvector is enabled:

```bash
docker exec cloudvision-db psql -U cloudvision -d cloudvision -c "SELECT extname FROM pg_extension WHERE extname = 'vector'"
```

## Start the backend

```bash
cd backend
uvicorn app.main:app --reload
```

- API: <http://localhost:8000/api/health>
- Interactive docs (non-production only): <http://localhost:8000/docs>

---

## Frontend setup

```bash
cd frontend
npm ci        # `npm install` also works; `npm ci` honours package-lock.json exactly
npm run dev
```

The application is served on <http://localhost:5173> and shows the backend and
database status reported by `GET /api/health`.

---

## ServiceNow schema discovery

CloudVision mirrors ServiceNow tables using their real internal names. Those
names are discovered from the configured instance, never guessed - the planning
material refers to the same datasets inconsistently
(`request_change` vs `change_request`, `item_req_sc`, `on_updated_sys` vs
`sys_updated_on`).

### Read-only policy

CloudVision **never** creates, updates or deletes a ServiceNow record. Two
independent layers enforce it:

1. The adapter exposes only read operations. There is no generic
   `request(method, ...)` helper and no create/update/delete method.
2. A transport wrapper refuses any HTTP method other than `GET` **before** the
   request reaches the network, so even code that bypasses the adapter and
   uses the underlying HTTP client cannot write.

### Required environment variables

Set these in the repository-root `.env` (never in `frontend/.env`):

```dotenv
SERVICENOW_URL=https://your-instance.example.com
SERVICENOW_USERNAME=
SERVICENOW_PASSWORD=
```

`SERVICENOW_URL` must not embed credentials; a URL containing `user:password@`
is rejected at startup. Tuning variables (`SERVICENOW_MAX_RETRIES`,
`SERVICENOW_PAGE_SIZE`, and others) are documented in `.env.example`.

### Run discovery

Discovery is manual. It never runs on application startup, during migrations,
during tests, or on a schedule.

```bash
cd backend
python -m app.jobs.servicenow_discover
```

It performs a handful of tiny metadata and sample reads. **It does not import
historical data** - that is Phase 04.

Exit codes: `0` completed (warnings possible), `1` connection or
authentication failure, `2` ServiceNow not configured.

### Output

```text
docs/servicenow/discovery.json      machine-readable, versioned, consumed by Phase 03
docs/servicenow/SCHEMA_DISCOVERY.md human review report
```

Both are written atomically, so a failed run never leaves a partial artifact
and never overwrites a previous good report. Neither contains credentials.

### How ambiguity is represented

Discovery never guesses. Findings carry an explicit status:

| Level | Table status | Field status | Meaning |
|---|---|---|---|
| A | `verified` | `verified` | Confirmed by `sys_dictionary` metadata |
| B | `needs_review` | `candidate` | Inferred from a sample record; type unconfirmed |
| C | `unresolved` | `unresolved` | Neither method could confirm it |

A table that merely returns HTTP 200 is not accepted: it must also expose the
fields the dataset should have, otherwise it is listed under rejected
candidates with the reason.

To record a human decision discovery could not make, edit
`config/servicenow_source_overrides.toml`. That file holds schema mapping only
- the loader refuses it if a credential-like key appears - and its values win
over discovery output.

## Database schema

The canonical schema is created by Alembic migrations `0002`-`0004` and
documented in:

- [`docs/DATABASE_MODEL.md`](docs/DATABASE_MODEL.md) - design decisions and ER diagram
- [`docs/DATA_DICTIONARY.md`](docs/DATA_DICTIONARY.md) - every table and column, generated from the models

### Where the ServiceNow schema comes from

Mirror table and column names are **not** written by hand. They come from the
validated discovery in `docs/servicenow/discovery.json`, produced by the
Phase 02 command against the real instance. A test re-reads that artifact and
fails if the models drift from it.

This is why the schema uses `change_request` and `sc_req_item` rather than the
planning document's `request_change` and `item_req_sc`, and `sys_updated_on`
rather than `on_updated_sys`.

### Source facts versus CloudVision facts

| | Naming | Example |
|---|---|---|
| Source fact | the ServiceNow internal field name | `start_date`, `end_date`, `u_state`, `u_duration` |
| CloudVision-derived | prefixed `db_` | `db_actual_start_date`, `db_actual_duration`, `db_change_type` |

No ServiceNow field begins with `db_`, so the prefix is unambiguous.

The Change derived columns were a `_db` **suffix** before ChangeForge -
`date_start_actual_db`, `duration_actual_db`, `change_type_db`. Those columns
do not exist; migrations `0013`-`0016` are the record of their replacement.

### ServiceNow temporal formats

| ServiceNow type | Raw value | Semantic | Stored as |
|---|---|---|---|
| `glide_date_time` | `2026-06-13 02:38:20` | a UTC instant | `TIMESTAMPTZ` |
| `glide_date` | `2026-06-13` | a calendar date | `DATE` |
| `glide_duration` | `1970-01-08 06:55:44` | elapsed duration | `INTERVAL` |

The `1970-...` prefix on a duration is a wire encoding, **not a business
timestamp**: it means 7 days 6 hours 55 minutes 44 seconds. It is decoded at
ingestion and stored as an `INTERVAL` so `SUM`, `AVG` and comparisons work.

### Duration semantics

```text
planned duration = db_duration, decoded from the u_duration source field
actual duration  = db_actual_end_date - db_actual_start_date
```

Planned duration is **not** `end_date - start_date`. Phase 02 discovery
resolved `planned_duration -> u_duration`, a custom `glide_duration` column on
`change_request`, and ChangeForge made that the authority: a planned window can
be moved without changing how long the work was planned to take, and the two
were being conflated. A non-positive `u_duration` yields NULL rather than a
divisor that would fabricate a percentage.

The actual timestamps come from the ChangeForge lifecycle engine, comparing the
persisted old source row against the incoming one - entering `u_state = -1`
(Implement) sets the start, entering `u_state = 3` (Closed) sets the end.

`calendar_duration` is **not mirrored**. It is a different ServiceNow field,
inherited from the parent `task` table, and it was never renamed into
`u_duration`; the two were never one field. `work_start` and `work_end` are not
mirrored either.

### Before deploying against the company ServiceNow instance

The schema was verified against the development PDI, not production. Re-run
schema discovery against the real instance, compare it with the committed
`docs/servicenow/discovery.json`, report the differences, and apply any
required change through a reviewed Alembic migration. The database is never
modified automatically. See
[`docs/DATABASE_MODEL.md`](docs/DATABASE_MODEL.md#5-schema-drift-before-production-deployment).

### Duplicate protection

Enforced by PostgreSQL, not by application code: unique `sys_id` per mirror,
table-scoped `(source_name, source_table, source_record_id)`, unique WhatsApp
`source_key`, unique `(source_import_id, source_message_index)` occurrence,
unique conversation identity `(algorithm_version, gap, start_source_key)`,
and one correlation row per `(message, record)` pair. See
[`docs/DATABASE_MODEL.md`](docs/DATABASE_MODEL.md) for the reasoning.

### Regenerate the data dictionary

```bash
backend/.venv/Scripts/python scripts/generate_data_dictionary.py
```

## One-time ServiceNow historical import

Imports the previous year of ServiceNow records into PostgreSQL. **This
command reads ServiceNow only. It never modifies ServiceNow.**

Full operational detail lives in
[`docs/operations/SERVICENOW_INITIAL_IMPORT.md`](docs/operations/SERVICENOW_INITIAL_IMPORT.md).

### Prerequisites

- PostgreSQL migrated to head (`alembic current` reports `0016_change_display_names`)
- `SERVICENOW_URL`, `SERVICENOW_USERNAME`, `SERVICENOW_PASSWORD` in the
  repository-root `.env`
- A resolved discovery artifact at `docs/servicenow/discovery.json`

### Run it

```bash
cd backend
python -m app.jobs.initial_servicenow_import --dry-run     # validate, writes nothing
python -m app.jobs.initial_servicenow_import --confirm     # import
```

```powershell
cd backend
.venv\Scripts\python -m app.jobs.initial_servicenow_import --dry-run
.venv\Scripts\python -m app.jobs.initial_servicenow_import --confirm
```

Manual only. It never runs from application startup, a migration, the
scheduler, a container entrypoint, or the test suite. Without `--confirm`
nothing is contacted and nothing is written.

### Scope of the import

One calendar year back from the current time in `APP_TIMEZONE`, filtered on
`sys_updated_on` for all four datasets. That is an **ingestion boundary** -
which source rows get mirrored - not a business or dashboard date filter;
dashboards filter the mirrored data separately.

### Rerun and idempotency

Records are upserted by `sys_id`, so a rerun cannot duplicate them. After a
successful import the command refuses to run again without `--allow-rerun`:

```bash
python -m app.jobs.initial_servicenow_import --confirm --allow-rerun
```

A rerun over unchanged data reports `inserted: 0, updated: 0, unchanged: N`,
because a row is rewritten only when the incoming `sys_updated_on` is newer.

### Audit and watermark

Each run writes one parent `sync_runs` row plus one child per table, with the
exact window, counters and status, so a partial failure shows which table
failed.

On success each table's watermark is written to `sync_state` as the **exact**
import boundary, with no overlap subtracted. Overlap is a read-time concern:
the incremental sync will start from
`last_successful_watermark - SERVICENOW_SYNC_OVERLAP_SECONDS`. Applying it in
both places would compound.

### What is deliberately not calculated

The importer writes source facts and provenance only. It never computes
actual start/end, durations, unused or exceeded percentages, delay, or the AI
change type: the first two belong to the ChangeForge lifecycle engine, which
runs inside the incremental sync, and the last to classification. Values
already set in `db_*` columns survive a re-import untouched.

## Incremental ServiceNow synchronisation

Keeps the mirror current by re-reading only what changed, every 10 minutes.
**Reads ServiceNow only. It never modifies ServiceNow.**

Full operational detail lives in
[`docs/operations/SERVICENOW_INCREMENTAL_SYNC.md`](docs/operations/SERVICENOW_INCREMENTAL_SYNC.md).

### The window is never "now minus 10 minutes"

The cadence is 10 minutes; the query is not. Each table resumes from its
persisted watermark:

```
query_from = sync_state.last_successful_watermark - SERVICENOW_SYNC_OVERLAP_SECONDS
sync_to    = one timestamp captured once per cycle, shared by every table
```

A clock-based window looks equivalent and is not: two hours of downtime, a
failed cycle or a cycle that overran its interval would each leave a permanent
hole, and nothing about the following run would look unhealthy. The watermark
window simply covers more ground instead. A table with no watermark fails
loudly rather than defaulting - it needs the historical import first.

### Run the scheduler

A dedicated long-running process, deliberately **not** started by the FastAPI
application: uvicorn with several workers would otherwise run one scheduler per
worker, each believing it was the only one.

```bash
cd backend
python -m app.jobs.servicenow_sync_scheduler
```

```powershell
cd backend
.venv\Scripts\python -m app.jobs.servicenow_sync_scheduler
```

### Run one cycle by hand

```bash
cd backend
python -m app.jobs.servicenow_sync --dry-run               # writes nothing
python -m app.jobs.servicenow_sync --once                  # all four datasets
python -m app.jobs.servicenow_sync --once --table changes  # one dataset
```

```powershell
cd backend
.venv\Scripts\python -m app.jobs.servicenow_sync --dry-run
.venv\Scripts\python -m app.jobs.servicenow_sync --once
.venv\Scripts\python -m app.jobs.servicenow_sync --once --table changes
```

Both paths call the same service, including the advisory lock, so a manual run
alongside the scheduler cannot produce two overlapping cycles. Exit code `0`
also covers "another cycle already holds the lock" - that is normal on a
30-minute schedule, not a failure.

### Check freshness

```bash
curl http://localhost:8000/api/sync/servicenow/status
```

Read-only, and it never contacts ServiceNow: everything comes from
`sync_state` and `sync_runs`, so a source outage cannot also take down the
endpoint that reports it. Each table is reported as `fresh`, `delayed`,
`stale` or `never_synced`, with `overall` as the worst case.

There is deliberately **no** endpoint that triggers a sync. The API has no
authentication yet, so an unauthenticated trigger would let anyone who can
reach CloudVision drive request traffic at the ServiceNow instance.

### Overlap prevention

| Guard | Covers |
|---|---|
| APScheduler `max_instances=1` | a cycle in this process overrunning its interval |
| PostgreSQL `pg_try_advisory_lock` | a second process: a manual run, another host, a stale container |

### Failure isolation

Authentication, connectivity, throttling and 5xx failures abort the cycle -
the remaining tables would fail identically, and retrying a rejected
credential risks locking the account. Everything else is table-specific: a
403, a missing table, schema drift or a conversion error fails that table
while the others still sync. A table that does not complete keeps its previous
watermark, so the next cycle re-reads the same window.

### Change derived values

Full operational detail lives in
[`docs/operations/CHANGE_TIMING_METRICS.md`](docs/operations/CHANGE_TIMING_METRICS.md).

Change is the one dataset whose derived values are computed **during** the
sync, in the same transaction as the source write:

```text
db_duration                  decoded from u_duration; NULL if not positive
db_actual_start_date         set on entering u_state -1 (Implement)
db_actual_end_date           set on entering u_state 3 (Closed)
db_actual_duration           db_actual_end_date - db_actual_start_date
db_actual_unused_percents    planned time not used, when it finished early
db_actual_percents_exceeded  planned time overrun, uncapped
db_delay_duration            how much later than end_date it finished
```

The ChangeForge lifecycle engine compares the persisted **old** source row
against the incoming **new** one. That comparison is only possible before the
upsert overwrites the old row, which is why it cannot be a later pass -
`sys_updated_on` says which row to inspect, never which field moved.

`change_state_history` is still recorded, for audit. It is no longer the
authority for the timing: a table of observed transitions cannot express "the
planner moved `start_date` yesterday", which under this contract overrides an
observed Implement timestamp.

The lifecycle values are the instance's custom `u_state` (`-5, -3, -2, -1, 3,
4`), validated at the ingestion boundary. A value outside them fails that table
for the cycle and leaves its watermark untouched, so the window is re-read
rather than skipped. The built-in `state` column is not read for Change at all.

Incident, Problem and Request Item have no derived values; their `*_db`
columns do not exist.

### Nothing is inferred from the current state alone

A change CloudVision has not seen move keeps NULL derived values, even when it
is Closed right now. There is no old row to compare the incoming one against,
and deriving a close time from the current `u_state` and `sys_updated_on`
would put a confident, wrong timestamp on most of the imported year.

### NULL and zero mean different things

```text
NULL = cannot be calculated from what is known
0    = calculated, and the measured deviation is zero
```

Delay is also independent of the duration percentages: a change that starts
early and runs long can exceed its planned duration and still finish before
its planned end.

### When it runs

Inside the incremental-sync page transaction, for every accepted change row -
not only those with a state change, because moving `u_duration` alters the
planned duration and both percentages on its own. A failed derivation rolls
the page back and leaves the watermark where it was.

### There is no rebuild command

`app.jobs.rebuild_change_timing_metrics` existed under the Phase 06 contract
and was removed with it. ChangeForge derives from an old-versus-new source
comparison, so there is nothing for a standalone pass to recompute: a rebuild
would have only the current row to look at, which is precisely the input that
cannot answer the question.

Historical rows carry NULL derived values until ServiceNow updates them and a
sync cycle observes the change. That is deliberate - the alternative is
inventing a start time for work nobody watched happen.

## Change-type classification

Classifies each change activity into one of the seven project categories with
a **local** model. Off by default; everything else works unchanged without it.

Full operational detail lives in
[`docs/operations/CHANGE_TYPE_CLASSIFICATION.md`](docs/operations/CHANGE_TYPE_CLASSIFICATION.md).
Turning the AI assistant on - the gateway, the embedding backend, the readiness
endpoint and what each reason code means - is
[`docs/operations/AI_ASSISTANT.md`](docs/operations/AI_ASSISTANT.md).

### Local AI only

```dotenv
DEPLOYMENT_PROFILE=development
AI_LLM_GATEWAY_TYPE=litellm
AI_LLM_BASE_URL=
AI_LLM_API_KEY=
AI_CLASSIFIER_MODEL=
AI_ALLOW_EXTERNAL_DEV=false
AI_DATA_POLICY=synthetic_only
CHANGE_CLASSIFICATION_MIN_CONFIDENCE=0.70
```

Under `development` the endpoint must be loopback or a host named in
`AI_INTERNAL_HOST_ALLOWLIST`. Anything else is refused while settings load —
when the client is built, not when the first record is sent — unless
`AI_ALLOW_EXTERNAL_DEV=true` says out loud that leaving the machine is
intended. That flag is the whole of the rule: `AI_DATA_POLICY` is a
declaration about records and does not authorise or refuse a URL. There is no
private-address rule and no DNS lookup either, deliberately — an address that
resolves privately today is not an approval, and trust that depends on where
the process happens to be running is not trust.

Under `company` the endpoint must be https with an allowlisted host, and there
is no allow-all fallback. That is the case the product is built for: the
target network has no internet access, and a change description is customer
data.

The client speaks the OpenAI-compatible `/v1/chat/completions` shape that
Ollama, llama.cpp and vLLM all provide, so no vendor SDK is involved and no
model is ever downloaded by the tests.

### A closed vocabulary

תחזוקה, שדרוג, גיבוי ושחזור, מיגרציה, גריטה, חידוש תעודות, טיפול בתקלה - and
nothing else. The stored value is the Hebrew label itself; the English names
above were the pre-ChangeForge taxonomy and are not translated forward. There
is no `Other` or `Unknown`: that would turn "the classifier could not decide"
into a category dashboards would count. An answer outside the seven is
rejected, and `db_change_type` stays as it was.

The model is given the title and the description, and nothing else. The
instance's own activity type `u_type` is a separate source fact - never
written by CloudVision, and not evidence: there is no mapping between its
three values and these seven, in either direction. `implementation_plan` is
not mirrored at all. Team and service are mirrored but withheld, because they
say who owns the work rather than what it is.

### The model is rarely called

Every record is fingerprinted (SHA-256) over exactly the normalised text the
prompt would contain. A sync that only advanced `sys_updated_on`, moved a
planned date, changed `u_state`, reassigned the change to another group or
recomputed a `db_*` value produces the same fingerprint and calls nothing. An
edited title or description does.

The classifier's inputs are `short_description` and `description`, and nothing
else. `implementation_plan` and the built-in `type` are not mirrored at all any
more, so they cannot reach it. `assignment_group` and `business_service` are
mirrored - for Change, as display names, because they are dashboard dimensions
- and they still take no part in the prompt or the fingerprint: reassigning a
change is not a change of what it is about. There is no team-name lookup;
`teams.servicenow_group_sys_id` is not part of the Change contract.

### An AI outage cannot stall synchronisation

Classification runs **after** the sync page commits, in its own transaction,
and never raises. A model that is down costs a column of NULLs and a trail of
`model_unavailable` attempts - never a held-back watermark. The previous
accepted label survives, and the record stays eligible for retry.

An unexpected classifier *bug* is treated differently from an AI failure mode:
the sync still succeeds, but the exception is caught per change, persisted as
`internal_validation_error`, and logged at ERROR with the change `sys_id` and a
traceback. It is isolated, never silent.

### Backfill

```bash
cd backend
python -m app.jobs.classify_changes --dry-run
python -m app.jobs.classify_changes --confirm
python -m app.jobs.classify_changes --confirm --force
```

```powershell
cd backend
.venv\Scripts\python -m app.jobs.classify_changes --dry-run
.venv\Scripts\python -m app.jobs.classify_changes --confirm
```

Local PostgreSQL and the approved LLM gateway only: no ServiceNow request, no
sync run, no watermark change. Configured with `AI_LLM_BASE_URL` and
`AI_CLASSIFIER_MODEL`.

The exit code says whether the classification an operator asked for actually
ran. `3` means no gateway is configured, `4` that another run held the lock and
this one did nothing, and `5` that it ran but the gateway failed for some
records - each distinct from `1`, which means the run itself failed. A model
that answers "I am not confident" has done its job and does not move the code;
a gateway that does not answer has not.

## WhatsApp export ingestion

Imports exported WhatsApp chat history from `input-export/` without ever
duplicating a message that two exports both contain.

Full operational detail lives in
[`docs/operations/WHATSAPP_EXPORT_INGESTION.md`](docs/operations/WHATSAPP_EXPORT_INGESTION.md).

```bash
cd backend
python -m app.jobs.ingest_whatsapp_export --dry-run
python -m app.jobs.ingest_whatsapp_export --confirm
python -m app.jobs.ingest_whatsapp_export --confirm --file input-export/chat.txt
```

```powershell
cd backend
.venv\Scripts\python -m app.jobs.ingest_whatsapp_export --dry-run
.venv\Scripts\python -m app.jobs.ingest_whatsapp_export --confirm
```

Local files and the local database only - no ServiceNow, no Grafana, no model,
no network. **No export file is ever deleted or moved.**

### Two exports, one conversation

Exports overlap: each is the whole history up to its export time. Counting
messages must not inflate, so identity is split in two.

```text
Export A = M1 M2 M3
Export B = M1 M2 M3 M4 M5

whatsapp_messages             5 rows   (logical messages)
whatsapp_message_occurrences  8 rows   (appearances)
```

A message's identity is `source_key`: `(epoch_seconds << 20) | ordinal`, one
ordered `BIGINT` holding when the message was sent and where it sat within that
second - and nothing about where it was seen. A file's identity is the SHA-256
of its exact bytes, so a re-downloaded export under a new name is recognised as
the same content rather than imported again.

Because the key is ordered, it is also the ingestion watermark: "everything
after `source_key > :watermark`" is exact even when several messages share one
second, which a timestamp alone cannot express. That is what makes ingestion
incremental - a successor export skips its historical portion before
normalising anything or touching the database.

It replaced a SHA-256 fingerprint over timestamp, kind, sender and normalised
body, which is why six columns went with it in migration
`0027_whatsapp_source_key`. See
[`docs/architecture/WHATSAPP_COLUMN_REVIEW.md`](docs/architecture/WHATSAPP_COLUMN_REVIEW.md)
for the reversal and its reasoning.

The import identity still carries the semantic versions:

```text
source_identifier = "<parser_version>+<message_version>+<noise_version>:<file_sha256>"
```

Keying it on the digest alone would have meant a semantics change could never be
applied to an already-imported file. A bump makes a file *eligible* for
deliberate reprocessing; actually reprocessing it is refused until the previous
reading is cleared, because the same lines take different keys under new rules
and importing on top of the old reading would store both. `--reinterpret` is the
operator command that does the clearing.

`message_version` was called `fingerprint_version` until the fingerprint
architecture was retired. The value did not change with the name - it is written
into every stored identifier - and what it names is which rules turn a parsed
line into a stored message, not a hashing scheme.

### Two markers the export writes about itself

WhatsApp appends `<This message was edited>` to a message that was edited. The
marker is removed from the stored body.

Stripping it mattered more under the old identity than it does now: an export
taken before an edit and one taken after carry the same message, and leaving the
marker in hashed them differently, producing exactly the duplicate that hash
existed to prevent. That change to canonical identity is why `message_version`
reached `whatsapp-message-v2`. Under `source_key` the message keeps its identity
regardless, because the key is its position in time rather than a hash of its
text - but the marker is still removed, because it is an artefact WhatsApp
appends rather than something anybody typed.

The `edited` flag itself is no longer stored: it was `false` for every row in
the corpus and nothing read it.

What the message said *before* the edit is not stored, because the export does
not contain it. Nothing is reconstructed and no field implies otherwise.

`צוות NOC כתבו:` at the start of a message marks an official NOC update, and it
is the **only** thing that does. Sender identity establishes nothing: one
person relays everything in this deployment, so treating a name as authority
would mark the entire export official. A message quoting the phrase mid-text is
not an NOC update either — the marker is anchored to the start of the message.

### WhatsApp never overrides ServiceNow

Chatter about a change is evidence, not the lifecycle. A message saying an
activity was approved for 12:00 does not set a state, a planned start or an
actual end. The ingestion path writes `whatsapp_messages` and
`whatsapp_message_occurrences` and has no reference to any ServiceNow mirror at
all, which is what makes the rule structural rather than a convention.

### Configuration is explicit

```dotenv
WHATSAPP_EXPORT_DIR=input-export
WHATSAPP_EXPORT_DATE_ORDER=DMY
WHATSAPP_EXPORT_TIMEZONE=
```

`05/06/2026` is the fifth of June or the sixth of May depending on who
exported it, and the file cannot tell you which - so date order is configured,
never inferred. Export timestamps carry no offset, so the timezone is
configured too rather than taken from the machine.

### Known limitation

A system event containing `": "` is structurally identical to an authored
message, so `Security policy changed: only admins can edit` parses with
sender `Security policy changed`. The export format carries no marker to tell
them apart. This is documented and pinned by a test rather than patched with a
language heuristic. `kind = authored` means "matched the authored grammar" -
it is not verified person identity, and Phase 09 must treat it conservatively.

### Safety

Reruns are no-ops, partial failures resume, a file still being copied is
refused, and invalid UTF-8 fails loudly rather than importing mangled text.
Nothing is deleted.

## WhatsApp conversation grouping and ServiceNow correlation

Turns a stored export into conversations, and decides which messages are about
which ServiceNow records.

Full operational detail lives in
[`docs/operations/WHATSAPP_CORRELATION.md`](docs/operations/WHATSAPP_CORRELATION.md).

```bash
cd backend
python -m app.jobs.build_whatsapp_correlations --dry-run
python -m app.jobs.build_whatsapp_correlations --confirm
python -m app.jobs.build_whatsapp_correlations --confirm --source-import-id 12
```

```powershell
cd backend
.venv\Scripts\python -m app.jobs.build_whatsapp_correlations --dry-run
.venv\Scripts\python -m app.jobs.build_whatsapp_correlations --confirm
```

Local PostgreSQL only - no ServiceNow, no Grafana, no model, no network. A
pasted ServiceNow URL is text that may contain a `sys_id`; it is never fetched.
No WhatsApp or ServiceNow source row is ever modified.

There is no schedule. Correlation is a projection of stored data, so it runs
when an operator has a reason: a new export, a corrected gap, or a ServiceNow
sync that filled in a record.

### The canonical stream is the source, and publication is the authority

Grouping reads `whatsapp_messages` ordered by `source_key`. It used to read one
import's occurrence rows instead - "the newest successful import is the
snapshot" - which worked only while every import carried the whole export.
Ingestion is incremental now: an import writes occurrences for the messages it
*introduced*, so the newest import is the last upload's tail, and scoping the
projection to it would have deleted every older message from the Big Project
page and the search index at the second upload.

Exports overlapping is handled by the key rather than by choosing an import: the
same real-world message resolves to the same `source_key`, so a repeated line is
one canonical row and the stream has no duplicates to group over.

What a reader sees is the **published** projection, `published_source_key`, not
"the latest successful import". A successful ingestion is a claim that bytes
were stored; publication advances in the same transaction as the groups it
names. An ingestion whose grouping then failed used to become the selected
projection and take the page from one message to none.

`source_import_id` on a conversation group says which run last wrote it. It is
provenance, and nothing selects by it.

### Conversations are bursts

```text
gap <= WHATSAPP_CONVERSATION_GAP_MINUTES  ->  same conversation
gap >  WHATSAPP_CONVERSATION_GAP_MINUTES  ->  new conversation
```

Default 30 minutes; equality stays together. No topic detection and no AI -
the rule is deterministic, so a rebuild is idempotent, and explainable, so an
operator can check it against the export.

A group's identity is `(import, algorithm version, gap, start index)`,
enforced by a partial unique index. Changing the gap therefore produces a
genuinely different grouping and replaces the previous one rather than sitting
beside it.

### Correlation is exact, plus one inference

```text
candidate extraction   (generous, meaningless on its own)
+ exact local lookup   (the only authority)
= explicit evidence
```

A record number or `sys_id` in a message is resolved against the four local
mirrors. Exactly one match is a link; none is `unresolved` (usually a record
the mirror has not synchronised yet - a later rerun finds it); more than one
is `ambiguous` and links nothing, because `sys_id` is unique only *within* a
table and a `number` is not globally unique either.

The one inference: if every explicit reference in a conversation points at the
same record, the rest of that conversation is taken to be about it too -
replies routinely omit the change number. If the conversation names two
records, nothing propagates. Guessing which reply belongs to which is exactly
the fabrication this system exists to avoid.

No fuzzy matching, no embeddings, no model, no person identity.

### One link, many signals

A message naming both the number and the `sys_id` of one record produces **one
link with two signals**, not two links - the pair `(message, record)` is
unique. Evidence is deterministic and carries no timestamp, so a rerun writes
byte-identical JSONB. A rebuild replaces only the signals it owns and
preserves anybody else's; a link left with no evidence is deleted.

### Safety

`--confirm` is required to write, and a PostgreSQL advisory lock stops two
rebuilds racing. The projection is computed and published in one transaction,
so a failure leaves the previous one intact. `--dry-run` reports exactly what
a real run would do and writes nothing.

## Offline knowledge packs

Answering a question about this company's cloud sometimes needs background the
company's own records do not contain — what a consumer group is, why a
certificate expiry breaks SSO. That background is **carried in**, never fetched.

Full operational detail lives in
[`docs/operations/OFFLINE_KNOWLEDGE.md`](docs/operations/OFFLINE_KNOWLEDGE.md);
the packs that ship with the repository are described in
[`knowledge-packs/README.md`](knowledge-packs/README.md).

```bash
python -m app.jobs.knowledge_import knowledge-packs/cloud-technologies --dry-run
python -m app.jobs.knowledge_import knowledge-packs/cloud-technologies --confirm
```

```powershell
backend\.venv\Scripts\python -m app.jobs.knowledge_import knowledge-packs\cloud-technologies --dry-run
backend\.venv\Scripts\python -m app.jobs.knowledge_import knowledge-packs\cloud-technologies --confirm
```

A pack is a directory holding `manifest.json` and Markdown or plain-text
documents, prepared on a connected machine and copied across. The job opens
local files, hashes them and writes rows — **it makes no HTTP request of any
kind**, at import or at query time. Production runs disconnected, so a job that
quietly reached for the network would pass on the machine that built the pack
and fail in the only environment that matters. A `source_reference` may hold a
URL because citing a source is honest; it is stored as text and never resolved.

No model is trained, tuned or changed. Documents are embedded by the same model
everything else is.

### General knowledge never outranks company truth

Retrieved evidence carries one of four `source_kind` values:

```text
servicenow          changes, incidents, problems, requested items
whatsapp            operational conversations from an imported export
company_knowledge   service profiles, customers, customer systems
general_knowledge   carried-in reference material
```

The first three describe this deployment. The fourth explains how a technology
works anywhere and says nothing about what this company runs, so it is ordered
behind everything company-sourced before evidence is numbered, and its source
card is marked apart. A page about PostgreSQL replication can easily embed
closer to "how is PostgreSQL replicated here" than this company's own service
profile does — and arriving as `S1` would make it the first thing read and the
most likely thing quoted.

Nothing is dropped: reference material is still retrieved and still cited. It
is offered second, and company evidence wins wherever the two disagree.

### Versions, retirement and re-imports

Re-importing an identical pack is a no-op — the manifest hash identifies a pack
by content. Changed content supersedes: a new version becomes current and the
old row is kept, because an answer that cited a document has to stay checkable.
A partial unique index guarantees at most one current version per canonical key.

A key absent from a manifest is **not** retired; packs get split and renamed,
and treating absence as withdrawal would empty a library because somebody
reorganised a folder. Retirement is an explicit `retired` list.

No knowledge body ships in a migration. Migration `0020` creates the tables and
inserts nothing.

### Safety

`--confirm` is required to write; without it nothing is read. The pack is
validated whole before a session opens, and the write is one transaction — a
failure stores nothing but a `knowledge_imports` row explaining it. Output is
safe to paste into a ticket: pack id, version, a hash prefix and counts, with
no local paths and no document bodies. Only carry material you have the right
to, record the licence, and do not paste sources — CloudVision has no scraper
and mirrors no websites.

Documents reach answers only after a search-index rebuild, which publishes a
new generation through the usual fail-closed lifecycle.

## Run tests

Backend unit tests need no database:

```bash
cd backend
pytest
```

Schema and database integration tests are opt-in and skipped unless
`TEST_DATABASE_URL` points at a disposable database that has been migrated:

```bash
cd backend
DATABASE_URL=postgresql+psycopg://cloudvision:local-development-only@127.0.0.1:5433/cloudvision_test alembic upgrade head
```

Then:

```bash
cd backend
TEST_DATABASE_URL=postgresql+psycopg://cloudvision:local-development-only@127.0.0.1:5433/cloudvision_test pytest -m integration
```

```powershell
cd backend
$env:TEST_DATABASE_URL = "postgresql+psycopg://cloudvision:local-development-only@127.0.0.1:5433/cloudvision_test"
pytest -m integration
```

**Set `DATABASE_URL` to the same value for a whole-suite run.** A handful of
tests take an advisory lock through the *application* engine and write through
the injected session factory - the ChangeForge cutover stages are the clearest
case - so the two engines must name the same database or the test locks one and
writes another. `tests/database_safety.py` refuses rather than letting that run,
which is why a suite started with only `TEST_DATABASE_URL` set reports thirteen
setup errors and one failure that are the guard doing its job, not defects:

```powershell
cd backend
$dsn = "postgresql+psycopg://cloudvision:local-development-only@127.0.0.1:5433/cloudvision_test"
$env:DATABASE_URL = $dsn
$env:TEST_DATABASE_URL = $dsn
pytest
```

Both must name the **test** database. The guard also refuses any name that does
not end in `_test`, so pointing either at development fails closed.

Frontend:

```bash
cd frontend
npm run test:run
```

## Lint and format

```bash
cd backend
ruff check .
ruff format .
```

```bash
cd frontend
npm run lint
npm run format
npm run typecheck
```

## Dependency reproducibility

CloudVision must eventually be installed on a host with no internet access, so
both halves of the stack pin their dependency graph.

**Frontend** - `frontend/package-lock.json` is committed. Use `npm ci`, which
installs exactly the locked tree and fails if `package.json` and the lock file
disagree.

**Backend** - `backend/requirements.lock.txt` is committed: a fully pinned
`pip freeze` of the verified environment, covering runtime and dev
dependencies. `pyproject.toml` remains the source of truth for version ranges;
the lock records one resolved, tested set. Regenerate it after changing
dependencies:

```bash
make backend-lock
```

```powershell
./scripts/dev.ps1 backend-lock
```

### Closed-network installation

On a machine with internet access, matching the target host's OS and CPython
version, mirror the wheels:

```bash
cd backend
pip download -r requirements.lock.txt -d wheelhouse
```

Transfer `wheelhouse/` to the closed-network host, then:

```bash
pip install --no-index --find-links wheelhouse -r requirements.lock.txt
pip install --no-deps --no-index -e .
```

Wheels are interpreter- and platform-specific, so the wheelhouse must be built
for the same OS and Python version as the target.

Locking uses nothing but `pip` and `npm`; no additional tooling is required.

## Task shortcuts

With `make`:

```bash
make help
make db-up
make migrate
make backend-dev
make frontend-dev
make test
make lint
```

Without `make`, on Windows:

```powershell
./scripts/dev.ps1 help
./scripts/dev.ps1 setup
./scripts/dev.ps1 db-up
./scripts/dev.ps1 migrate
./scripts/dev.ps1 test
```

---

## Repository structure

```text
.
├── backend/
│   ├── app/
│   │   ├── api/             # router, routes, shared dependencies
│   │   ├── core/            # config, logging, middleware, error handling
│   │   ├── db/              # declarative base, engine/session, health probe
│   │   ├── models/          # ORM models
│   │   ├── schemas/         # Pydantic request/response models
│   │   ├── services/
│   │   │   ├── servicenow/  # read-only adapter, discovery, source mapping
│   │   │   ├── sync/        # watermark, locking, incremental sync, status
│   │   │   ├── whatsapp/    # export selection, parsing, canonical ingestion
│   │   │   ├── whatsapp_correlation/  # grouping, evidence, ServiceNow links
│   │   │   └── knowledge/   # offline pack reading and versioned import
│   │   ├── jobs/            # commands and the sync scheduler process
│   │   └── main.py
│   ├── alembic/             # migration environment and versions
│   ├── tests/               # api / core / db / servicenow / sync / schema suites
│   ├── alembic.ini
│   ├── pyproject.toml       # dependency ranges, tooling config
│   └── requirements.lock.txt
├── frontend/
│   ├── src/
│   │   ├── api/             # typed API client and queries
│   │   ├── components/      # shared presentational components
│   │   ├── features/        # feature-scoped UI
│   │   ├── pages/           # route components
│   │   ├── styles/
│   │   └── types/
│   ├── tests/
│   ├── .env.example         # VITE_* only - no backend secrets
│   └── package-lock.json
├── config/                  # approved source mapping overrides (no secrets)
├── docker/postgres/         # container initialisation SQL
├── docs/                    # project specification, phase plan, phase contracts
│   ├── operations/          # runbooks (import, sync, timing, classification,
│   │                        #           WhatsApp ingestion and correlation)
│   └── servicenow/          # generated discovery artifacts
├── input-export/            # WhatsApp exports (git-ignored, never committed)
├── knowledge-packs/         # offline general-knowledge packs, imported by hand
├── scripts/                 # developer helper scripts
├── docker-compose.yml
├── Makefile
└── .env.example             # backend / infrastructure environment
```

---

## Security rules

- All secrets live in environment variables. `.env` is git-ignored; only
  `.env.example` is committed, and it holds placeholders.
- `DATABASE_URL` and every source-system credential are held as secret types and
  are never logged, serialised into API responses, or included in the settings
  summary written at startup.
- Structured logs redact credential-like fields; request headers and bodies are
  never logged.
- Unexpected server errors return a generic JSON payload with a request id, no
  stack trace and no connection details.
- CORS is an explicit allow-list from `FRONTEND_ORIGIN`; wildcard origins are
  discarded, and production refuses to start without an explicit origin.
- The frontend has its own environment scope. Vite loads `frontend/.env` and is
  never pointed at the repository-root `.env`, so backend secrets cannot enter
  the browser build. No backend secret may carry a `VITE_` prefix.
- The browser bundle contains no source-system credentials. All adapters stay
  server-side.
- Authentication and RBAC are deferred to the production-hardening phase.

## ServiceNow read-only policy

CloudVision **never** creates, updates or deletes records in ServiceNow. The
adapter exposes read operations only, and a transport guard refuses every
non-GET method before any network I/O. See
[ServiceNow schema discovery](#servicenow-schema-discovery) for details, and
`backend/tests/servicenow/test_read_only.py` for the tests that enforce it.

## Closed-network goal

Production must run without public internet access. Dependencies are installed
during development, but no runtime behaviour may depend on a public SaaS
service. Question answering will use the company's approved AI gateway and
locally indexed company data only - never a public inference endpoint.

---

## Phase development workflow

Work proceeds one phase at a time. Before implementing phase `N`, read all of:

1. `docs/PROJECT_SPEC.md`
2. `docs/PHASES.md`
3. `docs/phases/<N>/PHASE_<N>_PROMPT.md`
4. `docs/phases/<N>/PHASE_<N>_IMPLEMENTATION.md`

A phase is finished only when its acceptance criteria hold, tests and linters
pass, and the repository is in a working state. Do not implement future-phase
features early.
