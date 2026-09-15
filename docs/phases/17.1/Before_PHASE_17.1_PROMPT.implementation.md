# CLOUDVISION — BEFORE PHASE 17.1 DEEP REVIEW IMPLEMENTATION CONTRACT
## Binding methodology for Codex to understand the entire system and rewrite the Phase 17.1 planning package

---

# 1. PURPOSE

This contract governs a pre-implementation Codex task.

Codex must deeply understand CloudVision, measure its current architecture/resource use, identify safe efficiency opportunities, protect AI knowledge and future phases, and then rewrite the two Phase 17.1 planning documents.

This task is NOT Phase 17.1 implementation.

The only repository files Codex may modify are:

```text
docs/phases/17.1/PHASE_17.1_PROMPT.implementation.md
docs/phases/17.1/PHASE_17.1_PROMPT.prompt.md
```

No commit.
No push.

---

# 2. CLOUDVISION ARCHITECTURAL MODEL

Codex must reason about CloudVision as a layered operational intelligence platform.

## 2.1 Source layer

Primary authoritative sources:

```text
ServiceNow
WhatsApp export
Grafana/DCI
CloudVision-owned local knowledge
```

ServiceNow is permanently read-only.

## 2.2 Persistence layer

PostgreSQL/pgvector stores:

- ServiceNow mirrors;
- WhatsApp canonical source facts;
- import occurrences/provenance;
- identity/correlation structures;
- derived operational metrics;
- local-owned knowledge;
- AI sessions;
- search documents;
- vector/search generations;
- sync state.

## 2.3 Synchronization layer

ServiceNow synchronization has accepted cursor, watermark, atomicity and source-publication contracts.

WhatsApp ingestion has accepted canonical/provenance/current-projection contracts.

## 2.4 Search/RAG layer

Search uses isolated generations, provenance, revisions/freshness, completeness proof and atomic activation.

Embedding compatibility is not disposable optimization state.

## 2.5 AI layer

Assistant/classifier currently use qwen3:8b via Ollama.

Embeddings use multilingual E5 large instruct through an OpenAI-compatible endpoint.

## 2.6 Product layer

React/TypeScript Hebrew RTL UI provides analytics, AI, Big Project and knowledge experiences, with future DCI/Grafana/organization phases.

---

# 3. REVIEW AUTHORITY ORDER

When documents conflict, use:

```text
1. current working code
2. latest accepted amendment/remediation contracts
3. latest accepted review reports
4. current PHASES.md / PROJECT_SPEC.md
5. historical phase documents
```

A historical phase document may describe a schema or behavior that was intentionally replaced later.

Do not resurrect superseded behavior.

---

# 4. REPOSITORY-SCAN REQUIREMENT

Codex must scan the entire repository rather than only known modules.

Required coverage:

```text
backend/app
backend/alembic
backend/tests
frontend/src
frontend/tests
scripts
docs
Docker/Compose
package manifests
Python dependency manifests
operator/job entrypoints
visual references
```

Use static analysis, import/reference search, router registration and model discovery.

---

# 5. DATABASE DISCOVERY REQUIREMENT

Build the database model from actual current SQLAlchemy/Alembic state.

Cross-check with live read-only PostgreSQL catalog.

For every table determine:

```text
ownership
rows
bytes
indexes
FKs
writer
reader
RAG usage
future-phase use
retention
```

Do not rely exclusively on generated DATA_DICTIONARY if code/migrations have changed.

---

# 6. RESOURCE MEASUREMENT MODEL

Resource accounting must separate:

```text
CPU RAM
reclaimable file cache
GPU VRAM
DB shared memory
vector/index disk
model cache disk
Docker cache disk
repository disk
```

Docker Desktop headline memory is not enough.

---

# 7. E5 SAFETY MODEL

First seek savings from:

```text
duplicate process elimination
worker reduction
batch/concurrency limits
idle residency policy
reload/debug removal
cache duplication
unnecessary publication work
```

Do not authorize a model change as a “safe optimization”.

Any precision/runtime conversion must be benchmark-gated.

---

# 8. QWEN/OLLAMA SAFETY MODEL

Assistant and classifier may share a loaded qwen model if their distinction is application prompt/role based.

Confirm actual Ollama behavior.

Safe plans may reduce duplicate residency.

Model replacement is out of scope.

---

# 9. POSTGRESQL SAFETY MODEL

Review:

```text
shared_buffers
work_mem
maintenance_work_mem
autovacuum
connection count
SQLAlchemy pools
parallelism
```

Do not tune using arbitrary internet defaults.

Use measured workload.

File cache is reclaimable and should not be treated as equivalent to a leak.

---

# 10. SEARCH GENERATION RETENTION MODEL

Protected:

```text
active generation
required rollback generation(s)
generation audit metadata
canonical source facts
```

Potential retention candidate:

```text
older inactive rebuildable vector/document payloads
failed/incomplete generations outside a justified retention window
```

Only if accepted rollback and audit contracts remain intact.

---

# 11. DATA RETENTION MODEL

Default decisions:

## Canonical source facts
KEEP.

## Required provenance
KEEP.

## Correlation evidence
KEEP.

## Future-phase foundation
KEEP.

## Rebuildable stale derived data
Candidate only with safe rebuild and no live dependency.

## Logs/run history
May receive bounded retention after operational/audit needs are understood.

---

# 12. DEAD-CODE PROOF

To classify code as safe to remove, verify absence of:

```text
direct imports
dynamic imports
router registration
CLI/job registration
test-only intentional use
migration dependency
documentation/operator workflow
future-phase dependency
reflection/plugin loading
```

One `rg` result is insufficient.

---

# 13. DEPENDENCY-REMOVAL PROOF

Python/npm dependency may be removal candidate only when no:

```text
source import
dynamic import
build/config use
CLI script
test requirement
runtime plugin use
```

is present.

---

# 14. INDEX-REMOVAL PROOF

An index may be considered only after checking:

```text
uniqueness
FK support
query predicates/order
future phase
pg_stat usage
size
overlap with other indexes
```

`idx_scan=0` alone is not proof.

---

# 15. FUTURE-PHASE PROTECTION

Codex must read future phase descriptions before recommending any schema/module removal.

Anything intentionally reserved must be marked:

```text
FUTURE_PHASE_PROTECTED
```

and must not be placed in Phase 17.1 deletion work.

---

# 16. PHASE 17.1 EXISTING SCOPE

The rewritten planning package must preserve the full pre-existing Phase 17.1 product scope.

It already includes:

- AI background replacement;
- statistics team resolution;
- statistics visual standardization;
- shared sticky header;
- Big Project UX;
- Big Project source-message rendering;
- side-by-side source sections;
- `_chat.txt` auto-detection;
- WhatsApp noise filtering;
- WhatsApp schema simplification;
- `cloud_service_knowledge` investigation;
- DB utilization audit;
- AI/search coverage audit;
- CV-17-004;
- CV-17-005.

Efficiency findings are integrated into that scope; they do not replace it.

---

# 17. CV-17-004 CONTRACT

The rewritten Phase 17.1 must require page selection BEFORE heavy evidence response materialization.

Qualification may inspect lightweight source text/IDs.

Off-page full evidence DTOs must not be constructed.

Required regression proof:

```text
105 events × 5 evidence
limit=1
offset=100
```

must not construct all 525 full evidence objects.

Beyond-end page must construct zero full evidence payloads.

---

# 18. CV-17-005 CONTRACT

Distinguish:

```text
direct source visibility
from
progress/milestone classification
```

A WhatsApp message containing the canonical phrase may be visible even if routine.

Routine-only schedule/bridge/lifecycle text is not a progress milestone.

Substantive trailing operational content must not be suppressed by a boilerplate substring.

No LLM classifier.

---

# 19. MEMORY OPTIMIZATION DECISION CLASSES

Every reviewed optimization goes into exactly one:

```text
SAFE_TO_IMPLEMENT_IN_17.1
BENCHMARK_FIRST
FUTURE_PHASE_PROTECTED
DO_NOT_DO
```

This classification must appear in the rewritten Phase 17.1 pair.

---

# 20. SAFE_TO_IMPLEMENT_IN_17.1 STANDARD

Requires evidence that:

- behavior is unchanged;
- knowledge is unchanged;
- provenance is unchanged;
- future phases are unaffected;
- rollback remains possible;
- tests can prove the invariant;
- expected resource saving is real.

Examples may include:

```text
duplicate workers
excess DB pool capacity
no-op jobs
stale rebuildable generations
proven duplicate indexes
proven dead code/dependencies
cache cleanup tooling
full-dataset materialization before paging
```

only when confirmed.

---

# 21. BENCHMARK_FIRST STANDARD

Use for optimizations that can alter numerical model behavior or meaningful latency.

Examples:

```text
E5 quantization
FP16/BF16 conversion
ONNX/OpenVINO
different inference runtime
idle model unloading
aggressive DB memory reduction
```

The rewritten Phase 17.1 should define measurement/acceptance gates, not blindly authorize these.

---

# 22. AI NON-REGRESSION BENCHMARK

If any AI runtime optimization is included, require before/after checks for:

```text
top-1 document identity
top-5 overlap
retrieval provenance
Hebrew question retrieval
Change retrieval
WhatsApp retrieval
service/company retrieval
answer grounding
latency
RAM
VRAM
```

No “memory saved” acceptance if retrieval quality regresses.

---

# 23. VISUAL NON-REGRESSION

Efficiency cleanup must not alter accepted visuals.

Any frontend asset/code removal needs:

```text
build
tests
real route verification
visual parity
network asset check
```

The current Phase 17.1 visual requirements remain binding.

---

# 24. BACKGROUND WORK

Codex must find opportunities to avoid work when source revisions/signatures did not change.

Preferred principle:

```text
no source change
→ no downstream recomputation
→ no embedding calls
→ no heavy materialization
```

But freshness correctness must remain intact.

---

# 25. WHATSAPP MONITORED FILE

The Phase 17.1 `_chat.txt` architecture should support:

```text
mtime_ns
size
content hash
stable read
concurrency guard
unchanged no-op
changed import
downstream publication only on real content change
```

The memory review should improve this design if repository evidence suggests a better safe implementation.

---

# 26. WHATSAPP SCHEMA SIMPLIFICATION

Requested columns may be removed only after their invariants have safe replacements.

Especially protect canonical dedup/provenance previously supported by:

```text
fingerprint
fingerprint_version
normalized_text
reply_to_message_id
```

if current code uses them.

Do not convert “less columns” into “lost correctness”.

---

# 27. `cloud_service_knowledge`

Empty table is not a cleanup signal.

Codex must discover intended ownership/writer/reader/RAG behavior.

The rewritten Phase 17.1 should fix a missing workflow if real, or explicitly document valid emptiness.

Do not fabricate rows.

---

# 28. AI SEARCH SOURCE AUDIT

A table should enter RAG only if it provides user-relevant canonical knowledge not already represented elsewhere.

Do not index infrastructure bookkeeping.

If a new source is added, require:

```text
stable document identity
freshness/revision
provenance
generation isolation
completeness accounting
publication safety
```

---

# 29. RESOURCE BEFORE/AFTER CONTRACT

The rewritten Phase 17.1 should require implementation to record:

```text
Docker total
E5 anon/file
DB anon/file
Ollama/Qwen RAM/VRAM
DB connections
DB size
vector/index size
Docker/model cache size
```

before and after safe optimization.

Targets must be derived from Codex measurements, not invented.

---

# 30. WRITE BOUNDARY

Codex may rewrite only:

```text
PHASE_17.1_PROMPT.implementation.md
PHASE_17.1_PROMPT.prompt.md
```

Do not edit source code or other docs.

Do not update PHASES.md or PROJECT_SPEC.md in this pre-review.

Those remain future Phase 17.1 implementation responsibilities if the rewritten prompt requires them.

---

# 31. NO PUSH POLICY

Absolutely no:

```text
git add
git commit
git push
```

The user wants to inspect the rewritten planning files locally first.

Final worktree may contain exactly the two intended modified Phase 17.1 files.

---

# 32. FINAL REWRITE QUALITY GATE

Before finishing, ensure the two rewritten documents:

- agree on scope;
- agree on architecture;
- agree on safety boundaries;
- preserve all existing Phase 17.1 requirements;
- include only evidence-backed safe optimizations;
- defer risky changes to benchmarks;
- protect future phases;
- protect AI knowledge;
- protect visual design;
- preserve ServiceNow GET-only;
- preserve no DEVELOPMENT reset;
- preserve CV-17-004/CV-17-005 fixes;
- define exact test/resource acceptance criteria.

---

# 33. FINAL RECOMMENDATION

Codex should end by stating whether the rewritten Phase 17.1 package is:

```text
READY TO SEND TO CLAUDE
```

or:

```text
NOT READY — BLOCKING ARCHITECTURE / MEASUREMENT GAP
```

No code implementation is part of this review.
