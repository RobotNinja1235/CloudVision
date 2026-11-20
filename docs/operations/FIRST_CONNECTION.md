# Installing on an empty database and connecting to a ServiceNow instance for the first time

For the company's own server - from an empty Linux machine to a system that runs all day, with every
command and every value of `.env` - and for someone who does not program, in Hebrew:
[`COMPANY_SETUP.he.md`](COMPANY_SETUP.he.md). This document is the reference behind it.

Every command below is a command of this repository (`python -m app.jobs.<name> --help` lists the
flags). Run them from `backend/` with the virtual environment active, with the configuration of the
installation in the process environment or in `.env` at the repository root (secrets are read from
there and are never printed by any command here). Nothing in this document writes to ServiceNow.

Verified on 2026-10-19 by a fresh-start rehearsal against the demonstration instance
(`dev285329.service-now.com`) with a brand-new empty database: see `docs/operations/REHEARSAL_2026-10-19.md`
for what was proved at each step and what was not. The company's own configuration and permissions are
the operator's to fill in; nothing here assumes access to them.

## 0. Decide before you start

| Question | Answer | Why it matters |
|---|---|---|
| Is another CloudVision database already reading this instance? | yes: set `SERVICENOW_HANDOFF_REQUIRED=true` and follow section 6 | the instance has one hourly budget per table however many databases ask it |
| Which profile? | `DEPLOYMENT_PROFILE=company` selects the registry profile `company` (`SERVICENOW_SCHEMA_PROFILE` overrides) | the profile binds the fields the company uses (`u_requested_for`, `u_internal_info`, ...) |
| Which zones? | `APP_TIMEZONE`, `SERVICENOW_TIMEZONE`, `SERVICENOW_API_ACCOUNT_TIMEZONE`, `SERVICENOW_QUERY_LITERAL_ZONE` | `docs/operations/TIME_ZONES.md`; only the last one changes what is sent. Set the first three to the zone the instance shows people, so a person reads one hour in both; `servicenow_time_report` proves it from the first rounds' answers |
| First load: API, or an export? | `docs/operations/BOOTSTRAP.md`, section 1 | an export costs no request; staged API costs one per table per slot |

A first connection is **not** `servicenow_instance --adopt` of a database that holds demonstration data:
adopting moves no data, positions or claims. The company starts from an empty database.

## 1. Preflight (no network, no ServiceNow)

```bash
python --version            # >=3.12,<3.15
node --version              # >=20 (only for the frontend)
python -m app.jobs.cloudvision_doctor --ports 8000 5173
```

The doctor reads the configuration and the database of this installation and prints what is missing, in
the order a first connection needs it. Before a database exists it fails on the connection - that is the
expected first output.

## 2. The database

Create an empty database on the PostgreSQL 16 server with the `vector` extension available. Using the
repository's container:

```bash
docker compose up -d db
docker exec cloudvision-db psql -U cloudvision -d postgres -c "CREATE DATABASE <name> OWNER cloudvision"
docker exec cloudvision-db psql -U cloudvision -d <name> -At -c "select count(*) from information_schema.tables where table_schema='public'"
```

The last command must print `0`. Set `DATABASE_URL` to the new database (IPv4 literal `127.0.0.1`, see
`README.md`).

## 3. Migrations, from the beginning to head

```bash
alembic upgrade head
alembic current
```

The revisions apply in a couple of seconds on an empty database and `alembic current` ends with the head
revision (`0058_general_sync` on 2026-11-11). Never `alembic stamp` a database that has no schema. The technical rows
that exist afterwards are `alembic_version` (1), `change_type_values` (14, the closed vocabulary of change
types) and `whatsapp_sync_state` (1, the singleton cursor row); there are no business rows.

## 4. Configure the source (still no request)

Set in the environment (see `.env.example` for each): `SERVICENOW_URL`, `SERVICENOW_USERNAME`,
`SERVICENOW_PASSWORD` (a read-only API account), `DEPLOYMENT_PROFILE`, the zones above. Then:

```bash
python -m app.jobs.cloudvision_doctor
python -m app.jobs.servicenow_instance --status
python -m app.jobs.servicenow_request_audit --lineage > lineage.json
python -m app.jobs.servicenow_request_audit --metadata-script
```

`--metadata-script` prints one read-only server script. The operator runs it once in the instance's
*Scripts - Background* and saves the single `CLOUDVISION_FIELD_AUDIT` line it prints to a file, then:

```bash
python -m app.jobs.servicenow_request_audit --check-metadata field_audit.txt
```

That is the check that every field the system asks for exists on the instance with the type the registry
declares (the instance is the authority; the registry is what is checked). Do this before the first load.

## 5. The two checks that cost one request each

Run these only after the first load of `incident` (they need two mirrored rows; not `sys_user_group` - since
2026-11-07 its rows are filled from the records and carry a record's clock, not the group's own) and, for a
shared instance, after the handoff:

```bash
python -m app.jobs.servicenow_time_canary --table incident                # shows the query, sends nothing
python -m app.jobs.servicenow_time_canary --table incident --send         # one GET, on the hourly budget
```

## 6. Handoff (only when another database already reads the instance)

```bash
python -m app.jobs.servicenow_handoff --plan --grid-anchor <the other installation's slot grid anchor>
# the operator stops the other reader (for the dev stack: scripts\rehearsal-pause-dev-reader.ps1)
python -m app.jobs.servicenow_handoff --declare --grid-anchor <anchor> --not-before <next grid boundary> \
    --previous-reader "<exactly which process>" --previous-reader-stopped-at <time it stopped>
python -m app.jobs.servicenow_handoff --status
```

With `SERVICENOW_HANDOFF_REQUIRED=true` nothing leaves - at start-up, scheduled or by hand - until the row
exists and `--not-before` has passed. The coverage state is never copied; only the right to ask is handed
over, by a recorded act, on the other reader's own hourly grid.

## 7. The first sync (the general sync)

The system's first sync reads every record **created in the last twelve months** of every table the system
reads, once, in pages, and gives the hourly sync its position. It needs no plan, no row counts and no batch
per slot:

```bash
python -m app.jobs.activity_children_sync --discover --accept   # once: the mapping of the related tables
python -m app.jobs.servicenow_general_sync --dry-run            # the count of each table, nothing written
python -m app.jobs.servicenow_general_sync --confirm            # the pass; run it again to go on if it stops
python -m app.jobs.refresh_record_facts                         # then the derived facts (it asks the
                                                                # model the nature of problems and activities)
python -m app.jobs.build_search_index --confirm                 # the first search index (hours on a CPU)
```

What it reads, how the hourly sync takes over (from the **anchor**, not from the moment the pass ended), what
a failed table leaves, and why the scheduler's rounds wait while it runs: `docs/operations/GENERAL_SYNC.md`.
Write `FIRST_RESPONSE_SLA_SYS_IDS` first (section 4's `.env`, the company): the four Priority SLA definitions'
sys_ids, comma separated - the `task_sla` request asks for the completed rows of those four only, and with
none written it is not read at all (the first answer of each ticket comes from it: `HOURLY_SYNC.md`, "First
response of every ticket"). The demonstration's two-definition request uses `FALSE_URGENT_SLA_SYS_ID` and
`RESOLVED_INCIDENT_SLA_SYS_ID` - until the four ids are written there too (the demonstration instance has the
same four definitions): then it reads them as the company does and the two-definition request is not built.

The sections that follow are the **staged** way, for a table that must be loaded in batches inside the
hourly budget or from an export - the exception, kept for when the general sync is not the right tool.

## 7a. Plan and run the first load of one table (the staged way)

For each table (`incident`, `problem`, `sc_req_item`, `change_request`, `cmdb_ci_service`; the group
names need no load - since 2026-11-07 they come with the records), with the row count from a list view
or an export:

```bash
python -m app.jobs.servicenow_bootstrap --plan <table> --rows <n> --changes-per-day <n>
python -m app.jobs.servicenow_bootstrap --start <table>
python -m app.jobs.servicenow_bootstrap --run-batch <table>      # one request, on the hourly budget
python -m app.jobs.servicenow_bootstrap --status
python -m app.jobs.servicenow_bootstrap --hand-over <table>       # BASELINE_LOADED -> CATCHING_UP
```

A table that does not fit one answer takes further batches (one per slot) or an offline export
(`--import-dir`); the exception to the budget (`--run --unbudgeted --confirm-exception`) is the owner's
decision, with ceilings. The request variables take a baseline, not a load:

```bash
python -m app.jobs.servicenow_feed --bootstrap sc_item_option_mtom --since 2026-01-01T00:00:00+00:00 \
    --note "first connection"
```

Their history, the people (names and phones), the first-response cohort and the activity records arrive
through the hourly round (section 9).

## 8. Start the services (in this order)

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000                  # API: reads the database only
python -m app.jobs.cloudvision_scheduler                            # the only process that asks ServiceNow
cd ../frontend && npm ci && npm run dev -- --port 5173 --strictPort
```

On Windows `start-cloudvision.cmd` does the same with ownership checks. The scheduler starts after the
handoff boundary and the first load. With `SERVICENOW_SYNC_RUN_ON_START=false` it first reads at the next
hourly slot of the grid.

## 9. The hourly round, catch-up and proof

The first hourly round after the hand-over reads, in one request per table: the changes since each
table's anchor, the request variables since their baseline, the people the local records name, the
first-response cohort and the activity records. When it has completed over a window that reaches the
anchor:

```bash
python -m app.jobs.servicenow_bootstrap --verify <table>          # CATCHING_UP -> VERIFIED, with evidence
python -m app.jobs.cloudvision_doctor
python -m app.jobs.servicenow_metrics
```

`VERIFIED` is a statement with stored evidence, not a default. A dashboard must not read "no old
requests" from a table that is not `VERIFIED`.

## 10. Re-running, failing and resuming

* Every command above is safe to run again: `--plan` refuses to change a scope that has begun,
  `--run-batch` continues after the last committed batch and sends nothing when the slot's request is
  spent, `--declare` refuses a second declaration, the doctor and `--status` only read.
* A batch that fails blocks the table with the reason (`servicenow_bootstrap --status`); `--resume`
  continues. A restart of the API or the scheduler never starts a bootstrap and never renews the budget:
  claims and positions live in the database.
* A malformed request is refused before it is counted (`ServiceNowMalformedRequest`); a request outside the
  budget or before the handoff boundary is refused by the dispatch gate and recorded.

## 11. Offline (closed network)

The dependency flow is in `README.md` ("Closed-network installation": `pip download -r
requirements.lock.txt -d wheelhouse`, then `pip install --no-index --find-links wheelhouse`; `npm ci` from
a populated npm cache or a copied `node_modules`). The application makes no request to the internet at
runtime: time zones come from the bundled `tzdata`, the frontend loads no external asset (a test guards
that), and the embedding and language-model services are the configured internal hosts
(`AI_INTERNAL_HOST_ALLOWLIST`). Demonstrations against an internet-reachable PDI and the offline check
are two separate proofs.
