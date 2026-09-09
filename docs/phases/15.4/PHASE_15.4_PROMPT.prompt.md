# CLOUDVISION — PHASE 15.4 PROMPT

## Phase
**15.4 — Offline Knowledge Ingestion, WhatsApp Import, and RAG Publication**

## Repository
`C:\VSCode Projects\CloudVision`

## Accepted baseline
Phase 15.3 remediation is complete.

Expected baseline commit before starting Phase 15.4:

`b4f4a98ad564a297948ca038d16d1b339d986405`

Before modifying anything, confirm:
- repository is `C:/VSCode Projects/CloudVision`
- branch is `main`
- `HEAD == origin/main`
- worktree is clean
- current HEAD matches the accepted Phase 15.3 remediation baseline unless a newer explicitly approved commit exists

Read `PHASE_15.4_PROMPT.implementation.md` completely before writing code.

## Objective
Implement the ingestion layer that turns two kinds of knowledge into usable CloudVision knowledge:

1. **WhatsApp operational exports**
2. **prepared general/offline knowledge about cloud technologies**

The final production environment is expected to be disconnected from the public internet, so CloudVision must be able to carry useful general knowledge into the closed network ahead of time.

Do not fine-tune/retrain the model. Use database/RAG knowledge.

## Source hierarchy
Distinguish clearly between:

### Company truth
- ServiceNow mirrored records
- `cmdb_ci_service`
- Phase 15.3 customers/systems/dependencies/service knowledge
- WhatsApp operational exports

### General/offline reference knowledge
Curated technical knowledge about technologies such as OpenShift, PostgreSQL, Redis, MongoDB, Kafka, SSO, Compute, Networking, Storage, Observability, MLOps, AI services, API gateways and ingress.

General knowledge explains technology. It must never override company-specific facts.

## WhatsApp
Audit and reuse the existing WhatsApp import pipeline and `input-export` workflow. Do not create a second parser/import subsystem.

Expected behavior:
1. select newest valid export
2. parse
3. fingerprint/deduplicate canonical messages
4. persist occurrences/provenance
5. commit successfully
6. only then archive/remove superseded export files according to existing workflow

Important demo semantics:
- ignore the literal edit marker `‎<This message was edited>`
- do not infer authority from sender name alone
- `צוות NOC כתבו:` marks official NOC-originated operational evidence in the demo export
- NOC updates matter for operational evidence
- WhatsApp Change approval/start/end chatter is not authoritative lifecycle truth; ServiceNow Change remains authoritative
- prioritize WhatsApp evidence for internal problems, urgent customer tickets/incidents, service requests, outages, customer impact and operational context

Do not fabricate correlations to ServiceNow records.

## Offline/general knowledge pack
Implement a repeatable local import format and pipeline that can be prepared on an internet-connected machine and imported later in a closed environment.

Runtime import must use local files only and require no internet.

The pack must support:
- local Markdown/plain-text content
- optional manifest/metadata
- provenance/source metadata
- idempotent re-import
- deterministic content hashes
- superseding old versions
- retirement/removal semantics
- source/license notes
- separation of general knowledge from company knowledge

Do not build a web scraper or bulk-copy copyrighted websites.

## Phase 15.3 knowledge
Make the appropriate company knowledge searchable without duplicating source tables:
- `cmdb_ci_service` remains authoritative
- customers/projects
- customer systems
- system ↔ service links
- service → service dependencies
- internal service knowledge

Never recreate `cloud_services`.

## RAG integration
Phase 15.4 may add these new source types to the active search corpus deliberately.

At minimum distinguish:
- `servicenow`
- `whatsapp`
- `company_knowledge`
- `general_knowledge`

Company-specific questions must prefer company evidence. General knowledge is supplementary.

If indexed document semantics change, update document versions/compatibility as required and publish a new generation through the existing fail-closed generation lifecycle. Keep the accepted embedding model/configuration.

## Truthful status
Phase 15.2 source-status behavior must remain truthful.

If a WhatsApp import succeeds, its real `export_contains_through` and `imported_at` should naturally appear through the existing status logic.

Grafana DCI remains unrelated and must not be fabricated as connected.

## Boundaries
Do NOT start:
- Phase 15.5 Knowledge Management UI
- Phase 15.6 redesign
- Phase 15.7 ServiceNow watermark optimization
- Phase 15.8 integration closure
- Phase 16

Do not redesign frontend pages.
Do not implement Grafana/DCI ingestion.
Do not modify ServiceNow source facts locally.
ServiceNow remains GET-only.
Do not introduce production runtime dependence on the public internet.
Do not retrain/fine-tune models.

## Preserve
Preserve Phase 15.1, 15.2 and 15.3 accepted contracts, including:
- exact E5 query semantics
- raw question preservation
- fail-closed RAG generation compatibility
- Change fallback `תחזוקה`
- `problem` = internal `תקלות`
- `incident` = customer `טיקטים`
- chat sessions/history/source provenance
- `cmdb_ci_service` authority
- ServiceNow GET-only
- secret redaction

## Required process
1. Audit existing WhatsApp import/indexing code.
2. Audit search builders/generation lifecycle.
3. Audit Phase 15.3 knowledge tables.
4. Add the minimum offline knowledge-pack persistence/import model.
5. Implement provenance/idempotency/supersession.
6. Integrate WhatsApp/company/general knowledge into RAG deliberately.
7. Preserve company-truth precedence.
8. Add focused tests.
9. Run full validation.
10. Commit and push only after validation succeeds.

## Required final report
Return:

# CLOUDVISION PHASE 15.4 REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- worktree

## WhatsApp
- existing pipeline reused
- import behavior
- deduplication/provenance
- NOC handling
- Change authority handling
- imported export result
- status freshness effect

## Offline knowledge pack
- accepted formats
- persistence tables
- provenance/versioning
- idempotency
- supersede/retire behavior
- offline/runtime guarantee

## Phase 15.3 knowledge
- indexed company knowledge
- `cmdb_ci_service` authority
- customer/system/dependency/knowledge representation

## RAG
- source types
- builders
- company/general precedence
- compatibility/document versions
- old/new generation if rebuilt
- document/chunk counts
- model/dimensions

## APIs / jobs
List new/reused commands/jobs/endpoints.

## Boundaries
PASS/FAIL:
- ServiceNow GET-only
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
