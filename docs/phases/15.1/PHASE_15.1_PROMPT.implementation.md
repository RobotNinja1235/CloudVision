# PHASE 15.1 — Core Correctness, AI Semantics, Domain Semantics, and Logs

## Purpose

Close the correctness issues that must be settled before we build the new knowledge and UI layers.

This phase supersedes older requirements that:
- blocked AI content based on synthetic/company content policy; and
- rendered `pending_default` Change classifications as `לא סווג`.

The current product requirements are different and must be implemented as the new canonical behavior.


## Global boundaries

These rules apply to this phase and are non-negotiable:

- ServiceNow is strictly GET-only from CloudVision. Never POST, PUT, PATCH, DELETE, create, update, close, approve, or otherwise mutate a ServiceNow record.
- Do not reset, drop, recreate, or replace the DEVELOPMENT database.
- Preserve existing accepted Change Dashboard calculations unless this phase explicitly changes a presentation/semantic rule.
- Do not start Phase 16.
- Do not start work that belongs to a later Phase 15.x file.
- Reuse existing tables, APIs, services, RAG abstractions, and UI components where they already solve the requirement. Audit first; do not create duplicates.
- Keep AI failures isolated from ServiceNow synchronization and from ordinary dashboards.
- Do not expose secrets, API keys, Authorization headers, credential-bearing URLs, or passwords in logs/readiness responses.
- Commit and push `main` only when the phase's required tests pass and the worktree is clean.


## 1. E5 query/document embedding semantics

CloudVision uses:

- LLM: local `qwen3:8b` through Ollama.
- Embeddings: `intfloat/multilingual-e5-large-instruct` through local TEI.
- Expected embedding dimension: 1024.

Introduce a clean query/document embedding distinction.

For retrieval **queries only**, the text sent to the E5 backend must be:

```text
Instruct: Given a CloudVision operational question, retrieve the most relevant CloudVision records needed to answer the question.
Query: <original user query>
```

Requirements:
- The user's original Hebrew question remains unchanged in conversation history.
- Planner/generation logic receives the original question.
- Only the embedding input is transformed.
- Indexed documents/passages are not prefixed.
- Centralize the query formatting in one seam.
- Do not duplicate the prefix across callers.

### Compatibility

Add a retrieval/query semantics identity to the RAG compatibility key, e.g. a repository-appropriate equivalent of:

```text
retrieval_semantics_version
```

Changing the query semantics must make an older generation incompatible until a supported index build creates a compatible generation.

After implementation and tests, rebuild the DEVELOPMENT RAG index through the supported job only.

## 2. Remove content-based AI blocking

All current DEVELOPMENT content is deliberate demo/synthetic content.

The user explicitly does **not** want content-policy protections that block Assistant, Classifier, or Embeddings based on whether the data is operational/company/synthetic or based on whether the endpoint is local/external.

Therefore:

- Remove content-based runtime blocking from Assistant, Change Classifier, and Embeddings.
- `AI_DATA_POLICY`, `AI_DEVELOPMENT_DATA_IS_SYNTHETIC`, and related policy values may remain as backward-compatible/deprecated configuration if removing them would cause unnecessary breakage, but they must no longer block the configured AI runtime.
- Do not require the synthetic-development declaration in order to run AI.
- Do not block a configured model merely because it is not loopback.
- Do not turn `AI_ALLOW_EXTERNAL_DEV` into a hidden data-permission gate.

Preserve technical correctness:
- URL/config validation.
- Empty API key normalization.
- Correct Bearer header behavior when a real key exists.
- Timeout behavior.
- Secret-safe logs/readiness.
- Three independent model slots.

Current DEVELOPMENT remains local-only in practice:
- Assistant: Ollama `qwen3:8b`
- Classifier: Ollama `qwen3:8b`
- Embeddings: local TEI E5

This phase is not asking to configure an external provider.

## 3. Change classification fallback semantics

New canonical business rule:

```text
accepted classifier result
→ expose the accepted Hebrew category

pending_default / invalid / unresolved / no usable model category
→ effective category = תחזוקה
```

The seven classifier output categories remain unchanged:

- תחזוקה
- שדרוג
- גיבוי ושחזור
- מיגרציה
- גריטה
- חידוש תעודות
- טיפול בתקלה

Important:
- Keep classifier provenance/status. A fallback-derived `תחזוקה` is still distinguishable internally from a genuine model-selected `תחזוקה`.
- The user-facing/effective category is always usable and never `לא סווג`.
- Dashboard grouping, structured Assistant logic, filters, and Change RAG documents must all use the same effective-category expression.
- Do not overwrite historical provenance just to make the effective value `תחזוקה`.

Update tests and active operational documentation accordingly.

## 4. Correct the Problem / Incident meaning everywhere

Canonical CloudVision semantics:

### `problem`
Hebrew product concept: **תקלות**
- Internal cloud-company problems.
- Examples: cloud service issue, DCI issue, server/component issue, internal operational problem.

### `incident`
Hebrew product concept: **טיקטים**
- Customer-reported tickets/problems.
- Can contain customer ↔ support/operator conversation/comments.

Audit and correct this meaning across:
- API route naming/descriptions where product semantics are expressed.
- Frontend labels and navigation.
- AI prompts and planner/tool descriptions.
- RAG document labels/metadata.
- Source-card labels.
- Documentation.
- Tests.

Do not swap the physical ServiceNow table names. Only correct the product/domain semantics.

## 5. Logs — backend and scheduler

The user reports that logs are still difficult to read and visually unchanged.

Improve logging for both:
- backend/application requests; and
- ServiceNow scheduler/sync process.

The result should be operationally readable, not noisy.

At minimum include consistent fields/context where relevant:

```text
timestamp
level
component/service
operation
request_id or run_id
table
status
records_fetched
records_processed
records_changed
elapsed_ms
```

For sync runs also include:
- run trigger: startup / interval / manual
- per-table result
- overall cycle result
- current full/incremental mode if known
- failure summary without secrets

Avoid duplicate stack traces/log lines and avoid dumping entire payloads.

## 6. Tests

Add focused regression coverage for:
- E5 query prefix through the real retrieval call path.
- Documents remain unprefixed.
- Original user question unchanged.
- Hebrew query preserved.
- retrieval semantics participate in compatibility.
- incompatible generation refused.
- content policy no longer blocks Assistant, Classifier, or Embeddings.
- three-slot configuration still works.
- fallback Change type is `תחזוקה`.
- accepted classifier result still wins.
- fallback provenance remains distinguishable.
- dashboard / structured Assistant / Change RAG use the same effective type.
- `problem` = internal problem and `incident` = customer ticket semantics in all key surfaces.
- logging formatter/context does not leak secrets.

Run appropriate backend/frontend suites, Ruff, type checks, and `git diff --check`.

## 7. DEVELOPMENT writes allowed in this phase

Allowed:
- supported RAG generation rebuild required by the E5 compatibility change.
- normal AI conversation rows if needed for live verification.

Not allowed:
- ServiceNow mutation.
- DB reset/recreation.

## Final report

Return:
- exact HEAD and origin/main;
- summary of each correction;
- new active RAG generation;
- test results;
- confirmation that ServiceNow remained GET-only;
- confirmation Phase 16 was not started.

End exactly:

`CLOUDVISION PHASE 15.1 COMPLETE — READY FOR NARROW CODEX REVIEW`
