# Runbook: change timing metrics

How CloudVision decides when a change activity really ran, and how that
compared with its plan.

```bash
cd backend
python -m app.jobs.rebuild_change_timing_metrics --dry-run   # what would change
python -m app.jobs.rebuild_change_timing_metrics --confirm   # rebuild
```

Nothing here contacts ServiceNow. During normal operation the metrics are
maintained by the incremental sync; the rebuild command exists only for
history recorded before this code did.

---

## 1. Source facts versus derived facts

| ServiceNow source fact | CloudVision-derived |
|---|---|
| `start_date` — planned start | `date_start_actual_db` |
| `end_date` — planned end | `date_end_actual_db` |
| `calendar_duration` — source duration (`INTERVAL`) | `duration_actual_db` |
| `work_start`, `work_end` — source timestamps | `duration_delay_db` |
| `state`, `sys_updated_on` | `unused_percent_actual_db`, `exceeded_percent_actual_db` |

No source column is ever written by this phase. Every derived column ends in
`_db`, and no ServiceNow field does, so the suffix alone tells a reader which
side of the line a value is on.

`change_type_db` also ends in `_db` but belongs to **Phase 07**. Timing never
reads or writes it.

## 2. State codes

Resolved from the verified discovery artifact, not written into the code:

| Raw | Display | Role in timing |
|---|---|---|
| `-1` | Implement | starts the activity |
| `3` | Closed | ends the activity |
| `4` | Canceled | **no timing rule** |

Resolution goes through `docs/servicenow/discovery.json`. An operator who
needs to pin the codes directly can set them in
`config/servicenow_source_overrides.toml` under `[changes.state_values]`,
which wins over discovery.

If Implement or Closed cannot be resolved, the change table fails its sync
with a message naming both fixes. It does **not** fall back to `-1`/`3`: a
guessed code on a customised instance would derive wrong timestamps for every
change while looking perfectly healthy.

Canceled is resolved and carried but drives nothing. The project defines no
automatic actual-end for a cancelled change, and inventing one would put a
fabricated end timestamp on every abandoned activity.

## 3. Transition timestamp authority

Actual timestamps come from `change_state_history.source_sys_updated_on` —
the ServiceNow update time of that specific transition.

Never from `observed_at`, the sync completion time, a later unrelated
`sys_updated_on`, or the wall clock. `observed_at` remains useful provenance
(when CloudVision noticed) but is not the business time: after an outage it
can order two transitions backwards.

History is replayed in this order:

```sql
ORDER BY source_sys_updated_on ASC, id ASC
```

The row id is only a tie-breaker, so two transitions sharing a source second
still replay deterministically.

## 4. The rules

### Actual start

On a transition **into Implement**:

- if `date_start_actual_db` is empty, set it to that transition's
  `source_sys_updated_on`;
- clear any existing `date_end_actual_db` (see reopen).

An already-populated actual start is **never replaced**. Actual start means
when work first began; moving it to a reopen would erase the fact that the
change ran earlier at all.

### Actual end

On a transition **into Closed**:

- set `date_end_actual_db` to that transition's `source_sys_updated_on`;
- if actual start is still empty, fall back to `change_request.start_date`.

That fallback is the **only** one. Not `work_start`, not `sys_created_on`,
not `sys_updated_on`, not the close timestamp itself — each would be a
different, unstated claim about when work began. If `start_date` is also
absent, actual start stays NULL.

### Reopen

```text
Implement T1  ->  Closed T2  ->  Implement T3  ->  Closed T4
```

| After | actual start | actual end |
|---|---|---|
| T3 | `T1` (kept) | `NULL` |
| T4 | `T1` | `T4` |

Because the end becomes NULL at T3, every end-dependent metric becomes NULL
with it — duration, both percentages and the delay. They must not retain
values from the previous closure: reporting a finished activity that is
currently running again is a confident, wrong statement.

### No observed history

If a change has no recorded transition, every timing field stays NULL — even
if the record is Closed right now.

This is a correctness requirement, not a limitation to work around. Phase 04
imported a year of history as a snapshot; Phase 05 records only transitions
CloudVision actually watched happen. Deriving a close time from the current
`state` and `sys_updated_on` would put a confident, wrong timestamp on most
of that year.

## 5. The formulas

```text
planned_duration = end_date - start_date            (never calendar_duration)
actual_duration  = date_end_actual_db - date_start_actual_db
```

| Condition | Result |
|---|---|
| either planned bound NULL | planned duration NULL |
| `end_date <= start_date` | planned duration NULL — not zero, not absolute-valued |
| either actual bound NULL | `duration_actual_db` NULL |
| actual end before actual start | `duration_actual_db` NULL + warning; not clamped to zero |

### Percentages

With a valid planned duration greater than zero:

```text
actual < planned  ->  unused   = (planned - actual) / planned * 100 ,  exceeded = 0
actual > planned  ->  exceeded = (actual - planned) / planned * 100 ,  unused   = 0
actual = planned  ->  both 0
```

Otherwise both are NULL. Exactly one can ever be non-zero.

**Exceeded is not capped.** Three times the plan is `200.000`, not `100.000`;
capping would make every serious overrun look identical.

### Delay

```text
actual_end <= end_date  ->  duration_delay_db = INTERVAL '0'
actual_end >  end_date  ->  duration_delay_db = actual_end - end_date
either NULL             ->  NULL
```

Delay is **independent** of the duration percentages. A change that starts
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
is `duration_delay_db = 0`; no actual end is `duration_delay_db = NULL`.

## 6. Decimal policy

Percentages are computed with `Decimal`, never binary floating point.
Timedeltas convert to exact decimal seconds through their integer components:

```text
days * 86400 + seconds + microseconds / 1_000_000
```

`total_seconds()` is deliberately avoided — it returns a float, which would
make the third decimal place depend on binary representation and could differ
between the sync path and the rebuild.

| Setting | Value |
|---|---|
| Quantum | `0.001` |
| Rounding | `ROUND_HALF_UP` |
| Column | `NUMERIC(12, 3)` |

### Why the column was widened

The columns were created as `NUMERIC(7, 3)`, which caps at `9999.999` — only
about 100x the plan. Measured against the formula:

```text
planned 1h,    actual 3h   ->      200.000 %   fits
planned 15min, actual 2d   ->   19 100.000 %   rejected by NUMERIC(7,3)
planned 5min,  actual 12h  ->   14 300.000 %   rejected by NUMERIC(7,3)
```

A short window that genuinely overran is ordinary. PostgreSQL raises
`numeric field overflow`, and because the projection runs inside the sync page
transaction, that would abort the page, fail the table, hold its watermark
back and fail again on every retry — a permanent stall from one arithmetically
correct value. Migration `0007_widen_percent_columns` moves both columns to
`NUMERIC(12, 3)`; the scale is unchanged, so no stored value moves.

A ratio beyond even that (a sub-second plan against a multi-month actual) is
dropped to NULL with the reason code `percent_exceeds_column_precision`. Not
clamped, not truncated — and never silent.

## 7. Where it runs

### Incremental sync

Inside the existing Phase 05 page transaction. There is no second sync path.

```text
GET -> convert -> upsert mirror -> record transitions -> project timing -> COMMIT
```

Projection covers **every accepted row**, not only those with a new
transition. A ServiceNow update that moves `end_date` changes the planned
duration, and therefore the percentages and the delay, with no state change
at all.

Excluded:

- **stale rows** — an older source version must not move derived timing
  backwards;
- **unchanged rows** — identical inputs, so a projection could only reproduce
  what is already stored.

If projection raises, the page transaction rolls back, the table is marked
failed and its watermark is not advanced. The next cycle re-reads the same
window under the normal Phase 05 replay rules.

### Rebuild command

```bash
cd backend
python -m app.jobs.rebuild_change_timing_metrics --dry-run
python -m app.jobs.rebuild_change_timing_metrics --confirm
python -m app.jobs.rebuild_change_timing_metrics --confirm --batch-size 200
```

```powershell
cd backend
.venv\Scripts\python -m app.jobs.rebuild_change_timing_metrics --dry-run
.venv\Scripts\python -m app.jobs.rebuild_change_timing_metrics --confirm
```

Same calculation service as the sync, so a rebuilt value and a synced value
cannot disagree. It walks the change table in bounded keyset batches, and
only issues an `UPDATE` where the derived values actually differ — which is
what makes the counters honest and a re-run a genuine no-op.

It reads local PostgreSQL only. No ServiceNow request, no `sync_runs` row, no
watermark change: a rebuild is not a synchronisation, and recording it as one
would corrupt the meaning of both.

| Exit | Meaning |
|---|---|
| 0 | completed |
| 1 | failed, or a bad flag |
| 2 | confirmation missing — nothing read or written |

**What it cannot do.** It replays only transitions CloudVision recorded.
Changes imported historically with no history keep NULL timing until they
move again. The single exception is the documented planned-start fallback for
an observed Closed transition. Reconstructing the real past would need a
separate, deliberate decision to ingest ServiceNow's own audit tables — that
is explicitly not part of this phase.

## 8. Diagnostics

```sql
-- what a change's timing is, and the history behind it
SELECT number, state, start_date, end_date,
       date_start_actual_db, date_end_actual_db, duration_actual_db,
       unused_percent_actual_db, exceeded_percent_actual_db, duration_delay_db
FROM change_request WHERE number = :number;

SELECT previous_state, new_state, source_sys_updated_on, observed_at
FROM change_state_history
WHERE change_sys_id = (SELECT sys_id FROM change_request WHERE number = :number)
ORDER BY source_sys_updated_on, id;

-- how much of the table is derivable at all
SELECT count(*) FILTER (WHERE date_end_actual_db IS NOT NULL) AS with_actual_end,
       count(*) FILTER (WHERE date_end_actual_db IS NULL)     AS without,
       count(*)                                               AS total
FROM change_request;
```

Anomalies are logged as stable reason codes with the change `sys_id` only —
never a description, implementation plan or close notes:

| Reason code | Meaning |
|---|---|
| `actual_end_before_actual_start` | derived end precedes derived start; duration and percentages left NULL |
| `planned_end_not_after_planned_start` | `end_date <= start_date`; percentages left NULL |
| `percent_exceeds_column_precision` | ratio beyond `NUMERIC(12,3)`; percentages left NULL |

## 9. Troubleshooting

**Most changes have NULL timing.** Expected after the historical import. Only
changes that have moved since CloudVision started watching have transitions.
The count query above shows the split; it improves as the instance moves.

**A metric looks stale after a planned-date edit.** The projection runs on
accepted updates, so a re-synced row refreshes. If the row was rejected as
stale, the source version had not advanced — check `sys_updated_on`.

**`unused` and `exceeded` are both 0.** Correct: actual duration equalled
planned duration exactly. Both NULL means the planned window was missing,
zero-length or inverted.

**A change is Closed but has no actual end.** Its close happened before
CloudVision observed it. This is the designed behaviour, not a bug — see §4.

**The change table fails its sync with a state-semantics error.** Discovery
no longer names Implement or Closed. Re-run
`python -m app.jobs.servicenow_discover`, or pin the codes in
`config/servicenow_source_overrides.toml`.

## 10. Guarantees

| Guarantee | How |
|---|---|
| ServiceNow is never modified | Timing is computed locally; the sync remains GET-only |
| No source column is overwritten | Only the six `*_db` columns are in the UPDATE set |
| Phase 07's column is untouched | `change_type_db` is not in the timing column list |
| Nothing is inferred from the current state | Only recorded transitions plus the documented planned-start fallback |
| Metrics are deterministic | `Decimal` arithmetic, one rounding policy, no clock input |
| Replay changes nothing | Same inputs produce the same result; unchanged rows are not rewritten |
| A failed projection cannot advance a watermark | It runs inside the Phase 05 page transaction |
| One implementation | The sync and the rebuild call the same service |
| No percentage is silently truncated or capped | Out-of-range values become NULL with a reason code |
| Logs carry no sensitive text | Warnings carry a `sys_id` and a reason code only |
