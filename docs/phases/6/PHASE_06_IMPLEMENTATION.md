# CloudVision — PHASE_06_IMPLEMENTATION.md
## Technical implementation expectations for Change State History and Actual Timing Metrics

This file complements `PHASE_06_PROMPT.md`.

The implementation must fit the current repository rather than forcing these exact file names, but the architectural responsibilities below should remain clear.

---

# 1. Runtime flow

Recommended runtime flow for a changed `change_request` record:

```text
ServiceNow GET
    |
    v
shared Phase 04 temporal conversion
    |
    v
Phase 05 source upsert
    |
    +--> Phase 05 state transition capture
    |
    v
Phase 06 timing projection
    |
    v
same PostgreSQL page transaction commits
    |
    v
table success
    |
    v
watermark advances to sync_to
```

There must not be a separate "Phase 06 sync".

The existing Phase 05 synchronization engine remains authoritative.

---

# 2. Recommended modules

Use existing conventions if equivalent abstractions already exist.

Possible structure:

```text
backend/app/services/change_timing/
├─ __init__.py
├─ service.py
├─ calculator.py
├─ repository.py
├─ types.py
└─ exceptions.py

backend/app/jobs/
└─ rebuild_change_timing_metrics.py

backend/tests/services/change_timing/
├─ test_calculator.py
├─ test_service.py
└─ test_rounding.py

backend/tests/integration/
├─ test_change_timing_postgres.py
├─ test_change_timing_sync_integration.py
└─ test_change_timing_rebuild.py

docs/operations/
└─ CHANGE_TIMING_METRICS.md
```

Avoid putting all formulas in `servicenow_sync.py`.

---

# 3. Pure result type

Prefer a typed result object.

Conceptually:

```python
@dataclass(frozen=True)
class ChangeTimingResult:
    date_start_actual: datetime | None
    date_end_actual: datetime | None
    duration_actual: timedelta | None
    unused_percent: Decimal | None
    exceeded_percent: Decimal | None
    duration_delay: timedelta | None
    warnings: tuple[str, ...] = ()
```

The calculator should not perform database I/O.

A service/repository layer should read/write ORM records.

This makes formulas independently testable.

---

# 4. State semantics abstraction

Do not spread:

```python
if state == -1:
if state == 3:
```

through unrelated modules.

Use one resolved semantics object or constants sourced from the verified discovery/configuration.

Conceptually:

```python
@dataclass(frozen=True)
class ChangeStateSemantics:
    implement: int
    closed: int
    canceled: int
```

Current verified values are:

```text
implement = -1
closed = 3
canceled = 4
```

Tests must prove the resolver matches the committed discovery artifact.

---

# 5. History ordering

Repository query:

```sql
ORDER BY source_sys_updated_on ASC, id ASC
```

Do not use `observed_at` as transition time.

If practical during a sync page, fetch all histories for affected IDs in one query and group them in Python.

---

# 6. Projection pseudocode

The following pseudocode reflects the project semantics:

```python
actual_start = None
actual_end = None

for transition in ordered_transitions:
    if transition.new_state == IMPLEMENT:
        if actual_start is None:
            actual_start = transition.source_sys_updated_on

        if actual_end is not None:
            actual_end = None

    elif transition.new_state == CLOSED:
        actual_end = transition.source_sys_updated_on

        if actual_start is None:
            actual_start = change.start_date
```

After history replay, derive dependent metrics from:

```text
change.start_date
change.end_date
actual_start
actual_end
```

Do not reference `calendar_duration`, `work_start`, or `work_end` in this calculator.

---

# 7. No-history semantics

For:

```text
transitions = []
```

the result must not infer actual dates from the current source state.

Expected:

```text
actual_start = NULL
actual_end = NULL
actual_duration = NULL
unused = NULL
exceeded = NULL
delay = NULL
```

Even if the current record is Closed.

This prevents pretending that current `sys_updated_on` was the historical close event.

---

# 8. Closed-only observed history

Example history:

```text
Scheduled -> Closed at T2
```

with no recorded Implement transition.

If:

```text
change.start_date = P1
```

then:

```text
actual_start = P1
actual_end = T2
```

This is the explicit project fallback.

If `P1` is null:

```text
actual_start = NULL
actual_end = T2
```

Delay can still be calculated from `actual_end` and planned `end_date`.

---

# 9. Reopen projection

Example history:

```text
Scheduled -> Implement T1
Implement -> Closed    T2
Review    -> Implement T3
Implement -> Closed    T4
```

Projection after T3 but before T4:

```text
actual_start = T1
actual_end = NULL
```

Projection after T4:

```text
actual_start = T1
actual_end = T4
```

This is intentionally the current project-defined behavior.

Do not silently reinterpret reopen as a new start timestamp.

---

# 10. Planned duration helper

Conceptual:

```python
def planned_duration(start: datetime | None, end: datetime | None) -> timedelta | None:
    if start is None or end is None:
        return None

    value = end - start

    if value <= timedelta(0):
        return None

    return value
```

Do not use `calendar_duration`.

---

# 11. Actual duration helper

Conceptual:

```python
def actual_duration(start: datetime | None, end: datetime | None) -> timedelta | None:
    if start is None or end is None:
        return None

    value = end - start

    if value < timedelta(0):
        return None

    return value
```

Whether exact zero actual duration is allowed should follow the source timestamps without inventing a minimum.

Percentage calculation still requires planned duration > 0.

---

# 12. Exact decimal seconds

Avoid:

```python
Decimal(timedelta.total_seconds())
```

because `total_seconds()` returns a binary float.

Prefer:

```python
def timedelta_decimal_seconds(value: timedelta) -> Decimal:
    return (
        Decimal(value.days) * Decimal(86400)
        + Decimal(value.seconds)
        + Decimal(value.microseconds) / Decimal(1_000_000)
    )
```

This preserves deterministic arithmetic.

---

# 13. Percentage helper

Conceptually:

```python
def percentage_difference(
    *,
    planned: timedelta,
    actual: timedelta,
) -> tuple[Decimal, Decimal]:
    planned_seconds = timedelta_decimal_seconds(planned)
    actual_seconds = timedelta_decimal_seconds(actual)

    if planned_seconds <= 0:
        raise/non-computable

    if actual_seconds < planned_seconds:
        unused = (
            (planned_seconds - actual_seconds)
            / planned_seconds
            * Decimal(100)
        )
        exceeded = Decimal(0)
    elif actual_seconds > planned_seconds:
        unused = Decimal(0)
        exceeded = (
            (actual_seconds - planned_seconds)
            / planned_seconds
            * Decimal(100)
        )
    else:
        unused = Decimal(0)
        exceeded = Decimal(0)

    return quantize(unused), quantize(exceeded)
```

Do not cap either result to 100.

---

# 14. Rounding

If current DB scale is 3:

```python
PERCENT_QUANTUM = Decimal("0.001")
```

Choose and document one rounding mode such as:

```python
ROUND_HALF_UP
```

or preserve an existing project-wide decimal policy if already established.

The exact choice matters less than being deterministic and tested.

---

# 15. Delay helper

Conceptually:

```python
def delay(actual_end, planned_end):
    if actual_end is None or planned_end is None:
        return None

    value = actual_end - planned_end

    if value <= timedelta(0):
        return timedelta(0)

    return value
```

This is independent from duration percentage.

---

# 16. Metric recomputation

After projection:

```text
actual_start/end
    |
    +--> actual duration
    |
planned start/end
    |
    +--> planned duration
    |
    +--> unused/exceeded
    |
planned end + actual end
    |
    +--> delay
```

Write all six derived fields as one coherent projection result.

Do not update only one percentage while leaving another value from an older projection.

---

# 17. Transaction consistency

During incremental sync, the preferred transaction scope is:

```text
source upsert
transition insert
timing projection update
COMMIT
```

for the page transaction already established by Phase 05.

If calculation raises unexpectedly:

- roll back that transaction
- do not mark the table successful
- do not advance its watermark

The next run can replay the overlap safely.

---

# 18. Source updates without transitions

The sync service must still trigger projection when relevant planned fields change.

At minimum, an accepted source update to `change_request` should allow the timing projection to refresh.

Do not require a new history row to recompute percentages or delay.

---

# 19. Insert behavior

A newly inserted ServiceNow change may arrive already in Implement or Closed.

Phase 05 intentionally does not fabricate a transition for first observation.

Phase 06 must preserve that policy.

Do not derive actual start/end solely because the inserted row's current `state` equals Implement or Closed.

Only recorded transition history plus the explicit Closed fallback can drive the values.

---

# 20. Stale update behavior

Phase 05 already rejects a source row older than the mirrored `sys_updated_on`.

A stale row must not:

- create transition history
- alter source facts
- trigger timing values based on the stale payload
- move derived timing backward

Regression-test this.

---

# 21. Rebuild architecture

Recommended:

```python
class ChangeTimingRebuildService:
    def rebuild(
        *,
        dry_run: bool,
        batch_size: int,
    ) -> RebuildResult:
        ...
```

For each bounded batch:

1. load change rows
2. load histories for those IDs
3. calculate results
4. compare current stored derived values
5. report changed/unchanged
6. persist only if not dry-run

Do not call ServiceNow.

---

# 22. Rebuild dry run

A dry run must:

- open/read PostgreSQL
- calculate expected values
- show counters
- write nothing

It should not modify:

- change rows
- histories
- sync state
- sync runs
- watermarks

A rebuild is not a synchronization run.

---

# 23. Rebuild idempotency

Two successful rebuilds over unchanged inputs should produce:

```text
first run:  changed = N
second run: changed = 0, unchanged = total
```

No timestamps such as "calculated_at" should cause meaningless updates unless the schema explicitly requires them.

---

# 24. Batch comparison

Avoid issuing an UPDATE for every row if the derived values are already equal.

Compare typed values and update only changed projections.

This reduces DB churn and makes rebuild counters honest.

---

# 25. Duration source field

Ensure all tests and docs use the actual verified source field:

```text
calendar_duration
```

not a made-up source field called:

```text
duration
```

unless a different discovered table genuinely contains that exact internal field.

---

# 26. Database type verification

PostgreSQL integration tests should introspect the actual columns.

Expected:

```text
change_request.calendar_duration       INTERVAL
change_request.date_start_actual_db     TIMESTAMP WITH TIME ZONE
change_request.date_end_actual_db       TIMESTAMP WITH TIME ZONE
change_request.duration_actual_db       INTERVAL
change_request.duration_delay_db        INTERVAL
```

Percentage columns must be PostgreSQL numeric/decimal-compatible types.

---

# 27. Percentage schema width

The project explicitly allows exceeded values above 100%.

Do not add:

```text
CHECK <= 100
```

If the current column precision is sufficient for the test/expected business range, keep it.

If an acceptance fixture legitimately overflows the current precision, widen the column through a normal Alembic migration rather than clamping the computed value.

Do not rewrite old migrations.

---

# 28. Structured warnings

For anomalous but non-fatal source combinations, log only stable identifiers and reason codes.

Example:

```text
event=change_timing_non_computable
change_sys_id=<id>
reason=actual_end_before_actual_start
```

Do not log full descriptions, implementation plans, or other potentially sensitive text.

---

# 29. Performance expectation

Phase 06 should remain bounded by the existing sync page/batch size.

Avoid:

```text
for change:
    query history
```

when processing large pages.

Prefer one history query per affected ID batch.

No Redis/cache is needed.

---

# 30. Acceptance examples

## Early finish

```text
planned start = 08:00
planned end   = 18:00
actual start  = 08:00
actual end    = 16:00
```

Results:

```text
planned_duration = 10h
actual_duration = 8h
unused = 20.000
exceeded = 0.000
delay = 0
```

## Late duration and late end

```text
planned start = 08:00
planned end   = 12:00
actual start  = 08:00
actual end    = 14:00
```

Results:

```text
planned_duration = 4h
actual_duration = 6h
unused = 0.000
exceeded = 50.000
delay = 2h
```

## Duration exceeded but no end delay

```text
planned start = 10:00
planned end   = 20:00
actual start  = 08:00
actual end    = 19:00
```

Results:

```text
planned_duration = 10h
actual_duration = 11h
exceeded = 10.000
delay = 0
```

This proves duration deviation and finish delay are separate metrics.

---

# 31. Regression expectations

All previously accepted behaviors must remain true:

- ServiceNow outbound transport is GET-only
- Phase 04 importer is idempotent
- `calendar_duration` converter uses timedelta/INTERVAL
- Phase 05 watermark stores true upper boundary
- Phase 05 overlap is applied only at read time
- advisory lock still prevents overlapping syncs
- stale records are ignored
- replay does not duplicate transitions
- no public sync-trigger write endpoint appears

---

# 32. Out of scope

Do not implement:

- AI change classification
- WhatsApp parsing
- local RAG
- dashboards
- activity calendar
- Grafana DCI
- historical ServiceNow audit-table ingestion
- production schema-drift automation

---

# 33. Final repository state

At completion:

- metrics are deterministic
- state history is the actual-timestamp authority
- source durations remain independent
- planned duration comes from planned dates
- actual duration comes from derived actual dates
- percentage semantics distinguish null from zero
- rebuild is available and safe
- incremental sync updates timing projection without a second sync path
- all existing Phase 01–05 behavior remains green
- Phase 07 has not started

---

## Superseded in part by the ChangeForge amendment

This phase remains **historically FINAL**. Specific Change-related contracts in
it are superseded by the accepted ChangeForge amendment:

[`docs/phases/fixservicenow/fixservicenow.implementation.md`](../fixservicenow/fixservicenow.implementation.md)

ChangeForge is **accepted and implemented**; its controlled cutover has not
been run against any environment. What it changes for this phase is listed in
the amendment matrix in `docs/PHASES.md`. Everything
here that ChangeForge does not name remains in force, and Incident, Problem and
Request Item behaviour is unaffected except where a shared structure was
refactored to leave them intact.
