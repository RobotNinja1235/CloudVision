# CloudVision — PROJECT_SPEC.md

## 1. Purpose

CloudVision is an internal, local-first cloud operations intelligence platform that consolidates operational knowledge from ServiceNow, WhatsApp exports, and Grafana into one searchable database and one web application.

The platform must help users understand:

- What happened in the cloud environment.
- Which team performed which activity.
- Which customer-facing incidents and urgent requests occurred.
- Which operational problems were reported and how they progressed.
- Which DCI links were up or down.
- How planned activity durations compare with actual execution.
- What changes belong to the long-running "Big Project".
- How the organization, teams, managers, and team leaders are structured.
- What the most important operational trends are over a selected time range.
- How to ask questions in Hebrew and receive answers based only on local company data.

The final production environment is expected to be a closed network. Therefore, the production architecture must not depend on public internet access or external knowledge sources at runtime.

---

## 2. Core Design Principles

### 2.1 ServiceNow is read-only

CloudVision must never create, update, or delete records in ServiceNow.

All ServiceNow integrations are read-only.

### 2.2 Source facts and derived facts must be separated

Data copied from ServiceNow must remain distinguishable from values calculated by CloudVision.

Source columns keep their ServiceNow internal column names.

CloudVision-only columns must use explicit names that make it obvious that they are derived locally.

### 2.3 Deterministic ingestion before AI

Critical synchronization, deduplication, timestamps, durations, and calculations must be deterministic code.

AI must not be responsible for core database synchronization.

AI should only be used where text understanding is actually required, such as activity classification, semantic summarization, relationship discovery, and natural-language question answering.

### 2.4 No duplicated facts

The same operational event may be mentioned both in ServiceNow and WhatsApp.

CloudVision must preserve provenance and avoid counting the same real-world event twice.

### 2.5 Environment-aware AI with company-contained production

The final production system must use only company-approved AI services and locally indexed company information inside the company network.

CloudVision has two deployment profiles:

- `development`: may use an external LiteLLM-compatible test gateway on the regular network, but only when explicitly enabled. External AI is disabled by default. The gateway is intended for synthetic/test data; that intent is documented, and is not a condition the configuration enforces.
- `company`: uses only approved internal AI endpoints and local company dependencies, with no public-internet requirement.

Production answers must not use public web knowledge unless a future explicit feature explicitly changes that policy.

No real company ServiceNow, WhatsApp, incident, request, service, customer, or other internal operational content may be sent to the external development AI gateway.

### 2.6 The knowledge base is continuously mutable

CloudVision's operational database is never a snapshot. Every ServiceNow
record can change, and synchronisation runs roughly every 10 minutes, so a
change written in ServiceNow at 12:05 is in PostgreSQL by 12:25 and every
derived view has to account for that.

The consequence for the AI architecture is specific, and it is the one that is
easiest to get wrong:

> **The model is never retrained.** Its weights have nothing to do with
> CloudVision's data. What changes is the **search index**: documents are
> rebuilt and re-embedded, and retrieval then hands current facts to a model
> that has never seen them before and will not remember them afterwards.

Language matters here because the wrong words lead to the wrong design.
CloudVision has a *source database*, *searchable documents*, *embeddings*, a
*vector/search index*, an *indexed source version*, *index refresh*,
*re-indexing / re-embedding*, and *reconciliation*. It has no "model learning
the database", no "training", and no "AI memory" that a record is written
into.

Three rules follow:

- **Freshness is per record, not global.** Whether a record is represented in
  the index is a fact about that record and that index version - never a
  single timestamp covering everything.
- **Indexing failure never corrupts the source.** The database stays
  authoritative and current whether or not the index caught up.
- **Structured questions go to the database.** Counts, averages, groupings and
  time filters are SQL over authoritative columns. Retrieval and the model are
  for questions that need the *text*. A number that a model summarised out of
  retrieved chunks is a worse number than the one the database can compute.

Phase 10 owns the implementation. Section 7.4 states the contract it must meet.

### 2.7 Easy to operate

The architecture should be professional but not unnecessarily complex.

Prefer a small number of clearly separated services over a distributed microservice architecture.

---

## 3. Recommended Technology Stack

This stack is intentionally simple enough for one project while still being production-friendly.

### Backend

- Python 3.12+
- FastAPI
- SQLAlchemy 2.x
- Alembic for migrations
- Pydantic
- HTTPX for outbound read-only API calls
- APScheduler or a dedicated scheduler process for periodic synchronization

### Database

- PostgreSQL
- pgvector extension for semantic search and local RAG embeddings

### Frontend

- React
- TypeScript
- Vite
- React Router
- TanStack Query
- A charting library such as Apache ECharts or Recharts
- CSS Modules, Tailwind, or a small design-system layer

### AI Gateway and Embedding Backends

Preferred abstractions:

- `LLMGateway` interface for chat/classification generation.
- LiteLLM-compatible HTTP implementation for LLM access.
- `EmbeddingBackend` interface, separate from the LLM gateway.
- PostgreSQL + pgvector as the vector store.

Deployment intent:

- Development: an explicitly enabled LiteLLM-compatible external compatibility gateway may be used. It is intended for synthetic/test data, which `AI_DATA_POLICY` declares and does not enforce.
- Company: LLM traffic goes through the internal company LiteLLM service (`models.ai-services.company-name` as the current deployment target; the exact production URL is validated in Phase 25).
- Company text embeddings are planned to use the locally available `Multilingual-e5-Large-Instruct` backend.
- Intended company LLM roles are `qwen3.6-27B-FP8` for change classification and `OpenAI gpt-oss--120b` for the main assistant/reasoning path, subject to actual LiteLLM model-alias validation in Phase 25.

No application business logic should depend directly on one model vendor, one model alias, one URL, or one embedding dimension.

### Testing

- Pytest
- Testcontainers or disposable PostgreSQL test database
- Frontend unit tests
- API integration tests
- Deterministic fixtures for ServiceNow, WhatsApp, and Grafana

---

## 4. High-Level Architecture

```text
ServiceNow --------\
                    \
WhatsApp exports ----> Ingestion / Sync Layer ---> PostgreSQL + pgvector
                    /          |                         |
Grafana -----------/           |                         |
                               v                         v
                         Derived Metrics           Search / Retrieval
                               |                         |
                               +-----------+-------------+
                                           |
                                        FastAPI
                                      /         \
                                     v           v
                              LLMGateway    EmbeddingBackend
                             (LiteLLM)        (pluggable)
                                     \           /
                                      v         v
                                  React Web Application
```

The ingestion layer should be divided into source adapters:

- `ServiceNowAdapter`
- `WhatsAppExportAdapter`
- `GrafanaAdapter`

A central `SyncOrchestrator` coordinates scheduled jobs, writes audit information, and makes sure only one instance of a sync job runs at a time.

This is preferable to autonomous "agents" for synchronization because synchronization must be predictable, repeatable, testable, and idempotent.

AI-style agents may be used later for analysis, but not for primary data correctness.

### 4.1 Deployment profiles and AI boundary

The AI integration must be configuration-driven rather than environment-specific business logic.

```text
development
├─ external LiteLLM-compatible gateway: explicit opt-in only
├─ data policy: declared, never a permission
└─ embedding backend: development/test implementation

company
├─ LLM gateway: approved internal LiteLLM service only
├─ public external AI: forbidden
├─ public web retrieval: forbidden
└─ embedding backend: approved local company backend
```

The LLM gateway and embedding backend are separate contracts. A local embedding model must not be forced through LiteLLM merely because the LLMs use LiteLLM.

Application startup and the base health endpoint must not perform model inference. AI readiness checks must be explicit, bounded, and safe.

The deployment profile is a security boundary, not just a convenience flag: company mode must reject accidental configuration of public/external AI endpoints.

The data policy is a declaration about a deployment, not an authorization axis:

- `development` + an external/public LLM gateway requires explicit opt-in — `AI_ALLOW_EXTERNAL_DEV=true`, and nothing further. Setting a URL is never consent by itself.
- `AI_DATA_POLICY` and `AI_DEVELOPMENT_DATA_IS_SYNTHETIC` state what a deployment believes its records contain. They are read, logged and reported; since Phase 15.1 no runtime path consults either to decide whether an AI capability may run or whether a request may be made.
- Pointing a development deployment at an external gateway and then loading it with real company records is a mistake for an operator to avoid. CloudVision states that expectation and does not enforce it from a settings field — a declaration about data cannot decide whether an endpoint is reachable.
- Which endpoints a deployment may be pointed at is decided by the deployment profile alone: under `development`, loopback or an allowlisted host, or an external host once opted in; under `company`, an allowlisted host over https, with no allow-all fallback.
- Phase-specific consumers must use the centralized endpoint decision rather than reimplementing endpoint authorization locally.

---

## 5. Source Systems

## 5.1 ServiceNow

ServiceNow is the main authoritative source for operational records.

The uploaded project description refers to these logical datasets:

- `problem`
- change activities, referred to in different places as `request_change` and `change_request`
- `incident`
- request items, referred to as `item_req_sc`

Because the document contains naming inconsistencies, the implementation must not guess the final internal ServiceNow table names.

Before importing production data, CloudVision must validate the exact internal table names and columns through ServiceNow metadata/API inspection.

The database table name must match the validated ServiceNow internal table name.

The database source column name must match the ServiceNow internal column name, not the label.

### Required source timestamp

Every imported ServiceNow table must include the ServiceNow update timestamp (`sys_updated_on`) using its real internal field name.

The project document also refers to `on_updated_sys`; this must be treated as a naming inconsistency and resolved during schema discovery instead of creating an incorrect duplicate source field.

### Initial import

There must be one explicit one-time initial import command.

It must:

1. Be launched manually.
2. Import only records from the previous one year, according to the project's agreed date filter.
3. Create/update the required database mirror tables.
4. Preserve ServiceNow internal table names and field names.
5. Be idempotent so accidental re-execution cannot duplicate data.
6. Record import execution metadata.
7. Never write to ServiceNow.

The command must not run automatically after setup.

Suggested command:

```bash
python -m cloudvision.jobs.initial_servicenow_import
```

It should require an explicit confirmation flag in non-test environments, for example:

```bash
python -m cloudvision.jobs.initial_servicenow_import --confirm
```

### Incremental synchronization

Every 10 minutes, CloudVision must check each configured ServiceNow table for records created or updated since the previous successful synchronization watermark.

> **Amended by ChangeForge (§10b).** The cadence was 30 minutes through Phase
> 15. It is now **10** (`SERVICENOW_SYNC_INTERVAL_MINUTES`), and globally
> rather than for Change alone: there is one scheduler, one `run_cycle()` and
> one interval setting, so a Change-only cadence would have required a second
> scheduler. The read-time watermark overlap is 300 seconds.

Do not rely only on "current time minus 10 minutes".

Instead, persist a per-source/per-table synchronization watermark.

Flow:

1. Read last successful watermark.
2. Query ServiceNow for records where `sys_updated_on > watermark`.
3. Upsert records by stable ServiceNow identity (`sys_id`).
4. Recompute only affected derived fields.
5. Commit transaction.
6. Advance watermark only after successful commit.

This prevents gaps after outages or temporary failures.

ServiceNow records are not expected to be physically deleted; cancelled/closed state changes are synchronized as normal updates.

---

## 5.2 WhatsApp Exports

Project directory:

```text
input-export/
```

CloudVision must inspect this directory and process the newest supported WhatsApp export.

The application must not blindly delete older files before the new file is successfully parsed and stored.

Recommended flow:

1. Discover exports.
2. Select newest valid export.
3. Parse.
4. Calculate canonical message identities.
5. Store canonical messages and import occurrences.
6. Reconcile/correlate messages with known ServiceNow records.
7. Mark import successful.
8. Only then archive or remove superseded export files according to configuration.

> **How step 4 is implemented, since Phase 17.1.** This specification asked for a
> *canonical message fingerprint*, and for several phases that was a SHA-256 over
> the message's normalised content. It is now
> `source_key = (epoch_seconds << 20) | ordinal_within_second` — one ordered
> `BIGINT` derived from what the export says and where the message sits in it.
> The requirement is unchanged and still met: a repeated export must not create a
> second logical message. What changed is that identity is structural rather than
> hashed, which also makes it the chronological order and the ingestion
> watermark. See
> [`operations/WHATSAPP_EXPORT_INGESTION.md`](operations/WHATSAPP_EXPORT_INGESTION.md).
>
> Step 1 has also moved: the ordinary arrival is an upload through the Knowledge
> Sources page, which imports and publishes. Nothing polls the directory for a
> change.

### Duplicate protection

WhatsApp exports can overlap.

Use two layers:

- Canonical message identity (`source_key`).
- Import occurrence/provenance.

A repeated export must not create a second logical message.

### Conversation understanding

The parser/analysis pipeline must account for:

- Multiple people discussing the same service.
- Replies that do not repeat the service name.
- Several consecutive messages belonging to one incident/problem/activity.
- Short operational messages that are not useful by themselves.

Low-value messages such as "activity started", "activity ended", opening a bridge, or a daily activity list should not automatically become standalone insights.

They may still be useful as supporting evidence when correlated with a ServiceNow record.

### Correlation with ServiceNow

The same event may appear in both WhatsApp and ServiceNow.

The accepted Phase 09 implementation is deliberately deterministic:

- extract exact ServiceNow record numbers from WhatsApp text and resolve them locally
- extract exact `sys_id` values, including those copied inside ServiceNow URL text, and resolve them locally
- propagate one record through conversation context only when authored messages indicate exactly one unambiguous record
- suppress propagation when a conversation points to multiple records
- preserve occurrence-aware/repeated-canonical guards
- store versioned correlation evidence so Phase 09 can rebuild only the evidence it owns

Phase 09 does **not** use fuzzy matching, textual similarity, embeddings, or LLM-based matching.

Service names, customer names, activity titles, timestamps, team names, or semantic similarity may support a future explicitly scoped correlation enhancement, but they must not be silently introduced into the accepted Phase 09 matching contract.

Correlation must produce a link/evidence record instead of duplicating the event.

---

## 5.3 Grafana

Grafana is the operational source for DCI line status.

Credentials/tokens must be loaded from environment variables.

No token or password may be committed to Git.

The system should use a `GrafanaAdapter` and query the required dashboard/data through supported Grafana APIs or the configured underlying datasource route.

The exact query structure should be discovered and validated during implementation.

Required DCI concepts:

- Data center/site
- Peer data center/site
- DCI line
- DCI line type: `data` or `OOB`
- Status: `up` or `down`
- Observation timestamp

The project currently expects four data centers in the final demo configuration.

Each site may have one or more DCI links to every other site.

---

## 6. Database Strategy

## 6.1 ServiceNow mirror tables

For each imported ServiceNow table:

- Database table name = validated ServiceNow internal table name.
- Source columns = validated ServiceNow internal column names.
- `sys_id` is the stable logical identity.
- `sys_updated_on` is preserved.
- Source values are not silently renamed.

Additional CloudVision-only columns may exist in the same table if required by the project, but they must be clearly documented and migrated through Alembic.

A metadata table should also track sync behavior.

Suggested tables:

```text
sync_state
sync_runs
source_imports
```

---

## 6.2 Derived fields for change activities

The project description requests the following local-only fields for the change activity table.

Because the document alternates between `request_change` and `change_request`, apply these fields to the validated activity table selected during schema discovery.

> **Superseded by ChangeForge (§10b), which is implemented.** The seven names
> below are the pre-amendment ones. They were the shipped schema through Phase
> 15 and **are not columns any more**: ChangeForge renamed all seven to the
> `db_*` form and added `db_duration`. §10b holds the rename table, and the
> rules stated in this section below are written in the retired names - read
> them for the reasoning, and [`operations/CHANGE_TIMING_METRICS.md`](operations/CHANGE_TIMING_METRICS.md)
> for what actually runs. Two rules did not survive the amendment: the
> lifecycle field is `u_state`, not `state`, and planned duration is
> `db_duration`, not `end_date - start_date`.

Canonical CloudVision names — **pre-amendment; none of these columns
exists.** The current names are in the §10b rename table:

```text
date_start_actual_db
date_end_actual_db
duration_actual_db
unused_percent_actual_db
exceeded_percent_actual_db
duration_delay_db
change_type_db
```

If compatibility with an already-created schema requires the original spelling, add a migration/alias layer rather than silently creating multiple conflicting columns.

### Actual start

When the activity state transitions into the configured "Implement / in progress" state:

- If `date_start_actual_db` is empty, set it to the ServiceNow update timestamp associated with that transition.
- If `date_end_actual_db` is already populated because the activity was reopened, clear the previous end timestamp before starting the new execution interval.

Do not use the timestamp from a later unrelated sync update.

To make this reliable, CloudVision should keep state-transition history locally.

### Actual end

When the state transitions into the configured "Closed" state:

- Set `date_end_actual_db` to the ServiceNow update timestamp associated with the closing transition.
- If `date_start_actual_db` is empty, fall back to the planned start field only as the project explicitly requires.

### Actual duration

When both actual timestamps exist:

```text
duration_actual_db = date_end_actual_db - date_start_actual_db
```

Store duration in a database-native duration representation where possible, preferably PostgreSQL `INTERVAL`.

Expose formatted duration through the API/UI.

### Unused planned time percentage

Goal: show how much planned duration was not used when the activity finished earlier than planned.

Recommended mathematically consistent formula:

```text
if actual_duration >= planned_duration:
    unused_percent_actual_db = 0
else:
    unused_percent_actual_db =
        ((planned_duration - actual_duration) / planned_duration) * 100
```

Guard against zero/null planned duration.

### Exceeded planned time percentage

Goal: show how much the actual duration exceeded the planned duration.

```text
if actual_duration <= planned_duration:
    exceeded_percent_actual_db = 0
else:
    exceeded_percent_actual_db =
        ((actual_duration - planned_duration) / planned_duration) * 100
```

Guard against zero/null planned duration.

### Delay duration

Goal: show how late the activity actually finished compared with the planned end.

```text
if actual_end <= planned_end:
    duration_delay_db = 0
else:
    duration_delay_db = actual_end - planned_end
```

Store as `INTERVAL`.

### Change type classification

`change_type_db` is CloudVision AI-derived metadata produced through the approved deployment-profile LLM backend.

Allowed values:

- Maintenance
- Upgrade
- Backup and Restore
- Migration
- Decommissioning
- Certificate Renewal
- Incident Remediation

The classifier should inspect activity title, short description, description, implementation steps, and other relevant local fields.

Classification rules from the project description include:

- Decommissioning: application deletion or physical component decommissioning.
- Maintenance: new system/service/component installation, validation/testing, load testing, DR/failover, deployment, or similar operational maintenance.
- Migration: moving data/system/server to another environment, data center, region, or system.
- Upgrade: patching, server updates, version upgrades.
- Backup and Restore: backup/restore related activities.
- Certificate Renewal: certificate renewal activities.
- Incident Remediation: activity whose purpose is fixing an operational failure.

The classifier must return:

- selected type
- confidence
- brief evidence/reason
- classifier/model version

Low-confidence cases should be reviewable in the UI.

---

## 6.3 State transition history

A mirror of only the latest ServiceNow row is not enough to reconstruct the exact time a state changed after the fact.

Therefore CloudVision should maintain local transition history for synchronized activity records.

Suggested table:

```text
change_state_history
```

Fields:

```text
id
change_sys_id
previous_state
new_state
observed_sys_updated_on
observed_at
source_sync_run_id
```

This supports reliable actual start/end tracking and future analytics.

---

## 7. Knowledge and AI Architecture

## 7.1 Goal

The AI home page should behave like a company-aware GPT-style assistant in Hebrew.

It must understand CloudVision's local operational history, particularly change activities and their descriptions.

It should be able to answer questions such as:

- What changed in a service recently?
- Which team worked on a given platform?
- What happened during a specific period?
- Which upgrades or migrations were performed?
- What is the current/latest known sequence of activities for a service?
- What operational issues have repeatedly occurred?
- What happened in the Big Project recently?

## 7.2 Deployment-aware model access and no public web knowledge in production

Production answers must be grounded only in indexed company sources and generated through approved company-internal AI services.

During development, an external LiteLLM-compatible gateway may be used only when explicitly enabled. The development gateway exists to validate CloudVision's API contract and workflow, not to process company data — an expectation CloudVision states rather than one it enforces from a data declaration.

The assistant should explicitly distinguish:

- verified database facts
- inferred relationships
- AI summaries

It must not invent missing operational facts.

## 7.3 RAG pipeline

Recommended pipeline:

1. Normalize source records.
2. Build searchable text documents from relevant fields.
3. Chunk long descriptions when necessary.
4. Create embeddings through the configured `EmbeddingBackend`.
5. Store embeddings in pgvector with model/version/dimension/input-hash provenance.
6. Retrieve only within a compatible embedding model/version space using semantic similarity plus metadata filters.
7. Re-rank locally/through an approved internal component if needed.
8. Generate the Hebrew answer through `LLMGateway` with citations/references to internal records.

Metadata filters should include:

- source table
- sys_id
- record number
- team
- service
- customer
- status/state
- timestamps
- activity type

## 7.4 Incremental indexing against a moving database

The index trails a database that never stops changing. This section is the
contract Phase 10 must satisfy; it does not prescribe the schema.

**Implementation status:** the architecture contract is FINAL; the persistent
search/index schema, embedding calls, pgvector generations, reconciliation, and
retrieval foundation are implemented in Phase 10 and are not assumed to exist
before that phase completes.

### The refresh path

```text
ServiceNow sync
      |
      v
PostgreSQL commit                     <- authoritative, current, done
      |
      v
which records' searchable form is new or stale?
      |
      v
build / rebuild searchable documents
      |
      v
EmbeddingBackend
      |
      v
pgvector index
      |
      v
RAG retrieval
```

The second step is the whole problem. Answering it needs per-record
provenance, recorded for every indexed representation:

```text
source table                    embedding model identifier
source record identity          embedding model/service version
source sys_updated_on           embedding dimension
document/input hash             index/document semantic version
indexed_at                      index status / failure state
```

### Deciding what to do with a record

Two stages, and keeping them separate is what makes this affordable. A newer
`sys_updated_on` is a cheap signal that the record *might* have changed in a
way that matters; the **document hash decides whether it did**. Only the
second stage may spend an embedding call.

```text
stage 1 - cheap, from the mirror row
    is sys_updated_on newer than the indexed one?   -> re-examine
    is there no compatible index representation?    -> index

stage 2 - rebuild the searchable document, hash it
    hash differs from the indexed one?              -> re-embed
    hash identical?                                 -> refresh the recorded
                                                      source version, skip
                                                      the embedding
```

| Situation | Test | Action |
|---|---|---|
| **New** | no compatible index representation exists | build and embed |
| **Candidate** | source `sys_updated_on` is newer than the indexed one | rebuild the document and compare hashes |
| **Changed** | rebuilt document hash differs from the indexed one | re-embed |
| **Non-semantic update** | timestamp moved, hash identical | record the new source version, **no embedding call** |
| **Unchanged** | timestamp unchanged and a compatible representation exists | **skip entirely** |
| **Version change** | representation was built under a different embedding model, version or dimension | rebuild |

**Absence of compatible index state - not a timestamp - is what makes a record
"not indexed".** That single choice is what catches a newly created record, a
record missed by a failed run, a record imported late, *and* a record needing
rebuild after a version change. A global `last_indexed_at` watermark catches
only the first, and silently loses the rest. `sys_created_on` remains useful
provenance; it is not the authority.

**The document hash is what makes this affordable.** ServiceNow updates
`sys_updated_on` for changes that touch nothing a reader would search - a
state code, an assignment. Rebuilding the document is cheap; embedding it is
not. So the timestamp only ever earns a record a rebuild-and-compare, and the
hash is the sole authority for spending an embedding call. Phase 10 must
define, per table, exactly which fields contribute to that document.

The recorded source version is still advanced for a non-semantic update, so
the same record is not re-examined on every subsequent cycle.

### Failure isolation

An indexing failure must never roll back a synchronisation:

```text
ServiceNow sync succeeds  ->  DB is current and authoritative
                          ->  index refresh may independently fail
```

When embedding or indexing fails, the synchronised data stays, the index work
is marked pending or failed, and a later run retries it. No global state may
advance in a way that permanently skips the failed records - which is again
why per-record provenance rather than one watermark.

### Reconciliation runs in both directions

Reconciliation is a required capability, not an optional extra - and asking
only one question makes it half a capability. A later run must answer both:

**Missing** — *which current searchable documents have no compatible,
successful index representation?* These are the records a failed run dropped,
a late import added, or a version change invalidated. They get built.

**Orphaned** — *which successful representations no longer correspond to a
current source?* These get tombstoned or deleted. The sources that stop being
current are:

- a record that stops being **eligible** to index - the searchable-document
  builder narrowing which records qualify, or a record ageing out of the
  import window. ServiceNow is not expected to hard-delete, and the
  incremental sync only sees `sys_updated_on > watermark`, so a record that
  silently stops qualifying produces *no update at all*. Detecting that needs
  a periodic membership inventory - the set of eligible source identities
  diffed against the set of indexed ones - not an update feed;
- a WhatsApp projection **deselected** - Phase 10 indexes only the selected
  current import, so changing that selection strands the previous projection.
  Without the inverse question it stays retrievable indefinitely, which is
  precisely the double-counting Phase 09 exists to prevent;
- a document superseded by a rebuild, whose old chunks would otherwise linger
  beside the new ones;
- a representation whose recorded hash no longer matches any current document.

An index that only ever grows is not a refreshed index. It is an archive that
answers questions with facts that stopped being true.

### Replacement is atomic

Re-embedding a changed document replaces chunks, and a document can produce
several. A partially completed replacement must never be retrievable: no
window in which old and new chunks for one record are both live, and none in
which a record is briefly absent.

Two properties Phase 10 must provide:

- **Idempotent chunk identity**, so a retried replacement converges instead of
  accumulating duplicates.
- **Transactional publication**, so a replacement becomes current in one step
  and a crash mid-write leaves the previous representation intact and current.

"Obsolete representations are not retrievable" is an invariant, and an
invariant needs a stated mechanism and a stated recovery - not just an
acceptance criterion.

### Index generations and cutover

Per-record version compatibility stops two spaces being *compared*. It does
not stop a rebuild being *incomplete*, and that is a different failure:
switching retrieval to a new embedding version halfway through silently loses
every record not yet rebuilt. Nothing raises; answers simply get worse.

So an embedding space is a **generation** with an explicit lifecycle:

```text
building   -> accepting representations, not retrievable
complete   -> reconciliation proves every current document is represented
active     -> the one generation retrieval binds to
superseded -> retained for rollback, not retrievable
failed     -> abandoned; the previous generation stays active
```

The rules that make a cutover safe:

- Retrieval binds to **exactly one** active generation. Never two, never none.
- A generation becomes active only after reconciliation proves completeness
  **against an immutable source boundary**. Counting "expected" against a
  database that keeps committing proves nothing: a record committed after the
  count is taken and before activation passes every check while being absent
  from the generation that just went live. The boundary is an explicit
  snapshot or a per-table committed watermark; deltas that arrive after it are
  caught up and reconciled through the same boundary before the switch.
- Activation is a **single atomic switch**, not a per-record migration.
- The previous generation is retained until the new one is confirmed, so a
  failed cutover is a rollback rather than an outage.
- Two rebuilds cannot activate concurrently.

Phase 25 performs exactly this transition to the company's embedding model.
Phase 24 tests it, including a failed cutover and a concurrent one.

### Partial synchronisation

Synchronisation already isolates failures per table: a cycle where
`change_request` and `problem` succeed while `incident` fails is normal and
correct. The index must not conclude that `incident` is current because the
cycle as a whole finished. Freshness is tracked per record and per table -
never as one "indexed through 12:30" mark across all four.

### Embedding-space changes

A record whose text never changed still needs re-embedding when the embedding
space does. Index representations are therefore keyed by embedding model,
model/service version, dimension, and document semantic version, and retrieval
reads **only** within one compatible space. Vectors from two spaces are not
comparable, and a similarity score computed across them is a plausible number
that means nothing.

Moving to the company's `Multilingual-e5-Large-Instruct` is exactly this case,
and Phase 25 performs it as a controlled full rebuild. The dimension is
discovered from the real backend; it is never hard-coded.

---

## 7.5 Cross-phase concurrency contract

Three phases write data the search index depends on, and they run
concurrently: Phase 05 publishes the ServiceNow mirror, Phase 09 replaces the
WhatsApp conversation projection, and Phase 10 activates search index
generations. What follows are the invariants that hold across them. They are
stated as invariants rather than as an implementation because the mechanisms
may change; these must not.

### The source-publication barrier

One database-backed barrier is shared by every publisher of authoritative
state and by the search index cutover.

- **Authoritative publishers hold it shared, for the duration of the
  transaction that publishes.** Phase 05 mirror pages (incremental and initial
  import) and Phase 09 projection replacement take it before their first
  authoritative write; their commit releases it. Shared holders never block
  each other.
- **The Phase 10 cutover holds it exclusively**, and only around its final
  catch-up, completeness proof, activation and post-activation proof. Expensive
  embedding work happens outside it.

The invariant:

> Every authoritative commit that occurs before a generation's activation
> boundary is represented in that generation before it is considered safely
> active. A commit that occurs after the boundary is discoverable as work owed
> to the newly active generation.

There is no invisible middle state, and neither case depends on a post-commit
hook having run.

### Global lock acquisition order

```text
source-publication barrier  ->  search writer barrier  ->  row locks
```

Every caller takes these in that order, or takes only a prefix of it. No caller
acquires the source-publication barrier while holding either of the others, so
no cycle can form. In particular, no phase waits on an advisory lock while
holding row locks that another participant needs.

### Authoritative commits never depend on indexing

A ServiceNow mirror commit and a WhatsApp projection publication are
authoritative on their own. Classification (Phase 07) and indexing (Phase 10)
run **after** the commit, in their own transactions, and their failure never
rolls back, delays or invalidates the source commit and never holds a
watermark back. No embedding, model call or other network work occurs inside an
authoritative source transaction, and the source-publication barrier is never
held across one.

ServiceNow remains strictly read-only in every phase.

### A crash after a source commit remains repairable

Because the index hooks are best-effort, a process may die between an
authoritative commit and the indexing that would have followed it. That is a
supported outcome, not an error: reconciliation asks which records lack a
current representation — never which records were recently synchronised — so
the work is rediscovered and repaired. The barrier removes the race; it does not
replace this path, and this path must not be removed.

### Retrieval linearizes with activation

The final active-generation validation and the similarity search share one
database linearization point. There is no execution in which a newly activated
generation is committed and retrieval subsequently returns ordinary current
results from the generation it replaced.

A generation change causes a bounded retry, never a stale answer and never an
empty result presented as success. "The active generation changed" and "the
active generation held nothing close enough" remain distinguishable outcomes.

Query embedding never runs inside a database transaction.

### Search freshness covers every input to the searchable text

A search document's freshness is defined by every input capable of changing it,
not by the source system's timestamp alone. Where a document contains a
CloudVision-derived field, that field has its own persistent freshness signal.

Concretely: a change document depends on ServiceNow source facts, on the current
accepted Phase 07 classification, on the document semantics version, and on the
embedding generation's compatibility identity. A derived field changing without
the source timestamp moving must still make the record owed work.

Two decisions stay separate. **Candidate freshness** determines what must be
rebuilt and compared; the **document hash** determines what must be re-embedded.
A derived change that leaves the searchable text identical updates provenance
and does not pay for a model call.

Every freshness component must remain monotonic through publication: a worker
carrying an older value of *any* component may not overwrite a newer one, and
comparing only the source timestamp is insufficient where a derived component
exists.

Discovery is a reconciliation guarantee, never a hook guarantee. A derived-state
commit followed by a crash, with no indexing hook running at all, must still be
found by the next scheduled reconciliation.

### A cutover finalises against the boundary it can still see

The source boundary a long build captured is what it fills against, and is not
the authority for activation. After acquiring exclusive source-publication
protection, a cutover re-resolves the current authoritative boundary and uses
that for its final catch-up, completeness proof, activation, post-activation
proof and recorded provenance.

Any authoritative projection committed before the cutover owns that protection
is represented in the generation being activated. Convergence on a boundary
that moved happens outside the protection, bounded, so authoritative publishers
are never held behind an embedding workload; at the activation point itself the
boundary is stable.

Completeness is two-sided. A generation is not complete merely because nothing
is missing: retrievable content belonging to a projection that has been
replaced also makes it incomplete, and blocks activation.

### Ordinary writes versus privileged cutover writes

- An **ordinary runtime writer** — the post-sync hook, incremental refresh,
  forward reconciliation — may write only the **currently active** generation.
- A **privileged writer** may write an inactive or superseded generation, and
  only while holding the exclusive cutover authority. This exists so a rollback
  candidate can be caught up before being put back.

This distinction is enforced centrally, in the statement that performs the
write, rather than by a flag a caller passes down a call stack.

A privileged capability is **scoped to a live cutover** and expires with it. It
carries no lifetime state of its own, cannot be revived, copied into a second
grant, or serialised, and the capability permitting writes to the active
generation is issued only against proof that the exclusive barrier is held. It
is validated at mutation time, so a capability retained past its scope — or
expiring between planning and publication — cannot write. Every operation that can change which generation is
active requires a real coordinator, and none of them degrade into an unbarriered
path when configuration is missing — they refuse.

### CLI exit codes tell the truth about partial failure

Where a command persists some work and leaves the rest owed, its exit code says
so. Exit `0` means the requested operation ran and completed; a run that could
not start, or that completed with records still unindexed or unclassified,
exits nonzero and distinctly. Successfully committed work is never rolled back
to make an exit code simpler, and this is never turned into all-or-nothing
behaviour: authoritative source safety and CLI success are separate concepts.

---

## 7.6 Phase 11 assistant orchestration and evidence contract

**Implementation status:** FINAL. Phase 11 passed independent product-correctness acceptance; `CV-11-001` through `CV-11-010` are resolved.

Phase 11 consumes the Phase 10 search foundation; it does not replace it. The
assistant turn has two possible evidence authorities and may use either or both:

```text
user question
      |
      v
validated question plan
      |
      +---------------------------+
      |                           |
      v                           v
authoritative SQL            Phase 10 retrieval
(structured facts)           (textual/semantic evidence)
      |                           |
      +-------------+-------------+
                    |
                    v
              evidence package
                    |
                    v
                LLMGateway
                    |
                    v
       Hebrew answer + source references
```

### Structured, semantic and hybrid questions

The routing distinction is a correctness contract, not merely an optimization:

- **Structured** questions whose result is a count, average, grouping, exact
  record lookup or explicit time-bounded list are executed through bounded
  SQLAlchemy/repository operations over the authoritative PostgreSQL models.
  The model may phrase the result but is not the authority that calculates it.
- **Semantic** questions use Phase 10 retrieval from the one current compatible
  active generation and keep the returned source provenance.
- **Hybrid** questions execute both paths. For example, "how many migrations
  happened this month and what were the important ones?" obtains the number
  from SQL and the narrative evidence from retrieval.
- A planning model may select a typed route/filter plan, but it does not return
  executable SQL. Structured operations, tables, dimensions and limits are
  validated against application-owned contracts.

Exact ServiceNow identifiers are resolved deterministically before semantic
similarity where possible. A nearby vector result must not displace an exact
record identity supplied by the user.

### Conversation context is not an authority for current facts

The assistant is multi-turn, but conversation history exists to resolve intent
and references such as "that service" or "what happened next". A later turn
must reacquire current SQL/search evidence. A previous assistant answer or its
old chunks are never treated as proof that a fact is still current.

This keeps the mutable-knowledge contract from §2.6 intact:

```text
conversation remembers what the user meant
current DB/index determines what is true now
```

If Phase 11 persists conversations locally, message/source rows preserve the
answer trail and evidence references; they do not duplicate the authoritative
source record as a new source of truth. Conversation context sent to the model
is bounded.

### Evidence and citations

The backend owns the evidence list. Semantic evidence preserves the Phase 10
source/generation/document/chunk provenance needed for inspection; exact-record
evidence preserves the canonical source identity; structured aggregates record
the source table, operation, filters, time range and contributing count.

The generation model may reference only evidence identifiers supplied in that
turn. A citation identifier that was not in the evidence package is not accepted
as a source. Multiple chunks from one record may be collapsed into one user
source card while retaining chunk-level provenance internally.

For aggregate answers, do not manufacture a record citation for the aggregate
number. The structured query itself is the deterministic evidence, with
representative record references included only as supporting detail where
useful.

### No-evidence behavior

If current CloudVision evidence is insufficient, the assistant says so in
Hebrew or asks a concise clarification. It does not fill an operational gap from
generic model knowledge and does not fabricate a source merely to produce an
answer.

### Time-aware questions

Time ranges are normalized with the configured application timezone. Common
Hebrew/English relative expressions and explicit date ranges should be resolved
deterministically where practical. The selected timestamp must match the intent
and source model; "created", "updated", activity execution and WhatsApp
discussion are not all the same time axis.

A vague default such as "recently" may use a configured window, but the applied
range must be visible in the plan/evidence/answer rather than hidden as an
unstated assumption.

### Model and transaction boundary

Phase 11 uses the existing `LLMGateway` and configured assistant model. The
planned company role is `OpenAI gpt-oss--120b`, with the real alias validated in
Phase 25; business logic does not branch on that literal alias.

No planner or answer-generation call runs while holding a long-lived database
transaction. Conversation reads, structured evidence reads and final
message/source persistence use short database transactions. Phase 10 query
embedding/retrieval retains its already accepted transaction and active-
generation semantics.

Application startup and the base health endpoint do not perform assistant
inference.

### Phase boundary

Phase 11 builds the focused AI/Home experience and its backend workflow. Phase
12 still owns the shared application shell, header/navigation and global
dashboard time-filter system. Phase 11 must remain easy for that shell to wrap
without implementing Phase 12 early.

---

## 8. Application Navigation and Shared Shell

**Implementation status:** FINAL. Implemented in Phase 12 and independently
accepted; `CV-12-001` through `CV-12-004` are resolved.

Phase 12 owns the common web shell. The shell wraps routed feature pages and must not duplicate feature implementation. Phase 11 AI/Home is the first real page integrated into it.

Main header/navigation:

1. AI / Home
2. Cloud Statistics
   - Change Activity Dashboard
   - Ticket / Incident Dashboard
   - Request Dashboard
   - Problem Dashboard
3. Big Project
4. Activity Coordination
5. DCI
6. Cloud Teams

Navigation text should be Hebrew in the actual product.

### 8.1 Shell contract

The shared shell must provide:

- one RTL application header/navigation surface;
- a routed page-content area;
- clear active-route indication;
- responsive desktop-first behavior;
- keyboard-usable navigation and submenu controls;
- an optional page-toolbar slot so future dashboard pages can mount shared controls without making those controls global to every feature;
- one source of truth for route/navigation metadata where practical.

The shell must preserve Phase 11 AI/Home behavior and scoped styles. A dashboard time filter must not silently become assistant conversation context.

Future feature routes may use a neutral placeholder during Phase 12 so navigation is not broken, but a placeholder must not fetch data, show fake metrics, or implement business logic owned by a later phase.

### 8.2 Runtime UI configuration

The frontend must obtain the configured application timezone from an application-owned runtime source rather than assuming the browser timezone. Reuse an existing safe mechanism when one exists.

If a minimal runtime UI-config API is required, it must be strictly allow-listed and expose only non-secret UI values such as the application timezone. It must never serialize the complete backend settings object or expose credentials, tokens, DSNs, usernames, private integration configuration, or internal policy details.

Phase 12 implemented this as `GET /api/ui-config`, returning exactly one allow-listed field - `timezone`. The allow-list is declarative rather than a filtered dump of settings: a response built by excluding known-bad names leaks whichever credential is added next. It is also exactly what the frontend reads; an endpoint returning more than its consumer uses is a claim nobody checks, and it drifts. A later phase needing another safe UI value adds it to that schema deliberately, with a consumer and a test, rather than introducing a second configuration endpoint.

`APP_TIMEZONE` is validated against the platform's IANA database when `Settings` is constructed, so an unusable zone cannot reach a running application at all. The frontend still validates the response before using it - defence against contract drift, since an unrecognised zone handed to `Intl` throws and would take the shared shell down over a configuration typo. When the value is unusable or the request fails, the frontend uses its documented product fallback and never the browser's zone.

---

## 9. Shared Time Filter

**Implementation status:** FINAL. The shared contract, preset semantics and backend validation were implemented in Phase 12 and independently accepted. The Phase 13 Change Activity dashboard and the Phase 14 Incident dashboard both consume it; the Incident dashboard's current-state snapshot panels deliberately do not, and take no time parameters at all.

Dashboard/statistics pages should include one visually consistent time-range control. It is a shared dashboard contract, not a hidden global filter on AI/Home or the Phase 18 weekly Activity Coordination controls.

Required options:

- Custom date range
- Today
- Yesterday
- Last week
- Last month
- Last 2 months
- Last 3 months
- Last 6 months
- Last year

Changing the selection must update all graphs and statistics on the consuming page. The browser must not fetch entire mirror tables and locally re-filter them.

Use one normalized API representation:

```json
{
  "from": "ISO-8601 timestamp",
  "to": "ISO-8601 timestamp",
  "timezone": "configured IANA application timezone"
}
```

### 9.1 Interval semantics

All structured dashboard queries use a half-open interval:

```text
from <= timestamp < to
```

The same boundary rule must be used by frontend normalization, backend validation, SQL query helpers, and dashboard tests.

Custom dates are inclusive in the UI. A user selecting 10/08/2026 through 12/08/2026 is normalized to the start of 10 August through the **start of 13 August**, preserving the exclusive API upper bound.

### 9.2 Preset semantics

Preset boundaries are calculated in the configured application IANA timezone before they are represented as ISO instants. The user's browser timezone is not authoritative.

Unless a previously accepted project contract says otherwise:

- **Today:** start of the current local day → start of the next local day.
- **Yesterday:** start of the previous local day → start of the current local day.
- **Last week:** previous completed Sunday-through-Saturday calendar week; previous Sunday start → current Sunday start.
- **Last month:** previous completed calendar month; previous-month start → current-month start.
- **Last 2/3/6 months:** rolling calendar-month window from the start of the local day N calendar months before today → start of tomorrow.
- **Last year:** rolling one-calendar-year window from the start of the corresponding local day one year before today → start of tomorrow.
- **Custom:** start of first selected local date → start of the day after the last selected local date.

A preset has one meaning across all pages. Later phases must reuse it rather than redefining `last week` or `last month` locally.

### 9.3 DST and timezone correctness

Do not assume a local day is always 24 hours. Calendar boundaries must be built in the named IANA timezone and converted as instants afterwards. Phase 12 tests at least one daylight-saving transition and a case where the browser timezone differs from the application timezone.

### 9.4 Backend validation contract

Future dashboard endpoints should reuse one validation/helper contract for the normalized time range. It validates:

- timezone-aware `from`;
- timezone-aware `to`;
- `from < to`;
- a valid IANA timezone;
- safe conversion to UTC/database comparison without changing the represented interval.

This shared contract is application code and does not require a database migration.

Phase 12 implemented it as `app/schemas/time_range.py`: a `TimeRange` model and a `TimeRangeDep` FastAPI dependency. `TimeRange.applies_to(column)` returns the `>= from` / `< to` predicates, so the half-open bracket is written once rather than at each dashboard's call site - which is what stops one page using `<=` and counting a boundary record twice. Invalid ranges are rejected as ordinary `422` request-validation errors, without echoing the rejected input back.

---

## 10a. Incident dashboard — implemented contract

Phase 14 is implemented and FINAL. The binding contract is
`docs/phases/14/PHASE_14_IMPLEMENTATION.md`; this section records only the
data-authority decisions that constrain it, because they are properties of the
mirrored schema rather than of one dashboard.

**Incident time axes.** Two, and they answer different questions. Arrival is
filtered on `opened_at`; completion, including resolution duration, is filtered
on `resolved_at`. `sys_updated_on` is the synchronisation watermark and is never
a business event timestamp — an unrelated field edit moves it, so any duration
derived from it would change without the incident changing.

**No incident state history.** CloudVision stores no observed incident state
transitions. The state of the backlog at a past instant therefore cannot be
reconstructed, and no dashboard may present current-state facts under a
historical date filter. "How many are open" is a current snapshot, served by
endpoints that accept no time parameters, so the distinction is structural
rather than a matter of caption wording.

**Incident state labels.** The Phase 02 discovery record verified six choices
for `incident.state` from instance choice metadata: 1 New, 2 In Progress, 3 On
Hold, 6 Resolved, 7 Closed, 8 Canceled. Those are the authority. A value outside
the set is displayed as its raw number, never dropped and never renamed. Whether
an incident is open is read from `active`, which the sync contract documents as
"whether the record is open", so a new state on the instance cannot silently
change what the dashboard counts as open.

**Incident priority has no label authority.** Discovery captured no choice
metadata for `priority`, `urgency` or `impact`, so CloudVision holds no accepted
evidence of what the numbers mean.

`priority` remains the raw integer mirrored from ServiceNow, and the dashboard
groups by that value. Non-NULL values are sorted numerically ascending **solely
to make the output deterministic and readable** — the sort order assigns no
severity and infers none. NULL is a separate bucket sorted last, and a
previously unseen integer remains visible rather than being dropped or mapped.

Because no accepted priority-choice metadata exists, CloudVision does not
translate the numbers into Critical/High/Medium/Low or any equivalent severity
taxonomy, and does not claim that one value is more or less severe than another.
The names commonly attached to these numbers on ServiceNow instances are a
platform convention, not a source fact this repository has verified. Priority is
displayed as the stored number, and the original ServiceNow value is never
modified.

**Incident reference fields have no local catalogue.** `business_service`,
`company` and `caller_id` are raw ServiceNow sysids, and `business_service` is
not populated. No dashboard may present any of them as a service, customer or
person name. They are deferred until a catalogue exists.

---

## 10. Change Activity Dashboard

> **Superseded in part by ChangeForge (§10b), which is implemented.** The
> derived field names below are the pre-amendment ones; their
> canonical replacements, the Canceled/NULL eligibility rules and the
> `db_duration` planned-duration authority are in §10b. This section describes
> the contract as built through Phase 13.

Required analytics include:

- Average `unused_percent_actual_db` by team.
- Average `exceeded_percent_actual_db` by team.
- Average `duration_delay_db` by team.
- Count by `change_type_db`.
- Additional useful analytics chosen during implementation.

Recommended additional analytics:

- Planned vs actual duration distribution.
- Percentage of activities completed on time.
- Activities by team over time.
- Activity type trend over time.
- Top services by number of changes.
- Longest delayed activities.
- Reopened activity rate, if state history supports it.

All statistics must honor the shared time filter.

### 10.1 Which timestamp the filter applies to

"Honours the shared time filter" is not by itself a specification. Which
timestamp decides membership changes the answer, so it is stated per metric
rather than left to whichever column an implementation reaches for first.

Dashboard metrics divide into two groups with two different axes:

- **Execution-quality metrics** - average unused percentage, exceeded
  percentage, delay, on-time rate, planned versus actual duration - are
  filtered on `date_end_actual_db`. These values describe a finished execution
  and do not exist until a change closes; Phase 06 leaves them NULL. Filtering
  them by planned start would place a change that ran in January and closed in
  March into January, reporting a delay that was not knowable there.
- **Volume and mix metrics** - count by type, activity volume, type trend - are
  filtered on the planned `start_date`. These are questions about what was
  scheduled, and most of the corpus has no observed transition history at all,
  so putting them on the execution axis would silently discard it.

A page presenting both must say which axis each panel uses.

Membership is by **point**, not overlap: an activity spanning the selected
range but whose axis timestamp falls before it does not appear. Overlap
semantics belong to the Phase 18 weekly calendar, which has a real reason for
them. Records whose axis field is NULL are excluded from that metric **and
counted**, so a chart never quietly represents a fraction of the data while
looking complete.

### 10.2 Missing values are not zero

A NULL derived metric is excluded from an average and never coerced to zero. An
empty group reports no average rather than a zero. Every average exposes both
the number of qualifying records and the number contributing a non-NULL value,
because an average resting on two of forty records should be readable as such.

Those two counts are the *only* coverage figures a range-scoped response
carries, and they are scoped to the selected range. A record whose axis
timestamp is NULL has no position on that axis, so no window includes or
excludes it; reporting a corpus-wide count of such records beside range-scoped
metrics claimed they had been left out of the chosen period, which was not
true and did not change when the period changed.

A request that fails is not a period with no data. Loading, loaded-and-empty,
and failed-with-retry are distinct states everywhere on the page, including the
headline cards, because "we could not ask" and "we asked, and the answer was
nothing" are opposite facts that would otherwise render identically.

`unused_percent_actual_db` is the share of the planned window that was **not**
used. It is never presented as utilisation, in any field name, label or
tooltip: 20 % unused describes a change that used 80 % of its window, and the
inverted wording is a correct number attached to the opposite claim.

`calendar_duration` is never the planned-duration authority. Through Phase 13
planned duration is `end_date - start_date`, per Section 6.2. **ChangeForge
(§10b) supersedes that**: the authority
becomes `db_duration`, decoded from the verified `u_duration` source field.
`calendar_duration` is not that field and is not renamed into it.

### 10.3 Grouping identity

> **Amended by ChangeForge for Change.** `change_request.assignment_group` now
> stores the ServiceNow reference's **display value** - "Software",
> "Openspace" - so Change analytics group on that column and show it as it is
> stored. There is nothing to resolve, and **no lookup through
> `teams.servicenow_group_sys_id` happens for Change**: against display values
> that map matches nothing, every team would resolve to "unmapped", and the
> page would render "צוות לא ממופה" for work whose team is sitting unread in
> the column. Only a NULL or whitespace-only value falls back to that label.
>
> The rest of this section describes the resolver that **Incident, Problem and
> Request Item** still use, because those mirrors still store reference
> identities. It is current for them and retired for Change.

Team grouping for the identity-storing mirrors uses the stable ServiceNow
reference identity - never display-name text, which is edited locally and is
not identity. Display names are resolved after aggregation through
`teams.servicenow_group_sys_id`. That column carries no unique constraint, so
resolution must be de-duplicated: joining before aggregating would multiply
rows and inflate every count and average whenever two team rows map to one
group.

> **Amended in Phase 17.1: a second, authoritative source of names.** `teams` is
> CloudVision's own mapping table and Phase 21 owns filling it; it is empty, so
> this resolver alone reported *every* group on Problems, Tickets and Requests as
> `unmapped` - ten distinct owning teams on the Tickets page rendering as the
> same sentence with different identities appended.
>
> CloudVision now mirrors ServiceNow's `sys_user_group` read-only, for one fact:
> the group's name. Resolution order is
>
> 1. an unambiguous local `teams` mapping, which is somebody having decided what
>    this group should be called here and outranks the source's own label;
> 2. otherwise the authoritative `sys_user_group.name`;
> 3. otherwise `unmapped`, with the identity that distinguishes it.
>
> A **local conflict is deliberately not rescued by the mirror.** Two active
> teams claiming one group under differing names stays `ambiguous` and unnamed:
> it is a local data problem whose only symptom is that it is visible, and
> quietly substituting ServiceNow's name would remove the symptom and leave the
> conflict.
>
> This is display identity, not organisation management. The mirror carries
> `sys_id`, `name` and `sys_updated_on` and nothing else - no membership, no
> manager, no hierarchy - and Phase 21 remains the authority for all of those.
> Change is unaffected: it stores display text and still resolves nothing.
>
> Reference data has no historical window. The baseline import for this dataset
> reads the whole table rather than the previous year, because a group nobody has
> edited since 2018 is still the current answer to what a record's
> `assignment_group` means - on the live instance three of the twelve referenced
> groups predate a one-year window.

Every bucket carries how its identity resolved, in four states rather than one
boolean.

**`mapped` is a statement about the label, not about the row.** It means the
assignment group resolves to exactly one unambiguous display name. It does
**not** claim that a single authoritative `teams` row was identified, because
in general none was: `teams.servicenow_group_sys_id` has no unique constraint,
and no canonical-row rule exists in the model. Reading `mapped` as "one Team
row owns this group" would be reading in a guarantee the database does not
make.

| State | Meaning | Display |
|---|---|---|
| `mapped` | the group resolves to one unambiguous display name — whether from a single active team, or from several active teams that all carry the same name | that name |
| `unmapped` | no active local team claims the group | צוות לא ממופה |
| `ambiguous` | two or more active teams claim the group under **differing** names | מיפוי צוות לא חד-משמעי |
| `none` | the record has no assignment group at all; ServiceNow never assigned it | ללא צוות |

Restated as the five cases the resolver actually distinguishes:

| Claimants | Names | Result |
|---|---|---|
| one active row | one name | `mapped`, that name |
| several active rows | all identical | `mapped`, the shared name |
| several active rows | differing | `ambiguous`, **no name** |
| none | — | `unmapped` |
| — (`assignment_group IS NULL`) | — | `none` |

Identical duplicate rows collapse because the collapse is objective, not
because one row was chosen: every candidate yields the same string, so there is
no attribution decision to get wrong and nothing a reader could be misled
about. Row-level duplication remains a local data-hygiene issue, and this is
not a claim that it has been resolved — only that it does not affect what is
displayed.

Conflicting names do **not** collapse. **No lowest-`teams.id` or other
canonical-row selection occurs anywhere.** Such a tie-break would be perfectly
deterministic and entirely unfounded: nothing establishes the older row as the
true owner, and a confident wrong team name attached to another team's work is
worse than an admitted ambiguity, because the reader cannot see that it is
wrong. Duplicate mappings are resolved after aggregation in every case, so they
can never affect a count or an average — at worst they affect a label.

The four states are kept distinct because they call for different actions:
`unmapped` means a team row should be added, `ambiguous` means someone must
decide which existing team is right, and `none` means nothing is wrong locally
at all. Collapsing them into "not mapped" would hide the one that is a genuine
local data conflict.

No bucket is ever dropped, and none is given an invented name.

### 10.3a Which activities the scheduled axis counts

Volume and mix metrics count activities *planned to start* in the range,
cancelled ones included. A change that was booked and then called off was still
planned, and dropping it would quietly rewrite the plan after the fact - making
capacity look smaller than it was.

Because a bar chart gives no hint of that, the affected panels state it:
"הנתונים כוללים פעילויות מתוכננות שבוטלו." A cancelled change still contributes
nothing to execution-quality metrics: ChangeForge gives `u_state = 4` no
derivation rule and leaves its derived columns NULL.

> **Amended by ChangeForge.** The redesigned Change dashboard's three charts
> and both Top-10 tables are **completed-only** - `u_state = 3` in their own
> SQL - and range on `db_actual_end_date`. The lifecycle strip is deliberately
> exempt: counting the other statuses is its whole purpose.

### 10.4 Classification authority

Dashboard change-type counts read `change_request.db_change_type`. Only an
accepted classification sets that column - a below-threshold attempt
is recorded but never promoted - so it already is the accepted-classification
authority and needs no confidence filtering. A NULL value is an explicit
unclassified bucket, never merged into another type.

Rendering a dashboard performs no classification work: no model call, no
queueing, no lazy backfill. Displaying a page must not mutate derived state.

### 10.5 Trend bucketing

Where a dashboard buckets time, buckets are computed in the configured
application timezone and are half-open like every other range. Bucketing in UTC
would put several hours of each local evening into the wrong day, and the bars
would disagree with the preset that produced them.

Week buckets start on **Sunday**, matching Section 9.2. PostgreSQL's
`date_trunc('week', ...)` starts on Monday, so week alignment is computed
explicitly rather than taken from that function - otherwise a trend silently
disagrees by one day with the `Last week` filter that generated it.

Zero-count buckets are emitted explicitly, so a quiet period is a visible zero
rather than a gap a chart interpolates through.

---

---

## 10b. ChangeForge — accepted Change amendment

**Status: ACCEPTED and IMPLEMENTED. The controlled cutover has not been
run against any environment.**

The binding contract is
[`docs/phases/fixservicenow/fixservicenow.implementation.md`](phases/fixservicenow/fixservicenow.implementation.md).
This section records the architecture it establishes; it is not a copy of that
document. Where §10 above describes the pre-amendment Change contract, the rules
here supersede it once implementation lands.

### Change source contract

Thirteen retained ServiceNow `change_request` fields:

```text
sys_id · number · sys_created_on · sys_updated_on · state
short_description · description · type
start_date · end_date
assignment_group · business_service · u_duration
```

Six fields are removed from the CloudVision `change_request` model — **and from
Change only**; `incident`, `problem` and `sc_req_item` keep their same-named
columns:

```text
active · close_notes · assigned_to · implementation_plan · company · calendar_duration
```

**`u_duration` is the verified planned-duration authority.** Phase 02 discovery
resolved `planned_duration -> u_duration`, `status: verified`, `internal_type:
glide_duration`, defined directly on `change_request`.

**`calendar_duration` is a distinct ServiceNow field and is not that authority.**
It is inherited from the parent `task` table, discovery keeps it separately as
`source_duration`, and CloudVision stops mirroring it. It is not renamed into
`u_duration`; the two were never one field.

### Derived Change fields

Every `db_` prefixed column is CloudVision-owned:

```text
db_duration · db_actual_start_date · db_actual_end_date · db_actual_duration
db_actual_unused_percents · db_actual_percents_exceeded · db_delay_duration
db_change_type
```

Seven derived columns are renamed (source columns are not):

| Old | New |
|---|---|
| `date_start_actual_db` | `db_actual_start_date` |
| `date_end_actual_db` | `db_actual_end_date` |
| `duration_actual_db` | `db_actual_duration` |
| `unused_percent_actual_db` | `db_actual_unused_percents` |
| `exceeded_percent_actual_db` | `db_actual_percents_exceeded` |
| `duration_delay_db` | `db_delay_duration` |
| `change_type_db` | `db_change_type` |

`active` and `assigned_to` move off the shared mirror base into a mixin used by
Incident, Problem and Request Item, so dropping them from Change cannot strip
the other three.

### Duration authority

```text
u_duration  ->  decode relative to 1970-01-01 00:00:00  ->  db_duration (INTERVAL)
```

The base is a fixed epoch marker, never timezone-shifted. **Planned-duration
analytics use `db_duration`**; `end_date - start_date` is not the Change
planned-duration authority. `end_date` remains authoritative for delay only.

### Historical population

At cutover, `baseline_cutoff_at = cutover_at - 1 year`, and the initial Change
population is selected by **`sys_created_on`**, never `sys_updated_on`. Existing
local Changes outside that window are removed **locally** — a CloudVision
population cleanup, never a ServiceNow delete — with dependent Change artifacts
handled by the real foreign-key graph. Canonical WhatsApp messages are never
deleted because a correlated Change left the population.

All retained baseline `db_*` fields start `NULL`. CloudVision does not
reconstruct lifecycle events it never observed. **The cutoff is fixed and does
not slide.**

### Incremental synchronization

ServiceNow synchronization becomes **globally every 10 minutes** for
`change_request`, `problem`, `incident` and `sc_req_item`. There is one
scheduler, one `run_cycle()` and one interval setting, so this is a global
change by construction rather than a Change-only cadence. Per-table watermarks,
fixed run upper bounds, the source-publication barrier and `SYNC_ORDER` are
preserved unchanged; only ingestion frequency moves.

### Change lifecycle

Raw integer states: `Implement = -1`, `Closed = 3`, `Canceled = 4`. Derived
effects come from comparing the persisted OLD row to the incoming NEW row —
`sys_updated_on` says which row to inspect, never what changed.

- **Implement** sets `db_actual_start_date` from `sys_updated_on` and clears the
  previous cycle's outcomes.
- **Closed** sets `db_actual_end_date` from `sys_updated_on`, falling back to
  `start_date` for a missing actual start, then computes the metrics once.
- **Leaving Closed** clears the completion outcomes but not the actual start.
- **A `start_date` change always overwrites `db_actual_start_date`**, with final
  precedence over the Implement timestamp in the same update.
- An end before the start yields `NULL` actual duration, never a negative.
- Delay is zero when completion is on time, positive when late, `NULL` when
  either input is missing.
- Recalculation is dependency-driven, not "recompute everything every sync".

`change_state_history` is **no longer the authority** for these actual-timing
calculations. It may remain for audit.

### AI classification

`db_change_type` holds exactly one of:

```text
תחזוקה · שדרוג · גיבוי ושחזור · מיגרציה · גריטה · חידוש תעודות · טיפול בתקלה
```

**One classifier**, not an agent chain. Input is strictly `short_description +
description` — never `assignment_group` or `business_service`, which would tie a
team or service to an activity type. New/live rows default to `תחזוקה`;
historical baseline rows are `NULL` and are not eligible until a live text event
activates them.

Inference runs **after** the source commit and never blocks or fails
synchronization. Acceptance happens in one short transaction that re-verifies
eligibility, source-text hash, classifier fingerprint and metadata generation
under row locking, so a stale result cannot overwrite newer text.

### Change analytics

Every Change endpoint excludes cancelled activities - `u_state = 4`, the
custom lifecycle field, never the built-in `state` - in its own SQL. A row
contributes to a metric only when the field **that metric needs** is valid and
non-NULL: an unrelated missing `db_*` must not remove a row from a volume or
trend count. Planned duration requires a positive `db_duration`.

The completed-only Change endpoints go further and require `u_state = 3`
positively, rather than inferring completion from a non-null
`db_actual_end_date` or a past `end_date`. Those correlate with completion and
are not it - a Change can carry an actual end and then move back out of
Closed, and the derived value survives that by design.

The team dimension is `assignment_group` as stored, which for Change is the
display name. See §10.3.

Percentages keep their wide internal numeric magnitude — an exceeded percentage
is uncapped — and are rounded to exactly two decimals once, in canonical
backend/API serialization, so the API and the UI cannot disagree.

### Assistant capability

Customer/company support is per dataset:

```text
change_request  unsupported   company dropped by this amendment
problem         unsupported   company was never mirrored
incident        supported
sc_req_item     supported
```

Customer identity is never synthesized or borrowed from another table or field.
An unsupported request routes to the existing truthful clarification behaviour
rather than silently dropping the constraint.

### Search and RAG

Removing `implementation_plan` and `close_notes` changes Change document
semantics, so affected Change documents are rebuilt and re-embedded through the
existing generation architecture, into a non-active generation, with atomic
activation. Removed Changes and removed fields must not survive into the
activated generation.

### Controlled cutover

The cutover is destructive, so it is a maintenance operation with a persisted
state: `NOT_STARTED -> IN_PROGRESS -> COMPLETED`. **No normal ServiceNow
synchronization and no Change classification mutation may occur while
`IN_PROGRESS`.**

It pauses the scheduler, fences manual sync entry, acquires the **existing**
global ServiceNow advisory lock (stopping rather than breaking a running cycle
if it cannot), drains and fences legacy classifier work, and freezes
`cutover_at` / `baseline_cutoff_at` before touching data.

Progress is persisted in restart-safe stages: an interrupted cutover stays
`IN_PROGRESS`, nothing resumes automatically, and a resume never repeats the
one-time `db_*` reset nor moves the fixed cutoff. Transactions are bounded per
stage — the coordination lock is held at session scope, but no single
transaction spans migration, synchronization, inference and embedding. Normal
writers resume only after `COMPLETED`.

The stages, in order, and all of them required for `COMPLETED`:

```text
1  enter maintenance            lock, fence, freeze the window
2  synchronize the population   the fixed one-year window, by sys_created_on
3  remove out-of-baseline rows  local cleanup, batched, by the real FK graph
4  reset baseline db_* to NULL  once, ever
5  retire legacy classifications
6  rebuild and activate the Change search generation
7  verify invariants, then COMPLETED
```

Steps 2 and 6 are the ones most easily mistaken for someone else's job, because
each has a CLI of its own. They are not: without step 2 the cutover declares a
baseline authoritative without having fetched it, and without step 6 it
declares itself finished while retrieval still answers from a generation
containing the Changes it has just deleted and the fields it has just dropped.
A cutover that cannot complete either one stays `IN_PROGRESS`.

## 11. Ticket / Incident Dashboard

Primary source: the mirrored `incident` table. Deterministic analytics computed
in PostgreSQL; no AI, classification, retrieval or WhatsApp correlation
participates in any dashboard number.

Required goals, each with a stated axis:

- Incidents opened in the selected range, on `opened_at`.
- Incidents resolved in the selected range, on the currently mirrored
  `resolved_at`.
- Average resolution duration over that resolved population.
- Opened incidents grouped by team, and by the raw `priority` integer.
- Opened versus resolved over time, as two series on their own axes.
- A clearly separated current-state section: what is open now, and the oldest
  of those — served by endpoints that take no time parameters at all.

The binding contract is §10a and `docs/phases/14/PHASE_14_IMPLEMENTATION.md`.

### Superseded earlier concept — historical, non-binding

An earlier draft required average first meaningful response time by team,
longest-response teams, detection of tickets incorrectly opened as urgent,
customer-level incorrect-urgent rates, and an explainable priority-misuse
classification kept separate from the original ServiceNow priority.

**None of that is required Phase 14 work.** It is kept because the questions are
worth returning to once the data supports them, and it was superseded for
reasons that are properties of the mirror rather than preferences:

- No first-response timestamp is stored, and the journal columns hold only the
  latest entry.
- Priority-misuse detection is a classification judgement; Phase 14 is
  deterministic.
- Customer-level analytics need a displayable customer identity, and `company`
  is a raw sysid with no local catalogue.

One rule from that draft survives and is reaffirmed: **the original ServiceNow
priority is never overwritten.** CloudVision does not write to ServiceNow at
all, and the stored `priority` is displayed as the number it is.

---

## 12. Request Dashboard

Primary source: request items (`sc_req_item`).

Original goals:

- Detect requests opened as urgent that should have been normal/non-urgent.
- Identify customers that do this most often.
- Add useful trend and distribution graphs.

Any AI-derived classification must be stored separately from original ServiceNow values.

### 12a. Request data authority — implemented contract

Phase 15 is FINAL: its plan, its implementation and its closure were each
independently reviewed and accepted. The binding contract is
`docs/phases/15/PHASE_15_PROMPT.implementation.md`; this section records only
the data-authority decisions that constrain it, because they are properties of
the mirrored schema rather than of one dashboard.

**One business time axis.** `opened_at` is the only business event timestamp on
`sc_req_item`. `sys_updated_on` is the synchronisation watermark and is never a
business event timestamp. `sys_created_on` is the mirrored **ServiceNow
source-record creation timestamp** — not the local database row-creation time —
and it is retained as source provenance and context; Phase 15 does not use it as
the Request-opening business-event axis, because when ServiceNow created the
record is a different claim from when the request was opened. `opened_at` is
authoritative for that question.

**No completion timestamp.** Unlike `incident`, the request mirror carries no
`resolved_at`, `closed_at` or `completed_at`. Fulfilment duration and closure
throughput are not computable, and must not be derived from `sys_updated_on` or
from `active = false`, which says a row is closed *now* rather than when it
closed.

**No request state history.** CloudVision stores no observed request state
transitions, so no completion event and no past backlog state are knowable.

**Request state labels are not established.** Discovery captured request state
choices from sample records (`source: "sample"`), not from the instance's choice
dictionary, and the captured set contains no terminal state. The raw nullable
integer is the grouping identity; the display label is a deterministic neutral
function of it — `מצב <n>`, or `ללא מצב` when NULL — and the sampled values
`Pending` / `Open` / `Work in Progress` are never promoted to labels, in English
or in translation. Urgency and priority follow the same rule as
`דחיפות <n>` / `ללא דחיפות` and `עדיפות <n>` / `ללא עדיפות`. A source-authorised
label map may be added later without changing any identity. Unknown values
survive as numbers.

**Priority and urgency carry no severity semantics**, and the original
ServiceNow values are never modified.

**Reference fields have no local catalogue.** `cat_item`, `company`,
`requested_for`, `opened_by` and `assigned_to` are raw sys_ids. `teams` maps
assignment groups only, so team grouping reuses the accepted four-state
resolver and the other dimensions are deferred rather than displayed as
identifiers.

**The urgent-misuse goal is deferred**, for the reasons recorded in §11 and in
the Phase 15 contract: it is a classification judgement, there is no outcome
signal, `impact` is not mirrored, and the dashboard is deterministic and
AI-independent.

---

## 13. Problem Dashboard

Required goals:

- Number of server outages/problems this week/month/selected range.
- Combine structured ServiceNow problem data with relevant WhatsApp context without double-counting.
- Extract useful text-derived categories and graph them.
- Add additional operationally useful statistics.

All charts must remain explainable back to source records.

---

## 14. Big Project Page

The "Big Project" is a long-running organizational migration/change initiative.
Phase 17 owns this page.

The page is an evidence-backed project history. It is not an AI-generated
parallel source of truth and it is not a second Change dashboard.

It contains two distinct sections:

1. WhatsApp progress timeline.
2. ServiceNow Change activities.

### 14.1 Project membership

"Belongs to the Big Project" must be explainable.

**Canonical phrase: `הפרויקט הגדול`.**

**Approved aliases: none.**

This is a product decision, not a deployment setting and not something the
application infers. Source text belongs to the Big Project population when it
contains those two words together as the phrase. The application must never
adopt a phrase because it happens to recur in DEVELOPMENT, and must never treat
a near neighbour - `Big Project`, `פרויקט גדול`, `מיגרציה`, `Atlas`, `שדרוג` -
as equivalent.

Adding an approved alias requires an explicit product decision. Until one is
made, the canonical phrase is the entire term set.

The canonical phrase ships with the application, so a deployment that has
configured nothing still resolves the correct population. `BIG_PROJECT_TERMS`
remains available as a deployment override; it *replaces* the canonical phrase
rather than adding to it, and an override that declares no terms falls back to
the canonical phrase rather than emptying the population. The page therefore
has no "membership term unknown" state.

Matching is literal: substring containment of the phrase after Unicode
normalization. Runs of whitespace are collapsed on both sides, so accidental
repeated whitespace between the two words is not an artificial miss. No fuzzy
matching, no embeddings, no RAG similarity, no model deciding membership.

The whitespace collapsed on both sides is an explicit, identical set in the
WhatsApp (Python) and ServiceNow (SQL) matching paths - ordinary space, tab,
newline, carriage return, NO-BREAK SPACE and NARROW NO-BREAK SPACE - built from
one shared definition rather than PostgreSQL's locale-dependent `[:space:]`
class, so the same phrase separated by a NO-BREAK SPACE is recognized
identically by both sources.

For ServiceNow, a Change qualifies when the phrase appears in the accepted
searchable source fields for `change_request`.

- Reuse the accepted searchable-document/source-field contract where practical.
- Matching is deterministic and parameterized.
- `change_request.sys_id` is the canonical identity.
- Multiple matching fields or aliases still produce one Change.
- A cancelled Change remains historical project activity unless a future
  explicit rule excludes it.
- Derived summaries/classifications never overwrite source membership facts.

For WhatsApp, the same canonical phrase is applied to the accepted Phase 09
current projection and its deterministic conversation context. A canonical
message carrying the phrase may make its accepted conversation group relevant;
the remaining messages in that group are context supporting the update, not
separate events.

### 14.2 WhatsApp messages about the project

**Amended in Phase 17.1.** Phase 17 built this section as a timeline of
synthesised progress events: Phase 09 conversation groups promoted to cards, each
with a generated excerpt as its headline and the whole group attached as
expandable evidence. The section now shows **the messages themselves**.

The group model answered the wrong question. A Phase 09 group is a burst of
messages separated by silence, so a group qualifying on one sentence dragged in
every unrelated message beside it as "evidence", and the card's headline was an
excerpt of a conversation that was mostly about something else. On real
DEVELOPMENT data the page's headline was a NOC daily roll-call.

Use canonical WhatsApp messages from the selected successful current-version
projection.

- **One canonical message is one item.** A message carried by several exports,
  occupying several positions, or belonging to more than one group of the
  selected import, appears exactly once. The deduplication is in SQL, before the
  page is sliced.
- **Every message naming the project is shown, once, in its own words.** Nothing
  is summarised, excerpted, truncated server-side or model-generated.
- **Context messages are not dragged in.** A message that does not itself name
  the project is not shown here. Phase 09 grouping and correlation still read
  the whole conversation; the *visible* population is the direct matches.
- **Routine is a label, not a filter.** Documented operational boilerplate -
  activity started, activity ended, bridge opened, bridge closed, a daily
  roll-call or schedule - is shown like any other message and marked as routine.
  It decides how much weight a reader gives the message, never whether the
  message exists. Phase 17 used the same verdict for both, so a day whose only
  project message was routine vanished from the project's own history.
- The project phrase itself, and a speaker/NOC label, are not content: they must
  not defeat the routine classification merely by being present, and conversely
  real progress content beside a boilerplate label or template must still read as
  meaningful.
- When accepted correlation identifies exactly one positively-linked Change and
  that Change itself qualifies for the project, expose that relation and a
  sanitized ServiceNow link. Correlation cardinality is decided over *every*
  positive reference before project membership is consulted, so a message linked
  to two Changes is ambiguous regardless of how many of them qualify, and
  membership may never resolve that ambiguity down to one attachment. An
  ambiguous message reports how many references it holds rather than rendering
  identically to one holding none.
- Server-side paging applies the same way it applies to the ServiceNow activity
  list: the qualifying, ordered population and its total are determined first,
  and a bounded page is sliced from it - `total` always reflects the whole
  population, and no message appears on two pages. `total` counts distinct
  canonical **messages**; under Phase 17 it counted promoted conversation groups.
- **Heavy work is bounded by the page.** Matching runs in PostgreSQL through the
  shared containment predicate, so no message body is transferred in order to be
  matched and discarded. Bodies, senders, correlations and Change detail are
  fetched only for the identities on the requested page, each in one query.

#### Canonical no-double-count rule

When a message is correlated to a ServiceNow Change, the Change is the underlying
operational event and the message is evidence for it, not a second copy.

No KPI, count or population may multiply because one Change has several messages
or one message has several import occurrences.

### 14.3 Progress summaries

Eligibility and correlation are deterministic. A language model must never
decide whether an event exists.

A concise progress summary may be generated only through the existing approved
deployment-profile `LLMGateway` when the active endpoint is permitted to
receive the underlying source data.

Real company operational text must not be sent to an external development
gateway merely to produce a summary.

If model summarization is unavailable or not permitted, the UI must still show
the event with a deterministic source-backed digest/excerpt and label that
fallback truthfully.

No Phase-17-specific model vendor, URL, or alias may be hard-coded.

### 14.4 ServiceNow activities

List all qualifying `change_request` records.

At minimum the page supports:

- timeline/list ordering;
- bounded server-side pagination;
- free-text filtering inside the already-qualified project population;
- team filtering;
- service filtering when the accepted `cmdb_ci_service` catalogue can name the
  reference;
- direct source-record links;
- team/service labels through the already accepted resolution seams.

The activity list should expose enough source context to explain why an item is
present without revealing secrets or turning configuration into a new source
fact.

The frontend must not fetch the whole Change mirror and qualify/filter it
locally.

### 14.5 Time semantics

This page is not automatically governed by the statistics-dashboard time
toolbar simply because a date exists.

If the existing routed Big Project destination is opted into Phase 12's shared
time filter, reuse its exact `{from,to,timezone}` contract. Otherwise Phase 17
must not silently make dashboard time state global to this feature.

When a range is used, the natural axis must be explicit:

- WhatsApp progress uses source discussion/message time.
- ServiceNow project activity uses the selected accepted Change business axis
  defined by the implementation contract; it must not substitute
  `sys_updated_on` merely because that field is available.

The UI must disclose the applied range/axis when ambiguity would otherwise be
possible.

Every rendered instant - a WhatsApp discussion timestamp, a Change's planned
start/end, an evidence message's timestamp - is formatted in the
**application** timezone (the same authority `changes/formatting.ts` already
uses for the Change dashboard), explicitly passed to the formatter, never the
browser's local zone. The same instant must read as the same business
date/time to a reader in `Asia/Jerusalem` and a reader in
`America/Los_Angeles`.

### 14.6 Source labels and links

Team identity reuses the accepted shared assignment-group resolver. Unresolved
groups remain distinct, for example with the stable short-identity fallback;
Phase 17 does not create Phase 21 organization rows.

Service names come from the accepted `cmdb_ci_service` catalogue and nowhere
else. An unresolved service remains unresolved rather than acquiring an
invented label.

ServiceNow links use the sanitized configured public host and canonical
`sys_id`. No credential, Basic Auth material, or private integration setting is
sent to the browser.

ServiceNow is GET-only.

### 14.7 Presentation contract

The existing Big Project navigation destination is replaced with the real Phase
17 page; no duplicate route is created.

The page is Hebrew RTL and uses CloudVision's existing shell/design language.

Required surfaces:

- a clear project heading/subtitle;
- `ציר זמן התקדמות` timeline;
- `פעילויות ServiceNow` list/table;
- source/provenance badges;
- evidence/detail affordances;
- distinct loading, loaded-empty, failure, and unavailable-summary states;
- keyboard-usable controls;
- responsive desktop-first behavior with no horizontal page overflow.

No fake row, count, timeline event, service, team or summary may be introduced
to make the page look populated.

### 14.8 Phase 17 implementation boundary

Phase 17 may reuse:

- Phase 08 canonical WhatsApp identity;
- Phase 09 current projection, grouping and correlation evidence;
- Phase 10 searchable-field/document boundaries;
- Phase 12 shared shell/runtime timezone/time contract when the route uses it;
- ChangeForge's current Change source contract;
- accepted shared team/service resolution and ServiceNow-link helpers.

Phase 17 must not:

- change Phase 09 correlation into fuzzy/semantic matching;
- create a second Change/WhatsApp source of truth;
- write to ServiceNow;
- create organization data owned by Phase 21;
- implement the Phase 18 weekly calendar;
- implement Grafana/DCI work;
- add cross-dashboard analytics owned by Phase 22.

A schema migration is not assumed. Any proposed index/schema change must be
justified by real repository evidence and benchmarked where it is a performance
choice.

### 14.9 Acceptance criteria

- Configured Big Project terms/aliases are explicit and validated.
- Qualifying Changes are unique by `sys_id`.
- WhatsApp timeline reads canonical messages from the accepted current
  projection.
- Correlated WhatsApp evidence does not double-count a Change.
- Repeated import occurrences cannot multiply a timeline event.
- Uncorrelated relevant groups remain visible with source provenance.
- ServiceNow activity list is complete, bounded and deterministic.
- Team/service labels are truthful.
- Source links are safe and explainable.
- Summary generation obeys the deployment AI/data boundary and has a truthful
  no-model fallback.
- All relevant API/UI states are tested.
- DEVELOPMENT verification is read-only.


---

## 15. Activity Coordination Page

This page is a weekly timeline/calendar inspired by the supplied reference image.

### 15.1 Main layout

- Hebrew RTL layout.
- Dark blue top header.
- Centered product/company logo area.
- Centered date picker.
- Previous/next week arrows.
- "Today" button.
- Seven day headers from Sunday through Saturday.
- Dark blue day-header cells.
- White centered text.
- Main weekly calendar occupying most of the page width.
- Soft neutral page background.
- Rounded activity bars/cards.
- Clean spacing and thin borders.

### 15.2 Activity source

Use the validated ServiceNow activity/change table.

Each activity must be positioned using its planned:

- start date/time
- end date/time

Do not place an activity only under its start day.

### 15.3 Weekly overlap logic

An activity appears when:

```text
activity.start <= visible_week_end
AND
activity.end >= visible_week_start
```

Display bounds:

```text
display_start = max(activity.start, visible_week_start)
display_end = min(activity.end, visible_week_end)
```

### 15.4 Time-accurate horizontal placement

Within each day, horizontal position should reflect the time of day.

For example:

- 12:00 is approximately the middle of a day column.
- 18:00 is approximately three quarters of the day column.

The rendered bar should therefore visually represent the full actual planned time span, not only whole-day blocks.

### 15.5 Card content

Each colored activity bar must include at minimum:

- team name
- activity name/title

Useful optional details:

- change number
- planned start/end
- state
- tooltip with description

### 15.6 Dynamic collision handling

There may be 2, 10, or more activities on the same day/time.

Cards must never overlap visually.

Use a deterministic interval-lane allocation algorithm:

1. Sort visible activities by display start.
2. Assign each activity to the first lane whose prior activity ends before this one starts.
3. Create additional lanes as required.
4. Grow page/calendar height dynamically.

### 15.7 Cancellation filtering

The project notes that cancelled activities should eventually not appear.

Implement this as configurable state filtering instead of hard-coding a URL-only rule.

---

## 16. DCI Page

The DCI page visualizes live/current link architecture and historical status.

### 16.1 Topology

Final demo expects four data centers.

Render them as four circular nodes positioned at the corners of a square.

Every site should have connections to every other site.

There may be multiple DCI lines between the same pair.

Line status:

- green = up
- red = down

Line types:

- data
- OOB

The visualization should make multiple parallel links readable.

### 16.2 Data source

DCI state comes from Grafana-derived data.

Do not use WhatsApp as the primary DCI status source.

### 16.3 Historical graphs

Below the topology, show one graph per site representing the number of DCI line failures for the selected time period.

The page should support the shared time filter.

### 16.4 Demo dashboard model

The Grafana demo requirement also describes:

- first selector: one Data Center
- second selector: one or more Peer Data Centers
- site list includes all configured data centers
- right side: statuses for `data` DCI lines
- left side: statuses for `OOB` DCI lines

CloudVision's own DCI page should preserve the same concepts even if its visual design is custom.

---

## 17. Cloud Teams Page

Model the organization separately from operational data.

Hierarchy:

```text
CEO
  -> Managers
      -> Teams
          -> Team Leaders
```

Project assumptions:

- 5 managers.
- Each manager is responsible for approximately 7 teams.
- CEO is above all managers.

The UI should present:

- manager name
- department name
- teams under that department
- team name
- team leader name

The organization data must be editable from the website.

Edits affect only CloudVision's local organizational model, not ServiceNow.

Recommended tables:

```text
people
org_units
org_relationships
teams
team_memberships
```

Avoid creating a separate person row for the same human in multiple roles.

---

## 18. API Design

Suggested API groups:

```text
/api/health
/api/sync/*
/api/changes/*
/api/incidents/*
/api/requests/*
/api/problems/*
/api/dci/*
/api/teams/*
/api/big-project/*
/api/ai/*
```

Use server-side filtering and pagination.

The browser must not fetch entire ServiceNow mirror tables and filter them locally.

---

## 19. Time Handling

Use timezone-aware timestamps throughout the backend.

Rules:

- Store absolute timestamps in UTC where possible.
- Preserve source raw timestamp if required for audit.
- Convert to the configured application timezone for shared dashboard/calendar UI semantics.
- Never perform duration calculations using formatted strings.
- Use datetime/interval database types.
- Explicitly test daylight-saving transitions.
- Shared dashboard ranges follow §9 and are half-open: `from <= timestamp < to`.
- The frontend browser timezone must not silently replace the configured application timezone for dashboard preset boundaries.
- Phase 11 assistant per-turn timezone is a separate question-answering contract; a dashboard filter must not silently alter it.

The UI date format may be Hebrew-friendly, e.g. `DD/MM/YYYY`, but the API should use ISO-8601.

---

## 20. Credentials and Secrets

All secrets must be environment variables.

Examples:

```text
SERVICENOW_URL
SERVICENOW_USERNAME
SERVICENOW_PASSWORD
GRAFANA_URL
GRAFANA_SERVICE_ACCOUNT_TOKEN
DATABASE_URL
DEPLOYMENT_PROFILE
AI_LLM_GATEWAY_TYPE
AI_LLM_BASE_URL
AI_LLM_API_KEY
AI_CLASSIFIER_MODEL
AI_ASSISTANT_MODEL
AI_ALLOW_EXTERNAL_DEV
AI_DATA_POLICY
AI_INTERNAL_HOST_ALLOWLIST
EMBEDDING_BACKEND
EMBEDDING_MODEL
EMBEDDING_BASE_URL
```

Never:

- commit credentials to Git
- hard-code passwords
- log secrets
- return secrets in API responses
- embed ServiceNow/Grafana/AI credentials in frontend JavaScript

Provide:

- `.env.example` with placeholders only
- `.gitignore` rules for `.env`
- startup validation for required variables

The credentials contained in the source planning document must not be copied into project files.

---

## 21. Observability and Auditability

CloudVision must keep enough metadata to explain what happened.

Recommended:

- sync run history
- import history
- record provenance
- AI classifier version
- classification confidence/evidence
- RAG document/index version
- correlation evidence between WhatsApp and ServiceNow

Application logs should be structured.

Do not log full sensitive message bodies by default.

---

## 22. Error Handling

A failed source must not corrupt another source.

Examples:

- ServiceNow sync failure: keep old watermark and retry later.
- WhatsApp parse failure: keep previous successful import.
- Grafana temporary failure: show stale/unknown state clearly instead of inventing status.
- LLM gateway or embedding backend unavailable: structured dashboards and deterministic ingestion/synchronization must continue working.

---

## 23. Testing Requirements

At minimum test:

### ServiceNow

- Initial one-year import.
- Re-running initial import does not duplicate data.
- 10-minute incremental sync (30 through Phase 15; see §10b).
- Watermark recovery after failed run.
- Existing record update.
- New record insert.
- Cancelled/closed state update.
- Read-only enforcement.

### Derived activity fields

- Implement transition.
- Closed transition.
- Reopen.
- Missing planned duration.
- Zero planned duration.
- Early finish.
- Late finish.
- Planned-end delay.
- Null values.
- Duration formatting.

### WhatsApp

- Same export imported twice.
- Overlapping exports.
- Repeated text from different timestamps.
- Multi-message discussion.
- Correlation to ServiceNow.
- Low-value standalone message suppression.

### Calendar

- One-day activity.
- Multi-day activity.
- Activity beginning before the week.
- Activity ending after the week.
- Activity spanning the entire week.
- Multiple overlapping activities.
- Ten or more activities on one day.
- Cancelled activity filtering.
- Mid-day start/end.
- Previous/next week.
- Today.
- Manual date selection.

### DCI

- Up/down lines.
- Multiple links between same sites.
- Data vs OOB.
- Four-site topology.
- Historical failure counts.
- Missing/stale Grafana data.

### AI

- Hebrew semantic question against the current Phase 10 active generation.
- Exact ServiceNow identifier lookup beats semantic similarity.
- Time-filtered question with timezone-aware normalization.
- Service-specific and team-specific question where local metadata supports the filter.
- Structured count/average/grouping is calculated from PostgreSQL, not from retrieved chunks.
- Hybrid question preserves an exact SQL fact plus semantic narrative evidence.
- Multi-turn follow-up resolves conversational subject while reacquiring current source evidence.
- Source/index update between two turns is visible in the later answer.
- No-evidence question returns no invented operational fact or fabricated source.
- Citation/provenance to internal source records; unknown model-produced evidence IDs are not accepted.
- Structured aggregate provenance is distinguishable from record/chunk citations.
- Development external AI endpoints require explicit AI_ALLOW_EXTERNAL_DEV opt-in; AI_DATA_POLICY and AI_DEVELOPMENT_DATA_IS_SYNTHETIC are declarations only and are not runtime permission conditions.
- Company deployment profile rejects public/external AI endpoints.
- LLM gateway failure does not break deterministic dashboards/synchronization/index state.
- Embedding backend provenance and incompatible-vector-space protection.
- Phase 11 consumes the Phase 10 retrieval contract rather than bypassing active-generation validation.
- No startup inference/network call from configuration loading.
- No long-lived database transaction is held across planner/answer model inference.

---

## 24. Suggested Repository Structure

```text
cloudvision/
├─ backend/
│  ├─ app/
│  │  ├─ api/
│  │  ├─ core/
│  │  ├─ db/
│  │  ├─ models/
│  │  ├─ schemas/
│  │  ├─ services/
│  │  │  ├─ servicenow/
│  │  │  ├─ whatsapp/
│  │  │  ├─ grafana/
│  │  │  ├─ sync/
│  │  │  ├─ analytics/
│  │  │  └─ ai/
│  │  ├─ jobs/
│  │  └─ main.py
│  ├─ alembic/
│  └─ tests/
├─ frontend/
│  ├─ src/
│  │  ├─ api/
│  │  ├─ components/
│  │  ├─ features/
│  │  ├─ pages/
│  │  ├─ hooks/
│  │  ├─ types/
│  │  └─ styles/
│  └─ tests/
├─ input-export/
├─ docs/
│  ├─ PROJECT_SPEC.md
│  └─ PHASES.md
├─ scripts/
├─ .env.example
├─ .gitignore
└─ README.md
```

---

## 25. Definition of Done for the Full Project

CloudVision is considered functionally complete when:

1. ServiceNow source data is mirrored read-only and synchronized reliably.
2. Initial historical import is manual and idempotent.
3. Incremental synchronization runs every 10 minutes without gaps.
4. Derived change metrics are accurate and tested.
5. WhatsApp exports are deduplicated and correlated to ServiceNow.
6. DCI status is sourced from Grafana and visualized.
7. The Hebrew AI assistant answers from internal data using the configured approved LLM gateway and source-backed retrieval.
8. The change calendar renders activities by start/end time dynamically.
9. Dashboard time filters update all analytics consistently.
10. Big Project history is presented without duplicate events.
11. Cloud organization structure can be edited locally.
12. Secrets are externalized.
13. All core flows have automated tests.
14. The system can operate in the intended closed-network environment using only approved internal AI services and the local embedding backend.


---

## 26. Company Network & AI Platform Cutover

After the core product is completed and handed over, Phase 25 performs the exact company-environment cutover.

It validates rather than guesses:

- internal LiteLLM URL and authentication
- company TLS/CA and DNS/proxy requirements
- actual model aliases for the intended classifier and assistant
- local `Multilingual-e5-Large-Instruct` service/library contract and vector dimension
- final re-embedding/rebuild
- any deliberate reclassification
- company ServiceNow schema drift
- Grafana connectivity
- closed-network E2E behavior

The development external LiteLLM compatibility endpoint is not a production dependency and must never receive real company operational data.
