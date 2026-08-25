# CloudVision — Phase 11 Claude Code Prompt

## Phase 11 — Hebrew AI Assistant / AI Home through the Approved LLM Gateway

Implement **Phase 11 only** in the current CloudVision repository.

The complete local working tree is the source of truth.

Phases 01–10 are FINAL and accepted. Phase 10 is committed and provides the incremental PostgreSQL/pgvector search/RAG foundation.

Read before changing code:

- `docs/PHASES.md`
- `docs/PROJECT_SPEC.md`
- `docs/phases/11/PHASE_11_IMPLEMENTATION.md`
- Phase 10 implementation/correction documentation
- `docs/operations/SEARCH_INDEX.md`
- current AI gateway/configuration code from Phase 01/07
- current Phase 10 search/retrieval code and tests
- current frontend conventions

Do not implement from assumptions when the repository can answer the question.

---

# 1. Operating rules

Do NOT:

- start Phase 12;
- redesign or reimplement Phase 10;
- alter accepted Phase 09 deterministic correlation semantics;
- add Grafana/DCI work;
- add dashboard pages;
- write to ServiceNow;
- train/fine-tune a model on CloudVision data;
- add public web retrieval;
- hard-code `OpenAI gpt-oss--120b` into business logic;
- hard-code an embedding dimension;
- introduce a second LLM gateway or embedding stack;
- commit or push during implementation;
- rewrite historical phase reports.

Use existing abstractions and repository conventions wherever possible.

If the implementation contract names a suggested file/class but the current repository already has an equivalent abstraction, extend the existing abstraction instead of duplicating it.

---

# 2. Primary goal

Build a Hebrew GPT-style AI/Home experience that answers operational questions from **current CloudVision data**.

The central flow must be:

```text
Hebrew user question
        |
        v
bounded conversation context
        |
        v
question planning / deterministic extraction
        |
        +-------------------------------+
        |                               |
        v                               v
Authoritative SQL                  Phase 10 retrieval
(structured facts)                 (semantic text)
        |                               |
        +---------------+---------------+
                        |
                        v
                  evidence package
                        |
                        v
                    LLMGateway
                        |
                        v
              Hebrew grounded answer
                        |
                        v
              machine-readable sources
```

A conversational answer must never change which subsystem is authoritative for a fact.

---

# 3. Preserve the Phase 10 boundary

Phase 10 already owns:

- search-document construction;
- chunking;
- embeddings;
- pgvector persistence;
- generation compatibility;
- active-generation selection;
- incremental refresh;
- forward/reverse reconciliation;
- source-boundary recapture;
- retrieval linearization;
- result provenance.

Phase 11 must consume the Phase 10 retrieval API/service.

Do NOT directly query search tables in a way that bypasses active-generation validation.

Do NOT add a parallel vector index.

Do NOT infer that the model "remembers" a source update.

Every semantic turn gets current evidence through Phase 10.

---

# 4. Preserve the structured-data contract

`PROJECT_SPEC.md` establishes:

> counts, averages, groupings and time filters come from authoritative SQL;
> retrieval/model reasoning is for questions that need text.

Implement that contract explicitly.

Examples:

```text
"כמה פעילויות Migration היו החודש?"
-> SQL

"מה עשו בפעילויות Migration בחודש האחרון?"
-> semantic retrieval

"כמה היו ומה עשו בהן?"
-> hybrid: SQL + semantic retrieval
```

Do not count chunks.

Do not ask the model to estimate a database statistic.

---

# 5. Inspect the repository first

Before implementation, map:

1. current `LLMGateway` interface and LiteLLM implementation;
2. centralized AI data-policy decision;
3. `AI_ASSISTANT_MODEL` configuration if already present;
4. Phase 10 retrieval public entry point and request/result types;
5. Phase 10 metadata filters currently supported;
6. current ServiceNow SQLAlchemy models and exact field names;
7. current Phase 07 classification projection/history;
8. current Phase 09 WhatsApp projection model;
9. FastAPI router conventions;
10. frontend routing/page/api conventions;
11. Alembic current head (`0011_search_index` expected);
12. testing database fixtures and PostgreSQL test conventions.

Report any material mismatch with the Phase 11 planning docs before inventing an alternate architecture.

---

# 6. Implement AssistantService orchestration

Create one explicit orchestration service for a complete user turn.

Its responsibilities should be clear and testable:

```text
load/create conversation
resolve context
normalize question
extract deterministic identifiers/time signals
produce validated QuestionPlan
execute structured/semantic/hybrid evidence acquisition
assemble bounded evidence
call AnswerGenerator through LLMGateway
validate citations
persist assistant turn + source references
return API response
```

Do not create a swarm of autonomous agents.

Small deterministic services are preferred.

---

# 7. Implement a typed QuestionPlan

The planner must choose exactly one route:

```text
semantic
structured
hybrid
clarification
```

Create a Pydantic/dataclass contract following current repository style.

It should represent at least:

```text
mode
normalized_question
semantic_query
source_tables
exact_record_refs
time_range
filters
structured_request
needs_clarification
clarification_question
```

Filters may include only supported concepts such as:

```text
team
service
customer
status/state
change_type
```

Do not include executable/raw SQL.

Planner output must be validated before use.

---

# 8. Deterministic extraction before model planning

Where possible, resolve cheap, exact signals without an LLM call:

- supported ServiceNow record numbers;
- supported `sys_id` references;
- explicit dates/date ranges;
- common Hebrew relative-time expressions;
- obvious exact source-table references.

An exact record identifier is more authoritative than semantic similarity.

For example, if the user asks about `CHG0012345`, do not let a vector-neighbor change replace it.

---

# 9. Planner model behavior

Use the shared `LLMGateway` only when semantic language understanding is needed to create the plan.

Use the configured assistant model.

The intended company role is `OpenAI gpt-oss--120b`, but the alias remains configuration and Phase 25 validates it.

Planner output must be structured/validated.

If the output is invalid or ambiguous:

- do not guess;
- ask a short Hebrew clarification where appropriate.

---

# 10. StructuredQueryService

Implement a deterministic structured query path over the authoritative local database.

Do not execute LLM-generated SQL strings.

Use a bounded query vocabulary through SQLAlchemy/repositories.

At minimum support what is required by acceptance tests:

```text
record_lookup
list_records
count_records
group_count
average_field
latest_records
```

Only expose source tables/fields actually needed by Phase 11.

Keep table-specific mappings explicit.

---

# 11. Structured facts and provenance

Return structured facts separately from semantic record evidence.

A structured fact should carry:

```text
fact/evidence id
operation
source table
value + unit if applicable
time range
filters
contributing count
representative record references where useful
```

A count calculated from 200 rows must not be presented as if it came from three retrieved chunks.

The answer model may phrase the number, but the number is supplied by SQL and must be preserved exactly.

---

# 12. TimeRangeResolver

Implement deterministic time normalization using the configured application timezone.

At minimum support and test:

- היום;
- אתמול;
- השבוע;
- בשבוע האחרון;
- החודש;
- בחודש האחרון;
- explicit single date;
- explicit from/to range;
- English equivalents used in technical questions.

Inspect current time utilities before creating new ones.

Do not apply one timestamp field to every table/question.

Document an intent/table-aware policy using real model fields.

Examples of concepts:

```text
created/opened -> source creation timestamp
updated -> sys_updated_on
activity execution -> the appropriate planned/actual activity time
WhatsApp discussion -> conversation/message time
```

Do not guess field names from historical planning text; use the current models.

If `לאחרונה` uses a default, make it configurable and expose the applied range in the answer/evidence rather than hiding the assumption.

---

# 13. Semantic retrieval

Call the existing Phase 10 retrieval service.

Reuse its:

- query embedding;
- active-generation guard;
- pgvector similarity;
- bounded generation-change retry;
- source provenance.

Apply validated metadata filters where Phase 10 supports them.

Do not copy search implementation into Phase 11.

Do not hold an unrelated database transaction across query embedding/LLM work.

---

# 14. Hybrid questions

Implement hybrid routing for questions that require both deterministic data and semantic explanation.

Acceptance example:

```text
"כמה פעילויות Migration היו בחודש האחרון ומה היו הפעילויות העיקריות?"
```

Required:

1. SQL computes the exact count.
2. Phase 10 retrieves relevant narrative records/chunks.
3. EvidenceAssembler keeps both evidence types.
4. LLM receives the exact SQL fact and the retrieved narrative evidence.
5. Answer does not recompute or approximate the count.

---

# 15. EvidenceAssembler

Create a bounded evidence package with stable evidence IDs such as:

```text
S1, S2, S3 ... record/semantic evidence
Q1, Q2 ... structured facts
```

For semantic evidence preserve, where available:

```text
source kind
table
source identity
record number
source reference
timestamp
search generation id
search document id
chunk id/rank/score
metadata
```

Deduplicate presentation by source record when several chunks belong to the same record.

Keep chunk provenance internally if needed.

---

# 16. AnswerGenerator

Use the shared `LLMGateway`.

The answer-generation instruction must require:

- Hebrew answer by default;
- only supplied CloudVision evidence for operational facts;
- exact preservation of deterministic SQL numbers;
- distinction between fact and inference/summary;
- explicit no-evidence behavior;
- evidence references;
- no claim that the model has trained on or permanently learned the current database.

Prefer validated structured output:

```text
answer
cited_evidence_ids
insufficient_evidence
clarification_needed
```

Reject/ignore any model citation ID that does not exist in the evidence package.

The API `sources` list must be constructed from application evidence, not trusted from free-form model text.

---

# 17. No-evidence behavior

If no current evidence supports an answer:

- do not call generic model knowledge a company fact;
- do not invent a status/event/team/service;
- return a concise Hebrew no-evidence response;
- return no fabricated sources.

If clarification can resolve ambiguity, ask it instead.

Pin this in tests.

---

# 18. Conversation persistence

The AI/Home must support multi-turn conversation.

Inspect whether equivalent models already exist.

If not, add local persistence with an Alembic migration after `0011_search_index`.

Expected migration name:

```text
0012_ai_conversations
```

Recommended tables:

## ai_conversations

```text
id UUID PK
created_at timestamptz
updated_at timestamptz
title nullable
```

## ai_messages

```text
id UUID PK
conversation_id FK
role user|assistant
content
created_at
route nullable
model/model_version sanitized nullable
latency_ms nullable
metadata JSONB
```

## ai_message_sources

```text
id
message_id FK
ordinal
source kind/table/identity/reference
search generation/document/chunk ids nullable
score nullable
metadata JSONB
```

Use current repository naming/type conventions rather than mechanically copying these types if an equivalent standard already exists.

Do not store chat history inside Phase 10 search tables.

Do not duplicate full authoritative records into chat-history rows solely for context.

---

# 19. Conversation freshness rule

This is mandatory.

Conversation context resolves language such as:

```text
"זה"
"אותו שירות"
"ומה קרה אחר כך?"
```

It does NOT make previous answers authoritative.

Each new turn must reacquire the relevant current DB/search evidence.

Add a real test:

1. Q1 asks about a change and gets state A.
2. Current source/index is updated to state/content B.
3. Q2 says `ומה עכשיו?` or an equivalent follow-up.
4. Q2 must use B.

Do not simply reuse Q1's source text.

---

# 20. Context budget

Bound the number of conversation turns sent to the planner/generator.

Use configuration for the limit.

Do not send unlimited conversation history.

Do not build a long-term summarization/memory subsystem unless the current repository already requires one; it is not necessary for Phase 11 acceptance.

The model is not being trained from user questions.

---

# 21. API

Follow current FastAPI/router/schema conventions.

Implement a minimal stable contract.

At minimum:

## POST `/api/ai/chat`

Request concept:

```json
{
  "message": "מה השתנה בשירות X בחודש האחרון?",
  "conversation_id": null,
  "timezone": "Asia/Jerusalem"
}
```

Response concept:

```json
{
  "conversation_id": "uuid",
  "message_id": "uuid",
  "answer": "...",
  "route": "hybrid",
  "sources": [],
  "insufficient_evidence": false,
  "model": {
    "name": "sanitized alias",
    "version": null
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

## GET `/api/ai/conversations/{id}`

Return the bounded conversation/messages/source references needed to restore the active chat.

Do not expose:

- API keys;
- authorization headers;
- raw gateway config;
- environment dumps.

Do not add a large conversation-management product unless required for the basic AI page.

---

# 22. AI/Home frontend

Implement the Phase 11 page using existing React/TypeScript conventions.

Required user experience:

- Hebrew RTL;
- clean GPT-style conversation area;
- user/assistant messages;
- multiline composer;
- loading state;
- controlled failure + retry;
- source references under assistant messages;
- expandable source details;
- clear no-evidence state;
- follow-up turns in the same conversation;
- correct mixed RTL + English technical text rendering.

Do not implement Phase 12's shared navigation shell/global time filter.

Make the page easy for Phase 12 to wrap later.

Streaming is not required. Do not redesign the shared gateway just for token streaming.

---

# 23. Source presentation

A source card should expose useful provenance rather than a raw DB dump.

Where available show:

```text
source type/table
record number
title/short description
relevant timestamp
team/service
evidence type
```

For a structured aggregate show its deterministic query meaning, time range, filters and contributing count.

Do not claim an aggregate number came from one record citation.

---

# 24. Model/config integration

Reuse existing AI configuration.

Use `AI_ASSISTANT_MODEL` or the actual current equivalent.

Do not hard-code:

```text
OpenAI gpt-oss--120b
models.ai-services.company-name
Railway development gateway
embedding dimensions
```

These remain configuration/deployment concerns.

The intended company model may be documented as the planned role, not embedded in business branching.

Reuse centralized data-policy logic.

Do not perform assistant inference at configuration import, application startup, or base health.

---

# 25. Transaction boundaries

Do not hold DB transactions while waiting for the LLM.

Use short transactions for:

- conversation reads;
- structured DB evidence reads;
- final message/source persistence.

Phase 10 retrieval retains its own accepted transaction behavior.

LLM planning/generation occurs outside DB transactions.

Add test evidence where practical that model calls do not occur inside a long-lived DB transaction.

---

# 26. Latency instrumentation

Capture sanitized per-turn timings:

```text
planning_ms
structured_query_ms
retrieval_ms
generation_ms
total_ms
```

Do not log full operational message bodies by default.

Return timings through API if consistent with current observability style; otherwise persist/log them in a structured form and expose only the agreed response fields.

---

# 27. Error semantics

## Planner failure

No unvalidated execution. Return controlled error/clarification.

## Retrieval failure

Do not fall back to unsupported model knowledge.

## LLM failure

Assistant request fails clearly; deterministic sync/index/dashboard systems remain unaffected.

## Database conversation-persistence failure

Choose explicit transaction semantics and test them. Do not tell the caller a persisted conversation message exists if the persistence transaction failed.

---

# 28. Required backend tests

Add focused tests for at least:

### Planning

- Hebrew semantic question;
- exact record number;
- structured count;
- hybrid count + explanation;
- service filter;
- team filter;
- time filter;
- clarification;
- invalid planner structure.

### Structured facts

- exact count from PostgreSQL;
- exact grouping/average used by acceptance flow;
- correct time bounds;
- current DB state used on each turn.

### Semantic retrieval

- active Phase 10 generation only;
- metadata filters;
- exact ID path;
- source provenance;
- updated source after reconciliation.

### Hybrid

- number from SQL;
- text from retrieval;
- both evidence types exposed.

### Conversation

- multi-turn subject resolution;
- current-data reacquisition;
- bounded context;
- conversation/message/source persistence.

### No evidence

- Hebrew no-evidence answer;
- no fake sources;
- no operational answer from model prior knowledge.

### Citations

- known IDs accepted;
- unknown IDs rejected/ignored;
- chunk duplicates collapsed in presentation;
- aggregate provenance distinct from record citations.

### Config/gateway

- configured assistant model;
- shared gateway;
- no startup inference;
- dev synthetic-only policy preserved;
- company centralized permission preserved;
- gateway failure isolation.

---

# 29. Required PostgreSQL integration scenarios

Use the repository's real PostgreSQL test database where available.

At minimum prove:

### Scenario A — current semantic answer

Seed/index record -> ask Hebrew question -> expected current source returned.

### Scenario B — follow-up after update

Q1 -> update source + Phase 10 convergence -> Q2 implicit follow-up -> Q2 uses new source.

### Scenario C — structured count

Known rows -> time-bounded count -> exact expected value.

### Scenario D — hybrid

Known rows/text -> SQL count + semantic records -> answer evidence contains both.

### Scenario E — exact identifier

Exact record wins over semantically similar record.

### Scenario F — current WhatsApp projection

Only current Phase 09 projection represented by active Phase 10 generation appears in evidence.

### Scenario G — no evidence

No rows/chunks -> deterministic no-evidence contract.

### Scenario H — generation changes while retrieving

Rely on/reuse Phase 10 generation-change behavior; prove Phase 11 does not present stale evidence as current.

---

# 30. Phase 10 regression suite

Do not accept Phase 11 if it regresses Phase 10.

Re-run the relevant existing search suites covering:

- retrieval;
- active generation;
- classification freshness;
- WhatsApp two-sided completeness;
- forward/reverse reconciliation;
- pgvector integration;
- concurrency/linearization where the test DB is available.

Phase 11 should not change Phase 10 internals unless a tiny public-integration exposure is genuinely required.

If such a change is required, explain it explicitly and add a regression test.

---

# 31. Phase 07 / Phase 09 regressions

Re-run relevant Phase 07 and Phase 09 tests.

Phase 11 must not:

- alter classification taxonomy/acceptance semantics;
- modify Phase 09 deterministic correlation;
- introduce semantic/fuzzy correlation into Phase 09.

Reading their derived/current data is allowed; changing their contracts is not.

---

# 32. Migration verification

If conversation persistence adds `0012_ai_conversations`:

Run:

```text
upgrade to new head
downgrade to 0011_search_index
re-upgrade to new head
migration/model drift check
```

Update generated database/data-dictionary documentation according to repository conventions.

No Phase 10 schema change should be required for Phase 11 chat persistence.

---

# 33. Frontend tests

Add tests for:

- RTL AI page;
- sending a message;
- loading;
- answer display;
- sources;
- no-evidence state;
- error/retry;
- follow-up conversation;
- readable English technical text inside Hebrew content.

Run the production frontend build.

---

# 34. Acceptance examples

Pin representative examples in deterministic tests using fake/mocked LLM outputs and synthetic data.

Examples:

```text
מה קרה ב-CHG0012345?

כמה פעילויות מסוג Migration היו החודש?

כמה מיגרציות היו בחודש האחרון ומה עשו בהן?

מה השתנה בשירות storage לאחרונה?

איזה צוות ביצע את זה?

ומה קרה אחר כך?

מה דיברו בוואטסאפ על CHG0012345?
```

Do not require external AI/network access for ordinary tests.

---

# 35. Documentation

Keep these current:

- `docs/phases/11/PHASE_11_IMPLEMENTATION.md`
- `docs/phases/11/PHASE_11_PROMPT.md`
- `docs/PHASES.md`
- `docs/PROJECT_SPEC.md` only if implementation reveals a real contract correction
- assistant API/operations documentation if repository convention requires it
- generated DB/data-dictionary docs when schema changes

During implementation Phase 11 status should be IMPLEMENTED / AWAITING REVIEW, not FINAL.

Do not mark FINAL yourself.

---

# 36. Verification order

Run focused checks first, then regression suites.

Suggested order:

```text
1. assistant unit tests
2. assistant API tests
3. assistant PostgreSQL integration
4. Phase 10 search/retrieval regression
5. Phase 07 regression
6. Phase 09 regression
7. migration tests
8. full backend
9. Ruff check/format check
10. frontend tests
11. frontend production build
12. git diff --check
```

Do not run destructive repository commands.

Do not commit.

---

# 37. Definition of done

Phase 11 implementation is ready for independent review only when:

1. Hebrew multi-turn AI/Home works.
2. Semantic facts come through current Phase 10 retrieval.
3. Structured facts come from PostgreSQL.
4. Hybrid answers preserve both authorities.
5. Exact ServiceNow identities resolve deterministically.
6. Time filters are deterministic and timezone-aware.
7. Service/team filters work where supported.
8. Sources are machine-readable and displayable.
9. No-evidence behavior is explicit.
10. Follow-up context never makes stale previous facts authoritative.
11. LLM access uses shared config/gateway.
12. No model alias/dimension is hard-coded.
13. No LLM call is performed during startup/base health.
14. No long DB transaction is held across model inference.
15. ServiceNow remains read-only.
16. Phase 10/07/09 regressions pass.
17. Migration lifecycle passes if added.
18. Frontend tests/build pass.
19. `git diff --check` is clean.
20. Phase 12 has not started.

---

# 38. Final report

Stop before commit and return exactly this structure:

```text
# PHASE 11 IMPLEMENTATION REPORT

## 1. Architecture implemented

## 2. Files added / modified

## 3. Database migration and models

## 4. Conversation persistence

## 5. QuestionPlan and routing

## 6. Structured SQL path

## 7. Semantic Phase 10 retrieval path

## 8. Hybrid path

## 9. Time handling

## 10. Identifier / service / team resolution

## 11. Evidence and citation model

## 12. LLMGateway integration

## 13. No-evidence behavior

## 14. Conversation freshness behavior

## 15. API contract

## 16. AI/Home frontend

## 17. Latency / observability

## 18. PostgreSQL integration evidence

## 19. Assistant unit/API tests

## 20. Phase 10 regression evidence

## 21. Phase 07 / Phase 09 regression evidence

## 22. Migration downgrade / re-upgrade / drift

## 23. Full backend result

## 24. Ruff result

## 25. Frontend tests / production build

## 26. Documentation changes

## 27. git diff --check

## 28. exact git status

## 29. Known limitations / intentionally deferred work

## 30. Phase 11 acceptance checklist
```

Then stop.

Do NOT commit.
Do NOT push.
Do NOT start Phase 12.

Phase 11 becomes FINAL only after an independent product-correctness review accepts it.
