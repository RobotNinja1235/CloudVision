# Runbook: starting, stopping and scheduling CloudVision

How the system is started, what keeps it current, and which process to look at
when a source looks stale.

## Starting and stopping

```powershell
.\start-cloudvision.ps1      # containers, migrations, backend, frontend, scheduler
.\stop-cloudvision.ps1       # stops CloudVision's own processes and containers
```

Both resolve the repository from the **script's own location**, so they behave
identically from the repository, from another drive, or from a shortcut.

Both are safe to run repeatedly. Startup checks real state rather than
remembering what it did: a healthy container is left alone, a process that is
already running - including one an operator started in their own terminal - is
adopted rather than duplicated, and readiness is proven by asking the component
rather than by sleeping.

Useful switches: `-SkipFrontend`, `-SkipScheduler`, `-ReadyTimeoutSeconds`, and
`-KeepContainers` on shutdown.

A successful startup prints, and only claims `READY` for something it actually
reached:

```
CloudVision startup
  PostgreSQL       READY
  Embedding        READY
  Migrations       APPLIED
  Backend          READY
  Frontend         READY
  Scheduler        RUNNING
  ServiceNow job   ENABLED
  WhatsApp job     ENABLED
  Grafana job      DISABLED_NOT_CONFIGURED
```

Any failure exits non-zero and names the component.

### What shutdown will not do

`stop-cloudvision.ps1` stops only processes that startup recorded, and only
after confirming the recorded process **is still the process that was
recorded**. Process ids are reused by the operating system, so a stale record
plus an unlucky number is exactly how a cleanup script kills an unrelated
program. There is no `Stop-Process -Name python` and no `taskkill /IM node.exe`
anywhere in it - this machine runs other Python and Node workloads.

Containers are **stopped, not removed**: `docker compose stop`, never `down`.
Nothing prunes, and no volume, model cache, export or database is deleted.

A launcher and its child - a Windows venv `python.exe` and its Uvicorn worker,
npm and its Vite child - are one component, not two applications. Shutdown stops
the tree; process *count* is never treated as evidence of duplication.

## The scheduler

```powershell
python -m app.jobs.cloudvision_scheduler
```

One process, three independent domain jobs:

```
                  cloudvision_scheduler
                 /          |          \
          ServiceNow    WhatsApp     Grafana
              job          job         job
```

`python -m app.jobs.servicenow_sync_scheduler` still works and delegates to the
same entry point. It is a wrapper, not a second scheduler: there is exactly one
loop, one job registry and one cadence.

**The jobs are independent, the scheduling is not.** Each domain has its own
interval, its own `max_instances=1`, its own failure handling and its own
durable state. A WhatsApp export that fails to parse cannot roll back a
ServiceNow cycle that already committed. A Grafana domain with no source
contract cannot stop either of them.

This is a change from the previous design, where the WhatsApp monitor ran
*inside* the ServiceNow cycle. It was isolated by a `try/except` there, but it
could not run on its own cadence, and it did not run at all while the ServiceNow
advisory lock was held elsewhere - the one moment when noticing a replaced
export matters most.

Overlap is prevented twice, and both are needed: `max_instances=1` stops this
process starting a second run of a job, and the PostgreSQL advisory locks inside
each service stop a *second process* from doing so. The second is what makes a
stray manual CLI safe.

| Domain | Default cadence | Setting |
|---|---|---|
| ServiceNow | 10 minutes | `SERVICENOW_SYNC_INTERVAL_MINUTES` |
| WhatsApp | 10 minutes | `WHATSAPP_MONITOR_INTERVAL_MINUTES` |
| Grafana | 60 minutes (inert) | `GRAFANA_SYNC_INTERVAL_MINUTES` |

### Reading the log

Every domain run emits one `cloudvision_job_completed` event carrying `domain`,
`status`, `reason`, `trigger` and `elapsed_ms`. The four statuses are distinct
on purpose:

| Status | Meaning |
|---|---|
| `ok` | The job did its work - *including* correctly doing nothing |
| `skipped` | Another runner holds the lock. Normal, not a failure |
| `failed` | It tried and could not finish; the next cycle retries |
| `disabled` | Not configured, and **not** claiming to have synchronised |

`disabled` exists so an unconfigured domain can be scheduled honestly. Reporting
it as `ok` would put a green line in the log for a pipeline that fetched nothing
from a system nobody set up.

## ServiceNow: what "incremental" means here

**The job does not download whole tables.** Each dataset resumes from its own
durable watermark in `sync_state` and reads only what changed since.

A real cycle, from this deployment:

```
run=712 incident        seen=2 ins=0 upd=2  watermark 2026-09-14 17:46:39 -> 22:16:26
run=711 change_request  seen=0                watermark 2026-09-14 17:42:02 -> 22:16:26
run=710 problem         seen=0                watermark 2026-09-08 17:46:15 -> 22:16:26
run=709 sys_user_group  seen=0                watermark 2026-09-14 07:38:06 -> 22:16:26
run=708 cmdb_ci_service seen=0                watermark 2026-09-09 05:54:54 -> 22:16:26
run=713 sc_req_item     seen=0                watermark 2026-09-08 17:46:49 -> 22:16:26
```

Two records seen across six datasets, against 282 rows in the mirror. That is
the property to check if the sync is ever suspected of doing full reads.

What makes it safe, none of which changed in this refactor:

- a durable per-table watermark, advanced only on success;
- `(sys_updated_on, sys_id)` keyset ordering, so rows sharing a timestamp cannot
  straddle a page boundary and be skipped - `sync_state.watermark_sys_id` is the
  second half of that position;
- a configured overlap (`SERVICENOW_SYNC_OVERLAP_SECONDS`, 300) applied when
  reading and never baked into the stored watermark, which would compound;
- a clock-skew allowance before a second is treated as closed;
- per-page transactions, so an interrupted cycle resumes rather than restarts;
- per-table failure isolation - one dataset failing does not fail the others;
- GET-only transport, refused before the socket opens.

`records_seen`, `records_inserted`, `records_updated`, `records_unchanged`,
`watermark_from`, `watermark_to` and the page count are all recorded per table,
so incremental behaviour is checkable from the database rather than trusted.

## WhatsApp: the watched export

One file, replaced in place: `input-export/_chat.txt`.

Three gates, cheapest first:

1. a `(mtime_ns, size)` signature decides whether to hash at all;
2. the content hash and the semantic identity
   (`parser;fingerprint;grouping;noise`) decide whether to import;
3. the durable stage (`imported` → `projected` → `indexed`) decides what is
   still owed.

An unchanged file with all stages current does **no** import, projection,
correlation or embedding work. Owed recovery is never suppressed by an unchanged
signature: if projection failed last cycle, the next unchanged cycle retries it.

A metadata-only touch hashes once and imports nothing. A file still being copied
is refused by the stat/hash/stat stability check rather than imported truncated.

### The path, and why it is resolved centrally

`WHATSAPP_EXPORT_DIR` is relative **to the repository root**, not to the process
working directory. That is enforced in `app.core.paths`, not merely documented.

It used to be `Path(settings.whatsapp_export_dir)`, resolved against the caller:

```
cd CloudVision         && python -m app.jobs...   # monitor ran
cd CloudVision\backend && python -m app.jobs...   # "no_export_directory"
```

The second form silently disabled WhatsApp ingestion while printing a
perfectly ordinary-looking reason, and any deployment starting its scheduler
from a service directory would never have imported an export at all.
`start-cloudvision.ps1` starts the scheduler from `backend/`, which is precisely
the case that used to fail.

The manual importer accepts either spelling from any directory:

```powershell
python -m app.jobs.ingest_whatsapp_export --confirm --file _chat.txt
python -m app.jobs.ingest_whatsapp_export --confirm --file input-export/_chat.txt
```

That is a convenience about spelling, not about reach: containment is still
checked on the resolved path, so no spelling and no symlink walks out of the
canonical directory.

### Recovery CLIs

Still fully supported, and not part of the daily routine:

```powershell
python -m app.jobs.ingest_whatsapp_export --confirm
python -m app.jobs.build_whatsapp_correlations --confirm
python -m app.jobs.whatsapp_reconcile_noise --dry-run
python -m app.jobs.reconcile_search_index --confirm
```

## Grafana

**Disabled, honestly.** `GRAFANA_URL` and `GRAFANA_SERVICE_ACCOUNT_TOKEN` exist
as settings and are read by nothing that ingests. There is no client, no query
contract, no dataset specification, no importer and no observation persistence
contract; the DCI foundations say Grafana becomes authoritative in a later
phase.

The domain job therefore reports `disabled` with the exact missing contract, and
never reports success. Credentials alone are not a pipeline - which is the case
a job that merely checked for a token would wrongly call ready.

Activating it later needs, at minimum: a decided query/API contract, a durable
monotonic checkpoint the source guarantees, a local observation identity that
makes replay idempotent, and an explicit owner decision about whether any of it
is retrievable through search (it is not today, and must not silently become so).

## Containers

| Component | Ownership | Notes |
|---|---|---|
| `cloudvision-db` | Docker Compose (`db`) | Named volume `cloudvision-db-data` |
| `cloudvision-e5` | Declared in Compose (`embeddings`), **running container not recreated** | Model cache is a host bind mount |
| Ollama / Qwen | Host service, port 11434 | Not CloudVision-managed |
| Backend / Frontend | Host processes | Started by the script |

The embedding container predates its Compose declaration and carries no Compose
labels, so `compose up` would **replace** rather than adopt it. `start-cloudvision.ps1`
therefore starts an existing `cloudvision-e5` directly and falls back to Compose
only when no such container exists. Recreating it would be safe for the model -
the 2.1 GB cache is a host bind mount, not an anonymous volume - but it would
still interrupt a working service to make a file look tidier.

## Troubleshooting

| Symptom | Meaning |
|---|---|
| `whatsapp_monitor_disabled / no_export_directory` | The resolved directory does not exist. The event now logs the path it resolved, so compare it with `WHATSAPP_EXPORT_DIR` |
| `status=skipped reason=lock_held` | Another runner holds the advisory lock. Normal |
| `status=ok reason=unchanged` | The export has not changed and nothing is owed. The cheap success path |
| `status=ok reason=resumed` | A previous cycle's later stage was owed and has now been completed |
| `status=disabled` | Not configured. Never a claim that anything synchronised |
| Sync sees many records every cycle | Check `sync_state`: a watermark that is not advancing means the cycle is not committing its position |
