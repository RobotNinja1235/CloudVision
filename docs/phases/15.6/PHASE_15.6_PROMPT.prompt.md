# CLOUDVISION — PHASE 15.6 PROMPT

## Phase
**15.6 — Full Visual Redesign**

## Repository
`C:\VSCode Projects\CloudVision`

## Accepted baseline
The Phase 15.2–15.5 AI/knowledge bundle has passed the final independent Codex acceptance gate.

Expected baseline commit:

`8fe71258e0824a69506e411cf0e77ff7ff2edb34`

Before modifying anything, confirm:
- repository is `C:/VSCode Projects/CloudVision`
- branch is `main`
- `HEAD == origin/main`
- tracked worktree is clean
- current HEAD matches the accepted baseline unless a newer explicitly approved commit exists

Read completely:
`docs/phases/15.6/PHASE_15.6_PROMPT.implementation.md`

## Objective
Perform the approved **full visual redesign** of CloudVision while preserving all accepted behavior from Phases 15.1–15.5.

This phase is primarily frontend/UI. Do not redesign backend architecture.

## Primary visual references
Use these repository files as the primary visual source of truth:
- `visual-references/page-ai.png`
- `visual-references/page-changes.png`

### page-ai.png
Use for:
- global shell/header/nav language
- AI layout
- sidebar proportions
- spacing/typography
- source-card treatment
- status popup placement
- premium enterprise feel

### page-changes.png
Use for:
- data-heavy layouts
- filters
- KPI cards
- tables/lists
- status chips
- summary/detail hierarchy

Do not invent a different design system.

## Binding navigation
Visible navigation labels:
`סטטיסטיקות הענן · פעילויות · תקלות · טיקטים · לצוותי הענן`

AI remains accessible according to the accepted current product structure.

## Binding terminology
Preserve:
- `problem` = `תקלות`
- `incident` = `טיקטים`
- Changes = `פעילויות`
- Cloud Teams = `לצוותי הענן`
- AI page title exactly `AI`
- no `בית / AI`
- Change fallback = `תחזוקה`
- no user-facing `לא סווג`

## Required page families
Redesign all implemented user-facing page families consistently, including:
1. global shell/header/navigation
2. cloud statistics/dashboard
3. פעילויות
4. תקלות
5. טיקטים
6. AI
7. לצוותי הענן
8. Knowledge Management
9. implemented record detail/list states
10. loading/error/empty states

Do not create fake pages for intentionally unimplemented routes.

## Changes / פעילויות requirements
Use the approved lifecycle color semantics:
- נפתח — default/original
- ממתין לאישור — yellow
- ממתין לביצוע — green
- בביצוע — blue
- הסתיימו — gray

Use:
- `לא הועבר למנכ״ל`

Do not use:
- `(חדשות)`

Overrun percentages must be explicit and include values.
Record numbers remain ServiceNow links where supported.
Do not surface raw `Asia/Jerusalem`.
Preserve accepted last-week/last-month date semantics.

## AI requirements
Title exactly:
`AI`

No breadcrumb:
`בית / AI`

Preserve:
- persistent history sidebar
- new chat
- search
- today/yesterday/7 days/older groups
- rename/delete
- reopen/continue
- exact per-message sources

Preserve source classes:
- ServiceNow
- WhatsApp
- ידע ארגוני
- ידע כללי

Knowledge-source popup title exactly:
`מקורות הידע של CloudVision`

Rows:
- Whatsapp
- ServiceNow
- Grafana DCI Dashboard

Keep status truthful. Do not fake Grafana connectivity.

## Knowledge Management
Remains under:
`לצוותי הענן`

Redesign only the UI. Preserve:
- customers/projects
- systems
- system-service usage
- directional dependencies
- structured service knowledge
- general knowledge as read-only reference
- ServiceNow source facts visibly read-only
- no create-service path

Do not implement Phase 21 team/org management.

## Global visual goals
The redesign should feel:
- modern
- executive-ready
- premium enterprise
- clean
- restrained
- readable
- consistent
- RTL-first
- demo-ready
- operationally dense without looking like raw admin tooling

Avoid excessive gradients, neon, glassmorphism everywhere, giant empty areas, fake KPI data, and inconsistent visual primitives.

## Responsive / accessibility
Support desktop, common laptop widths, and narrower tablet/small-desktop widths.

Preserve:
- RTL
- keyboard navigation
- focus states
- accessible labels
- dialogs/tabs
- non-color-only statuses
- readable contrast
- no unlabeled icon-only actions

Do not regress Phase 15.5 tab keyboard behavior.

## Component approach
Audit existing components first.
Prefer shared primitives for:
- page shell
- header/nav
- cards
- chips
- buttons
- inputs
- tabs
- tables
- dialogs
- empty/loading/error states
- section headers
- source badges

Do not rewrite business logic merely for styling.

## Data truth
Do not fabricate metrics or records to match mockups.
If a visual region has no real data contract, keep the UI truthful rather than inventing backend data.

## Preserve architecture
Do not regress:
- Phase 15.1 E5/raw-query/fail-closed/change semantics
- Phase 15.2 sessions/history/source status
- Phase 15.3 cmdb_ci_service authority
- Phase 15.4 WhatsApp/offline knowledge/source precedence
- Phase 15.5 knowledge boundaries, company revisions, stale-worker protection, publication barrier, dependency freshness, targeted/full equivalence
- ServiceNow GET-only

## Boundaries
Do NOT start:
- Phase 15.7
- Phase 15.8
- Phase 16
- Phase 21

Do not:
- rebuild RAG for visual changes
- retrain models
- ingest Grafana/DCI
- reset DEVELOPMENT
- create fake production data
- change source ownership

## Required visual verification
Use the running frontend and inspect:
- desktop
- narrower widths
- RTL
- hover/focus
- loading/empty/error states
- dialogs/drawers
- table overflow
- typography consistency

Use local screenshots if useful, but do not commit generated screenshots unless repo conventions require it.

## Tests
Run frontend validation:
- Vitest
- TypeScript
- lint
- production build

Add/update stable tests for:
- nav labels
- AI title/no breadcrumb
- knowledge-source popup title/source rows
- Changes lifecycle labels
- no forbidden `(חדשות)`
- Knowledge Management remains under Cloud Teams
- no create-service affordance
- ServiceNow facts remain read-only
- no Phase 21 controls

Run backend tests only if backend files change.
Also run:
- `git diff --check`

## Commit/push
After validation:
1. inspect final diff
2. verify redesign-only scope
3. verify no later-phase leakage
4. verify no source-of-truth changes
5. verify ServiceNow GET-only
6. commit
7. push
8. confirm `HEAD == origin/main`
9. confirm worktree clean

Suggested commit:
`feat: complete phase 15.6 visual redesign`

## Required final report
Return exactly:

# CLOUDVISION PHASE 15.6 REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- branch
- worktree

## Global design system
- shell/header
- navigation
- typography
- spacing
- cards
- buttons
- status chips
- forms
- tables
- dialogs
- loading/empty/error states

## Page redesigns

### סטטיסטיקות הענן
Describe changes and preserved data semantics.

### פעילויות
Describe filters, KPIs, lifecycle statuses/colors, tables/cards, record links, overrun values, date presets.

### תקלות
Describe redesign.

### טיקטים
Describe redesign.

### AI
Describe title, sidebar, conversation view, source cards, status popup, preserved session behavior.

### לצוותי הענן
Describe page host, Knowledge Management, ServiceNow read-only facts, no Phase 21 leakage.

## Responsive / RTL / accessibility
- desktop
- narrow widths
- keyboard
- focus
- contrast
- dialogs/tabs

## Backend changes
- none, or list and justify every backend change

## Preserved contracts
PASS/FAIL:
- Phase 15.1 AI/RAG contracts
- Phase 15.2 sessions/status
- Phase 15.3 cmdb_ci_service authority
- Phase 15.4 source taxonomy/precedence
- Phase 15.5 freshness/concurrency
- ServiceNow GET-only
- no create-service path
- no Grafana ingestion
- no DEVELOPMENT reset
- no Phase 15.7+
- no Phase 16
- no Phase 21
- no secrets exposed

## Tests
Exact commands and exact results.

## Final status
End exactly:
`CLOUDVISION PHASE 15.6 COMPLETE — VISUAL REDESIGN READY`
