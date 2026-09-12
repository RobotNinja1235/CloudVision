# CLOUDVISION — PHASE 17 BIG PROJECT TIMELINE

## File role

This is the execution prompt for Claude Code.

Read this file together with:

1. `PHASE_17_PROMPT.implementation.md`
2. the updated `PHASES.md`
3. the updated `PROJECT_SPEC.md`

All four files are binding.

This is a NEW major phase, so the two Phase 17 files are the only new phase
documents. Once implementation begins, any remediation is supplied as one chat
prompt only. Do not create Phase 17.1 / 17.2 files.

---

# 1. REPOSITORY / BASE GATE

Repository:

`C:\VSCode Projects\CloudVision`

Accepted Phase 16.1 stabilization head:

`303244f`

Before editing:

```powershell
cd "C:\VSCode Projects\CloudVision"
git status
git branch --show-current
git rev-parse HEAD
git rev-parse origin/main
git rev-parse origin/phase-16.1-stabilization
git diff --check
```

The Phase 17 base MUST contain `303244f`.

Preferred:

- if `main` already contains `303244f`, update local `main` and branch from it;
- otherwise do NOT build on stale `main`;
- create `phase-17-big-project-timeline` from
  `origin/phase-16.1-stabilization` at/containing `303244f`, or stop and report
  that integration must be completed first.

Do not silently drop the accepted Phase 16.1 UI/data fixes.

Do not merge the Phase 17 branch to `main` during this task.

---

# 2. PURPOSE

Build the real Big Project page that replaces the existing placeholder.

The Big Project is a long-running organizational migration/change initiative.

The page must answer two different but connected questions:

1. What meaningful progress was discussed in WhatsApp?
2. Which ServiceNow Change activities belong to the Big Project?

It must connect those sources without duplicating the same operational event.

The product language is Hebrew RTL.

---

# 3. DISCOVERY BEFORE IMPLEMENTATION

Do not assume table/field/route names from this prompt.

Inspect the actual repository and DEVELOPMENT read-only.

At minimum discover and report:

## Existing route/shell

- current Big Project route/path;
- route metadata;
- whether it already opts into the Phase 12 shared time toolbar;
- placeholder component being replaced;
- page toolbar/layout conventions.

## Change source

- current ChangeForge `change_request` ORM/model;
- canonical current field names;
- actual searchable fields used by Phase 10 for Change documents;
- source state field/current state semantics;
- team identity field;
- service identity field;
- ServiceNow link helper;
- current fixed Change-type palette/labels.

## WhatsApp

- canonical message table/model;
- import occurrence table;
- selected successful/current projection mechanism;
- conversation/grouping representation actually accepted in Phase 09;
- `source_records` identity seam;
- `message_record_links`;
- accepted/rejected link semantics;
- how repeated canonical occurrences are prevented.

## AI boundary

- existing `LLMGateway`;
- active development/company endpoint authorization;
- whether current DEVELOPMENT content may legally be sent to the configured
  endpoint;
- existing deterministic/fallback summarization utilities, if any.

Do not make any model call merely to perform discovery.

---

# 4. BIG PROJECT TERM CONFIGURATION

> **Superseded in part by the canonical-phrase product decision.** The phrase is
> no longer an unknown to be configured per deployment. This section is kept for
> the mechanics it specifies - normalization, escaping, parameterization - which
> all still stand.

**Canonical phrase: `הפרויקט הגדול`. Approved aliases: none.**

The phrase is a PRODUCT DECISION and ships with the application. Adding an
approved alias is another product decision; `Big Project`, `פרויקט גדול`,
`מיגרציה`, `Atlas` and `שדרוג` are explicitly NOT equivalent.

Do not infer the phrase from a random DEVELOPMENT sample and silently treat the
guess as product authority.

`BIG_PROJECT_TERMS` remains as a deployment override through the existing
Settings/configuration style, as a comma-separated ordered value. It replaces
the canonical phrase rather than extending it, and it defaults to blank -
meaning the canonical phrase.

Requirements:

- trim whitespace;
- Unicode-safe normalization;
- deduplicate normalized aliases;
- reject empty entries;
- parameterize database matching;
- correctly escape SQL wildcard characters;
- no secret classification — these terms are normal application configuration;
- `.env.example` documents the setting with placeholder/example text only.

The built-in default is the canonical phrase `הפרויקט הגדול`. A company
deployment must still be able to override it explicitly.

An override that declares no terms falls back to the canonical phrase rather
than emptying the population, so there is no configuration-unavailable state to
render. An empty effective term set is refused outright - never match every row.

When the phrase matches nothing, that is an ordinary empty result and the page
says so in those terms, not as a setup problem.

Do not expose internal settings wholesale through `/api/ui-config`.

---

# 5. SERVICENOW PROJECT MEMBERSHIP

Canonical identity:

`change_request.sys_id`

One Change is one project activity.

A Change qualifies if at least one configured term/approved alias appears in
the accepted searchable source fields.

Critical:

- inspect the actual Phase 10 Change document builder;
- define/reuse one list of authoritative searchable source fields;
- do not let Phase 17's SQL phrase matching and Phase 10's searchable document
  quietly use contradictory field sets;
- do not use AI classification as membership authority;
- do not use RAG similarity as membership authority;
- do not use `sys_updated_on` as project membership evidence.

If three aliases match four fields, return ONE Change.

Matching evidence should be explainable enough to say which configured term
qualified it, but do not expose unnecessary raw configuration/debug data.

Cancelled Changes remain historical project activities. Do not reuse the
Changes Top-table "exclude canceled" rule here.

---

# 6. WHATSAPP PROJECT MEMBERSHIP

Use the accepted Phase 09 projection, not all historical occurrences.

Required source rules:

- canonical `whatsapp_messages`;
- selected successful current-version import/projection;
- occurrence-aware grouping;
- one canonical message regardless of how many exports contained it;
- existing accepted conversation boundaries/context propagation;
- existing deterministic exact ServiceNow correlation.

Do NOT change Phase 09 correlation into:

- fuzzy matching;
- semantic similarity;
- embedding matching;
- LLM matching.

Phase 17 is allowed to identify Big Project discussion text; it is not allowed
to rewrite how a WhatsApp conversation is correlated to a ServiceNow record.

A direct term match may make a conversation relevant. Context messages from the
same accepted group may support that update when the grouping contract makes
them part of the same conversation.

Do not let a project term in one conversation leak into a different group.

---

# 7. MEANINGFUL PROGRESS TIMELINE

Create Section A:

`ציר זמן התקדמות`

The page should not render one card per raw message.

Build project progress events from the accepted message grouping.

Each event should expose:

- stable event id;
- chronological timestamp;
- optional start/end timestamps if a group spans time;
- concise title/headline;
- concise summary or deterministic digest;
- source label `WhatsApp`;
- source message count;
- evidence/detail affordance;
- related Change identity/number when accepted correlation exists;
- safe ServiceNow link where available.

## Low-value messages

The global project contract already says messages such as:

- activity started;
- activity ended;
- bridge opened;
- daily activity list;

should not automatically become standalone insights.

Apply the same principle here.

They may be included as evidence inside a real grouped update.

Do not silently delete source evidence.

---

# 8. NO DOUBLE COUNTING — BINDING EVENT CONTRACT

This is the highest-risk part of Phase 17.

Canonical identities:

```text
ServiceNow-backed event:
change:<change_sys_id>

Uncorrelated WhatsApp-only progress event:
whatsapp:<stable accepted group/canonical identity>
```

When a relevant WhatsApp group has one accepted correlation to a Change:

- the Change is the underlying operational event;
- WhatsApp is evidence/context;
- do not create a second "same event happened" card/count simply because both
  sources mention it.

The timeline may contain several genuine progress UPDATE cards attached to the
same Change at different times, but:

- the card must visibly identify the same related Change;
- event/count logic must not claim those are several different Changes;
- source message counts never become activity counts.

Tests must prove:

- one Change + three related canonical messages = one Change;
- the same canonical message in three imports = one message/evidence item;
- one direct Change match + one correlated WhatsApp group does not become two
  activities;
- an uncorrelated relevant WhatsApp group still remains visible;
- two unrelated qualified Changes remain two.

---

# 9. PROGRESS SUMMARY SAFETY

Eligibility must NOT depend on AI.

Do not block the page because a model is unavailable.

Preferred logic:

1. deterministic event construction first;
2. deterministic source-backed digest always available;
3. optional concise AI summary only through the existing approved LLM gateway
   when current deployment policy permits the source text.

NEVER send real company operational text to an external development endpoint
merely to make a timeline summary.

Do not introduce a Phase-17-specific URL/model alias/vendor SDK.

If AI summary is used:

- mark it as derived;
- preserve source message ids;
- validate output shape/length;
- bound input;
- no long DB transaction during inference;
- failure falls back to deterministic digest;
- no model-generated fact becomes source truth.

If current DEVELOPMENT is not permitted to use its configured model with real
data, browser verification should use the deterministic digest. That is a
successful truthful state, not an error.

---

# 10. SERVICENOW ACTIVITIES SECTION

Create Section B:

`פעילויות ServiceNow`

Server-side paged table/list of ALL qualifying Changes.

At minimum show:

- `number`;
- activity title;
- team;
- service;
- planned start;
- planned end;
- current/source state;
- CloudVision Change type;
- match reason/term in a safe concise form;
- ServiceNow link.

Reuse:

- shared team identity resolver;
- `cmdb_ci_service` name authority;
- fixed semantic Change-type color mapping;
- existing duration/date formatting where applicable;
- existing safe ServiceNow-link construction.

Do NOT:

- create Phase 21 team records;
- invent service names;
- send raw sys_ids as if they were names;
- write to ServiceNow.

If team unresolved, preserve the accepted identity-qualified fallback.

If service unresolved, represent it truthfully.

---

# 11. FILTERS / SORT / PAGING

Required page interactions:

Timeline:
- newest-first / oldest-first;
- source/evidence filter where useful;
- team/service filter only when it can be applied without false authority.

Activities:
- bounded server-side paging;
- free-text filter inside already-qualified project activities;
- team filter;
- service filter where names/identities are real;
- deterministic sort.

Do not fetch the whole `change_request` table to the browser.

Do not fetch all WhatsApp messages to the browser.

Backend owns membership, deduplication, sorting and paging.

---

# 12. TIME SEMANTICS

Inspect the existing Big Project route metadata.

If the route already uses Phase 12 `TimeRangeProvider`, keep and reuse the
existing `{from,to,timezone}` contract exactly.

If it does not, do NOT silently inject the statistics dashboard time filter.

Whichever design the repository actually uses, document it.

If range filtering exists:

WhatsApp timeline axis:
- source message/event discussion timestamp.

ServiceNow activity axis:
- use the accepted Change business timestamp chosen for project activity
  history after inspecting the source contract.
- Do not substitute `sys_updated_on`.

Use half-open bounds:

`from <= timestamp < to`

Application timezone is authoritative.

Make the axis visible in UI/help text if the two sections use different
timestamps.

---

# 13. API

Prefer a small, read-only surface.

Suggested:

```text
GET /api/big-project/timeline
GET /api/big-project/activities
```

Optional detail endpoint only if it materially improves evidence inspection.

Use current project API prefix conventions.

Responses must be typed and validated.

Error contracts:

- invalid range/filter -> 422;
- no configured project terms -> truthful typed unavailable/config state;
- empty project population -> 200 empty;
- backend/model summary failure must not masquerade as empty data.

All queries must be parameterized.

---

# 14. PERFORMANCE / DATABASE

No migration is expected by default.

Before adding an index:

- inspect real query plan;
- benchmark representative enlarged data;
- compare write/storage cost;
- add a migration only if evidence justifies it.

Never add an index merely because a filter exists.

Do not hold a transaction open during model inference.

Bound API page sizes.

Avoid N+1 resolution of team/service/message evidence.

---

# 15. FRONTEND

Replace the existing Big Project placeholder at its existing route.

Do not add a second route.

Hebrew RTL.

Suggested structure:

```text
BigProjectPage
├─ Page heading / subtitle
├─ Optional page filters
├─ ProgressTimeline
│  ├─ TimelineEvent
│  └─ Evidence/detail
└─ BigProjectActivities
   ├─ filters
   ├─ table
   └─ pagination
```

Use the current CloudVision visual language.

Requirements:

- clear two-section separation;
- source badges;
- direct ServiceNow links;
- no fake data;
- no placeholder metrics;
- distinct loading/error/empty/unavailable-summary states;
- keyboard accessible;
- responsive desktop-first;
- zero horizontal page overflow.

Do not redesign AI, Changes, Problems, Tickets or Requests.

---

# 16. EXPLAINABILITY

Every timeline event must be traceable.

For WhatsApp-only event:
- source canonical message ids and timestamps available in detail.

For Change-backed event:
- Change `sys_id`/number;
- matching configured term evidence;
- correlated canonical messages where applicable.

Do not expose secrets/config dumps.

A user must be able to understand why an item is on the page.

---

# 17. TESTS — MANDATORY

## Backend focused

Cover at minimum:

### Terms
- one configured term;
- aliases;
- case/Unicode normalization;
- wildcard escaping;
- empty configuration;
- duplicate aliases.

### Change membership
- term in each accepted searchable field;
- same Change matching several fields -> one;
- same Change matching several aliases -> one;
- cancelled qualified Change remains present;
- nonmatching Change absent;
- deterministic ordering/paging.

### WhatsApp
- selected projection only;
- repeated occurrence dedup;
- direct term match;
- grouped context;
- group boundary does not leak;
- low-value-only message not standalone;
- low-value message can enrich real grouped update.

### Correlation
- one Change + 3 messages does not double count;
- accepted correlated link;
- rejected link not presented as positive correlation;
- ambiguous/no link behavior;
- uncorrelated relevant group remains.

### Summary
- deterministic digest;
- approved-model success if implemented;
- model unavailable -> digest;
- model error -> digest;
- forbidden external dev path -> zero outbound AI call.

### Security
- ServiceNow GET-only;
- links contain no credentials;
- no writes to DEVELOPMENT.

## API tests

- timeline;
- activities;
- 422 validation;
- pagination cap;
- empty;
- config unavailable;
- response validation.

## Frontend focused

- real route replaces placeholder;
- Hebrew RTL;
- timeline events;
- source/evidence;
- related Change link;
- activities table;
- filters/paging;
- loading/error/empty;
- inaccessible/malformed response does not crash page;
- no fake values.

## Full regression

Backend:
- focused suite;
- `pytest -m "not integration"`;
- full PostgreSQL/integration suite as repository convention requires;
- Ruff check;
- Ruff format check.

Frontend:
- focused Vitest;
- full Vitest;
- typecheck;
- lint;
- build;
- existing visual parity check;
- `git diff --check`.

Do not run concurrent pytest processes against the same `cloudvision_test`.

---

# 18. LIVE DEVELOPMENT VERIFICATION

DEVELOPMENT is READ-ONLY.

Do not reset it.

Verify actual current data and report:

- configured Big Project term set (safe names only);
- number of qualifying Changes;
- number of relevant canonical WhatsApp messages;
- number of grouped timeline events;
- number linked to Changes;
- number uncorrelated;
- whether safe AI summarization was permitted or deterministic fallback used.

Use a real browser:

- approximately 1449×1086;
- approximately 900×1000.

Verify:

- route/navigation;
- filters;
- timeline ordering;
- evidence detail;
- ServiceNow links;
- activity paging;
- loading/empty/error handling;
- no console errors;
- no horizontal overflow.

If DEVELOPMENT has zero qualifying data, do NOT fabricate it. Verify with
test fixtures and render a truthful empty/configuration state live.

---

# 19. PHASE BOUNDARIES

Do NOT implement:

- Phase 18 weekly calendar;
- Phase 19 Grafana ingestion;
- Phase 20 DCI topology;
- Phase 21 organization editing;
- Phase 22 cross-dashboard analytics;
- Phase 23 hardening.

Do not modify Phase 09 correlation semantics.

Do not modify ServiceNow.

Do not rebuild RAG unless an already-accepted Phase 10 contract explicitly
requires an incremental refresh because Phase 17 changed searchable source
documents. Phase 17 is expected to read existing source/search contracts, not
redefine them.

---

# 20. DOCUMENTATION

Update the four Phase 17/general documents only as needed to reflect what
actually shipped.

Do not rewrite completed phases.

If implementation discovers a source limitation, record it honestly.

Generate/update `DATA_DICTIONARY.md` only if a schema migration actually occurs.

---

# 21. COMMIT / PUSH

Work on:

`phase-17-big-project-timeline`

Suggested final commit:

`feat: implement phase 17 big project timeline`

Push the feature branch.

Do not merge to `main`.

---

# 22. REQUIRED FINAL REPORT

Return exactly:

# CLOUDVISION PHASE 17 IMPLEMENTATION REPORT

## Repository
- base branch/commit
- Phase 17 branch
- final HEAD
- origin HEAD
- worktree

## Discovery
- existing Big Project route
- time-filter ownership
- Change searchable fields
- WhatsApp projection/grouping
- correlation seam
- AI deployment boundary

## Big Project configuration
- setting
- normalization
- configured DEVELOPMENT terms
- empty-config behavior

## ServiceNow membership
- query contract
- unique identity
- matched fields
- cancellation behavior
- result count

## WhatsApp timeline
- current projection
- grouping
- meaningful-update rule
- canonical event identity
- result count

## Double-counting proof
- Change + messages
- repeated imports
- uncorrelated group
- rejected/ambiguous correlation

## Summaries
- deterministic digest
- AI summary path if used
- deployment safety
- fallback proof

## API
- endpoints
- filters
- paging
- time semantics

## Frontend
- route
- Hebrew/RTL
- timeline
- activities
- source links
- states
- accessibility/responsive

## Team / service identity
- resolver/catalogue reuse
- unresolved behavior

## Database / performance
- migration yes/no
- benchmark if applicable

## Tests
Exact commands/results.

## DEVELOPMENT verification
- source counts
- browser viewports
- console
- overflow
- ServiceNow read-only proof

## Security / boundaries
PASS/FAIL:
- GET-only
- no secrets
- no fake data
- no external-dev company-data leak
- no Phase 18+
- no Phase 21 writes

## Remaining issues
If none:
None

## Final status

Only if all requirements are genuinely complete:

`CLOUDVISION PHASE 17 IMPLEMENTED — READY FOR REVIEW`

Otherwise:

`CLOUDVISION PHASE 17 INCOMPLETE — REMEDIATION REQUIRED`
