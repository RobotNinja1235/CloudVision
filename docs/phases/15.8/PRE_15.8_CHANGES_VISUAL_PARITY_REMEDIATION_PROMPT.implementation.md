# CLOUDVISION — PRE-15.8 CHANGES CATEGORY REMEDIATION IMPLEMENTATION

## 1. Purpose
Correct the one regression introduced during visual-parity work: potential user-facing `לא סווג`.

The accepted product contract is:
- effective Change category fallback is `תחזוקה`
- provenance is separate
- `לא סווג` is never user-facing

## 2. Baseline
Expected HEAD:
`241461115a00bf82adba9dd6f30d57938850fcb9`

Do not start Phase 15.8 before this remediation is committed and pushed.

## 3. Audit
Inspect the actual Changes activity-type data path:
- API response field(s)
- frontend normalization/mapping
- chart-series construction
- legend labels
- tooltip labels
- tests

Identify whether `לא סווג` is:
- only a dormant palette entry
- emitted by the API
- synthesized by frontend fallback
- derived from raw classifier provenance rather than canonical effective category

Do not guess.

## 4. Canonical category source
Reuse the accepted canonical effective-category seam.

The final rendered category must come from the same semantics used elsewhere in the application.

Do not duplicate category rules in frontend code if the canonical seam already exists.

For unusable/missing categories:
`תחזוקה`

Do not surface:
`לא סווג`

## 5. Valid categories
Preserve the accepted category set exactly.

Do not collapse valid categories into `תחזוקה`.

Only unusable/missing category values use the fallback.

## 6. Provenance
If provenance indicates classifier failure/fallback/source unavailability, that may remain in internal metadata/logs where already accepted.

It must not replace the effective user-facing category label.

## 7. Chart
The stacked activity-type chart must:
- still use real data
- still group by team
- still show canonical effective categories
- not reserve a visible legend slot for `לא סווג`
- not create a grey unclassified series

If every record in a group falls back, it belongs to `תחזוקה`.

## 8. Accessibility
Audit:
- legend text
- SVG/chart labels
- tooltips
- aria-labels
- hidden accessible summaries

`לא סווג` must not leak through assistive-text paths.

## 9. Tests
At minimum:
- missing/unusable category -> `תחזוקה`
- assert `לא סווג` absent from DOM
- valid category remains itself
- category counts remain correct
- no hard-coded screenshot rows/values
- visual-parity section titles/composition unchanged

If frontend-only:
- Vitest
- TypeScript
- lint
- build
- git diff --check

If backend changes:
- focused effective-category tests
- ChangeForge/classification regression tests
- relevant API tests
- normal frontend validation

## 10. Acceptance
Ready for Phase 15.8 only when:
- no user-facing `לא סווג` path exists
- `תחזוקה` is canonical fallback
- provenance remains separate
- visual parity is preserved
- tests pass
- repo is pushed and clean
