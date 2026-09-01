# CloudVision — Phase 15 Implementation Contract

- **Phase:** 15 — Request Dashboard
- **Primary source:** `sc_req_item` (ServiceNow Requested Item), mirrored read-only
- **Depends on:** Phases 01–14 FINAL, especially the Phase 02/03 request schema, the Phase 04/05 import and sync, the Phase 12 shared shell and time-range contract, and the Phase 13/14 analytics architecture
- **Binding prompt:** [`PHASE_15_PROMPT.prompt.md`](PHASE_15_PROMPT.prompt.md)

---

## 1. Status

**This plan has been independently reviewed and accepted.** `CV-15-PLAN-001`
through `CV-15-PLAN-008` are resolved and no BLOCKER, P1 or P2 finding remains.
It was committed as `eeb938c` (`Plan Phase 15 request dashboard`), and it is the
binding contract for the implementation built against it, which passed its own
independent review (`CV-15-001` through `CV-15-004` resolved) and is committed
as `5b40bed`. Closure verification then passed (`CV-15-CLOSE-001` and
`CV-15-CLOSE-002` resolved), so **Phase 15 is FINAL**. Phase 16 has not
started.

The document is written so the implementation session does not have to invent
business semantics: every metric below has a stated source column, population,
time axis, null rule and unit, and every one was checked against the schema and
the data actually in this repository rather than against what ServiceNow usually
has.

Planning baseline: `main` at `e36cedc` (`Align lifecycle tests after Phase 14
closure`), working tree clean, Alembic head `0012_ai_conversations`.

---

## 2. Scope

One Hebrew RTL dashboard at `/statistics/requests`, replacing that placeholder
only, plus the read-only analytics endpoints it needs.

**In scope:** **five range metrics** (R1 intake volume, R2 by team, R3 by
urgency, R4 by priority, R5 a single-axis volume trend) and **two current-state
snapshots** (S1 open by state, S2 oldest open) — **seven required metrics
served by exactly seven endpoints.**

**Not in scope, and §7 says why for each:** fulfilment duration, completion
throughput, catalogue-item breakdown, customer-level analytics, and
priority-misuse detection.

The Problem dashboard (`/statistics/problems`) stays a placeholder. Phase 16 is
not started.

---

## 3. The stated Phase 15 goal, answered directly

`docs/PHASES.md` and `PROJECT_SPEC.md` §12 state the Phase 15 goals as:

1. detect requests opened as urgent that should have been normal/non-urgent;
2. identify the customers that do this most often;
3. add useful trend and distribution graphs.

**Goal 3 is delivered in full. Goals 1 and 2 are DEFERRED**, for reasons that
are properties of the mirror rather than preferences. This is stated first
rather than buried, because a plan that quietly dropped the headline goal would
be the worst possible outcome of this phase.

**Goal 1 — misuse detection — is a classification judgement, and Phase 15 is
deterministic.** To say a request "should have been normal" requires knowing
what it actually needed. The mirror offers no basis for that:

- there is **no completion timestamp** on `sc_req_item` (§5), so fulfilment
  effort cannot be measured and cannot serve as an outcome signal;
- `impact` is **not mirrored** for request items, so ServiceNow's own
  impact × urgency derivation cannot even be re-checked;
- the only remaining route is an AI/LLM classifier, and Phase 15 analytics are
  required to remain independent of AI, RAG and classification (§24).

`PROJECT_SPEC.md` §11 already recorded the identical judgement when the same
requirement was raised against Phase 14, and the reasoning transfers unchanged.

**Goal 2 — customer-level rates — has no displayable customer.** `company` and
`requested_for` are raw `sys_id` references (§5). CloudVision mirrors no
`core_company` or `sys_user` catalogue, and `teams` maps assignment groups only.
A "worst customers" chart would be a ranking of 32-character hex strings.

**What Phase 15 does deliver toward goal 1** is the deterministic foundation the
question rests on: *how much of the intake is being marked urgent, by whom, and
is that changing over time.* R3 reports the urgency distribution as a source
fact, R2 gives it a team dimension, and R5 gives it a time dimension. None of
them asserts that any individual request was misclassified, because nothing in
the mirror supports that assertion.

§7 records exactly what would unblock goals 1 and 2.

One rule from the original goal statement survives and is reaffirmed: **the
original ServiceNow priority and urgency are never modified.** CloudVision does
not write to ServiceNow at all, and both are displayed as the numbers they are.

---

## 4. Repository baseline

| Fact | Value |
|---|---|
| HEAD | `e36cedc` — *Align lifecycle tests after Phase 14 closure* |
| Branch | `main`, equal to `origin/main` |
| Working tree | clean |
| Alembic head / current | `0012_ai_conversations` |
| `alembic check` | no new upgrade operations |
| Phases 01–14 | FINAL |
| Phase 15 | **FINAL** - plan, implementation and closure all independently accepted; implementation commit `5b40bed` |

---

## 5. Source-authority inventory — `sc_req_item`

Every row below is an **AUTHORITATIVE SOURCE FACT**, taken from
`docs/servicenow/discovery.json` (`tables.request_items`, `status: verified`,
18 fields, evidence `table_api_accessible`, `dictionary_metadata_read`,
`sample_record_retrieved`) and from `backend/app/models/servicenow.py`
(`RequestItem`, `__tablename__ = "sc_req_item"`). A test already re-reads the
discovery artifact and fails if the models drift from it.

`ServiceNowMirror` supplies the first ten columns to every mirror table.

| CloudVision column | ServiceNow field | Type | Nullable | Indexed | Usable as |
|---|---|---|---|---|---|
| `sys_id` | `sys_id` | `String(32)` PK | no | PK | record identity, tie-break |
| `sys_created_on` | `sys_created_on` | `timestamptz` | yes | no | **not** a business axis (§8) |
| `sys_updated_on` | `sys_updated_on` | `timestamptz` | **no** | yes | sync watermark only — **never** a business axis |
| `number` | `number` | `String(64)` | yes | yes | display identity (`RITM…`) |
| `state` | `state` | `Integer` | yes | yes | current-state grouping identity |
| `active` | `active` | `Boolean` | yes | no | current open/closed membership |
| `short_description` | `short_description` | `Text` | yes | no | display only |
| `description` | `description` | `Text` | yes | no | not used |
| `assignment_group` | `assignment_group` | `String(32)` ref | yes | **no** | grouping identity, team-mapped (§10) |
| `assigned_to` | `assigned_to` | `String(32)` ref | yes | no | deferred (§7) |
| `priority` | `priority` | `Integer` | yes | yes | grouping identity, raw number (§11) |
| `urgency` | `urgency` | `Integer` | yes | no | grouping identity, raw number (§11) |
| `opened_at` | `opened_at` | `timestamptz` | yes | yes | **the** business event timestamp |
| `requested_for` | `requested_for` | `String(32)` ref | yes | no | deferred (§7) |
| `opened_by` | `opened_by` | `String(32)` ref | yes | no | deferred (§7) |
| `company` | `company` | `String(32)` ref | yes | no | deferred (§7) |
| `cat_item` | `cat_item` (logical `catalog_item`) | `String(32)` ref | yes | no | deferred (§7) |
| `request` | `request` (logical `parent_request`) | `String(32)` ref | yes | no | deferred (§7) |

Physical indexes verified directly against the development database:

```
pk_sc_req_item                (sys_id)   UNIQUE
ix_sc_req_item_number         (number)
ix_sc_req_item_opened_at      (opened_at)
ix_sc_req_item_priority       (priority)
ix_sc_req_item_state          (state)
ix_sc_req_item_sys_updated_on (sys_updated_on)
```

### 5.1 What is provably absent

These are **not** guesses about ServiceNow. They are absences verified in this
repository, and each one closes off a metric an implementer might otherwise
assume:

- **No completion timestamp of any kind.** No `closed_at`, no `resolved_at`, no
  `completed_at`, no `due_date`. `Incident` carries `resolved_at`; `RequestItem`
  does not. Nothing on this table records when a request finished.
- **No `stage`.** ServiceNow's RITM `stage` field is not among the 18 verified
  fields and is not on the model.
- **No `impact`.** `Incident` mirrors `impact`; `RequestItem` mirrors only
  `priority` and `urgency`.
- **No `business_service`.** `Incident`, `ChangeRequest` and `Problem` each
  mirror it; `RequestItem` does not.
- **No request state history.** `change_state_history` is the only history table
  in the repository and it is keyed by `change_sys_id`. There is no incident or
  request equivalent.
- **No parent `sc_request` mirror.** `request` is stored as a raw sys_id with no
  foreign key, exactly as the model docstring says.
- **No local catalogue** for `cat_item`, `company`, `requested_for`, `opened_by`
  or `assigned_to`. `teams` (`organization.py`) is the only local mapping, and
  it keys on `servicenow_group_sys_id`.

### 5.2 Sync contract

`request_items` is a fully wired logical dataset
(`app/services/servicenow/datasets.py`, `LogicalDataset.REQUEST_ITEMS`), probed
as `sc_req_item` and resolved `verified`. Phase 15 adds no field to the sync
contract and changes no import behaviour.

---

## 6. Development observations — explicitly not authority

**DEV OBSERVATION.** The development database holds **one** `sc_req_item` row:

| Column | Value |
|---|---|
| `number` | `RITM0000001` |
| `state` | `1` |
| `active` | `true` |
| `priority` / `urgency` | `4` / `3` |
| `opened_at` | populated |
| `assignment_group` | **NULL** |
| `requested_for`, `company`, `assigned_to` | **NULL** |
| `cat_item`, `request` | populated raw sys_ids |

`teams` holds **0** rows.

Three consequences bind the implementation:

1. **One row proves nothing about distributions.** Every SQL semantic in this
   phase must be proved by integration tests that insert their own fixtures,
   never by querying the seeded row.
2. **With `teams` empty, every group resolves `unmapped` or `none`.** That is
   correct behaviour, not a bug, and §10's tests must seed their own teams.
3. **`assignment_group` being NULL here is a sample artifact.** It must not be
   read as evidence that requests are usually unassigned.

Development sample values never establish semantics. §11 is the sharp case.

---

## 7. Deferred and rejected metrics

Each entry states the exact blocking source fact and what would unblock it.
Nothing here may be implemented in Phase 15.

| Metric | Status | Blocking source fact |
|---|---|---|
| Requests completed/closed in the selected period | **DEFERRED** | No completion timestamp exists (§5.1). `active = false` says a row is closed *now*, not when it closed. |
| Average fulfilment / completion duration | **DEFERRED** | Requires an end timestamp. None exists. Deriving one from `sys_updated_on` would be a sync-watermark artifact, forbidden by §8. |
| Historical completion throughput | **DEFERRED** | No request state history (§5.1). Reopen/reclose cycles are not retained, so no completion *event* is knowable. |
| Current backlog at a past instant | **DEFERRED** | Same absence. Only the current row exists. |
| Distribution by catalogue item | **DEFERRED** | `cat_item` is a raw sys_id with no local catalogue. A chart of 32-character hex strings is not a product. Unblocked by mirroring `sc_cat_item` or adding a local catalogue mapping. |
| Customers with the highest urgent-request rate | **DEFERRED** | `company` / `requested_for` are raw sys_ids with no local catalogue (§3 goal 2). |
| Requests by requester or assignee | **DEFERRED** | `requested_for`, `opened_by`, `assigned_to` are raw sys_ids; no `sys_user` mirror. |
| Priority-misuse detection | **DEFERRED** | Classification judgement; no outcome signal and no `impact` (§3 goal 1). Requires an accepted, explainable classifier stored separately from source values — and Phase 15 is AI-independent by §24. |
| Urgency-versus-priority disagreement | **REJECTED for Phase 15** | Tempting and wrong. ServiceNow normally derives priority from impact × urgency, but `impact` is not mirrored, so the derivation cannot be checked. No accepted derivation rule exists in this repository. A "disagreement" panel would be inventing the rule it claims to verify. |
| Parent-request rollup (`sc_request`) | **DEFERRED** | Parent table not mirrored (§5.1). |
| Stage-based lifecycle funnel | **DEFERRED** | `stage` is not mirrored (§5.1). |
| SLA / breach metrics | **DEFERRED** | No SLA table is mirrored anywhere in CloudVision. |

---

## 8. Time-axis contract

**`opened_at` is the only business event timestamp on this table.** Every
range-scoped metric in Phase 15 filters on it.

Two columns are explicitly forbidden as business axes:

- **`sys_updated_on`** — the synchronisation watermark. An unrelated field edit
  moves it, so any figure derived from it changes without the request changing.
  It is `NOT NULL` and indexed, which makes it seductive and no less wrong.
- **`sys_created_on`** — the mirrored **ServiceNow source-record creation
  timestamp**, not the local database row-creation time. It is a genuine source
  fact and is retained as provenance, but it records when ServiceNow created the
  record, and Phase 15 asks when the request was *opened*. They are usually
  close and are not the same claim; `opened_at` is the field discovery verified
  as the business timestamp, and it is authoritative here.

Reuse the Phase 12 contract unchanged: `{from, to, timezone}` via
`TimeRangeDep`, half-open `opened_at >= from` and `opened_at < to`, bucketed in
the application IANA timezone. Invalid ranges are rejected as ordinary `422`
request-validation errors before any SQL runs.

### 8.1 A single truthful envelope axis

Phase 14 used **per-metric** axis metadata because it genuinely mixed two axes
(`opened_at` and `resolved_at`), and §20.1 of that contract states the rule:
a singular envelope axis is permitted *only where it is true*.

Phase 15 has exactly **one** business axis on every range endpoint. The
singular envelope is therefore truthful, and it is what Phase 15 uses:

```
time_axis:  "opened"
axis_field: "opened_at"
```

This is a data-driven difference from Phase 14, not a simplification. If a
future phase adds a completion axis to this dashboard, it must move to
per-metric axes at that point rather than widening this envelope.

---

## 9. Range metrics — the binding set

**Five range metrics: R1, R2, R3, R4, R5.** All five filter on `opened_at`,
half-open, in the requested timezone.

### R1 — Requests opened in the period

- **Question:** how many requested items were opened in the selected period?
- **Population:** `sc_req_item` rows with `opened_at` inside the window.
- **Authority:** `opened_at`.
- **NULL rule:** a row with `opened_at IS NULL` has no position on this axis and
  is in no window. It is not counted and **not** reported as a range-scoped
  exclusion — that was `CV-13-002`, and the reasoning holds here.
- **Result:** one integer.

### R2 — Opened by team

- **Question:** which teams received the request intake?
- **Population:** R1's population.
- **Grouping identity:** `assignment_group` (raw sys_id), aggregated **before**
  any team join (§10).
- **NULL rule:** `assignment_group IS NULL` is its own bucket with
  `mapping_status = "none"` — work ServiceNow never assigned, which is not a
  mapping failure.
- **Ordering:** `count DESC`, then `team_id ASC NULLS LAST` for determinism.
- **Exhaustive partition — binding:** every R1 row belongs to exactly one
  bucket, because `assignment_group IS NULL` is itself a bucket and the mapping
  state is decided *after* aggregation. Therefore

  ```
  SUM(team_bucket.count) == total
  ```

  **exactly**, not "at most". A `mapped` / `unmapped` / `ambiguous` / `none`
  outcome changes a label, never membership, so no mapping state may drop a row.

### R3 — Opened by urgency

- **Question:** how is the intake distributed across urgency levels?
- **Population:** R1's population.
- **Grouping identity:** the raw `urgency` integer (§11).
- **NULL rule:** `urgency IS NULL` is its own bucket, ordered last
  **structurally** (§11.4).
- **Ordering:** `urgency ASC NULLS LAST`.
- **Exhaustive partition — binding:** every R1 row carries either an integer
  urgency or NULL, and NULL is an explicit bucket, so

  ```
  SUM(urgency_bucket.count) == total
  ```

  **exactly**.
- **This is the deterministic foundation of the misuse question (§3), and it
  asserts nothing about correctness.** The panel subtitle must say so.

### R4 — Opened by priority

- **Question:** how is the intake distributed across priority levels?
- Identical rules to R3, on `priority`, including the exhaustive partition:

  ```
  SUM(priority_bucket.count) == total
  ```

  **exactly**.
- Kept distinct from R3 because they are different source fields and Phase 15
  must not imply a derivation between them (§7, rejected row).

### R5 — Opened trend

- **Question:** how does request volume move over time?
- **Population:** R1's population, bucketed.
- **Single series.** There is no second axis to plot, and inventing one would
  be false. The response carries one series with one total.
- Bucket rules in §13.

---

## 10. Team grouping and resolution

`sc_req_item.assignment_group` is the same reference type as
`incident.assignment_group`: a `sys_user_group` sys_id, `String(32)`, nullable,
no foreign key. `teams.servicenow_group_sys_id` keys on exactly that.

**Decision: reuse `app/services/analytics/common.py` verbatim** —
`team_resolution`, `resolve_team`, `TeamMapping` and the four `MAPPING_*`
constants. The semantics are identical, not merely similar:

| State | Meaning |
|---|---|
| `none` | `assignment_group IS NULL` — never assigned |
| `unmapped` | assigned, but no active local team claims the group |
| `mapped` | exactly one active local team, or several sharing one display name |
| `ambiguous` | several active local teams with differing names — no name shown |

**Preservation conditions, all mandatory.** Phase 15 may reuse these helpers
only while every one holds:

1. no Phase 13 behaviour change;
2. no Phase 14 behaviour change;
3. no response-schema change on any existing endpoint;
4. no existing expected metric value changes;
5. the full Phase 13 and Phase 14 suites stay green.

**No signature may change for Phase 15's convenience.** If Phase 15 ever needs
different behaviour, it keeps a local helper and leaves the shared one alone.
Phase 14 was permitted to parameterise `bucket_expression`'s axis because that
was the minimum change that preserved every caller; Phase 15 is expected to need
no change at all.

**Aggregate before resolving.** `teams.servicenow_group_sys_id` carries no
unique constraint, so joining it before grouping multiplies rows and inflates
counts. Group by the raw sys_id, then resolve labels in Python from the small
dictionary. A duplicate mapping may then affect a label, never a number.

---

## 11. State, urgency and priority semantics

### 11.1 Raw values are the identity; labels are a separate question

`state`, `priority` and `urgency` are integers. The **integer is the grouping
identity** everywhere — in SQL, in the API and in the tests. A label is a
display concern layered on top, and it exists only where the repository proves
it.

**Phase 15 ships no label map, and this is the sharp finding of this plan.**

`docs/servicenow/discovery.json` records state choices for all four datasets,
but with different provenance:

| Dataset | `source` | Values | `inactive` known |
|---|---|---|---|
| `incidents` | `choice_metadata` | 6 | yes |
| `changes` | `choice_metadata` | 8 | yes |
| **`request_items`** | **`sample`** | **3** (`-5` Pending, `1` Open, `2` Work in Progress) | **no** |

Incident and Change labels came from the instance's own choice dictionary —
complete, with active flags — which is why `INCIDENT_STATE_LABELS` and
`CHANGE_STATE_LABELS` exist as accepted constants. **Request labels came from
observed sample records only.** The set is provably partial: it contains no
terminal state at all, which is itself evidence that states exist which were
never sampled.

Shipping those three as a label map would produce a chart where some states have
Hebrew-adjacent English names and the rest are bare numbers, implying the
unnamed ones are anomalies when they are simply unsampled. So:

- **`state`, `priority` and `urgency` render as their number**, exactly as
  Phase 14 renders an unknown incident state (`מצב 99`) and its raw priority.
- The three sampled display values are recorded here as a **DEV/SAMPLE
  OBSERVATION** and are deliberately not code.
- A later phase that harvests `sys_choice` for `sc_req_item` can add labels
  **without changing any identity**, because the identity was never the label.

No lifecycle ordering may be inferred. Nothing in the repository establishes
that state `2` follows state `1`, and no panel may imply a funnel.

### 11.2 No severity semantics

`priority` and `urgency` are numbers, not severities. No panel, label, colour
ramp or sort may imply that a lower number is worse. This restates the Phase 14
R5 rule and the Phase 15 acceptance criterion that source values are never
reinterpreted.

### 11.3 The neutral display contract — binding, exact

The identity is the raw nullable integer. The **label is a deterministic
function of that integer**, fixed here so neither the backend nor the frontend
invents one, and so the two can never disagree.

| Field | Non-NULL label | NULL label |
|---|---|---|
| `state` | `מצב <n>` | `ללא מצב` |
| `urgency` | `דחיפות <n>` | `ללא דחיפות` |
| `priority` | `עדיפות <n>` | `ללא עדיפות` |

`<n>` is the integer rendered exactly as stored, including a negative sign.
Worked examples, which are the contract and not illustrations:

| Value | `state` | `urgency` | `priority` |
|---|---|---|---|
| `-5` | `מצב -5` | `דחיפות -5` | `עדיפות -5` |
| `1` | `מצב 1` | `דחיפות 1` | `עדיפות 1` |
| `2` | `מצב 2` | `דחיפות 2` | `עדיפות 2` |
| `4` | `מצב 4` | `דחיפות 4` | `עדיפות 4` |
| `99` | `מצב 99` | `דחיפות 99` | `עדיפות 99` |
| `2147483647` | `מצב 2147483647` | `דחיפות 2147483647` | `עדיפות 2147483647` |
| `NULL` | `ללא מצב` | `ללא דחיפות` | `ללא עדיפות` |

**The sampled state values are never promoted to labels.** `-5` renders as
`מצב -5`, **not** `Pending`; `1` renders as `מצב 1`, **not** `Open`; `2`
renders as `מצב 2`, **not** `Work in Progress`. Translating those sampled
strings into Hebrew is the same violation and is equally forbidden — the
objection is to the authority of the mapping, not to its language.

**The label names the field and the value. It asserts nothing else.**
`דחיפות 1` means "the source recorded urgency 1", not "urgent". No value maps
to `Critical`, `High`, `Medium`, `Low` or any Hebrew equivalent, and no
rendering may imply that a lower number is more severe than a higher one.

**Ordering is presentation-only.** Non-NULL values sort numerically ascending
and NULL sorts structurally last (§11.4). That is a stable reading order, not a
claim that the sequence is a severity ramp or a lifecycle.

### 11.4 NULL ordering — structural, never a sentinel

`CV-14-002`. NULL sorts last through `ORDER BY <column> ASC NULLS LAST`, in
SQL.

**No finite numeric sentinel may be used.** The source type is PostgreSQL
`INTEGER` (SQLAlchemy `Integer`), whose domain is the complete signed 32-bit
range **−2147483648 through 2147483647**. It is bounded — but every value in
that range is a legal source value, so any sentinel chosen from inside it can
collide with a real one. `2147483647` is not a safe sentinel; it is the largest
priority the source may legitimately carry. Ordering must therefore be
structural, never a magic number.

Where a response carries a `sort_order`, it is the row's **ordinal position** in
the returned sequence — a display index that cannot collide with a real value.

---

## 12. Duration metrics

**None. Phase 15 returns no duration except `age_seconds` in S2 (§14.2).**

There is no completion timestamp (§5.1), so there is no interval to average.
The implementation must not:

- treat `sys_updated_on - opened_at` as a fulfilment time;
- treat `active = false` as a completion event;
- introduce any `_db` derived duration column.

If a future phase mirrors a completion timestamp, the Phase 14 §17 contributor
rules apply unchanged: qualifying versus contributing counts, equal and inverted
intervals contributing nothing, a `null` average when nothing contributed, and
never a zero standing in for a missing measurement.

---

## 13. Trend rules

Reuse the Phase 13/14 calendar semantics through
`common.bucket_size`, `common.bucket_expression` and `common.bucket_series`,
because the business meaning is identical:

- bucketing in the **application IANA timezone**, not UTC;
- **Sunday-aligned** weeks;
- span `<= 31` days → `day`; `<= 184` days → `week`; otherwise `month`;
- **interior buckets zero-filled**, so a quiet week is a visible zero rather
  than a gap the eye interpolates across.

Phase 15's trend has **one** series on `opened_at`. A period with no requests is
an explicit empty state, not an empty chart frame (`CV-13-006`). The series
total must equal the sum of its points, and the frontend enforces that
(`CV-14-003`, §19).

---

## 14. Current-state contract

Snapshots answer "what is true right now". They are visually and semantically
separated from the range section, and **the dashboard time filter does not
change their meaning, cancel them, or refetch them** (§20).

### 14.1 S1 — Currently open by state

- **Membership: `active IS TRUE`, strictly.** Not `NOT active`, not
  `state != <closed>`. `active` is a boolean the source maintains; deciding
  openness from state numbers would require the lifecycle ordering §11.1
  forbids.
- **`active IS NULL` is unknown, not open.** It is excluded from the buckets and
  reported as its own `unknown_active_count`, so the reader can see it exists.
- Buckets carry the raw `state` integer and its §11.3 label — `מצב <n>`, or
  `ללא מצב` when the state is NULL.
- `total_open` must equal the sum of the bucket counts.

### 14.2 S2 — Oldest currently open requests

- **Population:** `active IS TRUE` **and** `opened_at IS NOT NULL` **and**
  `opened_at <= captured_at`.
- **Age formula — one authority, stated once (`CV-14-006`):**

  ```
  age_seconds = captured_at - opened_at
  ```

  where `captured_at` is the endpoint's own database-side
  `statement_timestamp()`. Not `now()`, not the browser clock, not a Python
  timestamp.
- **Excluded and counted, never clamped:** `opened_at IS NULL` →
  `missing_opened_at_count`; `opened_at > captured_at` →
  `invalid_future_opened_at_count`. A future opening is invalid source data;
  clamping its age to zero would present a data fault as a brand-new request.
- **Ordering: `opened_at ASC, sys_id ASC`** — the tie-break is required, not
  decorative. Without it the "oldest ten" can reshuffle between two identical
  requests.
- **Bounded:** default 10, maximum 50, clamped server-side.
- Team names resolve through the §10 four-state rule.

### 14.3 One coherent snapshot statement — `CV-14-001`

**Each snapshot endpoint must derive every authoritative fact in its response
from one SQL statement.** At READ COMMITTED, reading the clock in one statement
and the rows in another lets a commit land between them, leaving `captured_at`
timestamping a database state the response never reflected. The numbers still
look reasonable and nothing in the payload reveals it.

Phase 14's design is the reference and is expected to transfer directly:

- `/open` — a `capture` CTE supplying `statement_timestamp()`, cross-joined to a
  totals CTE and **outer**-joined to the state buckets, so a database with no
  open requests still returns the capture instant and the unknown count rather
  than no rows.
- `/open/oldest` — one `capture` CTE feeding the eligibility predicate, every
  row's `age_seconds`, and both exclusion counts. Team names resolve in the same
  statement through a lateral that aggregates the **distinct** active display
  names claiming each group; aggregating before joining is what stops a
  duplicate mapping multiplying a request into the list.

Copy the *guarantee*, and only copy the SQL where the guarantee needs it.

**The two snapshots are still two separate reads.** Each is internally coherent;
their `captured_at` values will differ by milliseconds and are permitted to
differ by more. No test may assert equality between them.

---

## 15. API surface

**Exactly seven endpoints** under `/api/analytics/requests`. All `GET`, all
read-only. Five serve the range metrics R1–R5; two serve the snapshots S1 and
S2.

The surface is derived from the accepted metrics, not copied from Phase 14:
four Phase 14 metrics (resolved count, resolution duration, the resolved trend
series and the resolved axis) have no Request analogue and were dropped, and
urgency was added. An endpoint exists here only because a supported metric needs
one — **no endpoint exists for a deferred metric.**

| Route | Kind | Query parameters | Response model |
|---|---|---|---|
| `/api/analytics/requests/summary` | range | `from`, `to`, `timezone` | `RequestSummaryResponse` |
| `/api/analytics/requests/by-team` | range | `from`, `to`, `timezone` | `RequestTeamResponse` |
| `/api/analytics/requests/by-urgency` | range | `from`, `to`, `timezone` | `RequestUrgencyResponse` |
| `/api/analytics/requests/by-priority` | range | `from`, `to`, `timezone` | `RequestPriorityResponse` |
| `/api/analytics/requests/trend` | range | `from`, `to`, `timezone` | `RequestTrendResponse` |
| `/api/analytics/requests/open` | snapshot | **none** | `OpenRequestsResponse` |
| `/api/analytics/requests/open/oldest` | snapshot | **`limit` only** | `OldestOpenRequestsResponse` |

**Total: exactly 7 routes**, one per row above — five range, two snapshot.
The exact-surface test in §23.2 asserts this set and its size, so the surface
cannot drift silently.

### 15.1 Snapshot parameters are rejected, not ignored — `CV-14-005`

FastAPI ignores undeclared query parameters. Leaving `from`/`to`/`timezone` off
a snapshot handler removes them from OpenAPI while still answering `200` on the
wire, so a caller passing a range would get unfiltered current state back and
every reason to believe the filter applied.

Reuse the Phase 14 `only_query_params(...)` dependency:

- `/open` → `only_query_params()` — rejects **every** query parameter,
  including `limit`;
- `/open/oldest` → `only_query_params("limit")`.

Anything else raises `RequestValidationError` → **422**. The rejection message
for a range parameter must explain that the endpoint returns current state.

**Tests must assert HTTP status codes on the wire, not OpenAPI declarations.**

---

## 16. Typed response schemas

`app/schemas/request_analytics.py`. Pydantic models throughout — **no
`dict[str, Any]` response contract anywhere.**

```python
RequestTimeAxis  = Literal["opened"]
RequestAxisField = Literal["opened_at"]

class AxisMetadata(BaseModel):
    time_axis:  RequestTimeAxis  = "opened"
    axis_field: RequestAxisField = "opened_at"

class RequestSummaryResponse(BaseModel):
    applied_range: AppliedRange
    time_axis:  RequestTimeAxis  = "opened"
    axis_field: RequestAxisField = "opened_at"
    opened_count: int

class RequestTeamBucket(BaseModel):
    team_id:        str | None      # assignment_group sys_id; null when unassigned
    team_name:      str | None      # local display name, only when mapped
    mapping_status: MappingStatus   # mapped | unmapped | ambiguous | none
    count:          int

class RequestTeamResponse(BaseModel):
    applied_range: AppliedRange
    time_axis:  RequestTimeAxis  = "opened"
    axis_field: RequestAxisField = "opened_at"
    teams: list[RequestTeamBucket]
    total: int

class UrgencyBucket(BaseModel):
    # value: the raw nullable source integer - the grouping identity.
    urgency:    int | None
    # label: the deterministic neutral display text of §11.3 -
    #        f"דחיפות {urgency}", or "ללא דחיפות" when urgency is None.
    #        Never a sampled or invented severity name.
    label:      str
    sort_order: int          # ordinal display position only; carries no severity
    count:      int

class PriorityBucket(BaseModel):
    # value: the raw nullable source integer - the grouping identity.
    priority:   int | None
    # label: §11.3 - f"עדיפות {priority}", or "ללא עדיפות" when None.
    label:      str
    sort_order: int
    count:      int

class TrendPoint(BaseModel):
    bucket_start: str        # inclusive, aware ISO-8601
    opened:       int

class TrendSeries(BaseModel):
    key:   Literal["opened"]
    label: str
    axis:  AxisMetadata
    total: int

class RequestTrendResponse(BaseModel):
    applied_range: AppliedRange
    bucket:   Literal["day", "week", "month"]
    timezone: str
    points: list[TrendPoint]
    series: list[TrendSeries]     # exactly one

# --- snapshots: captured_at, and deliberately NO applied_range -------------

class StateBucket(BaseModel):
    # value: the raw nullable source integer - the grouping identity.
    state: int | None
    # label: §11.3 - f"מצב {state}", or "ללא מצב" when state is None.
    #        Never "Pending" / "Open" / "Work in Progress" or a translation
    #        of them; those came from samples, not choice metadata.
    label: str
    count: int

class OpenRequestsResponse(BaseModel):
    captured_at: str
    states: list[StateBucket]
    total_open: int
    unknown_active_count: int

class OldestOpenRequest(BaseModel):
    sys_id: str
    number: str | None
    short_description: str | None
    team_id: str | None
    team_name: str | None
    mapping_status: MappingStatus
    opened_at: str
    age_seconds: float

class OldestOpenRequestsResponse(BaseModel):
    captured_at: str
    requests: list[OldestOpenRequest]
    missing_opened_at_count: int
    invalid_future_opened_at_count: int
```

**Snapshot responses carry `captured_at` and no `applied_range`.** The schema
itself must make it impossible for a snapshot to claim a range it never applied.

---

## 17. SQL and service architecture

New module `app/services/analytics/request_activity.py`, beside
`change_activity.py` and `incident_activity.py`. It imports shared helpers from
`common.py` and **adds nothing to `common.py`** unless §10's five preservation
conditions all hold and the change is the minimum that preserves every caller.

Binding rules:

- **PostgreSQL aggregates; the browser never receives rows to add up.**
- **SELECT-only.** No `INSERT`, `UPDATE`, `DELETE`, `MERGE` or DDL in any
  analytics path, asserted against compiled SQL (§25).
- Half-open `>= from` / `< to` written once via `TimeRange.applies_to`.
- Aggregate first, resolve display labels afterwards (§10).
- One statement per snapshot (§14.3).
- `ORDER BY` is repeated on the **outer** select wherever a CTE feeds one; a
  CTE's internal ordering is not guaranteed to survive into the enclosing
  select (`CV-14-007`, and §25 tests the outer clause specifically).

---

## 18. Frontend

`/statistics/requests` only. `routes.ts` flips that entry's `implemented` to
`true`; `/statistics/problems` stays a placeholder pointing at Phase 16. The
Phase 12 shell, navigation and shared time filter are reused unchanged.

New files, mirroring the incidents feature layout:

```
frontend/src/types/requests.ts
frontend/src/api/requests.ts
frontend/src/api/requestValidate.ts
frontend/src/features/requests/charts.tsx
frontend/src/features/requests/formatting.ts
frontend/src/pages/RequestsPage.tsx
```

### 18.1 Page structure

**Range section** — heading `בטווח הזמן שנבחר`, subtitle stating the axis
(`לפי מועד פתיחת הבקשה`):

| Panel | Hebrew title |
|---|---|
| R1 | `בקשות שנפתחו` |
| R2 | `בקשות שנפתחו, לפי צוות` |
| R3 | `בקשות שנפתחו, לפי דחיפות` |
| R4 | `בקשות שנפתחו, לפי עדיפות` |
| R5 | `מגמת פתיחת בקשות` |

**Current-state section** — heading `מצב נוכחי`, with the standing note
`נתוני מצב נוכחי. אינם מושפעים מטווח הזמן שנבחר.`:

| Panel | Hebrew title |
|---|---|
| S1 | `בקשות פתוחות, לפי מצב` |
| S2 | `הבקשות הפתוחות הוותיקות ביותר` |

R3's panel must carry a subtitle making its claim exact — it reports how the
intake was marked, and asserts nothing about whether any marking was correct.

### 18.2 Panel states

Reuse the shared `Panel`. Loading, empty and error render **instead of** the
chart, never behind it, and four states stay distinguishable:

- pending — `טוען…`, never a zero;
- success with data;
- success but empty — the truthful empty message;
- failure — error text plus a working `נסה שוב` calling `refetch()`.

**A failed request must never render like a period with no requests**
(`CV-13-004`).

### 18.3 Data-quality counts stay visible — `CV-14-004`

Emptiness is decided on the page, not by the panel:

- S1 is empty only when there are no state buckets **and**
  `unknown_active_count` is zero;
- S2 is empty only when nothing is ranked **and** both exclusion counts are
  zero.

When the collection is empty but a count is not, the panel renders its children
so the count stays visible, with an inner message that does not claim no open
requests exist.

### 18.4 Accessibility

Every chart ships its exact values as a real `<table>` with a caption
(`CV-13-005`). Wide content scrolls inside its own container; the page body
never scrolls horizontally.

---

## 19. Runtime response validation — `CV-14-003`

`requestValidate.ts`, applied in the query function **before the response is
cached**. TypeScript is erased at build time, and a malformed payload
discovered during render throws inside React and unmounts the page
(`CV-13-008`).

**Shape alone is not enough.** Validate the invariants the contract asserts:

Per value:

- counts are non-negative **integers** (`1.5` and `-1` are both numbers and
  neither is a count);
- timestamps are timezone-**aware** ISO-8601 — `Date.parse` alone accepts a
  naive string, which is ambiguous by exactly the offset it omits;
- `age_seconds` is finite and non-negative, because eligibility already excluded
  future openings;
- `mapping_status` is one of the four states;
- `bucket` is one of `day` / `week` / `month`.

Across fields, where two halves of one response can disagree while each half
looks ordinary:

- the envelope axis is exactly `opened` / `opened_at` on every range response —
  a crossed pair is rejected;
- the trend carries **exactly one** series, keyed `opened`;
- **the trend series total equals the sum of its points**, checked explicitly.
  The page decides emptiness from the total, so an understated total renders as
  "nothing happened in this range" — a confident, specific and false statement a
  reader cannot distinguish from a genuinely quiet period;
- **grouped bucket counts sum to exactly the reported `total`** for R2, R3 and
  R4 — `SUM(bucket.count) === total`. Both directions are rejected: an
  understated sum (`< total`) means buckets were silently dropped and a chart
  would under-report a real population; an overstated sum (`> total`) means rows
  were double-counted. The validator **must not repair either** — no synthetic
  "missing" bucket, no recomputing `total` in React. A mismatch fails that
  panel's query;
- state counts sum exactly to `total_open`;
- no listed request opened after its own `captured_at`.

**Nothing is repaired.** No `Math.abs`, no coercing a missing value to zero, no
substituting a computed sum for a declared total. A malformed response **fails
its own query** and becomes that panel's error state; every other panel keeps
working.

---

## 20. Query keys, cancellation and freshness

- **Range** keys include the normalised range (`toQuery(range)`), so a range
  change is a different cache entry and an in-flight response for the old window
  can never be committed as the new one. `enabled: range !== null`.
- **Snapshot keys contain no range at all** — not the raw selection, not the
  normalised form, not the timezone. Changing the filter must not change a
  snapshot key, cancel a snapshot request, or trigger a snapshot refetch. A
  snapshot that moved with the date filter would be indistinguishable from a
  range metric. Snapshot queries are always enabled.
- Every query forwards the TanStack `AbortSignal`.
- **Inherit the application defaults** (`retry: 1`,
  `refetchOnWindowFocus: false`, `staleTime: 10_000`). Phase 15 adds no
  `refetchInterval`; a dashboard that silently re-queries forever is a load
  source nobody asked for.

---

## 21. Performance and index policy

Likely query paths, and what each does with the existing indexes:

| Path | Predicate | Grouping | Existing index |
|---|---|---|---|
| R1/R5 | `opened_at` range | — / bucket | `ix_sc_req_item_opened_at` |
| R2 | `opened_at` range | `assignment_group` | filter indexed; **group column unindexed** |
| R3 | `opened_at` range | `urgency` | filter indexed; group column unindexed |
| R4 | `opened_at` range | `priority` | filter indexed; `ix_sc_req_item_priority` |
| S1 | `active IS TRUE` | `state` | none on `active`; `ix_sc_req_item_state` |
| S2 | `active IS TRUE`, `opened_at` ordered | — | `ix_sc_req_item_opened_at` |

**Three candidate indexes — candidates only. No migration is authorised, and
none of these may be created outside a benchmark scratch database.** The exact
key and predicate are specified here so the implementation session does not have
to invent an index design.

#### Candidate A — R2 team grouping

```sql
CREATE INDEX <scratch_name>
ON sc_req_item (assignment_group);
```

The one structural gap against `incident`, which carries the equivalent.
**Purpose:** does it materially help R2's grouping and aggregation?

Note explicitly that R2 has **no filtering predicate on `assignment_group`** —
it *groups* on the column while the range predicate is served by
`ix_sc_req_item_opened_at`. Expected benefit is therefore low, and Phase 14
measured this exact shape as slower at 500,000 rows. **That expectation is not a
decision. Measurement decides.**

#### Candidate B — S1 current open by state

```sql
CREATE INDEX <scratch_name>
ON sc_req_item (state)
WHERE active IS TRUE;
```

Key `state`, partial on `active IS TRUE`. **Purpose:** the S1 population —
currently open rows grouped by raw state.

#### Candidate C — S2 oldest current open

```sql
CREATE INDEX <scratch_name>
ON sc_req_item (opened_at, sys_id)
WHERE active IS TRUE
  AND opened_at IS NOT NULL;
```

Keys `(opened_at, sys_id)`, partial on `active IS TRUE AND opened_at IS NOT
NULL`. **Purpose:** the eligible and ranked branch of S2 —
`active IS TRUE`, `opened_at` non-null, `opened_at <= captured_at`,
`ORDER BY opened_at ASC, sys_id ASC`, `LIMIT n`.

**This candidate is not claimed to optimise the whole S2 response.** S2 is one
statement that also produces the missing and future quality counts, and those
branches scan independently of this index. **Benchmark the actual final S2
statement**, not the ranked branch in isolation — do not infer a benefit merely
because the ranked branch can use the index.

#### Benchmark process — binding

**Each candidate is its own complete experiment.** Never create A, B and C
together and attribute an improvement to one of them - and never reuse one
global baseline across all three, which compares each against a different cache
state and calls the difference an index effect. For each candidate, in order:

1. measure a **fresh baseline**, immediately before this candidate, with no
   candidate index present - **repeated**, not once;
2. create only that candidate;
3. `ANALYZE`;
4. repeat the measurement the same number of times;
5. capture `EXPLAIN (ANALYZE, BUFFERS)` for both states, and record whether the
   candidate index actually appears in the target plan;
6. drop the candidate before moving to the next.

**Report distributions, not single numbers.** Every comparison prints the
individual runs and their median for both the target endpoint and the whole
page, because at these scales one timing cannot separate noise from an effect.
`--repeats` defaults to **5**.

At corpora of **5k / 100k / 500k**, using the actual (or exactly equivalent)
final Phase 15 service SQL, via `scripts/benchmark_request_analytics.py`.

The benchmark's statement filter must accept statements beginning with **both
`SELECT` and `WITH`** — Phase 14's briefly reported the snapshot endpoints as
zero work because it matched `SELECT` only.

**Migration policy: no Phase 15 migration unless material, reproducible
evidence at 500,000 rows justifies it.** If no candidate is justified, there is
**no Phase 15 migration**. If exactly one is justified, only that index-only
migration may be proposed. If more than one independently shows material
benefit, each needs its own evidence — a shared measurement justifies nothing. `sc_req_item` is written continuously
by the ServiceNow synchronisation, so an index is a write cost on every upsert
forever. A marginal win at one corpus size that inverts at another is not
evidence. **Absent that evidence, `alembic/` is untouched and the Alembic head
stays `0012_ai_conversations`.** Any permitted migration is index-only — never a
column, table or constraint.

---

## 22. Read-only and cross-phase boundaries

- **ServiceNow is strictly read-only.** No write-back, ever.
- **No AI, LLM, RAG, embeddings, search index, classification, or WhatsApp
  correlation** in any Phase 15 analytics path.
- **No Phase 10/11-owned table** may be queried: `search_index_generations`,
  `search_documents`, `search_chunks`, `ai_conversations`, `ai_messages`,
  `ai_message_sources`. The guard set is derived from the model classes so it
  cannot fall behind them (`CV-13-012`).
- **Rendering the page must not mutate derived state** — no classification is
  triggered.
- Analytics SQL stays **SELECT-only**.

---

## 23. Test matrix

No target count. Every row below must be able to fail for the right reason.
**PostgreSQL integration tests are required for SQL semantics** and must
genuinely execute with `TEST_DATABASE_URL` configured — zero skips.

### 23.1 Integration — `backend/tests/schema/test_request_analytics.py`

| Area | Fixtures that must distinguish |
|---|---|
| Axis authority | a row whose `opened_at` is inside the window but whose `sys_updated_on` and `sys_created_on` are outside, and the inverse. A query on the wrong column returns a different number. |
| **Range metrics ignore current state** | three rows sharing a qualifying `opened_at`: **A** `active = TRUE`, **B** `active = FALSE`, **C** `active = NULL`, with state values chosen to tempt a "closed/canceled" filter. **All three must count in R1, R2, R3, R4 and R5.** Whether a request is open *now* cannot erase the historical fact that it opened in the range. The fixture must fail if `active IS TRUE`, `active IS NOT FALSE`, or any hardcoded current-state list is added to a range query. |
| Half-open range | rows exactly at `from` (**included**) and exactly at `to` (**excluded**). |
| Timezone | the same instant bucketed in two zones landing in different local days. |
| Sunday weeks | a Sunday boundary; a Monday-aligned implementation fails. |
| Bucket sizing | spans of 31, 32, 184 and 185 days. |
| Zero-fill | an interior bucket with no rows appearing as `0`. |
| NULL `opened_at` | absent from every range metric, and **not** reported as a range exclusion. |
| R2 grouping | NULL group → `none`; unmatched group → `unmapped`; one team → `mapped`; two active teams, same name → `mapped` with the shared name; two active teams, differing names → `ambiguous` with **no** name. |
| R2 row multiplication | two `teams` rows on one group must **not** double any count. |
| R3/R4 NULL ordering | `[10, NULL, 2_000_000_000, 1]` → `1, 10, 2_000_000_000, NULL`; and `2_147_483_647` still sorts before NULL. |
| R3/R4 `sort_order` | an ordinal display index, never the source value. |
| R5 totals | the series total equals the sum of its points. |
| S1 membership | `active IS TRUE` only; `active IS NULL` excluded **and** counted in `unknown_active_count`; `total_open` equals the bucket sum. |
| S1 unknown states | a state integer outside the sampled set survives as `מצב <n>` rather than being dropped. |
| **Sampled labels never become authority** | rows with state `-5`, `1` and `2` — the three values discovery sampled — must render as `מצב -5`, `מצב 1`, `מצב 2`. The response must contain none of `Pending`, `Open`, `Work in Progress`, nor a Hebrew translation of them. This is the fixture that keeps *sample observation* separate from *authoritative choice metadata*. |
| **Neutral labels across fields** | `state`, `urgency` and `priority` labels follow §11.3 exactly, including a negative value and NULL: `מצב -5`, `ללא מצב`, `דחיפות 3`, `ללא דחיפות`, `עדיפות 4`, `ללא עדיפות`. |
| **Grouped totals are exact** | for R2, R3 and R4 the bucket counts sum to exactly `total`, with NULL buckets present — proved on a fixture where a NULL group, a NULL urgency and a NULL priority all occur. |
| S2 eligibility | NULL `opened_at` counted as missing; future `opened_at` counted as invalid, **never clamped**. |
| S2 age | `age_seconds` derived from the statement's own capture instant. |
| S2 tie-break | identical `opened_at` values, **inserted in descending `sys_id` order**, must come back ascending — inserting them pre-sorted would let storage order supply the right answer and the test would pass without the tie-break. |
| S2 bound | `limit` clamped to 1…50. |

### 23.2 Contract — `backend/tests/api/test_request_analytics_api.py`

| Area | Assertion |
|---|---|
| Exact surface | precisely the 7 routes of §15; all `GET`-only; no route for a deferred metric. |
| Range contract | each range endpoint takes `from`/`to`/`timezone`; a reversed range is `422`. |
| Snapshot parameters | `/open` returns **200** bare and **422** for `from`, `to`, `timezone`, `limit`, `foo`; `/open/oldest` returns **200** bare and with `limit`, **422** for `from`, `timezone`, `foo`. Asserted on the **wire**, not from OpenAPI. |
| One statement | each snapshot endpoint issues **exactly one** statement. |
| No bare clock read | no statement is `SELECT statement_timestamp() AS …`. |
| **Outer ordering** | the **top-level** `Select` for `/open/oldest` orders by `opened_at ASC, sys_id ASC`, verified by inspecting the statement object's own order-by clauses and the relation they name — **not** by a regex over compiled SQL, which matches the inner CTE's clause first (`CV-14-007`). A separate test asserts the bounded CTE keeps its own ordering; the two protect different things. |
| NULL-last is structural | compiled SQL contains `NULLS LAST`; no finite sentinel token survives in the service source. |
| SELECT-only | compiled SQL contains no write verb; the service module calls no `insert`/`update`/`delete`. |
| Phase 10/11 isolation | no Phase 15 statement references any AI-owned table; the owned set is derived from the model classes. |
| Axis envelope | every range response carries exactly `opened` / `opened_at`. |
| Snapshot schema | snapshot responses carry `captured_at` and **no** `applied_range`. |
| Phase 16 boundary | no `/api/analytics/problems` route exists; the analytics surface is exactly changes, incidents and requests. |
| Phase 13/14 untouched | the change and incident surfaces still have their existing routes. |

### 23.3 Frontend — `frontend/tests/RequestsPage.test.tsx`

Panels; loading/error/empty/success; a working retry; one malformed response
failing exactly one panel while the others still render; accessible value
tables; snapshot queries unaffected by a filter change; and the §19 semantic
cases — negative and fractional counts, a crossed axis pair, a duplicate or
missing trend series, an unsupported bucket, a naive timestamp, a negative age,
state counts disagreeing with `total_open`, and **a trend total disagreeing with
its points**, which must not render as an empty success.

**Grouped-total equality, per grouped endpoint.** For each of `by-team`,
`by-urgency` and `by-priority`, three cases:

| Case | Response | Expected |
|---|---|---|
| understated | `total: 5`, bucket sum `4` | **panel error** |
| overstated | `total: 5`, bucket sum `6` | **panel error** |
| exact | `total: 5`, bucket sum `5` | **renders** |

The failing cases must not render as a repaired chart, a synthesised remainder
bucket, or a `total` recomputed in the browser.

### 23.4 Lifecycle guards

Extend the existing documentation guards for Phase 15 following the Phase 14
closure lesson: **each guard asserts the specific phase it claims to guard**,
anchored to that phase number within one sentence. A Phase 15 claim must never
be satisfied by Phase 16's wording, and vice versa.

---

## 24. Mutation strategy

A test that cannot fail is not evidence. Before Phase 15 is submitted, apply
each mutation, confirm the named test fails, and restore. **Leave no mutation
code in the repository.**

| # | Mutation | Must be caught by |
|---|---|---|
| 1 | axis → `sys_updated_on` | axis-authority fixture |
| 2 | axis → `sys_created_on` | axis-authority fixture |
| 3 | `<= to` instead of `< to` | boundary fixture |
| 4 | UTC bucketing instead of application timezone | timezone fixture |
| 5 | Monday-aligned weeks | Sunday fixture |
| 6 | join `teams` before aggregating | row-multiplication fixture |
| 7 | ambiguous group resolved by lowest `teams.id` | ambiguity fixture |
| 8 | NULL ordering via a finite sentinel | max-integer fixture |
| 9 | `sort_order` = the source value | ordinal fixture |
| 10 | S1 membership via `NOT active` | `active IS NULL` fixture |
| 11 | `unknown_active_count` dropped | S1 count fixture |
| 12 | future `opened_at` clamped to zero age | S2 invalid-future fixture |
| 13 | S2 tie-break removed | descending-insertion fixture |
| 14 | snapshot capture split into its own statement | one-statement test |
| 15 | **outer `ORDER BY` removed, inner CTE ordering left intact** | outer-ordering test |
| 16 | `only_query_params` removed or widened | wire-level 422 tests |
| 17 | trend total/point consistency check removed | malformed-trend test |
| 18 | frontend count check accepts negatives or fractions | semantic validation test |
| 19 | **`active IS TRUE` added to any range query (R1–R5)** | active TRUE/FALSE/NULL range fixture |
| 20 | **a hardcoded current-state list added as a range filter** | same fixture, with the tempting state values |
| 21 | **a sampled state label map introduced** — `-5 → Pending`, `1 → Open`, `2 → Work in Progress` | sampled-labels-stay-neutral fixture |
| 22 | the same map introduced as Hebrew translations of the sampled labels | same fixture |
| 23 | grouped-total check weakened from `==` to `<=` | understated grouped-response test |
| 24 | grouped-total check weakened from `==` to `>=` | overstated grouped-response test |
| 25 | a synthetic remainder bucket, or `total` recomputed in React, to hide a grouped mismatch | both grouped-response tests |
| 26 | `state` / `urgency` / `priority` NULL label replaced by `0` or an empty string | neutral-label fixture |

Three of these earn their place from specific history:

- **15** is the one Phase 14 initially missed: the naive regex test matched the
  inner CTE's `ORDER BY` and passed while the outer clause was gone.
- **19 and 20** protect the range/current-state boundary. Filtering intake by
  what is open *now* is an easy and invisible error: the numbers stay plausible
  and simply under-report, because a request that opened in the range and has
  since closed did still open in the range.
- **21 and 22** protect the distinction this whole plan rests on — a sample
  observation is not authoritative choice metadata — and 22 exists because
  translating the sampled strings is the same violation wearing different words.

**The list may grow. It must not be trimmed to preserve its length**: the count
is an artifact, and a mutation that a real implementation could plausibly make
belongs here whatever the total becomes.

---

## 25. Verification commands

```bash
# Backend
cd backend
python -m ruff check .
python -m ruff format --check .
python -m pytest -p no:randomly -q                  # fixed order
python -m pytest -q                                  # randomized (pytest-randomly)
python -m pytest -m integration -q                   # must execute, zero skips
python -m pytest -q tests/schema/test_change_analytics.py tests/api/test_analytics_api.py   # Phase 13
python -m pytest -q tests/schema/test_incident_analytics.py tests/api/test_incident_analytics_api.py  # Phase 14
python -m alembic heads && python -m alembic current && python -m alembic check

# Frontend
cd frontend
npm run test:run && npm run typecheck && npm run lint
npm run format:check && npm run build && npm run check:offline

# Repository
git diff --check
```

`TEST_DATABASE_URL` must be configured so the PostgreSQL suites genuinely run.
Phase 13 and Phase 14 counts must be **unchanged**.

---

## 26. Implementation stop conditions

Stop and report rather than improvising if any of these occur:

- a required Phase 15 field turns out not to exist in the mirror;
- a shared helper cannot be reused without changing Phase 13 or Phase 14
  behaviour;
- an accepted Phase 13 or Phase 14 expected value would have to change;
- a metric cannot be computed truthfully from the accepted mirror;
- the PostgreSQL integration suite cannot execute;
- a migration appears necessary for anything other than a benchmark-justified
  index.

**Data authority wins over feature count.** A deferred panel with a stated
reason is a better outcome than a rendered panel that is quietly wrong.

---

## 27. Phase 16 boundary

Phase 16 — Problem Dashboard — is **not started** by this phase. Phase 15 adds
no `/api/analytics/problems` route, no problem service, no problem page, and no
problem test. `/statistics/problems` remains a placeholder naming Phase 16.
Phase 15 introduces no WhatsApp correlation, which is Phase 16 material.

---

## 28. Helper preservation summary

| Helper | Decision |
|---|---|
| `team_resolution`, `resolve_team`, `TeamMapping`, `MAPPING_*` | reuse verbatim |
| `bucket_size`, `bucket_expression`, `bucket_series` | reuse verbatim |
| `Average`, `build_average` | **not used** — Phase 15 has no duration metric |
| `TimeRange`, `TimeRangeDep`, `AppliedRange` | reuse verbatim |
| `only_query_params` | reuse; extract from the incident route module only if the extraction changes no behaviour |
| `Panel`, shell, navigation, time filter | reuse verbatim |

**Preservation is the default. No cosmetic refactoring.** Duplication is cheap;
destabilising a FINAL phase is not.

---

## 29. Final acceptance checklist

- [ ] Every metric traces to a stated source column, population, axis, null rule and unit
- [ ] `opened_at` is the only business axis; `sys_updated_on` and `sys_created_on` are used for neither
- [ ] Deferred metrics have no endpoint, no panel and no schema field
- [ ] No invented state, urgency or priority label; raw integers survive
- [ ] NULL ordering is structural; no finite sentinel anywhere
- [ ] Four-state team mapping reused unchanged; aggregate-then-resolve
- [ ] Each snapshot answers from one coherent statement with one capture clock
- [ ] `age_seconds = captured_at - opened_at`, documented once
- [ ] Snapshot endpoints reject undeclared parameters with 422, tested on the wire
- [ ] Exclusion and unknown counts stay visible when a collection is empty
- [ ] Outer `ORDER BY` protected by a test that cannot match an inner CTE
- [ ] Runtime validation enforces cross-field consistency; nothing is repaired
- [ ] Trend series total equals the sum of its points, enforced client-side
- [ ] Snapshot query keys carry no range
- [ ] Every chart has an accessible exact-value table
- [ ] SELECT-only; no Phase 10/11 table; no AI dependency; ServiceNow read-only
- [ ] Index decision is benchmark-driven; no migration without 500k evidence
- [ ] Phase 13 and Phase 14 suites unchanged and green
- [ ] Lifecycle guards assert the specific phase they name
- [ ] Phase 16 not started
