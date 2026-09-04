# Runbook: Change derived values

How CloudVision decides when a change activity really ran, how long it was
planned to take, and by how much it missed. Deterministic backend logic — no
AI, no clock, no source duration column.

The engine is **ChangeForge**, in `app.services.changeforge`. It replaced the
Phase 06 timing engine; §11 lists what changed and what the old names were, so
an operator reading an older document can tell which contract they are looking
at.

```bash
# There is no rebuild command. See §7.
cd backend
python -m app.jobs.servicenow_sync --once     # derivation runs inside the sync
```

---

## 1. Source facts versus derived facts

| ServiceNow source fact | CloudVision-derived |
|---|---|
| `u_state` — the lifecycle ladder | `db_actual_start_date` |
| `start_date` — planned start | `db_actual_end_date` |
| `end_date` — planned end | `db_actual_duration` |
| `u_duration` — planned duration (`glide_duration`) | `db_duration` |
| `sys_updated_on` | `db_delay_duration` |
| | `db_actual_unused_percents`, `db_actual_percents_exceeded` |

No source column is ever written. Every derived column begins with `db_`, and
no ServiceNow field does, so the prefix alone tells a reader which side of the
line a value is on.

`db_change_type` also begins with `db_` but belongs to
[classification](CHANGE_TYPE_CLASSIFICATION.md). Derivation never reads or
writes it, and classification never reads a `db_` timing value.

**`calendar_duration`, `work_start` and `work_end` are not mirrored.** They are
`task`-inherited fields kept separately by discovery; none of them is an input
to anything here. Neither is the built-in `state` column.

## 2. Lifecycle states

`u_state` is a custom field on the instance — the company's own ladder — and
is the only lifecycle authority for Change:

| `u_state` | Meaning | Role in derivation |
|---|---|---|
| `-5` | New | none |
| `-3` | Awaiting execution | none |
| `-2` | Awaiting approval | none |
| `-1` | Implement | **starts** the activity |
| `3` | Closed | **ends** the activity |
| `4` | Canceled | **no rule** |

The values are validated at the ingestion boundary. A non-null value outside
the six fails the change table for that cycle and leaves its watermark
untouched, so the window is re-read rather than skipped. A genuinely absent
`u_state` is stored as NULL, and the analytics compare with `IS DISTINCT FROM`
so an unknown state is not silently dropped from every chart.

Canceled drives nothing. The project defines no automatic actual-end for a
cancelled change, and inventing one would put a fabricated end timestamp on
every abandoned activity.

## 3. Old row versus new row — the derivation authority

Every derived value comes from comparing the **persisted old source row**
against the **incoming new one**.

```python
derive_change(old_source, old_derived, new_source)
```

`sys_updated_on` answers *which row should CloudVision inspect*. It does not
answer *which business field changed*, and treating it as though it did is how
an identical refetch resets an actual-start timestamp. The overlap window
replays unchanged records every cycle; a record whose compared fields are all
identical is returned untouched, so "nothing happened" is observable rather
than assumed.

This is why derivation cannot be a later pass: the old row exists only inside
the page transaction, before the upsert overwrites it.

**`change_state_history` is not the authority.** It is still recorded, for
audit, and it is still the answer to "what did CloudVision watch happen". But a
table of observed transitions cannot express "the planner moved `start_date`
yesterday", which under this contract overrides an observed Implement
timestamp — so a replay of that table would produce a different, wrong answer.

## 4. The rules, in order

The order is binding, not stylistic: one ServiceNow update can enter Implement
*and* move `start_date`, and the answer depends on which wins.

**Leaving Closed** clears the previous cycle's outcomes — end, duration, both
percentages, delay. Not the actual start: reporting a finished activity that is
running again is a confident, wrong statement, but erasing the fact that it ran
before would be another one.

**Entering Implement** (`u_state` becomes `-1`) sets `db_actual_start_date` to
the incoming `sys_updated_on` and clears every outcome from the previous run.

**Entering Closed** (`u_state` becomes `3`) sets `db_actual_end_date` to the
incoming `sys_updated_on`. If the actual start is still empty it falls back to
`start_date` — the **only** permitted fallback. Not `sys_created_on`, not the
close timestamp itself, and not `work_start`, which is not mirrored at all;
each would be a different, unstated claim about when work began.

**`db_duration` follows `u_duration`, and only a change to it** (or an insert).
An earlier version re-derived whenever the decoded value differed from the
stored one. That looked like bringing an output into line with its input, and
was worse: a retained baseline row starts with every `db_*` NULL deliberately,
so the first unrelated update — a description edit, a reassignment — would
silently backfill a planned duration from pre-cutover source data.

**A `start_date` change has final precedence**, above the Implement timestamp.
The planner's start is the operational start, even when CloudVision observed
the transition itself.

Then the dependent metrics are recomputed once, from the final values.

### An insert

A Change seen for the first time has no old row. The handler for the state it
*arrived in* runs — a record first seen already Closed gets an end — but no
intermediate transition is invented. Refusing to act at all would leave live
records permanently underived.

### Historical rows stay NULL

A change that has not been updated since CloudVision started watching keeps
NULL derived values, even if it is Closed right now. That is a correctness
requirement, not a gap to fill: deriving a close time from the current state
and `sys_updated_on` would put a confident, wrong timestamp on most of the
imported year.

## 5. The formulas

```text
planned duration = db_duration            (decoded from u_duration)
actual duration  = db_actual_end_date - db_actual_start_date
```

| Condition | Result |
|---|---|
| `u_duration` absent or non-positive | `db_duration` NULL — not zero |
| either actual bound NULL | `db_actual_duration` NULL |
| actual end before actual start | `db_actual_duration` NULL; not clamped to zero |

A negative actual duration means the derived start and end disagree — usually
a `start_date` override landing after an observed close. Reporting a
zero-length activity would hide that.

### Percentages

With a planned duration greater than zero:

```text
actual < planned  ->  unused   = (planned - actual) / planned * 100 ,  exceeded = 0
actual > planned  ->  exceeded = (actual - planned) / planned * 100 ,  unused   = 0
actual = planned  ->  both 0
```

Otherwise both are NULL. Exactly one can ever be non-zero.

Note the direction of `unused`: 20 % unused describes an activity that used
80 % of its window. The inverted reading is a correct number attached to the
opposite claim.

**Exceeded is not capped.** Three times the plan is `200.000`, not `100.000`;
capping would make every serious overrun look identical.

### Delay

```text
actual_end <= end_date  ->  db_delay_duration = INTERVAL '0'
actual_end >  end_date  ->  db_delay_duration = actual_end - end_date
either NULL             ->  NULL
```

`end_date` is ServiceNow's own recalculated planned end — the instance
maintains it from `start_date` and `u_duration`, and CloudVision never writes
it back.

Delay is **independent** of the duration percentages. An activity that starts
early and runs long can exceed its planned duration and still finish before
its planned end:

```text
planned 10:00-20:00, actual 08:00-19:00
  duration 11h vs 10h  ->  exceeded 10.000 %
  finished 19:00 <= 20:00 ->  delay 0
```

### NULL versus zero

```text
NULL = cannot be calculated from what is known
0    = calculated, and the measured deviation is zero
```

Collapsing the two would drag every later average toward zero. Closed on time
is `db_delay_duration = 0`; no actual end is `db_delay_duration = NULL`.

## 6. Decimal policy

Percentages are computed with `Decimal`, never binary floating point.
Timedeltas convert to exact decimal seconds through their integer components:

```text
days * 86400 + seconds + microseconds / 1_000_000
```

`total_seconds()` is deliberately avoided — it returns a float, which would
make the third decimal place depend on binary representation.

| Setting | Value |
|---|---|
| Storage quantum | `0.001` |
| Output precision | two decimals, applied once at serialization |
| Rounding | `ROUND_HALF_UP` |
| Column | `NUMERIC(12, 3)` |

### Why the column is wide

`NUMERIC(7, 3)` caps at `9999.999` — only about 100x the plan:

```text
planned 1h,    actual 3h   ->      200.000 %   fits
planned 15min, actual 2d   ->   19 100.000 %   rejected by NUMERIC(7,3)
planned 5min,  actual 12h  ->   14 300.000 %   rejected by NUMERIC(7,3)
```

A short window that genuinely overran is ordinary. PostgreSQL raises
`numeric field overflow`, and because derivation runs inside the sync page
transaction, that would abort the page, fail the table, hold its watermark
back and fail again on every retry — a permanent stall from one arithmetically
correct value. Migration `0007_widen_percent_columns` moved both columns to
`NUMERIC(12, 3)`, and ChangeForge kept the magnitude: two decimals is an
output rule applied at the serialization boundary, never a reason to narrow
storage.

A ratio beyond even that (a sub-second plan against a multi-month actual) is
**dropped to NULL** rather than truncated or clamped. Self-inconsistent data
should not fail a page, and it should not report a wrong magnitude either.

## 7. Where it runs

Inside the incremental sync's page transaction, for every accepted change row
— not only those with a state change, because moving `u_duration` alters the
planned duration and therefore both percentages with no state change at all.

```text
GET -> convert -> upsert mirror -> transitions -> ChangeForge derivation -> COMMIT
```

Stale and unchanged rows never reach derivation. A stale payload must not move
derived values backwards, and an unchanged row has identical inputs, so
deriving it could only reproduce what is already stored.

A failed derivation rolls the page back and leaves the watermark where it was.

### There is no rebuild command

`app.jobs.rebuild_change_timing_metrics` belonged to the Phase 06 contract and
was removed with it. Under this contract a standalone pass would have only the
current row to look at — precisely the input that cannot answer the question —
so it could not recompute anything the sync had not already computed. Rows
derive as ServiceNow updates them and a cycle observes the change.

## 8. Diagnostics

```sql
-- what a change's derived values are
SELECT number, u_state, start_date, end_date, u_duration,
       db_duration, db_actual_start_date, db_actual_end_date,
       db_actual_duration, db_actual_unused_percents,
       db_actual_percents_exceeded, db_delay_duration
FROM change_request WHERE number = :number;

-- the transitions CloudVision watched happen (audit, not the authority)
SELECT previous_state, new_state, source_sys_updated_on, observed_at
FROM change_state_history
WHERE change_sys_id = (SELECT sys_id FROM change_request WHERE number = :number)
ORDER BY source_sys_updated_on, id;

-- how much of the table has completed at all
SELECT count(*) FILTER (WHERE db_actual_end_date IS NOT NULL) AS with_actual_end,
       count(*) FILTER (WHERE db_actual_end_date IS NULL)     AS without,
       count(*)                                               AS total
FROM change_request;
```

Anomalies are logged with the change `sys_id` only — never a description or
close notes.

## 9. Troubleshooting

**Most changes have NULL derived values.** Expected. Only changes that have
moved since CloudVision started watching have an old-versus-new comparison to
derive from. It shrinks as the instance moves.

**A value looks stale after a planned-date edit.** Derivation runs on accepted
updates, so a re-synced row refreshes. If the row was rejected as stale, the
source version had not advanced — check `sys_updated_on`.

**`unused` and `exceeded` are both 0.** Correct: actual duration equalled
planned duration exactly. Both NULL means `db_duration` is NULL, or the actual
window is incomplete.

**A change is Closed but has no actual end.** Its close happened before
CloudVision observed it. Designed behaviour — see §4.

**The change table fails its sync with a `u_state` error.** The instance
returned a lifecycle value outside the six accepted ones. The watermark is
held, so nothing is skipped; investigate the value before widening the set.

## 10. Guarantees

| Guarantee | How |
|---|---|
| ServiceNow is never modified | Derivation is local; the sync stays GET-only |
| No source column is overwritten | Only the seven `db_*` timing columns are in the UPDATE set |
| The classification column is untouched | `db_change_type` is not in the derived column list |
| Nothing is inferred from the current state alone | Only an old-versus-new comparison, plus the documented `start_date` fallback |
| Values are deterministic | `Decimal` arithmetic, one rounding policy, no clock input |
| Replay changes nothing | Identical source values return the stored derivation untouched |
| A failed derivation cannot advance a watermark | It runs inside the sync page transaction |
| One implementation | The sync is the only path; there is no second engine |
| No percentage is silently truncated or capped | Out-of-range values become NULL |
| Logs carry no sensitive text | Warnings carry a `sys_id` only |

## 11. What this document used to say

The Phase 06 engine derived from `change_state_history`, keyed on the built-in
`state` column, and computed planned duration as `end_date - start_date`. Its
reasoning about NULL versus zero, uncapped overruns, reopen handling and the
single permitted fallback still holds and is still what the current engine
does. Its **names and sources** do not.

| Phase 06 | Current |
|---|---|
| `date_start_actual_db` | `db_actual_start_date` |
| `date_end_actual_db` | `db_actual_end_date` |
| `duration_actual_db` | `db_actual_duration` |
| `duration_delay_db` | `db_delay_duration` |
| `unused_percent_actual_db` | `db_actual_unused_percents` |
| `exceeded_percent_actual_db` | `db_actual_percents_exceeded` |
| `change_type_db` | `db_change_type` |
| `planned_duration = end_date - start_date` | `db_duration`, decoded from `u_duration` |
| lifecycle read from `state` | lifecycle read from `u_state` |
| `calendar_duration` mirrored | not mirrored |
| `work_start` / `work_end` mirrored | not mirrored |
| authority: `change_state_history` replay | authority: old source row versus new |
| `rebuild_change_timing_metrics` | removed |

None of the left-hand names exists in the database. Migrations `0013` through
`0016` are the record of the replacement, and
[`../PHASES.md`](../PHASES.md) holds the amendment itself.
