# CloudVision Phase 15.x Prompt Bundle

This bundle contains the finalized Phase 15.1–15.8 implementation specifications and execution prompts.

## Files

For each phase:

- `PHASE_<NUMBER>_PROMPT.implementation.md`
  - Full authoritative requirements, constraints, acceptance criteria, tests, and report contract.

- `PHASE_<NUMBER>_PROMPT.prompt.md`
  - Short execution prompt for Claude Code.
  - It tells Claude to read the adjacent implementation file first.

## Visual references

`visual-references/GOLDEN_REFERENCE_AI.png`

`visual-references/GOLDEN_REFERENCE_ACTIVITIES.png`

These are the approved Golden References for Phase 15.6.

## Recommended execution order

1. Phase 15.1 → Claude implementation → narrow Codex review.
2. Phase 15.2.
3. Phase 15.3.
4. Phase 15.4.
5. Phase 15.5.
6. Checkpoint.
7. Phase 15.6 → visual verification against the Golden References.
8. Phase 15.7 → narrow Codex sync review.
9. Phase 15.8 → full integration → final Codex closure review.

Do not run all phases as one giant prompt.

## WhatsApp export path

The canonical repository input path remains:

`C:\VSCode Projects\CloudVision\input-export`

Do not create a second WhatsApp import directory.

## Canonical ServiceNow/product semantics

- `change_request` → פעילויות
- `problem` → תקלות פנימיות
- `incident` → טיקטים של לקוחות
- `sc_req_item` → בקשות
- `cmdb_ci_service` → כל שירותי הענן של החברה; responsible `assignment_group`

ServiceNow remains GET-only.
