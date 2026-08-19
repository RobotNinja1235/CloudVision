# CloudVision — PHASE_06_PROMPT.md
## Change State History and Actual Timing Metrics

Implement **Phase 06 only**.

Do not start Phase 07.

Before changing code, read and inspect the current repository and all relevant artifacts from Phases 01–05, especially:

- `PROJECT_SPEC.md`
- `PHASES.md`
- `PHASE_03_PROMPT.md`
- `PHASE_03_IMPLEMENTATION.md`
- `PHASE_04_PROMPT.md`
- the Phase 04 temporal-type correction and migration
- `PHASE_05_PROMPT.md`
- `PHASE_05_IMPLEMENTATION.md`
- `docs/servicenow/discovery.json`
- `docs/servicenow/SCHEMA_DISCOVERY.md`
- `docs/DATABASE_MODEL.md`
- `docs/DATA_DICTIONARY.md`
- `docs/operations/SERVICENOW_INCREMENTAL_SYNC.md`
- the current `change_request` model
- the current `change_state_history` model
- the Phase 05 transition-capture path
- the shared ServiceNow conversion code

The current repository is the source of truth for existing names and migration revision numbers.

---

# 1. Objective

Implement deterministic CloudVision timing derivation for ServiceNow change activities.

Populate the existing local-only fields on the verified `change_request` mirror:

```text
date_start_actual_db
date_end_actual_db
duration_actual_db
unused_percent_actual_db
exceeded_percent_actual_db
duration_delay_db
```

These values must be derived from:

- observed ServiceNow state transitions already recorded in `change_state_history`
- verified planned source timestamps:
  - `start_date`
  - `end_date`

Do not use AI for any timing calculation.

Do not calculate `change_type_db` in this phase.

---

# 2. Verified state semantics

Use the validated Phase 02 state mapping rather than scattering unexplained magic values through the code.

Current verified PDI mapping:

```text
-1 = Implement
 3 = Closed
 4 = Canceled
```

The implementation must resolve/use the validated ServiceNow state semantics already recorded by discovery/configuration where practical.

For Phase 06 timing derivation:

```text
Implement (-1) -> actual-start semantics
Closed (3)     -> actual-end semantics
Canceled (4)   -> no automatic actual-end rule in this phase
```

Do not invent timing semantics for other states.

---

# 3. Source facts vs derived facts

Maintain the strict separation established in earlier phases.

## ServiceNow source facts

Examples:

```text
start_date
end_date
calendar_duration
work_start
work_end
state
sys_updated_on
```

## CloudVision derived facts

```text
date_start_actual_db
date_end_actual_db
duration_actual_db
unused_percent_actual_db
exceeded_percent_actual_db
duration_delay_db
```

Never overwrite a ServiceNow source column while calculating local metrics.

---

# 4. `calendar_duration` must NOT drive these formulas

The verified ServiceNow field is:

```text
calendar_duration
```

Its ServiceNow internal type is:

```text
glide_duration
```

Its canonical PostgreSQL type is already:

```text
INTERVAL
```

It remains a mirrored source fact.

Do **not** use `calendar_duration` as:

- planned duration
- actual duration
- delay duration
- a fallback for any Phase 06 formula

CloudVision planned duration is always:

```text
end_date - start_date
```

CloudVision actual duration is always:

```text
date_end_actual_db - date_start_actual_db
```

---

# 5. `work_start` / `work_end` are not authority

The source mirror may contain:

```text
work_start
work_end
```

Do not use them as replacements for:

```text
date_start_actual_db
date_end_actual_db
```

They remain independent ServiceNow source timestamp fields.

Phase 06 actual timestamps come from observed state-transition history, except for the explicit planned-start fallback described below.

---

# 6. Temporal database types

Preserve the corrected temporal contract:

```text
ServiceNow glide_date_time -> UTC-aware Python datetime -> PostgreSQL TIMESTAMPTZ
ServiceNow glide_date      -> Python date               -> PostgreSQL DATE
ServiceNow glide_duration  -> Python timedelta          -> PostgreSQL INTERVAL
```

Phase 06 derived columns must use:

```text
date_start_actual_db       TIMESTAMPTZ
date_end_actual_db         TIMESTAMPTZ
duration_actual_db         INTERVAL
duration_delay_db          INTERVAL
unused_percent_actual_db   NUMERIC
exceeded_percent_actual_db NUMERIC
```

Do not store formatted duration strings.

Do not store float hours/days as canonical duration data.

---

# 7. Transition timestamp authority

When deriving an actual start/end from a state transition, use:

```text
change_state_history.source_sys_updated_on
```

for that exact transition.

Do not use:

- calculation time
- sync completion time
- `observed_at`
- a later unrelated `change_request.sys_updated_on`
- current wall clock time

`observed_at` remains useful provenance but is not the business transition time.

---

# 8. Actual-start rule

Replay observed transitions in chronological order.

When a transition enters the configured Implement state:

```text
new_state = Implement
```

apply the project rule:

1. If `date_start_actual_db` is empty:
   - set it to that transition's `source_sys_updated_on`.

2. If a previous `date_end_actual_db` exists because the activity had already closed and later re-entered Implement:
   - clear the old actual end.

Important:

**Do not reset an already populated `date_start_actual_db` on reopen.**

The current `PROJECT_SPEC.md` explicitly says to clear the previous end timestamp; it does not say to replace the original actual start.

Follow that project-defined semantic exactly.

---

# 9. Actual-end rule

When a transition enters the configured Closed state:

```text
new_state = Closed
```

set:

```text
date_end_actual_db = transition.source_sys_updated_on
```

If actual start is still missing at that point, apply the explicit project fallback:

```text
date_start_actual_db = change_request.start_date
```

if `start_date` is available.

If both are unavailable, leave the actual start null.

Do not fall back to:

- `work_start`
- `sys_created_on`
- `sys_updated_on`
- `calendar_duration`
- current time

---

# 10. Reopen semantics

A reopened activity must behave exactly as defined by the project.

Example:

```text
Implement -> Closed -> ... -> Implement
```

On the later Implement transition:

```text
date_start_actual_db = keep the existing original actual start
date_end_actual_db   = NULL
```

Because end becomes null, metrics that require an actual end must also become non-computable until the next Closed transition.

Therefore after reopen, clear/recalculate dependent values appropriately:

```text
duration_actual_db
unused_percent_actual_db
exceeded_percent_actual_db
duration_delay_db
```

They must not retain stale values from the previous closure.

When the activity later closes again, set the new actual end from that new Closed transition and recalculate.

---

# 11. Do not fabricate historical transitions

Phase 04 imported a historical snapshot.

Phase 05 only records state changes observed by CloudVision.

Therefore many historical change records may have no state history.

Do not invent transition timestamps for those records from:

- current `state`
- current `sys_updated_on`
- `work_start`
- `work_end`
- `calendar_duration`

If no observed transition history exists, timing fields should remain null unless a later observed transition provides enough information under the explicit rules above.

This is a correctness requirement.

If full historical state reconstruction is desired later, it requires a separately designed read-only ServiceNow audit/history ingestion decision. Do not add `sys_audit`, `sys_history_line`, or similar history ingestion in Phase 06.

---

# 12. Deterministic timing projection service

Create one deterministic timing-calculation service.

Recommended conceptual interface:

```python
class ChangeTimingService:
    def derive(
        self,
        *,
        change: ChangeRequest,
        transitions: Sequence[ChangeStateHistory],
    ) -> ChangeTimingResult:
        ...
```

or a similarly clean architecture.

The computation should be a deterministic projection of:

- ordered transition history
- current verified planned fields

Do not put timing formulas directly inside the scheduler or CLI.

Do not duplicate formulas across multiple call sites.

---

# 13. Transition ordering

For one change, process transition history using a deterministic order:

```text
source_sys_updated_on ASC
id ASC
```

The source transition timestamp is primary.

Use the stable database identity only as a deterministic tie-breaker.

Do not silently reorder by `observed_at`.

---

# 14. Incremental-sync integration

Phase 05 already records state transitions.

Integrate Phase 06 into the existing sync path without creating a second sync implementation.

For updated/new `change_request` records:

1. mirror the ServiceNow source record using the existing converter/upsert path
2. record any real new state transition using the existing Phase 05 mechanism
3. derive/recompute Phase 06 timing fields
4. commit the page transaction
5. only later advance the table watermark under the existing Phase 05 success rules

The timing calculation must be part of the same database transaction as the relevant local change/history update where practical.

If timing derivation fails, do not advance the table watermark.

The normal Phase 05 replay behavior should make recovery safe.

---

# 15. Recalculate when planned times change

Do not recalculate timing metrics only when `state` changes.

A ServiceNow update may change:

```text
start_date
end_date
```

without changing `state`.

These source changes can alter:

- planned duration
- unused percentage
- exceeded percentage
- planned-end delay

Therefore timing derivation/recalculation must run for applicable updated `change_request` rows even if no new transition was recorded.

Actual start/end remain governed by transition rules; planned-field changes must not fabricate a state transition.

---

# 16. Planned duration

Do not add a new source field named `duration`.

Do not use `calendar_duration`.

Compute the planned duration when both values exist:

```text
planned_duration = end_date - start_date
```

This is an interval/timedelta concept.

If either is null:

```text
planned_duration = NULL
```

If:

```text
end_date <= start_date
```

the planned duration is invalid for percentage calculations.

Do not divide by zero or by a negative duration.

Do not silently convert an invalid planned duration to one second or another arbitrary value.

---

# 17. Actual duration

When both actual timestamps exist:

```text
duration_actual_db =
    date_end_actual_db - date_start_actual_db
```

Store as PostgreSQL:

```text
INTERVAL
```

If either actual timestamp is null:

```text
duration_actual_db = NULL
```

If actual end is earlier than actual start due inconsistent data/fallback:

- do not clamp the value to zero
- do not create misleading percentages
- leave duration-dependent metrics null
- emit a structured, non-sensitive warning identifying the change by stable record identity

The source/local timestamps should remain visible for diagnosis.

---

# 18. Unused planned-time percentage

Goal: show how much planned execution time was not used when the activity finished earlier.

When both durations are valid and planned duration is greater than zero:

```text
if actual_duration >= planned_duration:
    unused_percent_actual_db = 0
else:
    unused_percent_actual_db =
        ((planned_duration - actual_duration)
         / planned_duration) * 100
```

If actual duration is unavailable or planned duration is null/zero/negative:

```text
unused_percent_actual_db = NULL
```

Do not use zero to mean "unknown".

---

# 19. Exceeded planned-time percentage

When both durations are valid and planned duration is greater than zero:

```text
if actual_duration <= planned_duration:
    exceeded_percent_actual_db = 0
else:
    exceeded_percent_actual_db =
        ((actual_duration - planned_duration)
         / planned_duration) * 100
```

If actual duration is unavailable or planned duration is null/zero/negative:

```text
exceeded_percent_actual_db = NULL
```

Do not cap this metric at 100%.

Values greater than 100% are legitimate.

---

# 20. Decimal precision

Do not perform percentage calculations with binary floating-point arithmetic.

Use:

```text
Decimal
```

or equivalent exact decimal arithmetic.

Convert timedeltas to exact decimal seconds without routing through an imprecise float representation.

A safe conceptual calculation is based on:

```text
days * 86400
+ seconds
+ microseconds / 1_000_000
```

using `Decimal`.

Persist according to the existing numeric scale.

If the current percentage column precision would reject a legitimate value above 100%, do not clamp it. Report the schema limitation and apply a reviewed widening migration only if required for correct Phase 06 behavior.

Never silently truncate.

---

# 21. Percentage rounding

Use one documented deterministic rounding policy for persistence.

If the existing schema is scale 3, use:

```text
0.001
```

precision and a consistent decimal rounding mode.

Tests must pin the chosen policy.

Do not let Python/database defaults produce inconsistent rounding between paths.

---

# 22. Delay duration

Goal: show how late the activity actually finished compared with its planned end.

If both values exist:

```text
if date_end_actual_db <= end_date:
    duration_delay_db = INTERVAL '0'
else:
    duration_delay_db =
        date_end_actual_db - end_date
```

If either actual end or planned end is null:

```text
duration_delay_db = NULL
```

Store as PostgreSQL:

```text
INTERVAL
```

Delay is independent of actual-vs-planned duration percentage.

An activity may have a long actual duration but still finish before its planned end if it started early.

---

# 23. Zero vs NULL semantics

Use these semantics consistently:

```text
NULL = cannot be calculated from known data
0    = calculation was possible and the measured deviation is zero
```

Examples:

- closed on time -> `duration_delay_db = 0`
- no actual end -> `duration_delay_db = NULL`
- actual <= planned -> `exceeded_percent_actual_db = 0`
- no valid planned duration -> `exceeded_percent_actual_db = NULL`

This distinction is important for later averages and dashboards.

---

# 24. Canceled state

The verified source display label is:

```text
Canceled
```

with raw state:

```text
4
```

The CloudVision conceptual label may be "Cancelled", but the source mapping remains raw `4` / display `Canceled`.

Phase 06 has no project rule saying that Canceled automatically creates an actual end.

Therefore:

- do not treat Canceled as Closed
- do not set `date_end_actual_db` merely because state becomes 4
- do not invent a cancellation duration rule

Leave this for a future explicit requirement if needed.

---

# 25. Idempotency

Replaying the same overlap window must not change derived results after the first successful calculation.

Requirements:

- no duplicate state-history row
- same actual start
- same actual end
- same duration
- same percentages
- same delay
- no drift from repeated rounding
- no dependence on calculation time

Run the same fixture repeatedly and assert byte/semantic equality of stored values.

---

# 26. Existing state-history backfill / rebuild

Phase 06 must be able to calculate timing fields for transition history already recorded before Phase 06 code existed.

Provide one explicit local rebuild mechanism using the same calculation service.

Recommended command:

```bash
python -m app.jobs.rebuild_change_timing_metrics --dry-run
python -m app.jobs.rebuild_change_timing_metrics --confirm
```

Equivalent naming is acceptable.

Requirements:

- local PostgreSQL only
- no ServiceNow network calls
- uses the same calculation implementation as incremental sync
- page/batch through changes; do not load the entire table into memory
- safe to rerun
- report:
  - scanned
  - changed
  - unchanged
  - invalid/non-computable
- `--dry-run` performs no persistent writes
- no AI
- no Phase 07 classification

Do not create a public HTTP trigger for this command.

---

# 27. Important rebuild limitation

The historical snapshot does not contain full past state-transition history.

The rebuild command may only use transition rows that CloudVision actually recorded.

Do not infer missing historical transitions.

For a recorded Closed transition with no recorded Implement transition, the explicit project fallback to the mirrored `start_date` may be used.

Document that this is the only fallback.

---

# 28. Efficient database access

Avoid an unbounded N+1 query pattern during a 500-record sync page or rebuild batch.

Prefer batching:

- affected change IDs
- their ordered state-history rows

Then derive per change in memory using typed values.

Keep memory page/batch bounded.

Do not prematurely introduce a new cache or queue.

---

# 29. No trigger magic unless justified

Prefer explicit application-service calculation over opaque PostgreSQL triggers.

The existing synchronization flow should clearly show when timing projection occurs.

A database trigger is not forbidden, but do not introduce one unless it solves a demonstrated repository constraint and is documented/tested thoroughly.

---

# 30. No Phase 07 work

Do not implement:

```text
change_type_db
AI classification
local LLM calls
classification prompts
embeddings
```

`change_type_db` must remain untouched by Phase 06.

---

# 31. No frontend dashboard yet

Do not build the Phase 13 change dashboard in Phase 06.

Do not add charts just to demonstrate the metrics.

This phase is deterministic backend/database logic plus operations/tests/documentation.

A small read-only debug representation is acceptable only if the repository already has an established pattern and it is genuinely needed for verification.

---

# 32. Required test matrix

At minimum include PostgreSQL-backed tests for all of the following.

## A. Implement transition

Starting with no derived values:

```text
previous_state = Scheduled
new_state      = Implement
transition_ts  = T1
```

Expected:

```text
date_start_actual_db = T1
date_end_actual_db   = NULL
duration_actual_db   = NULL
percentages          = NULL
duration_delay_db    = NULL
```

## B. Closed transition

Given actual start `T1` and:

```text
new_state = Closed
transition_ts = T2
```

Expected:

```text
date_end_actual_db = T2
duration_actual_db = T2 - T1
```

and all valid dependent metrics are recalculated.

## C. Closed without observed Implement

If no actual start exists but `start_date` exists:

```text
Closed at T2
```

Expected:

```text
date_start_actual_db = start_date
date_end_actual_db   = T2
```

Do not use `work_start`.

## D. Closed without actual start and without planned start

Expected:

```text
date_start_actual_db = NULL
date_end_actual_db   = T2
duration_actual_db   = NULL
percentage metrics   = NULL
```

Delay may still be calculated if `end_date` exists.

## E. Reopen

```text
Implement T1
Closed    T2
Implement T3
```

Expected after T3:

```text
date_start_actual_db = T1
date_end_actual_db   = NULL
duration_actual_db   = NULL
unused_percent_actual_db   = NULL
exceeded_percent_actual_db = NULL
duration_delay_db           = NULL
```

Then:

```text
Closed T4
```

Expected:

```text
date_start_actual_db = T1
date_end_actual_db   = T4
duration_actual_db   = T4 - T1
```

## F. Early finish

Example:

```text
planned: 10 hours
actual:   8 hours
```

Expected:

```text
unused = 20.000
exceeded = 0.000
```

## G. Exact planned duration

```text
planned = actual
```

Expected:

```text
unused = 0.000
exceeded = 0.000
```

## H. Exceeded duration

Example:

```text
planned: 4 hours
actual:  6 hours
```

Expected:

```text
unused = 0.000
exceeded = 50.000
```

## I. Exceeded above 100%

Example:

```text
planned: 1 hour
actual:  3 hours
```

Expected:

```text
exceeded = 200.000
```

No cap at 100.

## J. Missing planned start/end

Percentages must be null.

Do not crash.

## K. Zero planned duration

```text
start_date == end_date
```

Percentages must be null.

No divide-by-zero.

## L. Negative planned duration

```text
end_date < start_date
```

Percentages must be null.

Do not silently absolute-value it.

## M. Delay

```text
actual_end <= planned_end
```

Expected:

```text
duration_delay_db = 0 interval
```

For:

```text
actual_end > planned_end
```

expected:

```text
actual_end - planned_end
```

## N. Delay with no planned end

Expected null.

## O. `calendar_duration` independence

Use a fixture where:

```text
calendar_duration
```

is intentionally very different from:

```text
end_date - start_date
```

Prove Phase 06 results use the planned dates and actual-transition timestamps, not `calendar_duration`.

## P. `work_start` / `work_end` independence

Set source `work_start`/`work_end` to deliberately conflicting values.

Prove they do not control actual timing fields.

## Q. Later unrelated source update

After a recorded state transition, update an unrelated source field with a newer `sys_updated_on`.

Prove actual start/end remain based on the transition history timestamp and do not move to the unrelated update timestamp.

## R. Planned end changes without state transition

Update only `end_date`.

Prove dependent planned-duration/delay/percentage metrics recalculate without creating a new transition or changing actual transition timestamps.

## S. Overlap replay

Replay the same source update multiple times.

Prove derived values remain identical and no duplicate transition appears.

## T. Stale record

Feed an older ServiceNow version.

Prove Phase 05 stale protection still prevents the mirror and timing projection from moving backwards.

## U. Existing-history rebuild

Insert history directly as if it predates the Phase 06 code, run the rebuild command/service, and prove the correct derived fields appear.

Run rebuild again and prove it is a no-op.

## V. Dry-run rebuild

Prove the dry-run reports intended differences but writes nothing.

---

# 33. Live-data safety

CloudVision remains read-only toward ServiceNow.

Do not modify the PDI through the application to manufacture transitions.

Phase 06 acceptance may rely on PostgreSQL integration fixtures for state transitions.

If a live read is used, it must remain GET-only.

A live ServiceNow state change may only be done manually by the operator outside CloudVision if the operator separately chooses to perform such a test.

---

# 34. Documentation

Create/update documentation, recommended:

```text
docs/operations/CHANGE_TIMING_METRICS.md
```

Document:

- source vs derived fields
- state codes used
- transition timestamp authority
- actual-start rule
- actual-end rule
- reopen rule
- planned duration formula
- actual duration formula
- unused percentage
- exceeded percentage
- delay
- NULL vs zero semantics
- why `calendar_duration` is independent
- why `work_start`/`work_end` are independent
- historical-history limitation
- rebuild command
- failure/recovery behavior

Also update:

- README
- database/data dictionary docs if schema/type changes occur

---

# 35. Migration policy

Do not create a migration merely because Phase 06 writes existing derived columns.

Create a migration only if inspection proves one is actually required.

If the current percentage precision cannot represent legitimate values required by the formula:

- do not clamp
- create a reviewed widening migration
- document why
- verify downgrade/upgrade
- make Alembic autogenerate empty after the change

Do not rewrite prior migration history.

---

# 36. Required completion verification

Run at minimum:

- full backend unit tests
- PostgreSQL integration tests
- Phase 05 sync regression tests
- frontend regression tests
- Ruff check + format check
- ESLint
- TypeScript check
- frontend tests/build
- Alembic upgrade
- Alembic autogenerate drift check

Also verify explicitly:

```text
calendar_duration remains INTERVAL
duration_actual_db is INTERVAL
duration_delay_db is INTERVAL
actual date fields are TIMESTAMPTZ
percentage values are numeric, not strings/floats in DB
```

Verify no ServiceNow write capability was introduced.

---

# 37. Required completion report

Return this structure:

```markdown
## Phase 06 completed

### Architecture
- Timing service:
- Incremental-sync integration point:
- Rebuild command:
- Transaction behavior:

### State semantics
- Implement raw value:
- Closed raw value:
- Canceled raw value:
- Source of mapping:

### Actual start/end
- Start rule:
- Closed rule:
- Reopen rule:
- Fallback rule:

### Duration semantics
- planned duration:
- actual duration:
- calendar_duration role:
- work_start/work_end role:

### Percentage semantics
- unused formula:
- exceeded formula:
- numeric/rounding policy:
- >100% behavior:
- null/zero behavior:

### Delay semantics
- formula:
- null/zero behavior:

### Historical limitation
- what can be reconstructed:
- what is intentionally not inferred:

### Rebuild verification
- scanned:
- changed:
- unchanged:
- invalid/non-computable:
- second-run result:
- ServiceNow calls: 0

### Incremental sync verification
- transition fixture:
- overlap replay:
- planned-date-only update:
- stale-record protection:

### Database types
- date_start_actual_db:
- date_end_actual_db:
- duration_actual_db:
- duration_delay_db:
- unused_percent_actual_db:
- exceeded_percent_actual_db:
- calendar_duration:

### Tests
- backend:
- PostgreSQL integration:
- frontend:
- lint/type/build:

### Migrations
- revisions added:
- autogenerate drift:

### ServiceNow safety
- outbound methods:
- writes: 0

### Phase 07 readiness
- YES / NO
- blockers:
```

Do not start Phase 07.
