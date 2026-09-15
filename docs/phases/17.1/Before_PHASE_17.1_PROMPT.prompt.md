# CLOUDVISION — BEFORE PHASE 17.1 DEEP CODEBASE / ARCHITECTURE / EFFICIENCY REVIEW
## Codex task: understand the whole system first, then rewrite the two Phase 17.1 implementation documents

Repository:

```text
C:\VSCode Projects\CloudVision
```

Primary review inputs:

```text
C:\VSCode Projects\CloudVision\docs\phases\17.1\Before_PHASE_17.1_PROMPT.implementation.md
C:\VSCode Projects\CloudVision\docs\phases\17.1\Before_PHASE_17.1_PROMPT.prompt..md
```

NOTE:
The second filename above currently contains a double dot before `md`:

```text
prompt..md
```

If the actual repository file is instead:

```text
Before_PHASE_17.1_PROMPT.prompt.md
```

use the file that actually exists. Do not create a duplicate merely because of the typo in this task text.

Target files that YOU ARE ALLOWED TO REWRITE:

```text
C:\VSCode Projects\CloudVision\docs\phases\17.1\PHASE_17.1_PROMPT.implementation.md
C:\VSCode Projects\CloudVision\docs\phases\17.1\PHASE_17.1_PROMPT.prompt.md
```

---

# 0. MODE

This is a **DEEP REVIEW + PLANNING-DOCUMENT REWRITE** task.

You are NOT implementing Phase 17.1 code.

You ARE expected to:

1. scan and understand the entire CloudVision repository in depth;
2. inspect the running local architecture where useful;
3. inspect the database read-only;
4. inspect Docker / model / process resource usage read-only;
5. understand all accepted historical contracts and future-phase dependencies;
6. identify safe efficiency improvements;
7. identify dead/redundant code/data only when proven;
8. identify protected data/code that must not be removed;
9. then REWRITE BOTH Phase 17.1 documents so Claude can later implement one coherent, professional Phase 17.1.

You MAY edit only:

```text
docs/phases/17.1/PHASE_17.1_PROMPT.implementation.md
docs/phases/17.1/PHASE_17.1_PROMPT.prompt.md
```

Do NOT edit any other tracked file.

Do NOT commit.

Do NOT push.

Do NOT merge.

Do NOT switch branches unless a read-only inspection absolutely requires it. Prefer staying on the current branch.

Do NOT reset anything.

Do NOT delete anything.

Do NOT migrate the database.

Do NOT write to DEVELOPMENT.

Do NOT write to ServiceNow.

Do NOT prune Docker.

Do NOT stop containers as cleanup.

Do NOT rebuild RAG.

Do NOT alter the current AI models.

Do NOT start Phase 18+.

---

# 1. CLOUDVISION — SYSTEM CONTEXT YOU MUST UNDERSTAND

CloudVision is a local-first / closed-network cloud-operations intelligence platform.

Its purpose is to consolidate operational knowledge from:

```text
ServiceNow
WhatsApp exports
Grafana / DCI
CloudVision-owned organization and knowledge data
```

into:

```text
PostgreSQL
search/RAG
AI assistant
Hebrew RTL web application
analytics dashboards
```

The system is not a generic CRUD application.

It has strict source-authority, provenance, synchronization, retrieval, publication, and future-phase contracts.

Your rewrite must respect those contracts.

---

# 2. HIGH-LEVEL ARCHITECTURE

Understand the repository as several interacting layers.

## 2.1 Source facts

Authoritative mirrored / imported source facts include, among others:

```text
change_request
problem
incident
sc_req_item
cmdb_ci_service
whatsapp_messages
```

ServiceNow is strictly PULL / READ-ONLY.

CloudVision must NEVER create, patch, update, or delete ServiceNow records.

WhatsApp is imported from local exported files.

Grafana/DCI is a future/incomplete source area and must not be fabricated.

---

## 2.2 Provenance / synchronization

Understand all provenance and sync structures, including actual current names such as:

```text
sync_runs
sync_state
source_imports
whatsapp_message_occurrences
```

and any current cursor/watermark / source-publication structures.

The system has strong guarantees around:

- ServiceNow incremental sync;
- compound cursors;
- crash safety;
- source publication ordering;
- current WhatsApp projection;
- import provenance;
- no silent source replacement.

Do not propose deleting provenance just because it is not directly visible in the UI.

---

## 2.3 Identity / correlation

Understand the identity layer:

```text
people
teams
organization structures
source_records
message_record_links
conversation grouping
service/customer/system relationships
```

Phase 09 WhatsApp correlation is authoritative for cross-source linking.

Do NOT replace it with:

- fuzzy matching;
- embeddings;
- semantic similarity;
- an LLM;
- guessed relationships.

---

## 2.4 Derived operational data

CloudVision derives operational facts from source data.

Examples include the accepted ChangeForge lifecycle fields and analytics semantics.

Read the actual current ChangeForge implementation and its accepted reports/contracts before making any cleanup suggestion.

Do not assume old Phase 03/04 Change schemas are still authoritative.

The current code and latest accepted amendment are authoritative.

---

## 2.5 Knowledge / local-owned data

CloudVision also owns local knowledge / relationship data, including structures around:

```text
customers
customer systems
service relationships
service dependencies
cloud_service_knowledge
organization structures
```

A local-owned knowledge table being empty does NOT automatically mean it is obsolete.

Determine intended writers/readers and future-phase ownership first.

---

## 2.6 AI / RAG architecture

The current AI stack includes:

Assistant:

```text
qwen3:8b
Ollama
```

Classifier:

```text
qwen3:8b
same Ollama service / model family unless current code proves otherwise
```

Embeddings:

```text
intfloat/multilingual-e5-large-instruct
openai-compatible HTTP embedding service
1024 dimensions
```

PostgreSQL/pgvector stores search documents, chunks/vectors and generations.

The retrieval architecture includes important accepted contracts:

- E5 query/document formatting;
- raw-question preservation;
- source-document provenance;
- compatibility keys;
- generation isolation;
- completeness proof;
- atomic activation/cutover;
- stale-worker protection;
- source-publication barrier;
- rollback safety;
- current WhatsApp projection;
- freshness/revision semantics.

DO NOT reduce AI knowledge quality to save RAM.

DO NOT casually change:

```text
embedding model
vector dimension
embedding semantics
document source population
retrieval compatibility
qwen model
```

Safe efficiency work should first target duplication, residency, unnecessary recomputation, unnecessary workers, oversized pools, stale derived artifacts, and proven dead code.

---

# 3. FRONTEND / PRODUCT ARCHITECTURE

The frontend is a Hebrew RTL product.

Important product areas include:

```text
AI
Cloud Statistics
Changes / Activities
Problems / Faults
Tickets / Incidents
Requests
Big Project
cloud-team knowledge
future DCI/Grafana views
```

Phase 17.1 already has binding product requirements around:

- the new AI background;
- statistics-page visual standardization;
- team-resolution correctness;
- shared sticky header;
- Big Project WhatsApp presentation;
- Big Project ServiceNow section;
- automatic `_chat.txt` refresh;
- WhatsApp cleanup/schema work;
- DB utilization audit;
- AI/search coverage audit;
- CV-17-004;
- CV-17-005.

The rewrite must preserve ALL of those.

Efficiency work must NOT change the visual design unless Phase 17.1 already explicitly asks for that change.

Do not remove frontend assets/components merely because a naive grep misses CSS/dynamic use.

---

# 4. FUTURE PHASE PROTECTION

Read the current:

```text
docs/PHASES.md
docs/PROJECT_SPEC.md
```

completely.

Also inspect future-phase planning files referenced by them.

Do not classify anything as garbage until checking whether Phase 18+ expects it.

Examples of future areas may include:

```text
weekly calendar
Grafana ingestion
DCI topology
organization editing
cross-dashboard analytics
hardening
```

Use the actual current files, not this example list, as authority.

If a table/module/schema is intentionally pre-created for a future phase:

classify it as protected / future-reserved.

Do NOT tell Claude to drop it in Phase 17.1.

---

# 5. FIRST TASK — BUILD A TRUE REPOSITORY MAP

Before proposing any optimization, scan the entire repository.

Use tools such as:

```text
git ls-files
rg / ripgrep
PowerShell Get-ChildItem
Python AST/import inspection where useful
package manifests
Alembic graph
SQLAlchemy model registry
frontend router
API router
CLI/jobs
Docker Compose
tests
docs
```

Build an internal map of:

```text
backend modules
frontend modules
database models
migrations
APIs
jobs
sync flows
AI/RAG services
Docker services
runtime processes
operator scripts
tests
future-phase artifacts
```

Do not only inspect files touched in Phase 17.

The goal is broad system understanding.

---

# 6. READ HISTORICAL ACCEPTANCE / REMEDIATION CONTEXT

Read enough completed-phase reports/reviews to know which behavior was intentionally changed over time.

At minimum inspect the latest accepted/reviewed material around:

```text
Phase 09
Phase 10
Phase 15.2–15.8
ChangeForge
Phase 16 / 16.1
Phase 17
```

Pay particular attention to previously found concurrency / freshness / publication defects.

Do not reintroduce an old architecture simply because it looks simpler.

---

# 7. SECOND TASK — MEASURE THE CURRENT RUNTIME

The product owner observed approximately in Docker Desktop:

```text
cloudvision-e5 ≈ 7.14 GB
db             ≈ 3.27 GB
total Docker   ≈ 10.41 GB
```

The `cloudvision` group row may represent the Compose group and must not be double-counted.

Measure actual current resource use read-only.

## Docker

Allowed examples:

```text
docker ps
docker stats --no-stream
docker inspect
docker top
docker system df -v
docker images
docker volume ls
```

Where useful inspect cgroup memory:

```text
memory.current
memory.stat
```

Distinguish:

```text
anonymous memory
file/page cache
shared memory
swap
```

Do not assume all Docker memory is irreducible RAM.

---

# 8. E5 EMBEDDING SERVICE REVIEW

The E5 service is currently the largest visible Docker memory consumer.

Deeply inspect:

```text
container image
entrypoint
worker count
process count
thread count
model loading
dtype
device
batch size
concurrency
request queueing
max sequence/token limits
healthcheck
model cache
reload/dev mode
replicas
```

Determine WHY it uses what it uses.

Look for safe reductions such as:

- accidental duplicate model workers;
- multiple replicas;
- model loaded more than once;
- publication-scale concurrency always reserved;
- overly large batches;
- unnecessary debug/reload mode;
- unnecessary always-resident policy;
- idle-unload possibility;
- duplicate model cache copies.

DO NOT automatically recommend:

```text
different embedding model
lower dimension
lower quality model
```

Quantization / alternate precision / runtime conversion must be marked:

```text
BENCHMARK_FIRST
```

unless repository evidence proves exact equivalence.

---

# 9. OLLAMA / QWEN REVIEW

Docker Desktop may not show Ollama if it runs outside the Compose stack.

Inspect host/WSL processes read-only.

Allowed examples:

```text
ollama ps
Get-Process
Get-CimInstance Win32_Process
nvidia-smi
```

if available.

Determine:

- qwen RAM / VRAM residency;
- whether assistant and classifier share one loaded model;
- duplicate aliases that load the same weights twice;
- keep-alive;
- duplicate Ollama instances.

Safe candidate:

```text
one shared qwen model residency
```

when application roles are separated by prompts, not by different weights.

Do not change the model.

---

# 10. POSTGRESQL MEMORY REVIEW

Inspect current PostgreSQL configuration and usage read-only.

At minimum:

```text
shared_buffers
work_mem
maintenance_work_mem
autovacuum_work_mem
temp_buffers
max_connections
max_parallel_workers
max_parallel_workers_per_gather
jit
```

Also inspect:

```text
pg_stat_activity
current connection counts
idle connections
backend pool settings
scheduler/sync pool usage
```

Important:

```text
effective_cache_size
```

is a planner estimate, not allocated RAM.

Do not count it as resident memory.

Determine whether the ~3.27 GB shown by Docker is mostly:

- true Postgres/process memory;
- shared buffers;
- file cache;
- pgvector/index cache.

---

# 11. CONNECTION POOL / WORKER MULTIPLICATION

Inspect FastAPI / SQLAlchemy / Uvicorn / schedulers / sync workers.

Calculate potential max DB connections from:

```text
workers × (pool_size + max_overflow)
+ scheduler
+ sync jobs
+ operator processes
```

Look for unnecessary duplication.

Also inspect:

```text
uvicorn --reload
multiple schedulers
duplicate dev servers
orphaned pytest processes
browser automation
Vite watchers
```

Do not kill anything during this task.

---

# 12. SEARCH / VECTOR GENERATION REVIEW

Inspect:

```text
search generations
active generation
previous/rollback generations
failed generations
documents per generation
vectors per generation
vector/index sizes
inactive generation retention
```

Determine whether stale derived search generations are retained forever.

Potential safe direction:

```text
KEEP:
active
required rollback generation(s)
compact audit metadata

RETENTION CANDIDATE:
older inactive rebuildable payload generations
failed/incomplete generations outside retention policy
```

But only if accepted rollback/publication contracts allow it.

Do not delete canonical source data.

Do not purge during this task.

---

# 13. COMPLETE DATABASE AUDIT

Scan every table in the current schema.

Use read-only catalog queries.

For each table determine:

```text
table name
ownership
row count
table size
index size
TOAST size
writer
reader
API/UI consumer
background-job consumer
AI/RAG consumer
future-phase dependency
retention requirement
```

Suggested final classifications:

```text
ACTIVE_SOURCE
ACTIVE_DERIVED
ACTIVE_PROVENANCE
ACTIVE_IDENTITY
ACTIVE_KNOWLEDGE
ACTIVE_AI_INFRA
ACTIVE_PRODUCT_LOCAL
FUTURE_PHASE_RESERVED
AUDIT_ONLY
RETENTION_CANDIDATE
OBSOLETE_CANDIDATE
UNKNOWN_REQUIRES_OWNER
```

Do NOT infer “unused” from row count 0.

---

# 14. INDEX AUDIT

Inspect every PostgreSQL index.

Find:

- exact duplicates;
- likely redundant prefixes;
- very large indexes;
- zero-scan indexes;
- future-phase-required indexes;
- unique/canonical-identity indexes;
- FK-supporting indexes;
- pgvector indexes.

`idx_scan = 0` is NOT enough to drop an index.

Classify, do not modify.

---

# 15. CODE / DEPENDENCY / ASSET DEADNESS

Scan for actual deadness.

For backend:

- unreachable modules;
- duplicate helpers;
- superseded compatibility code;
- unused routes;
- unused jobs;
- obsolete scripts;
- unused dependencies.

For frontend:

- unused components;
- duplicate pages;
- dead CSS;
- unused assets;
- unused npm dependencies.

For infrastructure:

- stale Compose services;
- duplicate Docker stages;
- obsolete images/scripts.

A removal candidate is safe only after checking:

```text
direct imports
dynamic imports
router registration
CLI entrypoints
tests
docs/operator workflows
migrations
future phases
plugin/reflection use
```

Do not tell Claude to delete uncertain items.

---

# 16. DOCKER / MODEL / BUILD CACHE REVIEW

This mostly affects disk, not runtime RAM.

Inspect read-only:

```text
docker system df -v
docker buildx du
docker images
docker ps -a
docker volume ls
```

Also inspect local directories:

```text
.git
node_modules
.venv
dist/build
__pycache__
.pytest_cache
coverage
Playwright/Chromium cache
screenshots
logs
exports/archive
model caches
```

Separate findings into:

```text
RUNTIME_RAM
VRAM
DATABASE_DISK
VECTOR_DISK
MODEL_CACHE_DISK
DOCKER_CACHE_DISK
REPOSITORY_DISK
```

Do not present disk cleanup as RAM savings.

---

# 17. BACKGROUND-WORK EFFICIENCY

Map all recurring work:

```text
ServiceNow sync
WhatsApp import
projection/grouping/correlation
classification
search publication
embedding generation
knowledge refresh
health checks
```

For each:

```text
what triggers it?
does it run when nothing changed?
does it scan whole tables?
does it build full DTOs/datasets unnecessarily?
can it be incremental?
```

The rewritten Phase 17.1 must explicitly avoid unnecessary work where safe.

This includes the already planned `_chat.txt` modified-file workflow.

---

# 18. AI KNOWLEDGE COVERAGE

Audit every current search/RAG source.

Build a matrix:

```text
source table/domain
should AI retrieve it?
current document builder
document identity
revision/freshness
provenance
included in active generation?
reason to include/exclude
```

Do not force every table into RAG.

Do not index:

- provenance duplicates;
- sync bookkeeping;
- vector tables;
- AI conversation internals;
- locks;
- migrations.

Do identify real business-knowledge gaps.

If Phase 17.1 should add a source, write the target docs so Claude uses the existing:

```text
document builder
revision/freshness
publication barrier
generation isolation
completeness proof
```

architecture.

---

# 19. PROTECTED KNOWLEDGE / DATA

The rewritten Phase 17.1 must explicitly protect:

- canonical ServiceNow source facts;
- canonical WhatsApp source messages;
- accepted occurrence/import provenance required for correctness;
- current WhatsApp projection;
- correlation evidence;
- active search generation;
- required rollback generation;
- current E5 embeddings unless a source change requires reconciliation;
- service catalogue;
- valid CloudVision-owned knowledge;
- future-phase-reserved schema;
- Alembic history;
- tests enforcing concurrency/freshness contracts;
- visual assets actively used or referenced.

---

# 20. PHASE 17 OPEN DEFECTS MUST REMAIN INCLUDED

The rewritten Phase 17.1 files must still close:

```text
CV-17-004
CV-17-005
```

Do not accidentally drop them while adding efficiency work.

CV-17-004:
heavy off-page Big Project evidence must not be materialized before page selection.

CV-17-005:
routine schedule/coordination must not become a progress milestone, while substantive progress remains meaningful.

Direct phrase-bearing WhatsApp source messages must remain visibly available according to the current Phase 17.1 product requirement.

---

# 21. EXISTING PHASE 17.1 PRODUCT REQUIREMENTS MUST ALL REMAIN

When rewriting the two target files, preserve and improve the existing Phase 17.1 plan.

It must still cover, at minimum:

1. exact new AI background asset;
2. Problems/Tickets/Requests team-name correctness;
3. copy the accepted Changes visual shell to all Cloud Statistics pages;
4. identical sticky statistics header;
5. Big Project section naming/copy;
6. preserve/improve ServiceNow activities;
7. fix WhatsApp direct-message presentation and remove giant digest;
8. side-by-side Big Project source sections on desktop;
9. automatic `_chat.txt` modified-file import check;
10. WhatsApp system/noise filtering;
11. dependency-safe `whatsapp_messages` schema simplification;
12. explain/fix `cloud_service_knowledge` empty state;
13. full database utilization audit;
14. AI/search coverage audit;
15. CV-17-004;
16. CV-17-005;
17. memory/runtime/storage/code efficiency improvements justified by this review.

Do not silently omit old requirements.

---

# 22. HOW TO DECIDE WHAT ENTERS THE REWRITTEN PHASE 17.1

For each optimization classify:

```text
SAFE_TO_IMPLEMENT_IN_17.1
BENCHMARK_FIRST
FUTURE_PHASE_PROTECTED
DO_NOT_DO
```

## SAFE_TO_IMPLEMENT_IN_17.1

Examples only if evidence supports them:

- duplicate worker removal;
- no-op background work elimination;
- clearly oversized DB pools;
- old rebuildable search-generation retention policy;
- proven duplicate indexes;
- proven dead modules/dependencies;
- stale generated/cache artifacts in controlled cleanup tooling;
- unnecessary DTO/full-table materialization;
- duplicate model process startup;
- unchanged WhatsApp no-op path.

## BENCHMARK_FIRST

Examples:

- E5 INT8;
- alternate E5 runtime;
- FP16/BF16 change;
- model unload policy with meaningful latency impact;
- aggressive PostgreSQL memory reduction.

These should NOT be blindly implemented by Claude in Phase 17.1.

Instead write benchmark gates into the target documents.

## FUTURE_PHASE_PROTECTED

Do not remove.

## DO_NOT_DO

Anything that risks knowledge, provenance, correctness, UI or future architecture without a strong benefit.

---

# 23. AI QUALITY NON-REGRESSION

The rewritten Phase 17.1 must include an explicit BEFORE/AFTER AI quality gate for any runtime/resource optimization touching AI infrastructure.

Measure:

```text
retrieval top-1
top-5 overlap
source citations
Hebrew queries
ServiceNow queries
WhatsApp queries
service/company knowledge queries where supported
answer grounding
latency
idle RAM
peak RAM
```

Zero-loss optimization should keep:

```text
same source documents
same embeddings
same active generation
same retrieval semantics
```

If embeddings change, it is not automatically zero-loss.

---

# 24. ALLOWED COMMANDS / BOUNDARIES

You may run read-only discovery and measurement commands.

Examples allowed:

```text
git status
git log
git diff
git ls-files
rg
Get-ChildItem
Get-Process
Get-CimInstance
docker ps
docker stats --no-stream
docker inspect
docker top
docker system df -v
docker images
docker volume ls
docker buildx du
ollama ps
nvidia-smi
SELECT-only PostgreSQL queries
EXPLAIN on SELECT queries
```

You may use local Python scripts for static analysis if they do not modify repository files or databases.

You may write temporary analysis output OUTSIDE the repository if necessary.

You may rewrite ONLY the two target Phase 17.1 markdown files.

---

# 25. FORBIDDEN COMMANDS / ACTIONS

Do NOT run:

```text
git add
git commit
git push
git merge
git reset --hard
git clean
docker system prune
docker image prune
docker volume prune
docker rm
docker rmi
dropdb
createdb against DEVELOPMENT
TRUNCATE
DELETE/UPDATE/INSERT on DEVELOPMENT
VACUUM FULL
REINDEX
Alembic upgrade/downgrade
RAG rebuild
embedding rebuild
ServiceNow POST/PUT/PATCH/DELETE
```

Do not install packages.

Do not alter Docker settings.

Do not modify `.env`.

Do not stop/start services just to reduce memory.

No push under any circumstance.

---

# 26. REWRITE STRATEGY

After the audit, rewrite BOTH target documents from scratch as a coherent pair.

Do not merely append a generic “optimization” section.

The rewritten files should integrate the findings into the actual Phase 17.1 architecture.

The prompt file should tell Claude WHAT to do and in what order.

The implementation file should define HOW the architecture must work.

Both must agree exactly.

---

# 27. TARGET DOCUMENT QUALITY

The new Phase 17.1 files must be:

- detailed;
- internally consistent;
- evidence-based;
- repository-aware;
- aware of current runtime;
- aware of previous accepted fixes;
- protective of future phases;
- explicit about destructive migration safety;
- explicit about AI quality;
- explicit about performance targets;
- explicit about tests;
- explicit about browser verification;
- explicit about no ServiceNow writes.

Do not use vague text such as:

```text
optimize memory where possible
```

Instead state concrete reviewed changes and measurable acceptance criteria.

---

# 28. REQUIRED SECTIONS IN THE REWRITTEN PHASE 17.1 FILES

Ensure the pair covers:

```text
repository gate
architecture baseline
source ownership
future-phase protection
AI background
statistics visual unification
team identity
sticky headers
Big Project UX
CV-17-004
CV-17-005
_chat.txt automation
WhatsApp noise filtering
WhatsApp schema dependency audit
cloud_service_knowledge investigation
full DB table audit
AI/search coverage audit
runtime memory optimization
E5 optimization plan
Ollama/Qwen optimization plan
PostgreSQL/pool optimization
search-generation retention
index cleanup
dead code/dependency cleanup
Docker/model cache cleanup
background-work no-op elimination
AI quality benchmark gates
DB backup/migration safety
tests
browser verification
resource before/after measurement
documentation
final report
```

Only include destructive cleanup actions when your review proves them safe.

---

# 29. RESOURCE ACCEPTANCE CRITERIA

The rewritten Phase 17.1 should require Claude to capture before/after measurements.

At minimum:

```text
Docker container memory
E5 anon/file memory
DB anon/file memory
Ollama RAM/VRAM
active DB connections
search generation/vector disk
database size
Docker cache disk
```

Do NOT invent a target like “must reach 5 GB”.

Instead derive realistic targets from your measurements and include those evidence-based ranges in the rewritten files.

---

# 30. DEAD DATA / DEAD CODE RULE

Claude may only remove something in Phase 17.1 if the rewritten plan can prove:

1. it has no current production consumer;
2. no dynamic/runtime consumer;
3. no test contract requiring it;
4. no operator workflow;
5. no migration dependency;
6. no audit/provenance requirement;
7. no AI knowledge requirement;
8. no future-phase dependency;
9. deletion is reversible or rebuildable where required.

Otherwise classify it as protected/deferred.

---

# 31. DOCUMENT UPDATE INSTRUCTIONS

When your review is complete, rewrite these exact files:

```text
C:\VSCode Projects\CloudVision\docs\phases\17.1\PHASE_17.1_PROMPT.implementation.md
C:\VSCode Projects\CloudVision\docs\phases\17.1\PHASE_17.1_PROMPT.prompt.md
```

You may overwrite their full content.

Do not modify:

```text
Before_PHASE_17.1_PROMPT.implementation.md
Before_PHASE_17.1_PROMPT.prompt..md
```

Those are the review instructions / audit trail.

Do not modify any other file.

---

# 32. FINAL VALIDATION AFTER REWRITE

Before finishing:

```text
git diff --check
git status --short
git diff -- docs/phases/17.1/PHASE_17.1_PROMPT.implementation.md
git diff -- docs/phases/17.1/PHASE_17.1_PROMPT.prompt.md
```

Confirm:

```text
only the two target Phase 17.1 files are modified
no code changed
no DB changed
no Docker cleanup executed
no push occurred
```

---

# 33. REQUIRED FINAL RESPONSE

Return:

# CLOUDVISION PRE-PHASE-17.1 DEEP REVIEW AND REWRITE REPORT

## 1. Repository snapshot
- branch
- HEAD
- worktree before
- worktree after

## 2. Architecture understood
Summarize actual architecture discovered.

## 3. Runtime memory map
- E5
- DB
- Ollama/Qwen
- host/WSL
- VRAM
- anon vs file cache

## 4. Biggest consumers
Rank them.

## 5. E5 findings

## 6. Ollama/Qwen findings

## 7. PostgreSQL / pool findings

## 8. Search/vector generation findings

## 9. DB table audit findings

## 10. Index findings

## 11. Background-work findings

## 12. Dead code/dependency findings

## 13. Docker/model/cache findings

## 14. Future-phase protected items

## 15. AI knowledge protected items

## 16. Safe optimizations integrated into Phase 17.1
List exact items.

## 17. Benchmark-first items
List exact items intentionally NOT authorized for blind implementation.

## 18. Rejected cleanup ideas
Explain why.

## 19. Rewritten files
Confirm both exact paths.

## 20. Key changes to PHASE_17.1_PROMPT.prompt.md

## 21. Key changes to PHASE_17.1_PROMPT.implementation.md

## 22. Expected implementation measurements
Evidence-based target ranges only.

## 23. Boundaries
Confirm:
- no code edit
- no DB write
- no ServiceNow write
- no Docker prune
- no commit
- NO PUSH

## 24. Final recommendation
State whether the rewritten Phase 17.1 is now ready to send to Claude for implementation.

Do not push anything.
