# CloudVision — Phase 12 Claude Code Prompt

Implement **Phase 12 — Shared Web Layout, Navigation, and Time Filter** only.

Phases 01 through 11 are FINAL. Phase 11 has passed independent Codex acceptance and is closed. Preserve those accepted contracts.

Before editing, read:

- `docs/PHASES.md`
- `docs/PROJECT_SPEC.md`
- `docs/phases/12/PHASE_12_IMPLEMENTATION.md`
- this file
- the current frontend routing/layout/styles
- the Phase 11 AI/Home frontend and tests
- backend settings/timezone/config patterns
- relevant API/Pydantic conventions

Do not assume the repository matches an earlier description. Inspect the current tree first.

---

## Primary goal

Create the reusable CloudVision application shell, Hebrew navigation, and shared dashboard time-range foundation while preserving the Phase 11 AI/Home behavior exactly and avoiding Phase 13+ implementation.

Conceptually:

```text
shared RTL shell
   |
   +-- navigation
   |
   +-- optional dashboard toolbar
   |      +-- shared time range
   |
   +-- routed page content
          +-- AI/Home (already implemented)
          +-- truthful future placeholders only
```

---

## Non-negotiable boundaries

Do NOT implement:

- Change Activity statistics/graphs;
- Incident/Ticket statistics;
- Request statistics;
- Problem statistics;
- Big Project data/timeline;
- Activity Coordination calendar logic;
- Grafana/DCI ingestion or topology;
- Cloud Teams editing;
- cross-dashboard analytics;
- company AI/network cutover.

Do not add fake/demo metrics to make future pages look complete.

No database migration is expected.

Do not commit or push at the end. Stop for independent review.

---

## Step 1 — inspect before editing

Report the actual current structure for:

- frontend router/App;
- AI/Home route and page;
- global and AI-scoped styles;
- frontend dependencies and test tools;
- any existing layout/nav components;
- backend application timezone configuration;
- any existing safe public/runtime configuration endpoint;
- existing shared time-range/query schema if one exists.

Reuse equivalents instead of duplicating them.

---

## Step 2 — shared shell

Introduce the smallest maintainable shared shell around routed pages.

Requirements:

- Hebrew RTL product chrome;
- reusable header/navigation;
- routed page outlet/content;
- optional toolbar/page-frame composition for future dashboard pages;
- desktop-first, responsive behavior;
- keyboard-usable navigation;
- no full-page reload for internal navigation;
- no broad CSS regression to Phase 11.

The existing AI/Home page must be wrapped, not rewritten.

---

## Step 3 — navigation

Provide this information architecture with Hebrew product labels:

1. AI / Home
2. Cloud Statistics
   - Change Activity Dashboard
   - Ticket / Incident Dashboard
   - Request Dashboard
   - Problem Dashboard
3. Big Project
4. Activity Coordination
5. DCI
6. Cloud Teams

Use one source of navigation metadata if practical.

Requirements:

- active route indication;
- deterministic Cloud Statistics submenu;
- keyboard access;
- responsive behavior;
- truthful future state.

For pages owned by future phases, use one reusable neutral placeholder if a route target is required. The placeholder may name the future phase, but must not fetch data, render charts, or implement business logic.

---

## Step 4 — preserve Phase 11

Do not change assistant correctness semantics.

Re-run Phase 11 UI/API regressions after shell integration.

The dashboard filter must not become implicit assistant context. Do not inject dashboard `from/to` into assistant requests or conversation state.

Preserve Phase 11 per-turn timezone behavior.

---

## Step 5 — shared time-range model

Implement/reuse one shared normalized representation:

```json
{
  "from": "ISO-8601 timestamp",
  "to": "ISO-8601 timestamp",
  "timezone": "IANA timezone"
}
```

All consumers use half-open semantics:

```text
from <= timestamp < to
```

Required presets:

- Custom
- Today
- Yesterday
- Last week
- Last month
- Last 2 months
- Last 3 months
- Last 6 months
- Last year

Use Hebrew UI labels.

---

## Step 6 — exact preset semantics

Unless the repository already has an accepted contradictory contract, implement the Phase 12 plan semantics:

- Today: start current local day → start next local day.
- Yesterday: start previous local day → start current local day.
- Last week: previous completed Sunday–Saturday week.
- Last month: previous completed calendar month.
- Last 2/3/6 months: start of local day N calendar months before today → start of tomorrow.
- Last year: start of corresponding local day one year before today → start of tomorrow.
- Custom: inclusive local UI dates → `[start first day, start day-after-last)`.

Compute boundaries in the configured application IANA timezone.

Do NOT assume 24-hour days. Add DST tests.

Do NOT use the browser timezone as the authority.

If the repository already encodes a different accepted preset meaning, stop and report the conflict before silently changing it.

---

## Step 7 — application timezone delivery

Find the existing safe way the frontend learns the application timezone.

If it exists, reuse it.

If none exists, add the smallest safe runtime UI-config surface following repository conventions. It may expose the application timezone and other genuinely safe UI-only values only if needed.

Never return the full Settings object.

Do not expose:

- passwords;
- API keys/tokens;
- DSNs;
- usernames;
- private gateway URLs unless already explicitly public-by-design;
- internal allowlists;
- secret environment names/values.

Add a regression test that the UI-config response is intentionally allow-listed.

---

## Step 8 — backend time-range validation

If no accepted reusable equivalent exists, add one small Pydantic/domain contract for future dashboard endpoints.

Validate:

- aware `from`;
- aware `to`;
- `from < to`;
- valid IANA timezone;
- half-open query semantics.

Do not create analytics endpoints just to demonstrate it.

Do not create a migration.

---

## Step 9 — frontend time-range component

Build the selector as shared code, not private code inside a future dashboard.

Use the current frontend architecture; do not add a new state-management framework solely for this.

Requirements:

- preset selection;
- custom start/end dates;
- validation;
- one resolved range update;
- application timezone visible or inspectable where useful;
- consumers receive normalized `from/to/timezone`;
- no formatted display string is used as an API timestamp.

Keep page/filter state deterministic under re-renders and route transitions according to the chosen provider/page-frame design.

---

## Step 10 — time filter placement

Do not force the filter onto every page.

Expected ownership:

- AI/Home: no shared dashboard filter.
- future Cloud Statistics pages: use it.
- DCI historical statistics may reuse it in Phase 20.
- Activity Coordination keeps its Phase 18 week navigation.

Implement a simple toolbar/route opt-in mechanism sufficient for future phases.

---

## Step 11 — tests

Use a fixed clock for date calculations.

### Frontend shell/navigation

Test:

- AI/Home inside shell;
- required nav labels;
- active route;
- Cloud Statistics submenu;
- navigation without reload;
- future placeholder truthfulness;
- keyboard interaction;
- responsive/collapsed behavior if implemented.

### Time-range tests

Test:

- Today;
- Yesterday;
- previous Sunday–Saturday week;
- previous calendar month;
- 2/3/6 month windows;
- Last year;
- custom one-day and multi-day;
- invalid custom order;
- leap/calendar rollover;
- DST transition;
- browser timezone different from application timezone;
- exclusive end boundary.

### Backend tests if code added

Test:

- normalized valid range;
- naive/invalid timestamps under the chosen contract;
- invalid range order;
- invalid IANA timezone;
- safe UI-config allowlist;
- no secret-shaped fields.

### Regression

Run:

- existing Phase 11 frontend tests;
- relevant assistant/API tests;
- frontend typecheck/lint/format/build;
- backend tests affected by any new schema/route;
- Ruff;
- repository-standard full regressions where practical;
- `git diff --check`.

Do not claim skipped database tests as passed.

---

## Acceptance conditions

Before reporting implementation complete, prove:

1. shared RTL shell exists;
2. AI/Home still works unchanged;
3. navigation is correct and responsive;
4. future navigation is truthful, not fake implementation;
5. time filter has all required presets;
6. app timezone, not browser timezone, controls boundaries;
7. all API ranges are half-open;
8. custom end date is converted to the next-day exclusive boundary;
9. DST is tested without 24-hour assumptions;
10. safe runtime timezone configuration exposes no secrets;
11. future dashboard endpoints can reuse one validation contract;
12. dashboard time state does not alter assistant questions;
13. no Phase 13+ business feature is implemented;
14. no migration was added unless a real repository constraint required one and was explicitly reported;
15. tests/build/lint/typecheck are green;
16. documentation matches implementation.

---

## Stop condition

Do NOT commit.

Do NOT push.

Do NOT mark Phase 12 FINAL.

Do NOT start Phase 13.

Return a complete implementation report and stop for independent Codex review.

Required report format:

```text
# PHASE 12 IMPLEMENTATION REPORT

## 1. Repository / starting state
## 2. Existing Phase 11 frontend reused
## 3. Shared shell architecture
## 4. Navigation and routes
## 5. Future-page placeholder behavior
## 6. Shared time-range type/state
## 7. Preset semantics and boundaries
## 8. Application timezone source
## 9. Backend validation/config surface
## 10. AI/Home regression proof
## 11. Accessibility/responsive behavior
## 12. Test results
## 13. Lint/typecheck/build results
## 14. Phase 13+ boundary proof
## 15. Documentation changes
## 16. git diff --check
## 17. git status --short / diff --stat
## 18. Remaining limitations
```
