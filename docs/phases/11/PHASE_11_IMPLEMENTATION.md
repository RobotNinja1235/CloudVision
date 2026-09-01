# CloudVision — Phase 11 Implementation Contract

## Phase 11 — Hebrew AI Assistant / AI Home through the Approved LLM Gateway

**Status:** FINAL — implemented, corrected and independently accepted (CV-11-001 through CV-11-010 resolved).

**Depends on:** Phases 01–10 FINAL, especially the Phase 01 AI gateway foundation and the Phase 10 incremental search/RAG foundation.

**Must not start:** Phase 12 or any later product phase.

---

## 1. Goal

Build the first end-user AI experience in CloudVision: a Hebrew, GPT-style operational assistant that answers questions from CloudVision's **current local company data**.

Phase 11 is the orchestration layer on top of the foundations already delivered:

```text
User question in Hebrew
        |
        v
Question understanding / typed plan
        |
        +------------------------------+
        |                              |
        v                              v
Structured database path          Semantic retrieval path
(authoritative SQL facts)         (Phase 10 active pgvector generation)
        |                              |
        +--------------+---------------+
                       |
                       v
                 Evidence assembly
                       |
                       v
                    LLMGateway
                       |
                       v
              Hebrew grounded answer
                       |
                       v
             source references + UI
```

The assistant must feel conversational, but its operational facts must remain traceable to CloudVision data.

---

## 2. Product outcome

At the end of Phase 11, a user should be able to open the AI/Home page and ask questions such as:

- `מה השתנה בשירות X לאחרונה?`
- `איזה צוות עבד על השירות הזה בחודש האחרון?`
- `מה קרה ב-CHG0012345?`
- `אילו מיגרציות בוצעו השבוע?`
- `כמה פעילויות מסוג Migration היו החודש?`
- `מה היו התקלות שחזרו על עצמן בנושא הזה?`
- `מה דיברו בוואטסאפ על השינוי הזה?`
- `ומה קרה אחר כך?`

The assistant must be able to combine:

- current ServiceNow mirror facts;
- current Phase 07 derived change classification where relevant;
- current Phase 09 WhatsApp conversation projection;
- current Phase 10 semantic retrieval;
- deterministic SQL for structured facts;
- bounded conversation context for follow-up questions.

Phase 11 does **not** train or update model weights. The assistant is current because it retrieves current data on every turn.

---

## 3. Existing contracts that Phase 11 must preserve

### 3.1 ServiceNow remains authoritative and read-only

Phase 11 must never write to ServiceNow.

All ServiceNow-derived facts come from CloudVision's local mirror.

### 3.2 Source facts and derived facts remain distinguishable

The answer pipeline must be able to distinguish:

- verified database/source facts;
- CloudVision-derived fields such as `change_type_db`;
- inferred relationships or summaries produced by the assistant.

The LLM must not silently convert an inference into a verified fact.

### 3.3 Structured questions use the database

Counts, averages, groupings, exact record lookups, and explicit time-bounded statistics must be calculated from authoritative PostgreSQL columns.

Do not ask the LLM to count retrieved chunks.

### 3.4 Text questions use Phase 10 retrieval

Semantic questions must use the Phase 10 retrieval service and its **current active compatible generation**.

Phase 11 must not query `search_chunks` directly in a way that bypasses the Phase 10 active-generation contract.

### 3.5 Currentness is re-established on every turn

Conversation history helps interpret what the user means, but previous answer content is not an authority for current facts.

For a follow-up turn, Phase 11 must re-run the required SQL/retrieval against current state.

Example:

```text
Turn 1 at 10:00:
"מה הסטטוס של CHG0012345?"

ServiceNow changes at 10:15.
Phase 05/10 converge.

Turn 2 at 10:30:
"ומה עכשיו?"

The subject may come from conversation context,
but the status must be read again from current data.
```

### 3.6 LLM and embedding responsibilities stay separate

- `LLMGateway` generates/plans/phrases answers.
- `EmbeddingBackend` and Phase 10 retrieval provide semantic search.

Phase 11 must not implement a second embedding stack.

---

## 4. Non-goals

Phase 11 must not implement:

- Phase 12 shared application shell/header/global dashboard time filter;
- dashboard analytics pages from Phases 13–16;
- Big Project dedicated page from Phase 17;
- Activity Coordination calendar from Phase 18;
- Grafana/DCI ingestion or topology from Phases 19–20;
- Cloud Teams editing from Phase 21;
- cross-dashboard analytics from Phase 22;
- closed-network production hardening from Phase 23;
- full-project E2E handover from Phase 24;
- final company embedding backend/model cutover from Phase 25;
- ANN optimization;
- model training/fine-tuning on company data;
- autonomous writes back into source systems;
- public web retrieval.

The AI page may be visually complete enough to use, but Phase 12 owns the final shared application shell/navigation system.

---

## 5. Core backend architecture

Use a small number of explicit services rather than an autonomous multi-agent system.

Recommended logical components:

```text
AssistantService
├─ ConversationRepository
├─ QuestionPlanner
├─ TimeRangeResolver
├─ Entity/Identifier Resolver
├─ StructuredQueryService
├─ SearchRetrievalService       -> Phase 10 retrieval
├─ EvidenceAssembler
├─ AnswerGenerator              -> LLMGateway
└─ AssistantTelemetry
```

Exact file names may follow current repository conventions, but responsibilities must remain separated and testable.

---

## 6. Turn lifecycle

Every user turn should follow an explicit workflow.

### Stage A — Load conversation context

If a `conversation_id` is supplied:

1. Load the bounded recent conversation history.
2. Load prior source identities only as **context hints**, not as current facts.
3. Never assume a previous source representation is still current.

If no conversation exists, create one.

### Stage B — Normalize the question

Normalize without changing meaning:

- trim accidental whitespace;
- preserve Hebrew/English technical terms;
- preserve ServiceNow numbers and identifiers;
- preserve explicit dates/times;
- preserve service/team names.

### Stage C — Resolve deterministic signals first

Before an LLM planner call, detect deterministic signals where possible:

- ServiceNow record numbers such as change/incident/problem/request-item numbers according to repository-supported formats;
- explicit `sys_id` where the application already supports it;
- ISO dates and explicit date ranges;
- common Hebrew relative time expressions;
- obvious source-table intent.

Do not use fuzzy Phase 09 correlation rules here. Phase 09's accepted correlation contract remains unchanged.

### Stage D — Build a typed QuestionPlan

The planner chooses one of:

```text
semantic
structured
hybrid
clarification
```

The planner must return a validated typed object, not executable SQL.

Suggested shape:

```text
QuestionPlan
- mode
- normalized_question
- semantic_query
- source_tables[]
- exact_record_refs[]
- time_range
- filters
  - team
  - service
  - customer
  - state/status
  - change_type
- structured_request | null
- needs_clarification
- clarification_question | null
```

No `raw_sql` field belongs in this contract.

### Stage E — Execute evidence acquisition

Depending on the plan:

- `structured` -> authoritative SQL only;
- `semantic` -> Phase 10 retrieval;
- `hybrid` -> both;
- `clarification` -> ask a concise Hebrew clarification without inventing evidence.

### Stage F — Assemble evidence

Combine and deduplicate evidence into a bounded context package.

### Stage G — Generate answer

Send only the evidence required for the turn to `LLMGateway`.

### Stage H — Validate output and persist the turn

Persist:

- user message;
- assistant answer;
- route/mode;
- source references;
- sanitized model provenance;
- latency metadata;
- whether the result had insufficient evidence.

Return the response to the frontend.

---

## 7. Question planning contract

### 7.1 Deterministic routing should win where obvious

Examples:

```text
"מה קרה ב-CHG0012345?"
-> exact record + semantic context

"כמה שינויים היו החודש?"
-> structured

"כמה מיגרציות היו החודש ומה עשו בהן?"
-> hybrid

"מה דיברו על storage לאחרונה?"
-> semantic
```

An LLM planning call should be used when language understanding is actually needed, not merely because the assistant exists.

### 7.2 Planner output is data, not authority

Every planner-produced field must be validated against allow-listed application concepts.

For example:

- supported source tables;
- supported structured operations;
- supported group-by dimensions;
- bounded result limits;
- valid ISO time ranges.

If planner output is invalid, fail closed to clarification or a controlled no-answer path rather than guessing.

---

## 8. Structured query path

### 8.1 Purpose

Use PostgreSQL for questions whose answer is fundamentally structured.

Examples:

- count of changes/incidents/problems/requests;
- exact record lookup;
- latest/earliest records;
- count by team/state/change type;
- averages over existing derived numeric/duration fields;
- explicit time-bounded lists.

### 8.2 Do not execute generated raw SQL

The structured plan should select from a bounded query vocabulary implemented with SQLAlchemy/repository methods.

Suggested operations:

```text
record_lookup
list_records
count_records
group_count
average_field
latest_records
```

Only add an operation when a real Phase 11 question requires it and it can be tested deterministically.

### 8.3 StructuredFact

Represent deterministic results separately from semantic evidence.

Suggested shape:

```text
StructuredFact
- fact_id
- operation
- source_table
- value
- unit | null
- time_range | null
- filters
- contributing_count
- representative_record_refs[]
```

For a count over many records, do not pretend that a handful of semantic chunks are the source of the number.

The source is the authoritative structured query.

### 8.4 Time fields

Do not use one timestamp blindly for every question.

Implement and document a table/intent-specific time policy using the fields that actually exist in the canonical models.

Examples of semantic distinctions:

- "נפתח" / "נוצר" -> creation time;
- "עודכן" -> `sys_updated_on`;
- activity execution questions -> planned/actual activity timestamps where appropriate;
- WhatsApp discussion -> conversation/message occurrence time.

The exact mapping must be derived from current models, not guessed from the old planning document.

---

## 9. Semantic retrieval path

### 9.1 Use the Phase 10 public retrieval service

Phase 11 must consume the Phase 10 retrieval contract rather than reconstructing it.

The retrieval path already guarantees:

- one active compatible generation;
- current documents only;
- pgvector similarity;
- source provenance;
- bounded retry when activation changes during retrieval.

### 9.2 Retrieval filters

Use metadata filters from the plan when they are supported by Phase 10 metadata:

- source table;
- record identity/number;
- team;
- service;
- customer;
- status/state;
- timestamps;
- change type.

Do not silently invent a filter if the metadata does not support it.

### 9.3 Top-k and threshold

Reuse existing Phase 10 retrieval defaults/configuration where possible.

If Phase 11 adds assistant-specific top-k configuration, it must be bounded and configuration-driven.

Do not hard-code assumptions about the future company embedding model or dimension.

### 9.4 Exact identifiers beat semantic similarity

When the question contains an exact known record identifier, use it as an exact filter/lookup and retrieve semantic context for that record as needed.

Do not let a nearby vector result replace an exact ServiceNow identity.

---

## 10. Hybrid questions

Hybrid is required for questions containing both a deterministic fact and a textual explanation.

Example:

```text
"כמה פעילויות Migration היו בחודש האחרון ומה היו העיקריות?"
```

Correct flow:

```text
SQL -> exact count
Phase 10 retrieval -> relevant narrative/details
LLM -> explain the SQL fact and summarize retrieved evidence
```

Incorrect flow:

```text
retrieve 10 chunks
ask LLM to count them
```

The final answer should keep the deterministic number and semantic summary conceptually separate.

---

## 11. Evidence model and source references

Every answer should have a machine-readable evidence list independent of natural-language prose.

Recommended evidence variants:

### 11.1 RecordEvidence

```text
- evidence_id            e.g. S1
- evidence_type          semantic | exact_record
- source_kind
- source_table
- source_identity
- record_number | null
- title | null
- source_timestamp | null
- source_reference
- search_generation_id | null
- search_document_id | null
- search_chunk_ids[]
- similarity/rank | null
- metadata
```

### 11.2 StructuredEvidence

```text
- evidence_id            e.g. Q1
- evidence_type          structured
- source_table
- operation
- value
- time_range
- filters
- contributing_count
- representative_record_refs[]
```

### 11.3 Deduplication

If several retrieved chunks belong to one source record, the final UI source list should not display the same record repeatedly.

Chunk-level provenance may remain internally available.

### 11.4 Source freshness

Do not copy entire source records into conversation history as the authority.

Persist references/provenance. Retrieve current facts again when a later turn needs them.

---

## 12. Answer-generation contract

Use the shared `LLMGateway`.

The assistant model is configured through `AI_ASSISTANT_MODEL` or the repository's current equivalent.

The intended company model is `OpenAI gpt-oss--120b`, but this alias must **not** be hard-coded in business logic. Phase 25 validates the actual company alias.

### 12.1 System behavior

The generation prompt must require the model to:

- answer in Hebrew by default;
- preserve English product/service/technical names where useful;
- use only supplied CloudVision evidence for operational facts;
- state clearly when evidence is insufficient;
- distinguish verified facts from inference/summary;
- preserve deterministic numbers exactly;
- not invent a missing status, owner, time, service, customer, or event;
- reference supplied evidence identifiers;
- avoid claiming that the model "learned" or "remembered" updated source data.

### 12.2 Structured output

Prefer a validated response structure such as:

```text
AssistantAnswer
- answer
- cited_evidence_ids[]
- insufficient_evidence
- clarification_needed
```

The backend must reject/ignore citation IDs that were not present in the evidence package.

The API's `sources[]` is authoritative even if the natural-language answer formatting changes.

---

## 13. No-evidence behavior

When no current evidence supports the question, return a short Hebrew answer such as the semantic equivalent of:

```text
לא מצאתי במידע הנוכחי של CloudVision מקור שמספיק כדי לענות על זה.
```

Do not fill the gap using generic model knowledge.

Do not fabricate a source merely to avoid an empty answer.

If a small clarification could make the question answerable, ask it.

Examples:

- ambiguous service name;
- ambiguous time period;
- multiple exact-looking identifiers.

---

## 14. Conversation context

### 14.1 Required behavior

Phase 11 must support follow-ups such as:

```text
User: מה קרה ב-CHG0012345?
Assistant: ...
User: איזה צוות ביצע את זה?
Assistant: ...
User: ומה קרה אחר כך?
```

The later turns inherit the conversational subject, but factual evidence is reacquired.

### 14.2 Conversation persistence

Unless the current repository already contains an equivalent persistent model, add local conversation persistence.

Recommended schema:

#### `ai_conversations`

```text
id UUID primary key
created_at timestamptz
updated_at timestamptz
title nullable text
```

The title may be a deterministic truncation of the first question; do not spend a separate LLM call solely to name the conversation in Phase 11.

#### `ai_messages`

```text
id UUID primary key
conversation_id UUID FK
role user | assistant
content text
created_at timestamptz
route nullable string
model nullable string
model_version nullable string
latency_ms nullable integer
metadata JSONB
```

#### `ai_message_sources`

```text
id bigserial primary key
message_id UUID FK -> assistant message
ordinal integer
source_kind
source_table nullable
source_identity nullable
source_reference nullable
search_generation_id nullable
search_document_id nullable
search_chunk_id nullable
score nullable
metadata JSONB
```

Use uniqueness constraints so the same source is not attached twice to one answer unintentionally.

### 14.3 Migration

If these models do not already exist, expected migration:

```text
0012_ai_conversations
```

Do not reuse Phase 10 search tables as chat-history tables.

### 14.4 Context budget

Conversation context must be bounded.

Prefer a configurable recent-turn window rather than sending an unlimited conversation to the model.

If older-turn summarization is introduced, it must be explicitly marked as an assistant summary and must never replace current source retrieval.

A summarization subsystem is not required for Phase 11.

---

## 15. Time-aware questions

Implement a deterministic `TimeRangeResolver` for common Hebrew/English expressions before relying on model interpretation where practical.

At minimum cover:

- היום / today;
- אתמול / yesterday;
- השבוע / this week;
- בשבוע האחרון / last week / last 7 days according to the chosen documented semantics;
- החודש / this month;
- בחודש האחרון / last month / last 30 days according to the chosen documented semantics;
- explicit date;
- explicit from/to range.

Use the configured application timezone.

Normalize API/query boundaries to timezone-aware ISO timestamps.

If a phrase such as "לאחרונה" uses a default recent window, make the default configurable and make the answer/context explicit about the applied range.

Do not hide an arbitrary time assumption.

---

## 16. Service/team/entity filters

Question understanding should be able to infer service/team filters where the local data supports them.

Rules:

- exact local identity/name match should be preferred;
- ambiguous names should not silently choose one entity;
- filters must be passed into SQL/retrieval rather than applied only after the model sees results;
- do not add fuzzy Phase 09 correlation behavior as part of this feature.

---

## 17. Provider and model configuration

Reuse the existing Phase 01/07 configuration and gateway abstractions.

Expected configuration concepts include the repository's current equivalents of:

```text
AI_ASSISTANT_MODEL
AI_LLM_GATEWAY_TYPE
AI_LLM_BASE_URL
AI_LLM_API_KEY
DEPLOYMENT_PROFILE
AI_DATA_POLICY
```

Phase 11 may add bounded assistant behavior settings such as:

```text
AI_ASSISTANT_MAX_CONTEXT_RECORDS
AI_ASSISTANT_MAX_CONVERSATION_TURNS
AI_ASSISTANT_DEFAULT_RECENT_DAYS
AI_ASSISTANT_RETRIEVAL_TOP_K
```

Only add settings that are actually used and validated.

No credentials belong in code, docs, tests, API responses, or frontend bundles.

---

## 18. Deployment behavior

### Development

External LiteLLM-compatible access remains explicit opt-in and synthetic/test-only according to the existing centralized policy.

### Company

Use the approved internal LLM gateway and company-contained indexed data.

Phase 11 should call the existing centralized `ai_may_send_company_data` decision rather than recreate deployment/data-policy logic.

### Startup

Application import/startup and base health must not trigger:

- planner inference;
- answer generation;
- semantic retrieval query embeddings merely to test readiness.

Any AI readiness probe must be explicit and bounded if one already exists or is intentionally added.

---

## 19. API contract

Use the current FastAPI conventions.

Recommended minimal endpoints:

### `POST /api/ai/chat`

Request:

```json
{
  "message": "מה השתנה בשירות X בחודש האחרון?",
  "conversation_id": null,
  "timezone": "Asia/Jerusalem"
}
```

Response shape:

```json
{
  "conversation_id": "uuid",
  "message_id": "uuid",
  "answer": "...",
  "route": "hybrid",
  "sources": [],
  "insufficient_evidence": false,
  "model": {
    "name": "sanitized configured alias",
    "version": "optional sanitized version"
  },
  "timings_ms": {
    "planning": 0,
    "structured": 0,
    "retrieval": 0,
    "generation": 0,
    "total": 0
  }
}
```

Do not return gateway URL, API key, authorization headers, or raw configuration dumps.

### `GET /api/ai/conversations/{conversation_id}`

Return the bounded conversation messages and their source references so the AI/Home page can restore the current conversation.

A global conversation-history sidebar/list is optional for Phase 11 unless the current frontend architecture makes it trivial. Do not expand into a full account/history product.

---

## 20. Frontend AI/Home

Build a focused Hebrew RTL chat experience.

Required:

- clean GPT-style central conversation view;
- user and assistant message presentation;
- multiline composer;
- send button and Enter/Shift+Enter behavior according to current UI conventions;
- loading state while the turn runs;
- failure state with retry;
- source badges/cards beneath assistant answers;
- expandable source details;
- clear no-evidence presentation;
- continuation in the same conversation;
- preservation of technical English terms inside RTL text;
- responsive desktop-first behavior.

Do not build Phase 12's full global header/navigation/time-filter shell.

The page should be easy for Phase 12 to wrap later.

Streaming is not required for Phase 11 unless the current `LLMGateway` already supports it cleanly. Do not redesign the gateway solely to add token streaming.

---

## 21. Source-card behavior

A source card should make the answer inspectable without exposing raw database internals unnecessarily.

Display where available:

- source type/table;
- record number;
- title/short description;
- relevant timestamp;
- team/service label;
- evidence type (`record` or deterministic `database result`).

For semantic sources, preserve the internal Phase 10 source reference.

For a structured aggregate, show the query meaning, e.g.:

```text
Calculated from change_request
Range: 01/08/2026–25/08/2026
Filter: change_type_db = Migration
Records: 14
```

Do not manufacture record-level citations for a number that came from an aggregate.

---

## 22. Latency instrumentation

Record bounded, sanitized timings for the assistant pipeline.

At minimum:

```text
planning_ms
structured_query_ms
retrieval_ms
generation_ms
total_ms
```

Do not log full WhatsApp/ServiceNow message bodies by default.

Do not treat latency instrumentation as a reason to duplicate source payloads.

---

## 23. Error behavior

### Planner failure

Return a controlled assistant error or clarification path. Do not execute an unvalidated plan.

### Retrieval failure

Do not silently answer from model knowledge.

### LLM gateway failure

Return a clear assistant-unavailable response. Do not affect:

- ServiceNow synchronization;
- Phase 07 classification state;
- Phase 09 projection;
- Phase 10 index state;
- deterministic dashboards.

### Conversation persistence failure

Do not return an assistant answer as though the conversation was safely persisted if persistence is part of the request contract. Choose clear transactional semantics and test them.

---

## 24. Database transaction boundaries

Do not hold a PostgreSQL transaction open while waiting for an LLM request.

Recommended sequence:

1. short DB read for context/current facts;
2. close/commit read transaction;
3. Phase 10 retrieval follows its existing transaction rules;
4. LLM call outside DB transaction;
5. short transaction to persist assistant message + sources.

Conversation persistence must not lock source mirror/index transactions for the duration of model inference.

---

## 25. Expected repository changes

Claude Code must inspect current naming before creating files, but a likely shape is:

```text
backend/app/services/assistant/
    __init__.py
    service.py
    planner.py
    plans.py
    structured_queries.py
    evidence.py
    generation.py
    time_ranges.py
    conversations.py

backend/app/models/
    assistant.py

backend/app/schemas/
    assistant.py

backend/app/api/
    ... AI route following current router conventions

backend/alembic/versions/
    0012_ai_conversations.py

frontend/src/features/ai/
    ... chat feature modules following current conventions

frontend/src/pages/
    ... AI/Home page if pages are organized separately

backend/tests/services/assistant/
backend/tests/api/
frontend/... tests

docs/phases/11/
    PHASE_11_PROMPT.md
    PHASE_11_IMPLEMENTATION.md
```

Do not force this exact tree if the current repository already uses a different consistent pattern.

---

## 26. Migration requirements

A migration is expected **only** for new local assistant conversation/audit persistence.

Do not alter Phase 10 search-generation tables to store conversations.

Migration acceptance:

- upgrade from `0011_search_index` succeeds;
- downgrade to `0011_search_index` succeeds;
- re-upgrade succeeds;
- SQLAlchemy models and migration agree;
- no migration drift;
- all new uniqueness/FK constraints are tested.

If inspection proves no new persistence is required because an accepted equivalent already exists, document why no migration is needed instead of duplicating it.

---

## 27. Testing strategy

### 27.1 Planner tests

Test at minimum:

- Hebrew semantic question;
- exact change number;
- exact incident/problem/request number;
- structured count question;
- hybrid count + explanation question;
- service-specific question;
- team-specific question;
- explicit time range;
- relative Hebrew time range;
- ambiguous question -> clarification;
- invalid structured planner output rejected;
- no raw SQL execution path.

### 27.2 Structured-query tests

Use real PostgreSQL where behavior depends on SQL.

Test:

- counts are exact;
- groupings are exact;
- current DB state wins over conversation history;
- time filters use the documented field policy;
- filters do not broaden unexpectedly;
- table identity remains explicit.

### 27.3 Semantic retrieval integration

Use Phase 10's test embedding backend and PostgreSQL/pgvector fixtures.

Test:

- retrieval uses the active generation;
- source metadata is preserved;
- source filters are respected;
- exact record filter wins over nearby semantic results;
- updated/reindexed source becomes the evidence returned to a later turn;
- no direct search-table bypass is introduced.

### 27.4 Hybrid tests

Prove that:

- numeric answer comes from SQL;
- descriptive context comes from semantic evidence;
- the model is not used as the counting authority;
- both evidence types are represented in the response.

### 27.5 Conversation tests

Test:

```text
Q1: מה קרה ב-CHG...?
Q2: איזה צוות עשה את זה?
Q3: ומה קרה אחר כך?
```

Prove:

- referent resolution uses prior turns;
- facts are reacquired each turn;
- a source update between Q1 and Q2 is visible in Q2;
- old source content is not blindly reused;
- context is bounded.

### 27.6 No-evidence tests

Test questions for which the database/index has no support.

Expected:

- clear Hebrew no-evidence response;
- no invented source;
- no generic operational answer from model knowledge.

### 27.7 Citation tests

Test:

- every returned source ID exists in the evidence package;
- duplicate chunks collapse to sensible source presentation;
- unknown model-produced citation IDs are rejected/ignored deterministically;
- structured aggregate provenance is not mislabeled as a semantic record citation.

### 27.8 Gateway/config tests

Test:

- shared `LLMGateway` is used;
- assistant model comes from config;
- intended company alias is not hard-coded;
- development external gateway respects existing synthetic-only policy;
- company path uses centralized permission logic;
- startup/base health performs no assistant inference;
- gateway failure does not affect deterministic source/index systems.

### 27.9 Frontend tests

Test at minimum:

- Hebrew/RTL rendering;
- user message submission;
- assistant response rendering;
- loading/error states;
- source cards;
- no-evidence state;
- same-conversation follow-up;
- technical English text remains readable.

---

## 28. Required acceptance scenarios

The following scenarios are acceptance gates.

### A — Semantic current-data answer

1. Current active Phase 10 generation contains a change.
2. Ask a Hebrew question about it.
3. Assistant retrieves that change and answers with source reference.

### B — Source update after an earlier answer

1. Ask about a record.
2. Source mirror/index changes.
3. Ask a follow-up.
4. New answer reflects current data, not previous answer text.

### C — Structured count

1. Seed known rows.
2. Ask `כמה ...?` with a time filter.
3. Exact SQL result is returned and preserved in answer.

### D — Hybrid

1. Ask for count + explanation.
2. Count comes from SQL.
3. Explanation comes from retrieved text.
4. Provenance distinguishes the two.

### E — Exact ServiceNow identifier

Exact ID resolves the correct record even if another record is semantically similar.

### F — WhatsApp context

Question about a correlated operational discussion retrieves only the current Phase 09 projection represented by the active Phase 10 generation.

### G — No evidence

No local evidence -> explicit no-evidence response, no invented operational fact.

### H — Conversation follow-up

Pronouns/implicit subject are resolved from prior turns while current facts are re-read.

### I — LLM unavailable

Assistant request fails clearly while sync/index/database state remains unaffected.

### J — Generation change during query

Phase 11 relies on the Phase 10 bounded retry/active-generation contract and does not present stale-generation evidence as current.

---

## 29. Acceptance criteria

Phase 11 is complete only when all are true:

1. A user can conduct a multi-turn Hebrew conversation on AI/Home.
2. Semantic questions use Phase 10 current-generation retrieval.
3. Structured questions use authoritative SQL rather than model counting.
4. Hybrid questions combine both paths without confusing their provenance.
5. Exact record identifiers resolve deterministically.
6. Time-aware filters are normalized and tested.
7. Service/team filters are inferred and applied where supported.
8. Every factual answer returns machine-readable source/evidence references.
9. No-evidence questions do not produce invented operational facts.
10. Conversation context supports follow-ups but never replaces current retrieval.
11. Assistant model access uses the shared `LLMGateway` and configuration.
12. No model alias, gateway credential, or embedding dimension is hard-coded into business logic.
13. No database transaction is held across LLM inference.
14. Phase 10 currentness/retrieval invariants remain unchanged and green.
15. ServiceNow remains read-only.
16. Frontend is Hebrew RTL and usable as a focused AI page.
17. Phase 12 shared shell/navigation is not implemented early.
18. Relevant backend, PostgreSQL, frontend, migration, lint/format, and regression suites pass.
19. Documentation matches the final implementation.
20. Independent product-correctness review finds no Phase 12 blocker.

---

## 30. Verification commands

Claude must adapt commands to the actual repository, but verification should include the repository-equivalent of:

```text
focused assistant unit tests
assistant API tests
PostgreSQL assistant integration tests
Phase 10 search/retrieval regressions
Phase 07 classification regressions
Phase 09 projection regressions
full backend tests
migration tests / downgrade / re-upgrade / drift
Ruff check
Ruff format check
frontend tests
frontend production build
git diff --check
```

Do not run tools that rewrite unrelated source as part of acceptance unless the repository already has a controlled single-runner workflow and the user explicitly requests it.

---

## 31. Documentation deliverables

During implementation, maintain:

- `docs/phases/11/PHASE_11_PROMPT.md`
- `docs/phases/11/PHASE_11_IMPLEMENTATION.md`
- `docs/PHASES.md`
- `docs/PROJECT_SPEC.md` only when the implementation reveals a real contract change;
- API/operations docs for the assistant if the repository convention requires them;
- generated database/data-dictionary docs if a migration adds assistant tables.

Do not rewrite historical Phase 01–10 reports.

---

## 32. Final implementation report required from Claude

Claude should stop before commit and return:

```text
# PHASE 11 IMPLEMENTATION REPORT

1. Architecture implemented
2. Files added/modified
3. Migration and schema
4. Conversation persistence
5. Question-plan contract
6. Structured query path
7. Semantic retrieval path
8. Hybrid path
9. Time handling
10. Service/team/identifier resolution
11. Evidence/citation model
12. LLM gateway integration
13. No-evidence behavior
14. Frontend AI/Home
15. Latency/observability
16. PostgreSQL integration evidence
17. Backend tests
18. Frontend tests/build
19. Phase 10 regression evidence
20. Migration downgrade/re-upgrade/drift
21. Documentation changes
22. git diff --check
23. exact git status
24. known limitations/deferred work
```

Phase 11 must remain **not FINAL** until an independent product-correctness review accepts it.

---

## Superseded in part by the ChangeForge amendment

This phase remains **historically FINAL**. Specific Change-related contracts in
it are superseded by the accepted ChangeForge amendment:

[`docs/phases/fixservicenow/fixservicenow.implementation.md`](../fixservicenow/fixservicenow.implementation.md)

ChangeForge is **accepted and implemented**; its controlled cutover has not
been run against any environment. What it changes for this phase is listed in
the amendment matrix in `docs/PHASES.md`. Everything
here that ChangeForge does not name remains in force, and Incident, Problem and
Request Item behaviour is unaffected except where a shared structure was
refactored to leave them intact.
