# CLOUDVISION — PHASE 16.1 CROSS-DASHBOARD STABILIZATION & FINAL PHASE 15/16 CLOSURE

## Mode
IMPLEMENTATION / REMEDIATION TASK FOR CLAUDE

## Repository
`C:\VSCode Projects\CloudVision`

## Purpose

This is the single consolidated stabilization pass for the current CloudVision dashboards.

It must close, together:

- all remaining Phase 15 correctness findings,
- all open Phase 16 Codex findings,
- all user-reported Changes defects and UX requests,
- the current Problem Dashboard runtime/integration issue,
- Tickets/Requests team-resolution problems,
- the requested AI visual redesign,
- the requested Changes visual-background redesign,
- source-logo improvements,
- cross-dashboard regression hardening.

Do not create another sub-phase for these items.

Do not stop after patching individual symptoms.

The goal is to reach one clean feature branch that is ready for one final independent Codex review.

---

# 1. REQUIRED BASELINE / REPOSITORY GATE

Before changing any file, inspect and report the actual repository state.

Phase 16 was implemented on:

`phase-16-problem-dashboard`

Expected Phase 16 implementation HEAD:

`77e8c5a29ca4ef417966351c08c039857f18d563`

The earlier Phase 15 remediation baseline was:

`796a1bb172ee9e11d330272f23edc46e635aa481`

Create or continue a dedicated stabilization branch:

`phase-16.1-stabilization`

Prefer branching from the complete Phase 16 implementation so this task contains the final Problem Dashboard plus all stabilizations.

Do NOT merge into `main` during this task.

Do NOT reset or discard unrelated work.

Before editing, record:

- current branch,
- current HEAD,
- origin branch,
- tracked worktree state,
- untracked files,
- `git diff --check`,
- whether any Phase 15 remediation work exists on another branch/worktree.

If another branch contains relevant unmerged Phase 15 remediation, inspect it carefully and integrate only intentional changes.

---

# 2. BINDING VISUAL REFERENCES

The following files are approved golden visual references and MUST be inspected directly before implementing UI changes:

## AI
`C:\VSCode Projects\CloudVision\visual-references\page-ai2.png`

## Changes
`C:\VSCode Projects\CloudVision\visual-references\page-changes2.png`

Do not infer the design only from old CSS or memory.

Use the images as visual direction for:

- background treatment,
- surface translucency,
- page color atmosphere,
- spacing,
- hierarchy,
- fixed/sticky composition.

The references are visual contracts, not sources of fake data.

No screenshot values may be hard-coded into runtime.

---

# 3. AI PAGE — NEW VISUAL BACKGROUND

Update the AI page background to follow:

`visual-references/page-ai2.png`

Required visual direction:

- large soft multi-color gradient across the entire AI content area,
- warm pink/coral glow toward the upper-right/top region,
- lavender/purple through the center,
- deeper saturated blue toward the lower page,
- smooth diffused transitions,
- no harsh diagonal bands,
- no noisy texture,
- no fake glass gimmicks that reduce readability,
- keep the existing dark-blue global top navigation.

The AI hero/header card should visually fit the reference:

- translucent/soft white surface,
- rounded corners,
- strong readable `AI` title,
- subtitle readable over the gradient,
- appropriate contrast.

Do not alter AI business logic, retrieval, sessions, source provenance, or model behavior just to achieve the visual change.

---

# 4. AI PAGE — PREVIOUS CONVERSATIONS COLORS

Restyle the previous-conversations/history sidebar according to `page-ai2.png`.

Required:

- pale lavender/pink translucent sidebar surface,
- low-contrast soft conversation rows,
- readable dark-blue/indigo text,
- section headings visually stronger,
- current/active conversation clearly distinguishable,
- search and "new conversation" button remain easy to use,
- preserve exact history/session behavior,
- preserve delete/menu behavior,
- preserve RTL.

Do not make old conversations unreadable on the new gradient.

The conversation-history pane may scroll independently if needed.

---

# 5. AI PAGE — FIXED BOTTOM QUESTION SUGGESTIONS + COMPOSER

The following must remain anchored at the BOTTOM of the AI main content area while conversation content scrolls:

- the "questions worth trying" / suggested-question cards,
- the chat composer/input,
- the Send button.

Desired behavior is comparable to a modern GPT chat layout.

Required implementation behavior:

- the bottom dock stays visible while the conversation scrolls,
- the message area scrolls independently above it,
- the dock belongs to the AI main pane, not over the global sidebar/navigation,
- no overlap with the history sidebar,
- no message is hidden underneath the dock,
- message-scroll container gets sufficient bottom padding equal to the dock height,
- input remains focusable and usable,
- Send button remains visible,
- suggested question cards remain accessible,
- RTL correct,
- on long conversations the bottom controls remain fixed,
- preserve current submit/loading/disabled semantics,
- do not duplicate the composer.

Desktop reference should match the composition in `page-ai2.png`.

At narrower widths:

- adapt the suggestion cards responsively,
- do not introduce horizontal page overflow,
- preserve the fixed/sticky bottom behavior.

Add browser tests for actual scroll behavior.

---

# 6. CHANGES PAGE — NEW BACKGROUND

Update the Changes page background to follow:

`visual-references/page-changes2.png`

The user’s earlier sentence mentioning "AI" in this Changes section is interpreted as a typo: the requested background change is for the Changes page.

Required visual direction:

- very light blue/white page base,
- soft blue glow/gradient around the outer page edges,
- main dashboard surfaces remain clean white cards,
- dark-blue global top navigation remains,
- strong contrast and legibility,
- avoid turning all individual cards blue,
- do not replace the accepted chart/card layout.

Only the background/atmosphere should move toward the new visual reference unless another explicit requirement below changes layout.

---

# 7. CHANGES — STICKY PAGE HEADER / FILTER REGION

On `/statistics/changes`, keep ALL of the following visible while scrolling:

- title `פעילויות`,
- link icon beside the title,
- subtitle `מעקב וניהול פעילויות הענן של הארגון`,
- `טווח זמן`,
- `שם צוות`.

Requirements:

- one sticky region,
- no duplicated title/filter UI,
- correct top offset below global navigation,
- opaque/translucent background sufficient to prevent chart bleed-through,
- no content hiding underneath,
- preserve RTL,
- preserve current main field styling,
- preserve current dimensions of `טווח זמן` and `שם צוות`,
- no horizontal overflow,
- focus/navigation remains correct,
- sticky state tested during real scrolling.

---

# 8. CHANGES — CUSTOM DATE FIELDS LAYOUT

When:

`טווח זמן = טווח מותאם`

the generated sub-fields:

- `מתאריך`
- `עד תאריך`

must appear to the RIGHT of the main `טווח זמן` field in RTL layout rather than underneath it.

Requirements:

- desktop: same logical row when space permits,
- custom sub-fields narrower than `טווח זמן`,
- custom sub-fields narrower than `שם צוות`,
- do NOT change width/styling of `טווח זמן`,
- do NOT change width/styling of `שם צוות`,
- preserve date icons,
- preserve labels,
- responsive controlled wrap on narrower widths,
- no overflow.

---

# 9. CLOUDVISION KNOWLEDGE SOURCES — OFFICIAL LOGOS

In:

`מקורות הידע של CloudVision`

use OFFICIAL recognizable brand logos for:

- WhatsApp,
- ServiceNow,
- Grafana.

Requirements:

- use official brand marks,
- store assets locally in the project,
- no runtime hotlinking,
- preserve source name next to the logo,
- preserve source connection/freshness/status semantics,
- do not imply Grafana is connected if it is not,
- use appropriate alt/aria handling,
- do not replace status dots with brand logos,
- logos should fit the CloudVision UI cleanly.

Do not use generic chat/database/dashboard icons for these three sources.

---

# 10. CHANGES — REVERSE ACTIVITY-TYPE COLOR ORDER

In:

`סוגי הפעילויות לפי צוות`

reverse the existing palette ORDER.

Requirements:

- only reverse color sequence,
- do not reverse data values,
- do not rename categories,
- do not remap category meaning,
- legend remains logically correct,
- no user-facing `לא סווג`,
- fallback remains `תחזוקה`.

Add a regression test that verifies category→color mapping after reversal.

---

# 11. CHANGES — COLLAPSED TOP-TABLE GEOMETRY

For both:

- `הפעילויות עם האיחור הגדול ביותר`
- `הפעילויות עם אחוז החריגה ביותר`

when collapsed with the small arrow:

- the collapsed reopen/header bar must move upward naturally,
- it must sit directly below its related chart axis/footer text,
- the large empty table-height gap must disappear,
- collapsed table body contributes zero reserved vertical space,
- reopen bar remains clickable,
- expanding restores full table without layout jumps,
- both panels independent.

Specifically:

- delay panel reopen bar sits under `איחור ממוצע (שעות)`,
- overrun panel reopen bar sits under `חריגה מהמתוכנן (%)`.

Do not hard-code viewport-specific offsets.

Use normal document/grid flow.

---

# 12. CHANGES — CHART FOOTER LABEL EMPHASIS / SPACING

For:

- `חריגה מהמתוכנן (%)`
- `איחור ממוצע (שעות)`

make the text slightly more prominent.

Also create approximately 1 cm of visible breathing room between the footer/axis text and the table or collapsed-table control below it.

Use responsive spacing tokens/rem/px consistent with the design system.

Do not use a brittle literal physical `1cm` CSS unit if project conventions favor logical spacing.

---

# 13. CHART ANIMATIONS ACROSS DASHBOARDS

Add tasteful data-entrance/update animation across:

- Changes,
- Problems,
- Tickets,
- Requests.

Requirements:

- first successful load animates,
- meaningful filter/data updates animate,
- bars grow from baseline,
- lines/areas reveal smoothly,
- no fake values during transition,
- no animation on loading/error placeholders,
- no layout shift,
- do not delay usability,
- honor `prefers-reduced-motion`,
- reduced-motion disables/reduces nonessential animation.

Technology preference:

1. reuse existing chart-library animation,
2. reuse existing animation dependency if present,
3. CSS/Web Animations API,
4. only add GSAP if genuinely necessary.

Do not add a heavy dependency merely for simple bar/area transitions.

---

# 14. CHANGES — TOP-TABLE FINAL POPULATION RULE

This rule is final and applies IDENTICALLY to BOTH tables:

- `הפעילויות עם האיחור הגדול ביותר`
- `הפעילויות עם אחוז החריגה ביותר`

Canonical population:

1. use current dashboard filters,
2. EXCLUDE canceled Changes first,
3. rank every remaining eligible activity by the relevant metric DESC,
4. ZERO metric values remain eligible,
5. return up to 10,
6. if fewer than 10 positive values exist, fill remaining slots with zero-valued eligible activities,
7. if all values are zero, still show up to 10 eligible activities,
8. if >=10 eligible non-canceled activities exist, table should contain 10 rows,
9. if <10 exist, show all,
10. canceled rows NEVER appear.

After a visible Top record changes to canceled:

- it disappears after sync/refetch,
- ranking is recomputed,
- next eligible row fills the list.

Do not:

- `LIMIT 10` then remove canceled,
- remove zero rows in frontend,
- use different population logic between the two tables.

Add deterministic tie-breaker.

Recommended final tie-break:

1. metric DESC,
2. relevant source timestamp DESC,
3. `sys_id`.

Document actual chosen tie-breaker.

---

# 15. CHANGES — TWO-LINE TABLE ROWS

For both Top tables:

- every data row must support a consistent two-line activity-name presentation,
- keep tabular structure,
- keep other columns aligned,
- long activity name clamps/wraps to two lines,
- consistent row height,
- full name accessible through tooltip/title/detail,
- record number remains readable,
- no horizontal layout break.

Do not transform the table into cards.

---

# 16. PHASE 15 OPEN FINDING — SERVICENOW LIFECYCLE LINK TIME PARITY

Close:

`CV-15.6-CP-001`

Current defect:

dashboard/API keeps exact rolling instants, but lifecycle ServiceNow link truncates to dates.

Required invariant:

`dashboard lifecycle population == ServiceNow lifecycle-link population`

for:

- from,
- to,
- lifecycle state,
- team filter,
- any shared filter.

Example:

API:
`2026-08-05T09:30:17.123Z`
→
`2026-08-12T09:30:17.123Z`

ServiceNow link must preserve equivalent instants at the accepted source precision.

It must NOT reduce to:

`2026-08-05`
→
`2026-08-12`

Audit:

- `ChangeLifecycleFlow.tsx`,
- `serviceNowLinks.ts`,
- shared range resolver,
- source timezone conventions,
- ServiceNow datetime query precision.

Tests must assert ACTUAL BOUNDARY VALUES.

Cover:

- last_week,
- last_month,
- custom non-midnight,
- current-day upper bound,
- state,
- team,
- URL sanitization,
- no credentials.

---

# 17. PHASE 15 OPEN FINDING — ATOMICITY REGRESSION GUARD

Close:

`CV-15-TEST-001`

Production implementation appears atomic, but the guard is insufficient.

Required mutation sensitivity:

## Negative control A
mirror commits first, cursor later.

Result:
committed atomicity regression test MUST fail.

## Negative control B
cursor commits first, mirror later.

Result:
committed atomicity regression test MUST fail.

## Healthy implementation
tests PASS.

Fresh PostgreSQL connections/sessions must verify durability.

Do not commit the temporary mutation code.

Preserve:

- post-commit derivative-index recovery coverage,
- GET-only,
- cursor semantics.

Final report must include exact negative-control results.

---

# 18. PHASE 16 CODEX FINDING — NULL DRILL-DOWN PARITY

Close:

`CV-16-001 — P2`

Current defect:

NULL state/team/service chart buckets cannot be represented distinctly from "no filter".

Observed Phase 16 Codex evidence:

- "No team" chart count 7 → drill-down 33,
- "No service" chart count 13 → drill-down 33,
- same issue reproduced for NULL state.

Required design:

the request contract MUST distinguish:

- filter absent = do not filter,
- filter value = match that identity/value,
- explicit NULL bucket = `IS NULL`.

Implement explicit nullable filter semantics end-to-end across:

- frontend query state,
- query key,
- URL/request serialization,
- backend API parsing,
- analytics service,
- SQL.

Do not use `None` ambiguously for both absent and explicit NULL.

Possible patterns:

- explicit sentinel token (`__null__`) at API boundary translated safely to SQL `IS NULL`,
- structured filter mode,
- explicit booleans like `team_is_null=true`.

Choose one clean repository-consistent contract.

Required parity tests:

For EACH nullable dimension:

- state,
- assignment_group/team,
- business_service/service,

create mixed population and verify:

`chart bucket count == drill-down total`

for:

- a non-null bucket,
- explicit NULL bucket,
- no filter.

Also verify query keys distinguish all three cases.

---

# 19. PHASE 16 CODEX FINDING — ZERO RESOLUTION DURATION

Close:

`CV-16-002 — P2`

Current defect:

equal non-null timestamps produce a measured duration of `0`, but SQL/frontend treat it as unavailable.

Incorrect logic includes behavior equivalent to:

`NULLIF(GREATEST(delta, 0), 0)`

Required formula:

if:

- `opened_at` missing → unavailable,
- `resolved_at` missing → unavailable,
- `resolved_at < opened_at` → invalid/excluded,
- `resolved_at == opened_at` → VALID measured zero,
- `resolved_at > opened_at` → valid positive duration.

Preserve measured zero.

Required example:

durations:
- 0 seconds,
- 7200 seconds,
- -1 invalid.

Expected:

- contributing_count = 2,
- average_seconds = 3600,
- zero-duration detail = `0`,
- invalid negative excluded.

Fix consistently across:

- SQL calculation,
- summary aggregation,
- resolution ranking/detail,
- API schema/validation,
- frontend runtime validation,
- frontend rendering,
- tests.

Do not turn genuine unavailable values into zero.

---

# 20. PHASE 16 RUNTIME — OLD BACKEND / MISSING ROUTES

Codex reproduced the user-visible Problems failure.

Observed:

existing backend on port 8000:
Problem analytics endpoints → 404.

Fresh backend from the reviewed Phase 16 commit:
same endpoints → 200.

Root cause:
old in-memory backend/version mismatch.

This is an operational/runtime-version issue, not a missing database column.

Required remediation:

- stop/reload/restart the user-facing backend intentionally from the stabilization checkout,
- use repository venv,
- verify `/openapi.json` contains all Problem analytics routes,
- verify all Problem endpoints return expected status against DEVELOPMENT,
- verify frontend is pointed to the intended backend,
- do not kill unrelated Python processes,
- identify exact process before stopping it,
- document PID/command line used if process tooling is available.

Do NOT mask 404 with frontend fake data.

After restart, browser `/statistics/problems` must use the correct backend and render successfully.

---

# 21. PHASE 16 TEST QUALITY HARDENING

Codex found meaningful weak tests.

Address the following where directly tied to Phase 16 acceptance:

## NULL drill-down
Add true end-to-end parity tests for explicit NULL buckets.

## Zero duration
Replace old test that incorrectly asserts equal timestamps are invalid.

## Bounded records
Current weak test inserts only six records and asserts result <=50.

Strengthen so removal of the service-layer cap would be detected.

Use >50 records and assert actual cap behavior.

## Runtime route verification
Add at least one meaningful runtime/API application test proving the FastAPI app exposes Phase 16 routes from the constructed application, not only route-source inspection.

This cannot prove an old user process is restarted, but it should detect registration regression in a fresh app.

Do not overbuild test infrastructure.

---

# 22. PROBLEMS PAGE — FINAL ACCEPTANCE

After findings/remediation:

verify:

- all Problem API endpoints load,
- no blanket `לא הצלחתי לטעון...` state,
- real DEVELOPMENT data,
- NULL drill-down parity,
- zero-duration semantics,
- shared time filter,
- state/team/service charts,
- open-longest,
- resolution metrics,
- ServiceNow record links,
- WhatsApp detail,
- RTL,
- error/loading/empty/zero/unavailable remain distinct.

No fake data.

---

# 23. TICKETS / REQUESTS — `צוות לא ממופה`

User reports every row/bar shows:

`צוות לא ממופה`

on Tickets and Requests.

Reproduce first.

Trace `assignment_group` end-to-end for:

- Incident/Tickets,
- Request Items.

Audit:

- mirror storage,
- source identity/reference semantics,
- team resolver,
- DEVELOPMENT values,
- API payload,
- frontend.

Required:

- reuse ONE shared ServiceNow assignment-group resolver where compatible,
- aggregate by stable identity before display resolution,
- do not create Phase 21 teams,
- do not overwrite source identity,
- batch resolution,
- avoid N+1.

Resolution priority:

1. real accepted display name if available,
2. resolved canonical name from shared identity metadata,
3. truthful unique fallback.

If unresolved, DO NOT render all distinct groups identically.

Use:

`צוות לא ממופה · <short-id>`

or equivalent unique stable fallback.

Apply consistent semantics across Tickets, Requests, and Problems where source contract matches.

---

# 24. CROSS-DASHBOARD TEAM CONSISTENCY

Perform focused audit across:

- Problems,
- Tickets,
- Requests.

For the same assignment_group identity, display semantics should be consistent.

Do not allow:

- Problems to use `צוות לא ממופה · ab12cd34`,
- Tickets to use plain `צוות לא ממופה`,
- Requests to invent a different team name,

for the same unresolved source identity.

Add cross-dashboard contract tests.

---

# 25. CHANGES / PROBLEMS / TICKETS / REQUESTS CONSISTENCY SWEEP

Check and stabilize:

- shared time ranges,
- shared source-status semantics,
- ServiceNow public-link construction,
- loading/error/empty/zero,
- no fake data,
- no frontend authoritative re-aggregation,
- RTL,
- accessibility,
- no duplicate source counting,
- truthful unresolved identities.

Do not expand into DCI or Phase 17+.

---

# 26. BROWSER VERIFICATION — MANDATORY

Use real browser verification against DEVELOPMENT after all fixes.

Required routes:

- AI page,
- `/statistics/changes`,
- `/statistics/problems`,
- Tickets,
- Requests.

Viewports:

- approximately `1449x1086`,
- approximately `900x1000`.

## AI verify
- background visually follows `page-ai2.png`,
- history colors visually follow reference,
- suggested questions fixed at bottom,
- composer fixed at bottom,
- long conversation scrolls without hiding messages,
- history sidebar remains usable,
- no horizontal overflow,
- no console errors.

## Changes verify
- background visually follows `page-changes2.png`,
- sticky header during actual scroll,
- custom date fields to right,
- official source logos,
- reversed activity palette,
- collapsed panels remove gap,
- footer label spacing,
- animations,
- two-line rows,
- canceled refill,
- zero rows fill tables,
- exact lifecycle ServiceNow link boundaries.

## Problems verify
- correct backend routes live,
- no blanket panel failures,
- NULL drill-down counts match,
- zero-duration behavior verified with test fixture/runtime where possible.

## Tickets/Requests verify
- real team names where resolvable,
- unique truthful fallback where unresolved.

No console errors.

---

# 27. SECURITY / BOUNDARIES

Must remain:

- ServiceNow GET-only,
- no credentials in browser,
- no Basic Auth exposure,
- no ServiceNow mutation,
- no DEVELOPMENT reset,
- no fake data,
- no unnecessary RAG rebuild,
- no DCI implementation,
- no Phase 17+,
- no Phase 21 team creation.

Official source logos must be local static assets only.

---

# 28. TEST EXECUTION

Do NOT run concurrent pytest processes against the same `cloudvision_test`.

## Backend focused
Run focused tests for:

- Change Top-table ranking,
- cancellation/refill,
- zero metrics,
- lifecycle-link parity,
- atomicity negative controls,
- Problem NULL drill-down,
- Problem zero-duration,
- Problem analytics/API,
- team resolution,
- ServiceNow read-only.

## Backend full

- `pytest -m "not integration"`
- full PostgreSQL suite

## Frontend focused

- AI layout/scroll behavior,
- Changes,
- Problems,
- Tickets,
- Requests,
- TimeRangeProvider,
- KnowledgeSources,
- ServiceNow link generation,
- chart animation/reduced-motion.

## Frontend full

- Vitest,
- typecheck,
- lint,
- build.

## Quality

- Ruff check,
- Ruff format --check,
- `git diff --check`.

If migration:
- Alembic heads/current/check,
- data dictionary regeneration.

---

# 29. COMPLETION BAR

Do not declare complete merely because tests pass.

Completion requires all of the following:

- AI background/history/bottom-dock behavior verified visually,
- Changes background and all user-reported Changes issues fixed,
- official source logos present,
- Phase 15 lifecycle-link P2 closed,
- Phase 15 atomicity guard mutation-sensitive,
- Phase 16 NULL drill-down P2 closed,
- Phase 16 zero-duration P2 closed,
- correct Phase 16 backend actually running,
- Problems page works live,
- Tickets/Requests team identity display stabilized,
- cross-dashboard regression checks green,
- browser verification green,
- full suites green,
- no known P0/P1/P2 remains from this task.

If you discover another related real defect during validation, fix it before completion.

---

# 30. COMMIT / PUSH

Commit on:

`phase-16.1-stabilization`

Suggested commit:

`fix: stabilize dashboards and close phase 15 16 gaps`

Push the feature branch.

Do NOT merge to `main` yet.

One independent Codex review follows.

---

# 31. REQUIRED FINAL REPORT

Return exactly:

# CLOUDVISION PHASE 16.1 STABILIZATION REPORT

## Repository
- base HEAD
- stabilization branch
- final HEAD
- origin branch
- worktree

## Visual references
- page-ai2.png inspected
- page-changes2.png inspected
- visual differences implemented

## AI
- background
- history sidebar colors
- fixed suggestions
- fixed composer
- scrolling behavior
- responsive behavior
- browser proof
- status

## Changes
For every Changes requirement:
- reproduction
- root cause
- implementation
- browser proof
- status

## Top-table contract
- canceled exclusion
- zero inclusion
- refill to 10
- tie-breaker
- delay proof
- overrun proof

## Phase 15 closure
### CV-15.6-CP-001
- boundary parity proof
- status
### CV-15-TEST-001
- healthy result
- mirror-first negative control
- cursor-first negative control
- status

## Phase 16 Codex closure
### CV-16-001
- NULL filter contract
- state parity
- team parity
- service parity
- status
### CV-16-002
- zero-duration formula
- average/count proof
- status

## Problem runtime
- old process/root cause
- restart/reload process
- OpenAPI proof
- DEVELOPMENT browser proof

## Tickets / Requests teams
- source representation
- resolver
- resolved coverage
- unresolved fallback
- cross-dashboard consistency

## Knowledge sources
- official WhatsApp logo
- official ServiceNow logo
- official Grafana logo
- local asset proof
- truthful connection states

## Animations
- implementation
- reduced motion
- affected charts

## Cross-dashboard consistency
PASS/FAIL:
- time range
- team identity
- ServiceNow links
- loading/error/empty/zero
- source authority
- no fake data
- RTL/accessibility

## Tests
Exact commands and exact results.

## Browser verification
- routes
- viewports
- network
- console
- screenshots/visual verification

## Security / boundaries
PASS/FAIL:
- ServiceNow GET-only
- no secrets
- no DEVELOPMENT reset
- no fake data
- no DCI
- no Phase 17+
- no Phase 21
- no unnecessary RAG rebuild

## Remaining issues
If none:
`None`

Otherwise list every remaining issue and severity.

## Final status

Only if everything is genuinely resolved:

`CLOUDVISION PHASE 16.1 STABILIZATION COMPLETE — READY FOR FINAL CODEX REVIEW`

Otherwise:

`CLOUDVISION PHASE 16.1 STABILIZATION INCOMPLETE — REMEDIATION REQUIRED`
