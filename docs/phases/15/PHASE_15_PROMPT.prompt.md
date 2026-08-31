# CloudVision — Phase 15 Implementation Prompt

**Do not execute this prompt until an independent Codex review has accepted the
Phase 15 planning package.** It is the instruction set for the implementation
session that follows acceptance, not for the planning session that wrote it.

The binding specification is
[`PHASE_15_PROMPT.implementation.md`](PHASE_15_PROMPT.implementation.md). Where
this prompt summarises, that document governs. **There is exactly one binding
Phase 15 scope**, and it is the R1–R5 and S1–S2 set below.

---

## Repository gate

Run first:

```bash
git rev-parse --show-toplevel
git branch --show-current
git rev-parse HEAD
git rev-parse origin/main
git log -3 --oneline
git status -sb
git status --short
git diff --check
```

Require the CloudVision repository, branch `main`, `HEAD == origin/main`, a
clean working tree, Phases 01–14 FINAL, and the accepted Phase 15 planning
package committed. Confirm `alembic heads` and `alembic current` are both
`0012_ai_conversations` and `alembic check` reports no new operations.

**STOP** if any of that differs. Do not clean, reset, stash, restore, amend or
rebase.

---

## What you are building

The Hebrew RTL **Request Dashboard** at `/statistics/requests`, from the
mirrored `sc_req_item` table, plus the read-only analytics endpoints it needs.

Replace **only** that placeholder. `/statistics/problems` stays a placeholder
naming Phase 16.

---

## Data-authority rules — binding

1. **`opened_at` is the only business event timestamp.** Never use
   `sys_updated_on` (the sync watermark) or `sys_created_on` as a business axis.
2. **There is no completion timestamp on `sc_req_item`.** No fulfilment
   duration, no completion throughput, no closure count. Do not derive one from
   `sys_updated_on` or from `active = false`.
3. **There is no request state history.** Only the current mirrored row exists.
   Never reconstruct transitions from `sys_updated_on`, current `state` or
   `active`.
4. **No source-derived state, urgency or priority labels.** Discovery recorded
   request state choices with `source: "sample"` — three partial values, not
   choice metadata. The identity is the raw nullable integer, and the display
   label is the fixed neutral function in §11.3 of the contract:

   | Field | Non-NULL | NULL |
   |---|---|---|
   | `state` | `מצב <n>` | `ללא מצב` |
   | `urgency` | `דחיפות <n>` | `ללא דחיפות` |
   | `priority` | `עדיפות <n>` | `ללא עדיפות` |

   So `-5` renders `מצב -5`, `1` renders `מצב 1`, `2` renders `מצב 2` — **never**
   `Pending`, `Open`, `Work in Progress`, nor Hebrew translations of them.
   Backend and frontend must produce the identical label; neither invents one.
   Unknown values survive; NULL is represented truthfully.
5. **No severity semantics.** `priority` and `urgency` are numbers. The label
   names the field and value only — `דחיפות 1` means "the source recorded
   urgency 1", not "urgent". No mapping to `Critical` / `High` / `Medium` /
   `Low` or Hebrew equivalents, and nothing may imply a lower number is worse.
6. **NULL sorts last structurally** (`ORDER BY col ASC NULLS LAST`). No finite
   numeric sentinel. The source type is PostgreSQL `INTEGER`, whose domain is
   the complete signed 32-bit range **−2147483648 through 2147483647**; every
   value in it is a legal source value, so any in-domain sentinel can collide
   with a real one. `2147483647` is a legitimate priority, not a safe sentinel.
7. **Raw sys_ids are not display names.** `cat_item`, `company`,
   `requested_for`, `opened_by` and `assigned_to` have no local catalogue. Do
   not display them and do not invent names.
8. **ServiceNow is read-only.** No write-back of any kind.

If a metric cannot be computed truthfully from the accepted mirror, **defer it
and say so**. Data authority wins over feature count.

---

## Metrics to implement

**Range section** — all on `opened_at`, half-open `>= from` / `< to`, bucketed
in the application timezone:

- **R1** requests opened in the period
- **R2** opened by team (`assignment_group`, four-state mapping)
- **R3** opened by **urgency** (raw integer, NULL last)
- **R4** opened by **priority** (raw integer, NULL last)

R2, R3 and R4 are **exhaustive partitions of R1**: NULL is an explicit bucket
and mapping is applied after aggregation, so `SUM(bucket.count) == total`
**exactly** for each. The runtime validator rejects both an understated and an
overstated sum, and repairs neither.
- **R5** opened trend — **one** series

**Current-state section** — no time input at all:

- **S1** currently open by state, membership strictly `active IS TRUE`;
  `active IS NULL` excluded and reported as `unknown_active_count`
- **S2** oldest currently open, `age_seconds = captured_at - opened_at` where
  `captured_at` is the endpoint's own `statement_timestamp()`; missing and
  future `opened_at` excluded **and counted**, never clamped; ordered
  `opened_at ASC, sys_id ASC`; default 10, max 50

R3 reports how intake was **marked**. It asserts nothing about whether any
marking was correct — the panel subtitle must say so.

**Do not implement anything from §7 of the contract.** Priority-misuse
detection and customer-level rates are DEFERRED, with reasons recorded there.

---

## API routes

```
GET /api/analytics/requests/summary       from,to,timezone
GET /api/analytics/requests/by-team       from,to,timezone
GET /api/analytics/requests/by-urgency    from,to,timezone
GET /api/analytics/requests/by-priority   from,to,timezone
GET /api/analytics/requests/trend         from,to,timezone
GET /api/analytics/requests/open          no parameters at all
GET /api/analytics/requests/open/oldest   limit only
```

Seven routes, all `GET`. Typed Pydantic models throughout — **no
`dict[str, Any]` response contract.** Range responses carry the singular
truthful envelope `time_axis: "opened"` / `axis_field: "opened_at"`; snapshot
responses carry `captured_at` and **no** `applied_range`.

Snapshot endpoints must **reject** undeclared query parameters with `422` via
`only_query_params(...)`, not ignore them.

---

## Phase 13/14 preservation — mandatory

Reuse from `app/services/analytics/common.py` **verbatim**: `team_resolution`,
`resolve_team`, `TeamMapping`, the `MAPPING_*` constants, `bucket_size`,
`bucket_expression`, `bucket_series`. Reuse `TimeRange`, `TimeRangeDep`,
`AppliedRange`, `Panel`, the shell, navigation and time filter unchanged.

You may reuse or extract a helper **only** while all five hold:

1. no Phase 13 behaviour change;
2. no Phase 14 behaviour change;
3. no response-schema change on any existing endpoint;
4. no existing expected metric value changes;
5. the full Phase 13 and Phase 14 suites stay green.

**Preservation is the default. No cosmetic refactoring.** If Phase 13 or Phase
14 semantics would have to move, **stop and report** instead.

---

## Apply the Phase 14 findings proactively

- **CV-14-001** — each snapshot derives every authoritative fact from **one**
  SQL statement. The two snapshots remain two separate reads; never assert their
  capture instants are equal.
- **CV-14-002** — NULL ordering is structural, never a finite sentinel;
  `sort_order` is an ordinal display index.
- **CV-14-003** — runtime validation enforces cross-field consistency, not only
  shape, including **trend series total == sum of its points**. Repair nothing.
- **CV-14-004** — unknown and exclusion counts stay visible when the collection
  is empty.
- **CV-14-005** — test snapshot parameter rejection by **HTTP status on the
  wire**, not by OpenAPI declarations.
- **CV-14-006** — document exactly one age/capture formula.
- **CV-14-007** — the ordering test must protect the **final outer** select.
  Inspect the top-level `Select` object's own order-by clauses and the relation
  they name; a regex over compiled SQL matches the inner CTE first and will pass
  while the outer clause is gone. Keep a separate test for the bounded CTE's
  own ordering.
- **Closure lesson** — every lifecycle guard asserts the specific phase it
  names, anchored to that phase number. Never preserve stale documentation to
  keep an old assertion green.

---

## Frontend requirements

Panels per §18.1 of the contract, Hebrew RTL, inside the Phase 12 shell.

- Four distinguishable panel states; loading is `טוען…`, never a zero.
- A failed request must never render like a period with no requests.
- Every chart ships an accessible exact-value `<table>` with a caption.
- Runtime validation before caching; a malformed response fails **one** panel.
- Range query keys include the normalised range; **snapshot keys carry no range
  at all** and snapshot queries are always enabled.
- Forward the `AbortSignal`. Inherit the app's freshness defaults; add no
  `refetchInterval`.

---

## Tests and benchmark

Implement the §23 matrix. PostgreSQL integration tests are **required** for SQL
semantics and must genuinely execute with `TEST_DATABASE_URL` — **zero skips**.
Design each fixture so a realistic semantic mutation fails it; the S2 tie-break
fixture must insert rows in **descending** `sys_id` order.

Run the §24 mutation matrix, confirm every mutation is caught, and **leave no
mutation code behind**. Two obligations there are new and easy to overlook:

- **Range metrics ignore current state.** R1–R5 select on `opened_at` alone.
  Rows with `active` TRUE, FALSE and NULL all count when their `opened_at`
  qualifies. Adding `active IS TRUE`, or any hardcoded state list, to a range
  query must fail a test — a request that has since closed did still open in the
  range.
- **Sampled labels never become authority.** States `-5`, `1` and `2` must
  render `מצב -5`, `מצב 1`, `מצב 2`. Introducing a `Pending` / `Open` /
  `Work in Progress` map — or a Hebrew translation of it — must fail a test.

Benchmark with `scripts/benchmark_request_analytics.py` at **5k / 100k / 500k**,
`EXPLAIN (ANALYZE, BUFFERS)`. The statement filter must accept both `SELECT` and
`WITH`.

Three candidates, specified exactly in §21 of the contract, **each measured
independently** — never all created at once:

- **A** — `sc_req_item (assignment_group)`; R2 grouping, no filter predicate
- **B** — `sc_req_item (state) WHERE active IS TRUE`; S1
- **C** — `sc_req_item (opened_at, sys_id) WHERE active IS TRUE AND opened_at IS NOT NULL`; S2's ranked branch

For each: baseline → create only that index → `ANALYZE` → repeated runs →
`EXPLAIN (ANALYZE, BUFFERS)` → drop before the next. Benchmark the **actual
final S2 statement**, not the ranked branch alone; C is not claimed to optimise
the quality-count branches.

**No migration unless material, reproducible evidence at 500,000 rows justifies
it**, and then index-only, one migration per independently justified candidate.
Absent that evidence, `alembic/` is untouched.

---

## Boundaries

No AI. No LLM. No RAG. No embeddings. No search index. No classification. No
WhatsApp correlation. No Phase 10/11-owned table
(`search_index_generations`, `search_documents`, `search_chunks`,
`ai_conversations`, `ai_messages`, `ai_message_sources`). Analytics SQL stays
**SELECT-only**. Rendering the page must not mutate derived state.

**Do not start Phase 16.** No problem route, service, page or test.

---

## Verification

Run everything in §25 of the contract. Phase 13 and Phase 14 counts must be
**unchanged**. `git diff --check` must be clean.

---

## Stop conditions

**Do NOT commit. Do NOT push. Do NOT mark Phase 15 FINAL. Do NOT start Phase
16.** Leave the completed implementation **uncommitted** for independent review.

Then report: what was built, what was deferred and why, exact test counts,
mutation results, benchmark evidence and the index decision, files changed, and
confirmation of every boundary above.
