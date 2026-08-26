# CloudVision — Phase 12 Implementation Plan

- **Phase:** 12 — Shared Web Layout, Navigation, and Time Filter
- **Status:** FINAL — implemented, corrected and independently accepted (`CV-12-001` through `CV-12-004` resolved). Phase 13 has **not** started.
- **Depends on:** Phases 01–11 FINAL
- **Must not start:** Phase 13 or later feature implementation

---

## 1. Goal

Phase 12 turns the focused Phase 11 AI/Home frontend into the first page inside a reusable CloudVision web shell.

The phase owns three shared product foundations:

1. a common Hebrew RTL application shell;
2. consistent navigation for the planned CloudVision product areas;
3. one reusable, timezone-correct dashboard time-range contract for later analytics pages.

Phase 12 is a **foundation phase**, not a dashboard phase. It must make later pages easy to add without implementing their analytics early.

---

## 2. Starting point

Phase 11 is FINAL and already provides a working Hebrew AI/Home page, assistant API, frontend routing, RTL styles, error states, source cards, and conversation behavior.

The implementation must inspect the real repository before editing. In particular, inspect the current equivalents of:

- `frontend/src/App.tsx`;
- `frontend/src/pages/AiHomePage.tsx`;
- `frontend/src/features/ai/`;
- `frontend/src/styles/global.css`;
- current React Router setup;
- current frontend test setup;
- backend application settings and any existing non-secret runtime-configuration endpoint;
- existing timezone handling introduced by Phase 11;
- existing Pydantic/API patterns.

Do not assume the file names above are still exact if the repository has evolved.

---

## 3. Product boundary

### Phase 12 owns

- shared page chrome/layout;
- Hebrew top-level navigation;
- Cloud Statistics submenu/information architecture;
- active-route indication;
- responsive navigation behavior;
- a reusable page frame/toolbar slot for future feature pages;
- a shared dashboard time-range type and selector;
- deterministic preset-to-range normalization;
- safe access to the configured application timezone for the web UI;
- reusable backend validation for the normalized `{from,to,timezone}` query contract if no equivalent already exists;
- lightweight future-route placeholders only where needed to make navigation non-broken;
- tests and documentation for the above.

### Phase 12 does not own

- Change Activity analytics (Phase 13);
- Incident/Ticket analytics (Phase 14);
- Request analytics (Phase 15);
- Problem analytics (Phase 16);
- Big Project data/timeline (Phase 17);
- Activity Coordination weekly calendar behavior (Phase 18);
- Grafana/DCI ingestion or topology (Phases 19–20);
- Cloud Teams editing (Phase 21);
- cross-dashboard analytics (Phase 22);
- company cutover details (Phase 25).

A placeholder may name the future feature and its phase, but must not fetch or fabricate feature data.

---

## 4. Shared shell architecture

The frontend should converge on one application shell around routed page content.

Conceptually:

```text
BrowserRouter / router
        |
        v
     AppShell
   +----+-------------------------------+
   | shared header / navigation         |
   | optional page toolbar              |
   +------------------------------------+
   | routed page outlet/content         |
   |                                    |
   | AI/Home remains the real Phase 11  |
   | page; later pages arrive by phase  |
   +------------------------------------+
```

The shell must not copy the AI/Home implementation. The existing page should become a child of the shell with its behavior preserved.

Prefer a small route metadata/registry model over duplicated nav markup. A route definition may carry information such as:

- path;
- Hebrew label;
- navigation group;
- whether it is implemented now;
- whether it uses the dashboard time toolbar;
- phase ownership.

Do not over-engineer a plugin system.

---

## 5. Navigation contract

The product navigation is:

1. **AI / Home**
2. **Cloud Statistics**
   - Change Activity Dashboard
   - Ticket / Incident Dashboard
   - Request Dashboard
   - Problem Dashboard
3. **Big Project**
4. **Activity Coordination**
5. **DCI**
6. **Cloud Teams**

Actual product labels should be Hebrew. English names remain useful in code/tests/docs.

### Required behavior

- current route is visibly identifiable;
- navigation works with keyboard and pointer input;
- submenu behavior is deterministic;
- desktop layout is first-class;
- narrower screens remain usable rather than horizontally clipping the whole app;
- shell semantics are RTL without globally corrupting code/identifier rendering;
- navigation does not cause a full page reload;
- unknown application paths resolve through the existing router policy (404/redirect), not blank content;
- future routes are never presented as implemented dashboards.

### Future-page placeholders

If Phase 12 needs a target for a navigation item whose feature phase has not started, use one reusable neutral placeholder such as:

```text
<Feature name>
העמוד יפותח בשלב XX
```

No charts, fake metrics, source calls, or future-phase business logic belong in a placeholder.

---

## 6. AI/Home integration rules

Wrapping Phase 11 is a regression-sensitive operation.

Phase 12 must preserve:

- `/ai` (or the accepted current AI route) behavior;
- Hebrew chat layout;
- Phase 11 answer statuses;
- source cards;
- retry/error behavior;
- conversation behavior;
- scoped AI styles;
- API behavior.

The shared dashboard time filter must **not** silently change assistant question semantics. Phase 11 has its own per-turn timezone/question-planning contract.

A dashboard selection is UI state for dashboard consumers, not hidden AI conversation context.

---

## 7. Shared time-range domain model

Use one normalized representation at the API boundary:

```json
{
  "from": "ISO-8601 timestamp",
  "to": "ISO-8601 timestamp",
  "timezone": "IANA timezone"
}
```

Semantics:

```text
from <= timestamp < to
```

The upper bound is exclusive everywhere.

Do not use formatted display strings as query values.

Recommended frontend/domain concepts:

```text
TimePreset
ResolvedTimeRange
CustomDateRange
```

The normalized range is the value future dashboard APIs consume. Preset names are presentation/state metadata, not a second competing API contract.

---

## 8. Required presets

The selector must provide:

- Custom
- Today
- Yesterday
- Last week
- Last month
- Last 2 months
- Last 3 months
- Last 6 months
- Last year

Hebrew UI labels should be used in the product.

### Deterministic preset semantics

All date boundaries are computed in the configured application IANA timezone and only then represented as ISO-8601 instants.

Use complete local-day boundaries so dashboards do not depend on the user's browser timezone.

- **Today:** start of the current local day → start of the next local day.
- **Yesterday:** start of the previous local day → start of the current local day.
- **Last week:** the previous completed Sunday-through-Saturday calendar week; start of previous Sunday → start of current Sunday.
- **Last month:** previous completed calendar month; start of previous month → start of current month.
- **Last 2/3/6 months:** rolling calendar-month window from the start of the local day N calendar months before today → start of tomorrow.
- **Last year:** rolling one-calendar-year window from the start of the corresponding local day one year before today → start of tomorrow.
- **Custom:** the user chooses inclusive local calendar dates in the UI; normalize to start of the first selected day → start of the day after the last selected day.

If implementation discovers an already accepted project-wide preset semantics, preserve that instead and document the difference. Do not silently introduce two meanings for the same preset.

### DST rule

Never assume a local day is exactly 24 hours. Compute boundaries in the named IANA timezone. Tests must include at least one daylight-saving transition.

---

## 9. Application timezone source

The dashboard filter must use the configured **application timezone**, not whatever timezone the browser happens to use.

First inspect whether the frontend already receives a safe runtime configuration containing the application timezone.

If an accepted safe mechanism exists, reuse it.

If none exists, add the smallest non-secret runtime configuration surface necessary, for example a `GET /api/ui-config`-style endpoint returning only safe UI configuration such as:

```json
{
  "timezone": "Asia/Jerusalem"
}
```

The exact path/name should follow existing API conventions.

Never serialize or expose the full backend Settings object. No credentials, gateway URLs, tokens, DSNs, usernames, allowlists, or other secret/config internals should leak through a UI-config response.

---

## 10. Backend reusable time-range validation

Phase 12 should create or reuse one backend validation contract for future dashboards.

It should validate:

- `from` is timezone-aware;
- `to` is timezone-aware;
- `from < to`;
- timezone is a valid IANA timezone;
- normalized query code uses `>= from` and `< to`;
- values can be converted to UTC for database comparison without changing the represented interval.

Prefer a reusable Pydantic schema/helper rather than each later dashboard re-parsing query parameters independently.

Do not add a database migration for this.

---

## 11. Frontend time-filter state

Build the time-range selector as shared UI/domain code, not as one page's private widget.

Recommended behavior:

- default preset is explicit and tested; use the existing product default if one exists, otherwise `Last week` is a reasonable dashboard default only if documented;
- selection updates a single resolved range atomically;
- custom date validation prevents `from > to`;
- changing preset/custom range notifies page consumers immediately;
- future dashboard consumers receive the normalized range, not raw select labels;
- state survives ordinary re-renders/navigation according to the chosen shared provider design;
- no global mutable singleton.

A Context/provider + hook is acceptable if it matches the existing frontend architecture. Do not add a new state-management framework solely for Phase 12.

---

## 12. Route/time-filter composition

The shell should allow future routes to opt into a shared dashboard toolbar without forcing it onto pages with different controls.

Examples:

- AI/Home: no dashboard time filter.
- Cloud Statistics dashboard pages: shared time filter.
- DCI statistics: may consume the same shared contract in Phase 20.
- Activity Coordination: Phase 18 owns its week/date navigation and should not be silently replaced by this dashboard selector.

A simple page-frame slot/route metadata flag is sufficient.

---

## 13. Styling/design-system boundary

Phase 12 may introduce a small shared design layer for shell concerns:

- layout widths;
- header/nav spacing;
- typography tokens already used by the app;
- focus/hover/active states;
- responsive breakpoints;
- neutral placeholder/page frame;
- time-filter controls.

Do not perform a broad cosmetic rewrite of Phase 11.

Avoid global selectors that unintentionally alter AI message content, source cards, code spans, or LTR identifiers.

---

## 14. Accessibility and interaction

At minimum:

- semantic navigation landmark;
- buttons/links are keyboard reachable;
- active route uses both visual state and appropriate semantics where practical;
- submenu can be opened/used without pointer-only behavior;
- inputs have labels;
- validation state is understandable;
- focus is visible;
- disabled/future items are not deceptive links.

---

## 15. Expected file areas

Claude must adapt to the repository, but the implementation will likely touch or add equivalents of:

```text
frontend/src/App.tsx
frontend/src/layout/AppShell.tsx
frontend/src/components/navigation/*
frontend/src/features/time-range/*
frontend/src/pages/ComingSoonPage.tsx
frontend/src/types/timeRange.ts
frontend/src/styles/*
frontend/tests/*

backend/app/schemas/time_range.py        # if no equivalent
backend/app/api/routes/ui_config.py      # only if no safe existing source
backend/app/api/router.py                # only for a minimal config route if needed
backend/tests/*                          # validation/config tests

docs/PHASES.md
docs/PROJECT_SPEC.md
docs/phases/12/PHASE_12_PROMPT.md
docs/phases/12/PHASE_12_IMPLEMENTATION.md
```

No migration is expected.

---

## 16. Tests

### Shell/navigation

Test at least:

- AI/Home renders inside the shell;
- every navigation label is present;
- Cloud Statistics submenu exposes the four later dashboard destinations;
- active-route indication;
- client-side route navigation;
- future placeholder does not fetch dashboard data;
- responsive/navigation toggle behavior if a collapsed mode is implemented;
- keyboard interaction for submenu/menu controls.

### Time-range pure/domain tests

Use a fixed clock. Test:

- Today;
- Yesterday;
- previous Sunday–Saturday week;
- previous calendar month;
- 2/3/6 calendar-month rolling presets;
- Last year;
- Custom single day;
- Custom multi-day;
- invalid custom order;
- month/year rollover;
- leap year where relevant;
- DST transition;
- browser timezone differing from application timezone;
- exclusive upper boundary.

### Backend contract

If backend validation/runtime-config code is added, test:

- aware valid range accepted;
- naive timestamp rejected or normalized only if the repository already has an explicit rule;
- `from >= to` rejected;
- invalid IANA zone rejected;
- safe runtime config exposes timezone;
- runtime config cannot expose credential-shaped fields/full settings;
- no database/network call for simple UI config.

### Phase 11 regression

Run the existing Phase 11 frontend tests and relevant assistant/API tests. The shell must not change assistant semantics.

### Full regression

Run repository-standard backend/frontend lint, typecheck, formatting, build and tests, plus `git diff --check`.

---

## 17. Acceptance criteria

Phase 12 is implementation-complete and ready for independent review only when all are true:

1. One shared RTL application shell wraps the existing AI/Home page.
2. AI/Home behavior remains green under its existing tests.
3. Navigation contains the required product areas with truthful implemented/future state.
4. Cloud Statistics exposes the four future dashboard destinations without implementing their analytics.
5. Navigation is responsive and keyboard-usable.
6. One shared dashboard time-range component/domain contract exists.
7. All required presets resolve deterministically in the configured application timezone.
8. API/query semantics are half-open: `from <= t < to`.
9. Custom inclusive UI dates normalize to an exclusive next-day upper boundary.
10. DST behavior does not assume 24-hour local days.
11. Browser timezone cannot silently replace the configured application timezone.
12. A safe runtime timezone source exists without exposing backend secrets.
13. Future dashboard APIs can reuse one validated `{from,to,timezone}` contract.
14. No database migration was introduced unless repository evidence proved one genuinely necessary.
15. No Phase 13+ analytics/data fetching was implemented.
16. Phase 10 and Phase 11 behavior remain unchanged except for shell wrapping/integration needed by Phase 12.
17. Documentation matches the implemented contract.
18. Relevant tests, lint/typecheck/build and regressions are green.
19. Working tree remains uncommitted for independent review unless the user separately authorizes commit.

---

## 18. Independent review focus

The post-implementation reviewer should focus on normal product correctness, especially:

- AI/Home regression after shell wrapping;
- route/nav correctness;
- future-route truthfulness;
- application-timezone authority;
- DST/calendar-boundary calculations;
- half-open range consistency;
- custom-date inclusivity vs API exclusivity;
- frontend/backend time-range agreement;
- secret-free UI configuration;
- absence of Phase 13+ implementation;
- no hidden global filter effect on the assistant.

Do not turn the review into a penetration test.

---

## 19. Required implementation report

Claude should stop before commit and return:

```text
# PHASE 12 IMPLEMENTATION REPORT

1. Repository state
2. Existing Phase 11 frontend reused
3. Shell architecture
4. Navigation/routes
5. Future-route behavior
6. Shared time-range model
7. Exact preset semantics
8. Application timezone source
9. Backend time-range validation
10. AI/Home regression status
11. Accessibility/responsive behavior
12. Backend tests
13. Frontend tests
14. Full regression/build/lint results
15. Documentation changes
16. git diff --check
17. git status --short
18. Known limitations/deferred Phase 13+ work
```

Phase 12 must remain **not FINAL** until independent product-correctness review accepts it. **Satisfied:** the final independent acceptance returned READY FOR PHASE 13, and Phase 12 is now FINAL.
