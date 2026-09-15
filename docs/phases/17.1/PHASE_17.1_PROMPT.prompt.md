# Phase 17.1 — Execution prompt for site, source-data and efficiency stabilization

## 1. Read first and distinguish planning from execution

Work in C:/VSCode Projects/CloudVision. Read PHASE_17.1_PROMPT.implementation.md completely before making any implementation change. This prompt and that specification are one binding package.

The package was rewritten after a read-only pre-phase audit on 2026-09-13 against phase-17-big-project-timeline at 8b044f2906010cdff4323cdf3dc64fa91d8af389. The accepted Phase 16.1 base is 303244f. Reconfirm the actual snapshot; do not assume old runtime processes match disk.

This file is not evidence that Phase 17.1 has been implemented. Implementation starts only after the owner separately authorizes it. During the pre-phase rewrite only the two target planning documents may change. The Before files, source, tests, migrations, .env, DB, ServiceNow, RAG, Docker and models must remain untouched.

NO PUSH. Do not run git add, git commit, git push, git merge, git reset --hard or git clean under this planning authorization. The older Before prompt's automatic push instruction is superseded. Future Git publication requires an explicit separate instruction, even after implementation/tests succeed. Do not absorb unrelated untracked Before prompts or visual references into a commit automatically.

At review time all four docs/phases/17.1 files were untracked, although the request called the target pair tracked. Report that truthfully; do not stage files to make the description appear true.

When implementation is authorized, use phase-17.1-site-data-stabilization. Do not merge to main, start Phase 18+, create 17.1.1/17.2, build DCI or create Phase 21 organization-management data.

## 2. First implementation checkpoint

Before code:
1. Read current docs/PHASES.md and docs/PROJECT_SPEC.md, this package, and relevant accepted Phase 09/10/15.5/15.8/16.1/17 corrections.
2. Verify branch, HEAD, origin, accepted ancestors, tracked changes, untracked inputs and git diff --check.
3. Identify real API/Vite/scheduler/Ollama/TEI processes, command lines and ownership. Do not kill all Python/node processes.
4. Verify repository venv, DEVELOPMENT DSN identity, live Alembic head, full source/provenance counts, active RAG identity/composition and model configuration.
5. Recollect the resource baseline below. Existing implementation reports are context, never proof.
6. Identify every caller of any shared helper/component being changed. An old phase paragraph does not supersede later accepted behavior.

Current schema baseline is 0023_watermark_sys_id; append migrations only if the dependency-safe schema plan requires them. Do not alter historical migrations or repeat ChangeForge cutover.

## 3. Required product outcomes — none optional by omission

Deliver all of these coherently:
- Exact new AI background and intact history/transcript/dock/composer.
- Statistics team-resolution plumbing with truthful identity semantics.
- Changes visual design reused on Problems/Tickets/Requests.
- One shared sticky statistics title/subtitle/source/range/team/custom-date header.
- Correct safe ServiceNow links and source-population parity.
- Big Project two desktop sections: direct phrase-bearing WhatsApp messages and ServiceNow activities.
- No giant WhatsApp digest or full conversation evidence dump in that direct-source UI.
- CV-17-004: page-bounded heavy evidence/materialization.
- CV-17-005: routine-template recognition without suppressing meaningful progress.
- Automatic modified-file detection for the same _chat.txt path.
- Permanent narrowly defined WhatsApp system/noise filtering, including safe existing-data reconciliation.
- Dependency-safe resolution of all eight requested WhatsApp column removals.
- cloud_service_knowledge root-cause investigation.
- Complete database/table/index utilization and AI/search coverage audits.
- Safe efficiency items S1–S5 only, measured before/after without product-quality loss.

A requirement that is unsafe/unprovable must be explicitly BLOCKED with the missing evidence/owner decision. Never quietly delete it from scope or claim it complete through a cosmetic workaround.

## 4. Resource facts to remeasure, not assumptions to optimize against

The owner's roughly 10.41 GB Docker observation does not mean PostgreSQL owns 3 GB of private data.

Observed:
- E5 Docker ~7.144 GiB; cgroup ~7.232–7.234 GiB; anon ~7.116–7.118 GiB; file ~94 MiB; one router, 85 threads.
- E5 is CPU TEI 1.9.3, ALREADY ONNX, float32, multilingual-e5-large-instruct, 1024 application dimensions. /info reports 27 tokenizers, 512 concurrent request ceiling, 16384 batch tokens, effective batch requests 8, client batch 32 and max input 512. Application HTTP batch=16, indexing batch=50, source batch=500 are separate layers.
- DB Docker ~3.060–3.069 GiB; anon ~45 MiB; file ~241.5 MB including ~60.95 MB shmem; ~2.89–2.90 GiB reclaimable kernel slab. No evidence this is shared_buffers or a pgvector heap leak.
- PostgreSQL: shared_buffers 128 MiB, work_mem 4 MiB, maintenance_work_mem 64 MiB, max_connections 100; effective_cache_size 4 GiB is an estimate, not allocation.
- QueuePool defaults 5 retained +10 overflow per process, lazily created. Five idle API connections were observed. Separate processes own separate pools.
- Ollama has one installed qwen3:8b digest (~5.225 GB, Q4_K_M); both slots point to it. /api/ps was empty, so NO loaded-Qwen RAM/VRAM baseline was fabricated. App/controller + server are not duplicate model residency.
- Total Docker CLI ~10.204–10.213 GiB. Host/WSL and guest figures overlap; never add them.
- DEVELOPMENT ~16.05 MiB, all indexes ~2.18 MiB, active vector payload ~0.919 MiB. No ANN index exists.
- Active generation 5 currently has 235 documents/chunks, not historical 125: 40 Changes, 100 Tickets, 40 Problems, 21 Requests, 25 company service profiles, eight general knowledge documents and one WhatsApp conversation.
- Four superseded generations have 91 documents each; old vector payload totals only ~1.126 MB. Retention deletion cannot solve the RAM observation.
- Docker images/cache share layers. Build cache ~1.994 GB is almost entirely shared; private ~553 kB. E5 bind cache ~2.1 GiB and Qwen blob are outside Docker volume totals.
- No scheduler was running during measurement. Future startup must be explicit through the canonical scheduler process, not inferred from successful Uvicorn startup.

Treat detailed bytes/table inventory/index names in the implementation specification as the baseline evidence. Recollect them at execution; legitimate new source rows do not invalidate the plan.

## 5. Optimization authority — exactly four classes

Every new optimization decision must have exactly one class and an evidence entry.

### SAFE_TO_IMPLEMENT_IN_17.1

Only these are presently approved as binding optimization work:
- S1: CV-17-004, remove off-page heavy evidence construction without changing qualification/correlation/totals.
- S2: signature/content-hash/semantic-version aware _chat.txt no-op behavior, preserving pending recovery.
- S3: separate the WhatsApp-only boundary lookup from capture_boundary's four unrelated ServiceNow MAX queries, while sharing the exact existing snapshot/version resolver.
- S4: the product-requested shared statistics shell, replacing proven duplicated presentation paths without altering SQL populations.
- S5: reproducible secret-safe resource/corpus diagnostics and accurate process/deployment documentation; no lifecycle/tuning/prune side effects.

### BENCHMARK_FIRST

Do not implement automatically:
E5 thread/queue/batch tuning; INT8/FP16/BF16/OpenVINO/device/runtime changes; aggressive Qwen unloading/keep-alive; DB pools/buffers/work_mem/caps; replacing full knowledge/reverse reconciliation; index deletion or ANN addition; generation/image/cache retention; general unused dependency/asset/helper pruning.

A benchmark recommendation does not authorize its own deployment. No precision/model/runtime change is a “zero-loss” assumption. Preserve retrieval-e5-instruct-v1 and search-documents-v2 compatibility; the exact raw-question E5 wrapper and unprefixed documents in the implementation specification remain binding. E5 is already ONNX; do not pretend to introduce that optimization.

### FUTURE_PHASE_PROTECTED

Preserve DCI/org/knowledge foundations, source history, canonical identity/provenance, active/rollback data, offline model artifacts, migrations and recovery tooling required by Phases 18–25. Zero rows or no recent scans is not obsolescence.

### DO_NOT_DO

No Docker prune, WSL reset/cache drop, unrelated-volume deletion, dropped source/history/evidence, reduced retrieval quality/coverage, blind table indexing, fabricated teams/services, changed models/dimensions/query wrapper, weakened cursor/barrier/atomicity, or unverified promise of multi-GB savings.

Do not add unrelated cleanup because the phase is called stabilization.

## 6. Exact AI background and scroll layout

Use visual-references/new-background-ai.png as exact artwork, copied to a local tracked frontend asset only during implementation. Source/destination hashes must match. Do not recreate it with CSS gradients. Keep coherent cover/center rendering and readability.

Preserve:
- dark-blue global nav;
- hero/history color/readability and active conversation;
- single composer;
- suggestions, composer and Send at bottom;
- independently scrolling transcript and history;
- last message fully reachable, no dock overlap with sidebar;
- no whole-page scroll that loses the dock;
- no horizontal overflow, duplicate composer or message/source replay regression.

Use actual overflowing conversation content at 1449×1086 and 900×1000. No session messages may leak another message's sources. Do not change AI content policy or model plumbing to deliver a background.

## 7. Statistics team labels, shared design and sticky header

Change stores assignment_group and business_service DISPLAY TEXT. Keep direct names; do not map Software through a sys_id relation.

Problem/Incident/Request store assignment_group reference identities. Aggregate on stable identity BEFORE batched resolution; reuse backend services/analytics/common.py and frontend features/teams/identity.ts. Preserve four mapping states, duplicate-safe counts, truthful distinct short-id fallback and explicit NULL.

Live `teams` currently has zero rows, so names must not be manufactured. The owner nevertheless requires the current `צוות לא ממופה` problem to be resolved truthfully wherever ServiceNow has the authoritative names.

### Authoritative `sys_user_group` fallback is explicitly authorized

If implementation-time read-only discovery confirms that Problem / Incident / Request `assignment_group` values are ServiceNow group sys_ids and no accepted existing mirror can resolve them, Phase 17.1 MAY add a minimal authoritative ServiceNow `sys_user_group` mirror.

This is NOT Phase 21 organization management.

Required architecture:

```text
ServiceNow sys_user_group
→ normal CloudVision read-only ServiceNow mirror
→ stable assignment_group sys_id → authoritative group name
→ shared analytics resolver
→ Problems / Tickets / Requests
```

Use the existing ServiceNow discovery/registry/importer/cursor/scheduler framework. No one-off REST client.

Discover fields first. Mirror only verified fields required for display identity, expected to be minimally:

```text
sys_id
name
sys_updated_on
```

unless the real instance proves another field is necessary.

Preserve the same GET-only transport, compound cursor, per-page atomicity, replay/exactification behavior, scheduler lock/cadence, per-table failure isolation and source-publication semantics used by the current ServiceNow datasets.

If the mirror is added, update generic dataset registry/import/sync/status/order/cadence guards and their tests. Do not special-case it outside the normal synchronization path.

Do not:

- seed or repurpose `teams` as fake Phase 21 organization data;
- create placeholder groups;
- fuzzy-match group names;
- infer teams from descriptions/WhatsApp;
- rewrite source sys_ids to guessed names;
- route Changes through this path when Changes already contain display text.

Final semantics:

```text
known sys_id      → real authoritative ServiceNow group name
unknown sys_id    → צוות לא ממופה · <stable-short-id>
NULL              → ללא צוות
filter/group key  → stable source identity
```

Known names must resolve in a batched/no-N+1 path and aggregation totals must remain unchanged.

If `sys_user_group` is genuinely unavailable/insufficient, report the exact read-only discovery blocker rather than inventing data; only then may truthful distinct unresolved labels remain.

Apply Changes' accepted design to the other three statistics pages. Extract shared shell/header/presentation, not shared fake analytics. Keep distinct current-state/opened/resolved axes and endpoint contracts.

Use references:
- visual-references/sticky-header-changes.png
- visual-references/sticky-header-changes-custom-datetime.png

Sticky region contains title, source-link mark, subtitle, טווח זמן, שם צוות and custom dates, below the global navbar. Match accepted Changes layout/card/chart/table/control family. Compact מתאריך / עד תאריך fields on the correct RTL side; main controls stay their intended size. Remove redundant visible שעון ישראל (קיץ) and הטווח שהוחל: שנה אחרונה, not configured timezone or accessible labels. Verify actual scroll, not only position:sticky class.

Keep independent loading/error/empty/successful-zero/unavailable states, Top disclosure failure isolation and collapsed spacing, two-line activity names/full text, exact chart category identity, single chartMotion per Bar/Line/Area and real reduced-motion behavior.

Preserve Changes Top-ten canceled exclusion BEFORE ranking, zero eligibility, NULL distinctness and deterministic ties/refill. Do not reinterpret the accepted Top population from an old completed-only route summary. Preserve completed-only averages/type groups and their accepted axis.

Problem: opened_at range, active open authority, raw/unknown state truth, explicit any/value/NULL drill-down, measured zero resolution valid, missing/negative unavailable, distinct canonical count, no WhatsApp aggregation multiplication. Tickets/Requests preserve valid raw state/priority/urgency and supported time axes, not fabricated closure metrics.

## 8. Central ServiceNow links and time

Use the safe configured public host, never credentials/private Settings. Exact table mapping:
Changes → change_request; Problems → problem; Tickets → incident; Requests → sc_req_item.
Record navigation uses canonical sys_id, target=_blank and rel=noopener noreferrer.

Preserve lifecycle link/dashboard population equality: state/team/from/to and other shared filters; UTC/local/DST transitions; ceil fractional lower and exclusive upper bounds to the source's whole-second precision. Never truncate rolling instants to YYYY-MM-DD.

last_week = captured now −7 days → same now.
last_month = captured now −30 days → same now.
No re-render query-key churn, future expansion or browser-local timezone authority. Preserve custom date, URL, Back/Forward and explicit NULL filter behavior. Current-open snapshot panels remain outside a historical date filter.

## 9. Big Project UX: direct source messages, not giant digest

Keep canonical phrase הפרויקט הגדול, no approved aliases; ship default without .env. Preserve exact normalized adjacent-phrase matching across the six accepted whitespace characters, SQL/Python parity, wildcard escaping and canonical dedup.

Exact section titles:
הודעות WhatsApp על הפרויקט הגדול
פעילויות על הפרויקט הגדול

Side-by-side usable desktop sections at 1449×1086; responsive 900×1000 may stack. Independent request/loading/error/filter/pager state. Activities retain compact readable fields, planned start/end, state/team/service/source link and all qualifying canceled history. No whole-table browser filtering.

Remove old panel__axis chips and giant .bp-event__digest rendering. Remove the full-group “הצג את הודעות המקור (25)” dump control. Do not replace it with a differently named giant blob.

Direct WhatsApp visible population:
selected current eligible projection
→ canonical messages containing the exact phrase
→ dedup canonical message IDs
→ order/count/page
→ individual unchanged source text + timestamp + appropriate provenance.

Every matching canonical message is shown once, even if routine, repeated in imports, grouped with other matching messages or linked to the same Change. Context-only nonmatching messages do not enter this visible direct list. Keep internal Phase 09 grouping/correlation and RAG context; source-message count must not be described as activity count.

No LLM/AI digest, hidden external request or source mutation. Long individual text may expand accessibly; preserve source inspectability without dumping entire groups. Use application timezone explicitly for all WhatsApp/planned timestamps and evidence.

## 10. CV-17-004: prove truly bounded materialization

Current build_timeline creates all EvidenceMessage payloads before slicing; only RelatedChange is deferred. Fix the actual production path, not its docstring.

Qualification may need lightweight source text/identity/projection/correlation metadata, but heavy evidence, full DTOs and unrelated full records must be page-bounded:
qualify + canonical dedup + all-positive correlation cardinality
→ stable sort + full total
→ slice
→ selected full materialization.

Update the existing typed timeline/API/frontend together to reflect direct-message rather than group-event totals. If a retained compatibility group route still exists, it must also satisfy the materialization contract; no hidden legacy full-load call.

limit 1–100, default25; offset≥0; large offset empty with correct total. Test >100, adjacent pages/nonoverlap, same timestamp tie-break, selected-event evidence only. Preserve cancellation and escaped %, _, backslash, Hebrew and SQL-like literal search.

Mandatory resource guard: legacy 105 groups ×5 messages, limit1/offset100 builds at most selected group's five full evidence objects, not525; beyond end builds zero. Under the direct-message API, full item construction is at most page size. Instrument production constructions and transferred fields/bytes, not just SQL statement count. Avoid N+1 and full-body “lightweight” relabeling.

## 11. CV-17-005: structural routine classification

Visibility and progress meaning are different:
- direct phrase match → visible source message, once;
- routine-only → not a milestone;
- substantive residual text → meaningful update, preserved.

No broad unanchored start/end/bridge regex. A NOC label/project phrase alone must not defeat routine detection; a meaningful same-line result must not be swallowed by a routine prefix.

Test routine-only:
הפרויקט הגדול בשעה 10:00
מתחילים בפעילות הפרויקט הגדול
הפעילות הסתיימה - הפרויקט הגדול
approval/bridge open/bridge close/one-line roll-call
צוות NOC כתבו:
בוקר נפלא
הפעילויות להיום:
הפרויקט הגדול - תחילת פעילות בשעה 10:00

Test meaningful:
סגירת ציר הפרויקט הגדול: הועברו 4 מתוך 6 שירותים, שני שירותים נותרו חסומים

צוות NOC כתבו:
הפרויקט הגדול - הסתיימה העברת 4 מתוך 6 השירותים,
שני שירותים ממתינים לאישור אבטחת מידע

הפעילות התחילה עבור הפרויקט הגדול.
במהלך המעבר זוהתה תקלה בשירות SSO והצוות עבר למסלול חלופי.

Also completed X/Y, blockers, technical decisions, migration progress, started+error and ended+impact. Preserve raw source text. No AI classifier.

## 12. Correlation and projection remain accepted

candidate/confirmed are positive; rejected is not. Count ALL surviving positive Change identities first, then project membership. Two IDs stay ambiguous even if only one qualifies. Duplicate links to one ID are not two activities. No arbitrary attachment or project-based correlation resolution.

Only current eligible parser/fingerprint/grouping projection. Never search every import occurrence as separate evidence. Preserve canonical IDs and occurrence ordering, exact-reference Phase 09 matching, rejected evidence and no cross-group leakage. WhatsApp cannot create or set a Change/Problem state, team, time or service.

## 13. _chat.txt modified-file workflow

Reuse actual configured input-export/ path (hyphen) and fixed _chat.txt. Do not invent input_export/ or require a new filename for every export.

One scheduler: python -m app.jobs.servicenow_sync_scheduler. Keep ten-minute IntervalTrigger, startup catch-up, coalesce/max_instances and cross-process lock. Extend normal scheduled workflow after SN work with an isolated WhatsApp subtask; FastAPI must not own it.

Implement:
- persisted monitored-path identity, mtime_ns+size candidate signature;
- streaming SHA-256 and pre/post stable-file checks, including bounded periodic rehash for same-size timestamp-preserving replacement and restart/uncertain identity;
- first/missing/unchanged/metadata-same-hash/content-changed states;
- parser/fingerprint/noise/projection semantic version in no-op identity;
- DB-backed serialization and unique import semantics;
- bounded parser batches and safe retry of partial imports;
- import success distinct from projection published distinct from index owed/current;
- grouping/correlation through accepted publication barrier; selected-import success/visibility and complete projection publication must not expose an intermediate empty current projection;
- post-commit search refresh and later recovery even when file bytes are unchanged;
- no fake success/hash acknowledgement after failed copy/parse/projection;
- no blocking SN rollback/cursor change on WhatsApp/AI failure;
- no extra scheduler or per-API file scan.

If bytes/semantics unchanged AND all stages are current: zero import, projection, correlation and embedding work. If recovery is owed, retry it without inventing a new import. Semantics changes must bypass metadata-only no-op. Empty/all-filtered successful export needs an explicit complete-empty projection and stale-index retirement, not silent retention of old content.

Keep _chat.txt in place. Any archive is a verified immutable copy after success, not a move/delete of the monitored source. Reuse current manual CLI; no duplicate importer.

Log only safe IDs/hash prefix/stage/reason/counters/elapsed_ms. Never content or credentials. Test current scheduler absence as an honest operational state, not a reason to autostart during planning.

## 14. Permanent noise and existing cleanup

Only these narrow ingestion-noise classes:
- exact normalized You deleted this message;
- full standard encryption/system banner;
- parser-established group membership added/joined/left/removed system notices.

Do not delete authored text mentioning similar words, routine operational messages, NOC evidence or the project phrase. Noise filtering is not milestone filtering.

Filter before persistence and account for parsed = retained + filtered, with malformed/error separate. Version semantics so identical bytes can be deliberately reprocessed with the new rule. Existing source provenance must remain explainable.

During separately authorized implementation only: enumerate exact existing noise IDs/category proof, dependency impact, backup and restorable recovery before deletion. Reconcile occurrences/group memberships/correlation/source records/current projection/search without orphaning or deleting canonical ServiceNow rows. Report true zero if none qualify. Never truncate/reset DEVELOPMENT or purge unrelated history.

## 15. All eight WhatsApp columns: explicit dependency-safe resolution

The requested removal set remains:
fingerprint
sender_normalized
normalized_text
metadata
kind
updated_at
fingerprint_version
reply_to_message_id

Do not execute a blanket drop. First produce a per-column dependency/replacement matrix covering ORM/migrations, SQL/indexes/FKs, parser/import identity, grouping/correlation, serialization, AI/RAG/freshness, current counts and future use.

Critical existing facts:
- fingerprint is the unique ON CONFLICT identity, not a redundant display hash.
- fingerprint_version and parser version permit safe reprocessing and prevent mixed identity schemes.
- metadata has edited and noc_origin provenance in all25 current rows.
- kind contributes to canonical identity and authored/system semantics.
- reply_to_message_id currently has no non-NULL rows; that alone does not authorize removal.
- the entire table with indexes is ~112 KiB; this is schema/product cleanup, not a multi-GB memory opportunity.

Choose one coherent replacement that preserves stable canonical IDs, import/occurrence identity, source text and provenance. A new one-to-one identity table is only justified if it actually simplifies dependencies rather than relocating clutter and adding joins. A generated hash must prove exact Unicode/version equivalence, not assume it.

Test upgrade/downgrade shape, nonempty history, overlap, same canonical across imports, concurrency, current projection, NOC/edited, reply behavior, grouping/correlation and search publication. Preserve all source fields outside the exact authorized noise/removal scope.

Each requested column must end REMOVED or BLOCKED_FOR_CORRECTNESS, with reason/replacement. A block requires owner amendment before claiming completion; do not drop correctness to turn eight status cells green.

No DEVELOPMENT migration until verified target, restorable backup, disposable-DB full proof and explicit destructive-target review. Append migration to actual head, never edit old migrations. Explain data restoration versus downgrade honestly.

## 16. Whole-DB and cloud_service_knowledge audit

Create the implementation artifact docs/architecture/DATABASE_USAGE_AUDIT.md with every table/column/index reviewed, rows, heap/index/TOAST/total, writers/readers, API/UI/AI use, FK/provenance, future-phase need and retention recommendation. Baseline Appendix A/B covers all41 public tables and145 indexes; recapture rather than hard-code.

Use exactly one utilization disposition per table from the implementation specification. UNKNOWN is preferable to invented obsolescence. No remove-by-zero-row/old-timestamp/no-recent-scan rule.

cloud_service_knowledge is curated CloudVision-owned prose attached by RESTRICT FK to cmdb_ci_service, not a second catalog. Current zero is compatible with no authored content; its editor/PUT route and service-profile builder already exist. Verify save/read/index path in isolated tests if needed; report real failure or normal empty ownership. Do not seed fabricated knowledge or resurrect cloud_services/create-service.

## 17. AI/search completeness without indiscriminate indexing

Audit logical business source → current builder → searchable fields → identity/provenance → revision/freshness → active generation → UI/Assistant use → include/exclude reason.

Protect:
- four operational mirrors;
- current canonical WhatsApp conversation projection;
- cmdb_ci_service through assembled cloud_service_profile ONLY;
- curated knowledge, customer/system/consumer/dependency profiles;
- current non-retired offline general knowledge with pack/license provenance;
- backend SQL structured answers and company-over-general precedence.

Do not index bookkeeping, duplicate occurrences, session internals, vectors, revisions, migrations or locks as knowledge. DCI/org future sources remain protected until their phase provides actual authority.

No new source is approved just because it has a table. A genuine gap needs source contract, deterministic document identity, provenance, monotonic revision/delete recovery, shared barrier, generation isolation and completeness tests.

Do not rebuild for UI-only/direct-message presentation or S3 refactoring. If filtering/projection/document semantics change, write a precise version/eligibility decision: ordinary guarded refresh/reverse reconciliation for same-format source membership change; isolated build/cutover only for a real compatibility change and explicit approval. Retain active/rollback safety. No arbitrary version bump to bypass stale-worker/equal-revision protection.

## 18. Preserve concurrency and freshness while optimizing

Global source-publication → search-writer → row-lock order stays. Model calls outside DB transactions. Mirror/cursor/derived/revision writes atomic. Company dependency closures include every rendered outgoing and reverse neighbor; targeted == full text/hash. Lower revisions rejected; equal revision/different content rejected. Restart after source commit with no hook must recover. Deletes must retire stale representations. Cutover final proof uses the current protected boundary; rollback catches up before activation.

Current scheduler only performs page-targeted hooks; full refresh/reconcile are explicit existing paths, not already an automatic per-cycle full scan. The new monitor must wire its own durable owed-stage recovery honestly, using those primitives without pretending unchanged signature means the index is healthy. Do not remove the full reverse inventory because a row has no new timestamp.

## 19. Before/after resource and retrieval-quality gates

Follow implementation §13 in full. Measure matched idle/cold/warm workload; sample timestamps; min/median/max; at least ten idle samples; do not mix different corpus/process states.

Required fields:
total Docker; E5 anon/file/kernel/thread/queue; DB anon/file/shmem/slab/settings/connections; host/WSL separately; loaded and idle Ollama/qwen RAM/VRAM/digest; DB/table/index/TOAST/vector-generation disk; Docker/model/build-cache shared and unique disk; repository generated disk; source/projection/DTO/embedding/no-op counters; latency/query count/lock waits.

Targets are evidence-derived WORK reductions, not invented memory caps:
- S1 zero off-page heavy DTOs; correct total/page.
- S2 unchanged fully-current input: zero ingestion/projection/embedding.
- S3 four unrelated MAX queries removed from WhatsApp-only boundary lookup; same boundary.
- one E5 model remains, no duplicate weights/cache; no unapproved precision/runtime change.
- no unexplained same-load regression; quantify sample variability instead of setting arbitrary GB goals.
- no claimed DB memory saving from removing ~1 MB old vectors or a ~112 KiB source table.

E5 allocator decomposition and loaded-Qwen profile were not measured during the read-only review. Their absence is a benchmark limitation, not permission to invent values. Run controlled quality/latency benchmarks only when authorized; do not casually load/reconfigure models while “measuring idle”.

Any proposed model/runtime change must compare Hebrew top-1/top-5, source identities, grounding/citations, source coverage/freshness, exact embedding input/version, cold/warm latency and RAM/VRAM. B-class remains unimplemented absent explicit approval. Safe refactors must preserve embeddings/document hashes; approved noise removal gets enumerated source-membership differences.

## 20. Full validation and mutation-sensitive tests

Use repository venv. Verify cloudvision_test explicitly for destructive tests. No concurrent pytest processes on it.

Focused backend first:
- all Phase17 regressions, page-bounded heavy payload/bytes and exact boilerplate cases;
- monitor changed same path, same hash, semantics changes, stable copy, races, failed-stage restart and complete-empty projection;
- typed noise authored near-misses, cleanup dependencies and all eight-column migration proofs;
- team/state/null/zero/time/canceled/Top-ten with >cap fixtures; if `sys_user_group` is added, discovery + generic ServiceNow registry/import/sync/cursor/status/cadence + GET-only + batched resolution fixtures;
- source-publication/monotonic revisions/both dependency directions/targeted-full/delete/restart/cutover/rollback;
- compound cursor/open-second replay and atomicity negative controls from fresh DB sessions;
- exact raw E5 query/document semantics, effective תחזוקה/provenance, message source parity and GET-only.

Then backend:
python -m pytest -m "not integration"
full python -m pytest against cloudvision_test
ruff check .
ruff format --check .

Frontend focused: AI, all four statistics pages, KnowledgeSources, BigProject direct messages/pagination/evidence/timezone, shared range/team/links/motion and painted visual guard.
Then:
npm run test:run
npx tsc --noEmit
npx eslint src tests --max-warnings=0
npm run build
npm run check:visual
git diff --check

No assertion based only on CSS class, imported expected constant, empty fixture, SQL string or mocked resolver. Show negative sensitivity to old CV-17-004/005 paths, duplicated canonical evidence, wrong browser timezone, dropped project predicate, ambiguous correlation reduced by membership, split commit, stale worker and missing reduced-motion spread. Do not weaken tests. Use disposable copies/in-memory controls; restore any authorized temporary mutation byte-for-byte before acceptance.

Record exact commands/counts/skips/failures. Do not quote earlier suite counts as a new execution.

## 21. Browser and live verification

Real Chromium 1449×1086 and 900×1000:
- /ai exact asset, overflowing transcript/sidebar, bottom dock, last message accessible.
- Every statistics page real current backend/OpenAPI, shared visual shell/sticky scroll/custom controls/team/link, independent truthful states.
- Big Project exact titles, side-by-side desktop, direct canonical phrase messages once, routine still visible, no digest/group dump, activities/independent filters/pagers/full text.
- Hebrew RTL, keyboard accessibility, safe record links, no console errors/horizontal page overflow; table internal scrolling allowed.
- Browser Asia/Jerusalem vs America/Los_Angeles (prefer UTC too), identical midnight-crossing business timestamps.

Do not mutate DEVELOPMENT to populate screenshots. Isolated nonempty fixtures prove pagination, mapping, zero/null/canceled and rare noise cases. Live counts may differ from historical reports.

Report pre/post counts for the five baseline ServiceNow mirrors plus `sys_user_group` if the authorized mirror is added, team resolved/unresolved/NULL coverage, canonical messages, filtered categories, occurrences/imports, selected projection/groups, direct phrase messages, activities, curated knowledge, RAG source kinds/generations and every table. No fabricated values.

## 22. Operational documentation and delivery

During future implementation, update current PHASES/PROJECT_SPEC for this explicitly authorized stabilization and preserve historical supersession. Regenerate DATA_DICTIONARY/database-model docs if schema changes. Document real monitored path, process ownership, recovery stages, local model topology, resource procedure, source audit and precise retention exclusions.

The pre-phase reviewer writes NONE of these extra artifacts now; only the two planning targets are allowed.

No commit/push/merge until explicitly authorized. If the owner later authorizes commits, use small coherent units and never include secrets, source dumps, screenshots with confidential content or unrelated untracked files. Do not require a clean tracked tree by resetting user changes. Report actual status.

## 23. Required implementation report

# CLOUDVISION PHASE 17.1 IMPLEMENTATION REPORT

## 1. Repository
Starting/final branch and HEAD, origin, tracked/untracked state, Alembic head and Git authority.

## 2. AI background
Exact asset/hash, both viewports, readability and scroll proof.

## 3. Cloud Statistics team identity
Stored representation, shared resolver, live known/unresolved/NULL coverage, no-N+1 and filter identity. If the authorized `sys_user_group` mirror was required, include discovery fields, migration/model, initial/imported count, incremental cursor/sync/status/cadence proof, GET-only proof and resolved sys_id→name examples.

## 4. Statistics visual standardization
All pages, shared shell/sticky/custom controls, removed redundant copy, unchanged data semantics.

## 5. ServiceNow links
All four table mappings, sys_id, safety and exact time/population parity.

## 6. Big Project UX
Exact titles, removed axis chips, side-by-side layout, activities and independent filters.

## 7. Big Project WhatsApp
Direct matching canonical population/count, routine visibility, no digest/group dump, provenance and dedup.

## 8. CV-17-004
Production architecture, heavy-object/bytes proof, off-page/empty-page behavior, total/order/no-N+1 and status.

## 9. CV-17-005
Exact positive/negative examples, raw text preservation, routine vs visibility and status.

## 10. _chat.txt automation
Actual path, signature/hash/semantics, scheduler integration, durable stages, no-op/restart/concurrency/copy/archive.

## 11. WhatsApp noise cleanup
Policies, pre/post and removed category counts, dependency handling, backup/restore proof.

## 12. WhatsApp schema
Each of eight columns: dependencies, replacement, REMOVED or BLOCKED, migration and identity proof.

## 13. cloud_service_knowledge
Ownership, real writers/readers/indexing, current count, root cause/fix or truthful normal empty state.

## 14. Database/index utilization
All table/index inventory, utilization dispositions, protected future items, audit artifact.

## 15. AI/search coverage
Included/excluded logical sources, gaps if real, active generation/provenance/freshness/completeness.

## 16. DEVELOPMENT safety
Target identity, backup, exact operations, pre/post invariants, no reset and no ServiceNow writes.

## 17. Efficiency decisions
S1–S5 implemented evidence; every other proposal's one class; unimplemented benchmark list.

## 18. Resource before/after
Docker E5/DB anon/file/kernel/slab, pools, Ollama loaded/idle RAM/VRAM, DB/vector/index/cache disk, work/latency and measurement limits. No invented RAM goal.

## 19. AI-quality preservation
Source/hash/embedding identity, retrieval/grounding checks where relevant and version/rebuild decision.

## 20. Tests
Exact commands/results, skips/failures and mutation sensitivity.

## 21. Browser verification
All routes/viewports/timezones, true scroll, console, overflow and data states.

## 22. Documentation
Current specs/runbooks, dictionary if needed, utilization/coverage/resource audit.

## 23. Remaining issues
Every blocked requirement/column and necessary owner decision; otherwise None.

## 24. Boundaries and stable snapshot
GET-only, no secrets/fake data, no unauthorized model tuning/cleanup, no Phase18+/DCI/Phase21, no reset, actual Git status. NO COMMIT / NO PUSH unless separately authorized.

## 25. Final status
Only when every required outcome is completed or explicitly owner-amended, CV-17-004/005 are closed, validation/quality are green and no P0/P1/P2 remains:
CLOUDVISION PHASE 17.1 COMPLETE — READY FOR INDEPENDENT REVIEW

Otherwise:
CLOUDVISION PHASE 17.1 INCOMPLETE — REMEDIATION REQUIRED
