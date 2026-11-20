# Runbook: ServiceNow initial historical import

One-time, manual import of the previous year of ServiceNow records into
PostgreSQL.

```bash
cd backend
python -m app.jobs.initial_servicenow_import --dry-run     # validate
python -m app.jobs.initial_servicenow_import --confirm     # import
```

---

## 1. Purpose

Establishes the historical baseline the rest of CloudVision reads. After it
completes, the database holds a year of `problem`, `change_request`,
`incident` and `sc_req_item` rows, and each table has a synchronisation
watermark ready for the incremental sync (Phase 05).

It does **not** keep the data current. Nothing runs on a schedule yet.

## 2. Safety guarantees

| Guarantee | How |
|---|---|
| ServiceNow is never modified | Every request is a GET; the Phase 02 transport refuses any other method before network I/O |
| Nothing happens by accident | `--confirm` is required; without it nothing is contacted or written |
| Never runs on its own | Not wired to app startup, migrations, the scheduler, container entrypoints, or tests |
| A rerun cannot duplicate | Rows are upserted on `sys_id` |
| Local work is never lost | Only source columns are written; `*_db` columns are excluded from the update set |
| A partial failure is recoverable | Each page commits; failed tables are recorded and rerun re-upserts harmlessly |
| A failed table never advances the watermark | The watermark is written only after that table's import commits |

## 3. Prerequisites

1. PostgreSQL running and migrated to head:

   ```bash
   docker compose up -d db
   cd backend && alembic current      # expect 0016_change_display_names
   ```

2. ServiceNow credentials in the repository-root `.env`:

   ```dotenv
   SERVICENOW_URL=https://your-instance.example.com
   SERVICENOW_USERNAME=
   SERVICENOW_PASSWORD=
   ```

3. A discovery artifact at `docs/servicenow/discovery.json` whose required
   mappings all resolve. If the instance has changed, re-run
   `python -m app.jobs.servicenow_discover` first.

## 4. Pre-flight checklist

The command validates all of this before its first ServiceNow request, and
exits `4` if anything fails:

- ServiceNow URL, username and password are present
- the resolved source mapping loads
- every selected dataset has an internal table name
- `sys_id` and `sys_updated_on` are mapped for each
- each mirror table exists in the database
- no prior successful import exists (unless `--allow-rerun`)

## 5. Dry run

Validates configuration, window, query and record conversion against the
first page of each table. Writes nothing — no rows, no audit, no watermark.

```bash
python -m app.jobs.initial_servicenow_import --dry-run
```

Run this first. It is the cheapest way to catch a schema or credential
problem.

## 6. Full run

```bash
python -m app.jobs.initial_servicenow_import --confirm
```

```powershell
cd backend
.venv\Scripts\python -m app.jobs.initial_servicenow_import --confirm
```

### Useful flags

| Flag | Effect |
|---|---|
| `--dry-run` | Validate only; writes nothing |
| `--allow-rerun` | Proceed although a successful import already exists |
| `--table changes` | Import one dataset. Accepts a logical name or an internal table name; repeatable |
| `--page-size 500` | Records per request; defaults to `SERVICENOW_IMPORT_PAGE_SIZE` |
| `--refresh-existing` | Also rewrite rows the source has not changed since they were stored; implies `--allow-rerun`. See "Backfilling a column added later" |

## 7. Expected output

```text
Initial ServiceNow import completed

Window (ingestion boundary, not a dashboard filter):
  from: 2025-08-19T18:31:08.742126+03:00
  to:   2026-08-19T18:31:08.742126+03:00
Page size: 500
Run ID:    1

change_request  [succeeded]
  date field: sys_updated_on
  query:      sys_updated_on>=2025-08-19 15:31:08^sys_updated_on<=...
  pages:      1
  processed:  74
  inserted:   74
  updated:    0
  unchanged:  0
  watermark:  2026-08-19T18:31:08.742126+03:00   # == import_to
```

## 8. Exit codes

| Code | Meaning | Action |
|---|---|---|
| 0 | Completed | None |
| 1 | Failed or partially failed | Read the per-table status, fix, rerun with `--allow-rerun` |
| 2 | `--confirm` missing | Add `--confirm` |
| 3 | Already completed | Intended; add `--allow-rerun` only if you mean it |
| 4 | Preflight failed | Fix configuration/migrations; nothing was contacted |

## 9. Verification queries

```sql
-- Rows per mirror table
SELECT count(*) FROM change_request;
SELECT count(*) FROM incident;

-- Source coverage
SELECT min(sys_updated_on), max(sys_updated_on) FROM change_request;

-- Cross-source identities, one per mirrored row
SELECT source_table, count(*)
FROM source_records
WHERE source_name = 'servicenow'
GROUP BY source_table;

-- Audit: parent run plus one child per table
SELECT id, parent_run_id, source_table, status,
       records_seen, records_inserted, records_updated, records_unchanged
FROM sync_runs
ORDER BY id;

-- The handoff watermarks
SELECT source_table, last_successful_watermark FROM sync_state;

-- Derived columns must still be empty after the import
SELECT count(*) FROM change_request
WHERE db_actual_start_date IS NOT NULL OR db_change_type IS NOT NULL;
```

A healthy import has mirror counts equal to `source_records` counts per
table, a watermark for every table that succeeded, and zero non-null derived
values.

## 10. Rerun behaviour

Rerunning is safe and is the supported recovery path.

```bash
python -m app.jobs.initial_servicenow_import --confirm --allow-rerun
```

- Unchanged rows are skipped: the upsert only writes when the incoming
  `sys_updated_on` is newer, so a rerun over unchanged data reports
  `inserted: 0, updated: 0, unchanged: N`.
- `sync_runs` gains a new attempt; history is never overwritten.
- Derived values set by later phases are preserved.

### Backfilling a column added later

A rerun skips a row whose `sys_updated_on` has not moved, which is right for a row it already holds
in full and wrong for a row stored before a column was mirrored: the instance has the value, the
row lacks it, and its version has not changed. When a mirror gains a column (the dashboards'
`u_new_status` and `incident.closed_at`, migration `0038`), run once:

```bash
python -m app.jobs.initial_servicenow_import --confirm --refresh-existing
```

It reads every page again and rewrites the rows that differ, GET only. A row older than the stored
one is still never written, and `*_db` columns and every derived-fact table are untouched. The
watermark is handed off exactly as on any rerun (section 17) and never moves backwards, so the
incremental sync carries on from there. Afterwards,
`python -m app.jobs.refresh_record_facts` brings the derived facts up to date at once instead of
waiting for the scheduler's next cycle.

A mirror that is not one of the four event tables takes the same flag by its internal name; the
Requests dashboard's customers-and-supporters filter needed `sys_user_group.parent`:

```bash
python -m app.jobs.initial_servicenow_import --confirm --refresh-existing --table sys_user_group
```

The activity record's three added form fields (`u_operational_impact_selectbox`, `u_affected_sites`, `u_merhav`; migration `0057`) are registry `attributes` of `change_request`, kept key by key in its `attributes` column. An activity already mirrored holds `{}` for them until ServiceNow sends it again, so after the migration run the same flag for the Change table once (the datacenter names arrive in the same read - nothing else is requested):

```bash
python -m app.jobs.initial_servicenow_import --confirm --refresh-existing --table change_request
```

## 11. Partial failure recovery

If one table fails, the others keep their committed rows and watermarks. The
run is recorded as `partial`, and the failed table has no watermark.

```sql
SELECT source_table, status, error_summary
FROM sync_runs WHERE parent_run_id = <run id>;
```

Fix the cause, then rerun. Tables that already succeeded are simply
re-confirmed. **No manual database cleanup is required or advisable.**

To retry only the failed table:

```bash
python -m app.jobs.initial_servicenow_import --confirm --allow-rerun --table incident
```

## 12. Authentication failure

Exit `1`, no rows written. The message never contains the password or the
`Authorization` header.

Verify `SERVICENOW_USERNAME` / `SERVICENOW_PASSWORD`, and confirm the account
can read the four tables plus `sys_dictionary`.

## 13. Schema mismatch

If a response omits `sys_id` or `sys_updated_on`, the table fails with a
message pointing at rediscovery. No partial page is committed.

```bash
python -m app.jobs.servicenow_discover
```

Compare the new artifact against the committed one, review the differences,
and apply any schema change through a reviewed Alembic migration. The
database is never altered automatically. See
[`../DATABASE_MODEL.md`](../DATABASE_MODEL.md#5-schema-drift-before-production-deployment).

## 14. Database failure

Pages already committed remain valid. The table and run are marked failed and
no watermark advances. Fix the database and rerun.

## 15. Interruption

Ctrl+C leaves committed pages intact and prints the rerun command. The
interrupted run is not marked succeeded.

## 16. Security notes

- Credentials come only from the environment; `.env` is git-ignored.
- No credential appears in logs, errors, the summary, or audit metadata.
- Logs record table, page and counts — never record bodies. Customer text can
  appear in descriptions, so full payloads are never logged.
- Imported data lives only in PostgreSQL. The importer writes no JSON or CSV
  side-copy.

## 17. Handoff to incremental sync

On success, each table's watermark is set to the **exact** import boundary:

```text
last_successful_watermark = import_to
```

No overlap is subtracted when storing. The watermark means one thing: the
upper boundary of the window that succeeded.

Phase 05 applies overlap when it *reads*:

```text
query_from = last_successful_watermark - SERVICENOW_SYNC_OVERLAP_SECONDS
```

Keeping storage and reading separate prevents the overlap being applied
twice, which would make each sync reach further back than the one before it.

The overlap is not there to rescue records updated after the boundary — those
are newer than the watermark and are collected by the next run anyway. It
covers boundary precision (inclusive/exclusive comparison at the edge) and
clock/query-timing tolerance, and it is safe because every write is an
idempotent upsert on `sys_id`.

Nothing is scheduled yet.

## 18. ServiceNow temporal formats

| ServiceNow type | Raw value | Semantic | Stored as |
|---|---|---|---|
| `glide_date_time` | `2026-06-13 02:38:20` | a UTC instant | `TIMESTAMPTZ` |
| `glide_date` | `2026-06-13` | a calendar date | `DATE` |
| `glide_duration` | `1970-01-08 06:55:44` | elapsed duration | `INTERVAL` |

The `1970-...` prefix on a duration is a **wire encoding, not a business
timestamp**. `1970-01-08 06:55:44` means 7 days 6 hours 55 minutes 44 seconds.
It is decoded on import so `SUM`, `AVG` and comparisons are correct.

`change_request.u_duration` uses this encoding - it is the verified
planned-duration source, decoded into `db_duration`. Query the interval, and
convert to numeric only for presentation:

```sql
SELECT EXTRACT(EPOCH FROM AVG(db_duration)) / 3600.0 AS avg_planned_hours
FROM change_request
WHERE db_duration IS NOT NULL;
```

`calendar_duration` is a different, `task`-inherited field and is **not
mirrored**; it was never renamed into `u_duration`.
