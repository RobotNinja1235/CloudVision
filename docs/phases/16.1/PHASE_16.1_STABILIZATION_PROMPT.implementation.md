# CLOUDVISION — PHASE 16.1 IMPLEMENTATION CONTRACT

## 1. Purpose

This file is the implementation contract for the consolidated stabilization pass.

It covers:

- Phase 15 closure,
- Phase 16 closure,
- Changes UX/correctness,
- AI visual redesign,
- Problems runtime,
- Tickets/Requests team identity,
- cross-dashboard visual and data consistency.

No new product phase begins here.

---

## 2. Binding visual references

Claude must inspect directly:

`C:\VSCode Projects\CloudVision\visual-references\page-ai2.png`

`C:\VSCode Projects\CloudVision\visual-references\page-changes2.png`

These are golden visual references.

### AI visual contract

Target characteristics:

- dark-blue global navbar retained,
- main content below navbar uses a broad pink/lavender/blue gradient,
- upper-right/top warmer,
- center lavender/purple,
- bottom deeper blue,
- hero card translucent soft-white,
- history sidebar soft lavender/pink,
- previous chats readable and low-contrast,
- white suggested-question cards at bottom,
- white composer at bottom,
- Send control clearly visible.

### Changes visual contract

Target characteristics:

- dark-blue navbar retained,
- page canvas very light blue/white,
- subtle blue outer glow,
- cards remain white,
- dashboard content stays central and readable,
- background atmospheric rather than decorative.

No runtime values from screenshots.

---

## 3. AI scrolling architecture

Preferred DOM/layout model:

```text
AppShell
└─ AIPage
   ├─ HistorySidebar (independent scroll)
   └─ AIMainPane
      ├─ ScrollableConversationRegion
      └─ BottomDock
         ├─ SuggestedQuestions
         └─ Composer
```

`BottomDock` remains visible while conversation scrolls.

Use sticky/flex/grid before absolute positioning.

Avoid viewport-fixed positioning if it would overlap global nav/sidebar.

The conversation region must reserve dock height.

Long conversations must be fully scrollable.

Auto-scroll-to-latest behavior must still work.

---

## 4. AI accessibility

- suggested questions keyboard reachable,
- composer labeled,
- Send button labeled,
- focus remains in composer after appropriate submit behavior,
- history rows keyboard accessible,
- contrast sufficient over gradient,
- reduced motion respected if any AI surface animation exists.

---

## 5. Changes sticky header architecture

Preferred:

- sticky page-level container below global navbar,
- title/subtitle + filter layout inside same container,
- top offset comes from shell/header token,
- correct z-index within app shell,
- background prevents bleed-through.

No duplicate title/header.

---

## 6. Custom date layout

Use CSS grid/flex.

In RTL desktop visual order, custom fields appear to the right of the main time-range field.

Main fields keep their existing width.

Custom fields use smaller basis/min-width.

Responsive wrap must not reorder labels semantically.

---

## 7. Official brand logos

Use official recognizable brand assets for:

- WhatsApp,
- ServiceNow,
- Grafana.

Store under a local static asset path.

No hotlinks.

Do not fabricate a "connected" status from logo presence.

Brand logo and connection-status indicator are separate concepts.

---

## 8. Final Top-table algorithm

One canonical helper/query pattern for both metrics.

Conceptually:

```sql
SELECT ...
FROM eligible_change_population
WHERE NOT canceled
ORDER BY metric DESC, tie_timestamp DESC, sys_id
LIMIT 10
```

Do NOT add:

```sql
WHERE metric > 0
```

unless metric nullability requires a separate truthful rule.

If metric is NULL:

- determine whether NULL means unavailable or zero from accepted source/business semantics,
- do not silently coerce unknown to zero unless established,
- document behavior.

Zero is explicitly eligible.

---

## 9. Cancellation order

Must be:

```text
shared filters
→ exclude canceled
→ rank
→ limit 10
```

Never:

```text
rank 10
→ remove canceled
```

This is required to prevent 9-row lists after cancellation.

---

## 10. Top-table deterministic tie-breaking

Use one deterministic final order.

Recommended:

1. metric DESC,
2. source completion/end timestamp DESC,
3. sys_id ASC/DESC consistently.

Do not depend on database natural order.

Both tables should share tie-break logic when possible.

---

## 11. Two-line row design

Activity name:

- clamp to 2 lines,
- fixed/consistent line-height,
- table row min-height set accordingly,
- title/tooltip exposes full value,
- other cells vertically centered.

No card conversion.

---

## 12. Collapsed table flow

Collapsed state must remove table body from layout.

Use:

- conditional rendering, or
- `display:none` / height-zero strategy that genuinely removes space.

Do not keep an invisible fixed-height wrapper.

Collapsed header should naturally follow chart footer spacing.

---

## 13. Chart animation implementation

Prefer existing chart-native settings.

Every animation must be deterministic and not change final values.

`prefers-reduced-motion: reduce`:

- disable bar growth,
- disable draw effects,
- reduce fades to near-instant.

Unit tests should verify config/behavior when reduced motion is active.

---

## 14. Phase 15 lifecycle-link time normalization

One range object should feed both:

- dashboard API,
- ServiceNow lifecycle link.

Do not regenerate dates with `YYYY-MM-DD`.

If ServiceNow accepts second-resolution local datetime:

- normalize exact instant to source timezone,
- preserve second,
- apply inclusive/exclusive operator matching backend range semantics.

Write explicit tests at:
- lower boundary,
- upper boundary,
- last-week,
- last-month,
- custom time.

---

## 15. Phase 15 atomicity mutation test

The test must catch split durability.

Healthy production:

```text
mirror staged
cursor staged
COMMIT once
```

Negative A:

```text
mirror staged
COMMIT
cursor staged
...
```

must fail test.

Negative B:

```text
cursor staged
COMMIT
mirror staged
...
```

must fail test.

Use fresh DB connection to inspect durable state.

Temporary mutations are never committed.

---

## 16. CV-16-001 nullable filter contract

Do not overload Python/TypeScript `null`/`None` as both:

- "no filter",
- "filter for SQL NULL".

Represent these separately.

Recommended typed contract example:

```text
filter omitted:
no filtering

team_id=<id>:
assignment_group = <id>

team_null=true:
assignment_group IS NULL
```

Equivalent structured/sentinel approach allowed if typed and safe.

Frontend query key must distinguish:

```text
none
value:abc
null-bucket
```

Do this for:

- state,
- team,
- service.

---

## 17. CV-16-001 parity tests

Build mixed population.

Example:

```text
Problem A: team=null, service=null, state=null
Problem B: team=X, service=S, state=101
Problem C: team=X, service=null, state=101
Problem D: team=null, service=S, state=102
```

Assert:

- null-team chart count == null-team drill-down total,
- null-service chart count == null-service drill-down total,
- null-state chart count == null-state drill-down total,
- non-null buckets still match,
- no-filter returns total population.

---

## 18. CV-16-002 resolution formula

Canonical SQL/domain formula:

```text
if opened_at is null -> null
if resolved_at is null -> null
if resolved_at < opened_at -> invalid/null excluded
else -> resolved_at - opened_at
```

Zero is valid.

Do not use `NULLIF(..., 0)`.

Frontend validators must accept:

`0`

as a valid finite nonnegative duration.

Average example:

```text
0
7200
-1 invalid
```

Expected:

```text
contributing_count = 2
average_seconds = 3600
```

---

## 19. Problem backend runtime alignment

Before browser acceptance, inspect running backend process.

Do not blindly start a second backend and leave stale production/user process unchanged.

Use process listing to identify the current server.

On Windows, inspect exact command line and PID.

Restart only the intended CloudVision backend using repository venv.

Recommended command:

```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Verify:

- `/api/health`,
- `/openapi.json`,
- Problem route presence.

Do not use global Python.

---

## 20. Runtime route regression test

Add an application-level test:

- construct/import actual FastAPI app in fresh process/test context,
- inspect OpenAPI or send request,
- prove `/api/analytics/problems/summary` exists.

This protects route registration.

It cannot protect against a stale manually running process, so operational verification remains mandatory.

---

## 21. Team resolution

Use shared stable-identity semantics.

Aggregation must happen before display resolution.

If display value exists:
show it.

If unresolved:
show unique short identity fallback.

Do not create organization records.

Do not let two distinct unresolved sys_ids collapse into one visual category.

---

## 22. Team cross-dashboard tests

Given same `assignment_group` sys_id:

Problems/Tickets/Requests should produce compatible display behavior.

Test:
- resolved,
- unresolved,
- null,
- conflicting mapping if supported.

Counts must remain keyed by identity.

---

## 23. Knowledge-source logo implementation

Add local assets and use them in popup.

Tests should verify:

- source names remain,
- logo assets render,
- statuses remain independently sourced,
- Grafana may remain not connected.

Do not test by remote URL.

---

## 24. Background implementation

Prefer CSS gradients.

AI:
- layered radial/linear gradients allowed,
- avoid large raster background if CSS can match reference,
- keep GPU/load cost reasonable.

Changes:
- light gradient/radial glow,
- cards stay white.

Do not create scrolling jank.

---

## 25. Browser visual comparison

Use reference images side by side with live screenshots.

Do not require pixel-perfect equality.

Assess:

AI:
- overall gradient direction/colors,
- hero surface,
- history color family,
- bottom dock placement.

Changes:
- background light-blue halo,
- card contrast,
- page density preserved.

Record major intentional differences.

---

## 26. Full final acceptance checks

Required before status COMPLETE:

### Backend
- focused tests,
- non-integration,
- full PostgreSQL.

### Frontend
- focused tests,
- full Vitest,
- typecheck,
- lint,
- build.

### Runtime
- backend correct process,
- OpenAPI Problem routes,
- DEVELOPMENT Problems render,
- no blanket 404.

### Browser
- AI,
- Changes,
- Problems,
- Tickets,
- Requests.

### Quality
- Ruff,
- diff-check,
- migrations/data dictionary if changed.

No concurrent pytest against same DB.

---

## 27. Phase boundaries

Do not implement:

- DCI ingestion/page,
- Big Project,
- Activity Coordination,
- organization management.

Do not start Phase 17+.

No ServiceNow write.

No DEVELOPMENT reset.

No RAG rebuild unless a direct proven compatibility dependency appears; none is expected.

---

## 28. Completion wording

Only use:

`CLOUDVISION PHASE 16.1 STABILIZATION COMPLETE — READY FOR FINAL CODEX REVIEW`

when all requirements have been verified.

If even one P0/P1/P2 remains:

`CLOUDVISION PHASE 16.1 STABILIZATION INCOMPLETE — REMEDIATION REQUIRED`
