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

## Amendments to completed phases

A completed phase is not rewritten as though it never happened. If a later architectural requirement changes a completed phase, add a named amendment, verify the existing phase still passes, and complete the amendment before any future phase that depends on it.

The AI deployment requirement was clarified after Phase 09. The execution order from this point is:

```text
Phase 01 AI Gateway Amendment
→ Phase 07 LiteLLM Amendment
→ Phase 10
→ Phase 11
→ Phases 12–24
→ Phase 25 Company Network & AI Platform Cutover
```

Phases 01–09 remain historically completed; the amendments extend the relevant foundations without erasing that history.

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

## Phase 01 Amendment — AI Deployment Profiles and Gateway Foundation

**Execution note:** introduced after Phase 09 and completed before the Phase 07 LiteLLM amendment and Phase 10.

### Goal

Add environment-aware AI configuration without performing inference yet.

### Scope

- `DEPLOYMENT_PROFILE` with at least `development` and `company`.
- Separate LLM-gateway configuration from embedding-backend configuration.
- LiteLLM-compatible LLM gateway contract.
- Development profile may use an explicitly enabled external LiteLLM-compatible endpoint for synthetic/test data only.
- Company profile permits only approved internal AI endpoints and must be able to operate without public internet.
- External development AI access is disabled by default and requires explicit opt-in.
- AI gateway credentials remain environment/secrets only.
- Sanitized configuration diagnostics must never reveal tokens.
- No model inference or embedding requests in this amendment.
- No database migration is expected.

### Architectural rule

```text
CloudVision
├─ LLMGateway
│  └─ LiteLLM-compatible endpoint
└─ EmbeddingBackend
   └─ pluggable backend implemented in Phase 10
```

The LLM gateway and embedding backend are different capabilities. In the intended company deployment, LLMs are exposed through the company's internal LiteLLM service while `Multilingual-e5-Large-Instruct` is provided locally as the planned text embedding backend.

### Acceptance criteria

- Development and company profiles validate deterministically.
- Company profile rejects accidental public/external AI endpoints.
- Development external AI requires explicit opt-in and a synthetic/test-only policy.
- No AI network request occurs during settings import, application startup, or `/api/health`.
- Existing ServiceNow GET-only protections are unchanged; AI gateway POST semantics must never weaken or broaden ServiceNow permissions.
- Existing Phase 01–09 regressions remain green.
- `DATA_DICTIONARY.md` remains generated from SQLAlchemy models and is unchanged when no schema changes occur.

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

## Phase 07 Amendment — LiteLLM Classification Backend

**Execution note:** run after the Phase 01 AI Gateway Amendment and before Phase 10.

### Goal

Adapt the existing Phase 07 classifier to the shared LiteLLM-compatible gateway without changing classification semantics, taxonomy, provenance, confidence rules, or ServiceNow isolation.

### Scope

- Replace the runtime assumption "model must be local/private on the same environment" with "model must be reachable through an approved deployment-profile AI gateway".
- Reuse the shared LLM gateway configuration from the Phase 01 amendment.
- Development may use the external development LiteLLM gateway only with synthetic/test data.
- Company profile uses the internal company LiteLLM gateway.
- Keep classifier failures isolated from ServiceNow synchronization.
- Preserve structured output validation, prompt-injection boundaries, model/prompt/input fingerprints, and reclassification policy.
- Do not introduce embeddings or RAG here.

### Planned company role

The intended classifier model is `qwen3.6-27B-FP8`, subject to actual LiteLLM model-alias validation during Phase 25. Do not hard-code the alias into business logic.

---

# Phase 08 — WhatsApp Export Ingestion and Duplicate Protection

## Goal

Import the newest WhatsApp export safely without logical duplicates.

## Scope

- `input-export/` discovery.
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

- Deterministic occurrence-based conversation/session grouping.
- Exact ServiceNow record-number candidate extraction and local resolution.
- Exact `sys_id` extraction, including copied ServiceNow URL text, with local resolution only.
- One selected successful current-version WhatsApp import as the projection scope.
- Unambiguous single-record conversation-context propagation.
- Multi-record conversation ambiguity suppression.
- Repeated-canonical occurrence guard.
- Versioned correlation evidence and rebuild ownership.
- No fuzzy/semantic/AI matching in this phase.

## Key rule

Do not create two operational events merely because both WhatsApp and ServiceNow mention the same event.

## Acceptance criteria

- Correlation links are explainable.
- WhatsApp context can enrich a ServiceNow event.
- Analytics can avoid double-counting.

---

# Phase 10 — Search Index and Pluggable Embedding Foundation

## Goal

Turn operational records into a searchable internal knowledge base while keeping the embedding implementation replaceable between development and the final company environment.

## Scope

- pgvector.
- `EmbeddingBackend` abstraction independent from the LLM gateway.
- Development/test embedding backend that uses synthetic/non-company data where external services are involved.
- Company target backend: local `Multilingual-e5-Large-Instruct`.
- Searchable document builder.
- Record chunking.
- Metadata filters.
- Incremental index updates.
- Full re-embedding/rebuild command.
- Embedding provenance: model identifier, semantic version/revision, vector dimension, document/input hash, and index version.
- Retrieval API.
- Internal source references.

## Priority source

Change activity data, especially title, short description, description, and implementation/details fields.

## Acceptance criteria

- Search architecture does not depend on one embedding vendor or transport.
- Company profile can use the local company embedding backend without public internet.
- Changing embedding model/version/dimension has an explicit rebuild path and never silently mixes incompatible vector spaces.
- Updated records replace old index content.
- Results return source identity and timestamps.

---

# Phase 11 — Hebrew AI Assistant through the Approved LLM Gateway

## Goal

Build the AI home page and backend Q&A workflow on the shared deployment-profile LLM gateway.

## Scope

- Hebrew chat UI.
- Retrieval pipeline.
- Time-aware questions.
- Service/team filters inferred from the question.
- `LLMGateway` abstraction using the LiteLLM-compatible backend established by the Phase 01/07 amendments.
- Source-backed answer generation.
- Conversation context.
- No-evidence behavior.
- Response latency instrumentation.
- Provider/model provenance without leaking credentials.

## Rules

- Development external AI may receive synthetic/test data only.
- Company profile uses approved internal AI services and indexed company data.
- No public web retrieval in production.
- Never invent an operational fact.
- Clearly say when the local data does not support an answer.

## Planned company role

The intended assistant/reasoning model is `OpenAI gpt-oss--120b`, subject to actual LiteLLM model-alias validation during Phase 25. Do not hard-code the alias into business logic.

## Acceptance criteria

The assistant can answer Hebrew operational questions from retrieved source data and reference the records used, with the same application workflow under development and company deployment profiles.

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

Prepare CloudVision for the intended company closed-network profile.

## Scope

- Remove accidental external dependencies.
- Local package/artifact deployment strategy.
- Enforce `DEPLOYMENT_PROFILE=company`.
- Internal LiteLLM hostname allowlist and external-AI denial.
- Company DNS / `NO_PROXY` / proxy-boundary handling as required.
- Company TLS/CA trust configuration without disabling certificate validation.
- Internal AI credential handling and rotation points.
- Local embedding-backend deployment/readiness for `Multilingual-e5-Large-Instruct`.
- AI gateway and embedding health/readiness checks.
- Timeouts, retry budgets, concurrency/rate-limit behavior.
- Security headers.
- RBAC/authentication integration point.
- Backup/restore.
- Database/vector indexes.
- Query performance.
- Log retention.
- Secret handling.
- Failure recovery documentation.

## Acceptance criteria

Core structured functionality works with public internet unavailable, and AI functionality uses only approved company-internal LLM endpoints plus the configured local embedding backend.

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
- Deployment-profile boundary tests.
- Development external-AI safeguards.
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


---

# Phase 25 — Company Network & AI Platform Cutover

## Goal

Adapt the completed product to the exact company network, AI platform, security boundary, and production source instances without redesigning the application.

## Scope

- Validate the real internal LiteLLM base URL, authentication mechanism, TLS/CA chain, DNS, proxy/no-proxy behavior, and health contract.
- Validate the actual LiteLLM model aliases exposed for:
  - change classification (`qwen3.6-27B-FP8` intended)
  - Hebrew assistant/reasoning (`OpenAI gpt-oss--120b` intended)
- Validate the local `Multilingual-e5-Large-Instruct` deployment contract and actual embedding dimension.
- Benchmark the approved embedding backend on representative Hebrew/English operational retrieval.
- Rebuild all search embeddings using the final company embedding model/version.
- Deliberately reclassify changes if the final classifier/model or prompt policy requires it.
- Re-run ServiceNow schema discovery against the company instance and review drift before any migration.
- Validate Grafana connectivity with company credentials/configuration.
- Replace development-only external AI settings with the company profile.
- Confirm public external AI and public web access are unavailable/unused.
- Execute closed-network end-to-end tests using approved real-company data only inside the company environment.
- Finalize operations/security runbooks with the exact company settings, while keeping secrets out of Git.

## Rules

- No automatic source-schema mutation.
- No automatic embedding/model migration without an explicit rebuild/reconciliation step.
- No production company data may be sent to the development external LiteLLM gateway.
- Model aliases, dimensions, URLs, CA paths, and authentication details are validated from the real company environment rather than guessed earlier.

## Acceptance criteria

- CloudVision operates end to end with public internet unavailable.
- LLM traffic goes only to the approved company-internal LiteLLM service.
- Embeddings are generated by the approved local company embedding backend.
- Search/RAG uses one coherent final embedding space.
- Classification and assistant model provenance reflect the actual company model aliases/versions.
- ServiceNow remains read-only.
- No secrets are committed.
- Full regression and closed-network E2E suites pass.
