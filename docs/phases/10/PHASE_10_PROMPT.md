# CloudVision — PHASE_10_PROMPT.md
## Phase 10 — Incremental Search Index and RAG Foundation

This phase implements the search/index foundation that keeps CloudVision's operational knowledge current while the underlying ServiceNow database continues to change.

The following are FINAL and must be treated as source of truth:

- Phase 01
- Phase 01 AI Gateway Amendment
- Phase 02–09
- Phase 07 LiteLLM Amendment
- Incremental RAG Architecture Amendment
- `PROJECT_SPEC.md`
- `PHASES.md`
- `DATABASE_MODEL.md`
- `DATA_DICTIONARY.md`
- `docs/architecture/AI_DEPLOYMENT_PROFILES.md`

Claude Code is the primary implementer.
Codex is the independent read-only reviewer.

Implement ONLY Phase 10.

Do NOT start Phase 11.
Do NOT implement the AI Home/chat assistant.
Do NOT implement Grafana/DCI.
Do NOT perform Phase 25 company cutover.

---

# 1. Objective

Implement CloudVision's incrementally maintained searchable knowledge layer.

The runtime model is:

```text
ServiceNow sync
    ↓
authoritative PostgreSQL source rows
    ↓
deterministic searchable documents
    ↓
freshness / compatibility decision
    ↓
EmbeddingBackend
    ↓
pgvector
    ↓
active compatible index generation
    ↓
low-level retrieval with provenance
```

Important:

- The LLM is NOT trained on CloudVision data.
- ServiceNow changes do NOT update model weights.
- The searchable/indexed projection is what changes.
- PostgreSQL canonical source data remains authoritative.

---

# 2. Supported sources

Phase 10 must support searchable representations for all four accepted ServiceNow tables:

- `change_request`
- `incident`
- `problem`
- `sc_req_item`

It must also support WhatsApp-derived searchable knowledge based on the accepted Phase 09 projection.

For WhatsApp:

- index only the selected successful current-version projection
- preserve parser/fingerprint/import semantics
- preserve occurrence-aware grouping
- preserve accepted correlations/provenance
- do not blindly index all historical exports or duplicate occurrences
- when the selected/current projection changes, old orphaned searchable representations must stop being retrievable

---

# 3. Searchable document abstraction

Introduce a deterministic searchable-document model.

Each document must carry stable provenance equivalent to:

- source kind
- source table/type
- source record/projection identity
- source semantic/projection version
- document semantic version
- normalized searchable text
- document hash

For ServiceNow, identity is table-scoped.

Never assume that `sys_id` or `number` is globally unique across ServiceNow tables.

Do not serialize raw ORM objects or raw source JSON as the searchable document.

---

# 4. Explicit document builders

Implement deterministic builders for:

- `change_request`
- `incident`
- `problem`
- `sc_req_item`
- Phase 09 WhatsApp conversation/projection

Each builder must define exactly which fields contribute to searchable text.

Use useful human-readable operational content.

Do not include opaque sys_ids in searchable text merely because they exist.

Do not embed secrets, credentials, URLs with secret material, auth tokens, database passwords, or unrelated runtime configuration.

Builder behavior must be deterministic and versioned.

---

# 5. Freshness is per record, never global

Do NOT implement:

```text
last_model_learned_at
```

or one global AI/search watermark.

A source representation needs indexing when there is no successful compatible indexed representation for its current searchable form.

This must catch:

- newly created records
- old records never indexed
- late/replayed imports
- records skipped by previous failed indexing
- records that require rebuild because embedding/index/document compatibility changed

`sys_created_on` is useful provenance, but it is not authoritative for deciding whether a record exists in the index.

---

# 6. Updated record algorithm

A newer `sys_updated_on` means:

```text
re-examine the source record
```

It does NOT automatically mean:

```text
call the embedding backend
```

Required two-stage algorithm:

```text
1. source sys_updated_on advanced
2. rebuild deterministic searchable document
3. calculate document hash

if hash changed:
    embed and publish replacement

if hash unchanged:
    do NOT embed
    record the newer source version/freshness
```

This is a critical invariant.

A non-semantic ServiceNow update must not cause repeated embedding calls every 30 minutes.

---

# 7. Document hash

Hash normalized semantic searchable content, not incidental ORM representation.

Required behavior:

```text
same semantic document
→ same hash

meaningful searchable-content change
→ different hash

non-searchable field change
→ same hash
```

The hash algorithm/version must be explicit and deterministic.

---

# 8. EmbeddingBackend

Implement the Phase 01 `EmbeddingBackend` contract.

Keep it completely separate from `LLMGateway`.

The intended company target remains:

```text
Multilingual-e5-Large-Instruct
```

Do NOT hard-code its vector dimension.

The backend/response contract must expose enough metadata to validate/persist:

- embedding model identifier
- model/service version where available
- embedding dimension
- compatibility identity

Automated tests must not depend on company infrastructure.

Provide a deterministic fake/test embedding backend.

It may generate vectors from a hash or another deterministic mechanism, but it must be clearly non-semantic and must not be used to claim retrieval quality.

---

# 9. Dimension discovery

Never guess the real dimension of the company E5 model.

The dimension must come from:

- configured backend metadata
- controlled backend discovery
- or actual embedding response contract

If the real company dimension is not available yet, keep it configurable/discoverable.

Phase 25 will validate the final company value.

---

# 10. pgvector persistence

Store vectors using PostgreSQL + pgvector.

The schema must prevent incompatible embedding spaces from being mixed in one retrieval path.

Compatibility must account for at least:

- embedding backend/model
- model/service version where available
- embedding dimension
- document/index semantic version

Never calculate similarity across incompatible vector spaces.

Choose the simplest schema that satisfies this invariant.

Do not create speculative complexity.

---

# 11. Index generations

Implement explicit index generations.

Lifecycle must support repository-equivalent states such as:

- `building`
- `complete`
- `active`
- `superseded`
- `failed`

Required behavior:

```text
Generation A = active

Generation B = building

retrieval continues using A

B becomes complete only after completeness is proven

activation of B is atomic

A becomes superseded / rollback candidate
```

An incomplete generation must NEVER become active.

Retrieval must bind to exactly one active compatible generation.

Do not retrieve from both active and building generations.

---

# 12. Frozen rebuild boundary

A full rebuild must have an immutable source boundary.

Do not build against a moving database indefinitely and then declare the generation complete.

The exact boundary should use repository-appropriate facts, for example:

ServiceNow:
- per-table committed upper source timestamp / watermark / snapshot fact

WhatsApp:
- selected import/projection identity captured at build start

Completeness must be proven against that frozen boundary.

Changes after the boundary are handled through incremental refresh/reconciliation.

---

# 13. Atomic activation

Generation activation must be one atomic database transaction from the application's perspective.

Two rebuilds must not both activate concurrently.

A failed activation must leave the previous active generation usable.

Where practical, retain the previous completed compatible generation for rollback.

---

# 14. Atomic document replacement

For updates inside an active generation, do not delete the previous good representation before the replacement is ready.

Required semantics:

```text
build replacement
→ embed replacement
→ persist replacement
→ atomically publish replacement
→ old representation becomes stale/superseded
```

If a multi-chunk replacement fails halfway, retrieval must not see:

- a mix of old + new chunks
- a temporary gap
- partial replacement

Retries must converge idempotently.

---

# 15. Chunking

If chunking is needed:

- deterministic
- versioned
- stable chunk identity
- stable chunk order
- chunk hash
- chunking semantic version

Changing chunking semantics must require controlled rebuild/reindex.

For short structured records, one document/one chunk is acceptable and may be preferable.

Do not add arbitrary chunk overlap without evidence/tests.

---

# 16. Index state

Persist enough state to distinguish at least:

- pending
- processing where useful
- succeeded/current
- failed
- stale/inactive where appropriate

A failed embedding must remain visible and retryable.

A failed record must never be marked current.

---

# 17. Failure isolation

Successful ServiceNow synchronization must never be rolled back because Phase 10 fails.

These failures must NOT affect the authoritative source commit:

- document construction failure
- embedding backend outage
- invalid embedding response
- pgvector persistence failure
- index publication failure
- reconciliation failure

Required flow:

```text
ServiceNow sync commits
        ↓
source DB is current
        ↓
indexing occurs independently
```

If indexing fails:

- source remains committed
- index state becomes pending/failed
- later reconciliation retries it

No global state may advance in a way that permanently skips failed records.

---

# 18. Partial ServiceNow sync safety

Respect Phase 05 per-table sync isolation.

Example:

```text
change_request ✅
incident ❌
problem ✅
```

Phase 10 must not declare incident current simply because other tables succeeded.

Freshness is source/record/table based.

---

# 19. Bidirectional reconciliation

Implement reconciliation in both directions.

## Direction A — missing/stale index

```text
current eligible source representation exists
+
no compatible successful indexed representation exists
→ build / retry
```

## Direction B — orphaned/stale searchable representation

```text
active indexed representation exists
+
it no longer belongs to the accepted/current source projection
→ stale/tombstone/remove from active retrieval
```

Direction B is mandatory.

It must catch at least:

- deselected WhatsApp projection
- superseded document/chunks
- source eligibility loss
- hash-mismatched stale leftovers
- repository-defined source disappearance semantics

An index that only grows is not acceptable.

---

# 20. ServiceNow deletion/disappearance

Inspect the accepted Phase 03–05 source behavior before implementing deletion semantics.

Do not invent hard-delete behavior that contradicts the canonical mirror.

Whatever the canonical layer considers no longer eligible/current must eventually stop being retrievable.

Document the rule used.

---

# 21. Initial build

Provide an explicit initial index build/backfill CLI or job.

It should support:

- dry-run
- explicit confirmation before mutation
- deterministic source selection
- useful counts
- safe retry/resume where practical
- failure reporting

Do not run a full rebuild automatically during startup.

---

# 22. Incremental refresh

Provide an explicit incremental refresh path.

It must efficiently identify:

- new
- stale
- unchanged
- pending/failed
- incompatible-version records

Unchanged semantic documents must not be repeatedly embedded.

---

# 23. Integration with 30-minute sync

Integrate with the existing ServiceNow synchronization architecture.

Preferred model:

```text
source sync commit
        ↓
identify affected source identities
        ↓
refresh those index candidates
```

But correctness must not rely solely on an in-memory affected-record list.

Reconciliation remains the correctness backstop.

Do not make embedding calls inside the ServiceNow source transaction.

---

# 24. Concurrency

Handle:

- two incremental refresh jobs
- scheduled refresh overlapping manual refresh
- rebuild overlapping incremental refresh
- reconciliation overlapping rebuild
- generation activation race
- failed-work retry collision

Use deterministic PostgreSQL advisory locking or equivalent accepted DB-backed coordination.

Do not rely only on process-local Python locks.

Lock namespaces/keys must not collide with Phase 05 sync or Phase 07 classification locks.

Database constraints remain the final correctness layer.

---

# 25. Retrieval foundation only

Implement only low-level retrieval needed to prove the index.

Conceptually:

```text
query text
→ query embedding
→ resolve active compatible generation
→ top-k vector search
→ source provenance
```

Do NOT implement:

- AI Home page
- chat API
- conversation memory
- Hebrew response generation
- Phase 11 prompt assembly
- `gpt-oss--120b` assistant call

Phase 10 retrieval is infrastructure only.

---

# 26. Structured vs semantic questions

Preserve this architecture rule:

```text
counts / averages / groupings / exact time filters
→ SQL / deterministic application logic

semantic textual relevance
→ embeddings / vector retrieval
```

Phase 11 will combine both.

---

# 27. Retrieval provenance

Every retrieval result must expose enough source provenance for Phase 11 citations later.

ServiceNow:

- table
- sys_id
- number where available

WhatsApp:

- conversation/projection identity
- selected import/version provenance as appropriate

Do not expose only an opaque internal vector-row ID.

---

# 28. Security boundary

Embedding inputs may contain company operational data.

`EmbeddingBackend` has its own security boundary and must not inherit assumptions from `LLMGateway`.

Do not send real company embedding content to an unapproved public/external service.

No searchable document may include:

- LLM API keys
- embedding credentials
- DB passwords
- gateway secret-path values
- auth headers/tokens
- secret environment values

Do not log full source text in generic indexing errors/status.

---

# 29. Phase 07 separation

Phase 07:

```text
classifier semantic input
→ input_fingerprint
→ classification
```

Phase 10:

```text
searchable document
→ document hash
→ embedding/index
```

These are separate derived projections.

Do not rerun classification simply because indexing occurs.

Do not use embeddings to replace the Phase 07 classifier.

---

# 30. Database migration

Phase 10 is expected to introduce the search/index persistence schema.

Before designing it:

- inspect current SQLAlchemy models
- inspect migrations through current head `0010`
- inspect `DATABASE_MODEL.md`
- inspect pgvector setup

Use the minimum schema needed for the accepted architecture.

Concepts may include repository-equivalent models for:

- index generations
- searchable document/source state
- chunks
- embeddings
- indexing attempts/status

Do not automatically create one table for every concept.

Use PostgreSQL constraints/indexes where they enforce invariants better than Python.

After implementation:

- Alembic upgrade succeeds
- downgrade/re-upgrade works where project policy expects it
- autogenerate/drift is empty
- `DATA_DICTIONARY.md` is regenerated from SQLAlchemy models
- `DATABASE_MODEL.md` reflects the actual implemented schema

---

# 31. Database invariants

Where practical, enforce at DB level:

- only one active generation per retrieval namespace
- incomplete generation cannot become active
- source identity uniqueness within generation
- chunk identity uniqueness
- no duplicate current representation
- compatibility/dimension invariants
- deterministic publication

Do not depend solely on application code.

---

# 32. Required test backend

Automated tests must not require the real company embedding service.

Provide a deterministic fake/test `EmbeddingBackend`.

Use it to test:

- vector dimension
- compatibility
- deterministic indexing
- generation isolation
- retrieval plumbing
- retry behavior

Do not claim semantic relevance quality from fake vectors.

---

# 33. Required test scenarios

At minimum test all of the following.

## A. Initial build

Existing canonical rows are indexed exactly once and are retrievable.

## B. New ServiceNow record

New record → sync → refresh → searchable.

## C. Searchable field update

Indexed record → searchable content changes → sync → refresh → old active representation replaced → new representation retrievable.

## D. Non-semantic update

`sys_updated_on` changes but document hash is identical → no embedding call.

## E. Failed embedding

Source commit succeeds → embedding fails → source remains current → index state failed/pending → later retry succeeds.

## F. Partial table failure

One ServiceNow table fails → other successful tables may refresh → failed table is not falsely marked current.

## G. Missed previous run

Old `sys_created_on` + no compatible index state → reconciliation indexes it.

## H. Duplicate refresh

Same refresh twice → no duplicate current documents/chunks/vectors.

## I. Concurrent refresh

Conflicting refresh runs are serialized/rejected safely.

## J. Model/version change

Same text + embedding compatibility changed → old vectors are not mixed → rebuild required.

## K. Dimension change

Incompatible dimensions never enter one retrieval space.

## L. Generation build

A active + B building → retrieval still uses A.

## M. Generation activation

B complete → atomic activation → retrieval uses B.

## N. Incomplete generation

B partial/failed → cannot become active.

## O. Rollback

Where supported, rollback returns retrieval to a previous compatible completed generation.

## P. WhatsApp current projection

Only the selected current Phase 09 projection is indexed; historical overlap does not inflate active results.

## Q. WhatsApp projection replacement

Selection changes → previous projection becomes stale/not retrievable.

## R. Chunk version change

If chunking exists, semantic-version change requires controlled rebuild.

## S. Provenance

Retrieved ServiceNow result contains correct table/source identity.

## T. ServiceNow GET-only

Phase 10 introduces no ServiceNow write path.

---

# 34. Additional freshness tests from Phase 24 contract

Also cover the underlying mechanics needed for the accepted Phase 24 E2E scenarios:

- failed multi-chunk replacement leaves previous representation intact
- concurrent generation activation cannot produce two active generations
- source change around activation boundary cannot create a generation that falsely claims completeness
- eligibility loss is detected through membership reconciliation, not only `sys_updated_on`

---

# 35. Observability

Provide safe indexing status/metrics such as:

- active generation
- generation status
- generation compatibility/model metadata
- indexed/current count
- pending count
- failed count
- stale count
- skipped-unchanged count
- embedded count
- reconciliation repair count
- rebuild progress

Do not expose:

- raw source text
- vector values
- secrets
- auth headers
- private gateway paths

---

# 36. No startup work

Application import/startup/base health must NOT:

- scan all source rows
- call EmbeddingBackend
- build vectors
- reconcile index
- activate generations

Indexing must be explicit job/CLI/background work.

---

# 37. Documentation

Update relevant repository documentation with:

- searchable document model
- per-table included fields
- freshness algorithm
- hash semantics
- source authority vs derived index
- failure isolation
- reconciliation
- generation lifecycle
- activation/rollback
- embedding compatibility
- initial build command
- incremental refresh command
- rebuild procedure
- operational troubleshooting
- Phase 25 final E5 re-embedding path

Do not call this model training.

---

# 38. Claude + Codex workflow

After implementation and normal tests:

Run a read-only Codex normal review:

```text
/codex:review --background
```

Evaluate each finding as:

- valid → fix
- already covered → prove
- out of Phase → defer explicitly
- incorrect → explain

Then run read-only adversarial review:

```text
/codex:adversarial-review --background
```

Focus on:

- missed ServiceNow changes
- false freshness
- accidental global watermark
- duplicate vectors
- stale active vectors
- orphan WhatsApp vectors
- non-idempotent retry
- half-built generation activation
- active generation race
- rebuild against moving DB
- embedding model/version mixing
- dimension mixing
- incorrect document hash
- unnecessary re-embedding
- provenance loss
- source text/secret leakage
- embedding inside source transaction
- Phase 11 leakage
- weak tests that only prove mocks instead of behavior

Codex remains read-only.

Fix valid findings and rerun affected tests.

---

# 39. Mutation testing

Perform targeted mutation tests on critical invariants where practical.

Try mutations equivalent to:

- every `sys_updated_on` triggers embedding
- old record without index state is skipped
- failed embedding is marked current
- incomplete generation can activate
- retrieval reads building generation
- compatibility checks are removed
- orphan reconciliation is disabled
- duplicate current representation is allowed
- indexing failure rolls back ServiceNow source commit

Critical mutations must be caught by tests.

---

# 40. Full verification

Run and report exact counts for:

- focused Phase 10 unit tests
- PostgreSQL/pgvector integration tests
- relevant ServiceNow sync tests
- WhatsApp Phase 08/09 regression tests
- Phase 07 regression tests
- full backend suite
- Ruff check
- Ruff format check
- frontend tests/build
- Alembic upgrade
- Alembic drift/autogenerate
- migration downgrade/re-upgrade where repository policy supports it
- `DATA_DICTIONARY.md` regeneration
- `DATABASE_MODEL.md` consistency

---

# 41. Git

Base implementation on accepted repository commit:

```text
74381dd
```

or a later accepted commit if repository history has advanced.

Work from the Linux-native WSL repository.

Commit only after:

- implementation
- tests
- Codex normal review
- Codex adversarial review
- fixes
- final verification

Do not commit:

- `.env` secrets
- `~/.codex`
- `~/.claude`
- auth files
- virtual environment internals
- `node_modules`

---

# 42. Completion report

Return exactly:

# Phase 10 Incremental Search Index and RAG Foundation — FINAL REPORT

## Architecture
- authoritative source:
- searchable document model:
- embedding abstraction:
- pgvector storage:
- active generation model:
- global AI-learning watermark used: NO
- Phase 11 work introduced: NO

## Database
- migrations:
- new tables:
- important constraints:
- pgvector strategy:
- Alembic head:
- drift:
- DATA_DICTIONARY:
- DATABASE_MODEL:

## Searchable documents

### change_request
- fields:
- document semantic version:
- hash semantics:

### incident
- fields:
- document semantic version:
- hash semantics:

### problem
- fields:
- document semantic version:
- hash semantics:

### sc_req_item
- fields:
- document semantic version:
- hash semantics:

### WhatsApp
- selected projection:
- searchable representation:
- duplicate handling:
- stale/orphan handling:

## Freshness
- new record:
- updated record:
- non-semantic update:
- old record never indexed:
- failed index retry:
- partial table safety:
- forward reconciliation:
- reverse reconciliation:
- eligibility loss:

## Embeddings
- backend interface:
- test backend:
- company target:
- dimension discovery:
- model/version provenance:
- compatibility identity:
- incompatible vector mixing prevented:

## Generations
- lifecycle:
- frozen boundary:
- build behavior:
- active generation:
- atomic activation:
- incomplete activation prevented:
- rollback:
- concurrent rebuild/activation:

## Sync integration
- 30-minute sync integration:
- source transaction isolation:
- embedding after commit:
- concurrency protection:
- ServiceNow GET-only:

## Retrieval foundation
- active-generation-only:
- top-k:
- provenance:
- deterministic tie-breaking:
- conversational assistant introduced: NO

## Failure isolation
- embedding outage:
- invalid embedding response:
- pgvector failure:
- publication failure:
- retry:
- source DB authority preserved:

## Observability
- status/metrics:
- source text exposed: NO
- secrets exposed: NO

## Tests
- focused Phase 10:
- PostgreSQL/pgvector:
- ServiceNow:
- WhatsApp:
- Phase 07 regression:
- backend total:
- frontend:
- Ruff:
- Alembic:
- mutation testing:

## Codex review

### Normal
- job:
- findings:
- valid findings fixed:
- rejected/deferred:

### Adversarial
- job:
- findings:
- valid findings fixed:
- remaining risks:

## Repository
- base commit:
- final commit:
- pushed:
- clean:

## Final
- Phase 10: FINAL / NOT FINAL
- Phase 11 AI Home readiness: YES / NO
- blockers:

Do NOT start Phase 11.

Stop after this report.
