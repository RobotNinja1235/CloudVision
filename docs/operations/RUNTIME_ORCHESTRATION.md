# Runbook: starting, stopping and scheduling CloudVision

How the system is started, what keeps it current, and which process to look at
when a source looks stale.

## Starting and stopping

```powershell
.\start-cloudvision.ps1      # containers, migrations, backend, frontend, scheduler
.\stop-cloudvision.ps1       # stops CloudVision's own processes and containers
```

`start-cloudvision.cmd` and `stop-cloudvision.cmd` run the same scripts from any
prompt without typing PowerShell host options. Each starts a PowerShell process
whose execution policy is bypassed **for that process only** (so it works where
local scripts are blocked), forwards the switches listed below, refuses any other
argument, and returns the script's exit code.

Both resolve the repository from the **script's own location**, so they behave
identically from the repository, from another drive, or from a shortcut.

Both are safe to run repeatedly. **The default is "ensure running", not
"start".** Startup checks real state rather than remembering what it did: a
healthy container is left alone, a process that is already running - including
one an operator started in their own terminal - is adopted rather than
duplicated, and readiness is proven by asking the component rather than by
sleeping. Running it against a fully healthy system changes nothing and says so.

### Restarting after a code change

```powershell
.\start-cloudvision.ps1 -Restart
```

The one case the default deliberately does not cover: the backend is running
happily and is still serving the module you just edited. `-Restart` stops this
repository's processes first and then starts them again.

It stops them by calling `stop-cloudvision.ps1 -KeepContainers`, rather than
doing its own killing, so exactly the same ownership checks apply - see
[What shutdown will not do](#what-shutdown-will-not-do). Two consequences worth
knowing:

* **Containers keep running.** PostgreSQL stays warm and the E5 embedding
  container - which carries a 2.1 GB model cache - is never recreated.
* **If something refuses to stop, nothing is started.** Starting a second
  backend on the same port produces a confusing half-running system, so the
  script aborts and names the process that would not exit.

Switches. On start: `-Restart`, `-SkipFrontend`, `-SkipScheduler`,
`-NoAutoStartDocker`, and `-ReadyTimeoutSeconds` (the `.cmd` wrapper forwards all
but the last, which takes a value). On stop: `-KeepContainers` and `-KeepWsl`.

A successful startup prints, and only claims `READY` for something it actually
reached:

```
CloudVision status
  Docker/WSL       READY
  PostgreSQL       READY
  Embedding owner  COMPOSE:cloudvision
  Embedding drift  NONE
  Embedding        READY
  Migrations       APPLIED
  Backend          READY
  Frontend         READY
  Scheduler        RUNNING
  ServiceNow job   ENABLED
  WhatsApp job     ENABLED
  Grafana job      ENABLED
```

Any failure exits non-zero and names the component. The exit code is the
process's exit code however the script was started - from a terminal, with
`-File`, from the `.cmd` wrapper or from VS Code's Run button - so a task runner
or a CI step can rely on it. (A first version ended with `return` and a global
`$LASTEXITCODE`, which `powershell -File` does not turn into an exit code: a failed
start reported success.)

### When a component does not come up

Every process the script starts writes to `.runtime\logs\` (git-ignored and
per machine): `<component>-<yyyyMMdd-HHmmss>.out.log` and `.err.log`, one pair per
start, never overwritten and never removed by the scripts. The application logs to
standard output, so its own errors are in the `.out.log`; a crash before logging
is configured, and Vite's errors, are in the `.err.log`. Windows lists a file that
is still being written as 0 bytes, so read the content rather than the size.

A component that exits before it is ready is reported within a couple of seconds,
with its exit code and the two log paths, instead of after the 180-second
readiness timeout:

```
  backend exited with code 3 before it was ready - see …\backend-20261001-165758.out.log and …\backend-20261001-165758.err.log
  startup stopped at the backend; nothing after it was started
```

The log is named and never printed: a start that fails before logging is
configured prints a raw traceback, and a settings error there can quote the value
it rejected.

Readiness of the backend is two facts, not one: `/api/health` answers **and** the
process listening on `APP_PORT` is a backend this repository owns. A stranger
already holding the port answers a health probe just as well - our own server
exits at once - and used to be reported as `Backend READY`. The frontend likewise
needs an owned Vite on the expected endpoint, not only an answer on 5173. A
scheduler that was just launched has to stay up for three seconds before it counts
as `RUNNING`; it exits within a second or two when another scheduler holds the lock
(exit code 5) or when no domain job is enabled.

The components are launched through `cmd.exe /d /c "… 1>out 2>err"`, and the
redirection is the shell's on purpose. `Start-Process -RedirectStandardOutput`
starts the child with handle inheritance on, so a daemon inherits the pipe a
caller reads the script's output through and holds it open for as long as it
lives: a task runner or a CI step waiting for the end of the output would wait
for the end of the backend.

### Running from VS Code's Run button

The button dot-sources the open file. A dot-sourced script runs in the terminal's
own scope, and these scripts used to leave strict mode, `$ErrorActionPreference =
'Stop'` and a dozen helper functions behind - the next unrelated command typed in
that terminal then ran under rules nobody had chosen. Both scripts now notice that
they were dot-sourced and re-run themselves in a child scope; nothing is left in
the terminal except `$LASTEXITCODE`. That is also why they can end with `exit`.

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

**A stop is a forced stop, and takes seconds.** A service started by
`start-cloudvision` has a hidden console and no window, so the polite `taskkill /T`
Windows offers has nothing to deliver to: it exits 128 ("can only be terminated
forcefully"). The script asks once, and when the request is refused goes straight
to the forced stop of the verified process tree, ownership checked again
immediately before. It used to wait the full `-GracefulSeconds` for each of the
three components and then force every one of them - a stop took about a minute
(67 seconds with Docker Desktop and WSL) that always ended the same way; it now
takes about three (about eighteen with them). The wait still applies when the
request *is* delivered. Because the stop is a hard kill, the scheduler's own
orderly shutdown (finish the current page, release its lock) does not run on a
Windows host; its advisory lock is released when its database session ends.

### What "ours" means, exactly

Ownership is decided by **parsing the command line into an argument vector** and
checking the role's real shape - never by looking for text inside it:

| Role | Image | Program | Argument shape |
|---|---|---|---|
| `backend` | `python.exe` | `backend\.venv\Scripts\python.exe` in this checkout | `-m` immediately followed by `uvicorn`, plus the literal `app.main:app` |
| `scheduler` | `python.exe` | the same interpreter | `-m` immediately followed by `app.jobs.cloudvision_scheduler` (or the compatibility wrapper) |
| `frontend` | `node.exe` | the machine's Node | a script argument resolving to this checkout's `frontend/node_modules/vite/bin/vite.js` |

Shells and editors (`powershell`, `pwsh`, `cmd`, `notepad`, `code`, …) are never
a component whatever their arguments say. Every path is resolved through its
reparse points before it is compared, so a junction inside the repository that
points outside it is outside it.

> **Why this is stricter than it was.** The previous rule was "the repository
> path appears somewhere in the command line **and** the role's marker appears
> somewhere in the command line". An independent review pointed
> `notepad.exe "C:\…\CloudVision\notes-vite.txt"` at it and the predicate
> claimed Notepad as this repository's frontend - both halves matched on text
> that happened to be inside a filename. Had shutdown run against that, it would
> have killed the owner's editor. A filename is not an argument that launches
> Vite, and "ownership by substring" is not ownership.

**Every signal revalidates.** `Assert-StillOwned` runs immediately before the
polite `taskkill` *and again* before the forced one. When the polite request is
delivered, the wait between them is up to fifteen seconds of a process exiting -
exactly the window in which Windows is free to hand its number to something else -
so a `/F` sent on the strength of a check made before the wait is a `/F` aimed at
whatever now holds the number. (When the request is refused there is no wait, and
the second check still runs.)

**One endpoint rule, one `.env` reader.** `Test-ExpectedEndpoint` - a temporary
uvicorn on 8001 or Vite on 5174 from this same checkout is neither adopted nor
stopped as the service on `APP_PORT` or 5173 - and `Get-EnvValue`, which reads
`APP_PORT`, live in `scripts\cloudvision-ownership.ps1` and are used by both
scripts. They used to be pasted into each, which is how a safety rule ends up
different in the two places that must agree on it. `Get-EnvValue` reads the way the
application's loader does: quoted values are unquoted, ` #` starts a comment, the
last repeated key wins, an empty value is "not set".
The record binds the role, the process id, the creation time, the image and the
executable path; any disagreement means "leave it alone".

`scripts/Test-CloudVisionOwnership.ps1` runs the whole predicate against
fabricated processes and starts nothing, kills nothing and inspects no real
process. It covers the Notepad reproduction, unrelated Claude and Codex Node
processes, another checkout's Vite, the system Python running this backend's
command line, reused process ids, the endpoint rule, who is answering on a port,
and the `.env` reader (122 checks). `scripts/Test-CloudVisionLifecycleSafety.ps1`
does the same for the rule that lets a stop shut Docker Desktop and WSL down (27
checks).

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
| ServiceNow (the mirror, the activity children and the record-facts feeds) | 60 minutes | `SERVICENOW_SYNC_INTERVAL_MINUTES` |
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

**An idle cycle reads nothing.** Source arrival is an *upload* — the owner
supplies a new export through the Knowledge Sources page — so a cycle with no
upload and nothing owed has nothing to discover, and it discovers that from two
database rows rather than from the file:

1. `whatsapp_monitor_state.stage` — did this path's pipeline reach `indexed`?
2. the ingestion watermark against `search_acked_source_key` — is the index
   behind the messages that are committed?

The second is what makes an upload whose indexing never happened — a crash, a
restart, an embedding service that was down — rediscoverable at all, without
re-examining the source.

The export is read in exactly two cases, both rare and both genuinely requiring
the bytes:

- **nothing has ever been imported** for this path (the one-time bootstrap);
- **the interpretation moved** — `date_order`, timezone, conversation gap,
  parser, fingerprint or noise version. An operator who corrects a wrong
  `WHATSAPP_EXPORT_DATE_ORDER` must not be told `unchanged` for ever because the
  file did not move.

This module has held three positions in turn, and the history is worth knowing
because two of them are still described in older notes:

| | Idle-cycle cost | Why it changed |
|---|---|---|
| `(mtime_ns, size)` signature | one `stat` | a timestamp-preserving replacement of equal length was invisible; the hole could only be *bounded*, by re-hashing every six hours |
| hash every cycle | a full read | correct, but re-reading a million-message export every ten minutes to learn that nothing happened is the entire cost of the job, paid for nothing |
| **upload-triggered (current)** | two indexed row reads | the upload is the event, and it records what it did |

**What this gives up, deliberately:** a file dropped into `input-export/` by
hand is no longer discovered automatically. Supply a new export either through
the Knowledge Sources page or with
`python -m app.jobs.ingest_whatsapp_export --confirm`.

Owed recovery is never suppressed: if projection failed last cycle, the next
cycle retries it. A file still being copied is refused by the stat/hash/stat
stability check rather than imported truncated.

Ingestion itself is **incremental**: the export repeats the whole conversation
and only what is above the stored watermark is read. See
[WHATSAPP_EXPORT_INGESTION.md §7a](WHATSAPP_EXPORT_INGESTION.md).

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

## Choosing the environment: 5173 or 5273

`start-cloudvision.cmd` (and `.ps1`) takes an optional environment as its first argument:

```
.\start-cloudvision.cmd -Restart 5273   # the fresh database: API 8100, frontend 5273
.\start-cloudvision.cmd -Restart 5173   # the development stack (the default)
.\start-cloudvision.cmd -Restart        # whichever ran last
```

- **5173** is the development stack this script has always started: the database and ports from `.env`.
- **5273** is the fresh-database environment, run by `scripts\rehearsal.ps1`: its own database
  (`cloudvision_fresh_20261019`), API on 8100, frontend on 5273, scheduler and logs
  (`.runtime\rehearsal\`). `-Restart` replaces all three processes after migrating that database;
  without `-Restart` only the processes that are not running are started.
- **One environment runs at a time**, because both ask the one ServiceNow instance. Choosing 5273
  stops the development stack's processes (`stop-cloudvision.ps1 -KeepContainers`); choosing 5173
  stops the 5273 processes. PostgreSQL and the embedding service are never stopped by the choice -
  both environments use them.
- The choice is remembered in `.runtime\last-environment.txt`; a run that names none starts the
  environment that ran last (5173 when nothing was ever chosen).
- `scripts\rehearsal.ps1` also has `-Action Migrate`, `Ensure` and `Restart` for the 5273 processes
  on their own (it never touches the development stack).
