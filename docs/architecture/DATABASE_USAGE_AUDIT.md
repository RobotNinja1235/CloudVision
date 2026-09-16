# CloudVision database utilization audit

> ## A measurement, taken at `0024_sys_user_group_mirror`
>
> The census below — table list, index list, row counts, sizes — is what the
> DEVELOPMENT database held at that revision. It has not been re-measured, and
> six migrations have landed since, so **read the numbers and the index names as
> history rather than as the current schema.** The dispositions and the findings
> are the durable part and still hold.
>
> What has moved most since, and would read as wrong here:
>
> - `whatsapp_messages` no longer has `fingerprint`, `fingerprint_version`,
>   `kind`, `message_timestamp`, `sender_normalized`, `normalized_text` or
>   `edited`, so the indexes named for them are gone (`0026`, `0027`). Identity
>   is `source_key`;
> - `whatsapp_sync_state`, `whatsapp_ingest_batches` and `whatsapp_monitor_state`
>   did not exist yet (`0025`, `0027`);
> - conversation identity moved off the import to
>   `(algorithm_version, gap, start_source_key)` (`0029`).
>
> `docs/DATA_DICTIONARY.md` and `docs/DATABASE_MODEL.md` are maintained against
> the current schema and are the ones to trust for shape.

Every table in the `public` schema, what writes it, what reads it, what role
it plays for the assistant, and whether anything may be done to it.

**Measured, not transcribed.** The row counts and sizes below were read
read-only from the live DEVELOPMENT database; the dispositions and retention
notes are this review's judgement. Re-measure rather than trusting these
numbers later: legitimate new source rows do not invalidate a disposition,
and a stale number in an audit is worse than no number.

- Database: `cloudvision`
- Alembic head: `0024_sys_user_group_mirror`
- Tables: **42**
- Indexes: **148**
- Database size: **16,890,903 bytes**

## How to read the disposition

Exactly one per table.

| Disposition | Meaning |
|---|---|
| `ACTIVE_SOURCE` | a mirrored or imported source of record |
| `DERIVED` | computed from a source, reconstructable |
| `PROVENANCE` | how and when something was established |
| `IDENTITY` | stable identities other tables point at |
| `KNOWLEDGE` | CloudVision-owned, human-authored content |
| `AI_INFRA` | retrieval machinery, not knowledge itself |
| `PRODUCT_LOCAL` | product state that is neither source nor knowledge |
| `FUTURE_PHASE_RESERVED` | a later phase's foundation; empty by design |
| `AUDIT_ONLY` | an operational trail |

**Zero rows is not a disposition.** Nine tables below are empty and every one
of them is empty *correctly* - a future phase owns it, or it holds content a
human has not written yet. No table here is marked obsolete, and none is
recommended for deletion.

## Tables

| Table | Rows | Cols | FKs | Idx | Heap | Indexes | TOAST | Total | Disposition |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `ai_conversations` | 47 | 7 | 0 | 2 | 16,384 | 32,768 | 8,192 | 81,920 | `PRODUCT_LOCAL` |
| `ai_message_sources` | 204 | 15 | 1 | 3 | 49,152 | 49,152 | 8,192 | 131,072 | `PROVENANCE` |
| `ai_messages` | 126 | 11 | 1 | 2 | 57,344 | 32,768 | 8,192 | 122,880 | `PRODUCT_LOCAL` |
| `alembic_version` | 1 | 1 | 0 | 1 | 8,192 | 16,384 | 0 | 24,576 | `PROVENANCE` |
| `change_classifications` | 81 | 16 | 2 | 3 | 57,344 | 49,152 | 8,192 | 147,456 | `PROVENANCE` |
| `change_request` | 40 | 21 | 1 | 7 | 49,152 | 114,688 | 8,192 | 204,800 | `ACTIVE_SOURCE` |
| `change_state_history` | 65 | 8 | 2 | 5 | 8,192 | 81,920 | 8,192 | 98,304 | `AUDIT_ONLY` |
| `change_type_values` | 14 | 5 | 0 | 1 | 8,192 | 16,384 | 0 | 24,576 | `IDENTITY` |
| `changeforge_cutover` | 1 | 9 | 0 | 1 | 8,192 | 16,384 | 8,192 | 32,768 | `PROVENANCE` |
| `cloud_service_dependencies` | 0 | 7 | 2 | 4 | 0 | 32,768 | 8,192 | 40,960 | `KNOWLEDGE` |
| `cloud_service_knowledge` | 0 | 14 | 1 | 2 | 0 | 16,384 | 8,192 | 24,576 | `KNOWLEDGE` |
| `cmdb_ci_service` | 25 | 8 | 0 | 5 | 8,192 | 81,920 | 8,192 | 98,304 | `ACTIVE_SOURCE` |
| `company_search_revisions` | 25 | 5 | 0 | 2 | 8,192 | 32,768 | 0 | 40,960 | `AI_INFRA` |
| `conversation_group_messages` | 48 | 6 | 3 | 4 | 8,192 | 65,536 | 0 | 73,728 | `PROVENANCE` |
| `conversation_groups` | 2 | 14 | 1 | 4 | 8,192 | 65,536 | 8,192 | 81,920 | `DERIVED` |
| `customer_system_services` | 0 | 7 | 2 | 4 | 0 | 32,768 | 8,192 | 40,960 | `KNOWLEDGE` |
| `customer_systems` | 0 | 9 | 1 | 3 | 0 | 24,576 | 8,192 | 32,768 | `KNOWLEDGE` |
| `customers` | 0 | 8 | 0 | 3 | 0 | 24,576 | 8,192 | 32,768 | `KNOWLEDGE` |
| `dci_links` | 0 | 10 | 2 | 5 | 0 | 40,960 | 8,192 | 49,152 | `FUTURE_PHASE_RESERVED` |
| `dci_observations` | 0 | 9 | 1 | 5 | 0 | 40,960 | 8,192 | 49,152 | `FUTURE_PHASE_RESERVED` |
| `dci_sites` | 0 | 7 | 0 | 2 | 0 | 16,384 | 8,192 | 24,576 | `FUTURE_PHASE_RESERVED` |
| `incident` | 100 | 20 | 0 | 7 | 49,152 | 114,688 | 8,192 | 196,608 | `ACTIVE_SOURCE` |
| `knowledge_documents` | 8 | 23 | 1 | 5 | 32,768 | 81,920 | 8,192 | 147,456 | `KNOWLEDGE` |
| `knowledge_imports` | 1 | 16 | 0 | 3 | 8,192 | 49,152 | 8,192 | 65,536 | `PROVENANCE` |
| `message_record_links` | 0 | 8 | 2 | 4 | 0 | 32,768 | 8,192 | 40,960 | `PROVENANCE` |
| `org_relationships` | 0 | 8 | 2 | 3 | 0 | 24,576 | 0 | 24,576 | `FUTURE_PHASE_RESERVED` |
| `org_units` | 0 | 10 | 1 | 3 | 0 | 24,576 | 8,192 | 32,768 | `FUTURE_PHASE_RESERVED` |
| `people` | 0 | 9 | 0 | 3 | 0 | 24,576 | 8,192 | 32,768 | `FUTURE_PHASE_RESERVED` |
| `problem` | 40 | 14 | 0 | 6 | 16,384 | 98,304 | 8,192 | 147,456 | `ACTIVE_SOURCE` |
| `sc_req_item` | 21 | 18 | 0 | 6 | 16,384 | 98,304 | 8,192 | 147,456 | `ACTIVE_SOURCE` |
| `search_chunks` | 599 | 6 | 1 | 3 | 237,568 | 106,496 | 2,875,392 | 3,244,032 | `AI_INFRA` |
| `search_documents` | 599 | 16 | 1 | 4 | 294,912 | 212,992 | 8,192 | 548,864 | `AI_INFRA` |
| `search_index_generations` | 5 | 15 | 0 | 4 | 8,192 | 65,536 | 8,192 | 81,920 | `AI_INFRA` |
| `source_imports` | 3 | 11 | 1 | 3 | 8,192 | 49,152 | 8,192 | 65,536 | `PROVENANCE` |
| `source_records` | 282 | 7 | 0 | 3 | 40,960 | 98,304 | 0 | 163,840 | `IDENTITY` |
| `sync_runs` | 671 | 16 | 1 | 5 | 434,176 | 122,880 | 8,192 | 598,016 | `AUDIT_ONLY` |
| `sync_state` | 6 | 7 | 1 | 2 | 8,192 | 32,768 | 0 | 73,728 | `PROVENANCE` |
| `sys_user_group` | 56 | 3 | 0 | 3 | 8,192 | 49,152 | 0 | 57,344 | `ACTIVE_SOURCE` |
| `team_memberships` | 0 | 8 | 2 | 3 | 0 | 24,576 | 0 | 24,576 | `FUTURE_PHASE_RESERVED` |
| `teams` | 0 | 11 | 1 | 3 | 0 | 24,576 | 8,192 | 32,768 | `FUTURE_PHASE_RESERVED` |
| `whatsapp_message_occurrences` | 48 | 9 | 2 | 3 | 8,192 | 49,152 | 8,192 | 65,536 | `PROVENANCE` |
| `whatsapp_messages` | 25 | 13 | 1 | 4 | 16,384 | 65,536 | 8,192 | 114,688 | `ACTIVE_SOURCE` |

## Writers, readers and retention

| Table | Writer | Readers / AI role | Retention and protection |
|---|---|---|---|
| `ai_conversations` | Assistant/session API | History sidebar; not RAG | Retain the session trail and soft-delete policy; no automatic purge |
| `ai_message_sources` | Assistant evidence persistence | Live and reopened source cards; not an independent RAG source | Preserve complete message-local evidence even if the index generation changes |
| `ai_messages` | Assistant turn persistence | History and generation context; not RAG | Preserve raw questions, answers and message ids |
| `alembic_version` | Alembic only | Migration tooling; not AI or UI content | Never edit by hand; it is the schema authority |
| `change_classifications` | Classifier and ChangeForge | Effective Change type, provenance and freshness; indirectly RAG | Retain accepted/rejected/pending history and the FK vocabulary |
| `change_request` | GET sync plus the ChangeForge derived writer | Changes dashboard, Big Project, Assistant SQL, RAG | Retain the fixed baseline population and the source/derived separation |
| `change_state_history` | Sync transition recorder | Audit and accepted history consumers | Not the actual-timing authority; preserved for provenance and future analytics |
| `change_type_values` | Historical migrations and taxonomy | Classification FK; no separate RAG | Seven active Hebrew plus seven inactive historic keys; do not purge by active=false |
| `changeforge_cutover` | The controlled cutover workflow only | Sync and classifier fence | Retain the singleton and its stages; never repeat the cutover |
| `cloud_service_dependencies` | Knowledge dependency API | Graph, UI and service profiles | Retain both directions and RESTRICT source FKs; zero rows is valid |
| `cloud_service_knowledge` | Knowledge PUT and the service editor | Service detail and profile RAG | Human-authored content; zero rows is normal ownership, never a seed target |
| `cmdb_ci_service` | GET catalogue sync | Catalogue, service labels and the derived company profile | Sole service authority; no direct generic RAG duplicate |
| `company_search_revisions` | The authoritative company/catalogue transaction | Index freshness and the stale-worker guard | Preserve monotonic revisions; not independent knowledge |
| `conversation_group_messages` | Phase 09 projection publisher | Grouping, detail, correlation and RAG | Occurrence membership cannot be replaced by lossy canonical-only uniqueness |
| `conversation_groups` | Phase 09 projection publisher | Current WhatsApp context and RAG; no longer the Big Project display unit | Versioned and reconstructable; preserve the selected projection and rollback |
| `customer_system_services` | System-service API | Blast radius, profile builders and UI | Source service FK restricted; zero rows is valid |
| `customer_systems` | System CRUD | UI and customer/system/service profiles | Owner relationship and delete closure; zero rows is valid |
| `customers` | Customer CRUD | UI and customer/system/service profiles | Not the ServiceNow company reference catalogue; zero rows is valid |
| `dci_links` | Future Grafana workflow | Future Phases 19/20/22 | Protect source geometry and site FKs; no DCI implementation now |
| `dci_observations` | Future Grafana observations | Future status/history analytics | Protect timestamp and dedup indexes; zero rows is not obsolescence |
| `dci_sites` | Future site configuration | Future topology | Do not seed demo sites |
| `incident` | GET sync | Tickets SQL, Assistant, RAG | Customer tickets; active/current versus opened/resolved axes stay distinct |
| `knowledge_documents` | Offline pack importer | Knowledge library and Assistant general RAG | Preserve pack, version, licence, supersede and retire history |
| `knowledge_imports` | Offline pack importer | Operator and library provenance | Not independent AI documents; retain for reconstructability |
| `message_record_links` | Phase 09 exact correlation | Problem detail, Big Project correlation, RAG context | Zero links is valid; statuses, evidence owner and version are protected |
| `org_relationships` | Future Phase 21 organisation | Future organisation consumers | Protect role relationships; do not seed now |
| `org_units` | Future Phase 21 organisation | Team resolution foundation and future org UI | Protect the hierarchy |
| `people` | Future Phase 21 organisation | Future people and roles | One human identity, never placeholder users |
| `problem` | GET sync | Problem SQL, detail, Assistant, RAG | Internal faults; WhatsApp can neither create nor duplicate one |
| `sc_req_item` | GET sync | Requests SQL, Assistant, RAG | No invented completion timestamp |
| `search_chunks` | Guarded indexer and reconciler | pgvector retrieval | Atomic per-document replacement; preserve active and rollback generations |
| `search_documents` | Guarded indexer and reconciler | Retrieval, freshness, completeness | Do not recursively index documents into themselves |
| `search_index_generations` | Generation coordinator | Compatibility, activation, rollback | No blind retention and no activation of an incompatible generation |
| `source_imports` | WhatsApp importer and the initial import | Current projection selection, status, restart; read by the export monitor | Content plus semantic identity; preserve archive and provenance |
| `source_records` | Mirror registration | Exact correlation and source identities | Canonical table-scoped source reference; no duplicate AI source |
| `sync_runs` | Sync and import audit | Status endpoint and operator diagnosis | No justified emergency purge at this size |
| `sync_state` | Sync page transaction | Incremental cursor, restart, status | One cursor per dataset; never reset for cleanup |
| `sys_user_group` | GET sync (Phase 17.1) | Assignment-group display names for Problems, Tickets and Requests; not indexed | Display identity only - no membership, manager or hierarchy is mirrored; Phase 21 remains the organisation authority |
| `team_memberships` | Future Phase 21 organisation | Future team and person roles | Protect relationships; no invented teams |
| `teams` | Future owner or Phase 21 mappings | The local override consulted before the authoritative group mirror | Zero rows is why names now come from sys_user_group; no auto-created rows |
| `whatsapp_message_occurrences` | Importer batches | Selected projection, groups, evidence | Occurrences are not independent logical messages |
| `whatsapp_messages` | Canonical importer | Current projection, Big Project message list, RAG context | Preserve identity and source text; only explicit noise cleanup may remove a row |

## Indexes

All **148** indexes, by table. Every one is a B-tree:
there is no HNSW or IVFFlat index in this schema, so exact cosine retrieval
over the active generation is not backed by a resident ANN graph. Do not
remove an index on the strength of a shared prefix - prefix overlap is not
proof of interchangeable constraint, sort order, selectivity or write cost.

- `ai_conversations`: `ix_ai_conversations_activity`, `pk_ai_conversations`
- `ai_message_sources`: `ix_ai_message_sources_message`, `pk_ai_message_sources`, `uq_ai_message_sources_evidence`
- `ai_messages`: `ix_ai_messages_conversation`, `pk_ai_messages`
- `alembic_version`: `alembic_version_pkc`
- `change_classifications`: `ix_change_classifications_change_sys_id`, `pk_change_classifications`, `uq_change_classifications_current`
- `change_request`: `ix_change_request_assignment_group`, `ix_change_request_db_change_type`, `ix_change_request_number`, `ix_change_request_planned_window`, `ix_change_request_sys_updated_on`, `ix_change_request_u_state`, `pk_change_request`
- `change_state_history`: `ix_change_state_history_change_sys_id`, `ix_change_state_history_new_state`, `ix_change_state_history_observed_at`, `pk_change_state_history`, `uq_change_state_history_transition`
- `change_type_values`: `pk_change_type_values`
- `changeforge_cutover`: `pk_changeforge_cutover`
- `cloud_service_dependencies`: `ix_cloud_service_dependencies_dependent`, `ix_cloud_service_dependencies_required`, `pk_cloud_service_dependencies`, `uq_cloud_service_dependencies_edge`
- `cloud_service_knowledge`: `pk_cloud_service_knowledge`, `uq_cloud_service_knowledge_service`
- `cmdb_ci_service`: `ix_cmdb_ci_service_assignment_group`, `ix_cmdb_ci_service_name`, `ix_cmdb_ci_service_number`, `ix_cmdb_ci_service_sys_updated_on`, `pk_cmdb_ci_service`
- `company_search_revisions`: `ix_company_search_revisions_updated`, `pk_company_search_revisions`
- `conversation_group_messages`: `ix_conversation_group_messages_message_id`, `ix_conversation_group_messages_occurrence_id`, `pk_conversation_group_messages`, `uq_conversation_group_occurrence`
- `conversation_groups`: `ix_conversation_groups_source_import_id`, `ix_conversation_groups_started_at`, `pk_conversation_groups`, `uq_conversation_groups_scope`
- `customer_system_services`: `ix_customer_system_services_service`, `ix_customer_system_services_system`, `pk_customer_system_services`, `uq_customer_system_services_pair`
- `customer_systems`: `ix_customer_systems_customer`, `pk_customer_systems`, `uq_customer_systems_name_per_customer`
- `customers`: `ix_customers_name`, `pk_customers`, `uq_customers_key`
- `dci_links`: `ix_dci_links_link_type`, `ix_dci_links_site_a_id`, `ix_dci_links_site_b_id`, `pk_dci_links`, `uq_dci_links_link_key`
- `dci_observations`: `ix_dci_observations_link_status`, `ix_dci_observations_observed_at`, `pk_dci_observations`, `uq_dci_observation_point`, `uq_dci_observations_source_key`
- `dci_sites`: `pk_dci_sites`, `uq_dci_sites_site_key`
- `incident`: `ix_incident_assignment_group`, `ix_incident_number`, `ix_incident_opened_at`, `ix_incident_priority`, `ix_incident_state`, `ix_incident_sys_updated_on`, `pk_incident`
- `knowledge_documents`: `ix_knowledge_documents_import`, `ix_knowledge_documents_technology`, `pk_knowledge_documents`, `uq_knowledge_documents_current`, `uq_knowledge_documents_version`
- `knowledge_imports`: `ix_knowledge_imports_pack`, `ix_knowledge_imports_status`, `pk_knowledge_imports`
- `message_record_links`: `ix_message_record_links_confidence`, `ix_message_record_links_source_record_id`, `pk_message_record_links`, `uq_message_record_pair`
- `org_relationships`: `ix_org_relationships_org_unit_id`, `ix_org_relationships_person_id`, `pk_org_relationships`
- `org_units`: `ix_org_units_parent_unit_id`, `pk_org_units`, `uq_org_units_unit_key`
- `people`: `ix_people_display_name`, `pk_people`, `uq_people_external_key`
- `problem`: `ix_problem_assignment_group`, `ix_problem_number`, `ix_problem_opened_at`, `ix_problem_state`, `ix_problem_sys_updated_on`, `pk_problem`
- `sc_req_item`: `ix_sc_req_item_number`, `ix_sc_req_item_opened_at`, `ix_sc_req_item_priority`, `ix_sc_req_item_state`, `ix_sc_req_item_sys_updated_on`, `pk_sc_req_item`
- `search_chunks`: `ix_search_chunks_document_id`, `pk_search_chunks`, `uq_search_chunks_position`
- `search_documents`: `ix_search_documents_generation_status`, `ix_search_documents_hash`, `pk_search_documents`, `uq_search_documents_source`
- `search_index_generations`: `ix_search_index_generations_compatibility`, `ix_search_index_generations_status`, `pk_search_index_generations`, `uq_search_index_generations_active`
- `source_imports`: `ix_source_imports_source_name_content_hash`, `pk_source_imports`, `uq_source_imports_identifier`
- `source_records`: `ix_source_records_number`, `pk_source_records`, `uq_source_records_identity`
- `sync_runs`: `ix_sync_runs_parent_run_id`, `ix_sync_runs_source_name_source_table`, `ix_sync_runs_started_at`, `ix_sync_runs_status`, `pk_sync_runs`
- `sync_state`: `pk_sync_state`, `uq_sync_state_source`
- `sys_user_group`: `ix_sys_user_group_name`, `ix_sys_user_group_sys_updated_on`, `pk_sys_user_group`
- `team_memberships`: `ix_team_memberships_person_id`, `ix_team_memberships_team_id`, `pk_team_memberships`
- `teams`: `ix_teams_org_unit_id`, `pk_teams`, `uq_teams_team_key`
- `whatsapp_message_occurrences`: `ix_whatsapp_message_occurrences_message_id`, `pk_whatsapp_message_occurrences`, `uq_whatsapp_occurrence_position`
- `whatsapp_messages`: `ix_whatsapp_messages_message_timestamp`, `ix_whatsapp_messages_sender_normalized`, `pk_whatsapp_messages`, `uq_whatsapp_messages_fingerprint`

## Findings

### `cloud_service_knowledge` holds no rows, and that is correct

The table stores curated, human-authored prose about a service, attached by
a RESTRICT foreign key to `cmdb_ci_service`. It is empty because nobody has
written any.

The path was traced end to end and works:

- `PUT /api/knowledge/services/{service_id}/knowledge` is registered and
  covered by API, contract and freshness tests;
- `catalog.upsert_knowledge` enrols in the source-publication barrier and
  records the revision closure, so a save makes the service profile stale and
  the index refreshes it;
- the profile builder reads the table into a dictionary keyed by service, so
  a service with no entry simply has no knowledge section - which is why 25
  catalogue rows already produce 25 `cloud_service_profile` documents;
- the frontend service editor calls the same endpoint.

Catalogue sync deliberately does not invent human-written knowledge. Seeding
prose to make the count non-zero would put fabricated content into the
assistant's company corpus, which is the one thing this table must never
contain.

### `teams` is empty, and no longer causes unnamed teams

Phase 17.1 added the authoritative `sys_user_group` mirror, so an assignment
group with no local `teams` row now resolves to ServiceNow's own name instead
of rendering as `צוות לא ממופה`. `teams` keeps its role as the local override
and stays empty until Phase 21 fills it.

### Nothing is recommended for deletion

No table in this schema is obsolete. The nine empty ones are future-phase
foundations or un-authored knowledge; the audit trails are small; and the
superseded search generations are retained as rollback provenance rather than
as waste. Any future retention policy needs named protected generations,
proof of source reconstructability, a verified backup and a bounded cleanup
that cannot race a writer or a cutover.
