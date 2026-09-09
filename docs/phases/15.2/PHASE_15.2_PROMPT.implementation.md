# CLOUDVISION — PHASE 15.2 IMPLEMENTATION SPECIFICATION

## 1. Purpose

Phase 15.2 adds the user-facing conversation lifecycle around the already-existing CloudVision AI Assistant.

This phase is **not** a new AI engine and **not** a replacement for the existing `/api/ai/chat` execution path.

The implementation must reuse the existing:

- planner
- structured query path
- RAG retrieval
- generation
- message persistence
- source/provenance persistence
- readiness/configuration model

The goal is to make the existing Assistant usable as a persistent multi-session product experience.

---

## 2. Authoritative visual references

Repository paths:

- `visual-references/page-ai.png`
- `visual-references/page-changes.png`

### 2.1 Primary reference

`visual-references/page-ai.png` is the **golden visual reference** for Phase 15.2.

Treat it as an acceptance target, not generic inspiration.

Match as closely as practical:

- overall page composition
- RTL layout
- chat-history sidebar
- spacing
- typography hierarchy
- AI hero area
- suggestion cards
- answer cards
- source chips/cards
- composer
- header/navigation
- knowledge-source icon and popup

### 2.2 Secondary reference

`visual-references/page-changes.png` is only for:

- shared global header
- navigation spacing
- shared visual language

Do not redesign or change the Changes page in Phase 15.2.

---

## 3. Phase boundaries

### 3.1 In scope

- AI session lifecycle
- session history sidebar
- session search
- rename
- soft delete
- reopen/continue session
- automatic title
- message/source association
- knowledge-source status popup
- safe status API
- relevant backend/frontend tests
- visual alignment of AI page

### 3.2 Out of scope

Do not implement:

- Phase 15.3 Cloud Knowledge Data Model
- Phase 15.4 Offline Knowledge Pack / ingestion
- Phase 15.5 Knowledge Management UI
- Phase 15.6 full frontend/dashboard redesign
- Phase 15.7 incremental ServiceNow watermark sync
- Phase 15.8 integration closure
- Phase 16 Problem Dashboard

Do not redesign unrelated dashboards.

---

## 4. ServiceNow absolute rule

CloudVision runtime remains strictly **GET-only** against ServiceNow.

No code introduced in this phase may perform:

- POST
- PUT
- PATCH
- DELETE

No UI action may imply that CloudVision can:

- create a ServiceNow record
- update a ServiceNow record
- close a ticket/change/problem/request
- approve/reject a record

The source-status functionality must be read-only and must never test connectivity with a mutating request.

---

## 5. Audit existing persistence before adding schema

Before creating a migration, inspect the current schema and AI flow for:

- conversations
- sessions
- messages
- assistant/user roles
- source cards
- provenance/source references
- request/correlation IDs
- creation timestamps
- any existing title/session metadata
- any existing delete/archive semantics

### Rule

**Do not create a second parallel chat persistence model.**

If the existing model already supports the requirement, extend it.

Only add schema if the current model genuinely cannot represent the required lifecycle.

### 5.1 Required session semantics

The effective session representation must be able to express at least:

- `id`
- `title`
- `created_at`
- `updated_at`
- `last_message_at`
- `deleted_at`

Equivalent existing field names are acceptable if semantics are correct.

Do not introduce unrelated features such as:

- pinning
- favorites
- folders
- sharing
- collaborators

unless they already exist and are necessary to preserve current behavior.

---

## 6. Session lifecycle

Implement all of the following.

### 6.1 New chat

UI label:

`שיחה חדשה`

Behavior:

- creates or prepares a new empty session using repository conventions
- does not delete previous history
- does not duplicate another active session
- does not carry previous message context accidentally

If the existing architecture creates the session only on first meaningful message, that is acceptable if the UI lifecycle remains correct and no empty-session leak is created.

### 6.2 Automatic title

Generate the title from the **first meaningful user message**.

Requirements:

- deterministic unless an already-existing title-generation mechanism is intentionally reused
- no extra AI call merely to title a session unless such behavior already exists and is justified
- trim for display length without corrupting the stored user message
- no hardcoded demo titles

### 6.3 Reopen

Opening a historical session must:

- fetch the existing session
- restore ordered messages
- restore source cards on the assistant message that produced them
- not create a duplicate session

### 6.4 Continue

Sending a new question in an existing session must:

- reuse that session ID
- append messages using the existing AI execution flow
- preserve earlier history
- update `last_message_at` / ordering semantics
- keep new sources associated only with the response that produced them

### 6.5 Rename

Allow renaming an active session.

Rules:

- rename changes title only
- messages are not rewritten
- timestamps should follow repository conventions
- blank/invalid titles must be rejected or normalized safely

### 6.6 Search

Search sessions by title.

Requirements:

- backend-supported search
- pagination-compatible
- debounced UI
- no client-only search over an arbitrarily incomplete page of sessions

### 6.7 Soft delete

Delete must be soft delete.

Requirements:

- set `deleted_at` or equivalent
- deleted sessions disappear from normal list/search
- normal fetch should not expose deleted sessions unless repository conventions explicitly support an administrative include-deleted mode
- no hard-delete cascade of messages/sources
- deliberate UI confirmation/action
- avoid accidental deletion

### 6.8 Ordering

Normal history list:

- latest active conversation first
- use `last_message_at` as the primary activity signal
- deterministic tie-breaking

---

## 7. Sidebar grouping

The sidebar should visually group conversations into:

- `היום`
- `אתמול`
- `7 הימים האחרונים`

For older sessions, use a sensible stable grouping such as:

- `מוקדם יותר`

or date/month grouping if that better matches the golden reference and existing UI conventions.

### Time semantics

Use the frontend/user-local display convention already used by CloudVision.

Do not display internal timezone labels such as `Asia/Jerusalem`.

The grouping must be tested around date boundaries.

---

## 8. Session API

Use existing API conventions and naming.

Provide or reuse operations for:

- list sessions
- paginate sessions
- search sessions
- create/initialize session if required by architecture
- fetch one session with ordered messages and response sources
- rename session
- soft delete session
- append chat turns via the **existing AI chat flow**

### 8.1 Avoid N+1

Fetching one session with its messages and source/provenance records must avoid obvious N+1 query behavior.

Listing sessions should not load full message bodies unnecessarily.

### 8.2 API behavior

Expected characteristics:

- typed request/response schemas
- stable pagination
- deterministic ordering
- correct 404/not-found semantics
- deleted sessions excluded
- no secret-bearing fields

---

## 9. Existing AI flow must be reused

Do not create a new AI execution service for session continuation.

The current flow remains authoritative for:

- planning
- structured facts
- retrieval
- generation
- answer status
- source creation
- persistence

The session layer should supply/reuse the correct session/conversation identity and then call the existing path.

### 9.1 Source association

This is critical.

Each assistant response's sources must remain associated with **that exact assistant message**.

Do not model sources as merely "sources for the whole conversation" if the existing schema can preserve message-level provenance.

When an old conversation is reopened:

- response A shows sources A
- response B shows sources B
- response C shows sources C

No cross-response source mixing.

---

## 10. Knowledge-source status UI

Add the knowledge/database icon shown near the global search area in `page-ai.png`.

Click opens a compact accessible popup.

Popup title must be exactly:

`מקורות הידע של CloudVision`

Show exactly these three source categories:

1. `Whatsapp`
2. `ServiceNow`
3. `Grafana DCI Dashboard`

Do not invent additional categories in this phase.

Do not fake connectivity or freshness.

---

## 11. Whatsapp status

Use authoritative existing import state.

Expose at minimum:

- whether a valid export has ever been successfully imported
- `export_contains_through`
- `imported_at`

### Definitions

`export_contains_through`

= timestamp of the newest WhatsApp message contained in the latest successfully committed export.

`imported_at`

= timestamp when CloudVision successfully committed/imported that export.

Example display:

`מעודכן עד: 08/09/2026 14:46`

`יובא: 08/09/2026 15:30`

### Empty state

If no successful valid import exists, show a truthful state such as:

`לא יובא עדיין`

Do not derive a fake success timestamp from filesystem modification time unless the existing data model explicitly defines that as authoritative.

Do not introduce Phase 15.4 ingestion work here.

---

## 12. ServiceNow status

Use real configuration/sync state.

Preferred freshness signal:

- latest successful ServiceNow sync timestamp

If existing sync-cycle/audit tables expose this, reuse them.

The popup may show safe status such as:

- connected/configured/readiness state
- latest successful synchronization time

### Never expose

- ServiceNow base URL
- hostname if considered sensitive by existing project rules
- username
- password
- auth profile
- tokens
- API keys
- Authorization header
- full request headers
- secret query parameters

ServiceNow remains GET-only.

---

## 13. Grafana DCI status

Current accepted project state:

**Grafana/DCI is not yet implemented as an authoritative CloudVision ingestion path.**

Therefore Phase 15.2 must not fabricate success.

If no genuine integration state exists, show:

`לא מחובר`

or an equivalent accurate unavailable state.

Do not show:

- `פעיל`
- `מחובר`
- a fake successful sync timestamp

unless real code/data genuinely proves it.

Do not implement DCI ingestion merely to make this card green.

---

## 14. Safe source-status API

Create or reuse one safe backend endpoint/view for the popup.

It should return only the minimal information required by the UI.

Conceptual shape only; follow repository conventions:

```json
{
  "whatsapp": {
    "status": "ready",
    "export_contains_through": "...",
    "imported_at": "..."
  },
  "servicenow": {
    "status": "ready",
    "last_successful_sync_at": "..."
  },
  "grafana_dci": {
    "status": "not_connected"
  }
}
```

Do not copy this shape blindly if current API conventions differ.

### Secret-safety tests

Tests must prove the serialized response cannot contain obvious secret/config fields such as:

- password
- api_key
- token
- authorization
- username
- credentials
- secret
- base_url
- endpoint_url

Use repository naming/serialization conventions.

---

## 15. Frontend AI page

Match `visual-references/page-ai.png`.

### Required UI

- shared CloudVision global header
- nav label exactly `AI`
- never show breadcrumb-like `בית / AI`
- history sidebar
- `שיחה חדשה`
- search input
- grouped sessions
- main hero
- suggestion cards
- grounded answer cards
- message/source presentation
- bottom composer
- knowledge-source icon
- source-status popup

### RTL

The AI page must be RTL.

Take care with:

- sidebar alignment
- icons
- ellipsis/action menus
- timestamps
- source chips
- text flow
- composer controls

### Responsive

Ensure the page remains usable when width shrinks.

A collapsed/drawer sidebar is acceptable if consistent with the product, but do not redesign the whole navigation framework.

---

## 16. Accessibility / interaction

Required:

- keyboard-focusable `שיחה חדשה`
- keyboard-focusable session rows
- keyboard-accessible rename/delete controls
- keyboard-accessible knowledge-source popup
- popup dismissible with Escape where existing UI primitives support it
- meaningful labels for icon-only controls
- delete action requires deliberate user action
- no accidental deletion from row click

---

## 17. Search behavior

History search should be debounced.

Requirements:

- no request per keystroke without debounce
- stale responses should not overwrite a newer query if current frontend request utilities already support cancellation/sequence protection
- clearing search returns normal grouped history
- soft-deleted sessions never reappear

---

## 18. Tests — backend

Add focused tests covering at minimum:

### Sessions

- create/init session behavior
- automatic title from first meaningful user message
- list active sessions
- ordering by latest activity
- pagination
- title search
- fetch one session
- ordered messages
- continue existing session
- no duplicate session on reopen
- rename
- soft delete
- deleted excluded from normal list
- invalid/deleted session behavior

### Provenance

- assistant response retains its own source cards
- multiple assistant responses do not mix sources
- reopened conversation preserves associations

### Knowledge-source status

Whatsapp:

- successful import state
- correct `export_contains_through`
- correct `imported_at`
- never-imported state

ServiceNow:

- latest successful sync
- no-success state if applicable
- failed later run does not incorrectly become "latest successful" if the model distinguishes success/failure

Grafana DCI:

- unavailable/not-connected behavior

Security/safety:

- response contains no secrets/credential fields

---

## 19. Tests — frontend

Add tests covering at minimum:

- AI navigation label is exactly `AI`
- no `בית / AI`
- sidebar renders persisted sessions
- today grouping
- yesterday grouping
- last-7-days grouping
- older grouping
- search
- debounce behavior where practical
- reopen existing conversation
- new chat
- continue existing session
- rename
- delete flow
- deleted session disappears
- sources remain attached to correct response
- knowledge-source popup opens
- popup title exactly `מקורות הידע של CloudVision`
- Whatsapp ready state
- Whatsapp empty state
- ServiceNow state
- Grafana DCI `לא מחובר`
- popup accessibility/keyboard behavior where practical

---

## 20. Visual acceptance

Compare finished UI to:

`visual-references/page-ai.png`

Verify deliberately:

- header height
- sidebar width
- main-content centering
- whitespace
- hero placement
- card radius
- border/shadow weight
- input/composer proportions
- source-chip layout
- sidebar group spacing
- icon placement
- popup placement/size

Use `visual-references/page-changes.png` only for shared header/nav consistency.

If the repository already contains screenshot/visual-test tooling, use it.

Do not introduce an unrelated heavyweight visual-test stack solely for this phase.

---

## 21. No RAG rebuild by default

Phase 15.2 is a conversation/session/UI/status phase.

Expected:

`RAG REBUILD NOT REQUIRED`

A rebuild is justified only if implementation genuinely changes:

- indexed document text semantics
- chunking semantics
- embedding semantics
- retrieval compatibility semantics

If none of those change, do not rebuild.

---

## 22. Migration rules

If a schema migration is required:

- use Alembic
- follow existing naming conventions
- migration must be additive/minimal
- no destructive reset
- no manual DEVELOPMENT rewrite
- include upgrade/downgrade as project conventions require
- ensure existing conversations/messages remain readable

Report exactly why the migration was necessary.

---

## 23. Validation

Run focused tests first.

Then, where practical, run:

### Backend

```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

Use the repository's actual working commands if they differ.

### Frontend

```powershell
cd "C:\VSCode Projects\CloudVision\frontend"
npm.cmd run test -- --run
npm.cmd run typecheck
npm.cmd run build
```

If scripts differ, inspect `package.json` and use the actual repository scripts.

Expected underlying checks include:

- Vitest
- TypeScript `tsc --noEmit`
- production build

### Repository

```powershell
git diff --check
```

Do not report a test as passed unless it actually ran.

---

## 24. Commit / push

After implementation and validation:

1. inspect final diff
2. ensure no Phase 15.3+ work leaked in
3. ensure no ServiceNow mutation capability exists
4. ensure no secret-bearing status response exists
5. commit
6. push to `origin/main`
7. confirm `HEAD == origin/main`
8. confirm worktree clean

Suggested commit message:

`feat: add phase 15.2 AI chat sessions`

---

## 25. Required implementation report

Return exactly:

# CLOUDVISION PHASE 15.2 REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- worktree

## Persistence
- existing schema reused
- schema additions
- migrations
- why additions were necessary

## Session lifecycle
- new chat
- automatic title
- list
- search
- reopen
- continue
- rename
- soft delete
- ordering
- message/source preservation

## API
List all session/status routes implemented or reused.

## AI flow
Explain exactly how the existing AI execution flow is reused.

## Knowledge-source status

### Whatsapp
- authoritative state source
- export_contains_through
- imported_at
- empty state

### ServiceNow
- authoritative status source
- latest successful sync behavior

### Grafana DCI
- actual state
- confirm no fabricated connectivity

## Frontend
- sidebar
- grouping
- new chat
- search/debounce
- reopen/continue
- rename/delete
- exact AI nav label
- source-status popup
- RTL
- responsive/accessibility behavior

## Visual verification
Compare to:
- visual-references/page-ai.png

Mention any intentional differences.

## Boundaries
PASS/FAIL:
- ServiceNow GET-only
- no DEVELOPMENT reset
- no unjustified RAG rebuild
- no secret leakage
- Phase 15.1 contracts preserved
- no Phase 15.3+
- no Phase 16

## Tests
List exact commands and exact results.

## RAG
State whether a rebuild occurred and why.

## Final status

End exactly with:

CLOUDVISION PHASE 15.2 COMPLETE — AI SESSIONS READY
