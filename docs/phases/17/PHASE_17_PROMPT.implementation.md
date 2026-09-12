# CLOUDVISION — PHASE 17 BIG PROJECT TIMELINE — IMPLEMENTATION CONTRACT

## 1. Scope / authority

This contract turns `PROJECT_SPEC.md` §14 and `PHASES.md` Phase 17 into an
implementation boundary.

It is intentionally stricter about:

- source identity;
- Big Project membership;
- WhatsApp projection scope;
- correlation;
- no-double-counting;
- deployment-safe summaries;
- explainability.

Where repository discovery contradicts a guessed filename in this document,
preserve the contract and use the actual repository path/name.

---

## 2. Prerequisite graph

Phase 17 depends on these accepted foundations:

```text
Phase 08  canonical WhatsApp messages / occurrences
   ↓
Phase 09  current projection + grouping + exact correlation
   ↓
Phase 10  searchable-document/source-field contract
   ↓
Phase 12  shell + route metadata + optional shared time contract
   ↓
ChangeForge current Change source schema
   ↓
Phase 16.1 shared team/service/link/UI stabilizations
   ↓
Phase 17 Big Project
```

Do not fork/rewrite any of those foundations.

Base commit must contain `303244f`.

---

## 3. Recommended branch

`phase-17-big-project-timeline`

Do not merge it to `main` during implementation.

---

## 4. Configuration model

### 4.1 Big Project terms

**Canonical phrase: `הפרויקט הגדול`. Approved aliases: none.**

The phrase is a product decision and belongs in application code as a single
named constant, not in per-deployment configuration. One module owns it, and
adding an approved alias means editing that constant with a failing test
attached.

Preferred semantic type:

```python
BigProjectTerms = tuple[str, ...]
```

One accessor resolves the effective term set and is the only way callers obtain
it. It is never empty:

```text
override declares terms  -> those terms
override declares none   -> (CANONICAL_PHRASE,)
```

`BIG_PROJECT_TERMS` stays as the override, defaulting to blank:

```text
BIG_PROJECT_TERMS=
```

An override replaces the canonical phrase rather than extending it. Do not
create multiple overlapping settings, and do not reintroduce a
"terms unknown" state - it cannot occur.

### 4.2 Normalization

Create one shared normalization function for membership matching.

Conceptually:

```python
normalize_term(text):
    Unicode normalize
    trim
    collapse internal whitespace
    case-fold where applicable
```

Preserve the original spelling for UI evidence if useful.

Do not remove punctuation in a way that creates false matches.

Apply the same whitespace collapse to the SQL side, so `ILIKE` and the Python
containment check answer identically for a value carrying a stray double space.
Collapsing whitespace is the only liberty permitted: the words must still appear
together, in order, as the phrase.

### 4.3 SQL matching

Always bind values as parameters.

If using `ILIKE`:

- escape `%`;
- escape `_`;
- set/verify the SQL escape character;
- tests prove literal `%`/`_` terms do not become wildcards.

For short aliases where substring matching would create obvious false positives,
use the repository's accepted token/phrase matching utility if one exists.

---

## 5. Change searchable-field authority

Do discovery first.

The Phase 10 document builder already answers which Change source fields are
searchable.

Preferred architecture:

```text
change_searchable_fields
        ↓
Phase 10 document builder
        ↓
Phase 17 project membership SQL/explainability
```

If direct reuse is technically impossible because the builder returns formatted
text rather than SQL columns:

- introduce a small shared source-field declaration;
- update both consumers to use it;
- preserve Phase 10 output byte/semantic compatibility with regression tests.

Do NOT maintain two hand-written lists that can drift.

Derived values such as:

- AI answer text;
- RAG chunk summary;
- UI labels;

must not make a Change qualify.

---

## 6. Change membership SQL

Conceptual query:

```sql
SELECT DISTINCT change_request.sys_id, ...
FROM change_request
WHERE
    normalized_field_1 matches any term
 OR normalized_field_2 matches any term
 OR ...
ORDER BY <deterministic order>
LIMIT :limit OFFSET :offset
```

`DISTINCT sys_id` / equivalent uniqueness must be enforced before pagination.

Never:

```text
match rows per term
→ LIMIT
→ deduplicate in frontend
```

because that can return short pages and unstable totals.

Return:

- `total`;
- bounded `items`;
- deterministic sort metadata if repository style uses it.

---

## 7. Cancellation semantics

Phase 17 is historical.

A cancelled Change that qualifies by project text remains in Section B.

Do not copy the Changes Top-table rule that excludes canceled rows.

UI shows source state honestly.

Tests pin this explicitly.

---

## 8. WhatsApp projection authority

The current Phase 09 projection is the only WhatsApp population for Phase 17.

Do not query all import occurrences.

Required invariants:

```text
one canonical message
× N import occurrences
= one message in Phase 17
```

and:

```text
historical deselected projection
!= current Phase 17 population
```

Use the selected successful import/version seam already present.

If the repository has no simple `current_import_id` column, call the accepted
projection service/query. Do not invent a competing selection rule.

---

## 9. Conversation grouping

Use the existing grouping semantics and stable group identity if materialized.

If grouping is derived:

- call the accepted grouping function/service;
- do not change time-gap/thread/context rules in Phase 17;
- expose one stable event key based on accepted group inputs.

A direct project term match can mark the group relevant.

Context propagation is allowed only inside the accepted group.

---

## 10. Meaningfulness rule

Phase 17 needs timeline milestones, not raw chat replay.

Use existing low-value detection if present.

If none exists, add a narrow deterministic Phase 17 predicate based on the
already documented low-value classes, with tests.

Important:

- low-value is not "delete";
- it remains evidence;
- it simply cannot create a standalone milestone by itself unless grouped with
  meaningful project content.

Do not build a broad new WhatsApp classifier.

---

## 11. Canonical event representation

Recommended internal DTO/domain object:

```text
BigProjectEvent
- event_id
- event_kind: change_backed | whatsapp_only
- occurred_at
- started_at?
- ended_at?
- title
- digest
- digest_kind: deterministic | ai
- related_change_sys_id?
- related_change_number?
- message_ids[]
- message_count
- source_badges[]
- evidence[]
```

`event_id`:

```text
change-backed:
change:<sys_id>:<stable-update-group-if-several-timeline-updates-are-rendered>

whatsapp-only:
whatsapp:<stable-group-id>
```

Important distinction:

The page may show multiple timeline UPDATE entries related to one Change, but
the underlying Change identity remains one. Any activity count/list count uses
the Change once.

If no counts are displayed, still preserve this domain distinction so future
Phase 22 does not accidentally count timeline cards as activities.

---

## 12. Correlation semantics

Read accepted `message_record_links`/evidence.

Only positive/accepted links enrich an event.

Rejected correlation:

- may remain inspectable in provenance if repository policy allows;
- never presented as "related Change".

Ambiguous/multi-record contexts:

- do not choose one arbitrarily;
- retain WhatsApp-only event unless accepted Phase 09 data already resolved it.

No new fuzzy/AI correlation.

---

## 13. Deterministic digest

Always have a no-model representation.

Recommended:

1. take meaningful canonical messages in timestamp order;
2. normalize whitespace;
3. remove exact repeated text;
4. keep bounded source snippets;
5. compose a short digest with deterministic separators;
6. cap by characters/messages without cutting Unicode incorrectly.

Label as source digest/excerpt, not "AI summary".

This ensures the page works in every deployment profile.

---

## 14. Optional AI summary

Only if existing application policy allows.

### Input

- bounded deterministic event digest;
- not an entire export;
- only messages belonging to the event;
- no unrelated history.

### Prompt contract

Ask only for a concise Hebrew operational summary of supplied evidence.

No general knowledge.

### Output

Structured response:

```json
{
  "summary_he": "...",
  "evidence_ids": ["..."]
}
```

Validate:

- maximum length;
- all evidence ids were supplied;
- no missing/unknown id;
- non-empty string.

### Safety / deployment boundary

If endpoint is an external development gateway and source content is real
company operational data:

DO NOT CALL IT.

The deterministic digest remains the UI output.

Do not use a settings "data policy" declaration as authorization if the
centralized endpoint policy already owns that decision.

### Transactions

No long-lived transaction around inference.

Read source -> close/finish DB work -> inference -> short persistence only if a
pre-existing derived-summary persistence seam is reused.

Do not introduce persistence merely to cache unless evidence justifies it.

---

## 15. API schemas

Suggested backend module family:

```text
app/api/routes/big_project.py
app/schemas/big_project.py
app/services/big_project/
```

Use actual project structure/conventions.

### Timeline response

Conceptual:

```json
{
  "status": "ok",
  "items": [
    {
      "event_id": "...",
      "occurred_at": "...",
      "title": "...",
      "digest": "...",
      "digest_kind": "deterministic",
      "related_change": {
        "sys_id": "...",
        "number": "...",
        "url": "..."
      },
      "message_count": 3,
      "evidence": [...]
    }
  ],
  "total": 12
}
```

### Activities response

```json
{
  "items": [...],
  "total": 34,
  "limit": 25,
  "offset": 0
}
```

Use repository envelope conventions if different.

Do not expose secret/internal configuration objects.

---

## 16. Pagination

Use bounded pagination.

Example constraints:

```text
default 25
min 1
max 100
```

Use repository standards if already defined.

Backend cap is enforced even if frontend requests more.

Test with > cap rows so the test can detect a missing cap.

Stable ordering must include a final canonical identity tie-breaker.

---

## 17. Sorting

Timeline chronological sort:

```text
occurred_at DESC/ASC
event_id final tie-break
```

Activities:

recommended default:

```text
planned start DESC NULLS LAST
sys_id
```

but use the actual accepted Change business field after discovery.

Do not sort by display label without an identity tie-breaker.

---

## 18. Team resolution

Reuse shared team identity logic.

Backend/group identity and frontend display must not merge distinct unresolved
groups.

States:

- resolved;
- unmapped;
- ambiguous/contested;
- none/unassigned;

must preserve current semantics.

No Phase 21 writes.

---

## 19. Service resolution

Use `cmdb_ci_service` catalogue only.

Do not create a second service table/list.

Batch resolution.

No N+1 per activity.

Null and unresolved are different.

---

## 20. ServiceNow links

Use the existing centralized link builder/public base URL.

Change link:

```text
change_request.do?sys_id=<canonical sys_id>
```

or the actual accepted current helper route.

Requirements:

- sanitized public origin;
- no username/password;
- no Basic Auth;
- no secret query parameters;
- `target="_blank"`;
- `rel="noopener noreferrer"`.

---

## 21. Time filtering

First inspect route metadata.

### If Big Project already uses shared time toolbar

Reuse:

- `TimeRangeProvider`;
- backend `TimeRangeDep`;
- exact application timezone;
- half-open `[from,to)`.

Do not create parallel parser semantics.

### If not

Keep Big Project independent.

Filtering can still include explicit page-local search/team/service/order
controls.

Do not change route metadata just because every dashboard has a time control.

### If a time range is implemented

Timeline natural time:
- WhatsApp event/discussion time.

Activities natural time:
- accepted Change project-history axis after discovery.

Return/disclose the axis in API/UI where useful.

Never use `sys_updated_on` as a business-event substitute.

---

## 22. Frontend architecture

Suggested:

```text
src/pages/BigProjectPage.tsx
src/features/big-project/
  ProgressTimeline.tsx
  TimelineEventCard.tsx
  ActivityList.tsx
  filters.ts
  types.ts
src/api/bigProject.ts
```

Adapt to actual conventions.

The route should replace `ComingSoonPage` for the existing Big Project route.

Route metadata:

- implemented = true;
- owning phase = 17;
- Hebrew nav label unchanged unless product copy already changed;
- `usesTimeFilter` only according to the discovered/accepted design.

---

## 23. UI content

Suggested Hebrew copy (adjust to project language conventions):

Heading:
`הפרויקט הגדול`

Subtitle:
`מעקב אחר התקדמות הפרויקט והפעילויות הקשורות אליו`

Section A:
`ציר זמן התקדמות`

Section B:
`פעילויות ServiceNow`

Useful source labels:
- `WhatsApp`
- `ServiceNow`
- `מקושר לפעילות`
- `עדכון ללא פעילות מקושרת`

Do not expose raw English enum/internal field names to users.

---

## 24. Timeline card

At minimum:

- timestamp;
- title;
- digest/summary;
- source badge;
- message count;
- related Change number when present;
- expand evidence.

If AI summary is used, distinguish it visually/textually from a deterministic
source digest when necessary.

No raw internal prompt/model diagnostics in UI.

---

## 25. Evidence drawer/detail

Keep lightweight.

For WhatsApp:

- message timestamp;
- sender display if already safe/available under current product rules;
- message excerpt;
- canonical identity internally;
- provenance/import detail only as needed.

For Change:

- number;
- title;
- ServiceNow source link.

Do not expose passwords, tokens, internal DSNs or full settings.

---

## 26. Activities list/table

Columns should be chosen from actual available source data.

Recommended:

```text
מספר
שם הפעילות
צוות
שירות
התחלה מתוכננת
סיום מתוכנן
מצב
סוג פעילות
מקור/התאמה
```

Long title supports two lines and full text accessibility.

Use fixed semantic Change-type colors already accepted in Phase 16.1.

Do not reintroduce positional color mapping.

---

## 27. UI states

For each section separately:

- loading;
- loaded empty;
- error with retry;
- unavailable/configuration missing;
- loaded data.

Timeline summary failure must not fail activities.

Activities failure must not fabricate timeline data.

One endpoint failure should not collapse unrelated content if architecture keeps
the sections independent.

---

## 28. Query correctness / SQL tests

Tests should compile/execute actual SQL where relevant.

Critical mutations to guard:

1. remove `DISTINCT` / dedup before pagination;
2. join occurrences and multiply messages;
3. include deselected imports;
4. treat correlated message as second Change;
5. choose rejected correlation;
6. remove project-term predicate;
7. allow wildcard alias to act as SQL wildcard.

At least the high-risk no-double-counting test should run against PostgreSQL,
not only mocks/string inspection.

---

## 29. Performance

Avoid:

- frontend full-table filtering;
- per-row team query;
- per-row service query;
- per-event message query;
- one AI call per raw message.

Batch and aggregate server-side.

If event grouping must happen in Python because the accepted Phase 09 grouping
service is Python-owned, fetch one bounded qualified population and group once,
not N+1.

Use `EXPLAIN (ANALYZE, BUFFERS)` against test/benchmark data only where useful.

Do not mutate DEVELOPMENT for benchmarking.

---

## 30. Database migration policy

Expected: no migration.

A migration is acceptable only for:

- a genuinely missing persistent contract that cannot be expressed from
  existing accepted tables; or
- a benchmark-proven index with meaningful benefit.

If migration occurs:

- one Alembic head;
- upgrade/downgrade tests;
- regenerated `DATA_DICTIONARY.md`;
- no source-field renaming;
- no ServiceNow-write capability.

---

## 31. DEVELOPMENT policy

Read-only.

Allowed:

- SELECT;
- application GET APIs;
- browser page reads;
- ServiceNow GET through existing adapter if required by accepted sync
  verification, but do not trigger unnecessary remote traffic.

Not allowed:

- reset;
- fixture insertion into DEVELOPMENT;
- manual correction of source rows;
- ServiceNow mutation.

All destructive test fixtures go to `cloudvision_test`.

---

## 32. Security

Verify:

- ServiceNow client remains GET-only;
- no secret in links;
- no new public-web runtime dependency;
- no external dev AI call with real internal source text;
- config errors do not dump Settings;
- user-controlled filters parameterized;
- text rendered safely (no raw HTML injection).

---

## 33. Accessibility

- page/main landmarks valid;
- RTL;
- timeline is semantically a list/ordered structure;
- expand buttons keyboard-usable;
- source links have accessible names;
- table has headers;
- filters have labels;
- status is not color-only;
- long text wrapping does not hide essential info.

---

## 34. Browser acceptance

Real browser at:

- ~1449×1086;
- ~900×1000.

Verify:

- route works;
- nav active state;
- no placeholder;
- timeline;
- evidence expand/collapse;
- activities paging/filter;
- safe links;
- no console errors;
- no page horizontal overflow.

If configured Big Project terms yield no DEVELOPMENT data:

- show truthful empty state;
- do not insert demo data;
- use automated fixtures for populated visual verification.

---

## 35. Required test groups

### Backend

Focused modules for:

- config;
- matching;
- timeline;
- activities;
- correlation/dedup;
- API;
- AI safety/fallback if used;
- ServiceNow read-only.

Then:

- non-integration suite;
- PostgreSQL/full suite.

### Frontend

Focused:

- BigProjectPage;
- timeline;
- activities;
- API validation;
- route/navigation;
- filters/pagination;
- states.

Then:

- full Vitest;
- typecheck;
- lint;
- build;
- existing `check:visual`.

### Quality

- Ruff check;
- Ruff format check;
- touched-file Prettier;
- `git diff --check`.

No concurrent DB test runs.

---

## 36. Phase 17 definition of done

Phase 17 is done when:

- existing placeholder is replaced;
- terms are configured explicitly;
- ServiceNow membership is deterministic;
- WhatsApp uses accepted current projection;
- no double counting is proven behaviorally;
- timeline is meaningful, chronological and evidence-backed;
- activity list is complete/paged/filterable;
- summary path is deployment-safe with deterministic fallback;
- team/service labels remain truthful;
- source links are safe;
- DEVELOPMENT was not written;
- no Phase 18+ work entered;
- full regressions pass;
- branch is pushed.

---

## 37. Corrections after start

Do not create a decimal phase.

If review finds a defect:

- keep it inside Phase 17;
- receive one remediation prompt;
- fix/test/commit;
- do not create `17.1`.

This is binding project workflow.

### 37.1 Remediation record: CV-17-001 through CV-17-006

An independent review found six P2 correctness defects, all resolved inside
this phase per the rule above - no `17.1` file, one remediation commit.

- **CV-17-001** - a canonical message present more than once inside one
  conversation group produced duplicate evidence entries even though
  `message_count` correctly deduplicated. `_group_messages` now collapses to
  one row per `(group, canonical_message_id)` before anything downstream sees
  it.
- **CV-17-002** - timeline/activity timestamps rendered in the browser's local
  timezone rather than the application timezone. Fixed by threading the
  existing `changes/formatting.ts` timezone authority (`formatDateTime`, and a
  new `formatDate` for date-only cells) through `ProgressTimeline`/
  `ActivityList`, sourced from `useUiConfig().timezone`.
- **CV-17-003** - the SQL side of phrase matching collapsed whitespace via
  PostgreSQL's locale-dependent `\s`/`[:space:]`, which is not guaranteed to
  recognize NO-BREAK SPACE (U+00A0)/NARROW NO-BREAK SPACE (U+202F) the way
  Python's side already did. Both sides now build their whitespace-collapse
  pattern from one shared `WHITESPACE_CHARS` constant, the SQL side via
  explicit PostgreSQL ARE character-entry escapes.
- **CV-17-004** - `/big-project/timeline` accepted no `limit`/`offset` and
  always returned the entire qualifying population. It now pages the same way
  `/big-project/activities` does: population determined and ordered first,
  `total` reported over the whole set, a bounded page sliced out, and Change
  detail fetched only for that page.
- **CV-17-005** - boilerplate wording glued to the project phrase defeated the
  documented low-value patterns, which were anchored to match nothing else on
  the line - and a message only reaches the classifier because it names the
  project. `is_low_value` now strips the matched phrase, a speaker label, and
  a bare greeting before judging what remains, and recognizes a
  quote-plus-schedule-clause roll-call entry as boilerplate.
- **CV-17-006** - correlation ambiguity was decided *after* filtering
  candidate Changes to ones that already qualify for the project, so a group
  linked to one qualifying and one non-qualifying Change looked like a single
  clean correlation. `_correlated_changes` now reads every positive reference
  first, over every Change table row; project membership is consulted only
  afterward, to decide whether a single surviving reference may attach.
