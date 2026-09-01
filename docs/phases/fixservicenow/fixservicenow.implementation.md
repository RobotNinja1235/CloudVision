# ChangeForge — ServiceNow Change Lifecycle & Intelligence Amendment
## Binding implementation architecture for CloudVision Change ingestion, lifecycle derivation, AI classification, and analytics

> **Project codename:** ChangeForge  
> **Artifact:** `fixservicenow.implementation.md`  
> **Status:** Detailed implementation contract / amendment plan  
> **Scope:** `change_request` only, plus CloudVision components that consume Change data  
> **ServiceNow direction:** strictly read-only / pull-only  
> **Sync cadence after cutover:** every 20 minutes

---

# 1. Purpose

This amendment redesigns the CloudVision Change pipeline so `change_request` follows one explicit and auditable lifecycle model.

The goals are:

1. Keep the ServiceNow Change source contract minimal and aligned with the fields actually needed by CloudVision.
2. Rename the existing CloudVision Change-derived fields to the agreed `db_*` naming convention.
3. Add `db_duration` as a normalized PostgreSQL duration derived from ServiceNow `u_duration`.
4. Stop reconstructing actual timing from old historical state data as the authority for the new fields. The new derived values are driven by the Change records CloudVision observes during incremental synchronization.
5. Import the last year of Change source records as a historical baseline, while setting **all** `db_*` fields to `NULL` for that baseline.
6. From cutover onward, process every tracked Change through the same deterministic state machine.
7. Recalculate only derived fields whose dependencies actually changed.
8. Exclude Canceled Changes and rows whose relevant metric is `NULL` from Change analytics.
9. Rebuild `db_change_type` as a bounded single-model AI classification task driven by `short_description` and `description`.
10. Keep AI outside the ServiceNow source-sync transaction so an AI failure can never block synchronization.
11. Prevent stale/out-of-order AI results from overwriting a newer classification using a deterministic text hash and classifier fingerprint.
12. Preserve ServiceNow read-only behavior and all unrelated accepted cross-phase guarantees.

This document is the binding business/architecture contract. Implementation must not infer new behavior merely from field names.

---

# 2. Architectural decision: no four-agent classifier chain

`db_change_type` does **not** require four AI agents and does not require agents recursively calling one another.

There are four logical components, but only one is an AI component:

```text
ServiceNow
    |
    | GET-only
    v
+------------------------+
| 1. Sync Orchestrator   |
| changed records        |
| OLD <-> NEW comparison |
+-----------+------------+
            |
            +-----------------------------+
            |                             |
            v                             v
+------------------------+       +------------------------+
| 2. Lifecycle /         |       | 3. Classification     |
| Calculation Engine     |       | Worker                |
| deterministic only     |       | one approved LLM      |
+-----------+------------+       +-----------+------------+
            |                                |
            +---------------+----------------+
                            |
                            v
                   +------------------+
                   | PostgreSQL       |
                   | source + db_*    |
                   +--------+---------+
                            |
                            v
                   +------------------+
                   | 4. Analytics /   |
                   | RAG / UI         |
                   +------------------+
```

The classifier has exactly one responsibility:

```text
short_description + description
        ->
one of seven exact Change categories
        ->
db_change_type
```

Duration conversion, date subtraction, percentages, delay calculation, state transition detection, null handling and graph eligibility are deterministic code and must never be delegated to AI.

---

# 3. Final ServiceNow source authority for `change_request`

The amended Change source contract keeps these ServiceNow facts:

| CloudVision field | Authority / meaning |
|---|---|
| `sys_id` | Stable ServiceNow record identity |
| `number` | Human-visible Change/activity number |
| `sys_created_on` | When the ServiceNow Change record was created |
| `sys_updated_on` | When the ServiceNow record was last updated |
| `state` | Current Change/activity state |
| `short_description` | Change title / short activity description |
| `description` | Detailed activity description |
| `type` | Existing company Change/activity type |
| `start_date` | Planned activity start |
| `end_date` | Planned activity end; automatically recalculated by ServiceNow from `start_date` and/or `u_duration` |
| `assignment_group` | Cloud team responsible for the activity |
| `business_service` | Cloud service related to the activity |
| `u_duration` | **Planned activity duration.** A custom ServiceNow field defined directly on `change_request`, `sys_dictionary` type `glide_duration`, encoded relative to 1970-01-01. Verified by Phase 02 discovery as `planned_duration -> u_duration`. |

`calendar_duration` is **not** in this list. It exists in ServiceNow - inherited from
the parent `task` table - and Phase 02 discovery keeps it as the separate logical
field `source_duration`. It is not the planned-duration authority, it is not an
input to `db_duration`, and ChangeForge stops mirroring it into the CloudVision
Change model (§4).

ServiceNow remains read-only. CloudVision must never PATCH/PUT/POST these Change records.

---

# 4. Fields removed from `change_request`

Remove these **six** columns from **`change_request` only** and stop
requesting/mapping them for Change synchronization:

```text
active
close_notes
assigned_to
implementation_plan
company
calendar_duration
```

`calendar_duration` joins this list because Phase 02 discovery verified that the
planned duration comes from `u_duration`, a different field. `calendar_duration`
is a separate inherited `task` column, it is unpopulated on the instance, and
after §7 nothing in ChangeForge consumes it. It is removed from the CloudVision
model, not from ServiceNow, and it remains in the discovery evidence because it
genuinely exists there.

This does **not** authorize removing same-named fields from:

```text
incident
problem
sc_req_item
```

Before dropping a Change column, perform a repository-wide dependency audit covering at least:

- ServiceNow discovery/mapping fixtures;
- historical import;
- incremental sync;
- SQLAlchemy model;
- Pydantic schemas;
- API responses;
- analytics;
- RAG/search document builders;
- deterministic document hashes;
- AI prompt/context builders;
- tests;
- benchmarks;
- docs.

The audit covers `calendar_duration` on the same terms as the other five. It must
not survive as a hidden Change RAG, analytics, serializer or assistant
dependency.

A blind `DROP COLUMN` before dependency repair is prohibited.

---

# 5. Canonical Change field rename contract

**`calendar_duration` is not renamed into `u_duration`.** They are two distinct
ServiceNow fields, and an earlier draft of this contract wrongly presented them
as one field being renamed. Phase 02 discovery has since verified both
separately: `planned_duration -> u_duration` (defined on `change_request`) and
`source_duration -> calendar_duration` (inherited from `task`). `u_duration` is
therefore **newly mirrored** from its own verified source field, while
`calendar_duration` is **removed** from the Change model (§4).

The renames below are CloudVision-derived columns only. No ServiceNow source
column is renamed by this amendment.

| Old name | New name |
|---|---|
| `date_start_actual_db` | `db_actual_start_date` |
| `date_end_actual_db` | `db_actual_end_date` |
| `duration_actual_db` | `db_actual_duration` |
| `unused_percent_actual_db` | `db_actual_unused_percents` |
| `exceeded_percent_actual_db` | `db_actual_percents_exceeded` |
| `duration_delay_db` | `db_delay_duration` |
| `change_type_db` | `db_change_type` |

Add two new columns:

```text
u_duration     newly mirrored ServiceNow source fact (glide_duration)
db_duration    CloudVision-derived PostgreSQL INTERVAL, decoded from u_duration
```

The exact canonical spelling is:

```text
db_actual_unused_percents
```

`db_actual_unused_precents` is a typo and must not become a live schema name.

The end state should expose one canonical field per concept rather than duplicate old/new columns.

---

# 6. Final `db_*` field contract

Every field beginning with `db_` is CloudVision-owned rather than ServiceNow-owned.

| Field | Final storage type | Meaning |
|---|---|---|
| `db_duration` | PostgreSQL `INTERVAL` | Planned duration converted from `u_duration` |
| `db_actual_start_date` | timezone-aware timestamp | Operational start according to this state machine |
| `db_actual_end_date` | timezone-aware timestamp | Actual end captured when state becomes Closed |
| `db_actual_duration` | PostgreSQL `INTERVAL` | Valid `db_actual_end_date - db_actual_start_date` |
| `db_actual_unused_percents` | numeric/decimal, wide magnitude (§6.1) | Percent of planned duration not used |
| `db_actual_percents_exceeded` | numeric/decimal, wide magnitude (§6.1) | Percent by which actual duration exceeded planned duration |
| `db_delay_duration` | PostgreSQL `INTERVAL` | Positive completion delay beyond planned `end_date`, otherwise zero |
| `db_change_type` | constrained text/enum | One of seven exact AI-selected categories |

The following three fields must share the same true duration type:

```text
db_duration
db_actual_duration
db_delay_duration
```

Do not store them as display strings such as `"22 10:30:00"`. UI formatting is separate from database storage.

## 6.1 Percentage precision - magnitude first

The two-decimal requirement is a **presentation and canonical-output** rule, not
a storage width. Do not narrow the column to obtain it.

The exceeded percentage is deliberately uncapped: a fifteen-minute window that
actually ran two days is 19 100 %, a real measurement that a narrow numeric type
rejects outright. The existing schema already widened this deliberately, and
that magnitude must be preserved.

So:

```text
storage    keep the existing wide numeric magnitude
output     deterministic rounding to exactly 2 decimal places
```

Round once, at the canonical output boundary, so the API and the UI cannot
disagree. Never reduce the maximum representable percentage merely to obtain two
decimal places.

---

# 7. `u_duration` normalization

`u_duration` is a **ServiceNow source fact**, verified by Phase 02 discovery:
defined directly on `change_request`, `sys_dictionary` internal type
`glide_duration`, `max_length` 40. It is mirrored as received and never written
back.

It is **not a business timestamp.** ServiceNow encodes the planned duration
using a date/time-like value based on:

```text
1970-01-01 00:00:00
```

Example:

```text
u_duration = 1970-01-02 10:20:00
```

Normalize as:

```text
1970-01-02 10:20:00
-
1970-01-01 00:00:00
=
1 day 10:20:00
```

Store:

```text
db_duration = INTERVAL '1 day 10:20:00'
```

Treat `u_duration` as an encoded duration, **not** a real business timestamp.
Do not timezone-shift it before subtracting the fixed base - the base is a fixed
epoch marker, not a local instant, and shifting it would corrupt every duration
by the offset.

The verified instance sample decodes exactly this way:

```text
u_duration = 1970-01-23 10:30:00
    ->
db_duration = INTERVAL '22 days 10:30:00'
```

`calendar_duration` is never an input to this decode.

Whenever incoming `u_duration` differs from the persisted value:

```text
u_duration changed
    ->
recompute db_duration
```

If completed-activity data exists, recompute the dependent percentage metrics and delay after the final incoming source values have been applied.

ServiceNow is expected to prevent zero duration, but CloudVision must still defend against malformed/non-positive values and never divide by zero.

---

# 8. Historical bootstrap: last year only

At cutover, import all Change records whose:

```text
sys_created_on >= cutover_at - 1 year
AND
sys_created_on <= cutover_at
```

The historical population is defined by `sys_created_on`, not `sys_updated_on`.

A Change created more than one year before cutover must not enter the baseline merely because it was updated recently.

## 8.1 Historical `db_*` rule

During the bootstrap import:

```text
ALL db_* fields = NULL
```

Including:

```text
db_duration
db_actual_start_date
db_actual_end_date
db_actual_duration
db_actual_unused_percents
db_actual_percents_exceeded
db_delay_duration
db_change_type
```

Do not reconstruct historical actual timing.
Do not classify historical rows with AI.
Do not reuse old Phase 6/7 derived values as if they were produced by this new contract.

The reason is simple: CloudVision must not pretend it observed lifecycle events that occurred before the new mechanism was active.

## 8.2 After bootstrap

After bootstrap completes there is no special execution path for "old" rows.

Example:

```text
Historical row after bootstrap:
state = Scheduled
db_* = NULL

Later live sync:
Scheduled -> Implement

Result:
db_actual_start_date = incoming.sys_updated_on
```

From that moment the same normal lifecycle engine applies.

## 8.3 Bootstrap idempotency

A rerun of historical bootstrap after live tracking has started must **not** wipe derived values created after cutover.

Persist an explicit fixed boundary in the existing sync/provenance architecture:

```text
cutover_at
baseline_cutoff_at = cutover_at - 1 year
bootstrap_completed_at
incremental watermark
```

Reuse existing coordination/sync metadata if it already supports this rather than inventing a redundant subsystem.

---

# 9. Incremental synchronization every 20 minutes — **all four datasets**

**CV-CF-PLAN-001.** An earlier draft described this as a Change-only cadence.
That is not implementable against the real architecture and is corrected here.

The repository has **one** scheduler job, **one** `ServiceNowSyncService.run_cycle()`,
**one** shared `SYNC_ORDER` (`= IMPORT_ORDER`) and **one** setting,
`servicenow_sync_interval_minutes`. There is no per-dataset interval to change,
and inventing one would mean a second scheduler.

So the decision is global and intentional:

```text
servicenow_sync_interval_minutes: 30 -> 20
```

**ServiceNow synchronization for all four datasets runs every 20 minutes:**
`change_request`, `problem`, `incident`, `sc_req_item`. ChangeForge knowingly
supersedes the previous 30-minute global cadence, and the Phase 05 contract must
say so rather than leaving the documents disagreeing with the code.

**This changes ingestion frequency and nothing else.** It must not alter
Problem, Incident or Request source schemas, analytics semantics or lifecycle
behaviour. Preserve unchanged:

- the single scheduler and single `run_cycle()`;
- the shared coordinator and locking;
- per-source/table watermarks;
- fixed run upper bounds;
- the source-publication barrier;
- `SYNC_ORDER` semantics and ordering.

**Required regression evidence:** one cycle still processes all four datasets in
`SYNC_ORDER`; every table keeps its own watermark and advances only under the
existing publication barrier; a failure in one dataset does not advance another's
watermark; and the configured interval is read from the single setting rather
than hardcoded anywhere.

Reuse the existing Phase 5 incremental architecture. Do not create a second competing Change synchronization engine.

`sys_updated_on` identifies which rows may have changed.

Conceptually:

```text
query_from = previous_successful_watermark - overlap
query_until = fixed run upper bound
```

Query:

```text
sys_updated_on >= query_from
sys_updated_on <= query_until
ORDER BY sys_updated_on, sys_id
```

Use the repository's existing deterministic pagination rules.

Overlap intentionally permits duplicate reads. Idempotent upsert and OLD-vs-NEW comparison prevent duplicate business effects.

Advance the authoritative watermark only after the relevant source batch/table synchronization succeeds under the existing transaction/publication contract.

A failed run must not mark unseen records as current.

---

# 10. Which unknown records may be inserted later

After cutover:

- new Change records created after cutover are inserted normally;
- a row belonging to the fixed one-year baseline that was accidentally missed may be recovered;
- a row created **before** the fixed baseline cutoff must not suddenly be inserted later merely because its `sys_updated_on` changed.

Use the persisted fixed baseline boundary to enforce this.

There is no source-delete synchronization for Change because the business lifecycle uses Canceled instead of deletion.

---

# 11. OLD-vs-NEW change detection

`sys_updated_on` answers:

> Which row should CloudVision inspect?

It does not answer:

> Which business field changed?

For an existing Change returned by incremental sync, compare persisted OLD source values to incoming NEW source values before applying derived side effects.

At minimum detect:

```text
state_changed
start_date_changed
end_date_changed
u_duration_changed
short_description_changed
description_changed
```

Repeated retrieval of an identical source row must be a no-op for derived behavior.

An identical refetch must never:

- reset actual start;
- reset actual end;
- rerun AI;
- duplicate a transition;
- alter a metric.

---

# 12. Binding Change state values

Use raw numeric values:

```text
Implement = -1
Closed    = 3
Canceled  = 4
```

Do not trigger lifecycle logic using localized display labels.

**These are integers, and the runtime constants must become integers.** The
`change_request.state` column is `Integer`, while the current lifecycle
constants are strings (`"-1"`, `"3"`, `"4"`). A string compared against an
integer column never matches, so the migration to integer constants is part of
this amendment rather than a tidy-up: update every comparison and test together,
and leave no competing string and integer lifecycle constants in active runtime.

Other state values remain source facts but receive no invented behavior in this amendment.

---

# 13. Transition to Implement

Trigger:

```text
old.state != -1
AND
new.state == -1
```

For a newly inserted live Change first observed in Implement, apply the same Implement-entry behavior.

Actions:

```text
db_actual_start_date = incoming.sys_updated_on

db_actual_end_date = NULL
db_actual_duration = NULL
db_actual_unused_percents = NULL
db_actual_percents_exceeded = NULL
db_delay_duration = NULL
```

This starts a new execution cycle.

If the same ServiceNow update also changes `start_date`, the explicit `start_date` override rule later in this document has final precedence for `db_actual_start_date`.

---

# 14. Transition to Closed

Trigger:

```text
old.state != 3
AND
new.state == 3
```

For an eligible newly created live record first observed already Closed, apply the Closed-entry handler without trying to invent intermediate transitions that CloudVision never observed.

Actions:

```text
db_actual_end_date = incoming.sys_updated_on
```

Then:

```text
if db_actual_start_date IS NULL:
    db_actual_start_date = incoming.start_date
```

After all source/precedence rules are applied, calculate the final dependent metrics once.

Closed means **only**:

```text
state = 3
```

---

# 15. Leaving Closed

Trigger:

```text
old.state == 3
AND
new.state != 3
```

Clear completed-cycle outcome fields immediately:

```text
db_actual_end_date = NULL
db_actual_duration = NULL
db_actual_unused_percents = NULL
db_actual_percents_exceeded = NULL
db_delay_duration = NULL
```

The generic leaving-Closed rule does not itself clear `db_actual_start_date`.

If the new state is Implement, the Implement handler sets a fresh start.

This prevents a reopened/non-Closed activity from temporarily carrying completion results from the previous cycle.

---

# 16. Canceled behavior

Canceled is:

```text
state = 4
```

Do not invent a delete flow.

Do not automatically erase all stored evidence merely because `Implement -> Canceled` occurred.

Instead apply a stronger analytics rule:

```text
Canceled rows never participate in Change graphs/statistics.
```

If a row specifically goes `Closed -> Canceled`, the leaving-Closed rule still clears the old completion outcome fields.

---

# 17. Binding `start_date` override rule

Whenever incoming `start_date` changes:

```text
db_actual_start_date = new start_date
```

This is an explicit business rule and intentionally overrides the pure semantic idea of immutable observed actual-start time.

Example:

```text
old start_date = 10:00
old db_actual_start_date = 10:15   # originally captured from Implement

new start_date = 11:00
```

Required result:

```text
db_actual_start_date = 11:00
```

If `db_actual_end_date` exists, recalculate:

```text
db_actual_duration
db_actual_unused_percents
db_actual_percents_exceeded
db_delay_duration
```

using the final incoming ServiceNow row.

This rule has explicit final precedence over the Implement timestamp if both changes occur in the same ServiceNow update.

---

# 18. ServiceNow automatic `end_date` dependency

Users do not directly edit `end_date` in this business process.

ServiceNow recalculates `end_date` automatically from:

```text
start_date
u_duration
```

CloudVision therefore must:

- persist the incoming `end_date` as ServiceNow source authority;
- never write `end_date` back to ServiceNow;
- treat `end_date` as a transitive dependency of `start_date`/`u_duration`;
- use the final incoming `end_date` when recalculating delay.

When `start_date` or `u_duration` changes, CloudVision must use the updated `end_date` received in that same coherent ServiceNow row rather than calculating and overwriting a competing planned end.

---

# 19. Derived dependency graph

```text
u_duration
    |
    v
db_duration
    |
    +------------------------+
    |                        |
    v                        v
unused %                 exceeded %

state -> Implement
    |
    v
db_actual_start_date

start_date changed
    |
    +----> db_actual_start_date = new start_date
    |
    +----> ServiceNow supplies updated end_date

state -> Closed
    |
    v
db_actual_end_date

db_actual_start_date + db_actual_end_date
    |
    v
db_actual_duration
    |
    +------------------------+
    |                        |
    v                        v
unused %                 exceeded %

end_date + db_actual_end_date
    |
    v
db_delay_duration
```

Recalculation is dependency-driven, not "recompute everything every sync".

---

# 20. Calculation engine

All calculations are deterministic and use timezone-aware datetime values, PostgreSQL-native intervals and decimal/numeric math.

## 20.1 Actual duration

Required inputs:

```text
db_actual_start_date
db_actual_end_date
```

Formula:

```text
db_actual_duration =
db_actual_end_date - db_actual_start_date
```

If either input is `NULL`:

```text
db_actual_duration = NULL
```

If:

```text
db_actual_end_date < db_actual_start_date
```

then:

```text
db_actual_duration = NULL
db_actual_unused_percents = NULL
db_actual_percents_exceeded = NULL
```

Never persist a negative actual duration.

## 20.2 Unused planned time percentage

Required:

```text
db_duration > 0
db_actual_duration IS NOT NULL
```

Formula:

```text
(db_duration - db_actual_duration)
--------------------------------- * 100
            db_duration
```

Rule:

```text
if db_actual_duration > db_duration:
    db_actual_unused_percents = 0.00
else:
    db_actual_unused_percents =
        ((db_duration - db_actual_duration) / db_duration) * 100
```

Examples:

```text
planned = 10h
actual  = 8h
unused  = 20.00
```

```text
planned = 10h
actual  = 12h
unused  = 0.00
```

## 20.3 Exceeded planned time percentage

Required:

```text
db_duration > 0
db_actual_duration IS NOT NULL
```

Formula:

```text
(db_actual_duration - db_duration)
--------------------------------- * 100
             db_duration
```

Rule:

```text
if db_duration > db_actual_duration:
    db_actual_percents_exceeded = 0.00
else:
    db_actual_percents_exceeded =
        ((db_actual_duration - db_duration) / db_duration) * 100
```

Equality produces `0.00`.

Examples:

```text
planned = 10h
actual  = 8h
exceeded = 0.00
```

```text
planned = 10h
actual  = 12h
exceeded = 20.00
```

## 20.4 Delay duration

Required inputs:

```text
end_date
db_actual_end_date
```

Rule:

```text
if either input is NULL:
    db_delay_duration = NULL

elif db_actual_end_date <= end_date:
    db_delay_duration = INTERVAL '0'

else:
    db_delay_duration = db_actual_end_date - end_date
```

Delay is a duration, not a percentage.

## 20.5 Defensive invalid handling

ServiceNow is expected to enforce a non-zero `u_duration`, but CloudVision still must not divide by zero.

If:

```text
db_duration IS NULL
OR
db_duration <= INTERVAL '0'
```

then dependent percentages are `NULL`.

---

# 21. Recalculation matrix

| Event | `db_duration` | actual start | actual end | actual duration | unused % | exceeded % | delay |
|---|---:|---:|---:|---:|---:|---:|---:|
| identical refetch | unchanged | unchanged | unchanged | unchanged | unchanged | unchanged | unchanged |
| `u_duration` changed | recompute | unchanged unless another rule applies | unchanged | unchanged unless another rule applies | recompute if possible | recompute if possible | recompute from final incoming `end_date` if actual end exists |
| `start_date` changed | unchanged unless `u_duration` also changed | **set to new `start_date`** | unchanged | recompute if actual end exists | recompute if possible | recompute if possible | recompute from final incoming `end_date` if actual end exists |
| state -> Implement | unchanged | set from `sys_updated_on` | NULL | NULL | NULL | NULL | NULL |
| state -> Closed | unchanged | preserve; if NULL use `start_date` | set from `sys_updated_on` | compute | compute | compute | compute |
| Closed -> other state | unchanged | generic rule preserves | NULL | NULL | NULL | NULL | NULL |
| Implement -> Canceled | unchanged | preserve | preserve current value if any | preserve current value if any | preserve | preserve | preserve; analytics excludes row |
| text change only | unchanged | unchanged | unchanged | unchanged | unchanged | unchanged | unchanged |

---

# 22. Multi-change precedence

A single ServiceNow update may change several fields. Do not let accidental ORM assignment order define business behavior.

Use this deterministic sequence:

1. Parse and validate the complete incoming source row.
2. Snapshot OLD row and compute change flags.
3. Apply incoming ServiceNow source values.
4. If leaving Closed, clear old completion outcome fields.
5. If entering Implement, set actual start from `sys_updated_on` and clear prior end/outcomes.
6. If entering Closed, set actual end from `sys_updated_on`; if actual start is still NULL, use `start_date`.
7. If `u_duration` changed, compute the new `db_duration`.
8. If `start_date` changed, **overwrite `db_actual_start_date` with new `start_date`**.
9. Use the final incoming ServiceNow `end_date`.
10. Recompute all affected deterministic metrics **once**.
11. Persist source + deterministic derived row atomically.
12. Commit.
13. Only after commit, dispatch required AI classification work.

This ordering is binding.

---

# 23. Historical baseline versus live derived processing

Bootstrap:

```text
source fields only
->
all db_* NULL
```

Post-cutover incremental event:

```text
source update
->
lifecycle/calculation rules
->
optional AI classification
```

A historical row that later receives a real incremental change is processed normally from that point onward.

---

# 24. `db_change_type` AI contract

## 24.1 Exact allowed values

`db_change_type` may contain only one of:

```text
תחזוקה
שדרוג
גיבוי ושחזור
מיגרציה
גריטה
חידוש תעודות
טיפול בתקלה
```

Historical bootstrap rows begin with:

```text
db_change_type = NULL
```

New/live rows default to:

```text
db_change_type = תחזוקה
```

before/while classification is attempted.

## 24.2 Classification input

The classifier receives only:

```text
short_description
description
```

Do not use `assignment_group` or `business_service` as classification evidence, because those can create spurious associations between teams/services and activity types.

## 24.3 Category semantics

### תחזוקה

Primary purpose is planned operational/maintenance work such as:

- installation of a new system, service or component;
- Deployment;
- health/integrity testing;
- load testing;
- DR exercise/test;
- Failover work/test;
- release/deployment of a new application version.

Important distinction:

```text
Deploy/release a new application version -> תחזוקה
```

### שדרוג

Primary purpose is upgrading/updating an existing server/platform/system/component, including:

- server update;
- Patch;
- operating-system upgrade;
- database/platform upgrade;
- component/firmware version upgrade.

### גיבוי ושחזור

Primary purpose is:

- backup;
- restore;
- recovery from backup;
- snapshot specifically for backup/recovery.

A DR/Failover exercise remains `תחזוקה` unless the core task is restoring backed-up data.

### מיגרציה

Primary purpose is moving data/system/server/service/workload to another environment, including:

- Data Center to Data Center;
- region to region;
- cluster to cluster;
- environment to environment;
- system/platform to another system/platform.

Migration requires meaningful source-to-destination movement.

### גריטה

Use for decommission/removal, including:

- application deletion/removal;
- service retirement;
- VM/resource decommission;
- physical hardware/component scrapping;
- taking an old component out of service.

### חידוש תעודות

Use when certificate renewal/replacement/rotation is the primary purpose, including SSL/TLS/PKI expiration/replacement.

When certificate renewal is the central reason, this category wins even if deployment/restart steps are part of the procedure.

### טיפול בתקלה

Use when the primary purpose is remediation of an existing fault, incident, outage or malfunction.

The classifier must decide by the **central purpose** of the Change, not by one isolated keyword.

---

# 25. AI output contract

Use structured output, conceptually:

```json
{
  "change_type": "שדרוג"
}
```

The result must pass an exact seven-value allowlist before write.

Anything else is a classification failure.

The model must never invent an eighth/free-text category.

---

# 26. AI trigger and freshness

For a live tracked row, classification is scheduled when:

```text
new live row
OR
short_description changed
OR
description changed
```

If neither semantic text field changed on an existing row:

```text
do not call AI
```

Use/reuse a deterministic hash built from the current classifier input:

```text
short_description + description
```

Reuse the existing Phase 7 classification metadata architecture rather than creating duplicate metadata if the repository already stores:

- source/input hash;
- classifier/model fingerprint;
- classified timestamp;
- status/failure information.

---

# 27. Classifier fingerprint

The fingerprint must change when classification authority changes, including at least:

```text
model id/version
prompt version
taxonomy version
structured-output schema version
```

When the fingerprint changes, schedule controlled reclassification for rows already participating in live/current classification state.

Untouched bootstrap-only rows whose `db_change_type` is still NULL should not be activated merely because a model version changed.

---

# 28. AI is post-commit and cannot block sync

Required sequence:

```text
source + deterministic derived transaction
    ->
COMMIT
    ->
AI classification work
```

Never hold a database transaction across model/network inference.

If classification fails for an existing classified row:

```text
keep previous db_change_type
end only this classification attempt
continue ServiceNow synchronization
```

If classification fails for a new live row with no prior AI result:

```text
db_change_type remains תחזוקה
```

Record the failure through the existing classifier status/observability mechanism without exposing raw model content.

---

# 29. Stale AI result protection

The sync runs every 20 minutes, but stale-result protection happens **every time an AI result attempts to write**.

Example:

```text
description A -> AI job A
description B -> AI job B
job A returns after B is current
```

Before job A writes:

```text
job.text_hash == current.text_hash ?
```

If false:

```text
discard stale job A
```

It must not overwrite `db_change_type`.

Also validate the classifier fingerprint/eligibility before writing.

This race guard is mandatory even when jobs originate from different 20-minute sync runs.

---

# 30. No multi-agent classifier

Do not build:

- classifier -> reviewer -> judge chains;
- four-agent consensus;
- recursive agent calls;
- model-based arithmetic.

Use one approved model call for one bounded classification task.

The orchestrator owns retry/failure/freshness behavior.

---

# 31. Transaction and concurrency contract

Requirements:

1. Source facts and deterministic derived values for one Change must be atomically consistent.
2. Repeated overlap reads must not replay lifecycle transitions.
3. Transition detection must compare persisted OLD state with incoming NEW state in a safe transaction pattern consistent with existing sync locking/publication design.
4. AI inference occurs only after commit.
5. A late AI result must validate current text hash and classifier fingerprint before write.
6. If a newer sync modifies the same Change before AI returns, stale AI cannot overwrite the new state.
7. Preserve the existing shared source-publication barrier / transaction discipline from the current architecture.

---

# 32. `change_state_history`

The new `db_actual_*` calculations do **not** use `change_state_history` as their authority.

The new calculation authority is:

```text
persisted OLD change_request row
+
incoming NEW ServiceNow row
```

`change_state_history` may remain for audit/history/backward compatibility if another accepted component still uses it.

Do not drop it casually in this amendment.

---

# 33. Change analytics eligibility

All Change analytics preserve existing accepted time-range semantics unless this amendment explicitly changes a metric dependency.

Add two global rules.

## 33.1 Exclude Canceled

Every Change analytics query must exclude:

```text
state = 4
```

Canceled activities contribute to no Change chart/statistic.

## 33.2 Exclude rows whose required metric is NULL

A row participates only when the field required by that metric is non-NULL and valid.

Examples:

```text
Average unused %:
state != 4
AND db_actual_unused_percents IS NOT NULL
```

```text
Average exceeded %:
state != 4
AND db_actual_percents_exceeded IS NOT NULL
```

```text
Average delay:
state != 4
AND db_delay_duration IS NOT NULL
```

```text
Change type count:
state != 4
AND db_change_type IS NOT NULL
```

Never coerce unavailable metrics to zero just to complete a chart.

`NULL` means not available/valid for that Change.

## 33.3 Team identity

Team-based aggregation/filtering uses:

```text
assignment_group
```

Preserve the accepted team-resolution contract: aggregate raw ServiceNow group identity first, resolve display afterward, and do not multiply facts.

---

# 34. Search / RAG / AI Home preservation

Removing Change columns and renaming derived fields can affect Phase 10/11 behavior.

Inspect and update:

- Change search document builders;
- deterministic document hash inputs;
- typed source metadata;
- assistant SQL field mappings;
- retrieval filters;
- serializers;
- labels describing old Change fields;
- classifier metadata.

`implementation_plan` and `close_notes` are part of the Change search document
**text**, so removing them changes every Change document's deterministic hash.
That is accepted: perform the controlled re-index through the existing
search-index generation/reconciliation architecture rather than retaining either
field to avoid the embedding work. Audit `calendar_duration` on the same terms.

If removed/renamed fields alter the canonical Change document/hash, use the existing search-index generation/reconciliation architecture to rebuild affected Change documents safely.

Do not introduce a second ad-hoc RAG index.

---

# 35. Database migration strategy

Prefer a controlled Alembic migration rather than destructive table recreation.

Recommended migration sequence:

1. Repository-wide dependency inventory.
2. Update application/test contracts for new names.
3. Rename existing columns where a rename safely preserves the intended concept.
4. Add `u_duration` as the newly mirrored ServiceNow source column, and `db_duration` as `INTERVAL`.
5. Verify/update percentage numeric types for two-decimal behavior.
6. Verify/update `db_change_type` constraint/schema for the seven Hebrew values.
7. Drop the six removed Change columns (§4), including `calendar_duration`, only after dependencies are repaired.
8. Set all pre-cutover historical `db_*` fields to `NULL`.
9. Preserve source fields, identities, correlations and provenance.
10. Run/complete controlled one-year bootstrap.
11. Persist fixed bootstrap/cutover synchronization metadata.
12. Start 20-minute incremental lifecycle.

Do not drop/recreate `change_request` wholesale.

---

# 36. No historical derived backfill

There is **no** historical backfill for:

```text
db_duration
db_actual_start_date
db_actual_end_date
db_actual_duration
db_actual_unused_percents
db_actual_percents_exceeded
db_delay_duration
db_change_type
```

Bootstrap only ingests/upserts source facts.

Derived values begin to change when CloudVision observes post-cutover incremental events.

---

# 37. API/schema behavior

Public contracts must use canonical names only.

Use typed models:

- timezone-aware datetime for timestamps;
- project-standard duration serialization backed by PostgreSQL `INTERVAL`;
- decimal/numeric for percentages;
- constrained enum/literal for `db_change_type`.

Do not expose both old and new field names indefinitely.

No public `dict[str, Any]` escape hatch.

---

# 38. UI formatting

Storage and presentation are separate.

Example database interval:

```text
22 days 10:30:00
```

may be displayed as:

```text
22 ימים, 10 שעות ו-30 דקות
```

according to the established UI style.

Percentages display with exactly two decimal digits:

```text
17.25%
0.00%
123.47%
```

Do not store a percent as a duration.
Do not store an interval only as a display string.

---

# 39. Observability

Retain/add structured signals for:

- Change bootstrap start/end;
- bootstrap bounds;
- incremental run start/end;
- fixed query upper bound;
- records fetched;
- new records;
- updated records;
- identical overlap records;
- lifecycle transitions;
- duration parse failures;
- invalid negative actual duration;
- classifier scheduled/succeeded/failed;
- stale classifier result discarded;
- watermark advancement.

Never log secrets or unnecessarily dump full sensitive descriptions.

---

# 40. Required deterministic test matrix

## Bootstrap

- exactly one-year `sys_created_on` boundary;
- record just inside baseline included;
- record just outside excluded;
- bootstrap row has every `db_*` field NULL;
- bootstrap does not invoke AI;
- bootstrap rerun after live updates does not wipe derived values;
- baseline cutoff is fixed and does not slide.

## Incremental selection

- existing changed row selected by `sys_updated_on`;
- new post-cutover row inserted;
- old out-of-baseline unknown row updated later is not silently inserted;
- overlap refetch does not duplicate transitions;
- watermark does not advance over failed source publication;
- stable `(sys_updated_on, sys_id)` pagination.

## `u_duration`

- one-second duration;
- `1970-01-02 10:20:00` -> one day, ten hours, twenty minutes;
- multi-day duration;
- malformed input guarded;
- non-positive value never causes divide-by-zero;
- changing `u_duration` recomputes `db_duration`;
- percentage metrics recalc;
- updated incoming `end_date` is used for delay.

## Implement

- other -> `-1` sets actual start from `sys_updated_on`;
- identical `-1` refetch does not reset start;
- first live insert already in `-1` sets actual start;
- entering Implement clears prior end/outcomes;
- Closed -> Implement starts a new cycle.

## Closed

- other -> `3` sets actual end from `sys_updated_on`;
- missing actual start falls back to `start_date`;
- present actual start remains unless `start_date` changed in that same update;
- Closed computes actual duration, percentages and delay;
- identical Closed refetch does not move actual end to a later unrelated `sys_updated_on`.

## Leaving Closed

- `3 -> Scheduled` clears end/outcomes;
- `3 -> Implement` clears end/outcomes and sets fresh start;
- `3 -> Canceled` follows leaving-Closed clearing.

## Start-date override

- `start_date` change always overwrites `db_actual_start_date`;
- this is true even if prior value came from Implement;
- with actual end present, actual duration and percentages recalc;
- new start after actual end produces NULL actual duration and NULL percentages;
- delay uses updated ServiceNow `end_date`.

## Canceled

- Implement -> Canceled may retain stored evidence;
- every Change analytics query excludes state 4;
- canceled row never contributes even if metric fields are non-NULL.

## Calculation boundaries

- actual = planned -> both percentages `0.00`;
- actual < planned -> unused positive, exceeded `0.00`;
- actual > planned -> unused `0.00`, exceeded positive;
- missing required input -> NULL;
- actual end < actual start -> actual duration NULL;
- early/on-time completion -> zero delay interval;
- late completion -> positive delay interval;
- percentage precision two decimals.

---

# 41. Required AI classification test matrix

1. Bootstrap row remains `db_change_type = NULL`.
2. New live row initializes default `תחזוקה`.
3. New live row triggers classifier after source commit.
4. `short_description` change triggers reclassification.
5. `description` change triggers reclassification.
6. Unrelated field change does not call the model.
7. Exact seven-value allowlist validation.
8. Invalid model label rejected.
9. Existing value preserved on AI failure.
10. New-row default `תחזוקה` preserved on AI failure.
11. AI failure does not roll back ServiceNow source changes.
12. No DB transaction remains open during gateway call.
13. Stale text-hash result cannot overwrite current classification.
14. Fingerprint change schedules controlled reclassification for already-live/current classified rows.
15. Raw malformed model output is not exposed.
16. `assignment_group`/`business_service` are not classifier input.
17. `תחזוקה` handles deployment/new app release.
18. `שדרוג` handles patch/server/platform upgrade.
19. `מיגרציה` handles source-to-destination movement.
20. `גריטה` handles application removal and physical decommission.
21. `חידוש תעודות` handles certificate renewal.
22. `גיבוי ושחזור` handles backup/restore.
23. `טיפול בתקלה` handles remediation of an existing failure/incident/outage.

---

# 42. Semantic mutation matrix

Tests should fail if any implementation mutation causes:

- bootstrap to use `sys_updated_on` instead of `sys_created_on`;
- bootstrap to calculate a `db_*` value;
- bootstrap to call AI;
- `u_duration` to be stored only as a display string;
- percentage fields to become intervals;
- Implement detection to compare a label rather than `-1`;
- Closed detection to compare a label rather than `3`;
- Canceled rows to enter Change analytics;
- NULL metric to be coerced to zero;
- identical refetch to reset actual start/end;
- `start_date` change to fail to overwrite `db_actual_start_date`;
- CloudVision to write `end_date` back to ServiceNow;
- negative actual duration to be persisted;
- delay to become negative instead of zero;
- source DB transaction to remain open across AI;
- AI to run on assignment-group-only change;
- stale AI job to overwrite newer text;
- AI to return a new eighth category;
- a removed Change column to remain a hidden active RAG dependency;
- same-named Incident/Problem/Request columns to be dropped accidentally.

---

# 43. Cross-phase compatibility

This amendment intentionally changes previously accepted Change semantics, so update affected finalized contracts truthfully.

At minimum inspect:

- Phase 03 schema;
- Phase 04 historical import;
- Phase 05 incremental sync/cadence;
- Phase 06 actual timing;
- Phase 07 AI classification;
- Phase 10 search index;
- Phase 11 assistant/RAG;
- Phase 13 Change analytics.

Do not preserve stale tests merely because a phase was previously FINAL.

Instead:

1. identify what ChangeForge intentionally supersedes;
2. update affected docs/tests/contracts;
3. preserve unrelated guarantees;
4. run cross-phase regressions.

Particularly:

- Phase 5 sync safety remains;
- Phase 6 old timing authority is superseded for these new `db_*` fields;
- Phase 7 field name/taxonomy/failure semantics must be reconciled;
- Phase 10 index freshness remains correct;
- Phase 11 structured/semantic retrieval uses the renamed fields;
- Phase 13 Change analytics uses the renamed fields plus Canceled/NULL eligibility.

---

# 44. Recommended implementation order

1. Read repository and build dependency map.
2. Freeze ChangeForge contract in docs/tests.
3. Create/update Alembic migration.
4. Update SQLAlchemy models.
5. Update ServiceNow discovery and Change field request mapping.
6. Update historical bootstrap.
7. Change incremental Change cadence to 20 minutes.
8. Implement OLD-vs-NEW diff engine.
9. Implement lifecycle state machine.
10. Implement `u_duration -> db_duration`.
11. Implement shared calculation engine.
12. Rewire/remove old Phase 6 timing authority.
13. Rename/update Phase 7 classifier field/taxonomy.
14. Implement post-commit classifier + stale-hash/fingerprint guard.
15. Update search/RAG/assistant mappings.
16. Update Change analytics/frontend field names and eligibility.
17. Update fixtures/tests/benchmarks/docs.
18. Verify migration on dedicated test DB.
19. Verify controlled one-year bootstrap.
20. Run sequential PostgreSQL suites.
21. Run full backend/frontend quality gates.
22. Independent read-only review.
23. Only after findings are resolved, commit/push according to the project's normal workflow.

---

# 45. Stop conditions

Stop and report rather than guessing if:

- actual `u_duration` type/encoding materially differs;
- actual state values differ from `-1`, `3`, `4`;
- dropping one of the six Change columns breaks an unrelated product contract with no safe amendment;
- current migrations make direct rename unsafe without a staged strategy;
- existing classification metadata cannot support stale/fingerprint semantics without schema work;
- bootstrap cannot persist a safe fixed boundary;
- working tree contains unrelated uncommitted phase work;
- a migration would touch same-named Incident/Problem/Request columns;
- dedicated test DB is unavailable for destructive integration verification.

---

# 46. Acceptance criteria

ChangeForge is complete only when all are true:

- one-year baseline selected by `sys_created_on`;
- baseline source rows exist;
- every baseline `db_*` starts NULL;
- post-cutover Changes update every 20 minutes using `sys_updated_on` incremental sync;
- OLD-vs-NEW comparison drives side effects;
- Implement is exactly `-1`;
- Closed is exactly `3`;
- Canceled is exactly `4`;
- `start_date` changes always overwrite `db_actual_start_date`;
- ServiceNow remains authority for auto-updated `end_date`;
- `db_duration`, `db_actual_duration`, `db_delay_duration` are PostgreSQL intervals;
- percentage fields keep their wide numeric magnitude and round to two decimals at the canonical output boundary;
- Change lifecycle constants are integers matching the Integer state column;
- negative actual duration becomes NULL;
- canceled rows are excluded from every Change graph;
- rows with a NULL required metric are excluded from that metric;
- `db_change_type` uses only seven exact Hebrew values;
- new/live default is `תחזוקה`;
- classifier input is only `short_description + description`;
- AI runs after commit and never blocks source sync;
- AI failure preserves previous/default value;
- stale AI result cannot overwrite newer text;
- the six removed columns, `calendar_duration` included, are gone from `change_request` only;
- `u_duration` is mirrored from its own verified ServiceNow source field and is never a rename of `calendar_duration`;
- same-named fields in other ServiceNow tables remain untouched;
- old field names are gone from live public contracts;
- RAG/search/assistant/analytics dependencies are reconciled;
- no hidden historical derived backfill exists;
- relevant DB-backed/regression tests execute with zero environment-caused skips;
- repository finishes clean and independently reviewed.

---

---

# 48. Planning-review corrections — CV-CF-PLAN-001..008

Binding resolutions from the independent planning review. Where these conflict
with earlier wording in this document, **these win**, and the earlier wording is
corrected in place.

`CV-CF-PLAN-001` is resolved in §9 (global 20-minute cadence for all four
datasets).

---

## 48.1 CV-CF-PLAN-002 — existing out-of-baseline Change rows

**The problem.** §8 defines the population as Changes with
`sys_created_on >= cutover_at - 1 year`, but the local database was filled under
the *old* `sys_updated_on` historical rule. Rows already present may sit outside
the new baseline. Defining the population without cleaning it leaves ChangeForge
computing over a population it does not define.

**Decision. At cutover, remove out-of-baseline `change_request` rows locally.**

```text
persist first:   cutover_at
                 baseline_cutoff_at = cutover_at - 1 year

KEEP            sys_created_on >= baseline_cutoff_at
REMOVE LOCALLY  sys_created_on <  baseline_cutoff_at
```

This is a **CloudVision-local population cleanup, never a ServiceNow DELETE.**
ServiceNow stays GET-only.

### Dependent artifacts — by the real FK graph, not a blanket DELETE

A bare `DELETE FROM change_request` is prohibited. Implementation must first map
the actual foreign keys and then remove only what refers to the removed Changes.
Inspect at least:

- `change_classifications` (Phase 07 classification metadata);
- `change_type_values` — a **lookup**, not per-row data: retire rows per §48.2,
  never delete because a Change disappeared;
- `change_state_history`;
- Phase 10 search documents, chunks and generation membership;
- ServiceNow provenance / `source_records` / import metadata;
- `message_record_links` and any correlation row targeting the removed Change;
- assistant/search derived artifacts.

**Canonical WhatsApp messages are never deleted** because a correlated Change
left the population. Remove the *link* or the Change-side artifact, per the real
schema — never the message.

`incident`, `problem` and `sc_req_item` are untouched.

### Post-cutover insert eligibility

After cleanup, an unknown ServiceNow Change may be inserted **only** if
`sys_created_on >= baseline_cutoff_at`. A Change created more than a year before
cutover must not re-enter merely because it received a new `sys_updated_on`.
Changes created after cutover satisfy the cutoff naturally.

**The cutoff is fixed.** It is persisted once and does not slide forward daily.

### Retained baseline rows

All retained rows keep `ALL db_* = NULL`, exactly as §8.1 already requires.

### Bootstrap is one-time state

Persist `cutover_at`, `baseline_cutoff_at`, `bootstrap_completed_at`.

The first successful cutover performs, in order:

```text
1. local out-of-baseline cleanup
2. one-year source synchronization
3. reset retained baseline db_* to NULL
4. legacy classifier retirement/demotion  (§48.2)
5. bootstrap completion marker
```

**A later repair rerun must not repeat step 3.** Once `bootstrap_completed_at`
exists, a repair run may repair or upsert *source facts* inside the fixed
eligible population, and must preserve live `db_*` state produced after cutover.
Wiping post-cutover derived values on a rerun is a defect, not a reset.

---

## 48.2 CV-CF-PLAN-003 — classifier eligibility and legacy Phase 07 state

**The problem.** Setting `db_change_type = NULL` does not retire the legacy
Phase 07 rows. `change_classifications` carries `is_current` and `status`, so an
old accepted English classification would remain *current* and could reactivate
a baseline row.

### Verified existing metadata

`change_classifications` already persists what this needs:

```text
change_sys_id · classification_type · classification_value
input_fingerprint      (source-text hash)
classifier_version · prompt_version · model_name · model_version
status                 (CLASSIFICATION_STATUSES, 'accepted' + failure kinds)
is_current             (only one current row per change/type)
failure_reason · classified_at · extra (JSON)
```

**No new column on `change_request` is required.** The representation below uses
this table.

### Cutover reset

For every retained baseline Change:

```text
db_change_type = NULL
every legacy classification row  ->  is_current = false
```

Demotion is explicit, so no legacy row can be current under ChangeForge.

### Legacy English taxonomy

```text
Maintenance · Upgrade · Backup and Restore · Migration
Decommissioning · Certificate Renewal · Incident Remediation
```

**Do not translate these into the Hebrew values.** The baseline `db_*` state is
deliberately NULL, so a translated value would assert a ChangeForge
classification that never happened. Retire the current state; migrate or retire
`change_type_values` lookup rows as the FK structure requires; ensure no legacy
English value is current or eligible after cutover. Historical rows may remain
only while clearly non-current and structurally valid.

### The three eligibility states — persisted, deterministic after restart

| | State | `db_change_type` | Classification metadata | Fingerprint sweep |
|---|---|---|---|---|
| **A** | bootstrap-only, never activated | `NULL` | **no current row** for this change | **excluded** |
| **B** | live/new post-cutover row | `תחזוקה` default | a current row exists from insert, even before or despite AI failure | included |
| **C** | baseline row that later received a qualifying text event | `תחזוקה` unless a newer valid value exists | current row created at activation | included |

**Eligibility is exactly "a current `change_classifications` row exists for this
change under the ChangeForge taxonomy."** State A is the absence of one — which
is why demotion in the cutover reset is what makes A durable.

Eligibility begins **only** when:

- a Change is newly created/inserted as a live post-cutover record; **or**
- a retained bootstrap Change receives a post-cutover change to
  `short_description` or `description`.

It must **not** begin because the classifier fingerprint changed, the
application restarted, or a non-text field changed.

If implementation finds this table cannot distinguish *bootstrap-ineligible*
from *live default/failed* — for instance because a default row cannot be
written without a model result — then the migration **extends this metadata
minimally**, preferring a `status` value such as `pending_default` (added to
`CLASSIFICATION_STATUSES`) plus `is_current = true` over any new
`change_request` column. That is the proposed representation; it is not left to
implementation to invent.

### New live record

`db_change_type = תחזוקה`, and the metadata marks the row currently eligible
**before** inference and **regardless** of whether inference later fails.

### Baseline row receiving a text change

On `short_description` or `description` change, the row becomes eligible and
takes `db_change_type = תחזוקה` before/while AI is attempted, unless a newer
valid live value already exists.

### Fingerprint sweep

A fingerprint change selects **only** rows with persisted ChangeForge
eligibility (a current row). Untouched bootstrap-only rows are never selected.

---

## 48.3 CV-CF-PLAN-004 — atomic AI result acceptance

**The problem.** A hash check followed by a separate `UPDATE` leaves a race
window: the text can change between the check and the write, and a stale result
lands on top of newer text.

**Decision: acceptance happens inside one short transaction with row locking.**

```text
SOURCE TRANSACTION
  1. commit ServiceNow source + deterministic db_* values
  2. persist/update classification eligibility + text hash if a text trigger fired
  3. COMMIT

INFERENCE                     (outside any DB transaction)

ACCEPTANCE TRANSACTION        (short, and the only place db_change_type moves)
  BEGIN
    SELECT ... FOR UPDATE on the change / current classification state
      - or an equivalent atomic conditional compare-and-write -
    verify, in this same transaction:
      1. the Change still exists and is ChangeForge-eligible
      2. current hash(short_description + description) == job.expected_text_hash
      3. current expected classifier fingerprint == job.expected_fingerprint
      4. classification metadata still represents this job/current generation
      5. the result is one of the exact seven allowed values
    all match ->  demote the prior current row, promote the new one,
                  update db_change_type
    any fail  ->  ROLL BACK, no business update; record as stale/superseded
  COMMIT
```

**The check and the write must not be separated by a race window.** No stale
model result may update `db_change_type`.

**AI failure performs no unconditional write.** An existing eligible row keeps
its value; a new/default row keeps `תחזוקה`. ServiceNow synchronization remains
successful either way, because inference is already outside the source
transaction.

---

## 48.4 CV-CF-PLAN-005 — shared SQLAlchemy base model split

**The problem.** `active` and `assigned_to` live on the shared `ServiceNowMirror`
base, inherited by all four mirrors:

```text
class ChangeRequest(ServiceNowMirror, Base)
class Incident(ServiceNowMirror, Base)
class Problem(ServiceNowMirror, Base)
class RequestItem(ServiceNowMirror, Base)
```

ChangeForge removes both from **Change only**. Removing them from the shared
base would silently strip three other mirrors.

**Decision: split the base by composition before dropping the columns.**

```text
ServiceNowMirrorCore                     fields all four keep:
                                         sys_id, sys_created_on, sys_updated_on,
                                         number, state, short_description,
                                         description, assignment_group

ServiceNowOperationalAssignmentMixin     active, assigned_to

ChangeRequest  = ServiceNowMirrorCore                                    (no mixin)
Incident       = ServiceNowMirrorCore + ServiceNowOperationalAssignmentMixin
Problem        = ServiceNowMirrorCore + ServiceNowOperationalAssignmentMixin
RequestItem    = ServiceNowMirrorCore + ServiceNowOperationalAssignmentMixin
```

Class names may follow repository convention; the **composition** is binding.
`assignment_group` stays in the core — Change keeps it, and it is the team
identity every dashboard groups on. Do not duplicate unrelated common columns.

**Migration:** `DROP` `active` and `assigned_to` from `change_request` **only**.
No `DROP` on the other three mirror tables.

**Required tests:** schema/migration tests proving the three unaffected tables
retain both columns, and ORM mapper tests proving `ChangeRequest` lacks them
while the other three retain them.

---

## 48.5 CV-CF-PLAN-006 — Phase 13 planned-duration authority

**The problem.** Phase 13's `_planned_duration_seconds()` computes
`end_date - start_date`. ChangeForge makes `db_duration` the planned-duration
authority, so that helper is superseded.

**Decision: every planned-duration statistic reads `db_duration`.**

```text
planned duration  =  db_duration          (never end_date - start_date)

eligibility:  state != 4
              AND db_duration IS NOT NULL
              AND db_duration > INTERVAL '0'
```

`end_date` remains authoritative for **delay only**.

### Planned-versus-actual panel

Preserve its accepted range and time-axis contract. Do not move the axis because
the authority changed.

```text
qualifying population      existing accepted Phase 13 range/state eligibility,
                           plus state != 4
planned contributing       qualifying row with positive db_duration
actual contributing        qualifying row with valid db_actual_duration
paired comparison          a row contributes only when BOTH are valid
```

Never convert NULL to zero. Document the final qualifying/contributing fields
against the **actual** repository endpoint and schema rather than inventing a
second API.

### Every Change endpoint

`state != 4` belongs in each endpoint's own authoritative SQL population.
Metric-specific NULL eligibility applies **only** to the field that metric
needs:

```text
unused            db_actual_unused_percents IS NOT NULL
exceeded          db_actual_percents_exceeded IS NOT NULL
delay             db_delay_duration IS NOT NULL
type              db_change_type IS NOT NULL
planned duration  db_duration > INTERVAL '0'
```

Do **not** require unrelated `db_*` values for source-based volume or trend
panels — a volume count must not vanish because a row has no classification.

### Time axes

Preserve the accepted axes; rename only. An endpoint already keyed on
completed-activity timing moves `date_end_actual_db -> db_actual_end_date`.
`start_date`-axis metrics stay `start_date`-axis metrics. Do not redesign Phase
13 time semantics.

### Frontend requirements

Planned duration reads `db_duration`; Canceled excluded; NULL metrics not
counted; qualifying/contributing counts truthful; percentages rendered at two
decimals from the canonical value; durations rendered as durations.

---

## 48.6 CV-CF-PLAN-007 — Phase 11 assistant mapping matrix

"Audit Phase 11" is replaced by an explicit matrix.

### Change dimension mappings

| Assistant dimension | Before | After |
|---|---|---|
| actual start | `date_start_actual_db` | `db_actual_start_date` |
| actual end | `date_end_actual_db` | `db_actual_end_date` |
| actual duration | `duration_actual_db` | `db_actual_duration` |
| unused % | `unused_percent_actual_db` | `db_actual_unused_percents` |
| exceeded % | `exceeded_percent_actual_db` | `db_actual_percents_exceeded` |
| delay | `duration_delay_db` | `db_delay_duration` |
| change type | `change_type_db` | `db_change_type` |
| planned duration | `end_date - start_date` | **`db_duration`** |

### Change customer/company — UNSUPPORTED

`company` is dropped from `change_request`, so for Change:

```text
customer/company grouping   UNSUPPORTED
customer/company filter     UNSUPPORTED
```

The assistant must not query a dropped column, silently ignore the constraint,
fall back to global semantic search without it, or borrow `company` from another
table.

The existing mechanism already does the right thing: `_column()` in
`structured_queries.py` raises `UnsupportedQueryError` when a model lacks a
column. Route that to the **existing** truthful unsupported/clarification
behaviour — Phase 11's established philosophy of clarifying rather than guessing.

### Table-by-table matrix

| Dimension | `change_request` | `incident` | `problem` | `sc_req_item` |
|---|---|---|---|---|
| state | supported (`state`) | supported | supported | supported |
| team | supported (`assignment_group`) | supported | supported | supported |
| service | supported (`business_service`) | supported | supported | **unsupported** (not mirrored) |
| **customer/company** | **UNSUPPORTED** (dropped) | supported (`company`) | **UNSUPPORTED** (never mirrored) | supported (`company`) |
| priority | n/a | supported | n/a | supported |
| change type | supported (`db_change_type`) | n/a | n/a | n/a |

**Two datasets do not support customer/company, for two different reasons.**

```text
change_request   UNSUPPORTED   company is dropped by this amendment
problem          UNSUPPORTED   company was never mirrored at all
incident         supported     preserve the existing accepted behaviour
sc_req_item      supported     preserve the existing accepted behaviour
```

`problem` is a **correction to an earlier draft of this contract**, which
claimed Problem supported the dimension. It never did: neither
`app/models/servicenow.py`'s `Problem` nor the verified Phase 02 discovery for
`problems` contains `company`. The Problem mirror carries `business_service`
but no customer identity.

So the rule is per dataset, not "everything except Change":

- **Do not add `company` to Problem.** It is not in the source contract.
- **Do not synthesize customer identity** from another field.
- **Do not borrow `company`** from Incident, Request, Change,
  `assignment_group`, `business_service` or semantic retrieval.
- **Do not silently ignore** a requested customer dimension on either
  unsupported dataset.

For **Change and Problem**, a structured customer/company request routes to the
existing truthful unsupported/clarification behaviour - the same
`UnsupportedQueryError` path in `_column()`. Neither may generate SQL against a
column its table does not have.

**Incident and Request Item keep working exactly as the accepted Phase 11
contract already specifies.** The assistant must distinguish table
capabilities rather than degrading a dimension globally because two datasets
lack it.

### Update requirements

Structured query field enum/mapping · Change average-field mappings · Change
actual-start vocabulary · planned-duration mapping · customer/company planner
validation · clarification reason and renderer wording · SQL constraint builder ·
tests.

### Semantic retrieval

If `SearchFilters` customer constraints can target several datasets, a
Change-specific unsupported customer constraint must not remove valid behaviour
from Incident, Problem or Request. **No global post-filter fallback.**

---

## 48.7 Migration and cutover order

The review marked migration CONDITIONAL. The conceptual order is below.

**None of it may begin outside the controlled maintenance cutover of §51.**
Step 1 here is the *content* of §51 stage A: the scheduler paused, manual sync
fenced, the global `SERVICENOW_SYNC_LOCK_KEY` held, the active cycle drained,
legacy classifier work fenced, and the state persisted `IN_PROGRESS`. A step
from this list executed while a normal writer is active is a defect regardless
of its position in the order.

```text
 1. establish and persist ChangeForge cutover metadata
 2. verify the fixed baseline cutoff
 3. refactor the ORM/shared-model contract  (§48.4)
 4. add u_duration source column and mapping
 5. add db_duration
 6. rename the seven derived columns
 7. preserve the wide percentage magnitude
 8. prepare Hebrew taxonomy / classification metadata state
 9. clean and demote legacy current classifications   (§48.2)
10. NULL all db_* for the retained bootstrap population
11. remove out-of-baseline local Change rows and their exact dependents (§48.1)
12. drop the six removed Change columns:
        active · close_notes · assigned_to
        implementation_plan · company · calendar_duration
13. preserve same-named non-Change columns
14. reconcile the controlled Change search generation
15. mark bootstrap completed only after a successful cutover
```

**A staged Alembic series is explicitly allowed.** If the real FK/constraint
graph requires several revisions — and steps 3, 11 and 12 make that likely — use
them. Do not force one revision for convenience.

Document transaction boundaries for DDL versus data cleanup according to the
current Alembic architecture; PostgreSQL transactional DDL does not make a large
delete free, and step 11 should be batched rather than held open across the
whole migration.

---

## 48.8 Search/RAG reconciliation — retained

Removing `implementation_plan` and `close_notes` changes Change document
semantics. Implementation must:

- bump/identify the Change document semantic version per the current builder;
- rebuild and re-embed the affected Change corpus;
- build into a **non-active** generation;
- preserve atomic generation cutover;
- never expose half-old/half-new Change search state.

Out-of-baseline removed Changes must not survive into the newly activated
generation, and legacy removed fields must not remain in document text or
metadata.

---

## 48.9 Percentage output — where rounding happens

Storage keeps the current safe magnitude (§6.1); it is never narrowed.

**Quantization happens once, in canonical backend/API serialization**, which
rounds to exactly two decimal places. The frontend displays that value and does
not round again. Naming the layer is the point: two independent rounding sites
are how an API and a UI end up disagreeing about the same number.

---

# 49. Test additions required by the planning review

These are additional to §40 and §41, not a replacement.

## 49.1 Population and bootstrap

- a legacy local Change with `sys_created_on` before the fixed cutoff is removed;
- its dependent classification, search, history and link artifacts are handled
  by the real FK graph;
- **a canonical WhatsApp message survives** when only its Change correlation is
  removed;
- an in-window row is retained;
- every retained baseline row has all `db_*` NULL;
- the fixed cutoff is persisted;
- `bootstrap_completed_at` is persisted;
- **a bootstrap repair rerun after live derivation does not wipe `db_*`**;
- an out-of-baseline Change updated after cutover cannot re-enter.

## 49.2 Pagination

- identical `sys_updated_on` across a page boundary;
- the `sys_id` tie-break prevents both skips and duplicates.

## 49.3 Multi-field lifecycle, one update

- Implement + `start_date`;
- Implement + `u_duration`;
- Implement + `start_date` + `u_duration`;
- Closed + `start_date`;
- Closed + `u_duration`;
- Closed + `start_date` + `u_duration`;
- Closed -> Implement;
- Closed -> Canceled.

Each asserts §22 precedence, especially that the `start_date` override wins over
the Implement timestamp.

## 49.4 Classifier

- legacy classification currentness is demoted at cutover;
- no legacy English taxonomy value can remain current;
- a bootstrap-only row is **excluded** from the fingerprint sweep;
- a live default row is **included**;
- a baseline row becomes eligible on a text change;
- AI failure preserves the eligible default or previous value;
- the `SELECT ... FOR UPDATE` / conditional compare-and-write race is exercised;
- text changes **between** validation and result acceptance -> result rejected;
- fingerprint changes between inference and write -> result rejected;
- eligibility revoked/superseded before the write -> result rejected.

## 49.5 Model split

- Change has no `active`;
- Change has no `assigned_to`;
- Incident retains both;
- Problem retains both;
- Request retains both;
- the migration drops the columns from `change_request` only.

## 49.6 Phase 11

Field mappings:

- Change actual-start maps to `db_actual_start_date`;
- Change planned duration maps to `db_duration`.

Customer/company capability, per dataset:

1. Change customer **grouping** -> unsupported/clarification;
2. Change customer **filtering** -> unsupported/clarification;
3. Problem customer **grouping** -> unsupported/clarification;
4. Problem customer **filtering** -> unsupported/clarification;
5. Incident customer grouping and filtering remain **supported**;
6. Request Item customer grouping and filtering remain **supported**;
7. no generated Change SQL references `change_request.company`;
8. no generated Problem SQL references `problem.company`;
9. a multi-dataset query does **not** globally remove customer support merely
   because Change and Problem do not support it;
10. no semantic or post-filter fallback silently drops the requested
    constraint.

## 49.7 Phase 13

For **every** Change analytics endpoint: `state = 4` is excluded. Plus:

- planned duration uses `db_duration`, never `end_date - start_date`;
- positive `db_duration` eligibility;
- NULL contributing semantics;
- a very large exceeded percentage is accepted, not rejected by the type;
- canonical two-decimal output;
- the accepted existing time axes are preserved.

## 49.8 Migration

- upgrade from `0012_ai_conversations`;
- downgrade where repository policy supports it;
- discovery drift recognizes `u_duration`;
- no legacy live old field names remain;
- same-named other-table fields are preserved.

## 49.9 Cadence

- one cycle still processes all four datasets in `SYNC_ORDER`;
- each table keeps its own watermark;
- a failure in one dataset does not advance another's watermark;
- the interval comes from the single setting.

---


## 49.10 Controlled cutover (CV-CF-PLAN-008)

1. cutover cannot begin while another sync owns the advisory lock;
2. scheduled sync cannot enter while cutover holds maintenance coordination;
3. manual sync cannot enter while cutover is `IN_PROGRESS`;
4. a late legacy classifier result cannot write after `IN_PROGRESS` begins;
5. a pre-cutover English classifier result cannot become current;
6. a classifier job with an obsolete fingerprint is rejected;
7. an interrupted cutover remains `IN_PROGRESS` after restart;
8. the scheduler does not resume from `IN_PROGRESS` automatically;
9. a resumed cutover preserves the fixed `cutover_at` / `baseline_cutoff_at`;
10. a resumed cutover does not repeat an already-completed one-time `db_*` reset;
11. an interrupted non-active RAG build never becomes active;
12. `bootstrap_completed_at` is written only at successful end;
13. `COMPLETED` is written only after all cutover invariants pass;
14. scheduler and manual sync may resume only after `COMPLETED`;
15. the first post-cutover 20-minute cycle uses the normal existing sync path;
16. **no single long transaction spans AI/RAG/network work.**

# 50. Cross-phase amendment matrix

What each formal amendment will say **after** planning acceptance.
`PROJECT_SPEC.md` and `PHASES.md` are **not** edited until then.

| Phase | Amendment content |
|---|---|
| **03** | Final Change schema: the 13 retained source fields, six removals, seven derived renames plus `db_duration`, and the shared-model split (§48.4). |
| **04** | Change historical authority becomes the fixed one-year `sys_created_on` cutover; out-of-baseline local cleanup; initial `db_*` NULL. |
| **05** | **Global** ServiceNow cadence becomes 20 minutes for all four datasets; the OLD-vs-NEW derived Change hook is added; shared watermark and publication guarantees are preserved unchanged. |
| **06** | `change_state_history` is no longer the derived-timing authority; the ChangeForge state machine supersedes actual-timing calculation. |
| **07** | Hebrew taxonomy; default and eligibility semantics; bootstrap ineligibility; current-classification reset; post-commit **atomic** result acceptance; hash and fingerprint eligibility. |
| **10** | Change document field removals/renames; semantic version bump and rebuild; controlled generation activation. |
| **11** | Exact table-by-table mappings (§48.6). Customer/company: **Change unsupported** (dropped), **Problem unsupported** (never mirrored), **Incident preserved**, **Request Item preserved**. New actual and planned field mappings, planned duration from `db_duration`. |
| **13** | Canonical field renames; Canceled exclusion; NULL eligibility; `db_duration` planned authority; preserved range axes. |


---

# 51. CV-CF-PLAN-008 — controlled maintenance cutover

**The problem.** §48.7 gives a migration *order* but no concurrency exclusion.
The cutover is destructive - it deletes out-of-baseline Changes, resets `db_*`,
demotes classifications and drops columns - and nothing currently stops a
scheduled sync, a manual sync or a legacy classifier from writing into the middle
of it.

**The lock alone does not close this.** The repository's global sync lock is
`SERVICENOW_SYNC_LOCK_NAME = "cloudvision:servicenow:incremental_sync"`, taken
via `servicenow_sync_lock(engine, key)` in `app/services/sync/locking.py`. But
`app/jobs/classify_changes.py` acquires that helper with a **different key**,
`CLASSIFICATION_LOCK_KEY`. Holding the sync lock therefore does **not** fence the
classifier. Fencing must be explicit.

**Decision: ChangeForge cutover is a controlled maintenance operation.** It must
not run concurrently with scheduled synchronization, manual synchronization,
legacy Phase 07 classification acceptance, or any old classifier job able to
write current classification state.

## 51.1 Maintenance state

Persist a ChangeForge cutover state using the existing sync/control metadata -
`sync_state` or the equivalent control row - rather than a new subsystem:

```text
NOT_STARTED -> IN_PROGRESS -> COMPLETED
```

**Invariant: while the state is `IN_PROGRESS`, normal ServiceNow synchronization
and Change classification writes are not allowed.**

## 51.2 Cutover entry

Before any destructive operation:

```text
1. pause/disable the scheduler entry point
2. prevent manual sync entry points from starting a new cycle
3. acquire the EXISTING GLOBAL lock, SERVICENOW_SYNC_LOCK_KEY - the same
   coordination authority normal sync uses, not a private lock
4. verify no ServiceNow cycle is still running
5. fence and drain legacy classifier work
6. persist cutover state = IN_PROGRESS
7. persist and freeze cutover_at and baseline_cutoff_at
```

Only then may population cleanup or reset begin.

### Lock contention

`servicenow_sync_lock` uses `pg_try_advisory_lock`, so contention returns
`False` rather than waiting. If the lock cannot be acquired:

**STOP the cutover.** Report the contention and retry later. Do not proceed
while another sync owns the coordination authority, and **never forcibly break a
running cycle.**

## 51.3 Transaction boundaries - not one giant transaction

**Do not hold a single PostgreSQL transaction across the whole cutover.**

The distinction is deliberate:

```text
coordination scope   the advisory lock and maintenance state are held at the
                     SESSION / coordination level for the whole cutover

work scope           each stage runs in its own short, explicit transaction
```

This yields no competing sync, no legacy classification writer, and restart-safe
staged work - **without** one enormous transaction spanning migration, source
synchronization, AI inference and RAG embedding. A transaction held across
network and model calls would block autovacuum, hold locks for the duration of
an embedding run, and lose everything on a single failure.

The advisory lock is session-scoped and released when the session ends, so a
crashed cutover releases it automatically. The **maintenance state does not
clear itself**, which is what §51.5 relies on.

## 51.4 Legacy classifier fencing

Work created **before** cutover must not be able to write **after** it starts.
Draining is best-effort and is not sufficient on its own.

After the state becomes `IN_PROGRESS`:

- legacy Phase 07 current classifications are demoted (§48.2);
- legacy classifier results must **fail result acceptance**;
- a late pre-cutover job cannot recreate a current English classification;
- a late job cannot overwrite `db_change_type`.

**The fence is the acceptance transaction (§48.3), not the wait.** That
transaction already re-verifies eligibility, text hash, fingerprint and metadata
generation under `SELECT ... FOR UPDATE`; it must additionally reject any result
whose classifier fingerprint or generation is obsolete, whose ChangeForge
eligibility is absent, whose expected source hash differs, or whose expected
metadata state is no longer current. A pre-cutover job fails every one of those
after demotion, so it is rejected deterministically rather than by timing.

## 51.5 Controlled cutover sequence

```text
A. ENTER MAINTENANCE
   1  pause scheduler
   2  disable/fence manual sync entry
   3  acquire global SERVICENOW_SYNC_LOCK_KEY
   4  verify/drain the active source cycle
   5  fence/drain legacy classifier jobs
   6  persist cutover state IN_PROGRESS
   7  persist fixed cutover_at / baseline_cutoff_at

B. SCHEMA / MODEL PREPARATION
   8  staged Alembic/model work
   9  establish u_duration and db_duration
  10  seven canonical derived-field renames
  11  preserve wide percentage storage
  12  prepare Hebrew taxonomy and ChangeForge classification metadata

C. CHANGE POPULATION CUTOVER
  13  synchronize/establish the authoritative one-year Change population
  14  remove local out-of-baseline Change rows and their exact dependents
  15  retain canonical WhatsApp messages
  16  reset retained bootstrap db_* to NULL - exactly once
  17  demote/retire legacy current classifications
  18  establish bootstrap classification ineligibility

D. REMOVE OBSOLETE CHANGE FIELDS
  19  drop Change-only: active, close_notes, assigned_to,
      implementation_plan, company, calendar_duration
  20  prove Incident/Problem/Request schema preservation (§48.4)

E. RAG RECONCILIATION
  21  build the new Change corpus into a NON-ACTIVE generation
  22  ensure out-of-baseline Changes are absent
  23  ensure removed fields are absent
  24  re-embed affected Change documents
  25  atomically activate the new generation

F. COMPLETE
  26  verify database/schema/classification/search invariants
  27  persist bootstrap_completed_at
  28  set cutover state = COMPLETED

ONLY AFTER COMPLETED
  29  allow ChangeForge-compatible classifier work
  30  re-enable manual sync
  31  restart the scheduler
  32  release maintenance/advisory coordination per the repository lock lifecycle
```

**Stage C ordering may be adjusted where the real FK/constraint graph requires
it**, but the contract requires implementation to identify and document the
actual dependency-safe order rather than improvising at migration time.

Implementation may refine the ordering around lock release and scheduler restart
to avoid deadlocking the first scheduled cycle - **but no normal writer may
become active before `COMPLETED`.**

## 51.6 Failure and restart

If the process stops while the state is `IN_PROGRESS`, normal scheduler, manual
sync and classifier processing **must not resume as though ChangeForge were
complete.** The advisory lock dies with the session; the maintenance state does
not, and it is the state that governs.

A resumed cutover must:

- inspect persisted stage/state;
- inspect actual schema and data invariants;
- continue or retry **idempotently** from the last safe stage;
- **never rerun the baseline `db_*` reset** once that one-time stage has durably
  completed;
- **never move** the fixed `baseline_cutoff_at`;
- never activate a RAG generation before it is complete;
- never mark `COMPLETED` until every required invariant passes.

**`bootstrap_completed_at` alone is not a sufficient progress marker.** It is
written at the very end, so it cannot distinguish "stopped during population
cleanup" from "stopped during re-embedding" - and those need different resume
behaviour. If the existing control tables cannot represent restart-safe stage
progress, the contract **requires explicit persisted stage/progress metadata**.

## 51.7 Classifier during maintenance

While `IN_PROGRESS`: inference and acceptance must not mutate ChangeForge
business state. Queued jobs remain fenced/deferred or become stale.

After `COMPLETED`: only jobs created against the current ChangeForge eligibility,
text hash, classifier fingerprint and metadata generation may be accepted.

# 47. Final architecture summary

```text
                            SERVICE NOW
                                |
                                | GET-only
                                | every 20 minutes after bootstrap
                                v
                   +----------------------------+
                   | Incremental Sync           |
                   | sys_updated_on watermark   |
                   | overlap + deterministic    |
                   | pagination                 |
                   +-------------+--------------+
                                 |
                                 v
                   +----------------------------+
                   | OLD <-> NEW Diff Engine    |
                   +-------------+--------------+
                                 |
            +--------------------+--------------------+
            |                                         |
            v                                         v
+---------------------------+              +---------------------------+
| Lifecycle Engine          |              | Text-change detector      |
| -1 Implement              |              | short_description         |
|  3 Closed                 |              | description               |
|  4 Canceled               |              +-------------+-------------+
| start_date override       |                            |
+-------------+-------------+                            |
              |                                          |
              v                                          |
+---------------------------+                            |
| Calculation Engine        |                            |
| u_duration -> INTERVAL    |                            |
| actual duration           |                            |
| unused % / exceeded %     |                            |
| delay                     |                            |
+-------------+-------------+                            |
              |                                          |
              +------------------+-----------------------+
                                 |
                                 v
                        SOURCE/DERIVED COMMIT
                                 |
                                 v
                    +--------------------------+
                    | Post-commit AI worker    |
                    | one approved model       |
                    | 7-value allowlist        |
                    | hash/fingerprint guard   |
                    +------------+-------------+
                                 |
                                 v
                          db_change_type
                                 |
                                 v
                    +--------------------------+
                    | Analytics / RAG / UI     |
                    | state != Canceled        |
                    | metric IS NOT NULL       |
                    | team=assignment_group    |
                    +--------------------------+
```

This is the binding ChangeForge design unless a later explicitly accepted amendment changes it.
