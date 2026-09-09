# CLOUDVISION — PHASE 15.6 IMPLEMENTATION SPECIFICATION

## 1. Purpose
Phase 15.6 is the product-wide visual redesign phase. Architecture is already accepted. Improve frontend consistency, executive-demo quality, RTL behavior, readability, and responsiveness without changing source-of-truth semantics.

## 2. Baseline
Expected starting HEAD:
`8fe71258e0824a69506e411cf0e77ff7ff2edb34`

Before edits:
```powershell
cd "C:\VSCode Projects\CloudVision"
git branch --show-current
git rev-parse HEAD
git rev-parse origin/main
git status --short
git diff --check
```

Require:
- main
- HEAD == origin/main
- tracked worktree clean

## 3. Visual references
Primary approved references:
- `visual-references/page-ai.png`
- `visual-references/page-changes.png`

Inspect both before redesign. They are visual targets, not data contracts.

## 4. Audit first
Before changing styles:
1. enumerate implemented routes
2. identify shell/layout components
3. identify shared UI primitives
4. identify duplicated CSS/components
5. isolate business logic that must remain untouched
6. identify RTL/accessibility behavior
7. identify tests tied to labels/structure

## 5. Design primitives
Prefer centralized reusable values/components for:
- spacing
- radii
- borders
- surfaces
- text hierarchy
- shadows
- input/button heights
- table density
- section gaps
- chips

Do not add a heavyweight UI framework unless already approved.

## 6. Global shell
Redesign:
- header
- nav
- active state
- container width
- page padding
- global search area
- responsive shell

Navigation labels:
`סטטיסטיקות הענן · פעילויות · תקלות · טיקטים · לצוותי הענן`

## 7. Typography
Create consistent hierarchy for page titles, section titles, card titles, KPI numbers, table headers, body, metadata, and helper/error text.

Do not ship custom font files.

## 8. Cards/panels
Unify radius, border, shadow, padding, and header spacing.
Differentiate KPI, data, read-only source, modal/drawer surfaces.

## 9. Buttons/actions
Unify primary, secondary, ghost, destructive, icon buttons. Preserve focus/disabled/pending states and accessible labels.

## 10. Inputs/filters
Unify search, text input, select, date range, tabs, checkbox/toggle. Keep operational filter bars compact.

## 11. Status chips
Use one shared chip treatment.
Changes lifecycle:
- נפתח — default
- ממתין לאישור — yellow
- ממתין לביצוע — green
- בביצוע — blue
- הסתיימו — gray

Never convey status by color alone.

## 12. Tables
Unify header, row height, hover, borders, truncation, RTL alignment, numeric alignment, overflow, and pagination.
Preserve sort/filter behavior.

## 13. Cloud statistics
Redesign title/header, KPI row, chart cards, summary blocks, and loading/error/empty states.
Preserve real metric semantics. Do not invent metrics.

## 14. פעילויות
Use `page-changes.png` as primary reference.
Preserve queries, time filters, status logic, classification, overrun values, and ServiceNow links.

Required:
- `לא הועבר למנכ״ל`
- no `(חדשות)`
- no raw `Asia/Jerusalem`
- explicit overrun percentages
- unchanged date-preset semantics

## 15. תקלות
Use the same data-page system. Preserve problem = תקלות.

## 16. טיקטים
Use the same data-page system. Preserve incident = טיקטים.

## 17. AI
Use `page-ai.png` as primary reference.

Binding:
- title `AI`
- no `בית / AI`
- persistent sidebar/history
- search/grouping
- rename/delete
- new chat
- reopen/continue
- exact per-message sources

Redesign sidebar, message area, composer, source cards, popup trigger, source badges.

## 18. Knowledge-source popup
Title:
`מקורות הידע של CloudVision`

Rows:
- Whatsapp
- ServiceNow
- Grafana DCI Dashboard

Keep values data-driven and truthful.

## 19. Cloud Teams / Knowledge Management
Remain under `לצוותי הענן`.
Do not implement team CRUD.

Improve:
- host page
- knowledge tabs
- customer/system views
- service browse
- source facts
- dependency editor
- structured knowledge form
- general knowledge reference list

ServiceNow facts remain visibly read-only. No create-service affordance.

## 20. Read-only source language
Use consistent source badge/lock/helper treatment instead of fake-disabled editable fields where possible.

## 21. Loading
Use coherent skeleton/spinner patterns. Avoid blank flashes.

## 22. Empty states
Provide truthful useful empty states for conversations, knowledge, systems, filtered records, etc.

## 23. Errors
Use one coherent user-facing error treatment. Never expose stack traces, credentials, DB errors, or internal URLs.

## 24. Responsive
Test representative widths. Allow filters/KPIs to wrap/stack and tables to scroll. Avoid overengineering mobile nav.

## 25. RTL
Audit icons, chevrons, search icons, tab direction, pagination, table alignment, dialogs, source cards, AI composer, dependency labels.

## 26. Accessibility
Require semantic buttons, labels, focus-visible, keyboard dialogs/tabs, escape close where expected, non-color-only status, labeled icon actions.

Preserve Phase 15.5 tab behavior.

## 27. CSS scope
Prefer shared tokens/primitives and page-scoped styles.
Avoid `!important` proliferation, giant global selector rewrites, and text-content-dependent styling.

## 28. Backend
Expected: none.
If backend changes are truly needed for truthful presentation, justify them and run backend tests.
Do not alter source authority or RAG semantics.

## 29. Visual contract tests
Add/update stable tests for:
- nav labels
- AI title
- no AI breadcrumb
- knowledge-source popup title/rows
- Changes lifecycle labels
- `לא הועבר למנכ״ל`
- no `(חדשות)`
- Knowledge Management under Cloud Teams
- no create-service UI
- ServiceNow read-only source presentation
- no Phase 21 controls

Avoid brittle pixel snapshot tests unless the repo already uses them well.

## 30. Frontend validation
Use actual package scripts for:
- Vitest
- TypeScript
- lint
- production build

Inspect browser runtime for new console errors/warnings.
Run E2E/browser tests if present and relevant.

## 31. Backend trigger
If zero backend files changed, full backend suite is unnecessary unless repository policy requires it.
If backend files change, run focused then appropriate regression tests.

## 32. Git hygiene
Before commit:
- git diff --check
- remove unintended generated files
- do not commit local screenshots unless requested
- do not commit secrets/.env/temp output

## 33. Acceptance
Complete only when:
- implemented pages share one coherent visual language
- AI and Changes align closely with approved references
- data semantics are unchanged
- RTL/accessibility are healthy
- Knowledge Management remains correct
- no later-phase leakage
- frontend tests/typecheck/lint/build pass
- repo clean after push

## 34. Final report
Use the exact format required by the Phase 15.6 prompt.

End exactly:
`CLOUDVISION PHASE 15.6 COMPLETE — VISUAL REDESIGN READY`
