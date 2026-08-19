# CloudVision — PHASES.md

## How to Use This File

CloudVision should be implemented in strict phases.

Each phase gets two dedicated files:

```text
PHASE_XX_PROMPT.md
PHASE_XX_IMPLEMENTATION.md
```

The prompt file tells Claude Code exactly what to build in that phase.

The implementation file defines the expected architecture, files, migrations, APIs, tests, acceptance criteria, and verification steps.

Do not implement future-phase features early unless they are required foundations.

Every phase must finish with tests and a working repository before starting the next phase.

---

# Phase 01 — Repository Foundation and Architecture

## Goal

Create the project foundation without implementing business-specific ingestion.

## Deliverables

- Backend project structure.
- Frontend project structure.
- PostgreSQL connection.
- Alembic.
- Base FastAPI app.
- React/TypeScript app.
- Environment configuration.
- Structured logging.
- Health endpoint.
- Docker/local development setup if useful.
- Testing foundations.
- Documentation skeleton.

## Key decisions

- FastAPI backend.
- PostgreSQL + pgvector-ready database.
- React + TypeScript frontend.
- Local-only production architecture.
- No ServiceNow write operations.
- No hard-coded secrets.

## Acceptance criteria

- Backend starts.
- Frontend starts.
- Database migrations run.
- `/api/health` works.
- Tests run in one command.
- `.env.example` contains placeholders only.

---

# Phase 02 — ServiceNow Schema Discovery and Read-Only Adapter

## Goal

Discover and validate the actual internal ServiceNow table and field names before building the mirror schema.

This phase exists because the planning document refers to activity/request tables with inconsistent names.

## Scope

Validate the exact internal identities of the intended datasets:

- problems
- change activities
- incidents
- request items

Inspect:

- internal table names
- `sys_id`
- `sys_updated_on`
- state field
- planned start field
- planned end field
- duration field
- team/assignment fields
- title/short description
- full description
- implementation/details fields
- customer/service references needed later

## Deliverables

- Read-only `ServiceNowAdapter`.
- Metadata discovery command.
- Source schema report.
- Explicit source table configuration.
- Unit tests using fixtures.
- Guardrails preventing POST/PATCH/PUT/DELETE.

## Acceptance criteria

- Exact table/field names are recorded.
- No schema is guessed.
- Adapter can fetch records with pagination.
- Adapter can filter by date/update timestamp.
- Any write method is absent or explicitly blocked.

---

# Phase 03 — Canonical Database Schema and Provenance

## Goal

Create the database model that separates source facts, provenance, correlation, derived values, and analytics.

## Scope

- ServiceNow mirror schema.
- Sync metadata.
- WhatsApp canonical messages and import occurrences.
- Cross-source correlation records.
- Organization model foundation.
- State transition history foundation.
- AI classification metadata foundation.

## Important rules

- ServiceNow table and field names stay internal-name accurate.
- `sys_id` is the stable source identity.
- Duplicates are prevented by database constraints.
- WhatsApp canonical message identity is separate from import occurrence.
- One human = one person record; roles are relationships.
- ServiceNow and WhatsApp provenance remain traceable.

## Acceptance criteria

- Migrations create all foundation tables.
- Duplicate constraints are database-enforced.
- Tests prove repeated imports do not create duplicate logical records.

---

# Phase 04 — One-Time ServiceNow Historical Import

## Goal

Implement the manual, one-time, previous-one-year ServiceNow import.

## Scope

- Manual command.
- One-year filter.
- Pagination.
- Upsert by `sys_id`.
- Import audit record.
- Safe retry/idempotency.
- Transaction boundaries.
- Error reporting.

## Guardrails

- Never auto-run on application startup.
- Never modify ServiceNow.
- Never advance an import success marker after partial failure.
- Require explicit confirmation in non-test environments.

## Acceptance criteria

- All configured source tables import.
- Re-running does not duplicate records.
- Failed imports are visible and recoverable.

---

# Phase 05 — Incremental 30-Minute ServiceNow Synchronization

## Goal

Keep PostgreSQL synchronized with ServiceNow.

## Scope

- `SyncOrchestrator`.
- Per-table watermarks.
- Every-30-minute schedule.
- Insert new records.
- Update changed records.
- Sync run audit.
- Retry behavior.
- Locking so two runs cannot overlap.
- Derived-field trigger hooks.

## Correctness rule

Do not use only `now - 30 minutes`.

Persist the last successful watermark and query from that point.

## Acceptance criteria

- No missed records after a temporary outage.
- No duplicates.
- A failed table does not silently advance its watermark.
- Sync can also be executed manually for debugging.

---

# Phase 06 — Change State History and Actual Timing Metrics

## Goal

Implement reliable actual start/end tracking and derived activity metrics.

## Scope

- Detect state transitions.
- Store local state history.
- Populate:
  - `date_start_actual_db`
  - `date_end_actual_db`
  - `duration_actual_db`
  - `unused_percent_actual_db`
  - `exceeded_percent_actual_db`
  - `duration_delay_db`

## Special cases

- Implement/in-progress transition.
- Closed transition.
- Reopened activity.
- Null planned times.
- Zero duration.
- Early completion.
- Late completion.
- Delayed end.

## Acceptance criteria

All formulas are covered by tests and use native datetime/interval values instead of formatted strings.

---

# Phase 07 — AI Change-Type Classification

## Goal

Classify change activities into the configured operational types.

## Allowed values

- Maintenance
- Upgrade
- Backup and Restore
- Migration
- Decommissioning
- Certificate Renewal
- Incident Remediation

## Scope

- Deterministic pre-rules where obvious.
- Local LLM classifier for ambiguous text.
- Confidence.
- Explanation/evidence.
- Model/version metadata.
- Reclassification command.
- Low-confidence review state.

## Acceptance criteria

- Original ServiceNow fields remain untouched.
- Classification can be reproduced.
- Low-confidence output is distinguishable from verified classifications.

---

# Phase 08 — WhatsApp Export Ingestion and Duplicate Protection

## Goal

Import the newest WhatsApp export safely without logical duplicates.

## Scope

- `export-input/` discovery.
- Latest-valid-export selection.
- Parser.
- Canonical message fingerprint.
- Import occurrence records.
- Sender/timestamp/message normalization.
- Import audit.
- Safe cleanup/archive behavior.

## Important behavior

Do not delete old export files before the newest export is successfully parsed and committed.

## Acceptance criteria

- Same export twice does not duplicate canonical messages.
- Overlapping exports do not duplicate canonical messages.
- Provenance shows which imports contained each message.

---

# Phase 09 — WhatsApp Conversation Grouping and ServiceNow Correlation

## Goal

Understand multi-message operational conversations and connect them to authoritative ServiceNow records.

## Scope

- Conversation/session grouping.
- Reply/context handling.
- Entity extraction.
- Ticket/change/problem number extraction.
- Team/service/customer hints.
- Temporal matching.
- Semantic similarity.
- Correlation confidence/evidence.
- Low-value standalone message suppression.

## Key rule

Do not create two operational events merely because both WhatsApp and ServiceNow mention the same event.

## Acceptance criteria

- Correlation links are explainable.
- WhatsApp context can enrich a ServiceNow event.
- Analytics can avoid double-counting.

---

# Phase 10 — Local Search Index and RAG Foundation

## Goal

Turn local operational records into a searchable internal knowledge base.

## Scope

- pgvector.
- Local embeddings.
- Searchable document builder.
- Record chunking.
- Metadata filters.
- Incremental index updates.
- Index versioning.
- Retrieval API.
- Internal source references.

## Priority source

Change activity data, especially title, short description, description, and implementation/details fields.

## Acceptance criteria

- Search works without public internet.
- Updated records replace old index content.
- Results return source identity and timestamps.

---

# Phase 11 — Hebrew Local AI Assistant

## Goal

Build the AI home page and backend Q&A workflow.

## Scope

- Hebrew chat UI.
- Retrieval pipeline.
- Time-aware questions.
- Service/team filters inferred from the question.
- Local LLM generation.
- Source-backed answers.
- Conversation context.
- No-evidence behavior.
- Response latency instrumentation.

## Rules

- No public web retrieval in production.
- Never invent an operational fact.
- Clearly say when the local data does not support an answer.

## Acceptance criteria

The assistant can answer Hebrew operational questions from local data and reference the records used.

---

# Phase 12 — Shared Web Layout, Navigation, and Time Filter

## Goal

Create the common application shell.

## Scope

Header navigation:

- AI / Home
- Cloud Statistics
- Big Project
- Activity Coordination
- DCI
- Cloud Teams

Shared dashboard date filter:

- Custom
- Today
- Yesterday
- Last week
- Last month
- Last 2 months
- Last 3 months
- Last 6 months
- Last year

## Acceptance criteria

- Hebrew RTL UI.
- Responsive desktop-first design.
- Common API time-range representation.
- Page navigation is consistent.

---

# Phase 13 — Change Activity Statistics Dashboard

## Goal

Build analytics for operational change activities.

## Required metrics

- Average unused percentage by team.
- Average exceeded percentage by team.
- Average delay duration by team.
- Count by change type.

## Additional analytics

- Planned vs actual duration.
- On-time completion rate.
- Activity volume by team.
- Activity type trend.
- Top changed services.
- Longest delayed activities.

## Acceptance criteria

All charts respond to the shared time filter and are calculated server-side from authoritative database values.

---

# Phase 14 — Incident / Ticket Dashboard

## Goal

Analyze urgent/high customer incidents.

## Required metrics

- Average first meaningful response time by team.
- Slowest-response teams.
- Suspected incorrect urgent priority.
- Customers with highest incorrect-urgent count/rate.

## Scope

- Define measurable response-time logic.
- Preserve original priority.
- Store AI-derived priority assessment separately.
- Support ServiceNow + correlated WhatsApp evidence.

## Acceptance criteria

Every derived classification is explainable back to source evidence.

---

# Phase 15 — Request Dashboard

## Goal

Analyze customer resource requests and urgent-priority misuse.

## Required metrics

- Suspected urgent requests that should be normal/non-urgent.
- Customers with highest misuse count/rate.
- Time trends.
- Additional useful statistics.

## Acceptance criteria

No original ServiceNow priority is modified.

---

# Phase 16 — Problem Dashboard

## Goal

Create the operations dashboard for reported problems/outages.

## Scope

- Problem counts by selected time range.
- Server outage counts.
- Status distribution.
- Team/service distribution.
- Text-derived categories.
- Related WhatsApp context.
- No duplicate event counting.

## Acceptance criteria

Each chart can be traced to source records.

---

# Phase 17 — Big Project Timeline

## Goal

Create one page dedicated to the long-running "Big Project".

## Section A — WhatsApp progress timeline

- Detect relevant mentions.
- Group related messages.
- Summarize meaningful updates.
- Sort chronologically.
- Link to correlated ServiceNow activity when available.

## Section B — ServiceNow activities

List all relevant change/activity records that contain the configured Big Project phrase in searchable fields.

## Acceptance criteria

- No double-counting between WhatsApp and ServiceNow.
- Users can see recent progress and the full related activity list.

---

# Phase 18 — Activity Coordination Weekly Calendar

## Goal

Build the weekly activity coordination view matching the supplied reference design.

## Visual requirements

- Hebrew RTL.
- Dark blue header.
- Centered logo region.
- Centered date picker.
- Previous/next week arrows.
- Today button.
- Sunday-to-Saturday day-header row.
- Dark blue day headers.
- Full-width weekly timeline.
- Rounded colored activity bars.
- Thin borders and clean spacing.

## Data behavior

Each activity is rendered from planned start/end.

Visible condition:

```text
start <= week_end
AND
end >= week_start
```

Clipped display range:

```text
display_start = max(start, week_start)
display_end = min(end, week_end)
```

Time of day affects horizontal position.

## Card content

At minimum:

- team name
- activity name

## Dynamic overlap algorithm

Use interval lanes so any number of overlapping activities can be displayed without covering each other.

The page height grows dynamically.

## Cancellation rule

Cancelled activities are excluded using configurable state logic.

## Acceptance criteria

Test at least:

- one activity
- multiple activities same day
- 10+ overlapping activities
- multi-day activity
- starts before visible week
- ends after visible week
- mid-day start/end
- previous/next week
- Today
- manual date selection

---

# Phase 19 — Grafana DCI Ingestion

## Goal

Import current and historical DCI observations from Grafana-compatible APIs.

## Scope

- Secure Grafana adapter.
- Site discovery/config.
- Peer-site relationships.
- Data/OOB type.
- Up/down state.
- Timestamped observations.
- Four-site demo configuration.
- Historical storage.
- Sync scheduling.

## Acceptance criteria

- No token in source code.
- Stale data is detectable.
- Multiple DCI links between the same sites are supported.

---

# Phase 20 — DCI Topology and Statistics Page

## Goal

Build the visual DCI architecture page.

## Topology

- Four circular data-center nodes.
- Positioned as square corners.
- Every site can connect to every other site.
- Multiple parallel links supported.
- Green = up.
- Red = down.
- Distinguish Data and OOB.

## Statistics

Below topology:

- One failure graph per site.
- Shared time filter.

## Optional selector mode

- One selected Data Center.
- Multi-select Peer Data Centers.
- Data lines on one side.
- OOB lines on the other.

## Acceptance criteria

The page remains readable with multiple links and mixed statuses.

---

# Phase 21 — Cloud Teams Organization Page

## Goal

Model and edit the company cloud-team hierarchy locally.

## Structure

- CEO
- 5 managers
- departments
- approximately 7 teams per manager
- team leaders

## Scope

- Organization database tables.
- Read API.
- Edit API.
- Validation.
- Editable visual hierarchy/table.
- Audit fields.

## Rule

Do not write organizational edits back to ServiceNow.

## Acceptance criteria

Users can edit manager/team/team-leader structure safely from the website.

---

# Phase 22 — Cross-Dashboard Analytics Enhancements

## Goal

Add high-value analytics discovered after the core data model is stable.

## Examples

- Services with unusually frequent activity.
- Teams with repeated delays.
- Change types associated with incidents.
- Problem clusters by service.
- Customer urgent-priority misuse trend.
- DCI instability vs reported problem timing.
- Big Project change volume over time.

## Rule

Do not add a graph simply because it is possible.

Each visualization must answer an operational question.

---

# Phase 23 — Production Hardening for Closed Network

## Goal

Prepare CloudVision for the intended offline/closed environment.

## Scope

- Remove accidental external dependencies.
- Local package/artifact deployment strategy.
- Local LLM model packaging guidance.
- Security headers.
- RBAC/authentication integration point.
- Backup/restore.
- Database indexes.
- Query performance.
- Log retention.
- Secret handling.
- Health/readiness checks.
- Failure recovery documentation.

## Acceptance criteria

Core functionality works without internet access after all required local dependencies/models are installed.

---

# Phase 24 — End-to-End Verification and Handover

## Goal

Verify the entire system as one product.

## End-to-end flows

1. ServiceNow record changes.
2. Incremental sync imports it.
3. Derived metrics recalculate.
4. Search index updates.
5. Calendar/dashboard reflects it.
6. AI can answer a question about it.
7. Provenance identifies the source.

Also verify:

- WhatsApp duplicate prevention.
- WhatsApp correlation.
- Big Project page.
- Grafana DCI update.
- DCI topology.
- Organization edits.
- Time filters.
- Closed-network behavior.

## Final deliverables

- Complete automated test suite.
- Setup instructions.
- Operations runbook.
- Backup/restore instructions.
- Sync troubleshooting guide.
- Architecture diagram.
- Data dictionary.
- AI/RAG behavior guide.
- Security checklist.
- Release checklist.
