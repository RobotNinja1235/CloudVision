# CloudVision — PHASE_10_IMPLEMENTATION.md
## Phase 10 — Incremental Search Index and RAG Foundation
### Implementation guidance

`PHASE_10_PROMPT.md`, `PROJECT_SPEC.md`, `PHASES.md`, current repository code,
current SQLAlchemy models, and current Alembic history are authoritative.

This file recommends an implementation shape. Adapt names to the repository
instead of forcing a parallel architecture.

---

# 1. Architectural separation

Keep these layers separate:

```text
Canonical source rows
        ↓
Searchable document builders
        ↓
Freshness/index state
        ↓
EmbeddingBackend
        ↓
Vector persistence
        ↓
Generation publication
        ↓
Retrieval
```

Do not let pgvector become the authoritative data store.

Do not let `EmbeddingBackend` know ServiceNow ORM details.

Do not let document builders know HTTP/provider details.

Do not let retrieval query inactive/building generations.

---

# 2. Suggested module structure

Use repository conventions first.

A reasonable shape may look like:

```text
backend/app/services/search/
├── documents.py
├── hashing.py
├── builders/
│   ├── change_request.py
│   ├── incident.py
│   ├── problem.py
│   ├── request_item.py
│   └── whatsapp.py
├── embedding.py
├── generations.py
├── freshness.py
├── indexing.py
├── reconciliation.py
├── retrieval.py
└── locks.py
```

Jobs may live under the existing jobs package:

```text
build_search_index.py
refresh_search_index.py
reconcile_search_index.py
```

Do not build one oversized `rag_service.py`.

---

# 3. SearchableDocument value object

Consider a pure value object equivalent to:

```python
SearchableDocument(
    source_kind=...,
    source_table=...,
    source_identity=...,
    source_version=...,
    projection_version=...,
    document_version=...,
    text=...,
    document_hash=...,
    metadata=...,
)
```

Keep ORM persistence separate from the pure builder output.

This makes hashing/builders independently testable.

---

# 4. Source identity

For ServiceNow:

```text
(source_table, sys_id)
```

is the safe canonical identity.

`number` is useful provenance/display metadata but should not replace the stable
identity.

For WhatsApp:

use the accepted Phase 09 conversation/projection identity plus selected
import/parser/fingerprint provenance.

Do not collapse WhatsApp identity to only canonical message fingerprint.

---

# 5. Builder normalization

Use one shared normalization utility for:

- Unicode NFC
- whitespace normalization
- line ending normalization
- deterministic field ordering
- deterministic omission of empty values

Avoid locale-dependent behavior.

A document version constant should change when semantic construction rules change.

Example:

```text
search-change-v1
search-incident-v1
search-problem-v1
search-ritm-v1
search-whatsapp-conversation-v1
```

Exact names are implementation decisions.

---

# 6. Per-table fields

Inspect actual accepted ORM fields before finalizing.

Prefer source fields that a human would search.

For `change_request`, likely useful fields include accepted human-readable
versions of:

- number
- short_description
- description
- implementation_plan
- state/display state
- type
- assignment/team display data where available
- business service display data where available
- `change_type_db` as derived metadata where useful

For `incident`:

- number
- short_description
- description
- state/display state
- priority where useful
- assignment/team display data
- business service/customer display data where actually available

For `problem`:

- number
- short_description
- description
- state/display state
- team/service display data where available

For `sc_req_item`:

- number
- short_description
- description
- state/display state
- assignment/team/service/request context that exists in the accepted schema

Do not invent columns.

Do not blindly include every field.

---

# 7. Metadata vs searchable text

Some fields may be better as metadata filters rather than embedded text.

Examples:

- source table
- state
- timestamps
- team identity
- service identity
- change type
- record number

It is acceptable to include some human-readable metadata in text as well, but
keep the distinction explicit.

This will help Phase 11 combine vector search with exact filters.

---

# 8. Hashing

Recommended:

```text
SHA-256(
    document_semantic_version
    +
    normalized semantic text
)
```

or an equivalent versioned deterministic contract.

Do not hash:

- ORM repr
- database PK
- `indexed_at`
- current generation id
- incidental JSON ordering

If metadata changes retrieval meaning without appearing in text, either include
that metadata in the semantic hash input or version it separately.

Document the decision.

---

# 9. Freshness persistence

Persist enough per-source/per-generation state to answer:

```text
Has this exact current searchable representation been successfully indexed
into this compatible generation?
```

Useful stored facts:

- source identity
- source `sys_updated_on` / source version
- document hash
- document semantic version
- generation id
- status
- indexed_at
- failure category
- current/superseded semantics

Avoid a single global indexing watermark.

---

# 10. Database shape

A compact schema might use concepts like:

```text
search_index_generations
search_documents
search_chunks
```

with vector column(s) on chunk rows, plus attempt/failure fields where useful.

Another valid shape may separate embeddings from chunks.

Choose based on the actual repository.

Prefer fewer tables if constraints remain clear.

Key idea:

- one generation describes one compatible vector space
- documents describe source identity/current semantic state in that generation
- chunks are the retrievable units

---

# 11. pgvector dimension strategy

Because final E5 dimension is not yet known, inspect how the installed pgvector
SQLAlchemy type behaves.

Do not blindly declare:

```python
Vector(1024)
```

or any guessed company dimension.

A valid design may use pgvector's flexible `vector` type plus explicit persisted
dimension and compatibility-scoped indexes, if supported cleanly.

If PostgreSQL indexes require fixed dimension, design generation/model-scoped
storage without assuming the final company dimension.

Tests must prove the chosen approach.

---

# 12. Generation compatibility key

Consider a deterministic compatibility identity built from:

- backend type
- embedding model
- model/service version
- vector dimension
- document/index semantic version
- chunk semantic version

This identity may be stored or derived.

Retrieval should resolve one active generation whose compatibility matches the
configured EmbeddingBackend.

---

# 13. Generation DB constraints

Prefer database enforcement such as:

- partial unique index for active generation within a retrieval namespace
- check/lifecycle validation where practical
- unique `(generation_id, source_kind, source_table, source_identity)`
- unique `(document_id, chunk_index)`
- generation status restrictions on activation path

Some lifecycle rules may require transactional service checks rather than pure
CHECK constraints.

Test both application behavior and constraints.

---

# 14. Generation build

Recommended flow:

```text
acquire rebuild lock
capture frozen source boundary
create generation(status=building)
enumerate eligible source projection at boundary
build/embed/persist representations
run forward reconciliation
run reverse reconciliation inside generation scope
verify completeness
mark complete
atomically activate
release lock
```

If any required step fails:

```text
generation = failed
previous active generation remains active
```

Do not automatically activate based only on row counts unless those counts are
tied to the exact frozen boundary.

---

# 15. Incremental update in active generation

Recommended per-record flow:

```text
load active generation
load current source
load current successful representation

if no representation:
    build + embed + publish

elif source version not newer:
    skip

else:
    rebuild document
    compare hash

    if same hash:
        update observed source version
        skip embedding

    else:
        build replacement chunks
        embed replacement
        publish replacement transactionally
```

The previous representation remains current until the replacement transaction
commits.

---

# 16. Multi-chunk publication

For multi-chunk documents:

- create deterministic chunk identities
- embed all chunks before publication where possible
- validate all vectors
- write/publish in one transaction
- only then stale old chunks

If any chunk fails before publication, old representation remains current.

---

# 17. EmbeddingBackend response validation

Validate before persistence:

- result count equals input count
- vector values are numeric
- values are finite
- dimension is positive
- all vectors in the batch have identical dimension
- dimension matches generation compatibility
- model identity matches configured/expected compatibility
- no empty vector

Convert provider/backend failures to safe internal categories.

Do not store raw traceback/provider body in generic failure fields.

---

# 18. Deterministic fake backend

A test backend may:

1. SHA-256 the input
2. deterministically expand bytes
3. map them to finite floats
4. output a configured test dimension

The point is determinism, not quality.

Expose counters/hooks so tests can prove:

- no embedding call on non-semantic update
- retries happen
- expected batch sizes

---

# 19. Reconciliation forward query

Prefer DB-driven inventory.

Conceptually:

```text
eligible current sources
LEFT JOIN compatible successful current index states
WHERE compatible state missing
```

For source-specific builders, keep source enumeration explicit instead of
constructing fragile polymorphic raw SQL.

---

# 20. Reconciliation reverse query

Conceptually:

```text
current indexed source identities
MINUS
current eligible source identities
```

Then stale/tombstone those representations in the active generation.

This is essential for WhatsApp projection changes and eligibility loss.

Do not depend solely on sync events to discover removals.

---

# 21. WhatsApp indexing

Use only the accepted Phase 09 selected current projection.

A searchable unit should usually be conversation-level or another Phase 09
projection-level unit, not each duplicate occurrence.

Preserve enough provenance to return:

- conversation/projection id
- selected source import id
- parser/fingerprint version
- related ServiceNow links where useful as metadata

When projection selection changes, reconciliation must remove old active units.

---

# 22. Sync hook design

Immediate refresh after sync is an optimization.

Reconciliation is the correctness mechanism.

A good design can:

- collect changed source identities after successful page/table commit
- run targeted refresh outside the source transaction
- rely on later reconciliation for missed work

Do not store correctness-critical work only in memory.

If a persistent pending queue is needed, keep it simple and DB-backed.

---

# 23. Locking

Use existing advisory-lock helpers/patterns if possible.

Use distinct deterministic keys for:

```text
search incremental refresh
search reconciliation
search generation rebuild
search activation
```

Avoid accidental collisions with:

- Phase 05 sync locks
- Phase 07 classification/backfill locks
- Phase 09 correlation publication lock

Consider a common lock namespace utility if one already exists.

---

# 24. Retrieval query

Low-level retrieval should:

1. resolve active generation
2. verify backend compatibility
3. embed query
4. run top-k pgvector similarity query only in active generation
5. exclude stale/inactive rows
6. apply metadata filters where supported
7. use deterministic secondary ordering
8. return provenance

Do not automatically call an LLM with retrieved results.

---

# 25. Similarity metric

Choose one metric supported by the embedding backend contract and pgvector.

Document it.

Do not switch metrics silently across generations.

The fake backend's retrieval tests only prove plumbing, not semantic quality.

---

# 26. Status API/job

A read-only local status endpoint/service can expose safe metadata such as:

```text
active_generation
compatibility_key
dimension
generation_status
documents_current
pending
failed
stale
last_refresh
last_reconciliation
```

Do not expose raw document text or embeddings in general status endpoints.

---

# 27. CLI behavior

Mutation CLIs should follow accepted project patterns:

```text
--dry-run
--confirm
```

Dry-run should enumerate/count planned work without mutating index state.

Avoid calling a real external embedding backend during dry-run unless explicitly
required and documented.

---

# 28. Migration workflow

Expected new Alembic migration after `0010`.

Before writing it:

- inspect actual ORM metadata
- inspect pgvector extension setup
- inspect naming conventions

After writing:

```text
upgrade
integration tests
downgrade/re-upgrade if expected
autogenerate
verify empty drift
regenerate DATA_DICTIONARY
update DATABASE_MODEL
```

Never manually invent generated dictionary rows.

---

# 29. Tests should prove behavior

Prefer tests that verify persisted outcomes and retrieval visibility.

Weak test:

```text
mock.assert_called_once()
```

Stronger test:

```text
source changes non-semantically
refresh runs
embedding backend call count stays unchanged
source freshness metadata advances
retrieval still returns the same current representation
```

Use this style for critical invariants.

---

# 30. Important race tests

At least integration-test:

### Two activations

Two workers attempt activation.
Only one succeeds / only one active generation exists.

### Rebuild + query

While B is building, retrieval continues from A.

### Failed replacement

New embedding fails.
Old document remains current/retrievable.

### Source change near cutover

A record changes around the frozen-boundary activation sequence.
The active generation must not claim a boundary it does not contain.

---

# 31. ServiceNow transaction test

Explicitly prove:

```text
source upsert commits
embedding backend fails
source row remains committed
watermark behavior remains Phase 05-correct
index state is failed/pending
```

This is one of Phase 10's most important integration tests.

---

# 32. Phase boundaries

Do NOT implement any of these:

- `/chat`
- AI Home UI
- Hebrew assistant prompt
- conversation history
- assistant citations formatting
- LLM-based answer generation
- assistant model selection
- Grafana search
- DCI ingestion

Phase 10 ends at retrieval foundation.

---

# 33. Documentation end state

At completion, docs should make it obvious that:

- source DB is authoritative
- index is derived
- freshness is per source representation
- timestamp only triggers re-check
- hash decides embedding
- failed index work retries
- reconciliation is bidirectional
- active generation is atomic
- incompatible vectors never mix
- final company E5 cutover is a controlled rebuild in Phase 25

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
