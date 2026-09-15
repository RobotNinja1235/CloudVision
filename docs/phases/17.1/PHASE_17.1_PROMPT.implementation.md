# Phase 17.1 — Site, source-data and efficiency stabilization

## 1. Status, authority and delivery boundary

This is a planning package, not an implementation report or permission to execute it during the pre-phase review. Read this file together with PHASE_17.1_PROMPT.prompt.md. Both replace the former target documents coherently; the two Before_PHASE_17.1 files remain unchanged historical inputs.

Planning baseline: branch phase-17-big-project-timeline, HEAD 8b044f2906010cdff4323cdf3dc64fa91d8af389; accepted Phase 16.1 ancestor 303244f. Measurements below were collected read-only on 2026-09-13. Recheck the snapshot and measurements when implementation is separately authorized. The entire docs/phases/17.1 directory was UNTRACKED at review time, including these pre-existing target files. Do not claim they were tracked, silently stage them, or absorb the Before files.

The product owner explicitly authorizes this decimal stabilization phase; it is not permission for Phase 17.1.1, 17.2, 18+, DCI implementation or Phase 21 organization management. Future implementation branch: phase-17.1-site-data-stabilization, created only when implementation is authorized.

The current pre-phase task may change only the two target planning documents. No code/test/migration/config edits, DB mutation, ServiceNow request, RAG rebuild, model inference/tuning, Docker lifecycle/pruning or Git publication occurs now. NO git add, commit, push, merge, hard reset or clean. Future delivery must also await explicit Git publication authority; the older instruction to push automatically is superseded by the owner's current NO PUSH instruction.

Historical requirements are interpreted through current code and later accepted amendments, not through an isolated old paragraph. In particular, the old Change source names, completed-only Top-table description, calendar last-week/month text and synthetic-only AI permission statements do not override accepted remediations.

## 2. Outcomes that all remain required

1. Use the exact new AI background asset; preserve the accepted AI layout/scroll/history behavior.
2. Fix statistics team-label plumbing using truthful source identity and the existing resolver; no invented teams.
3. Bring Problems, Tickets and Requests onto the accepted Changes visual design and one shared sticky statistics header.
4. Preserve correct sanitized ServiceNow links, table identity and population/time parity.
5. Redesign Big Project as side-by-side direct WhatsApp messages and ServiceNow activities, not a giant digest.
6. Show every selected-current canonical message containing הפרויקט הגדול once, including routine messages; separate visibility from milestone assessment.
7. Close CV-17-004 with page-bounded evidence materialization.
8. Close CV-17-005 with structural boilerplate recognition that preserves substantive residual content.
9. Automatically detect modifications of the same _chat.txt file through the existing scheduler workflow, safely and idempotently.
10. Permanently reject the explicitly defined system/noise messages, and safely reconcile existing targeted noise.
11. Complete the dependency-safe simplification requested for all eight WhatsApp columns; never destroy identity/provenance merely to satisfy a column checklist.
12. Investigate cloud_service_knowledge, every database table/index and every AI/search source.
13. Implement only the proven safe efficiency work in §7; benchmark other ideas separately without silently adopting them.
14. Demonstrate before/after resource and quality gates, full validation and honest remaining blockers.

This is one coherent change set, sequenced by dependency; UI work must not conceal unresolved source correctness.

## 3. Architecture established by the review

### 3.1 Application and process boundaries

The tracked tree contains 678 files, 393 Python files, 161 backend test modules and 98 frontend source files. The review scanned the full tracked inventory, parsed the Python tree, inventoried every ORM model, all 23 Alembic migrations and every API route, and inspected the publication, sync, indexing, import and UI consumer paths. This is not a claim that an unused-import scan proves code dead.

Backend: FastAPI/Pydantic, synchronous SQLAlchemy 2/psycopg PostgreSQL sessions, HTTPX adapters, separate CLI jobs and APScheduler. The API is not the scheduler. Configuration is cached per process; database engines/session factories are lazy and cached per process.

Frontend: React/TypeScript/Vite, React Router, TanStack Query, Recharts, shared RTL AppShell/navigation, runtime UI-config timezone/public ServiceNow URL, shared TimeRangeProvider and chart motion. App.tsx owns routes for AI, four statistics pages, Big Project, teams/knowledge surface and the operator /system page. Placeholder future routes and /system are intentional, not dead pages.

Local runtime:
- API: repository venv Uvicorn on 8000. A Windows venv launcher and its child are one server, not two model workers.
- Frontend: npm/Vite development process. npm launcher plus Vite child is not duplicate frontend serving.
- Scheduler: python -m app.jobs.servicenow_sync_scheduler, separate process. None was alive at the measurement snapshot; the latest successful parent sync began 2026-09-12 16:18:42 UTC. This is an operational fact, not permission to start it during review.
- Docker Compose currently declares only pgvector PostgreSQL. E5 is a separately created TEI container. Ollama is a host service, not an additional Docker model container.
- No production Python process loads E5 locally; Python clients send HTTP requests to TEI. Assistant and classifier use independently configurable HTTP gateways to the same Ollama model.

### 3.2 Every API family and its authority

| Family | Current operations | Authority / protection |
|---|---|---|
| /api/health, /api/ui-config | GET health and explicit safe UI fields | Never dump Settings or trigger model inference at base health/startup |
| /api/sync/servicenow/status | GET status | Read persisted per-table/parent audit; not a run trigger |
| /api/analytics/changes | teams, lifecycle, completed delay/overrun/type groups and Top tables; legacy summary/by-team/by-type/volume/trend/longest-delayed GETs | Canonical Change SQL, current distinct per-panel axes and eligibility |
| /api/analytics/incidents | summary/by-team/by-priority/trend, open, oldest-open GETs | Incident = customer tickets; selected and current snapshots remain distinct |
| /api/analytics/problems | summary/trend/state/team/service, records, detail, longest resolution/open GETs | Problem = internal faults, canonical sys_id, WhatsApp only enriches detail |
| /api/analytics/requests | summary/team/urgency/priority/trend/open/oldest GETs | sc_req_item; no invented completion timestamp |
| /api/big-project | timeline and activities GETs | Literal source-backed membership, current WhatsApp projection |
| /api/ai | chat POST; sessions list/detail/rename/soft-delete; historical conversation GET; readiness GET | Local session writes are not ServiceNow writes; exact message-local evidence replay |
| /api/knowledge | source-status GET; customer/system CRUD, system-service links; services list/detail; service knowledge PUT; dependencies add/remove; offline documents GET | Only CloudVision-owned facts editable; NO create/update/delete service catalog endpoint |

Before changing a shared component, enumerate its callers. Do not replace distinct dataset SQL contracts with a generic query that silently changes the population.

### 3.3 Migrations and models are protected history

Live revision and repository head: 0023_watermark_sys_id. Forty ORM tables plus alembic_version exist. Live column-name sets match all forty ORM table definitions; this does not assert that every index declaration/constraint is identical.

Migration chain, all inspected:
- 0001 vector extension.
- 0002 sync/source provenance.
- 0003 ServiceNow mirrors, type vocabulary, classification and state history.
- 0004 canonical WhatsApp, occurrences/groups, organization and DCI foundations.
- 0005 parent-child sync audit.
- 0006 duration conversion; 0007 percentage width; 0008 classification provenance.
- 0009 authored/system kind and fingerprint version; 0010 occurrence-aware grouping.
- 0011 search generations/documents/chunks; 0012 AI conversations/messages/sources.
- 0013–0016 ChangeForge canonical derived fields, exact source fields, u_state/u_type and unbounded Change display text.
- 0017 AI sessions/activity/soft deletion.
- 0018 company knowledge; 0019 replaces local cloud_services with authoritative cmdb_ci_service references.
- 0020 versioned offline knowledge.
- 0021 persisted company-document revisions.
- 0022 dependency-connected revision repair, intentionally monotonic and not undone by decrement.
- 0023 nullable exact sys_id watermark tie-break.

Do not squash, edit or delete these migrations. Historic English type keys remain inactive and may be referenced by classification history. A migration mentioning cloud_services is not a live second catalog. Future migrations append to the actual current head only after schema design approval and disposable-DB proof.

### 3.4 Source, AI and concurrency contracts

ServiceNow baseline: five independently synchronized datasets, including cmdb_ci_service. GET-only centralized transport. One global ten-minute scheduler, startup catch-up, max_instances=1, coalescing, shared cross-process advisory lock; interval fire times are not completion-relative. Compound sys_updated_on/sys_id keyset cursor, conservative open-second replay, closed-second exactification, per-page mirror/derived/revision/cursor commit atomicity, per-table failure isolation. Preserve the 300-second configured overlap and accepted cursor interpretation; do not reimplement Phase 15.7. Phase 17.1 may add one additional minimal `sys_user_group` read-only mirror only under the verified team-authority gate in §8.2.1; if added it becomes a normal registry-managed dataset with the same sync guarantees, not a one-off integration.

ChangeForge: fixed bootstrap population and maintenance fence; future post-cutover rows remain eligible. Exactly 13 source fields: sys_id, number, sys_created_on, sys_updated_on, u_state, short_description, description, u_type, start_date, end_date, assignment_group, business_service, u_duration. Exactly eight derived fields: db_duration, db_actual_start_date, db_actual_end_date, db_actual_duration, db_actual_unused_percents, db_actual_percents_exceeded, db_delay_duration, db_change_type. No built-in Change state/type fallback. Other datasets legitimately retain state. Classification evidence is only short_description + description. Effective unusable/NULL/blank category is תחזוקה through the shared SQL/Python seam; provenance remains separate.

WhatsApp: streaming parser, UTF-8/DMY/application timezone, 500-message persistence batches, canonical SHA-256 identity, immutable-on-reimport source text, import-specific occurrences. Import identity includes content hash plus parser AND fingerprint semantic versions. Current projection is the latest successfully finished eligible versioned import, not all occurrences or the latest filename. Groups are occurrence-aware; exact-reference correlation is candidate/confirmed/rejected, with all surviving positive identities counted before project qualification. No fuzzy or AI correlation.

Search: four source kinds (servicenow, whatsapp, company_knowledge, general_knowledge), one active compatible generation, per-document identity/hash/revision, deterministic chunks, pgvector cosine search and atomic replacement. Company service profiles incorporate catalog, curated knowledge, consumers/customers and both dependency directions. There is NO direct cmdb_ci_service document. Full and targeted builders must produce identical text/hash/semantic metadata. Company revision counters are advanced in the source transaction; lower revisions and equal-revision/different-content writes fail closed.

Global lock order: source-publication barrier → search writer barrier → row locks. All authoritative company writes and ServiceNow/projection publication enroll; cutover uses exclusive final proof. Embedding/generation calls are outside authoritative transactions. Post-commit hooks are best effort; forward AND reverse reconciliation, restart/no-hook recovery, delete recovery, stale-worker protection, rollback catch-up and two-sided completeness cannot be optimized away.

Current sync invokes targeted classification/index refresh after writable pages; it does NOT itself invoke a full-corpus reconcile at the end of every cycle. Refresh/reconcile CLIs and recovery primitives exist. Do not describe a recovery mechanism as automatically scheduled unless the actual execution path is wired and tested.

Assistant: raw question survives history/planning/generation; normalized_question is parsing-only. Query-only embedding wrapper is exactly:
Instruct: Given a CloudVision operational question, retrieve the most relevant CloudVision records needed to answer the question.
Query: <original user query>
Documents are unprefixed. Preserve retrieval-e5-instruct-v1, current document framework search-documents-v2 and current Change semantics unless a real document-contract change requires a version decision. SQL owns counts/aggregates; backend evidence owns citations. Reopened sources retain complete live payload and message isolation. AI_DATA_POLICY and AI_DEVELOPMENT_DATA_IS_SYNTHETIC are declarations, not content permission gates; endpoint/credential/company-host controls remain intact.

## 4. Measured resource baseline — not an invented budget

Measurements are nearby read-only samples, not a synchronized allocation profile. Binary GiB/MiB differ from Docker disk GB. Do not add overlapping RSS/PSS, file/shmem, cache/image or host/guest numbers.

| Surface | Observed baseline | Interpretation |
|---|---|---|
| Docker CLI E5 memory | about 7.144 GiB | CLI subtracts some file cache; not just weight size |
| E5 cgroup memory.current | 7,765,393,408–7,767,191,552 bytes | About 7.232–7.234 GiB |
| E5 anon | 7,641,067,520–7,642,783,744 bytes | About 7.116–7.118 GiB; dominant real model/runtime allocation |
| E5 file | 98,369,536–98,541,568 bytes | About 94 MiB, not several GiB of reclaimable model cache |
| E5 kernel | about 22 MB | Small relative to anon; shmem and swap zero |
| Docker CLI DB memory | 3.060–3.069 GiB | Not PostgreSQL private memory |
| DB memory.current | 3,400,536,064–3,409,805,312 bytes | About 3.167–3.176 GiB |
| DB anon | 46,845,952–47,030,272 bytes | About 45 MiB |
| DB file | about 241.4–241.5 MB | Includes about 60.95 MB shmem; do not add shmem again |
| DB kernel | about 3.107–3.118 GB | Dominated by reclaimable slab |
| DB slab_reclaimable | 3,102,863,840–3,113,296,264 bytes | About 2.89–2.90 GiB; no proof of a PostgreSQL heap leak |
| Total Docker CLI memory | about 10.204–10.213 GiB | Consistent in scale with owner's ~10.41 GB observation; accounting/time differ |
| Host vmmemWSL | working set 3,258,617,856; private bytes 17,084,366,848 | Separate Windows accounting; never sum with guest cgroup figures |
| Ollama /api/ps | models: [] | No loaded Qwen at measurement time; loaded RAM/VRAM cannot be inferred |
| Ollama server / app working sets | 22,814,720 / 47,325,184 bytes | Server plus desktop controller, not duplicate models |
| GPU | RTX 5080; 16,303 MiB total, 2,603 MiB used, 13,375 MiB free in sample | GPU-wide usage is not Qwen usage; driver accounting/reservation differs |
| API | one server child + venv launcher; about 11.3 MB + 4.2 MB working sets | Private bytes about 106.6 MB + 0.8 MB; not model residency |

E5 /info independently reports TEI 1.9.3, float32, mean pooling, model intfloat/multilingual-e5-large-instruct, max input 512, max_concurrent_requests=512, max_batch_tokens=16384, max_batch_requests=8, max_client_batch_size=32, tokenization_workers=27, auto_truncate=true. Application embedding batch is 16; index decision batch 50; source enumeration batch 500. These are DIFFERENT layers, not duplicate requests.

One E5 router process has 85 threads and one model mount. Startup logs show the ONNX backend and onnx/model.onnx_data. It is already CPU ONNX; suggesting “switch to ONNX” as an unimplemented free saving would be wrong. No second worker/model load was found. The 27 tokenizers are not 27 weight copies. We did not profile allocator arenas, packed weights or workspaces, so their share of the ~7.12 GiB anon is UNKNOWN, not an asserted leak.

Ollama lists one qwen3:8b alias/digest, 8.2B GGUF Q4_K_M, size 5,225,388,164 bytes. Do not newly quantize or replace it. Both application slots name this same model; no two resident models were found. The gateway does not send keep_alive; actual server residency policy was not changed or experimentally inferred. Loaded/cold/warm Qwen profiling is a future controlled benchmark, not fabricated from the idle sample. AI timeout currently resolves to 120 seconds.

PostgreSQL settings: shared_buffers=128 MiB; work_mem=4 MiB per eligible operation; maintenance_work_mem=64 MiB; autovacuum_work_mem=-1 (inherits); max_connections=100; effective_cache_size=4 GiB (planner estimate, NOT allocated RAM). SQLAlchemy omits pool_size/max_overflow, so normal QueuePool defaults are 5 retained +10 overflow PER process, lazily created. Five idle API client connections were observed, plus one idle psql session and this review's active read. There is no evidence here that shrinking buffers/pools will reclaim 3 GiB. Catalog/test churn may be worth investigating against the slab footprint, but causation is not proven.

### 4.1 Disk accounting

DEVELOPMENT pg_database_size: 16,825,367 bytes (~16.05 MiB); cloudvision_test 20,995,095 bytes; postgres 7,666,711 bytes. The active PostgreSQL volume is 162.5 MB, including cluster-level files/WAL, so it is not equal to DEVELOPMENT table bytes.

All 145 public indexes together: 2,285,568 bytes (~2.18 MiB); all are B-tree. There is NO HNSW/IVFFlat vector index in this snapshot. Exact cosine retrieval over the active generation is not a giant resident ANN graph. Do not “remove a vector index” that does not exist or add ANN as an unmeasured optimization.

Search chunks total relation size 3,244,032 bytes, including TOAST/indexes; documents 548,864; generations 81,920. Active vector payload is 963,500 bytes; all generations' vector payload is 2,089,079 bytes. Column-size payload is not total allocated relation disk.

Docker disk: nine images 4.772 GB, two active; reported reclaimable 3.167 GB. Build cache 1.994 GB is almost entirely shared with image layers; only about 553 kB private, so it is not another independent 1.994 GB saving. Old cloudvision-backend (~461 MB) and cloudvision-frontend (~1.54 GB) images are unused by the present native-dev topology but are not proved disposable deployment history.

Volumes: active cloudvision-db-data 162.5 MB; unattached cloudvision_frontend_node_modules 644.5 MB; cloudvision_postgres_data 77.71 MB; unrelated digital-frame-ai volumes ~340 MB. An unattached DB volume is DATA, not safe cache. Never bulk-prune or touch another project's volumes.

E5 bind cache C:/CloudVisionAI/e5-data is about 2.1 GiB, one model repository/snapshot with symlinked snapshots and shared blobs, not duplicate weight directories. This is outside Docker volume accounting. Qwen's 5.225 GB blob is also outside Docker. Preserve local weights for closed-network/offline operation.

Repository measured logical file sizes: .git 20,078,011 bytes; backend/.venv 111,105,084; frontend/node_modules 156,590,891; frontend/dist 916,999; input-export 4,945; knowledge-packs 13,695; visual-references 9,816,742. These are enumeration totals, not filesystem physical allocation/WSL virtual-disk capacity. Dist/caches are rebuildable but small; installed dependencies, reference images and source archives are not deletion targets.

## 5. Database utilization and AI coverage

The full per-table baseline is Appendix A. It includes heap/index/total bytes and exact row counts. Catalog inspection found 37 ORM-table foreign keys and no live/model column-name discrepancy. New implementation audit must also record column types/nullability, constraint/index definitions, TOAST, relation scan statistics and writer/reader call sites; zero scans since a statistics reset is not proof of deadness.

Required implementation artifact: docs/architecture/DATABASE_USAGE_AUDIT.md. For every table: row count, heap/index/TOAST/total size, writers, readers, API/UI consumers, AI role, FK/provenance dependencies, future phase, retention rule and exactly one utilization disposition:
ACTIVE_SOURCE / DERIVED / PROVENANCE / IDENTITY / KNOWLEDGE / AI_INFRA / PRODUCT_LOCAL / FUTURE_PHASE_RESERVED / AUDIT_ONLY / RETENTION_CANDIDATE / OBSOLETE_CANDIDATE / UNKNOWN_REQUIRES_OWNER.

### 5.1 Search generations and source coverage

Generations 1–4 are superseded, each with 91 documents/chunks. Generation 1 is fake/16 dimensions; 2–4 are E5/1024 with search-documents-v1. Generation 5 is active E5/1024, search-documents-v2, activated 2026-09-09 06:56:34.750085 UTC, and now has 235 current documents and 235 chunks:
- 40 change_request
- 100 incident
- 40 problem
- 21 sc_req_item
- 25 cloud_service_profile (company_knowledge)
- 8 knowledge_document (general_knowledge)
- 1 conversation_groups (whatsapp)

Counts increased since the historical 125-document checkpoint. Hard-coding 125 would incorrectly fail current completeness. Validate identities/hashes/eligibility, not an old count.

| Business source | AI representation | Decision |
|---|---|---|
| Four operational mirrors | Existing per-table ServiceNow builders; source facts and accepted Change derived facts | Preserve full eligible coverage, source labels and canonical identity |
| cmdb_ci_service | Existing assembled cloud_service_profile | Preserve indirect coverage; no direct duplicate catalog document |
| cloud_service_knowledge | Included in that service profile | Already supported; empty table is not a missing builder |
| customers, systems, service-use links, dependencies | Existing customer/system/service profile builders and closure | Preserve even while empty; no fabricated data |
| Current canonical WhatsApp projection | Existing conversation document with canonical evidence/projection provenance | Preserve searchable context; UI direct-message redesign does not require one vector per message |
| knowledge_documents | Current non-retired offline documents with pack/version/license/source attribution | Preserve general/company distinction and company precedence |
| Organization, DCI foundations | Not currently an accepted indexed business corpus | FUTURE_PHASE_PROTECTED; future phases decide documents when real sources exist |
| Sync/import bookkeeping, revisions, vector tables, AI session internals, migration state | Not independent company facts | DO_NOT_DO: recursively index them or duplicate provenance as “knowledge” |
| Classification/state history | Provenance and authoritative structured context, not separate competing Change documents | Retain; do not double-index audit rows |

cloud_service_knowledge currently has zero rows, as do customers/systems/dependencies. The existing /api/knowledge/services/{service_id}/knowledge PUT, service detail/UI editor and knowledge_sources builder already support genuine curated content. Catalog sync intentionally does not invent human-written knowledge. The 25 real catalog rows already produce 25 profiles. Investigate the real UI/API save path in tests if an operator supplies a reproducible failure; do not seed fake prose to “fix zero”.

No new AI source is approved by this audit: no concrete missing eligible business source was demonstrated. A later discovered gap needs a source-specific contract, provenance, deletion/eligibility semantics, revision closure, completeness and generation compatibility before implementation.

## 6. Protected future use and non-obsolescence

Phase 18 protects planned Change windows and calendar foundations. Phases 19/20 protect DCI sites/links/observations, Grafana configuration and topology placeholders. Phase 21 protects people/org units/relationships/teams/memberships and identity mapping; do not create their demo rows early. Phase 22 protects cross-source history and analytics evidence. Phases 23/24 protect deploy scripts, migrations, backup/recovery, diagnostics and mutation-sensitive concurrency tests. Phase 25 protects independent model slots, local artifacts, model/version compatibility and controlled company cutover.

No runtime cloud_services table exists. Do not recreate it or infer a “create service” API. Do not delete inactive English vocabulary/history merely because effective display uses Hebrew. Do not classify official logos, visual references, compatibility helpers, operator CLIs, /system, coming-soon routes or deterministic-fake test backend as dead from their absence in current production traffic.

## 7. Efficiency decision register — exhaustive authority boundary

Each item has exactly one decision class. Only SAFE_TO_IMPLEMENT_IN_17.1 optimization work is binding. Product-requested UI/source-schema work is separately proof-gated in §§8–11; it is not a pretext for unmeasured model/data cleanup.

| ID | Class | Decision and proof obligation |
|---|---|---|
| S1 | SAFE_TO_IMPLEMENT_IN_17.1 | Fix CV-17-004: qualify/order/count lightweight records, page, then materialize full selected DTO/evidence only. Prove zero off-page heavy objects. |
| S2 | SAFE_TO_IMPLEMENT_IN_17.1 | Metadata/hash-aware _chat.txt no-op path inside the existing scheduler integration; no repeated import/projection/embed of already-current unchanged bytes. Owed recovery must still run. |
| S3 | SAFE_TO_IMPLEMENT_IN_17.1 | Factor the existing WhatsApp-only boundary resolver so current_whatsapp_boundary does not execute the four unrelated mirror max(sys_updated_on) queries currently inherited from capture_boundary. Reuse exactly the same select_snapshot/version logic; keep full capture_boundary for generations. Assert boundary identity and reduced statements. |
| S4 | SAFE_TO_IMPLEMENT_IN_17.1 | Extract the shared statistics shell/sticky header/link presentation requested by the owner; remove only replaced duplicated component/CSS paths whose callers are migrated. Protect dataset SQL/time/filter semantics and visual quality. |
| S5 | SAFE_TO_IMPLEMENT_IN_17.1 | Add repeatable secret-safe read-only resource/corpus diagnostics and document the actual separate API/scheduler/TEI/Ollama topology. No telemetry inference, auto-start, prune or config change. |
| B1 | BENCHMARK_FIRST | E5 tokenization threads, queue/concurrency, batching and CPU-thread tuning. Current 27/512/8/16 are measurements, not proof of oversizing. Profile queue latency/throughput/anon before proposing settings. |
| B2 | BENCHMARK_FIRST | E5 INT8, FP16/BF16, OpenVINO, different runtime/device. Already ONNX/float32; no implementation authority, no precision/model substitution. |
| B3 | BENCHMARK_FIRST | Aggressive Ollama unloading/keep-alive or alias changes. No loaded duplicate exists now; measure loaded/cold/warm RAM/VRAM and first-answer latency before any proposal. |
| B4 | BENCHMARK_FIRST | Pool/overflow, work_mem, shared_buffers, connection caps. Five idle API connections and 128 MiB shared_buffers do not prove excessive memory. Include API + scheduler + administrative/concurrent tests; never treat effective_cache_size as allocation. |
| B5 | BENCHMARK_FIRST | Replace full knowledge hash/reverse reconciliation with revision-only fast paths. Current corpus is 33 knowledge docs; missing deletes/restarts would lose correctness. Preserve inventories until durable tombstone/closure proofs and workload benefit exist. |
| B6 | BENCHMARK_FIRST | Index removal/consolidation or new ANN indexes. Prefix-overlap candidates include search_chunks(document_id) vs unique(document_id,chunk_index), customer/system/dependency leading-key indexes. Not literal duplicate definitions; tiny current savings. Validate plans/FKs/future use first. No drops in this plan. |
| B7 | BENCHMARK_FIRST | Retention of inactive generations, old CloudVision images and rebuildable caches. Ownership/rollback eligibility/retention and unique disk savings must be proven; no automatic deletion in 17.1. |
| B8 | BENCHMARK_FIRST | General unused dependency/helper/asset pruning beyond S4. Static import/CSS searches are candidates, not removal proof; dynamic routes, CLI entrypoints and tests count as consumers. None newly approved for deletion. |
| F1 | FUTURE_PHASE_PROTECTED | DCI/org/catalog/curated-knowledge foundations and their indexes, even empty. |
| F2 | FUTURE_PHASE_PROTECTED | Active generation and recoverable rollback source/provenance; old generation cannot be reactivated without compatibility and fresh completeness/catch-up proof. |
| F3 | FUTURE_PHASE_PROTECTED | Local E5/Qwen artifacts, accepted test backend, migration history and operator recovery tools needed for offline/company cutover. |
| X1 | DO_NOT_DO | Lower retrieval quality/top-k, drop source/provenance/occurrences, change model/dimension/query wrapper, or skip deletes/freshness/locks to lower RAM. |
| X2 | DO_NOT_DO | Docker prune, cache drop, WSL reset or deleting unattached DB/unrelated digital-frame-ai volumes as CloudVision optimization. |
| X3 | DO_NOT_DO | Infer a leak or duplicate model from Docker PIDs, virtual memory or PostgreSQL slab; promise a multi-GiB saving from a ~16 MiB DB. |
| X4 | DO_NOT_DO | Index every table; fabricate service/team/knowledge data; rewrite classification/history to make the demo appear complete. |

A benchmark may recommend a later change but may not promote itself into implementation authority. Record a separate owner-approved decision before applying any B item. Resource reduction alone never closes a product correctness requirement.

## 8. Statistics and AI implementation work

### 8.1 Exact AI asset and scroll behavior

Use visual-references/new-background-ai.png exactly, copied into an appropriate local frontend asset when implementation is authorized. Record source/destination SHA-256 identity. It is the new owner-approved background, not a CSS approximation to page-ai2. Apply cover/center coherently; no tiled seams or washed-out overlays that erase its colors.

Preserve dark-blue navbar, readable hero/history, active session distinction, one composer, suggestions + composer + Send docked at the bottom, independent transcript/sidebar scrolling, last-message visibility and no dock/sidebar overlap. Test a genuinely overflowing conversation at 1449×1086 and 900×1000, not a two-message mock. Preserve exact per-message sources, failure statuses and reduced motion.

### 8.2 Team resolution

Change assignment_group/business_service are display TEXT; live 40 Changes show nine distinct groups, zero sys_id-shaped values. Display directly. Do not send Software through teams.servicenow_group_sys_id.

Incident: 100 rows, ten distinct groups, 14 NULL, 86 sys_id-shaped. Problem: 40 rows, eight groups, 14 NULL, 26 sys_id-shaped. Request: 21 rows, seven groups, one NULL, 20 sys_id-shaped. teams is empty. Therefore the current real data cannot yield genuine names through this local resolver; code cannot truthfully invent them.

For identity-storing datasets, aggregate first by stable identity, resolve once/batched afterward through services/analytics/common.py, render through features/teams/identity.ts. Preserve mapped/unmapped/ambiguous/none; duplicate identical names do not inflate counts; conflicting names never choose lowest id; unresolved identities remain distinguishable; NULL remains separate from unfiltered.

Fix any plumbing that discards available resolved names or collapses identities. Prove known mappings on cloudvision_test and report live unresolved coverage honestly.

#### 8.2.1 Product-owner authorization: authoritative ServiceNow group-name source

The owner requires the current “צוות לא ממופה” problem to be resolved truthfully in Phase 17.1 wherever the authoritative ServiceNow data exists.

If implementation-time discovery confirms all of the following:

1. Problem / Incident / Request `assignment_group` values are ServiceNow group reference sys_ids;
2. the existing CloudVision source mirrors do not already contain a trustworthy sys_id → group-name mapping;
3. the local product-owned `teams` table cannot resolve them without inventing Phase 21 organization data;

then Phase 17.1 IS AUTHORIZED to add the **minimum read-only ServiceNow `sys_user_group` source mirror required for display-name resolution**.

This is a source-authority extension, not Phase 21 organization management.

Required flow:

```text
ServiceNow sys_user_group
→ CloudVision read-only ServiceNow mirror
→ assignment_group sys_id resolution
→ shared analytics team resolver
→ Problems / Tickets / Requests charts, filters and tables
```

The implementation must use the existing ServiceNow discovery / registry / importer / compound-cursor / scheduler architecture. Do not build a one-off REST client.

Before modeling the mirror, run the accepted read-only discovery flow against `sys_user_group` and use only fields verified to exist. Expected minimum candidates are:

```text
sys_id
name
sys_updated_on
```

Add another source field only when discovery and an actual consumer prove it necessary.

Preserve:

- centralized GET-only transport;
- no ServiceNow POST/PUT/PATCH/DELETE;
- current compound `(sys_updated_on, sys_id)` cursor semantics;
- current conservative replay / exactification rules;
- per-page transaction and cursor atomicity;
- per-table failure isolation;
- source-publication behavior;
- shared scheduler cadence and locking;
- no DEVELOPMENT reset.

If this mirror is added, update all dataset registries/order/status/cadence guards and tests so the additional dataset participates in the same generic synchronization framework; do not special-case it outside the registry.

Do NOT:

- populate `teams` with synthetic or copied Phase 21 organization rows;
- create local placeholder groups;
- fuzzy-match names;
- infer a group from message/activity text;
- replace persisted source sys_ids with guessed display text;
- convert Changes, which already carry display text, to the new reference path.

Resolution semantics:

- known source sys_id → authoritative ServiceNow group name;
- unresolved non-NULL sys_id → `צוות לא ממופה · <stable-short-id>`;
- NULL assignment group → `ללא צוות`;
- grouping/filter identity remains the stable source identity;
- display text never becomes the grouping key.

Acceptance:

- known `assignment_group` sys_ids in Problem / Incident / Request display their real authoritative group names;
- two unresolved sys_ids remain two distinct buckets;
- NULL is separate from unresolved;
- team filters use stable identity;
- batched resolution / bounded queries, no N+1;
- source counts/aggregates are unchanged by label resolution;
- no organization-management semantics are introduced;
- ServiceNow remains structurally GET-only.

If read-only discovery proves that `sys_user_group` is unavailable or insufficient in the actual instance, do not fabricate a substitute. Mark only that source-resolution subtask BLOCKED with exact discovery evidence while preserving distinct unresolved identities.

### 8.3 Shared visual shell and links

Keep Changes as the accepted design source. Apply its page background/card/chart/table/control design to Problems/Tickets/Requests via shared composition, not four copies of CSS. Preserve each chart's actual backend contract and current-state panels that deliberately ignore selected ranges.

One sticky statistics header owns title, source-link mark, subtitle, טווח זמן, שם צוות and custom dates. Compare visual-references/sticky-header-changes.png and sticky-header-changes-custom-datetime.png. Full-width outer background and constrained inner content; below global nav, visible during actual scrolling, no obscured data or horizontal page overflow. Compact custom fields מתאריך / עד תאריך on the correct RTL side; do not resize main controls. Remove redundant visible שעון ישראל (קיץ) and הטווח שהוחל: שנה אחרונה copy, not timezone authority/accessibility labels.

Central public links target change_request, problem, incident, sc_req_item respectively; records use canonical sys_id and safe target/rel. Preserve scheme/host sanitization, no credentials, selected state/team/range equality, and ceil-to-source-second lower AND half-open upper bounds for fractional instants. Keep rolling last_week=now−7 days and last_month=now−30 days, one captured now, URL/custom state and app timezone. Do not impose a historical range on current-open snapshot panels.

Preserve Changes Top-10 eligibility/ranking BEFORE limit: canceled excluded, positive and zero eligible, NULL not forged into zero, deterministic ties, up to ten when eligible. Average/type completed-only semantics are not changed by sharing layout. Preserve independent chart/Top failure states, collapsed-body spacing, two-line text/full accessible text, palette category identity, all-series chartMotion once and reduced-motion handling.

Preserve Problem opened_at population, active authority, unknown states, explicit NULL-bucket drill-down, zero measured resolution, missing/negative exclusions, canonical counts, service catalog resolution and WhatsApp-only detail enrichment. Tickets/Requests retain their distinct opened/resolved/current-state capabilities.

## 9. Big Project direct-source redesign and two open findings

### 9.1 Visible unit, layout and membership

Keep /big-project outside the statistics TimeRangeProvider. Page/navigation: הפרויקט הגדול. Default canonical phrase is exactly הפרויקט הגדול, approved aliases NONE. Preserve shared Unicode normalization for SPACE/TAB/LF/CR/NBSP/narrow-NBSP, parameterized escaped literal matching. No semantic, fuzzy, embedding or LLM membership.

Exact section titles:
- הודעות WhatsApp על הפרויקט הגדול
- פעילויות על הפרויקט הגדול

At 1449×1086 show two usable side-by-side sections in the first viewport; at 900×1000 stack if required without page overflow. Independent filters/order/page state. Compact activity table retains all useful source fields, planned start/end, team/service/state/number/link and two-line titles; internal table scrolling is allowed. Remove panel__axis chips לפי מועד הדיון ב-WhatsApp and לפי מועד ההתחלה המתוכנן; preserve the distinct timestamp semantics in headings/accessible detail/API docs.

WhatsApp visible population becomes DIRECT canonical messages in the selected eligible current projection containing the phrase. One message = one item, even if repeated in occurrences/imports/groups. Two direct matching messages correlated with one Change are still two source messages, not two activities. Routine matching messages remain visible with truthful routine status. Nonmatching context remains available to internal grouping/correlation/search where required but is not dumped into the direct-message UI.

Remove giant digest presentation, .bp-event__digest and the “הצג את הודעות המקור (25)” full-group dump affordance. No AI summary or generated replacement of source text. Show source-backed text, sender where appropriate, application-timezone timestamp, optional safe correlation and accessible bounded expansion of that message's full text. Never destroy original source evidence to simplify the display.

Preserve cancelled qualifying Changes as project history. Inspect ALL positive Phase 09 Change identities before membership; candidate/confirmed positive, rejected not positive. Multiple surviving IDs attach to none even if only one qualifies. Duplicate references to the same ID are not ambiguity. Grouping remains occurrence-owned internally, and the source record remains the activity authority.

### 9.2 CV-17-004 — materialization

Current timeline.py constructs EvidenceMessage for every selected group before paging; deferring only RelatedChange is insufficient. The review's prior 105×5 case constructed 525 evidence objects for a one-item or beyond-end page.

Replace with:
lightweight selected-current membership + IDs/minimum text/timestamps needed for qualification
→ canonical dedup and correlation cardinality
→ deterministic ordering/full total
→ page slice
→ full source text/detail/DTOs only for selected visible items.

Prefer evolving the existing API coherently; do not leave a hidden heavy legacy UI call. Document the intentional change from group-event total to direct-message total and update typed envelopes/consumers/tests together. If a compatibility group endpoint remains, it too must honor bounded heavy materialization.

Limit 1–100 (default 25), offset≥0, deterministic timestamp + canonical identity tie-break, missing dates last; full total; no overlap across pages; escaped %, _, backslash queries. Qualification may scan lightweight rows because Phase 09 grouping is Python-owned; this does not license full heavy evidence/text DTO construction before slicing. Avoid N+1. For direct matching rows, use page IDs to load complete records. Do not mislabel full-body transfer as “lightweight” merely because it lacks a DTO class.

### 9.3 CV-17-005 — routine vs meaningful is NOT visibility

Build a deterministic, structural routine-template classifier, not a substring ban or AI classifier. Remove only known wrappers/speaker attribution/project phrase when assessing residual substance. A whole schedule/roll-call/start/end/approval/bridge template without substantive remainder is routine; a real result/error/blocker/decision on the same or next line is meaningful.

Mandatory routine-only cases include:
- הפרויקט הגדול בשעה 10:00
- מתחילים בפעילות הפרויקט הגדול
- הפעילות הסתיימה - הפרויקט הגדול
- approved notice, bridge open/close, one-line daily list
- צוות NOC כתבו:
  בוקר נפלא
  הפעילויות להיום:
  הפרויקט הגדול - תחילת פעילות בשעה 10:00

Mandatory meaningful cases include:
- סגירת ציר הפרויקט הגדול: הועברו 4 מתוך 6 שירותים, שני שירותים נותרו חסומים
- צוות NOC כתבו:
  הפרויקט הגדול - הסתיימה העברת 4 מתוך 6 השירותים,
  שני שירותים ממתינים לאישור אבטחת מידע
- הפעילות התחילה עבור הפרויקט הגדול.
  במהלך המעבר זוהתה תקלה בשירות SSO והצוות עבר למסלול חלופי.
- completed X of Y, remaining blockers, technical decision, migration progress, started+error and ended+impact.

Every direct phrase-bearing routine message remains visible once; it simply is not promoted as a progress milestone. Source text and edited/NOC attribution remain unchanged.

## 10. Automatic _chat.txt and permanent noise policy

### 10.1 Existing entrypoints and path

Current repository uses input-export/ (hyphen), not a newly invented input_export/ sibling. Resolve the existing configured directory and fixed _chat.txt path, document its absolute value and support the owner's replace/modify-in-place workflow. Do not select an unrelated newer export behind the owner's back. Existing selector/importer/CLI must remain usable for explicitly chosen imports.

Extend the one normal scheduler workflow after ServiceNow table work, not FastAPI startup and not another polling process. The currently stopped scheduler must be reported, and future authorized operation must deliberately start the canonical entrypoint. No automatic start during this planning review.

### 10.2 Durable, low-cost state machine

Use nanosecond mtime + size as a cheap candidate signature, not proof of new content. Specify a bounded periodic content-hash verification for timestamp-preserving same-size replacements (and always rehash on restart/uncertain identity); a filesystem signature cannot prove bytes are unchanged forever. Stream SHA-256 when first seen/metadata changed; check stat before/after hashing and parsing, bounded retry/defer if being copied. No sleep-loop reading half a file. Same-path modification must be found, not only a new filename.

Persist the successful content hash AND parser/fingerprint/noise/projection semantic version tuple, with monitored-path identity. A semantics change must not be hidden by an unchanged filesystem signature. Restart must revalidate durable state. Define recovery stages separately: import complete, projection/correlation published, search refresh owed/current. Never let an “unchanged file” shortcut suppress unfinished projection/index work.

Reuse import content+semantic identity and database uniqueness. Serialize monitor attempts across scheduler/manual races with an existing-scope or narrowly justified DB coordination lock; do not treat SELECT-then-INSERT as concurrency control. No unrelated process/Redis queue. Import can keep bounded durable batches; failed/in-progress content is not the selected successful projection. Retrying must converge to the same canonical IDs/occurrences.

The monitor must not expose the new selected import before its complete groups/correlation projection is publishable. Prove old-current → new-complete as one authoritative publication boundary, including source_import success/selection visibility; a successful import row alone must not produce an intermediate empty current projection. Design this with the existing snapshot eligibility and barrier rather than bypassing validation. Preserve manual import behavior explicitly and test readers/cutover during every stage.

After successful ingestion, invoke accepted grouping/correlation and publication. Only then acknowledge the projection stage. Index refresh is post-commit through existing SearchIndexService, failure-isolated and recoverable on a later unchanged cycle. The monitor must check owed work; it must not force full rebuilds or re-embed unchanged documents. Preserve periodic reverse eligibility/recovery where needed, rather than relying only on a transient hook.

Absent file: truthful no-input, not SN failure. Metadata changed but hash+semantics same and all stages current: no import, grouping, correlation or embedding. Parse/copy failure: old projection stays authoritative and no success acknowledgement. An empty/all-filtered export needs explicit complete-empty projection behavior; it must not accidentally keep stale old search content or treat an incomplete parse as a valid empty source.

Keep the monitored file in place. Existing importer does not move it on success; do not introduce destructive archive behavior. If archive provenance is required, copy verified bytes to an immutable content-addressed archive after success, with bounded retention explicitly approved, not moving/deleting the watched file.

Logs: trigger/cycle/import/path-safe identity, signature/hash prefix, no-op/retry reason, stage, filtered counts and elapsed_ms. No full message bodies, senders, secrets or database DSNs. WhatsApp failure does not roll back/alter successful SN tables or their cursors.

### 10.3 Permanent noise, not operational-message censorship

Filter BEFORE canonical persistence using typed parser/system context plus narrowly defined normalized exact/template matches:
- You deleted this message (exact normalized deletion notice).
- Full standard encryption/system banner.
- Genuine group membership added/joined/left/removed notices.

Do not filter ordinary authored messages because they contain “left”, “removed”, “approved”, “NOC”, a bridge keyword or operational start/end text. Operational routine messages are evidence, not ingestion noise.

Record counts by exclusion category and import reconciliation: parsed = retained occurrences + explicitly filtered logical messages, with malformed/copy errors separate. Bump relevant parser/noise semantics so identical historical bytes can be deliberately reprocessed under the new filter without bypassing dedup.

Existing cleanup is an owner-requested LOCAL data operation only during separately authorized implementation: exact target IDs/category evidence, pre-counts, protected dependency graph, verified restorable backup, disposable-DB migration proof, then scoped cleanup. Handle occurrence/group/link references, source-import audit and current projection, related source-record ownership and search retirement. Do not blindly cascade and declare success. Never delete a ServiceNow Problem/Change because linked noise was removed; never remove meaningful authored records or generic provenance. Report zero removals if none qualify.

## 11. Dependency-safe WhatsApp schema simplification

The product request covers exactly these eight columns of whatsapp_messages:
fingerprint; sender_normalized; normalized_text; metadata; kind; updated_at; fingerprint_version; reply_to_message_id.

All remain in scope. This is not an approved blanket DROP and is not claimed as a significant RAM saving: the entire live table with indexes is only 114,688 bytes.

| Column | Existing load-bearing role / required replacement proof |
|---|---|
| fingerprint | Unique canonical identity and ON CONFLICT target in repository.upsert_messages. Preserve identical canonical IDs across overlap/concurrency/restart; a content-hash-only import gate is not a replacement. |
| fingerprint_version | Mixed-scheme refusal and import semantic identity. Preserve versioned identity and migration safety; never mix schemes silently. |
| sender_normalized | Canonical fingerprint input, indexed sender representation and grouping consumers. Derive through the exact normalization seam or explicit tested replacement. |
| normalized_text | Canonical fingerprint/matching consumers. Retain original message_text; computed normalization must not collapse meaningful internal whitespace or punctuation. |
| metadata | All 25 live rows contain edited/noc_origin keys. Preserve these source-backed facts explicitly; JSON presence is not evidence of dead data. |
| kind | Authored/system separation enters fingerprint and correlation. Future filtering does not prove all historic/future records can safely be treated as authored. |
| updated_at | Inherited timestamp; prove no freshness, serializer, query or migration dependency before removing. Immutable canonical-row behavior is relevant but not sufficient alone. |
| reply_to_message_id | Self-FK, currently zero non-NULL rows; preserve potential reply/evidence contract or obtain explicit retirement decision. Zero current use does not prove obsolete. |

For EACH column, produce writer/reader/import/index/FK/AI/UI/migration/future-phase dependency rows, exact replacement, storage/call-cost assessment and tests. Possible designs may separate compact identity/provenance from display storage, but a new table that merely moves all columns with extra joins is not automatically simplification. A generated/expression key must reproduce the versioned Python normalization and concurrency semantics; do not guess PostgreSQL Unicode/hash equivalence.

Do not introduce an unreviewed replacement identity algorithm or silently rewrite historical classifications/correlations. Stable canonical IDs, source_import IDs and occurrence positions must survive. Show old/new identity parity on nonempty overlap, repeated canonical messages, edits, NOC/system, Unicode and concurrent imports.

Migration design gate:
1. Map all eight dependencies and choose a coherent replacement before code/migration edits.
2. Exercise nonempty legacy data in cloudvision_test; inspect upgraded/downgraded schema and all FK/unique checks.
3. Preserve count/projection/correlation/search invariants, apart from enumerated authorized noise removals.
4. Document irreversible cleanup separately from schema downgrade: downgrade cannot resurrect deleted data without backup.
5. Backup DEVELOPMENT, verify restore into a disposable target and approve exact destructive targets before any live migration. Never reset/truncate/dropdb DEVELOPMENT.
6. Append to current Alembic head; regenerate dictionary/model docs after shipping.
7. Report each column REMOVED or BLOCKED_FOR_CORRECTNESS with evidence. A blocked requested removal must not disappear from the report or be labeled complete; obtain an explicit product-owner amendment before accepting a retained column.

## 12. Execution sequence and correctness gates

A. Reconfirm branch/HEAD, Before/target/reference hashes, actual process ownership, DSN identity, Alembic head, source counts and current versions. Read current PHASES/PROJECT_SPEC and accepted Phase 09/10/15.5/15.8/16.1/17 amendments. Record unrelated untracked files without absorbing them.

B. Capture passive resource samples and full DB/AI/index inventory. Establish cold/warm benchmark procedure without changing current models. No deletion decision from age/count alone.

C. Deliver shared UI/links/team plumbing, exact AI asset and Big Project direct-message/page-bounded behavior. Prove CV-17-004/005 and accepted regressions before touching persistence.

D. Design importer state machine, filter policy and eight-column dependency replacement together; migration design review. Implement correctness first in isolated test DB, including publication/no-hook/delete/cutover races. Do not couple source success to embedding availability.

E. Implement S1–S5 optimizations only. Preserve full reconciliation safety and model semantics. Report benchmark candidates without applying them.

F. Execute controlled local cleanup/migration only after approved backup, tests and exact target checks; no ServiceNow writes or source reset. Record all affected rows/provenance and reverse-index reconciliation. The review itself performs none of this.

G. Re-run complete tests, real browser verification and before/after measurements. Update operational docs/audit artifacts from observed shipped behavior, not desired behavior. No automatic Git push.

## 13. Before/after measurement and quality protocol

Use matched processes, dataset/projection, model digest, code version and workload; record UTC sample times. Capture at least ten idle samples and repeated matched workloads, reporting min/median/max and cold/warm distinction. Current paired sample ranges in §4 are a seed baseline, not statistically justified hard limits.

Required BEFORE and AFTER:
- Docker CLI memory AND memory.current/stat: E5/DB anon/file/shmem/kernel/slab_reclaimable/swap; never count shmem twice.
- E5 PID/thread count, model/dtype/device, effective queue/batch/token settings, request/queue latency and throughput.
- Host/WSL working set/private memory separately, plus total Docker without summing host/guest.
- Ollama /api/ps, one model digest/aliases, idle vs loaded model RAM/VRAM, cold start and warm latency; GPU process attribution, not global usage alone.
- DB settings, actual connections and pools per process, peak checked-out/overflow, query count/duration and lock waits.
- Every table's rows/heap/index/TOAST/total; DB/cluster/WAL disk; vectors by generation; all index sizes/types.
- Docker images/containers/volumes/build-cache unique/shared disk, bind model cache and Ollama disk; repository generated directories.
- Work counters: imported/filtered/no-op files, full DTO count, rows/bytes fetched, projections rebuilt, index touched/skipped/embedded, recovery backlog.

Evidence-derived targets:
- E5 process count stays ONE, same float32 model/runtime/dimension; no additional resident model copy. Current idle anon ~7.116–7.118 GiB and Docker ~7.144 GiB are comparison baselines; NO promised GiB reduction under this authorization.
- DB anon ~45 MiB, shared_buffers 128 MiB and five idle API pooled connections are baselines, not targets to force downward. Separate changes in reclaimable slab from durable application savings.
- Docker headline ~10.204–10.213 GiB is observational. Report differences at matched load; do not force a fabricated 6 GB/8 GB target.
- S1: heavy off-page DTOs exactly zero; beyond-end page zero. For legacy grouped 105×5 probe, full evidence constructions fall from 525 to at most the selected group's five; direct-message contract materializes at most page size full items. Preserve totals/correlation.
- S2: fully current unchanged bytes/semantics cause zero import/projection/embedding work; metadata-only change may hash once. Owed failed work is not suppressed.
- S3: WhatsApp-only boundary lookup eliminates four unused mirror aggregate statements, preserving selected boundary byte-for-byte.
- S4: no extra per-widget network fan-out/N+1; visual behavior and per-panel counts unchanged.
- No increase in model/cache disk due to new worker/model copies; unrelated data loss is never a “saving”. Quantify unavoidable migration/audit/backup disk separately.

For any later benchmarked inference change, use a frozen representative Hebrew suite covering Changes/tickets/problems/requests, exact ServiceNow identifiers, WhatsApp, service dependencies and company-vs-general knowledge. Compare top-1/top-5 identities/overlap, ranking differences, grounded answer facts, correct citations, query/document text, completeness/freshness and latency/RAM/VRAM. No unproven “zero loss”. Same-semantics S1–S5 should not change embedding inputs or vectors at all; compare hashes and source sets. Intentional noise-source eligibility changes need explicit before/after membership expectations, not a blanket identical count.

## 14. RAG/version and retention gate

NO rebuild is necessary for UI-only or behavior-identical query optimization. Reuse current document builders and existing incremental publication. Do not bump retrieval-e5-instruct-v1 or re-embed the whole corpus because a UI digest disappears.

Noise/projection/schema work requires an explicit version assessment: if only selected source eligibility changes under the same document format, use current guarded refresh/reverse reconciliation; if normalized searchable content/framework semantics genuinely change, choose the appropriate document/projection version and isolated build/cutover after explicit approval. Preserve the active generation until current-boundary completeness succeeds. Never rebuild during this pre-phase review.

Keep active generation and rollback source/provenance. Generations 1–4 are not immediately compatible rollback choices for generation 5; retaining them is not permission to activate them blindly. No retention deletion is approved here: all old vector payload is only about 1.126 MB and cannot solve the memory observation. A future policy needs named protected generations, source reconstructability, backup, compatibility/freshness proof, confirmation and bounded cleanup that cannot race a writer/cutover.

## 15. Required validation for implementation

Use repository venv; destructive tests only on explicitly verified cloudvision_test; NEVER concurrent pytest processes against that DB.

Backend focused:
- CV-17-004 nonempty 105×5 plus direct-message >100, offset beyond end, full DTO construction counters and fetched-body bounds.
- CV-17-005 exact routine/meaningful cases; raw source preservation and routine visibility.
- Phrase default/no aliases/Unicode SQL-Python parity/escaped wildcards/canceled history.
- Canonical evidence dedup, all-positive ambiguity before membership, selected projection and no project-group leakage.
- Monitor absent/unchanged/hash-same/content-changed/same filename/restart/concurrent/partial copy/parser error/version bump/stage recovery.
- Typed noise classification including authored near-misses, empty successful filtered import and old-projection retirement.
- All eight-column upgrade/downgrade/identity/FK/provenance tests on populated data.
- Company revision A-late/B-new, equal-revision/different-text rejection, targeted/full parity, both dependency directions, delete/no-hook/restart/cutover/rollback.
- Real atomicity negative controls (mirror durable first AND cursor durable first), fresh DB connection verification; source second boundary/keyset/isolation.
- Team resolver duplicates/conflicts/none/distinct unresolved, no N+1; if `sys_user_group` is added, discovery/model/import/incremental cursor/cadence/status/GET-only tests plus real sys_id→name resolution for Problem/Incident/Request; Problem NULL drill-down and valid zero duration; Top-10 >10 positive/zero/NULL/canceled/ties.
- E5 exact raw-query wrapper/documents unprefixed/compatibility; Assistant message source replay; GET-only transport; safe UI-config.
- Conditional cloud_service_knowledge tests if its behavior changes; do not create fake content in DEVELOPMENT.

Then from backend: focused pytest suites; python -m pytest -m "not integration"; full python -m pytest against cloudvision_test; ruff check .; ruff format --check . . Run sequentially, report exact commands/counts/skips/failures; no past report counts as a run.

Frontend: focused AI/Changes/Problems/Tickets/Requests/KnowledgeSources/BigProject/TimeRange/team/link/motion/visual tests; npm run test:run; npx tsc --noEmit; npx eslint src tests --max-warnings=0; npm run build; npm run check:visual. Update only owner-changed visual targets; do not weaken pixel/behavior guards.

Real Chromium at 1449×1086 and 900×1000: AI long independent scroll and dock, exact image paint, every statistics page custom/sticky/live routes, independent loading/error/empty/zero/unavailable, direct WhatsApp visibility, no group digest, side-by-side Big Project, independent pagers, full text, RTL, keyboard, no console errors/page overflow. Also compare Asia/Jerusalem versus America/Los_Angeles browser contexts with midnight-crossing fixtures; business timestamps must match app timezone. Use isolated fixture/API/browser tests where live data is thin; never manufacture DEVELOPMENT rows.

Mutation sensitivity must prove guards fail for removed phase predicate, removed dedup, old full-DTObeforepage path, old boilerplate regex, lost raw query, weakened revision/equality/atomicity, old timezone, wrong NULL filter and dropped chart motion. Use a disposable test copy or in-memory seam where possible; no permanent mutation or concurrent test snapshot.

## 16. Acceptance and final implementation report

No P0/P1/P2 remains in changed contracts; CV-17-004 and CV-17-005 independently closed; all original required outcomes addressed, every requested column explicitly resolved or owner-amended; source/AI quality unchanged except approved noise eligibility; full tests/browser green; resource before/after truthful; no unauthorized benchmark cleanup.

Future implementation report must include:
repository/branch/HEAD/Alembic; exact AI asset hashes and both viewports; team identity coverage and, if used, `sys_user_group` discovery/mirror/sync proof; shared statistics/sticky/link parity; Big Project direct-message totals/layout/no-digest; separate CV-17-004/005 proofs; monitor/recovery state; noise categories/pre-post/backup; eight-column disposition and migration proof; cloud_service_knowledge root cause; full table/index/AI coverage audit; decision-register outcomes; full resource before/after including loaded-Qwen measurement limitations; tests and browser commands/results; docs; remaining blockers; boundaries and stable snapshot.

Git delivery status must say NO COMMIT / NO PUSH unless separately authorized. Do not require HEAD==origin while the owner is reviewing uncommitted planning documents.

Only after all required work is actually complete:
CLOUDVISION PHASE 17.1 COMPLETE — READY FOR INDEPENDENT REVIEW
Otherwise:
CLOUDVISION PHASE 17.1 INCOMPLETE — REMEDIATION REQUIRED

## Appendix A — Live table utilization baseline

Snapshot counts/sizes are evidence, not fixtures or permission to delete. Bytes include ordinary PostgreSQL allocation granularity. TOAST total includes its own index and is already included in Total bytes, not additional disk. Heap + indexes + TOAST need not equal total because auxiliary forks also contribute. Retention is dependency/owner based, not a new automatic expiration policy.

| Table | Rows | Heap bytes | Index bytes | TOAST total bytes | Total bytes | Disposition | Writer | Readers / AI | Retention / protection |
|---|---:|---:|---:|---:|---:|---|---|---|---|
| ai_conversations | 47 | 16384 | 32768 | 8192 | 81920 | PRODUCT_LOCAL | Assistant/session API | History/sidebar; not RAG | Retain session trail/soft-delete policy; no automatic purge |
| ai_message_sources | 204 | 49152 | 49152 | 8192 | 131072 | PROVENANCE | Assistant evidence persistence | Live/reopened source cards; not independent RAG | Preserve complete message-local evidence, even if index generation changes |
| ai_messages | 126 | 57344 | 32768 | 8192 | 122880 | PRODUCT_LOCAL | Assistant turn persistence | History/generation context; not RAG | Preserve raw questions, answers and message IDs |
| alembic_version | 1 | 8192 | 16384 | 0 | 24576 | PROVENANCE | Alembic only | Migration tooling, not AI/UI content | Never manual edit; technical schema authority |
| change_classifications | 81 | 57344 | 49152 | 8192 | 147456 | PROVENANCE | Classifier/ChangeForge | Effective Change/provenance/freshness; indirectly RAG | Retain accepted/rejected/pending history and FK vocabulary |
| change_request | 40 | 49152 | 114688 | 8192 | 204800 | ACTIVE_SOURCE | GET sync + ChangeForge derived writer | Changes/Big Project/Assistant SQL/RAG | Retain fixed-baseline/future population and source/derived separation |
| change_state_history | 65 | 8192 | 81920 | 8192 | 98304 | AUDIT_ONLY | Sync transition recorder | Audit/accepted history consumers | Not actual-timing authority; preserve provenance/future analytics |
| change_type_values | 14 | 8192 | 16384 | 0 | 24576 | IDENTITY | Historical migrations/taxonomy | Classification FK; no separate RAG | Seven active Hebrew + seven inactive historic keys; do not purge by active=false |
| changeforge_cutover | 1 | 8192 | 16384 | 8192 | 32768 | PROVENANCE | Controlled cutover workflow only | Sync/classifier fence and bootstrap | Retain singleton and stages; no repeat cutover |
| cloud_service_dependencies | 0 | 0 | 32768 | 8192 | 40960 | KNOWLEDGE | Knowledge dependency API | Graph/UI and service profiles | Retain both directions, RESTRICT source FKs; zero valid |
| cloud_service_knowledge | 0 | 0 | 16384 | 8192 | 24576 | KNOWLEDGE | Knowledge PUT/editor | Service detail and profile RAG | Human-authored content; zero valid, no fabricated seed |
| cmdb_ci_service | 25 | 8192 | 81920 | 8192 | 98304 | ACTIVE_SOURCE | GET catalog sync | Catalog/service labels/derived profile | Sole service authority; no direct generic RAG duplicate |
| company_search_revisions | 25 | 8192 | 32768 | 0 | 40960 | AI_INFRA | Authoritative company/catalog transaction | Index freshness/stale-worker guard | Preserve monotonic revisions; not independent knowledge |
| conversation_group_messages | 48 | 8192 | 65536 | 0 | 73728 | PROVENANCE | Phase 09 projection publisher | Grouping/detail/correlation/RAG | Occurrence membership cannot be replaced by lossy canonical-only uniqueness |
| conversation_groups | 2 | 8192 | 65536 | 8192 | 81920 | DERIVED | Phase 09 projection publisher | Current WhatsApp context, Big Project, RAG | Versioned/reconstructable with sources; preserve selected projection/rollback |
| customer_system_services | 0 | 0 | 32768 | 8192 | 40960 | KNOWLEDGE | System-service API | Blast radius/profile builders/UI | Source service FK restricted; zero valid |
| customer_systems | 0 | 0 | 24576 | 8192 | 32768 | KNOWLEDGE | System CRUD | UI/customer/system/service profiles | Owner relationship and delete closure; zero valid |
| customers | 0 | 0 | 24576 | 8192 | 32768 | KNOWLEDGE | Customer CRUD | UI/customer/system/service profiles | Not ServiceNow company reference catalog; zero valid |
| dci_links | 0 | 0 | 40960 | 8192 | 49152 | FUTURE_PHASE_RESERVED | Future Grafana workflow | Future Phase 19/20/22 | Protect source geometry and site FKs; no DCI now |
| dci_observations | 0 | 0 | 40960 | 8192 | 49152 | FUTURE_PHASE_RESERVED | Future Grafana observations | Future status/history analytics | Protect timestamp/dedup indexes; zero not obsolete |
| dci_sites | 0 | 0 | 16384 | 8192 | 24576 | FUTURE_PHASE_RESERVED | Future site configuration | Future topology | Do not fake four demo sites |
| incident | 100 | 49152 | 114688 | 8192 | 196608 | ACTIVE_SOURCE | GET sync | Tickets SQL/Assistant/RAG | Customer tickets, active/current versus opened/resolved axes |
| knowledge_documents | 8 | 32768 | 81920 | 8192 | 147456 | KNOWLEDGE | Offline pack importer | Knowledge library/Assistant general RAG | Preserve pack/version/license/supersede/retire history |
| knowledge_imports | 1 | 8192 | 49152 | 8192 | 65536 | PROVENANCE | Offline pack importer | Operator/library provenance | Not independent AI documents; retain reconstructability |
| message_record_links | 0 | 0 | 32768 | 8192 | 40960 | PROVENANCE | Phase 09 exact correlation | Problem detail/Big Project/RAG context | Zero links valid; statuses/evidence owner/version protected |
| org_relationships | 0 | 0 | 24576 | 0 | 24576 | FUTURE_PHASE_RESERVED | Future Phase 21 organization | Future organization consumers | Protect role relationships; do not seed now |
| org_units | 0 | 0 | 24576 | 8192 | 32768 | FUTURE_PHASE_RESERVED | Future Phase 21 organization | Team resolution foundation/future org UI | Protect hierarchy |
| people | 0 | 0 | 24576 | 8192 | 32768 | FUTURE_PHASE_RESERVED | Future Phase 21 organization | Future people/roles | One human identity, not placeholder users |
| problem | 40 | 16384 | 98304 | 8192 | 147456 | ACTIVE_SOURCE | GET sync | Problem SQL/detail/Assistant/RAG | Internal faults; WhatsApp cannot create/duplicate |
| sc_req_item | 21 | 16384 | 98304 | 8192 | 147456 | ACTIVE_SOURCE | GET sync | Requests SQL/Assistant/RAG | No invented completion timestamp |
| search_chunks | 599 | 237568 | 106496 | 2875392 | 3244032 | AI_INFRA | Guarded indexer/reconciler | pgvector retrieval | Atomic per-document replacement; preserve active/rollback |
| search_documents | 599 | 294912 | 212992 | 8192 | 548864 | AI_INFRA | Guarded indexer/reconciler | Retrieval/freshness/completeness | Do not recursively index documents into themselves |
| search_index_generations | 5 | 8192 | 65536 | 8192 | 81920 | AI_INFRA | Generation coordinator | Compatibility/activation/rollback | No blind retention or inactive activation |
| source_imports | 3 | 8192 | 49152 | 8192 | 65536 | PROVENANCE | WhatsApp/initial import | Current projection/status/restart | Content+semantic identity; preserve archive/provenance |
| source_records | 226 | 32768 | 98304 | 0 | 155648 | IDENTITY | Mirror registration | Exact correlation/source identities | Canonical table-scoped source reference; no duplicate AI source |
| sync_runs | 667 | 434176 | 122880 | 8192 | 598016 | AUDIT_ONLY | Sync/import audit | Status/operator diagnosis | 667 rows/598016 bytes: no justified emergency purge |
| sync_state | 5 | 8192 | 32768 | 0 | 73728 | PROVENANCE | Sync page transaction | Incremental cursor/restart/status | Five per-dataset cursors; never reset for cleanup |
| team_memberships | 0 | 0 | 24576 | 0 | 24576 | FUTURE_PHASE_RESERVED | Future Phase 21 organization | Future team/person roles | Protect relationships; no invented teams |
| teams | 0 | 0 | 24576 | 8192 | 32768 | FUTURE_PHASE_RESERVED | Future owner/Phase 21 mappings | Current batched reference-name resolver | Zero explains unmapped labels; no auto-created organization rows |
| whatsapp_message_occurrences | 48 | 8192 | 49152 | 8192 | 65536 | PROVENANCE | Importer batches | Selected projection/groups/evidence | 48 occurrences are not 48 independent logical messages |
| whatsapp_messages | 25 | 16384 | 65536 | 8192 | 114688 | ACTIVE_SOURCE | Canonical importer | Current projection/Big Project/RAG context | 25 canonical messages; preserve identity/source text; only explicit noise cleanup |

## Appendix B — Index inventory and review disposition

All 145 public indexes were enumerated from pg_index/pg_get_indexdef. No ANN index exists. Preserve every current index pending the B6 plan/constraint/future-use gate. The following names provide a complete remeasurement checklist; bytes are in Appendix A per table. Prefix overlap is not proof of interchangeable constraint, sort, selectivity or write cost.

- ai_conversations: ix_ai_conversations_activity, pk_ai_conversations.
- ai_message_sources: ix_ai_message_sources_message, pk_ai_message_sources, uq_ai_message_sources_evidence.
- ai_messages: ix_ai_messages_conversation, pk_ai_messages.
- alembic_version: alembic_version_pkc.
- change_classifications: ix_change_classifications_change_sys_id, pk_change_classifications, uq_change_classifications_current.
- change_request: ix_change_request_assignment_group, ix_change_request_db_change_type, ix_change_request_number, ix_change_request_planned_window, ix_change_request_sys_updated_on, ix_change_request_u_state, pk_change_request.
- change_state_history: ix_change_state_history_change_sys_id, ix_change_state_history_new_state, ix_change_state_history_observed_at, pk_change_state_history, uq_change_state_history_transition.
- change_type_values: pk_change_type_values.
- changeforge_cutover: pk_changeforge_cutover.
- cloud_service_dependencies: ix_cloud_service_dependencies_dependent, ix_cloud_service_dependencies_required, pk_cloud_service_dependencies, uq_cloud_service_dependencies_edge.
- cloud_service_knowledge: pk_cloud_service_knowledge, uq_cloud_service_knowledge_service.
- cmdb_ci_service: ix_cmdb_ci_service_assignment_group, ix_cmdb_ci_service_name, ix_cmdb_ci_service_number, ix_cmdb_ci_service_sys_updated_on, pk_cmdb_ci_service.
- company_search_revisions: ix_company_search_revisions_updated, pk_company_search_revisions.
- conversation_group_messages: ix_conversation_group_messages_message_id, ix_conversation_group_messages_occurrence_id, pk_conversation_group_messages, uq_conversation_group_occurrence.
- conversation_groups: ix_conversation_groups_source_import_id, ix_conversation_groups_started_at, pk_conversation_groups, uq_conversation_groups_scope.
- customer_system_services: ix_customer_system_services_service, ix_customer_system_services_system, pk_customer_system_services, uq_customer_system_services_pair.
- customer_systems: ix_customer_systems_customer, pk_customer_systems, uq_customer_systems_name_per_customer.
- customers: ix_customers_name, pk_customers, uq_customers_key.
- dci_links: ix_dci_links_link_type, ix_dci_links_site_a_id, ix_dci_links_site_b_id, pk_dci_links, uq_dci_links_link_key.
- dci_observations: ix_dci_observations_link_status, ix_dci_observations_observed_at, pk_dci_observations, uq_dci_observation_point, uq_dci_observations_source_key.
- dci_sites: pk_dci_sites, uq_dci_sites_site_key.
- incident: ix_incident_assignment_group, ix_incident_number, ix_incident_opened_at, ix_incident_priority, ix_incident_state, ix_incident_sys_updated_on, pk_incident.
- knowledge_documents: ix_knowledge_documents_import, ix_knowledge_documents_technology, pk_knowledge_documents, uq_knowledge_documents_current, uq_knowledge_documents_version.
- knowledge_imports: ix_knowledge_imports_pack, ix_knowledge_imports_status, pk_knowledge_imports.
- message_record_links: ix_message_record_links_confidence, ix_message_record_links_source_record_id, pk_message_record_links, uq_message_record_pair.
- org_relationships: ix_org_relationships_org_unit_id, ix_org_relationships_person_id, pk_org_relationships.
- org_units: ix_org_units_parent_unit_id, pk_org_units, uq_org_units_unit_key.
- people: ix_people_display_name, pk_people, uq_people_external_key.
- problem: ix_problem_assignment_group, ix_problem_number, ix_problem_opened_at, ix_problem_state, ix_problem_sys_updated_on, pk_problem.
- sc_req_item: ix_sc_req_item_number, ix_sc_req_item_opened_at, ix_sc_req_item_priority, ix_sc_req_item_state, ix_sc_req_item_sys_updated_on, pk_sc_req_item.
- search_chunks: ix_search_chunks_document_id, pk_search_chunks, uq_search_chunks_position.
- search_documents: ix_search_documents_generation_status, ix_search_documents_hash, pk_search_documents, uq_search_documents_source.
- search_index_generations: ix_search_index_generations_compatibility, ix_search_index_generations_status, pk_search_index_generations, uq_search_index_generations_active.
- source_imports: ix_source_imports_source_name_content_hash, pk_source_imports, uq_source_imports_identifier.
- source_records: ix_source_records_number, pk_source_records, uq_source_records_identity.
- sync_runs: ix_sync_runs_parent_run_id, ix_sync_runs_source_name_source_table, ix_sync_runs_started_at, ix_sync_runs_status, pk_sync_runs.
- sync_state: pk_sync_state, uq_sync_state_source.
- team_memberships: ix_team_memberships_person_id, ix_team_memberships_team_id, pk_team_memberships.
- teams: ix_teams_org_unit_id, pk_teams, uq_teams_team_key.
- whatsapp_message_occurrences: ix_whatsapp_message_occurrences_message_id, pk_whatsapp_message_occurrences, uq_whatsapp_occurrence_position.
- whatsapp_messages: ix_whatsapp_messages_message_timestamp, ix_whatsapp_messages_sender_normalized, pk_whatsapp_messages, uq_whatsapp_messages_fingerprint.

## Appendix C — Evidence and scope of this planning review

Read-only evidence: Git inventory/status/history; AST scan of 393 tracked Python files; model/migration/route inventory; PostgreSQL READ ONLY catalog/count transactions (all 40 model column sets, 37 FKs, 145 indexes); local Docker inspect/top/stats/cgroup/smaps/disk/log reads; E5 GET /info; Ollama GET /api/ps and /api/tags; Windows process/GPU inspection; directory-size enumeration; current source, test and historical correction contracts; exact new background inspected visually. No inference, ServiceNow request, runtime start/stop, migration, RAG job or test-database write was used for this planning audit.

Limits: no allocator-level E5 attribution, no loaded-Qwen latency/memory experiment, no owner-approved cache/volume retention, and no long-run workload benchmark. Those gaps block applying B-class tuning, not this conservative planning package. Static dead-code candidates were not promoted to proven deletions. Current live row counts are not evidence that an entire source is semantically complete; implementation must re-prove hashes, eligibility and source freshness. No earlier test report is presented as a test run made by this planning review.
