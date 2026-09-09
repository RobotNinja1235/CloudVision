# CLOUDVISION — PHASE 15.2 PROMPT

## Phase
**15.2 — AI Chat Sessions, History Sidebar, and Knowledge-Source Status UI**

## Repository
`C:\VSCode Projects\CloudVision`

## Accepted baseline
Phase 15.1 is FINAL and accepted.

Expected baseline commit before starting Phase 15.2:

`a50215216a46efd2bfd780a3808820086b3584be`

Before modifying anything, confirm:

- branch is `main`
- `HEAD == origin/main`
- worktree is clean
- current HEAD matches the accepted Phase 15.1 baseline, unless a newer explicitly approved commit exists

Read the companion implementation specification completely before writing code:

`PHASE_15.2_PROMPT.implementation.md`

## Visual references

The repository contains:

- `visual-references/page-ai.png`
- `visual-references/page-changes.png`

`visual-references/page-ai.png` is the **authoritative visual acceptance target** for this phase.

Use `visual-references/page-changes.png` only as a secondary reference for shared CloudVision header/navigation styling and visual consistency. Do not redesign the Changes page in this phase.

## Objective

Implement a production-quality AI conversation experience for CloudVision with:

- persistent AI chat sessions
- chat history sidebar
- reopen and continue previous conversations
- automatic session titles
- rename
- search
- soft delete
- correct message/source provenance
- a real knowledge-source status popup for:
  - Whatsapp
  - ServiceNow
  - Grafana DCI Dashboard
- close visual alignment with `visual-references/page-ai.png`

## Non-negotiable boundaries

### ServiceNow
CloudVision runtime is strictly **GET-only** against ServiceNow.

Never introduce:

- POST
- PUT
- PATCH
- DELETE
- create/update/close/approve actions

### Phase boundaries

Do not start:

- Phase 15.3
- Phase 15.4
- Phase 15.5
- Phase 15.6
- Phase 15.7
- Phase 15.8
- Phase 16

Do not implement future knowledge-model, offline knowledge-pack, redesign, watermark-sync, or Problem Dashboard work as part of Phase 15.2.

### Database / RAG

- Do not reset/drop/recreate DEVELOPMENT.
- Do not rebuild RAG unless Phase 15.2 genuinely changes indexed document or retrieval semantics.
- A session/history/status-only implementation should not require a RAG rebuild.
- Do not alter accepted Phase 15.1 retrieval semantics.

### Phase 15.1 contracts to preserve

- E5 query wrapper remains exact.
- Original user question remains unchanged outside the embedding wrapper.
- Documents remain unprefixed.
- RAG compatibility remains fail-closed.
- Change effective fallback remains `תחזוקה`.
- Fallback provenance remains intact.
- `problem` = internal cloud/company faults = `תקלות`.
- `incident` = customer tickets = `טיקטים`.
- AI content-based gates remain removed.
- ServiceNow remains GET-only.
- Existing logging/readiness secret redaction remains intact.

## Required process

1. Audit the existing implementation first.
2. Reuse the existing AI flow and persistence.
3. Do not create a second parallel conversation system.
4. Add only the schema/API/UI pieces that are genuinely missing.
5. Add/adjust tests.
6. Perform visual comparison against `visual-references/page-ai.png`.
7. Run required validation.
8. Commit and push only after validation passes.

## Required final report

Return a report with:

- repository state before/after
- persistence/schema decisions
- session lifecycle
- API routes
- reuse of existing AI flow
- source-status implementation
- frontend behavior
- visual verification
- explicit boundary checks
- exact test commands/results
- commit
- final status

End exactly with:

`CLOUDVISION PHASE 15.2 COMPLETE — AI SESSIONS READY`
