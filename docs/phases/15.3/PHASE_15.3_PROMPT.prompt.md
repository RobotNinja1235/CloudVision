# CLOUDVISION — PHASE 15.3 PROMPT

## Phase
**15.3 — Cloud Knowledge Data Model**

## Repository
`C:\VSCode Projects\CloudVision`

## Accepted baseline
Phase 15.2 is complete.

Expected baseline commit before starting Phase 15.3:

`0829e0b50f7fbfaca29f9ab5ad1a60aa8b164cdc`

Before modifying anything, confirm:

- repository is `C:/VSCode Projects/CloudVision`
- branch is `main`
- `HEAD == origin/main`
- worktree is clean
- current HEAD matches the accepted Phase 15.2 baseline, unless a newer explicitly approved commit exists

Read the companion implementation specification completely before writing code:

`PHASE_15.3_PROMPT.implementation.md`

---

## Objective

Build the **authoritative Cloud Knowledge database model** that CloudVision will later use to teach the AI how the company's private cloud is structured.

This phase is about the **data model and persistence foundation only**.

The model must let CloudVision understand:

- cloud teams
- cloud services
- which team owns each service
- customers/projects
- customer systems
- which systems belong to which customer
- which cloud services each customer system depends on / consumes
- service-to-service dependencies
- structured internal knowledge about each cloud service

The AI must eventually be able to answer questions such as:

- What is PostgreSQL in our cloud?
- Which team owns PostgreSQL?
- Which customer systems use PostgreSQL?
- Which services does system X depend on?
- Which systems belong to customer/project Y?
- What does OpenShift do generally, and how is it used inside our private cloud?
- If service X is affected, which customer systems may depend on it?

Phase 15.3 creates the database foundation for those future answers.

---

## Critical source-of-truth rule

`cmdb_ci_service` in ServiceNow is the **authoritative table of cloud services**.

Each `assignment_group` / owning team can be responsible for multiple services.

Do NOT create a second independent table that duplicates the authoritative list of cloud services.

### Required first action

Before designing migrations:

1. Inspect whether CloudVision already has a complete local mirror/model for `cmdb_ci_service`.
2. Inspect how team ownership is represented in the current ServiceNow data.
3. Inspect whether the current sync already retrieves the fields required for:
   - service identity
   - service name
   - owning/assignment group
   - description, if present
   - ServiceNow provenance / sys_id / timestamps
4. Reuse the existing mirror if it is complete.
5. If it is not present or not sufficient, extend the existing **GET-only ServiceNow mirror/sync** minimally so `cmdb_ci_service` is locally available.

ServiceNow remains strictly GET-only.

---

## Core modeling rule

Separate:

### Source facts
Facts mirrored from ServiceNow, especially:

- `cmdb_ci_service`
- assignment-group/service ownership

### CloudVision-owned knowledge
Facts maintained locally by CloudVision, such as:

- customers/projects
- customer systems
- system descriptions
- system owners
- service usage/dependencies
- service-to-service relationships
- internal service knowledge

Do not blur these layers.

---

## Minimum required knowledge entities

After auditing existing models, implement the minimum clean normalized model required for:

1. **Cloud services**
   - sourced from `cmdb_ci_service`
   - do not duplicate the service catalog locally

2. **Cloud teams**
   - reuse existing team/group model where possible
   - link a service to the authoritative owning team

3. **Customers / projects**
   - a customer/project may own many systems

4. **Customer systems**
   - every system belongs to one customer/project
   - include a human-readable name and description
   - support optional aliases / external identifiers only if justified by existing architecture

5. **System ↔ service dependencies**
   - many-to-many
   - one system may use many cloud services
   - one service may serve many customer systems

6. **Service ↔ service dependencies**
   - directional where appropriate
   - example: service A depends on service B

7. **Service knowledge**
   Structured CloudVision-owned knowledge about how the service works **inside the company/private cloud**.

The model should support at least:
- service purpose
- internal description
- how customers use it
- common use cases
- operational notes
- architecture/behavior notes
- support/ownership context

Do not store generic internet knowledge directly in this phase unless the implementation specification explicitly defines a safe future-ingestion seam. Phase 15.4 will handle the offline knowledge pack / prepared external knowledge.

---

## Important examples of services

The schema must be generic, but it must comfortably represent services such as:

- OpenShift
- SSO
- PostgreSQL
- Redis
- MongoDB
- Kafka / messaging
- Big Data
- Compute
- Storage
- Networking
- Observability
- MLOps
- AI Services
- API Gateway / ingress-related platform services

Do not hardcode the database model specifically around this list.

---

## No fake data in migration

Do not seed fabricated customers, systems, dependencies, or service knowledge into production migrations.

Tests may use synthetic fixtures.

A later operator/UI phase will provide convenient ways to enter company information.

---

## Admin/useability requirement

Although the management UI is deferred to Phase 15.5, design the schema so it is straightforward for a human operator to maintain.

At the end of the phase, document:

- which table holds customers
- which table holds systems
- how a system is linked to a customer
- how a system is linked to services
- how services are linked to teams
- where internal service knowledge is stored
- how service dependencies are represented
- which values come from ServiceNow and must not be edited locally

---

## Boundaries

Do NOT start:

- Phase 15.4 offline knowledge pack / internet knowledge preparation
- Phase 15.5 Knowledge Management UI
- Phase 15.6 full visual redesign
- Phase 15.7 ServiceNow watermark optimization
- Phase 15.8 integration closure
- Phase 16

Do not redesign frontend pages in Phase 15.3.

Do not import the WhatsApp export in this phase.

Do not implement Grafana/DCI ingestion in this phase.

Do not retrain/fine-tune any model.

Do not rebuild RAG unless the implemented Phase 15.3 explicitly adds these knowledge entities to the active search document set. Prefer deferring knowledge indexing to the correct later phase rather than silently pulling it forward.

---

## Preserve accepted behavior

Preserve all accepted Phase 15.1 and 15.2 contracts, including:

- AI session/history behavior
- message/source provenance
- source-status popup
- exact E5 query semantics
- raw question preservation
- Change fallback = `תחזוקה`
- `problem` = internal `תקלות`
- `incident` = customer `טיקטים`
- ServiceNow GET-only
- existing AI/readiness/failure isolation
- no secret leakage

---

## Required process

1. Audit existing schema/models/sync first.
2. Produce a short implementation decision in the report explaining which existing tables were reused.
3. Create the minimal normalized schema.
4. Add Alembic migration(s) only where required.
5. Extend GET-only `cmdb_ci_service` mirroring only if the audit proves it is missing/incomplete.
6. Add model and integrity tests.
7. Update relevant schema/data-dictionary documentation using existing project generation conventions.
8. Run required validation.
9. Commit and push only after validation passes.

---

## Required final report

Return:

# CLOUDVISION PHASE 15.3 REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- worktree

## cmdb_ci_service audit
- whether a full local mirror already existed
- fields available
- ownership/team relationship
- any GET-only sync extension made
- why it was required

## Knowledge model
List each reused/new table and its role.

## Relationships
Explain:
- team -> services
- customer -> systems
- system <-> services
- service -> service dependencies
- service -> internal knowledge

## Source-of-truth boundaries
Clearly separate:
- ServiceNow-owned facts
- CloudVision-owned knowledge

## Migration
- migration file(s)
- additive/destructive status
- indexes/constraints
- backfill if any

## Operator guide
Explain simply how a future operator will enter:
- a customer
- a system
- its services
- service knowledge
- dependencies

## Boundaries
Explicit PASS/FAIL:
- ServiceNow GET-only
- no WhatsApp import
- no Grafana ingestion
- no Phase 15.4+
- no Phase 16
- no model retraining
- no DEVELOPMENT reset
- no unjustified RAG rebuild
- Phase 15.1/15.2 contracts preserved

## Tests
List exact commands and exact results.

## Final status

End exactly with:

`CLOUDVISION PHASE 15.3 COMPLETE — CLOUD KNOWLEDGE MODEL READY`
