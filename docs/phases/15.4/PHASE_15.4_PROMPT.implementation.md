# CLOUDVISION — PHASE 15.4 IMPLEMENTATION SPECIFICATION

## 1. Purpose
Phase 15.4 makes CloudVision knowledge portable, provenance-aware and searchable across four layers:
1. ServiceNow operational source facts
2. WhatsApp operational evidence
3. Phase 15.3 company-specific cloud knowledge
4. curated offline/general technical reference knowledge

General knowledge explains technology; company knowledge defines the truth about this company's cloud.

## 2. Baseline
Expected starting HEAD:
`b4f4a98ad564a297948ca038d16d1b339d986405`

Require `main`, `HEAD == origin/main`, clean worktree.

## 3. Audit first
Before schema/code changes inspect:

### WhatsApp
- `input-export` workflow
- parser/fingerprints
- `whatsapp_messages`
- `whatsapp_message_occurrences`
- `source_imports`
- archive/remove logic
- correlation logic
- existing search builder
- source-status calculation

### Search/RAG
- search documents/chunks
- generation lifecycle
- compatibility key
- document versions/builders
- reconciliation/publication/cutover
- current embedding backend/model/dimensions

### Phase 15.3
- `cmdb_ci_service`
- customers
- customer systems
- system/service links
- service dependencies
- service knowledge

Reuse existing systems. Do not build a second RAG index.

## 4. WhatsApp import contract
Reuse the current pipeline:
`input-export -> newest valid export -> parse -> canonical fingerprints -> occurrences/provenance -> successful commit -> archive/remove old exports`

Never archive/remove before commit.

Re-import must be idempotent.

Ignore/strip the literal export marker:
`‎<This message was edited>`

Do not infer prior unedited content.

The demo may use one sender for all messages; do not infer NOC authority from sender identity. Recognize explicit textual marker `צוות NOC כתבו:` as NOC-origin evidence in the demo.

WhatsApp should mainly contribute evidence for urgent tickets/incidents, internal problems, service requests, outages, customer impact and operational context.

WhatsApp must not override ServiceNow Change lifecycle state/timing.

## 5. WhatsApp correlation
Use existing deterministic correlation mechanisms. If a message clearly references an accepted ServiceNow identifier, preserve the link with evidence/provenance. If uncertain, leave it unlinked. Do not fabricate relations.

## 6. Offline/general knowledge pack
Create a deterministic local pack format suitable for transfer into a closed network.

Preferred inputs:
- `.md`
- `.txt`
- optional `manifest.json`

Do not add web scraping or live web fetching.

A pack should support metadata such as:
- pack id/version
- canonical document key
- title/topic/technology
- source title/reference
- author/organization
- license/permission note
- preparation date
- content hash

Runtime import must work with internet disconnected.

## 7. Persistence
Add only the minimum tables needed for offline-knowledge provenance/versioning.

Semantics should include:

### Knowledge import
- import id
- pack id/version
- imported_at
- status
- manifest hash

### Knowledge document/version
- stable canonical key
- title/topic/service label
- body/normalized content
- content hash
- source type
- provenance/license fields
- current/active state
- import id
- created/updated/imported timestamps

Only one active/current version per canonical key.
A changed version supersedes the prior one explicitly.
Retirement/removal must be explicit and compatible with search reconciliation.

Do not seed real knowledge bodies in migrations.

## 8. Search source taxonomy
At search-document level distinguish at minimum:
- `servicenow`
- `whatsapp`
- `company_knowledge`
- `general_knowledge`

Do not label general reference material as company truth.

## 9. Phase 15.3 company knowledge indexing
Use `cmdb_ci_service` directly.
Never recreate `cloud_services`.

Create deterministic searchable representations as appropriate for:

### Service profile
- ServiceNow identity/name/number/short description
- source assignment group/ownership fact
- CloudVision internal service knowledge

### Customer/project
- customer identity/description
- systems

### Customer system
- system name/description
- owning customer
- services used

### Dependency
- service A depends on service B

Avoid generating empty low-value documents.

## 10. Company-truth precedence
For company-specific questions such as ownership, customer systems, service dependencies or internal architecture, company evidence must take precedence over general reference material.

General knowledge may supplement explanation but must not invent local facts.

If general and company knowledge conflict on company configuration, company evidence wins.

## 11. Search compatibility and generation publication
Adding source types changes corpus semantics. Determine whether document versions/compatibility keys must change.

If a new generation is required, use the existing immutable/fail-closed generation lifecycle:
- build
- completeness proof
- atomic publish
- rollback preservation

Do not mutate active generation semantics in place.

Keep the accepted embedding stack and Phase 15.1 E5 query wrapper.
Document embeddings remain unprefixed.

## 12. Chunking
Reuse the current chunker.
For Markdown preserve heading context where practical.
Avoid giant monoliths and tiny contextless fragments.
Any chunking-semantic change must participate in compatibility/versioning.

## 13. Assistant source attribution
Users must be able to tell whether a source came from:
- ServiceNow
- WhatsApp
- CloudVision company knowledge
- general/offline knowledge

Do not expose sensitive local paths, credentials or secret-bearing URLs.

## 14. WhatsApp status integration
Reuse the Phase 15.2 status logic.
After successful import:
- `export_contains_through` = newest WhatsApp message in latest successful export
- `imported_at` = successful import completion

Failed imports must not become latest successful status.

## 15. Jobs/CLI
Reuse existing WhatsApp import job.

Add an explicit local offline-knowledge import job consistent with project conventions, conceptually:
`python -m app.jobs.knowledge_import <path>`

It must:
- validate before commit
- fail closed on malformed pack
- import transactionally
- be idempotent
- print safe summaries
- return nonzero on failure

If search publication is a separate existing job, keep it separate.

## 16. Failure behavior
- failed pack import must not partially publish
- failed RAG build must not damage active generation
- duplicate canonical keys must follow explicit supersede rules
- no silent last-write-wins without provenance
- no public-network fallback

## 17. No internet runtime dependency
Tests/configuration must prove the import/runtime path does not fetch documentation, call search engines, download content, or require public APIs.

## 18. Copyright/licensing boundary
The pack is for user-authored/internal notes, openly licensed/public-domain material, concise curated summaries, or explicitly approved references.

Do not implement indiscriminate website mirroring.
Preserve source/license metadata.

## 19. Phase boundaries
Do not implement:
- Phase 15.5 Knowledge Management UI
- Phase 15.6 redesign
- Phase 15.7 broader ServiceNow watermark optimization
- Phase 15.8 closure
- Grafana/DCI ingestion
- Phase 16
- model retraining/fine-tuning

ServiceNow remains GET-only.

## 20. Tests — WhatsApp
Cover at minimum:
- newest valid export selection
- invalid export rejection
- duplicate import idempotency
- fingerprint stability
- occurrence provenance
- edited-marker cleanup
- NOC textual-marker handling without sender-only inference
- Change lifecycle chatter does not override ServiceNow truth
- transaction commit before archive/remove
- status freshness after success
- failed import excluded from latest-success status

## 21. Tests — offline knowledge
Cover:
- valid pack import
- malformed pack rejection
- idempotent reimport
- content-hash change
- version supersedes old
- one active version per canonical key
- retirement/removal
- provenance/license metadata
- rollback on failure
- safe CLI output
- no network call

## 22. Tests — company knowledge/RAG
Cover:
- `cmdb_ci_service` remains authoritative
- service profile document
- assignment-group ownership fact
- customer/system documents
- system/service relations
- service dependency
- service knowledge fields
- no `cloud_services` reintroduction
- deterministic document hashes
- no empty documents
- mixed-source retrieval
- company-specific precedence over contradictory general reference material
- correct source attribution
- existing E5 query semantics unchanged

## 23. Migration
If offline-knowledge provenance tables are needed, use additive/minimal Alembic migrations.
No DEVELOPMENT reset.
No operational content in migrations.

## 24. Documentation
Update database model/data dictionary/operator docs and knowledge-pack format documentation.
Document clearly:
- company truth vs general knowledge
- company truth wins on company facts
- production runtime needs no internet
- model is not retrained

## 25. Validation
Run focused tests, then standard backend validation including:
- `pytest -m "not integration"`
- full `pytest` if practical
- `ruff check .`
- `ruff format --check .`
- search/RAG tests
- migration tests
- data-dictionary generation
- `git diff --check`

Frontend should remain untouched unless a minimal source-label change is truly necessary. If frontend changes, run Vitest, TypeScript, build and lint.

## 26. Commit/push
After validation:
1. inspect final diff
2. confirm Phase 15.4 only
3. confirm ServiceNow GET-only
4. confirm no duplicate service catalog
5. confirm no live-internet runtime dependency
6. confirm no Phase 15.5 UI
7. commit
8. push
9. confirm `HEAD == origin/main`
10. clean worktree

Suggested commit:
`feat: add phase 15.4 offline knowledge ingestion`

## 27. Required final report
Return:

# CLOUDVISION PHASE 15.4 REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- worktree

## WhatsApp
- reused pipeline
- imports performed
- canonical message/occurrence counts
- latest successful import
- `export_contains_through`
- edited-marker/NOC/Change authority behavior

## Offline knowledge pack
- formats/manifest
- tables
- import job
- validation
- provenance
- version/supersede rules
- offline guarantee

## Company knowledge indexing
- service documents
- customer/system documents
- dependency documents
- service-knowledge documents
- company-truth precedence

## RAG
- old/new active generation
- source document counts
- chunk counts
- compatibility/document versions
- embedding model/dimension
- publication/completeness result

## Assistant grounding
- source labels
- company/general precedence
- source-card behavior

## APIs / jobs
List new/reused commands/endpoints.

## Migration
- files
- schema changes
- destructive changes
- DEVELOPMENT state

## Boundaries
PASS/FAIL:
- ServiceNow GET-only
- `cmdb_ci_service` authoritative
- no duplicate service catalog
- no live internet runtime dependency
- no model retraining
- no Grafana ingestion
- no Phase 15.5+
- no Phase 16
- no DEVELOPMENT reset
- Phase 15.1/15.2/15.3 preserved
- no secrets exposed

## Tests
Exact commands and exact results.

## Final status
End exactly:
`CLOUDVISION PHASE 15.4 COMPLETE — OFFLINE KNOWLEDGE INGESTION READY`
