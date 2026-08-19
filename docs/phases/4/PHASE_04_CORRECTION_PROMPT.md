# CloudVision — Phase 04 Correction Prompt
## Watermark semantics + ServiceNow date/duration storage correction

Phase 04 is accepted functionally, but before Phase 05 starts, perform this focused Phase 04 correction.

**Do not start Phase 05 in this run.**

Read first:

- `PROJECT_SPEC.md`
- `PHASES.md`
- `PHASE_03_PROMPT.md`
- `PHASE_03_IMPLEMENTATION.md`
- `PHASE_04_PROMPT.md`
- `PHASE_04_IMPLEMENTATION.md`
- `docs/servicenow/discovery.json`
- `docs/servicenow/SCHEMA_DISCOVERY.md`
- `docs/DATABASE_MODEL.md`
- `docs/DATA_DICTIONARY.md`
- the current Phase 04 importer, converters, migrations, audit/watermark code, and tests

The live ServiceNow discovery remains the source of truth.

---

# 1. Correct the source duration field name

For the verified ServiceNow `change_request` source table, the duration source field is:

```text
calendar_duration
```

Do not refer to a ServiceNow source field named simply `duration` unless another verified table actually contains such a field.

Keep the distinction clear:

```text
ServiceNow source field: calendar_duration
CloudVision derived field: duration_actual_db
```

Keep the accepted semantic rule:

```text
planned duration = end_date - start_date
actual duration = date_end_actual_db - date_start_actual_db
```

`calendar_duration` is a ServiceNow source duration field. It is not the authority for CloudVision planned duration and it is not the authority for CloudVision actual duration.

---

# 2. ServiceNow temporal wire formats

The integration must understand the raw formats returned by the ServiceNow Table API.

## glide_date_time

Example:

```json
{"start_date": "2026-06-13 02:38:20"}
```

This is a UTC source timestamp. Interpret it as:

```text
2026-06-13T02:38:20+00:00
```

and store it as a timezone-aware PostgreSQL timestamp.

## glide_date

Example:

```json
{"some_date": "2026-06-13"}
```

This is a calendar date and must be stored as a real PostgreSQL `DATE`.

## glide_duration

Example:

```json
{"calendar_duration": "1970-01-08 06:55:44"}
```

This is **not a real calendar timestamp**. It is an encoded elapsed duration relative to:

```text
1970-01-01 00:00:00
```

Therefore:

```text
1970-01-08 06:55:44
= 7 days, 6 hours, 55 minutes, 44 seconds
```

Likewise:

```text
1970-01-05 03:02:01
= 4 days, 3 hours, 2 minutes, 1 second
```

Never treat a `glide_duration` value as a business/event timestamp.

---

# 3. Correct PostgreSQL type strategy

CloudVision is an analytics system requiring accurate calculations, SUM/AVG, time-range filtering, and chart-friendly outputs.

Use semantic PostgreSQL types instead of raw strings.

## ServiceNow `glide_date_time`

Store as:

```text
TIMESTAMPTZ
```

The raw Table API value is UTC even though the string has no explicit `Z`.

Parse it explicitly as UTC.

Do not interpret it using the OS timezone, `APP_TIMEZONE`, or browser timezone.

## ServiceNow `glide_date`

Store as:

```text
DATE
```

Do not attach a timezone to date-only values.

## ServiceNow `glide_duration`

Store as:

```text
INTERVAL
```

This includes:

```text
change_request.calendar_duration
```

Do not use `VARCHAR`, `TEXT`, `TIMESTAMP`, or `TIMESTAMPTZ` as the canonical semantic DB type for a duration.

PostgreSQL `INTERVAL` is preferred because it preserves duration semantics and supports:

- `SUM`
- `AVG`
- comparisons
- timestamp arithmetic
- exact second-level storage
- conversion to numeric seconds/hours with `EXTRACT(EPOCH FROM ...)`

Do not add a permanent duplicate `BIGINT seconds` column unless profiling later proves it is necessary. Convert to numeric seconds/hours at query/API output time.

---

# 4. Change the existing `calendar_duration` column

The current model stores:

```text
change_request.calendar_duration
```

as a raw string.

Correct it to:

```text
INTERVAL
```

Update:

- SQLAlchemy model
- ServiceNow source-type mapping
- importer conversion
- generated data dictionary
- database model documentation
- tests

Create a focused new Alembic migration. Do not rewrite previous migrations.

Use the actual next revision identifier required by the repository, conceptually:

```text
0006_calendar_duration_interval
```

---

# 5. Existing-data migration must be lossless

The live DB already contains imported `calendar_duration` strings.

For a non-empty legacy value, the semantic conversion is conceptually:

```sql
legacy_value::timestamp
-
TIMESTAMP '1970-01-01 00:00:00'
```

Example:

```text
legacy: 1970-01-08 06:55:44
new interval: 7 days 06:55:44
```

Handle `NULL` and empty string safely.

For migration parsing, `timestamp without time zone` is appropriate only as a temporary representation because this encoded duration has no timezone meaning.

If an invalid non-empty legacy value exists:

- fail clearly
- identify table/column
- do not substitute zero
- do not silently discard it

---

# 6. Generic ServiceNow duration parser

Create/update one deterministic converter:

```python
def parse_servicenow_duration(raw: str | None) -> timedelta | None:
    ...
```

Rules:

```text
None -> None
"" -> None when nullable
```

For a value:

1. parse the exact ServiceNow duration representation
2. do not attach local timezone meaning
3. subtract `1970-01-01 00:00:00`
4. return `datetime.timedelta`
5. let SQLAlchemy/PostgreSQL persist it as `INTERVAL`

Example:

```python
parse_servicenow_duration("1970-01-05 03:02:01")
```

must equal exactly 4 days, 3 hours, 2 minutes, and 1 second.

Do not convert to float hours/days during ingestion.

---

# 7. Generic ServiceNow datetime parser

Create/update:

```python
def parse_servicenow_datetime(raw: str | None) -> datetime | None:
    ...
```

For:

```text
2026-06-13 02:38:20
```

return an aware UTC datetime equivalent to:

```text
2026-06-13T02:38:20+00:00
```

Do not call `.astimezone()` using the local machine timezone during ingestion.

---

# 8. Generic ServiceNow date parser

For:

```text
2026-06-13
```

return:

```python
date(2026, 6, 13)
```

and store as PostgreSQL `DATE`.

---

# 9. Conversion must be driven by verified ServiceNow type metadata

Use the discovered `internal_type`, not field-name hacks.

Conceptually:

```text
glide_date_time -> aware UTC datetime -> TIMESTAMPTZ
glide_date      -> date               -> DATE
glide_duration  -> timedelta          -> INTERVAL
boolean         -> bool               -> BOOLEAN
integer         -> int                -> INTEGER/BIGINT as mapped
decimal         -> Decimal            -> NUMERIC
reference       -> raw sys_id         -> VARCHAR(32)
string          -> string             -> VARCHAR/TEXT
```

Unknown ServiceNow types must continue to raise clearly instead of defaulting to string.

Tests must specifically cover `change_request.calendar_duration`.

---

# 10. Precision rules

Preserve duration precision to at least the second.

Do not store duration as float hours/days.

For example, do not turn:

```text
4 days 03:02:01
```

into a floating-point day value in canonical storage.

Numeric hours/days are presentation/chart values only.

---

# 11. SQL analytics examples

Add documentation/tests showing the intended analytics pattern.

## Average duration grouped by month

```sql
SELECT
    date_trunc('month', start_date) AS month,
    AVG(calendar_duration) AS avg_duration
FROM change_request
WHERE start_date >= :from_ts
  AND start_date < :to_ts
  AND calendar_duration IS NOT NULL
GROUP BY 1
ORDER BY 1;
```

## Chart-friendly decimal hours

```sql
SELECT
    date_trunc('month', start_date) AS month,
    EXTRACT(EPOCH FROM AVG(calendar_duration)) / 3600.0 AS avg_duration_hours
FROM change_request
WHERE start_date >= :from_ts
  AND start_date < :to_ts
  AND calendar_duration IS NOT NULL
GROUP BY 1
ORDER BY 1;
```

## Chart-friendly seconds

```sql
EXTRACT(EPOCH FROM AVG(calendar_duration))
```

For weekly grouping use:

```sql
date_trunc('week', start_date)
```

Do not build dashboard endpoints now; these are schema/query examples only.

---

# 12. Planned and actual durations remain separate

Do not confuse this source-field type correction with later business calculations.

CloudVision planned duration:

```text
end_date - start_date
```

CloudVision actual duration:

```text
date_end_actual_db - date_start_actual_db
```

Both are naturally interval semantics.

`calendar_duration` remains an independent mirrored ServiceNow source fact.

---

# 13. Correct the Phase 04 watermark semantic

The current importer stores:

```text
last_successful_watermark = import_to - safety_overlap
```

Change this.

Canonical meaning:

```text
sync_state.last_successful_watermark
=
the exact last successfully completed source upper boundary
```

Therefore Phase 04 stores:

```text
last_successful_watermark = import_to
```

with no overlap subtraction.

Phase 05 will later calculate:

```text
query_from =
last_successful_watermark
-
SERVICENOW_SYNC_OVERLAP_SECONDS
```

and after success:

```text
last_successful_watermark = sync_to
```

This prevents applying overlap twice.

---

# 14. Correct overlap documentation

Remove any claim that a record updated after `import_to` but before importer completion would be permanently lost without storing an overlap-adjusted watermark.

Example:

```text
import_to = 15:31:08
record update = 15:31:20
```

That later record is naturally eligible for incremental synchronization because it is newer than the successful boundary.

Document safety overlap as protection for:

- timestamp/query boundary precision
- inclusive/exclusive boundary behavior
- safe idempotent replay
- tolerance around source/query timing boundaries

Store the true boundary; apply overlap when reading.

---

# 15. Correct existing live `sync_state`

Phase 05 has not started.

Use persisted audit/run data to find the **latest successful full Phase 04 import upper boundary**.

Do not invent or copy a timestamp from prose if the DB audit contains the authoritative value.

Update the watermark rows for:

```text
problem
change_request
incident
sc_req_item
```

so each equals the exact successful `import_to`.

Report the exact timestamp used.

---

# 16. Rerun the importer after the duration migration

After migration and parser changes, rerun Phase 04 idempotently against the PDI using the existing safe rerun mechanism.

Prove:

- ServiceNow `calendar_duration` values parse into PostgreSQL `INTERVAL`
- existing logical rows remain unchanged
- no duplicate mirror rows
- no duplicate `source_records`
- CloudVision derived `*_db` fields remain untouched
- date/time values still parse correctly
- ServiceNow access remains GET-only

Do not start Phase 05.

---

# 17. Mandatory tests

## Duration parsing

```text
"1970-01-01 00:00:00"
-> 0 seconds
```

```text
"1970-01-05 03:02:01"
-> 4 days, 03:02:01
-> 356521 total seconds
```

```text
"1970-01-08 06:55:44"
-> 7 days, 06:55:44
-> 629744 total seconds
```

Also test:

```text
None
empty string
invalid format
```

Invalid non-empty format must raise a typed conversion error.

## Datetime parsing

```text
"2026-06-13 02:38:20"
```

must become an aware UTC datetime with zero UTC offset and no local-time shift.

## Date parsing

```text
"2026-06-13"
```

must become a real date object.

## Database type

Assert:

```text
change_request.calendar_duration
```

is PostgreSQL `INTERVAL`.

## Existing-data migration

Verify a legacy duration string becomes the exact interval.

## Aggregation

Against real test PostgreSQL, prove:

```sql
AVG(calendar_duration)
```

returns the expected interval.

Also verify:

```sql
EXTRACT(EPOCH FROM AVG(calendar_duration))
```

returns the expected numeric seconds.

## Watermark

Prove:

```text
stored Phase 04 watermark = import_to
```

with no persisted overlap subtraction.

---

# 18. Documentation

Update:

- `docs/DATABASE_MODEL.md`
- `docs/DATA_DICTIONARY.md`
- `docs/operations/SERVICENOW_INITIAL_IMPORT.md`
- README
- relevant docstrings/comments

Document clearly:

```text
glide_date_time
raw: 2026-06-13 02:38:20
semantic: UTC instant
DB: TIMESTAMPTZ
```

```text
glide_date
raw: 2026-06-13
semantic: calendar date
DB: DATE
```

```text
glide_duration
raw: 1970-01-08 06:55:44
semantic: elapsed duration from zero epoch
DB: INTERVAL
```

Make explicit that `1970-...` is a ServiceNow wire encoding for duration, not a real business timestamp.

---

# 19. Scope and security

ServiceNow remains strictly GET-only.

Do not:

- modify ServiceNow
- start Phase 05
- add the scheduler
- calculate Phase 06 derived timing metrics
- parse WhatsApp
- query Grafana
- expose credentials

---

# 20. Verification

Run:

- all backend tests
- PostgreSQL integration tests
- frontend regression tests
- Ruff
- ESLint/Prettier/tsc
- Alembic upgrade
- Alembic autogenerate drift check

Verify:

1. `calendar_duration` is `INTERVAL`.
2. the ServiceNow `1970-...` duration representation is converted exactly.
3. `start_date` and all `glide_date_time` values are UTC-aware `TIMESTAMPTZ`.
4. date-only fields are `DATE`.
5. Phase 04 remains idempotent.
6. derived fields remain untouched.
7. stored watermarks equal the exact successful import upper boundary.
8. zero ServiceNow write requests occurred.

---

# 21. Required completion report

Return:

```markdown
## Phase 04 correction completed

### calendar_duration
- Source internal field:
- ServiceNow internal type:
- Old PostgreSQL type:
- New PostgreSQL type:
- Migration:
- Existing rows converted:

### ServiceNow temporal type mapping
- glide_date_time:
- glide_date:
- glide_duration:

### Parsing verification
- "2026-06-13 02:38:20" ->
- "1970-01-05 03:02:01" ->
- "1970-01-08 06:55:44" ->

### Analytics verification
- AVG(interval):
- EXTRACT(EPOCH):
- Group-by date test:

### Watermark correction
- Previous semantic:
- New semantic:
- Exact corrected watermark per table:

### Import rerun
- problem:
- change_request:
- incident:
- sc_req_item:
- duplicates:
- derived fields modified:

### Tests
- ...

### Migrations
- ...

### Documentation
- ...

### ServiceNow read-only verification
- GET count:
- write count: 0

### Phase 05 readiness
- YES / NO
- blockers:
```

Do not start Phase 05.
