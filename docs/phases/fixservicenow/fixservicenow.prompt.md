# ChangeForge — Implementation Agent Prompt
## Apply the ServiceNow Change Lifecycle & Intelligence Amendment

> **Artifact:** `fixservicenow.prompt.md`  
> **Companion contract:** `fixservicenow.implementation.md`  
> **Mode:** implementation task, not exploratory redesign  
> **Important:** do not run this while another phase has unrelated uncommitted work.

---

# PRIMARY GOAL

Implement the **ChangeForge** amendment for CloudVision `change_request`.

The binding architecture and business rules are defined in:

```text
fixservicenow.implementation.md
```

Read that file completely before modifying code.

This task intentionally changes previously accepted Change behavior. Do not preserve stale Phase 3/4/5/6/7/10/11/13 assumptions when they conflict with this amendment. Preserve all unrelated guarantees.

The end state must provide:

- one-year Change historical baseline selected by `sys_created_on`;
- every historical baseline `db_*` field initialized to `NULL`;
- 20-minute incremental Change synchronization using `sys_updated_on`;
- deterministic OLD-vs-NEW lifecycle processing;
- normalized PostgreSQL interval durations;
- the new canonical `db_*` field names;
- removal of six unwanted Change columns from `change_request` only, `calendar_duration` included;
- `u_duration` newly mirrored from its own verified ServiceNow source field;
- deterministic calculation of actual timing, percentages and delay;
- a single-model post-commit `db_change_type` classifier;
- seven exact Hebrew categories;
- default live classification `תחזוקה`;
- stale AI result protection;
- Canceled/null-aware Change analytics;
- reconciliation of RAG/search/assistant/analytics dependencies.

Do not implement a four-agent classifier chain.

---

# 1. REPOSITORY GATE

Before changing anything:

```bash
git rev-parse --show-toplevel
git branch --show-current
git status -sb
git status --short
git log -8 --oneline
git diff --check
```

Requirements:

- correct CloudVision repository;
- branch `main`;
- no unrelated dirty worktree;
- no concurrent unfinished phase implementation in the same tree.

If unrelated uncommitted work exists, STOP and report it. Do not reset, stash, clean or overwrite another task.

Do not assume a fixed commit hash from this prompt; this amendment may be applied after later phase work. Use the actual clean current `main` baseline.

---

# 2. READ BEFORE EDITING

Read fully:

```text
fixservicenow.implementation.md
docs/PHASES.md
docs/PROJECT_SPEC.md
```

Then inspect every existing Change-related implementation and test, including:

- SQLAlchemy `change_request` model;
- Alembic history;
- ServiceNow discovery snapshots/configuration;
- historical import;
- incremental sync;
- sync watermark/provenance/control tables;
- Change state-history logic;
- Phase 6 timing derivation;
- Phase 7 classifier;
- AI gateway abstraction;
- Phase 10 search document/index builders;
- Phase 11 assistant mappings/retrieval;
- Phase 13 Change analytics;
- frontend Change dashboard/types/validators;
- all fixtures and schema tests;
- benchmark scripts;
- lifecycle/documentation guards.

Build a dependency map before dropping or renaming a field.

---

# 3. DO NOT GUESS SOURCE CONTRACTS

The intended final Change source fields are:

```text
sys_id
number
sys_created_on
sys_updated_on
state
short_description
description
type
start_date
end_date
assignment_group
business_service
u_duration
```

**This verification has been completed.** Phase 02 read-only discovery was
re-run and resolved `planned_duration -> u_duration`, `status: verified`,
`internal_type: glide_duration`, evidence `[dictionary, sample]`, defined
directly on `change_request`. The state values `-1` / `3` / `4` were already
verified from `choice_metadata`. The regenerated artifact is in
`docs/servicenow/discovery.json` and `docs/servicenow/SCHEMA_DISCOVERY.md`.

`calendar_duration` remains separately verified as `source_duration`, inherited
from the parent `task` table. It is a **different field**, it is not the
planned-duration authority, and it is removed from the Change model (§4).

If the instance ever contradicts this again, STOP and report the mismatch
instead of silently translating.

ServiceNow remains GET-only.

---

# 4. REMOVE THESE COLUMNS FROM CHANGE ONLY

Remove these **six** columns from `change_request`:

```text
active
close_notes
assigned_to
implementation_plan
company
calendar_duration
```

`calendar_duration` is removed because the verified planned-duration authority is
`u_duration`, a separate field. Removing it is a CloudVision model decision; the
field still exists in ServiceNow and still appears in discovery evidence.

Also stop requesting/mapping them for Change.

Do not touch same-named columns in:

```text
incident
problem
sc_req_item
```

Before the migration drops them:

1. search every repository reference;
2. classify each dependency;
3. update runtime/tests/docs;
4. verify no Change search/RAG/API contract still references them.

No blind drop.

---

# 5. RENAME TO THE CANONICAL FIELD CONTRACT

**Do not rename `calendar_duration` into `u_duration`.** They are two distinct
ServiceNow fields, verified separately by discovery. `u_duration` is *newly
mirrored* from its own source field; `calendar_duration` is *removed* (§4).

The renames below are CloudVision-derived columns only. No ServiceNow source
column is renamed by this amendment.

```text
date_start_actual_db
    -> db_actual_start_date

date_end_actual_db
    -> db_actual_end_date

duration_actual_db
    -> db_actual_duration

unused_percent_actual_db
    -> db_actual_unused_percents

exceeded_percent_actual_db
    -> db_actual_percents_exceeded

duration_delay_db
    -> db_delay_duration

change_type_db
    -> db_change_type
```

Add two new columns:

```text
u_duration     newly mirrored ServiceNow source fact (glide_duration)
db_duration    CloudVision-derived PostgreSQL INTERVAL, decoded from u_duration
```

The spelling:

```text
db_actual_unused_percents
```

is binding.

Do not create `db_actual_unused_precents`.

Remove old names from live schemas/contracts/tests after migration.

---

# 6. FINAL DATABASE TYPES

Required final types:

```text
db_duration                 PostgreSQL INTERVAL
db_actual_start_date        timezone-aware timestamp
db_actual_end_date          timezone-aware timestamp
db_actual_duration          PostgreSQL INTERVAL
db_actual_unused_percents   numeric/decimal, wide magnitude preserved
db_actual_percents_exceeded numeric/decimal, wide magnitude preserved
db_delay_duration           PostgreSQL INTERVAL
db_change_type              constrained text/enum
```

Use the repository's established timestamptz/interval mapping conventions.

Do not store intervals as strings.
Do not store percentages as intervals.

**Percentage precision.** Two decimals is an output rule, not a storage width.
Keep the existing wide numeric magnitude - an exceeded percentage is uncapped,
and a fifteen-minute window that ran two days is 19 100 % - and apply
deterministic 2-decimal rounding once, at the canonical output boundary. Do not
narrow the column to obtain display precision.

---

# 7. MIGRATION PLAN

Create a safe Alembic migration only after dependency inspection.

Prefer column rename over destructive copy when it preserves the intended concept.

The migration must:

1. rename the canonical fields;
2. add `u_duration` as the newly mirrored source column, and `db_duration` as the derived `INTERVAL`;
3. update percentage types/constraints if necessary;
4. constrain/validate `db_change_type` according to the seven Hebrew values;
5. drop the six unwanted Change columns, `calendar_duration` included, after runtime dependencies are removed;
6. set pre-cutover historical `db_*` values to `NULL` according to the bootstrap/cutover procedure;
7. preserve source facts, identity, provenance and correlations.

Do not recreate `change_request` wholesale.
Do not affect same-named fields in other ServiceNow tables.

Run migration verification against a dedicated test DB.

---

# 8. HISTORICAL BOOTSTRAP

**CV-CF-PLAN-008. Cutover is a controlled maintenance operation - read §51 of
the contract before writing any destructive step.** Pause the scheduler, fence
manual sync, acquire the **existing** global `SERVICENOW_SYNC_LOCK_KEY` (not a
private lock), drain the active cycle, fence legacy classifier work, persist
state `IN_PROGRESS`, then freeze `cutover_at` / `baseline_cutoff_at`. If the lock
cannot be acquired, **STOP and retry later** - never break a running cycle.

Note the trap: `classify_changes.py` takes the same lock helper with a
*different* key, so holding the sync lock does **not** fence the classifier. The
real fence is the atomic acceptance transaction rejecting obsolete
fingerprint/eligibility/hash, not the drain.

Hold the lock and maintenance state at session scope; run each stage in its own
short transaction. **Never one giant transaction across migration, sync, AI and
embedding.** If the process stops while `IN_PROGRESS`, nothing resumes
automatically - the state governs, and a resume must be idempotent and must
never repeat the one-time `db_*` reset or move the fixed cutoff.

**CV-CF-PLAN-002. Read §48.1 of the contract first.** The local database already holds Changes
imported under the old `sys_updated_on` rule, so cutover must also *remove*
`change_request` rows with `sys_created_on < baseline_cutoff_at` - a
CloudVision-local cleanup, never a ServiceNow DELETE - together with their exact
dependent artifacts by the real FK graph. Canonical WhatsApp messages are never
deleted because a correlated Change left the population. Bootstrap is one-time
state: a repair rerun must not re-NULL post-cutover `db_*`.

At controlled cutover:

```text
cutover_at = fixed timestamp
baseline_cutoff_at = cutover_at - 1 year
```

Import/upsert all Change records where:

```text
sys_created_on >= baseline_cutoff_at
AND
sys_created_on <= cutover_at
```

Do not use `sys_updated_on` to define the one-year historical population.

During bootstrap:

```text
ALL db_* = NULL
```

Specifically:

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

Do not call AI.
Do not reconstruct state history.
Do not calculate duration.

Persist fixed bootstrap/cutover metadata using the existing sync/provenance control architecture where possible.

A bootstrap rerun after live tracking begins must not wipe newly created derived values.

---

# 9. SERVICENOW SYNC CADENCE — GLOBAL, ALL FOUR DATASETS

**CV-CF-PLAN-001.** This is **not** a Change-only cadence. The repository has one
scheduler, one `ServiceNowSyncService.run_cycle()`, one shared `SYNC_ORDER` and
one setting, so there is no per-dataset interval.

Change exactly one value:

```text
servicenow_sync_interval_minutes: 30 -> 20
```

All four datasets - `change_request`, `problem`, `incident`, `sc_req_item` -
then synchronize every 20 minutes. This intentionally supersedes the previous
30-minute global cadence.

Do **not** split the scheduler, and do **not** build a Change-specific one.

Preserve: single scheduler, shared coordinator/locking, per-table watermarks,
fixed run upper bounds, the source-publication barrier and `SYNC_ORDER`
semantics.

Ingestion frequency only. Do not touch Problem/Incident/Request schemas,
analytics or lifecycle.

Add regressions proving all four datasets are still processed by one cycle, each
keeps its own watermark, and no table loses publication semantics.

Update configuration/docs/tests that still claim 30 minutes.

---

# 10. INCREMENTAL SELECTION

Use `sys_updated_on` to discover rows that may have changed.

Preserve fixed-run-upper-bound, overlap, deterministic pagination and watermark safety.

Conceptually:

```text
query_from = watermark - overlap
query_until = fixed run upper bound

sys_updated_on >= query_from
sys_updated_on <= query_until

ORDER BY sys_updated_on, sys_id
```

Repeated overlap rows must be harmless.

Advance the watermark only under the repository's safe source-publication semantics.

---

# 11. UNKNOWN RECORD ELIGIBILITY

After cutover:

- insert new Changes created after cutover;
- allow recovery of a row that belongs to the fixed one-year baseline but was missed;
- do not silently insert a Change created before the fixed baseline cutoff merely because it receives a new `sys_updated_on`.

Use the persisted fixed baseline boundary.

There is no Change delete flow; business cancellation is state `4`.

---

# 12. OLD-VS-NEW DIFF

For existing rows, compare persisted OLD source values with incoming NEW ServiceNow values before applying derived side effects.

At minimum detect:

```text
state_changed
start_date_changed
end_date_changed
u_duration_changed
short_description_changed
description_changed
```

An identical refetch must not:

- reset actual start;
- reset actual end;
- rerun AI;
- duplicate a transition;
- change a metric.

`sys_updated_on` alone is never a lifecycle trigger.

---

# 13. STATE CONSTANTS

Use raw numeric values:

```text
IMPLEMENT = -1
CLOSED = 3
CANCELED = 4
```

Do not compare localized display labels.

**Migrate the runtime constants from strings to integers.** `change_request.state`
is an `Integer` column while the current constants are strings (`"-1"`, `"3"`,
`"4"`), so a string comparison silently never matches. Update every comparison
and test together, and leave no competing string and integer lifecycle constants
in active runtime.

---

# 14. IMPLEMENT TRANSITION

Trigger:

```text
old.state != -1
new.state == -1
```

For a newly inserted live Change first observed in Implement, apply the same behavior.

Actions:

```text
db_actual_start_date = incoming.sys_updated_on

db_actual_end_date = NULL
db_actual_duration = NULL
db_actual_unused_percents = NULL
db_actual_percents_exceeded = NULL
db_delay_duration = NULL
```

If `start_date` also changed in the same update, the later `start_date` override wins.

---

# 15. CLOSED TRANSITION

Trigger:

```text
old.state != 3
new.state == 3
```

For an eligible newly created live record first observed already Closed, apply the Closed handler without inventing unseen intermediate transitions.

Actions:

```text
db_actual_end_date = incoming.sys_updated_on
```

Then:

```text
if db_actual_start_date is NULL:
    db_actual_start_date = incoming.start_date
```

After final source/precedence rules, calculate:

```text
db_actual_duration
db_actual_unused_percents
db_actual_percents_exceeded
db_delay_duration
```

---

# 16. LEAVING CLOSED

Trigger:

```text
old.state == 3
new.state != 3
```

Clear:

```text
db_actual_end_date
db_actual_duration
db_actual_unused_percents
db_actual_percents_exceeded
db_delay_duration
```

Do not clear `db_actual_start_date` solely because of this generic rule.

If the new state is Implement, the Implement handler supplies the fresh start.

This applies to `Closed -> Canceled` too.

---

# 17. CANCELED

Canceled:

```text
state = 4
```

Do not invent deletion.

Do not automatically erase all stored evidence for `Implement -> Canceled`.

Instead every Change analytics query must exclude state 4.

Canceled rows contribute to **zero** Change graphs/statistics.

---

# 18. START_DATE OVERRIDE — BINDING BUSINESS RULE

Whenever incoming `start_date` changes:

```text
db_actual_start_date = incoming.start_date
```

This overrides the prior value even if that value originally came from an observed Implement transition.

Example:

```text
db_actual_start_date = 10:15
start_date changes to 11:00
```

Required:

```text
db_actual_start_date = 11:00
```

If `db_actual_end_date` exists, recalculate actual duration and dependent metrics.

This rule must have explicit deterministic precedence in code/tests.

---

# 19. END_DATE SOURCE BEHAVIOR

Users do not directly edit `end_date` in this business process.

ServiceNow automatically recalculates it from:

```text
start_date
u_duration
```

CloudVision must:

- persist the incoming ServiceNow `end_date`;
- never write it back;
- use the final incoming `end_date` for delay recalculation.

If `start_date` or `u_duration` changed, the fetched row's `end_date` is the authoritative planned end.

---

# 20. U_DURATION -> DB_DURATION

`u_duration` is a verified ServiceNow source fact of type `glide_duration`,
mirrored as received. It is not a business timestamp.

Treat:

```text
1970-01-01 00:00:00
```

as the duration base. Do not timezone-shift it - the base is a fixed epoch
marker, and shifting it would corrupt every duration by the offset.
`calendar_duration` is never an input to this decode.

Example:

```text
u_duration = 1970-01-02 10:20:00
```

means:

```text
db_duration = INTERVAL '1 day 10:20:00'
```

Whenever `u_duration` changes:

```text
recompute db_duration
```

If completed data exists, recompute dependent unused/exceeded percentages and delay using final incoming `end_date`.

ServiceNow should reject zero duration, but guard against malformed/non-positive values anyway.

---

# 21. SHARED CALCULATION FUNCTIONS

Implement shared deterministic functions rather than duplicating formulas across sync/analytics code.

## Actual duration

```text
if start is NULL or end is NULL:
    NULL
elif end < start:
    NULL
else:
    end - start
```

Negative actual duration is forbidden.

## Unused percentage

```text
if db_duration <= 0 or actual_duration is NULL:
    NULL
elif actual_duration > db_duration:
    0.00
else:
    ((db_duration - actual_duration) / db_duration) * 100
```

## Exceeded percentage

```text
if db_duration <= 0 or actual_duration is NULL:
    NULL
elif db_duration > actual_duration:
    0.00
else:
    ((actual_duration - db_duration) / db_duration) * 100
```

## Delay

```text
if end_date is NULL or db_actual_end_date is NULL:
    NULL
elif db_actual_end_date <= end_date:
    INTERVAL '0'
else:
    db_actual_end_date - end_date
```

Use decimal arithmetic for percentages and preserve the two-decimal contract.

---

# 22. ONE-PASS MULTI-FIELD PRECEDENCE

For one incoming row, execute this sequence explicitly:

```text
1. Parse full incoming source row.
2. Snapshot OLD row.
3. Compute change flags.
4. Apply incoming ServiceNow source facts.
5. If leaving Closed: clear completed outcomes.
6. If entering Implement: set actual start from sys_updated_on and clear old outcomes.
7. If entering Closed: set actual end; fallback actual start if still NULL.
8. If u_duration changed: compute db_duration.
9. If start_date changed: overwrite db_actual_start_date with new start_date.
10. Use final incoming ServiceNow end_date.
11. Recompute affected deterministic metrics once.
12. Persist atomically.
13. Commit.
14. Only then dispatch AI classification when required.
```

Do not let ORM assignment order define business precedence accidentally.

---

# 22a. CLASSIFIER ELIGIBILITY AND LEGACY STATE

**CV-CF-PLAN-003. Read §48.2 of the contract.** Setting `db_change_type = NULL` is not enough:
legacy Phase 07 rows carry `is_current`, so they must be explicitly demoted at
cutover or an old English classification stays current. Do not translate legacy
English values into Hebrew.

Eligibility is "a current `change_classifications` row exists under the
ChangeForge taxonomy". Bootstrap-only rows have none and are excluded from the
fingerprint sweep. Eligibility begins only on a live post-cutover insert or a
post-cutover `short_description`/`description` change - never on a fingerprint
change, a restart, or a non-text field change. Extend the metadata minimally
(prefer a `pending_default` status over a new `change_request` column) if a
default row cannot otherwise be represented.

---

# 23. AI CLASSIFIER — EXACT TAXONOMY

`db_change_type` may contain only:

```text
תחזוקה
שדרוג
גיבוי ושחזור
מיגרציה
גריטה
חידוש תעודות
טיפול בתקלה
```

Historical bootstrap:

```text
NULL
```

New/live row default:

```text
תחזוקה
```

Use the full category semantics from `fixservicenow.implementation.md`.

The model must classify according to the primary purpose of the activity, not a single keyword.

---

# 24. AI INPUT

Classifier input is strictly:

```text
short_description
description
```

Do not use `assignment_group` or `business_service` as classification evidence.

Do not use unrelated metadata to bias the category.

---

# 25. AI TRIGGERS

Dispatch classification only for:

```text
new live row
OR
short_description changed
OR
description changed
OR
classifier fingerprint changed for an already-classified/live-derived row
```

Do not call AI for assignment-group/state/date-only updates.

---

# 26. AI OUTPUT

Use structured output with exact allowlist validation.

Conceptually:

```json
{
  "change_type": "מיגרציה"
}
```

Reject free-text/out-of-allowlist values.

Do not let the model create a new category.

---

# 27. AI FAILURE

AI must never block ServiceNow synchronization.

Required:

```text
source/deterministic transaction -> COMMIT
AI call -> afterwards
```

If AI fails for an existing classified row:

```text
keep previous db_change_type
end this classification attempt
continue sync
```

If AI fails for a new live row:

```text
keep default תחזוקה
```

Record failure through existing classifier status/observability mechanisms.

---

# 28. AI STALE-RACE PROTECTION — ATOMIC ACCEPTANCE

**CV-CF-PLAN-004. Read §48.3 of the contract.** A pre-write hash check followed by an ordinary
`UPDATE` is insufficient: the text can change in between. Acceptance must happen
in one short transaction using `SELECT ... FOR UPDATE` (or an equivalent atomic
conditional compare-and-write) that verifies existence, eligibility, text hash,
fingerprint, metadata generation and the seven-value allowlist, then promotes the
new classification and updates `db_change_type` - all atomically, rolling back
entirely if any check fails.

Build/reuse a deterministic text hash from current:

```text
short_description + description
```

Every job carries the hash it classified.

Before writing:

```text
job_hash == current_row_hash
```

must be true.

If false:

```text
discard stale result
```

This guard runs on every AI result, not merely every 20 minutes.

Also validate classifier fingerprint/eligibility.

An older job must never overwrite a newer source-text classification.

---

# 29. CLASSIFIER FINGERPRINT

Reuse current Phase 7 classification metadata where possible.

Fingerprint must reflect at least:

```text
model identity/version
prompt version
taxonomy version
structured-output schema version
```

When it changes, schedule controlled reclassification for rows already participating in current/live classification state.

Do not activate untouched bootstrap-only rows solely due to model-version change.

---

# 30. NO MULTI-AGENT CLASSIFIER

Do not implement:

- four classifier agents;
- one classifier agent calling another;
- reviewer/judge loops;
- majority voting;
- recursive model orchestration;
- AI arithmetic.

Use one approved model call for one bounded classification task.

The CloudVision orchestrator owns retry/failure/freshness.

---

# 31. CHANGE_STATE_HISTORY

Do not use `change_state_history` as authority for new `db_actual_*` calculations.

New authority:

```text
persisted OLD change_request row
+
incoming NEW ServiceNow row
```

Keep `change_state_history` only if required for audit/other accepted behavior.

Do not drop it without explicit dependency proof.

---

# 32. ANALYTICS ELIGIBILITY

**CV-CF-PLAN-006. Read §48.5 of the contract.** Planned duration comes from `db_duration`, never
`end_date - start_date`; the existing `_planned_duration_seconds()` helper is
superseded. Planned-duration eligibility is
`state != 4 AND db_duration IS NOT NULL AND db_duration > INTERVAL '0'`.
`end_date` remains authoritative for delay only. Preserve the accepted range and
time axes - rename fields, do not redesign semantics - and do not require
unrelated `db_*` values for source-based volume or trend panels.

Update every Change analytics query.

Global conditions:

```text
state != 4
```

and:

```text
the field required by the metric IS NOT NULL
```

Examples:

```text
unused graph:
state != 4
AND db_actual_unused_percents IS NOT NULL
```

```text
exceeded graph:
state != 4
AND db_actual_percents_exceeded IS NOT NULL
```

```text
delay graph:
state != 4
AND db_delay_duration IS NOT NULL
```

```text
change-type count:
state != 4
AND db_change_type IS NOT NULL
```

Do not convert missing metrics to zero.

Team aggregation/filtering uses:

```text
assignment_group
```

Preserve existing accepted team resolution and no-fact-multiplication semantics.

Preserve existing accepted Change dashboard time-axis semantics unless a renamed field requires a direct contract update.

---

# 33. SEARCH / RAG / ASSISTANT

Inspect every Change search/RAG/assistant dependency before completing migration.

Update:

- Change document builder;
- deterministic document hash;
- field serializers;
- assistant structured SQL mappings;
- response labels;
- retrieval source metadata;
- tests.

`implementation_plan` and `close_notes` are part of the Change search document
**text**, so removing them changes every Change document's deterministic hash.
That consequence is accepted: perform the controlled re-index through the
existing generation/reconciliation mechanism rather than retaining either field
to avoid the embedding work. Audit `calendar_duration` on the same terms.

If removed fields were in indexed Change documents, rebuild/reconcile through existing generation/index mechanisms.

Do not create another index.

Do not leave old field names in active prompt/schema code.

---

# 33a. MODEL SPLIT BEFORE DROPPING SHARED COLUMNS

**CV-CF-PLAN-005. Read §48.4 of the contract.** `active` and `assigned_to` live on the shared
`ServiceNowMirror` base inherited by all four mirrors. Removing them from the
base would strip Incident, Problem and Request too. Split the base by
composition first - a core all four keep, plus an operational-assignment mixin
only the other three use - then drop the two columns from `change_request` only.
Add schema and ORM tests proving the other three mirrors retain both.

---

# 33b. PHASE 11 MAPPING MATRIX

**CV-CF-PLAN-007. Read §48.6 of the contract.** It replaces "audit Phase 11" with the exact
table-by-table matrix.

Customer/company capability is **per dataset**:

| Dataset | customer/company |
|---|---|
| `change_request` | **unsupported** - `company` dropped by this amendment |
| `problem` | **unsupported** - `company` was never mirrored |
| `incident` | **supported** - preserve existing behaviour |
| `sc_req_item` | **supported** - preserve existing behaviour |

Problem is a correction: neither the `Problem` model nor the verified `problems`
discovery contains `company`, so an earlier claim that Problem supported the
dimension was wrong. **Do not add it.**

For Change **and Problem**, route the request through the existing
`UnsupportedQueryError` path in `_column()` to the established clarification
behaviour. Never silently ignore the constraint, fall back to global semantic
search without it, borrow `company` from another table, or synthesize customer
identity from `assignment_group` / `business_service`.

Incident and Request Item must keep working unchanged. Do not degrade the
dimension globally because two datasets lack it.

---

# 34. FRONTEND

Update Change dashboard/frontend contracts for renamed fields.

Requirements:

- exact canonical names;
- semantic runtime validation;
- durations shown as durations;
- percentages shown with two decimals;
- canceled data never represented as included;
- NULL metric means unavailable, not zero;
- backend totals/buckets preserve existing invariants.

Do not silently repair malformed backend data in the browser.

---

# 35. TEST DATABASE SAFETY

Before destructive PostgreSQL/migration tests, explicitly verify the dedicated test DB.

Do not run schema tests against development or production.

Do not print credential-bearing URLs/passwords.

Run destructive DB-backed suites sequentially when they share the same fixture DB.

---

# 36. REQUIRED TESTS

Implement the full test/mutation matrix in `fixservicenow.implementation.md`,
**including §49**, which adds the tests the planning review required:
population cleanup and WhatsApp-message survival, bootstrap rerun safety,
pagination tie-break, the eight multi-field lifecycle combinations, classifier
eligibility and the acceptance-transaction races, the model split across all
four mirrors, the Phase 11 mappings, `state != 4` on every Phase 13 endpoint,
and migration/cadence regressions.

At minimum cover:

- bootstrap historical-null behavior;
- one-year boundary;
- fixed bootstrap boundary/idempotency;
- 20-minute incremental contract/config;
- watermark/overlap;
- duration conversion;
- Implement transition;
- Closed transition;
- leaving Closed;
- Canceled exclusion;
- start-date override;
- ServiceNow automatic end-date dependency;
- negative duration -> NULL;
- percentage formulas/boundaries;
- delay formulas/boundaries;
- AI default/failure;
- AI text-change trigger;
- no unrelated-field AI call;
- stale AI hash rejection;
- fingerprint reclassification;
- dropped-field dependency regression;
- RAG/search regression;
- Phase 13 Change analytics regression.

---

# 37. CROSS-PHASE REVIEW

The exact content of each amendment is fixed in **§50** of the contract. Follow
it rather than re-deriving what each phase should say.

`PROJECT_SPEC.md` and `PHASES.md` are **not** edited until independent planning
review accepts the amendment.

This amendment intentionally supersedes parts of previously FINAL Change behavior.

Inspect/update truthful contracts/tests for affected phases, especially:

```text
Phase 03 schema
Phase 04 historical import
Phase 05 incremental sync cadence/behavior
Phase 06 actual timing
Phase 07 AI classification
Phase 10 search index
Phase 11 assistant/RAG
Phase 13 Change analytics
```

Do not alter Incident/Request/Problem behavior unless a shared helper requires a backward-compatible change.

Do not keep a stale test merely because an old phase was once FINAL.

Preserve unrelated guarantees and run regressions for shared code.

---

# 38. QUALITY GATES

Run the repository's established quality gates.

At minimum, where available:

```text
backend focused tests
backend full tests
schema/integration tests
Ruff
backend format check
type checking
frontend focused tests
frontend full tests
frontend lint
frontend format check
frontend build
Alembic heads/current/check
git diff --check
```

Do not accept environment-caused skipped PostgreSQL tests as proof of correctness.

Resolve local test DB configuration without committing secrets.

---

# 39. SECRET / ARTIFACT POLICY

Do not add:

- ServiceNow password;
- API key;
- LLM key;
- DB password;
- real secret-bearing URL;
- `.env`;
- test DB dump;
- benchmark temp file;
- log/coverage artifacts.

Use local environment configuration.

Do not print secrets in the final report.

---

# 40. PRE-COMMIT SELF REVIEW

Before any commit:

```bash
git status --short
git diff --stat
git diff
git diff --check
```

Verify:

- only intended ChangeForge work changed;
- no unrelated phase work;
- no accidental other-table column drop;
- no hidden old field dependency;
- no old AI taxonomy in active Change contracts;
- no canceled analytics leakage;
- no historical derived backfill;
- no secret/artifact.

Search all old names:

```text
date_start_actual_db
date_end_actual_db
duration_actual_db
unused_percent_actual_db
exceeded_percent_actual_db
duration_delay_db
change_type_db
```

Every remaining occurrence must be clearly historical/migration-only and justified.

Also search the six removed Change fields in Change-specific runtime, including
`calendar_duration`.

Confirm no live text claims `calendar_duration` was renamed into `u_duration`,
and that every reference states `u_duration` = ServiceNow source,
`db_duration` = CloudVision-derived `INTERVAL`.

---

# 41. REVIEW WORKFLOW

Unless the invoking task explicitly changes this workflow:

1. finish implementation;
2. run tests/quality gates;
3. leave the implementation reviewable;
4. do not start another phase;
5. do not mix unrelated refactors;
6. if the project workflow expects independent Codex review before commit, leave the implementation uncommitted and stop for read-only review.

Do not auto-commit simply because tests pass unless the surrounding task explicitly authorizes the commit.

---

# 42. FINAL REPORT FORMAT

Return:

```text
# CHANGEFORGE IMPLEMENTATION REPORT

## Repository
- starting HEAD
- branch
- starting cleanliness

## Dependency audit
- removed Change fields and updated consumers
- old field-name references
- affected phases

## Schema
- exact final change_request source fields
- exact final db_* fields
- types
- migration id

## Historical bootstrap
- cutover_at
- baseline cutoff
- number imported/upserted
- proof baseline db_* initialized NULL
- proof AI did not run during bootstrap

## Incremental sync
- 20-minute configuration
- watermark/overlap behavior
- OLD-vs-NEW behavior

## Lifecycle
- Implement
- Closed
- leaving Closed
- Canceled
- start_date override
- end_date source dependency

## Calculations
- db_duration
- actual duration
- unused %
- exceeded %
- delay
- invalid/NULL handling

## AI classification
- one-model architecture
- exact seven categories
- default behavior
- triggers
- input
- failure behavior
- hash/fingerprint protection

## Analytics
- canceled exclusion
- NULL metric exclusion
- team grouping
- renamed Phase 13 fields

## Search/RAG/assistant
- updated Change dependencies
- reindex/reconcile result if required

## Tests
- focused ChangeForge tests
- PostgreSQL tests
- affected phase regressions
- full backend
- frontend
- quality gates
- skipped tests, if any, with reason

## Alembic
- heads
- current
- check

## Files changed

## Findings / remaining risks
- BLOCKER/P1/P2/P3 only for real correctness issues

## Git state
- git diff --check
- working tree state
- committed/pushed or deliberately uncommitted

## Boundaries
Confirm:
- ServiceNow still GET-only
- no Change delete flow
- no four-agent classifier
- no unrelated phase started
- no secret committed
```

End with one of:

```text
CHANGEFORGE IMPLEMENTATION COMPLETE — READY FOR INDEPENDENT REVIEW
```

or, if a real blocker remains:

```text
CHANGEFORGE IMPLEMENTATION BLOCKED — REVIEW REQUIRED
```

Do not claim completion if database-backed tests were skipped because the test database was not configured.
