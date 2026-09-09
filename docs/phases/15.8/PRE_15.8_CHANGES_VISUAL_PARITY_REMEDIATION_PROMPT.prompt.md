# CLOUDVISION — PRE-15.8 CHANGES VISUAL PARITY REMEDIATION

## Status
The Changes visual-parity implementation is mostly accepted, but one contract regression must be corrected before Phase 15.8.

Repository:
`C:\VSCode Projects\CloudVision`

Expected baseline HEAD:
`241461115a00bf82adba9dd6f30d57938850fcb9`

Before editing verify:
- branch `main`
- `HEAD == origin/main`
- tracked worktree clean
- current HEAD matches the baseline unless explicitly approved otherwise

Read completely:
`docs/phases/15.8/PRE_15.8_CHANGES_VISUAL_PARITY_REMEDIATION_PROMPT.implementation.md`

## Blocking regression
The visual-parity report states that the activity-type chart palette supports `לא סווג` as a user-facing/unclassified category.

That violates the accepted Phase 15.1 contract.

Binding behavior:
- canonical effective Change category fallback = `תחזוקה`
- fallback provenance remains separate
- `לא סווג` must never be user-facing

## Required end state
On the Changes / פעילויות page, no chart, legend, table, tooltip, filter, accessibility label, or empty state may expose `לא סווג`.

Any Change whose classifier category is unusable/missing must use the canonical effective category, whose fallback is `תחזוקה`.

Do not invent a second frontend-only fallback if the canonical effective category is already available.

## Scope
This is a narrow remediation.

Do not:
- redesign the page again
- alter screenshot-parity architecture
- change lifecycle layout
- change filters
- change ServiceNow links
- modify time semantics
- alter category definitions
- change fallback from `תחזוקה`
- change RAG
- start Phase 15.8
- modify unrelated pages

Prefer frontend-only if the current API already exposes the effective category.

If the frontend is consuming the wrong/raw category field and a backend response must be corrected to expose the already-existing canonical effective category, make the smallest safe backend change and explain it.

## Tests
Add/update tests that prove:
- `לא סווג` is absent from the rendered Changes page
- an unusable/missing classifier category renders/counts as `תחזוקה`
- valid categories remain unchanged
- the stacked activity-type chart still uses real API data
- no screenshot demo values are hard-coded
- visual parity structure remains intact

Run:
- Vitest
- TypeScript
- lint
- production build
- `git diff --check`

If backend files change, run relevant backend effective-category/classification tests and the appropriate regression suite.

## Commit / push
After validation:
1. inspect final diff
2. verify `לא סווג` cannot be user-facing
3. verify fallback is `תחזוקה`
4. verify no visual-parity regression
5. commit
6. push
7. confirm `HEAD == origin/main`
8. confirm tracked worktree clean

Suggested commit:
`fix: preserve effective change category in activities dashboard`

## Required report

# CLOUDVISION PRE-15.8 CHANGES CATEGORY REMEDIATION REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- worktree

## Root cause
Explain why `לא סווג` became renderable.

## Fix
- canonical effective category source
- fallback behavior
- chart/legend behavior
- provenance separation

## Visual parity
Confirm the dashboard structure remains unchanged.

## Tests
Exact commands/results.

## Boundaries
PASS/FAIL:
- no user-facing `לא סווג`
- fallback = `תחזוקה`
- valid categories unchanged
- no fake data
- no ServiceNow semantic changes
- no Phase 15.8 implementation
- accepted visual parity preserved

## Final status
End exactly:

`CLOUDVISION PRE-15.8 CATEGORY REMEDIATION COMPLETE — READY FOR PHASE 15.8`
