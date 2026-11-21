# CloudVision Data Dictionary

Generated from the SQLAlchemy models by
`scripts/generate_data_dictionary.py`. Do not edit by hand - change the
models and regenerate.

For the design reasoning behind these tables see
[`DATABASE_MODEL.md`](DATABASE_MODEL.md).

## Ownership legend

| Ownership | Meaning |
|---|---|
| ServiceNow mirror | Table and column names are validated ServiceNow internal names. Read-only source facts. |
| WhatsApp source | Canonical facts parsed from a WhatsApp export. |
| WhatsApp provenance | Which import a message was seen in. |
| Grafana source (local model) | Shape for Grafana-derived DCI data. |
| CloudVision derived | Calculated by CloudVision. |
| CloudVision correlation | Inferred relationships between sources. |
| CloudVision local | Data CloudVision owns outright, such as the org chart. |
| CloudVision metadata | Import and synchronisation bookkeeping. |
| Offline knowledge | General reference material about technologies, carried in from a prepared local pack. Explains how something works; never states what this company runs. |

Columns ending in `_db` are **always** CloudVision-derived, never source facts.

## Tables

### `activity_approval_events`

**Ownership:** CloudVision local

What the coordination meeting approved: one row per approval or withdrawal of an approval of a Change, never updated or deleted - the latest row for a Change is its current state. Keyed by the Change's `sys_id` with no foreign key, so a re-import of the mirror neither blocks nor erases it; each approval stores the planned window the activity had when it was given, as a record of what the meeting saw - nothing compares it with the activity later: an approval stays an approval when the activity is rescheduled, until it is withdrawn.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `change_sys_id` | VARCHAR(32) | no | CloudVision local |
| `action` | VARCHAR(16) | no | CloudVision local |
| `occurred_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `planned_start` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `planned_end` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |

**Check constraints:**

- `ck_activity_approval_events_activity_approval_action_allowed`: `action IN ('approved', 'revoked')`

**Indexes:**

- `ix_activity_approval_events_change` on `change_sys_id`, `id`

### `activity_attachment_content`

**Ownership:** CloudVision local

The bytes of a Change's file, and the metadata of the version they belong to: one row per file, the *current stored version*, replaced in place - there is no archive of earlier versions. Written only by the synchronisation, after the new bytes were received whole, counted, hashed and validated against the source's current version, in one transaction with that version; served by the activity record without any request to ServiceNow. Deleted with its file's row, and by the synchronisation when a removal is confirmed. PostgreSQL itself checks that `byte_count` is the length of `content` and that `sha256` is its digest. `content` is not selected by any list query and is not indexed.

**Primary key:** `source_instance`, `sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `source_instance` | VARCHAR(255) | no | CloudVision local |
| `sys_id` | VARCHAR(32) | no | CloudVision local |
| `content` | BYTEA | no | CloudVision local |
| `byte_count` | BIGINT | no | CloudVision local |
| `sha256` | VARCHAR(64) | no | CloudVision local |
| `source_updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `source_updated_raw` | TEXT | yes | CloudVision local |
| `file_name` | TEXT | yes | CloudVision local |
| `content_type` | VARCHAR(255) | yes | CloudVision local |
| `source_size_bytes` | BIGINT | yes | CloudVision local |
| `published_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Foreign keys:**

- `fk_attachment_content_file`: (`source_instance`, `sys_id`) -> `activity_attachment_files` (`source_instance`, `sys_id`) ON DELETE CASCADE

**Check constraints:**

- `ck_activity_attachment_content_byte_count_non_negative`: `byte_count >= 0`
- `ck_activity_attachment_content_content_length_ok`: `octet_length(content) = byte_count`
- `ck_activity_attachment_content_checksum_ok`: `encode(sha256(content), 'hex') = sha256`

### `activity_attachment_files`

**Ownership:** CloudVision local

What the source says about one file of a Change - the *observed* version - collected from ServiceNow's `sys_attachment` for the activity record, and the durable state of the work of fetching its bytes. A file is the one its instance calls that: the identity is (`source_instance`, `sys_id`), never a name or a bare `sys_id`. The bytes are in `activity_attachment_content`; `source_updated_at` here is the newest source version *observed* and the content row's is the version whose bytes are served - they differ while a replacement is pending or has failed. `content_status` (`pending`, `available`, `failed`, `oversize`) with its failure classification, attempt time, failure count and back-off is what makes a failed download survive a cursor that moved on, a crashed worker and a restart: the work is every observed version whose bytes are not stored. A row the source stops returning gets `missing_at` after the removal is confirmed (its bytes are deleted) and is kept as a tombstone.

**Primary key:** `source_instance`, `sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `source_instance` | VARCHAR(255) | no | CloudVision local |
| `sys_id` | VARCHAR(32) | no | CloudVision local |
| `activity_sys_id` | VARCHAR(32) | no | CloudVision local |
| `table_name` | VARCHAR(128) | no | CloudVision local |
| `file_name` | TEXT | yes | CloudVision local |
| `content_type` | VARCHAR(255) | yes | CloudVision local |
| `size_bytes` | BIGINT | yes | CloudVision local |
| `source_created_by` | VARCHAR(255) | yes | CloudVision local |
| `source_created_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `source_updated_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `source_updated_raw` | TEXT | yes | CloudVision local |
| `collected_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `missing_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `content_status` | VARCHAR(16) | no | CloudVision local |
| `content_failure` | VARCHAR(64) | yes | CloudVision local |
| `content_attempted_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `content_failure_count` | INTEGER | no | CloudVision local |
| `content_retry_after` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |

**Check constraints:**

- `ck_activity_attachment_files_content_status_allowed`: `content_status IN ('pending', 'available', 'failed', 'oversize')`

**Indexes:**

- `ix_activity_attachment_files_activity` on `activity_sys_id` (where `missing_at IS NULL`)
- `ix_activity_attachment_files_pending` on `content_status`, `content_retry_after` (where `missing_at IS NULL AND content_status <> 'available'`)

### `activity_child_rows`

**Ownership:** CloudVision local

One row of one of the six related tables of the activity record, whichever table it came from: an envelope (source table, identity, the activity it belongs to, source timestamps) and the approved columns as the source returned them, in `values` (JSONB, because the company tables have different, company-owned columns). Collected by the background synchronisation; never deleted by it - a row the source stops returning gets `missing_at`.

**Primary key:** `source_table`, `sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `source_table` | VARCHAR(128) | no | CloudVision local |
| `sys_id` | VARCHAR(32) | no | CloudVision local |
| `section_key` | VARCHAR(40) | no | CloudVision local |
| `activity_sys_id` | VARCHAR(32) | no | CloudVision local |
| `values` | JSONB | no | CloudVision local |
| `source_created_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `source_updated_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `collected_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `mapping_version` | INTEGER | no | CloudVision local |
| `missing_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |

**Indexes:**

- `ix_activity_child_rows_activity_section` on `activity_sys_id`, `section_key` (where `missing_at IS NULL`)

### `activity_child_sources`

**Ownership:** CloudVision local

The verified mapping of each section of the activity record (and of the form's field labels and the file-attachment columns): the table, the column that links a row to its Change, the order column and the kept columns with their labels and types. The synchronisation reads only what is stored here; a mapping the instance's metadata no longer matches is marked `changed` and its publication stops until an operator accepts the new one.

**Primary key:** `section_key`

| Column | Type | Null | Origin |
|---|---|---|---|
| `section_key` | VARCHAR(40) | no | CloudVision local |
| `table_name` | VARCHAR(128) | no | CloudVision local |
| `state` | VARCHAR(16) | no | CloudVision local |
| `reason` | VARCHAR(64) | yes | CloudVision local |
| `parent_field` | VARCHAR(128) | yes | CloudVision local |
| `relationship_source` | VARCHAR(32) | yes | CloudVision local |
| `order_field` | VARCHAR(128) | yes | CloudVision local |
| `columns` | JSONB | no | CloudVision local |
| `mapping_version` | INTEGER | no | CloudVision local |
| `instance_host` | VARCHAR(255) | yes | CloudVision local |
| `verified_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `proposed` | JSONB | yes | CloudVision local |

**Check constraints:**

- `ck_activity_child_sources_activity_child_source_state_allowed`: `state IN ('mapped', 'unavailable', 'unmapped', 'forbidden', 'changed', 'error')`

### `activity_child_state`

**Ownership:** CloudVision local

Where one activity's related data stands: when a read of every stream completed and was published together (`synced_at`, NULL until then), whether it is waiting for a refresh (`dirty_since`), which attachment each file-attachment column holds, the removals the synchronisation held back as looking like a read problem (`pending_removals`: section or `files` -> when first seen), and the back-off after a failed read.

**Primary key:** `activity_sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `activity_sys_id` | VARCHAR(32) | no | CloudVision local |
| `synced_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `dirty_since` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `file_columns` | JSONB | no | CloudVision local |
| `mapping_version` | INTEGER | no | CloudVision local |
| `pending_removals` | JSONB | no | CloudVision local |
| `attempted_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `failure_count` | INTEGER | no | CloudVision local |
| `last_error` | TEXT | yes | CloudVision local |

**Indexes:**

- `ix_activity_child_state_dirty` on `dirty_since` (where `dirty_since IS NOT NULL`)

### `ai_conversations`

**Ownership:** CloudVision local

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `title` | VARCHAR(256) | yes | CloudVision local |
| `last_message_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `deleted_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Indexes:**

- `ix_ai_conversations_activity` on `deleted_at`

### `ai_message_sources`

**Ownership:** CloudVision local

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `message_id` | BIGINT | no | CloudVision local |
| `evidence_id` | VARCHAR(16) | no | CloudVision local |
| `evidence_type` | VARCHAR(24) | no | CloudVision local |
| `ordinal` | INTEGER | no | CloudVision local |
| `source_kind` | VARCHAR(32) | yes | CloudVision local |
| `source_table` | VARCHAR(128) | yes | CloudVision local |
| `source_identity` | VARCHAR(128) | yes | CloudVision local |
| `source_reference` | VARCHAR(128) | yes | CloudVision local |
| `search_generation_id` | BIGINT | yes | CloudVision local |
| `search_document_id` | BIGINT | yes | CloudVision local |
| `search_chunk_index` | INTEGER | yes | CloudVision local |
| `score` | FLOAT | yes | CloudVision local |
| `source_timestamp` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |

**Unique constraints:**

- `uq_ai_message_sources_evidence` on `message_id`, `evidence_id`

**Indexes:**

- `ix_ai_message_sources_message` on `message_id`, `ordinal`

**Foreign keys:**

- `message_id` -> `ai_messages.id`

### `ai_messages`

**Ownership:** CloudVision local

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `conversation_id` | BIGINT | no | CloudVision local |
| `role` | VARCHAR(16) | no | CloudVision local |
| `content` | TEXT | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `route` | VARCHAR(16) | yes | CloudVision local |
| `model` | VARCHAR(128) | yes | CloudVision local |
| `model_version` | VARCHAR(64) | yes | CloudVision local |
| `latency_ms` | INTEGER | yes | CloudVision local |
| `insufficient_evidence` | BOOLEAN | yes | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |

**Check constraints:**

- `ck_ai_messages_ai_messages_role_allowed`: `role IN ('user', 'assistant')`

**Indexes:**

- `ix_ai_messages_conversation` on `conversation_id`, `id`

**Foreign keys:**

- `conversation_id` -> `ai_conversations.id`

### `change_classifications`

**Ownership:** CloudVision derived

AI/rule classifications of a change with confidence, evidence and model version. Kept out of the mirror so classifications can be re-run and compared.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision derived |
| `change_sys_id` | VARCHAR(32) | no | CloudVision derived |
| `classification_type` | VARCHAR(64) | no | CloudVision derived |
| `classification_value` | VARCHAR(64) | yes | CloudVision derived |
| `confidence` | NUMERIC(5, 4) | yes | CloudVision derived |
| `reason` | TEXT | yes | CloudVision derived |
| `model_name` | VARCHAR(128) | yes | CloudVision derived |
| `model_version` | VARCHAR(64) | yes | CloudVision derived |
| `classifier_version` | VARCHAR(64) | yes | CloudVision derived |
| `prompt_version` | VARCHAR(64) | yes | CloudVision derived |
| `input_fingerprint` | VARCHAR(64) | yes | CloudVision derived |
| `status` | VARCHAR(32) | no | CloudVision derived |
| `failure_reason` | VARCHAR(64) | yes | CloudVision derived |
| `classified_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `is_current` | BOOLEAN | no | CloudVision derived |
| `metadata` | JSONB | no | CloudVision derived |

**Check constraints:**

- `ck_change_classifications_confidence_between_zero_and_one`: `confidence IS NULL OR (confidence >= 0 AND confidence <= 1)`
- `ck_change_classifications_status_allowed`: `status IN ('accepted', 'pending_default', 'low_confidence', 'invalid_json', 'invalid_label', 'invalid_confidence', 'empty_input', 'model_unavailable', 'timeout', 'internal_validation_error')`

**Indexes:**

- `ix_change_classifications_change_sys_id` on `change_sys_id`
- `uq_change_classifications_current` on `change_sys_id`, `classification_type` (unique)

**Foreign keys:**

- `change_sys_id` -> `change_request.sys_id`
- `classification_value` -> `change_type_values.key`

### `change_request`

**Ownership:** ServiceNow mirror

Mirror of the ServiceNow `change_request` table: planned operational change activities. Also carries CloudVision's derived timing and classification columns.

**Primary key:** `sys_id`

| Column | Type | Null | Origin | CloudVision logical name |
|---|---|---|---|---|
| `u_state` | INTEGER | yes | ServiceNow source field | u_state |
| `start_date` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | planned_start |
| `end_date` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | planned_end |
| `u_duration` | INTERVAL | yes | ServiceNow source field | planned_duration |
| `business_service` | TEXT | yes | ServiceNow source field | service |
| `assignment_group` | TEXT | yes | ServiceNow source field | assignment_group |
| `u_type` | INTEGER | yes | ServiceNow source field | u_type |
| `db_duration` | INTERVAL | yes | CloudVision derived | - |
| `db_actual_start_date` | TIMESTAMP WITH TIME ZONE | yes | CloudVision derived | - |
| `db_actual_end_date` | TIMESTAMP WITH TIME ZONE | yes | CloudVision derived | - |
| `db_actual_duration` | INTERVAL | yes | CloudVision derived | - |
| `db_actual_unused_percents` | NUMERIC(12, 3) | yes | CloudVision derived | - |
| `db_actual_percents_exceeded` | NUMERIC(12, 3) | yes | CloudVision derived | - |
| `db_delay_duration` | INTERVAL | yes | CloudVision derived | - |
| `db_change_type` | VARCHAR(64) | yes | CloudVision derived | - |
| `sys_id` | VARCHAR(32) | no | ServiceNow source field | sys_id |
| `sys_created_on` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | sys_created_on |
| `sys_updated_on` | TIMESTAMP WITH TIME ZONE | no | ServiceNow source field | sys_updated_on |
| `number` | VARCHAR(64) | yes | ServiceNow source field | number |
| `short_description` | TEXT | yes | ServiceNow source field | short_description |
| `description` | TEXT | yes | ServiceNow source field | description |
| `attributes` | JSONB | no | CloudVision registry fields (see below) | - |

**Check constraints:**

- `ck_change_request_db_duration_positive`: `db_duration IS NULL OR db_duration > INTERVAL '0'`
- `ck_change_request_duration_actual_non_negative`: `db_actual_duration IS NULL OR db_actual_duration >= INTERVAL '0'`
- `ck_change_request_duration_delay_non_negative`: `db_delay_duration IS NULL OR db_delay_duration >= INTERVAL '0'`
- `ck_change_request_exceeded_percent_non_negative`: `db_actual_percents_exceeded IS NULL OR db_actual_percents_exceeded >= 0`
- `ck_change_request_unused_percent_non_negative`: `db_actual_unused_percents IS NULL OR db_actual_unused_percents >= 0`

**Indexes:**

- `ix_change_request_assignment_group` on `assignment_group`
- `ix_change_request_db_change_type` on `db_change_type`
- `ix_change_request_number` on `number`
- `ix_change_request_planned_window` on `start_date`, `end_date`
- `ix_change_request_sys_updated_on` on `sys_updated_on`
- `ix_change_request_u_state` on `u_state`
- `ix_change_request_u_type` on `u_type`

**Foreign keys:**

- `db_change_type` -> `change_type_values.key`

**Registry fields (migration 0057).** The thirteen typed source columns above are an exhaustive contract and are not widened. The three form fields the activity record shows beyond them - `u_operational_impact_selectbox` (a glide list of the field's own choices; `attributes.operational_impact` `{values, label}`), `u_affected_sites` (a glide list of `cmdb_ci_datacenter` references, kept by display name; `attributes.affected_sites` `{values, label}`) and `u_merhav` (`attributes.merhav` `{value, label}`) - are declared in `config/servicenow_schema.toml` as `attributes` fields of the code-managed `change_request` source. They ride the one read the table already gets (no request of their own, and the datacenter table is never imported), are merged key by key (a key the response did not carry is left alone, one it carried empty is cleared) and are only shown: nothing is filtered, grouped or derived from them. A Change mirrored before the migration holds `{}` until ServiceNow sends it again or the initial import runs with `--refresh-existing`.

### `change_state_history`

**Ownership:** CloudVision derived

Every observed state transition of a change. Makes actual start/end reconstructable, which a latest-row mirror alone cannot do.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision derived |
| `change_sys_id` | VARCHAR(32) | no | CloudVision derived |
| `previous_state` | INTEGER | yes | CloudVision derived |
| `new_state` | INTEGER | no | CloudVision derived |
| `source_sys_updated_on` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `observed_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `sync_run_id` | BIGINT | yes | CloudVision derived |
| `metadata` | JSONB | no | CloudVision derived |

**Unique constraints:**

- `uq_change_state_history_transition` on `change_sys_id`, `source_sys_updated_on`, `previous_state`, `new_state`

**Indexes:**

- `ix_change_state_history_change_sys_id` on `change_sys_id`
- `ix_change_state_history_new_state` on `new_state`
- `ix_change_state_history_observed_at` on `observed_at`

**Foreign keys:**

- `change_sys_id` -> `change_request.sys_id`
- `sync_run_id` -> `sync_runs.id`

### `change_type_values`

**Ownership:** CloudVision lookup

Allowed values for `db_change_type`, with English and Hebrew display labels.

**Primary key:** `key`

| Column | Type | Null | Origin |
|---|---|---|---|
| `key` | VARCHAR(64) | no | CloudVision lookup |
| `display_name_en` | VARCHAR(128) | no | CloudVision lookup |
| `display_name_he` | VARCHAR(128) | no | CloudVision lookup |
| `active` | BOOLEAN | no | CloudVision lookup |
| `sort_order` | INTEGER | no | CloudVision lookup |

### `changeforge_cutover`

**Ownership:** CloudVision local

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `state` | VARCHAR(16) | no | CloudVision local |
| `cutover_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `baseline_cutoff_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `bootstrap_completed_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |

**Check constraints:**

- `ck_changeforge_cutover_changeforge_cutover_singleton`: `id = 1`
- `ck_changeforge_cutover_changeforge_cutover_state_allowed`: `state IN ('NOT_STARTED', 'IN_PROGRESS', 'COMPLETED')`
- `ck_changeforge_cutover_changeforge_cutover_window_ordered`: `baseline_cutoff_at IS NULL OR cutover_at IS NULL OR baseline_cutoff_at < cutover_at`

### `client_presence`

**Ownership:** CloudVision local

Whether a browser has CloudVision open: one row, holding the last moment one said so (`POST /api/presence`, a minute apart). The scheduler reads it before an interval synchronisation of ServiceNow and makes no requests when nobody has been seen for `SERVICENOW_SYNC_BROWSER_GRACE_SECONDS`; the nightly comparison and the run at start-up ignore it. A timestamp and nothing else.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | SMALLINT | no | CloudVision local |
| `last_seen_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Check constraints:**

- `ck_client_presence_single_row`: `id = 1`

### `cloud_service_dependencies`

**Ownership:** CloudVision local

One mirrored service requiring another, directional. Self-edges and duplicate directed pairs are refused. The edge is CloudVision's; both endpoints are ServiceNow's.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `dependent_service_id` | VARCHAR(32) | no | CloudVision local |
| `required_service_id` | VARCHAR(32) | no | CloudVision local |
| `description` | TEXT | yes | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Unique constraints:**

- `uq_cloud_service_dependencies_edge` on `dependent_service_id`, `required_service_id`

**Check constraints:**

- `ck_cloud_service_dependencies_ck_cloud_service_dependencies_not_self`: `dependent_service_id <> required_service_id`

**Indexes:**

- `ix_cloud_service_dependencies_dependent` on `dependent_service_id`
- `ix_cloud_service_dependencies_required` on `required_service_id`

**Foreign keys:**

- `dependent_service_id` -> `cmdb_ci_service.sys_id`
- `required_service_id` -> `cmdb_ci_service.sys_id`

### `cloud_service_knowledge`

**Ownership:** CloudVision local

The company's own knowledge about running one of its services - purpose, internal description, customer usage, operations, architecture and support. One profile per service.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `service_id` | VARCHAR(32) | no | CloudVision local |
| `purpose` | TEXT | yes | CloudVision local |
| `internal_description` | TEXT | yes | CloudVision local |
| `customer_usage` | TEXT | yes | CloudVision local |
| `common_use_cases` | TEXT | yes | CloudVision local |
| `operational_notes` | TEXT | yes | CloudVision local |
| `architecture_notes` | TEXT | yes | CloudVision local |
| `support_context` | TEXT | yes | CloudVision local |
| `source_note` | TEXT | yes | CloudVision local |
| `knowledge_scope` | VARCHAR(32) | no | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Unique constraints:**

- `uq_cloud_service_knowledge_service` on `service_id`

**Check constraints:**

- `ck_cloud_service_knowledge_ck_cloud_service_knowledge_scope`: `knowledge_scope IN ('company_internal')`

**Foreign keys:**

- `service_id` -> `cmdb_ci_service.sys_id`

### `cmdb_ci_service`

**Ownership:** ServiceNow mirror

Mirror of the ServiceNow `cmdb_ci_service` table: the authoritative catalogue of the company's cloud services. CloudVision reads it and never writes it, and every piece of local knowledge below attaches to its `sys_id`. `assignment_group` is the owning cloud team, stored as the group's display name.

**Primary key:** `sys_id`

| Column | Type | Null | Origin | CloudVision logical name |
|---|---|---|---|---|
| `sys_id` | VARCHAR(32) | no | ServiceNow source field | sys_id |
| `sys_created_on` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | sys_created_on |
| `sys_updated_on` | TIMESTAMP WITH TIME ZONE | no | ServiceNow source field | sys_updated_on |
| `name` | TEXT | yes | ServiceNow source field | name |
| `number` | VARCHAR(64) | yes | ServiceNow source field | number |
| `short_description` | TEXT | yes | ServiceNow source field | short_description |
| `operational_status` | INTEGER | yes | ServiceNow source field | operational_status |
| `assignment_group` | TEXT | yes | ServiceNow source field | assignment_group |

**Indexes:**

- `ix_cmdb_ci_service_assignment_group` on `assignment_group`
- `ix_cmdb_ci_service_name` on `name`
- `ix_cmdb_ci_service_number` on `number`
- `ix_cmdb_ci_service_sys_updated_on` on `sys_updated_on`

### `company_search_revisions`

**Ownership:** CloudVision metadata

The authoritative revision of one company-knowledge search document. Advanced inside the same transaction as any write that changes what the document says, which is how the index knows work is owed after a process dies between a commit and its refresh. `source_table` names the document identity - `cloud_service_profile`, `customer_profile`, `customer_system_profile` - not a physical table.

**Primary key:** `source_table`, `source_identity`

| Column | Type | Null | Origin |
|---|---|---|---|
| `source_table` | VARCHAR(64) | no | CloudVision metadata |
| `source_identity` | VARCHAR(64) | no | CloudVision metadata |
| `revision` | BIGINT | no | CloudVision metadata |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |

**Check constraints:**

- `ck_company_search_revisions_ck_company_search_revisions_positive`: `revision >= 1`

**Indexes:**

- `ix_company_search_revisions_updated` on `updated_at`

### `conversation_group_messages`

**Ownership:** CloudVision derived

Membership of one message occurrence in a conversation group. Occurrence-based, so a repeated canonical message keeps both positions.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision derived |
| `conversation_group_id` | BIGINT | no | CloudVision derived |
| `whatsapp_message_id` | BIGINT | no | CloudVision derived |
| `whatsapp_message_occurrence_id` | BIGINT | yes | CloudVision derived |
| `position` | INTEGER | yes | CloudVision derived |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

**Unique constraints:**

- `uq_conversation_group_occurrence` on `conversation_group_id`, `whatsapp_message_occurrence_id`

**Indexes:**

- `ix_conversation_group_messages_message_id` on `whatsapp_message_id`
- `ix_conversation_group_messages_occurrence_id` on `whatsapp_message_occurrence_id`

**Foreign keys:**

- `conversation_group_id` -> `conversation_groups.id`
- `whatsapp_message_id` -> `whatsapp_messages.id`
- `whatsapp_message_occurrence_id` -> `whatsapp_message_occurrences.id`

### `conversation_groups`

**Ownership:** CloudVision derived

One deterministic conversation window inside one import, identified by import, algorithm version and gap.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision derived |
| `group_type` | VARCHAR(64) | no | CloudVision derived |
| `title` | TEXT | yes | CloudVision derived |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision derived |
| `ended_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision derived |
| `confidence` | FLOAT | yes | CloudVision derived |
| `algorithm_version` | VARCHAR(64) | yes | CloudVision derived |
| `source_import_id` | BIGINT | yes | CloudVision derived |
| `effective_gap_seconds` | INTEGER | yes | CloudVision derived |
| `start_source_message_index` | INTEGER | yes | CloudVision derived |
| `end_source_message_index` | INTEGER | yes | CloudVision derived |
| `metadata` | JSONB | no | CloudVision derived |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

**Indexes:**

- `ix_conversation_groups_source_import_id` on `source_import_id`
- `ix_conversation_groups_started_at` on `started_at`
- `uq_conversation_groups_scope` on `source_import_id`, `algorithm_version`, `effective_gap_seconds`, `start_source_message_index` (unique)

**Foreign keys:**

- `source_import_id` -> `source_imports.id`

### `customer_system_services`

**Ownership:** CloudVision local

Which cloud services a customer system consumes. The many-to-many that answers who is affected when a service is. `service_id` references the mirrored `cmdb_ci_service`.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `system_id` | BIGINT | no | CloudVision local |
| `service_id` | VARCHAR(32) | no | CloudVision local |
| `usage_note` | TEXT | yes | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Unique constraints:**

- `uq_customer_system_services_pair` on `system_id`, `service_id`

**Indexes:**

- `ix_customer_system_services_service` on `service_id`
- `ix_customer_system_services_system` on `system_id`

**Foreign keys:**

- `service_id` -> `cmdb_ci_service.sys_id`
- `system_id` -> `customer_systems.id`

### `customer_systems`

**Ownership:** CloudVision local

An application or platform a customer runs on the cloud. Belongs to exactly one customer; names are unique within that customer.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `customer_id` | BIGINT | no | CloudVision local |
| `name` | VARCHAR(256) | no | CloudVision local |
| `description` | TEXT | yes | CloudVision local |
| `owner_contact` | VARCHAR(256) | yes | CloudVision local |
| `active` | BOOLEAN | no | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Unique constraints:**

- `uq_customer_systems_name_per_customer` on `customer_id`, `name`

**Indexes:**

- `ix_customer_systems_customer` on `customer_id`

**Foreign keys:**

- `customer_id` -> `customers.id`

### `customers`

**Ownership:** CloudVision local

A customer or project the cloud serves. CloudVision-owned.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `customer_key` | VARCHAR(128) | no | CloudVision local |
| `name` | VARCHAR(256) | no | CloudVision local |
| `description` | TEXT | yes | CloudVision local |
| `active` | BOOLEAN | no | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Unique constraints:**

- `uq_customers_key` on `customer_key`

**Indexes:**

- `ix_customers_name` on `name`

### `dci_links`

**Ownership:** Grafana source (local model)

One DCI circuit between two sites.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | Grafana source (local model) |
| `link_key` | VARCHAR(128) | no | Grafana source (local model) |
| `site_a_id` | BIGINT | no | Grafana source (local model) |
| `site_b_id` | BIGINT | no | Grafana source (local model) |
| `link_type` | VARCHAR(8) | no | Grafana source (local model) |
| `display_name` | VARCHAR(128) | yes | Grafana source (local model) |
| `active` | BOOLEAN | no | Grafana source (local model) |
| `metadata` | JSONB | no | Grafana source (local model) |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | Grafana source (local model) |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | Grafana source (local model) |

**Unique constraints:**

- `uq_dci_links_link_key` on `link_key`

**Check constraints:**

- `ck_dci_links_link_type_allowed`: `link_type IN ('data', 'OOB')`
- `ck_dci_links_sites_differ`: `site_a_id <> site_b_id`

**Indexes:**

- `ix_dci_links_link_type` on `link_type`
- `ix_dci_links_site_a_id` on `site_a_id`
- `ix_dci_links_site_b_id` on `site_b_id`

**Foreign keys:**

- `site_a_id` -> `dci_sites.id`
- `site_b_id` -> `dci_sites.id`

### `dci_observations`

**Ownership:** Grafana source (local model)

A timestamped status reading for one link.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | Grafana source (local model) |
| `dci_link_id` | BIGINT | no | Grafana source (local model) |
| `observed_at` | TIMESTAMP WITH TIME ZONE | no | Grafana source (local model) |
| `status` | VARCHAR(8) | no | Grafana source (local model) |
| `source_name` | VARCHAR(64) | no | Grafana source (local model) |
| `source_observation_key` | VARCHAR(256) | yes | Grafana source (local model) |
| `payload_hash` | VARCHAR(64) | yes | Grafana source (local model) |
| `metadata` | JSONB | no | Grafana source (local model) |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | Grafana source (local model) |

**Unique constraints:**

- `uq_dci_observation_point` on `dci_link_id`, `observed_at`

**Check constraints:**

- `ck_dci_observations_status_allowed`: `status IN ('up', 'down', 'unknown')`

**Indexes:**

- `ix_dci_observations_link_status` on `dci_link_id`, `status`
- `ix_dci_observations_observed_at` on `observed_at`
- `uq_dci_observations_source_key` on `source_name`, `source_observation_key` (unique)

**Foreign keys:**

- `dci_link_id` -> `dci_links.id`

### `dci_sites`

**Ownership:** Grafana source (local model)

A data centre.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | Grafana source (local model) |
| `site_key` | VARCHAR(64) | no | Grafana source (local model) |
| `display_name` | VARCHAR(128) | no | Grafana source (local model) |
| `active` | BOOLEAN | no | Grafana source (local model) |
| `metadata` | JSONB | no | Grafana source (local model) |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | Grafana source (local model) |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | Grafana source (local model) |

**Unique constraints:**

- `uq_dci_sites_site_key` on `site_key`

### `incident`

**Ownership:** ServiceNow mirror

Mirror of the ServiceNow `incident` table: customer tickets.

**Primary key:** `sys_id`

| Column | Type | Null | Origin | CloudVision logical name |
|---|---|---|---|---|
| `priority` | INTEGER | yes | ServiceNow source field | priority |
| `urgency` | INTEGER | yes | ServiceNow source field | urgency |
| `impact` | INTEGER | yes | ServiceNow source field | impact |
| `opened_at` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | opened_at |
| `resolved_at` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | resolved_at |
| `caller_id` | VARCHAR(32) | yes | ServiceNow source field | caller |
| `company` | VARCHAR(32) | yes | ServiceNow source field | company |
| `business_service` | VARCHAR(32) | yes | ServiceNow source field | service |
| `comments` | TEXT | yes | ServiceNow source field | comments |
| `work_notes` | TEXT | yes | ServiceNow source field | work_notes |
| `sys_id` | VARCHAR(32) | no | ServiceNow source field | sys_id |
| `sys_created_on` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | sys_created_on |
| `sys_updated_on` | TIMESTAMP WITH TIME ZONE | no | ServiceNow source field | sys_updated_on |
| `number` | VARCHAR(64) | yes | ServiceNow source field | number |
| `short_description` | TEXT | yes | ServiceNow source field | short_description |
| `description` | TEXT | yes | ServiceNow source field | description |
| `assignment_group` | VARCHAR(32) | yes | ServiceNow source field | assignment_group |
| `state` | INTEGER | yes | ServiceNow source field | state |
| `active` | BOOLEAN | yes | ServiceNow source field | active |
| `assigned_to` | VARCHAR(32) | yes | ServiceNow source field | assigned_to |
| `closed_at` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | closed_at |
| `u_project` | VARCHAR(32) | yes | ServiceNow source field | project |
| `u_project_name` | TEXT | yes | ServiceNow source field (the same field's display text) | project |
| `u_first_response_at` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | first_response_at |
| `category` | VARCHAR(64) | yes | ServiceNow source field | category |
| `u_environment` | VARCHAR(32) | yes | ServiceNow source field | environment |
| `attributes` | JSONB | no | CloudVision registry fields (see below) | - |

**Indexes:**

- `ix_incident_assignment_group` on `assignment_group`
- `ix_incident_number` on `number`
- `ix_incident_opened_at` on `opened_at`
- `ix_incident_priority` on `priority`
- `ix_incident_state` on `state`
- `ix_incident_sys_updated_on` on `sys_updated_on`

**Registry fields (migration 0043).** `category` is the stored choice value (`usage/configuration issue`, `bug`, ...: spaces and slashes are part of the value), `u_environment` the environment choice, raw: in the company's profile `1` Non production, `4` Pre production, `2` Production, `3` I don't know / Not relevant. Both are NULL until ServiceNow sends the row again; nothing is backfilled, and the development instance has no `u_environment` (NULL is *unknown*, never "not production"). `attributes` holds the fields `config/servicenow_schema.toml` declares with `store = "attributes"` (the caller's name and phone, the project name, the business-impact text, subscribers ...), merged key by key; nothing that is filtered, grouped or searched on lives there. `impact` is the choice value (company: `4` Urgent, `1` High, `2` Normal, `3` Low) - its order of severity is the registry's `rank`, not the number.

**Status for the dashboards.** The stage of a ticket is read from the native `state` and from nothing else: the registry's `incident_state` ladder (`config/servicenow_schema.toml`) gives each state its stage - New, In Progress, and Resolved or Closed as the last shape - and a ticket On Hold or Canceled is not shown. The custom `u_new_status` was dropped in migration `0052`. A NULL `state` is counted as unclassified; a state outside the ladder is kept as stored and reported as unsupported. `closed_at` is when the incident was closed, a different instant from `resolved_at`; the Tickets dashboard's handling time ends at it.

### `incident_first_responses`

**Ownership:** CloudVision derived

When a ticket was first answered, as its customer-visible journal records it: the timestamp of the first comment written after the ticket opened by someone other than the caller or an automation author, and who wrote it. `first_response_at` NULL means the journal was read and nobody has answered yet, which is a fact; a missing row means the ticket has not been looked at (a ticket that is not Urgent and has no `u_first_response_at` is never looked at: it has no measurement). Written only by the first-response plan (one GET per round, for the Urgent tickets with no answer yet; the journal entries are kept in memory and forgotten, only this result is stored). `source_journal_id` names the entry the answer rests on, `evidence_level` how it was found, `rule_version` the rule it was found under, `coverage` whether the whole journal of the ticket was read, and `cohort` which tickets were asked about. A deleted row loses nothing ServiceNow cannot give back.

**Primary key:** `incident_sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `incident_sys_id` | VARCHAR(32) | no | CloudVision derived |
| `first_response_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision derived |
| `responder` | TEXT | yes | CloudVision derived |
| `checked_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `source_journal_id` | VARCHAR(32) | yes | CloudVision derived |
| `evidence_level` | VARCHAR(64) | yes | CloudVision derived |
| `rule_version` | VARCHAR(32) | yes | CloudVision derived |
| `coverage` | VARCHAR(24) | yes | CloudVision derived |
| `cohort` | VARCHAR(32) | yes | CloudVision derived |

**Foreign keys:**

- `incident_sys_id` -> `incident.sys_id` (on delete cascade)

### `incident_sla_checks`

**Ownership:** CloudVision derived

A ticket's SLAs were read at this moment, as the ticket was at `source_updated_at`. "Carries none" and "not looked at yet" are different facts, and only this row tells them apart: a ticket with a row here and none in `incident_slas` was read and carries no SLA; a ticket with no row was not read, and a figure about it says it is incomplete. A ticket is read again when it changed, and until a read has been made an hour after it was opened (the SLA engine attaches its first SLAs a little after it exists). Written only by the `sla_matches` step of the record-facts job, GET only.

**Primary key:** `incident_sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `incident_sys_id` | VARCHAR(32) | no | CloudVision derived |
| `source_updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `checked_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

**Foreign keys:**

- `incident_sys_id` -> `incident.sys_id` (on delete cascade)

### `incident_sla_responses`

**Ownership:** CloudVision derived

When a ticket was first answered, as the end of its first SLA cycle says (the company's source, every priority; migration `0059`). The SLA a ticket is given for its priority (`Priority Low`, `Priority Moderate`, `Priority High - Iron Swords`, `Priority Critical - Iron Swords`) starts a cycle when the ticket opens - or when the customer answers - and stops it when the support team moves the ticket on; the end of the **first** cycle is the first answer. One row per ticket and nothing else: `cycle_started_at` is when that cycle began, `first_response_at` when it ended (the latest stop among its rows: a ticket whose priority was changed has two definitions in the first cycle, started together), `sla_updated_on` the newest `sys_updated_on` of the `task_sla` rows it is made of. The rows of `task_sla` are judged in memory and none is kept; the later cycles (the customer answered again) are ignored. **No foreign key:** the SLA read and the ticket read are separate jobs, so a row may arrive before its ticket and waits. A reader uses `first_response_at` only when `cycle_started_at` is within a day of the ticket's `opened_at` (`SLA_FIRST_CYCLE_MAX_LAG`): a later start means the first cycle was never read, and the ticket is not measured. 17,631 rows measured 2.9 MB. Written only by the first-answer SLA read (`app/services/sync/sla_response.py`), GET only; the two ends of the cycle are wall-clock, as the dashboards always counted time to a first answer.

**Primary key:** `incident_sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `incident_sys_id` | VARCHAR(32) | no | CloudVision derived |
| `cycle_started_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `first_response_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `sla_updated_on` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

**Check constraints:**

- `ck_incident_sla_responses_cycle_ends_after_it_starts`: `first_response_at >= cycle_started_at`

### `incident_slas`

**Ownership:** CloudVision derived

One SLA a ticket carries (a `task_sla` row): the ticket, and which definition it is an instance of. A ticket's SLAs are replaced as a set each time it is read, so an SLA the instance removed is no longer carried. `sla_sys_id` is deliberately not a foreign key to `sla_definitions`: a ticket's SLA can be read before the definitions are. The False Urgent card asks whether a ticket carries an SLA whose definition has a given name (`EXISTS`, so a ticket with three matching SLAs is one ticket).

**Primary key:** `task_sla_sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `task_sla_sys_id` | VARCHAR(32) | no | CloudVision derived |
| `incident_sys_id` | VARCHAR(32) | no | CloudVision derived |
| `sla_sys_id` | VARCHAR(32) | no | CloudVision derived |
| `checked_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

**Indexes:**

- `ix_incident_slas_sla_incident` on `sla_sys_id`, `incident_sys_id`

**Foreign keys:**

- `incident_sys_id` -> `incident.sys_id` (on delete cascade)

### `knowledge_documents`

**Ownership:** Offline knowledge

One version of one general-reference document, carried in from a local pack. `canonical_key` identifies the document across versions; a partial unique index guarantees at most one version per key has `is_current`. Superseded and retired versions keep their rows, because an answer that cited one has to stay checkable. This is reference material about technologies - never a fact about this deployment.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | Offline knowledge |
| `canonical_key` | VARCHAR(256) | no | Offline knowledge |
| `version` | INTEGER | no | Offline knowledge |
| `title` | VARCHAR(512) | no | Offline knowledge |
| `topic` | VARCHAR(128) | yes | Offline knowledge |
| `technology` | VARCHAR(128) | yes | Offline knowledge |
| `body` | TEXT | no | Offline knowledge |
| `content_hash` | VARCHAR(64) | no | Offline knowledge |
| `source_type` | VARCHAR(32) | no | Offline knowledge |
| `source_title` | VARCHAR(512) | yes | Offline knowledge |
| `source_reference` | TEXT | yes | Offline knowledge |
| `author` | VARCHAR(256) | yes | Offline knowledge |
| `organization` | VARCHAR(256) | yes | Offline knowledge |
| `license` | VARCHAR(128) | yes | Offline knowledge |
| `license_note` | TEXT | yes | Offline knowledge |
| `prepared_at` | DATE | yes | Offline knowledge |
| `is_current` | BOOLEAN | no | Offline knowledge |
| `superseded_at` | TIMESTAMP WITH TIME ZONE | yes | Offline knowledge |
| `retired_at` | TIMESTAMP WITH TIME ZONE | yes | Offline knowledge |
| `import_id` | BIGINT | no | Offline knowledge |
| `metadata` | JSONB | no | Offline knowledge |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | Offline knowledge |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | Offline knowledge |

**Unique constraints:**

- `uq_knowledge_documents_version` on `canonical_key`, `version`

**Check constraints:**

- `ck_knowledge_documents_ck_knowledge_documents_source_type`: `source_type IN ('general_knowledge')`
- `ck_knowledge_documents_ck_knowledge_documents_version_positive`: `version >= 1`

**Indexes:**

- `ix_knowledge_documents_import` on `import_id`
- `ix_knowledge_documents_technology` on `technology`
- `uq_knowledge_documents_current` on `canonical_key` (unique)

**Foreign keys:**

- `import_id` -> `knowledge_imports.id`

### `knowledge_imports`

**Ownership:** CloudVision metadata

One run of `python -m app.jobs.knowledge_import`, successful or not. `manifest_hash` is what makes re-importing the same pack a no-op, and a failed row is what explains why documents an operator expected are absent.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision metadata |
| `pack_id` | VARCHAR(128) | no | CloudVision metadata |
| `pack_version` | VARCHAR(64) | no | CloudVision metadata |
| `manifest_hash` | VARCHAR(64) | no | CloudVision metadata |
| `status` | VARCHAR(16) | no | CloudVision metadata |
| `prepared_at` | DATE | yes | CloudVision metadata |
| `imported_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `documents_seen` | INTEGER | no | CloudVision metadata |
| `documents_added` | INTEGER | no | CloudVision metadata |
| `documents_superseded` | INTEGER | no | CloudVision metadata |
| `documents_unchanged` | INTEGER | no | CloudVision metadata |
| `documents_retired` | INTEGER | no | CloudVision metadata |
| `error_summary` | TEXT | yes | CloudVision metadata |
| `metadata` | JSONB | no | CloudVision metadata |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |

**Check constraints:**

- `ck_knowledge_imports_ck_knowledge_imports_status`: `status IN ('running', 'succeeded', 'failed')`

**Indexes:**

- `ix_knowledge_imports_pack` on `pack_id`, `pack_version`
- `ix_knowledge_imports_status` on `status`

### `message_record_links`

**Ownership:** CloudVision correlation

Link between one canonical WhatsApp message and one source record. One row per pair; multiple signals accumulate in `evidence`.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision correlation |
| `whatsapp_message_id` | BIGINT | no | CloudVision correlation |
| `source_record_id` | BIGINT | no | CloudVision correlation |
| `confidence` | NUMERIC(5, 4) | yes | CloudVision correlation |
| `correlation_status` | VARCHAR(16) | no | CloudVision correlation |
| `evidence` | JSONB | no | CloudVision correlation |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision correlation |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision correlation |

**Unique constraints:**

- `uq_message_record_pair` on `whatsapp_message_id`, `source_record_id`

**Check constraints:**

- `ck_message_record_links_confidence_between_zero_and_one`: `confidence IS NULL OR (confidence >= 0 AND confidence <= 1)`
- `ck_message_record_links_correlation_status_allowed`: `correlation_status IN ('candidate', 'confirmed', 'rejected')`

**Indexes:**

- `ix_message_record_links_confidence` on `confidence`
- `ix_message_record_links_source_record_id` on `source_record_id`

**Foreign keys:**

- `source_record_id` -> `source_records.id`
- `whatsapp_message_id` -> `whatsapp_messages.id`

### `org_relationships`

**Ownership:** CloudVision local

A person's relationship to an organisational unit, bounded in time.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `person_id` | BIGINT | no | CloudVision local |
| `org_unit_id` | BIGINT | no | CloudVision local |
| `relationship_type` | VARCHAR(32) | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `valid_from` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `valid_to` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |

**Check constraints:**

- `ck_org_relationships_relationship_type_allowed`: `relationship_type IN ('manager', 'executive_owner', 'member')`

**Indexes:**

- `ix_org_relationships_org_unit_id` on `org_unit_id`
- `ix_org_relationships_person_id` on `person_id`

**Foreign keys:**

- `org_unit_id` -> `org_units.id`
- `person_id` -> `people.id`

### `org_units`

**Ownership:** CloudVision local

A department or organisational unit, nested via `parent_unit_id`.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `unit_key` | VARCHAR(128) | no | CloudVision local |
| `display_name` | VARCHAR(256) | no | CloudVision local |
| `parent_unit_id` | BIGINT | yes | CloudVision local |
| `active` | BOOLEAN | no | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `valid_from` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `valid_to` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |

**Unique constraints:**

- `uq_org_units_unit_key` on `unit_key`

**Indexes:**

- `ix_org_units_parent_unit_id` on `parent_unit_id`

**Foreign keys:**

- `parent_unit_id` -> `org_units.id`

### `people`

**Ownership:** CloudVision local

One human. Reused across every role they hold.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `external_key` | VARCHAR(128) | yes | CloudVision local |
| `display_name` | VARCHAR(256) | no | CloudVision local |
| `email` | VARCHAR(320) | yes | CloudVision local |
| `phone` | VARCHAR(64) | yes | CloudVision local |
| `active` | BOOLEAN | no | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Unique constraints:**

- `uq_people_external_key` on `external_key`

**Indexes:**

- `ix_people_display_name` on `display_name`

### `problem`

**Ownership:** ServiceNow mirror

Mirror of the ServiceNow `problem` table: reported operational problems and outages.

**Primary key:** `sys_id`

| Column | Type | Null | Origin | CloudVision logical name |
|---|---|---|---|---|
| `opened_at` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | opened_at |
| `resolved_at` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | resolved_at |
| `closed_at` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | closed_at |
| `cause_notes` | TEXT | yes | ServiceNow source field | cause_notes |
| `business_service` | VARCHAR(32) | yes | ServiceNow source field | service |
| `sys_id` | VARCHAR(32) | no | ServiceNow source field | sys_id |
| `sys_created_on` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | sys_created_on |
| `sys_updated_on` | TIMESTAMP WITH TIME ZONE | no | ServiceNow source field | sys_updated_on |
| `number` | VARCHAR(64) | yes | ServiceNow source field | number |
| `short_description` | TEXT | yes | ServiceNow source field | short_description |
| `description` | TEXT | yes | ServiceNow source field | description |
| `assignment_group` | VARCHAR(32) | yes | ServiceNow source field | assignment_group |
| `state` | INTEGER | yes | ServiceNow source field | state |
| `active` | BOOLEAN | yes | ServiceNow source field | active |
| `assigned_to` | VARCHAR(32) | yes | ServiceNow source field | assigned_to |
| `u_internal_info` | TEXT | yes | ServiceNow source field | internal_info |
| `work_start` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | work_start |
| `work_end` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | work_end |
| `u_reason_incident` | VARCHAR(32) | yes | ServiceNow source field | reason |
| `attributes` | JSONB | no | CloudVision registry fields (see below) | - |

**Indexes:**

- `ix_problem_assignment_group` on `assignment_group`
- `ix_problem_number` on `number`
- `ix_problem_opened_at` on `opened_at`
- `ix_problem_state` on `state`
- `ix_problem_sys_updated_on` on `sys_updated_on`

**Status for the dashboard.** Read from `state`, as the incident's is: the `problem_state` ladder puts Open and Investigating (101, 102) in investigation and Resolved (106) in resolved.

**Registry fields (migration 0043).** In the company's profile **the problem's description is `u_internal_info`** ("Internal info"), not `description`: every consumer (the dialog, the search document, the assistant, the nature classifier, the lists) reads the bound column and a problem whose `u_internal_info` is empty has no description (the standard column is *not* shown in its place). `work_start` / `work_end` are when the fault itself began and ended - not `opened_at`, which is when the record was opened. `state` `101` (Open) and `102` (Investigating) are both "בתחקור" and `107` is Closed; the raw state is stored as it came. `attributes` holds the registry's other problem fields (the service reference, affected services, operational significance, impact list ...). All new columns are NULL until ServiceNow sends the row again.

### `record_classifications`

**Ownership:** CloudVision derived

What a model decided about one ServiceNow record, for one task - today, the nature of a problem (`problem_nature`, a closed vocabulary of 7 causes, version `TAXONOMY_VERSION`). One current row per record and task. A label is stored if and only if the attempt was `accepted`, and then only one of the task's own values: both rules are CHECK constraints, so the vocabulary is closed in the database as well as in code. The row never travels to ServiceNow. `input_fingerprint` hashes the text the model saw plus the classifier version, so a changed record or a changed contract is asked again and an unchanged one is not.

**Primary key:** `source_table`, `source_sys_id`, `task`

| Column | Type | Null | Origin |
|---|---|---|---|
| `source_table` | VARCHAR(32) | no | CloudVision derived |
| `source_sys_id` | VARCHAR(32) | no | CloudVision derived |
| `task` | VARCHAR(32) | no | CloudVision derived |
| `label` | VARCHAR(32) | yes | CloudVision derived |
| `status` | VARCHAR(32) | no | CloudVision derived |
| `confidence` | NUMERIC(4, 3) | yes | CloudVision derived |
| `reason` | TEXT | yes | CloudVision derived |
| `input_fingerprint` | VARCHAR(64) | no | CloudVision derived |
| `classifier_version` | VARCHAR(32) | no | CloudVision derived |
| `model_name` | TEXT | yes | CloudVision derived |
| `source_updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `classified_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

**Check constraints:**

- `ck_record_classifications_label_iff_accepted`: `(status = 'accepted') = (label IS NOT NULL)`
- `ck_record_classifications_label_in_vocabulary`: `label IS NULL OR (task = 'problem_nature' AND label IN ('availability', 'performance', 'network', 'storage', 'database', 'security', 'identity', 'configuration', 'containers', 'integration', 'monitoring', 'application', 'other'))`
- `ck_record_classifications_status_known`: `status IN ('accepted', 'insufficient_evidence', 'low_confidence', 'invalid_response', 'empty_input', 'model_unavailable')`

**Indexes:**

- `ix_record_classifications_task_label` on `task`, `label`

### `record_fact_steps`

**Ownership:** CloudVision derived

How the last run of each record-facts step ended: `ok`, `failed` (with `servicenow_unavailable` - the instance could not be reached - or `servicenow_forbidden` - the integration user may not read the table) or `disabled`, and when. One row per step, replaced each run. The False Urgent card reads the `sla_matches` row to say *why* it has no figure instead of guessing from an empty table.

**Primary key:** `step`

| Column | Type | Null | Origin |
|---|---|---|---|
| `step` | VARCHAR(32) | no | CloudVision derived |
| `status` | VARCHAR(16) | no | CloudVision derived |
| `reason` | VARCHAR(64) | yes | CloudVision derived |
| `finished_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

### `request_item_variables`

**Ownership:** CloudVision derived

What a request item's catalogue form said, read as variables: whether it is an urgent production issue (`is_an_urgent_production_issue`, a catalogue **checkbox**: ServiceNow stores it as `true` or `false`; checked is Urgent, unchecked is Normal, and no stored answer - a request of an item without the variable, or one made outside the form, which stores none - or an answer that is not a checkbox's is NULL: unclassified, never Normal), the project, the planned date and the resources asked for, each in one canonical unit named by its column (TB for storage, GB for memory and for the owner's CPU figure - `cpu_gb`; "vCPU" was the dashboard's own word for that number, not a processor count). `project_source` and `resources_source` say where a value was read: the form's `variables`, the explicit resources block of the `description`, or the `title`. `variables` keeps every variable the form carried, exactly as read, as the evidence for the columns beside it. Written only by the request-variables step of the record-facts job, from the local `request_variables` projection (which the variables plan fills with one GET of `sc_item_option_mtom`): this step asks ServiceNow nothing. A request older than the plan's baseline is never *decided* from the projection - it is only completed or updated. What the instance calls each variable is `config/request_form_variables.toml`.

**Primary key:** `request_item_sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `request_item_sys_id` | VARCHAR(32) | no | CloudVision derived |
| `urgent_production_issue` | BOOLEAN | yes | CloudVision derived |
| `project` | TEXT | yes | CloudVision derived |
| `project_source` | VARCHAR(16) | yes | CloudVision derived |
| `object_storage_tb` | NUMERIC(18, 3) | yes | CloudVision derived |
| `block_storage_tb` | NUMERIC(18, 3) | yes | CloudVision derived |
| `memory_gb` | NUMERIC(18, 3) | yes | CloudVision derived |
| `cpu_gb` | NUMERIC(18, 3) | yes | CloudVision derived |
| `resources_source` | VARCHAR(16) | yes | CloudVision derived |
| `planned_date` | DATE | yes | CloudVision derived |
| `variables` | JSONB | no | CloudVision derived |
| `projection_names` | TEXT[] | no | CloudVision derived |
| `source_updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `checked_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

Since 2026-11-07 the answers are read from the request's own `sc_req_item.attributes` (the variables asked for by name in its one read: `variables.requested_cpu`, `requested_ram`, `requested_block_storage`, `requested_object_storage`), not from `request_variables`; a request is decided again when it is new, moved, or its attributes carry a variable name the row was not decided with.

`projection_names` is the set of variable names (lower-cased, trimmed) the row has been decided with, answered or cleared: the names the request's attributes have carried (before 2026-11-07: the names of `request_variables`). It only grows. A request is decided again when its attributes carry a name that is not in it; a name the attributes do not carry says nothing, so what the row stored from an earlier source (the old projection, the title, the description) is kept until a carried answer replaces it - and an answer carried empty removes its variable. `'{}'` for a request decided before the column existed.

**Check constraints:**

- `ck_request_item_variables_project_source_known`: `project_source IN ('variables', 'description', 'title')`
- `ck_request_item_variables_resources_source_known`: `resources_source IN ('variables', 'description', 'title')`

**Indexes:**

- `ix_request_item_variables_checked_at` on `checked_at`

**Foreign keys:**

- `request_item_sys_id` -> `sc_req_item.sys_id` (on delete cascade)

### `request_variables`

**Ownership:** CloudVision derived

**Not written since 2026-11-07.** The registry switched the plan off (`[sources.request_variables] enabled = false`): the variables CloudVision uses are asked for by name in the `sc_req_item` read and kept under its `attributes`. The table keeps its old rows, unused; switching the plan on brings it back.

What each request's catalogue form said - **the only local home of it.** One row per variable ownership (a `sc_item_option_mtom` row), read through **one** dot-walked GET of that table: the answer (`sc_item_option.value`) and the question (`sc_item_option.item_option_new` and its name) arrive in the same rows, so there is no local copy of `sc_item_option` or `item_option_new`. The ownership row and the answer each have their own `sys_updated_on` - an answer is changed on the option row while the ownership row does not move, and a form is re-linked on the ownership row while the answer does not - so both clocks are kept apart and have separate positions. `source_oldest_updated_on` (a stored generated column: the older of the two, only when both are known) is a figure for a person to read and **never a position to resume from**. `request_sys_id` has no foreign key: an answer can arrive before its request does, and it is kept. A variable with content is stored; an empty one only when it is already known (so a cleared answer disappears from the dialog); `0`, `false` and `"0"` are answers; a variable whose name says it is a secret is stored with `masked` and no value. Written only by the variables plan (`app.services.sync.variables_plan`), GET only.

**Primary key:** `ownership_sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `ownership_sys_id` | VARCHAR(32) | no | ServiceNow source field (`sc_item_option_mtom.sys_id`) |
| `request_sys_id` | VARCHAR(32) | no | ServiceNow source field (`request_item`) |
| `option_sys_id` | VARCHAR(32) | yes | ServiceNow source field (`sc_item_option`) |
| `definition_sys_id` | VARCHAR(32) | yes | ServiceNow source field (`sc_item_option.item_option_new`) |
| `variable_name` | TEXT | no | ServiceNow source field (`item_option_new.name`) |
| `variable_label` | TEXT | yes | ServiceNow source field (the question's display text) |
| `variable_type` | VARCHAR(32) | yes | ServiceNow source field (a type code, raw) |
| `variable_order` | INTEGER | yes | ServiceNow source field |
| `value_kind` | VARCHAR(16) | no | CloudVision derived |
| `value_text` | TEXT | yes | ServiceNow source field (`sc_item_option.value`) |
| `is_empty` | BOOLEAN | no | CloudVision derived |
| `masked` | BOOLEAN | no | CloudVision derived |
| `ownership_created_on` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field |
| `ownership_updated_on` | TIMESTAMP WITH TIME ZONE | no | ServiceNow source field |
| `option_created_on` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field |
| `option_updated_on` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field |
| `source_oldest_updated_on` | TIMESTAMP WITH TIME ZONE | yes | CloudVision derived (generated, display only) |
| `run_id` | BIGINT | yes | CloudVision derived |
| `fetched_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

**Foreign keys:**

- `run_id` -> `sync_runs.id` (ON DELETE SET NULL)

**Indexes:**

- `ix_request_variables_name` on `variable_name`
- `ix_request_variables_option` on `option_sys_id` where `option_sys_id IS NOT NULL`
- `ix_request_variables_request` on `request_sys_id`

### `sc_req_item`

**Ownership:** ServiceNow mirror

Mirror of the ServiceNow `sc_req_item` table: customer requested items. **States 4 (Closed Incomplete) and 5 (On Hold) are stored and shown nowhere** - not in a list, a count, a dashboard, the assistant, an export or a dialog opened by link (`visible_requests`, driven by the registry's `exclude_states`). The request has no `stage` and no `assigned_to` any more (the owner removed them; the old `assigned_to` column stays, nothing is dropped). `attributes` (JSONB, migration 0043) holds the registry's fields: the catalogue item's name, the requester's name and phone (dot-walked from `u_requested_for`; a snapshot, a phone changed on the user alone does not move the request).

**Primary key:** `sys_id`

| Column | Type | Null | Origin | CloudVision logical name |
|---|---|---|---|---|
| `priority` | INTEGER | yes | ServiceNow source field | priority |
| `urgency` | INTEGER | yes | ServiceNow source field | urgency |
| `opened_at` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | opened_at |
| `requested_for` | VARCHAR(32) | yes | ServiceNow source field | requested_for |
| `opened_by` | VARCHAR(32) | yes | ServiceNow source field | opened_by |
| `company` | VARCHAR(32) | yes | ServiceNow source field | company |
| `cat_item` | VARCHAR(32) | yes | ServiceNow source field | catalog_item |
| `request` | VARCHAR(32) | yes | ServiceNow source field | parent_request |
| `sys_id` | VARCHAR(32) | no | ServiceNow source field | sys_id |
| `sys_created_on` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow source field | sys_created_on |
| `sys_updated_on` | TIMESTAMP WITH TIME ZONE | no | ServiceNow source field | sys_updated_on |
| `number` | VARCHAR(64) | yes | ServiceNow source field | number |
| `short_description` | TEXT | yes | Compatibility title from `cat_item.name`; request `short_description` is not fetched | cat_item.name |
| `description` | TEXT | yes | ServiceNow source field | description |
| `assignment_group` | VARCHAR(32) | yes | ServiceNow source field | assignment_group |
| `state` | INTEGER | yes | ServiceNow source field | state |
| `active` | BOOLEAN | yes | ServiceNow source field | active |
| `assigned_to` | VARCHAR(32) | yes | ServiceNow source field | assigned_to |
| `u_project` | VARCHAR(32) | yes | ServiceNow source field | project |
| `u_project_name` | TEXT | yes | ServiceNow source field (the same field's display text) | project |
| `closed_at` | TIMESTAMPTZ | yes | ServiceNow source field | closed_at |
| `business_service` | VARCHAR(32) | yes | ServiceNow source field (a reference: the `cmdb_ci_service` identity) | business_service |
| `u_cpu` | NUMERIC(18, 3) | yes | ServiceNow source field | cpu |
| `u_memory` | NUMERIC(18, 3) | yes | ServiceNow source field | memory |
| `u_object` | NUMERIC(18, 3) | yes | ServiceNow source field | object_storage |
| `u_block` | NUMERIC(18, 3) | yes | ServiceNow source field | block_storage |
| `urgent_production_issue_raw` | TEXT | yes | ServiceNow catalogue variable `variables.is_an_urgent_production_issue`, as returned | - |
| `attributes` | JSONB | no | CloudVision registry fields (see above) | - |

**Indexes:**

- `ix_sc_req_item_number` on `number`
- `ix_sc_req_item_opened_at` on `opened_at`
- `ix_sc_req_item_priority` on `priority`
- `ix_sc_req_item_state` on `state`
- `ix_sc_req_item_sys_updated_on` on `sys_updated_on`

**Status for the dashboard.** Read from `state`, as the incident's is: the `request_state` ladder puts Open (1), Awaiting Caller (6), Work in Progress (2) and Closed Complete (3) at the four stages; On Hold (5) and Closed Incomplete (4) are not shown.

**Resources, project and urgency.** `u_cpu` and `u_memory` (GB) and `u_object` and `u_block` (TB) are four independent columns: NULL is not asked for, zero is zero, and a value that does not parse fails the record's conversion instead of becoming zero. `u_project` is a reference, so its identity and its display text (`u_project_name`) come from the same response and the dashboards group by the identity. `urgent_production_issue_raw` is the text of the `is_an_urgent_production_issue` catalogue variable exactly as returned (a variable, not a `u_` column); the dashboards normalise it when they read it, so an explicit `false` stays false and a variable that did not come back is *unknown*, never false. See [`servicenow/FIELD_MAPPING.md`](servicenow/FIELD_MAPPING.md).

### `search_chunks`

**Ownership:** CloudVision local

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `document_id` | BIGINT | no | CloudVision local |
| `chunk_index` | INTEGER | no | CloudVision local |
| `content` | TEXT | no | CloudVision local |
| `embedding` | VECTOR | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Unique constraints:**

- `uq_search_chunks_position` on `document_id`, `chunk_index`

**Check constraints:**

- `ck_search_chunks_chunk_index_non_negative`: `chunk_index >= 0`

**Indexes:**

- `ix_search_chunks_document_id` on `document_id`

**Foreign keys:**

- `document_id` -> `search_documents.id`

### `search_documents`

**Ownership:** CloudVision local

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `generation_id` | BIGINT | no | CloudVision local |
| `source_kind` | VARCHAR(32) | no | CloudVision local |
| `source_table` | VARCHAR(128) | no | CloudVision local |
| `source_identity` | VARCHAR(128) | no | CloudVision local |
| `source_reference` | VARCHAR(128) | yes | CloudVision local |
| `source_version` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `document_hash` | VARCHAR(64) | no | CloudVision local |
| `document_version` | VARCHAR(64) | no | CloudVision local |
| `status` | VARCHAR(16) | no | CloudVision local |
| `failure_reason` | VARCHAR(64) | yes | CloudVision local |
| `attempts` | INTEGER | no | CloudVision local |
| `indexed_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Unique constraints:**

- `uq_search_documents_source` on `generation_id`, `source_kind`, `source_table`, `source_identity`

**Check constraints:**

- `ck_search_documents_source_kind_allowed`: `source_kind IN ('servicenow', 'whatsapp', 'company_knowledge', 'general_knowledge')`
- `ck_search_documents_status_allowed`: `status IN ('pending', 'current', 'failed', 'stale')`

**Indexes:**

- `ix_search_documents_generation_status` on `generation_id`, `status`
- `ix_search_documents_hash` on `document_hash`

**Foreign keys:**

- `generation_id` -> `search_index_generations.id`

### `search_index_generations`

**Ownership:** CloudVision local

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `compatibility_key` | VARCHAR(256) | no | CloudVision local |
| `status` | VARCHAR(16) | no | CloudVision local |
| `embedding_backend` | VARCHAR(64) | no | CloudVision local |
| `embedding_model` | VARCHAR(256) | no | CloudVision local |
| `embedding_model_version` | VARCHAR(128) | yes | CloudVision local |
| `dimension` | INTEGER | no | CloudVision local |
| `document_version` | VARCHAR(64) | no | CloudVision local |
| `source_boundary` | JSONB | no | CloudVision local |
| `activated_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `failure_reason` | VARCHAR(128) | yes | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Check constraints:**

- `ck_search_index_generations_dimension_positive`: `dimension > 0`
- `ck_search_index_generations_status_allowed`: `status IN ('building', 'complete', 'active', 'superseded', 'failed')`

**Indexes:**

- `ix_search_index_generations_compatibility` on `compatibility_key`
- `ix_search_index_generations_status` on `status`
- `uq_search_index_generations_active` on  (unique)

### `servicenow_bootstrap`

**Ownership:** CloudVision metadata

The state of the first load of one table of one instance (`docs/operations/BOOTSTRAP.md`): `NOT_STARTED`, `PLANNED`, `RUNNING`, `PAUSED`, `BLOCKED`, `BASELINE_LOADED`, `CATCHING_UP`, `VERIFIED`. It is separate from the delta's position (`sync_state`) on purpose: the delta reads what changed since a position, the first load reads what was there before it, and the hand-over between them is a recorded act. `scope_fingerprint` is what the load is *of* (table, date field, lower bound, columns, contract version); a load that has begun is not silently given another scope. `anchor_at` is the upper bound of the current pass (the moment it began, or the moment an export was taken); `continuation` is where to resume (`{"updated_at", "sys_id"}`, or `{"file", "row"}` for an import). Rows that could not be converted are kept in `failures` (capped), not dropped. `evidence` is what a verification checked. Nothing writes here until an operator plans a load.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision metadata |
| `source_instance` | VARCHAR(255) | no | CloudVision metadata |
| `source_table` | VARCHAR(128) | no | CloudVision metadata |
| `state` | VARCHAR(24) | no | CloudVision metadata |
| `strategy` | VARCHAR(24) | yes | CloudVision metadata |
| `scope_fingerprint` | VARCHAR(64) | no | CloudVision metadata |
| `contract_version` | INTEGER | no | CloudVision metadata |
| `field_projection` | JSONB | no | CloudVision metadata |
| `plan` | JSONB | no | CloudVision metadata |
| `lower_bound_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `anchor_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `continuation` | JSONB | yes | CloudVision metadata |
| `pass_number` | INTEGER | no | CloudVision metadata |
| `expected_rows` | BIGINT | yes | CloudVision metadata |
| `batches` | INTEGER | no | CloudVision metadata |
| `rows_received` | BIGINT | no | CloudVision metadata |
| `rows_written` | BIGINT | no | CloudVision metadata |
| `rows_failed` | BIGINT | no | CloudVision metadata |
| `bytes_received` | BIGINT | no | CloudVision metadata |
| `failures` | JSONB | no | CloudVision metadata |
| `blockage` | TEXT | yes | CloudVision metadata |
| `note` | TEXT | yes | CloudVision metadata |
| `evidence` | JSONB | no | CloudVision metadata |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `loaded_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `verified_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |

**Unique constraints:**

- `uq_servicenow_bootstrap_table` on `(source_instance, source_table)`

### `classification_decisions`

**Ownership:** CloudVision derived

The decision a classification made, kept apart from the model that made it (`docs/operations/CLASSIFICATION_MEMORY.md`): one row per (task, content), where the key is a SHA-256 over what the classifier reads (an activity's title and description; a problem's title, description and context), never the model, the prompt or the classifier's version. Before a model is asked this table is asked; a hit is used as it stands, so the same content gets the same label whichever model runs. A label is used only while it is in the closed vocabulary. `origin` is `human` over `imported` (carried from another database) over `model`; a model never overwrites an earlier decision.

**Primary key:** `task`, `content_key`

| Column | Type | Null | Origin |
|---|---|---|---|
| `task` | VARCHAR(32) | no | CloudVision derived |
| `content_key` | VARCHAR(64) | no | CloudVision derived |
| `label` | VARCHAR(64) | no | CloudVision derived |
| `confidence` | NUMERIC(4, 3) | yes | CloudVision derived |
| `reason` | TEXT | yes | CloudVision derived |
| `origin` | VARCHAR(16) | no | CloudVision derived |
| `model_name` | TEXT | yes | CloudVision derived |
| `classifier_version` | VARCHAR(64) | yes | CloudVision derived |
| `source_note` | TEXT | yes | CloudVision derived |
| `title` | TEXT | yes | CloudVision derived |
| `recorded_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

**Check constraints:**

- `ck_classification_decisions_origin_allowed`: `origin` is `model`, `imported` or `human`

### `servicenow_handoff`

**Ownership:** CloudVision metadata

Who may read a ServiceNow instance for this database, and from which slot on (`docs/operations/FIRST_CONNECTION.md`, `app/services/sync/handoff.py`). At most one row per instance, written once and never edited by `python -m app.jobs.servicenow_handoff --declare`. A database that runs with `SERVICENOW_HANDOFF_REQUIRED=true` sends nothing to the instance - at start-up, scheduled or by hand - until the row exists and `not_before` has passed. It hands over *admission* (may we ask now), not coverage: positions and baselines are never copied.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision metadata |
| `source_instance` | VARCHAR(255) | no | CloudVision metadata |
| `not_before` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `grid_anchor` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `interval_seconds` | INTEGER | no | CloudVision metadata |
| `previous_reader` | TEXT | no | CloudVision metadata |
| `previous_reader_stopped_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `declared_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `note` | TEXT | yes | CloudVision metadata |

**Unique constraints:**

- `uq_servicenow_handoff_instance` on `(source_instance)`

### `servicenow_feed_baselines`

**Ownership:** CloudVision derived

Where each hourly plan's coverage starts, and who said so. A plan that reads by time (the request variables, `sc_item_option_mtom`; the SLA tables when switched on) with no row here is **not read at all**: "everything from now" and "everything" are both guesses, and the wrong one loses data without a sign. Written only by the bootstrap command (`python -m app.jobs.servicenow_feed --bootstrap`), which makes no request to ServiceNow and refuses to move a baseline that exists. `mode` is `from_now` (history is deliberately not covered) or `since` (the operator named a start).

**Primary key:** `source_table`

| Column | Type | Null | Origin |
|---|---|---|---|
| `source_table` | VARCHAR(128) | no | CloudVision derived |
| `baseline_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `mode` | VARCHAR(16) | no | CloudVision derived |
| `established_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `note` | TEXT | yes | CloudVision derived |

### `servicenow_feed_rows`

**Ownership:** CloudVision derived

What the generic window plan read from a source table, one row per source row, replaced when the row is read again and never replaced by an older answer. **Since migration 0044 the only tables staged here are `task_sla` and `contract_sla`, and the owner has switched those pulls off** (the registry keeps `enabled = false`); the rows of the ticket journal, the user table and the request-variable tables are gone (the request variables live in `request_variables`, the first response in `incident_first_responses`), and no user table is read. `payload` holds only the fields the plan asked for, each as ServiceNow's raw text (a reference as its `sys_id`, an empty value as `null`). The SLA step reads this instead of asking ServiceNow. Nothing is removed because a later answer did not mention a row (deletions are not read); event tables are pruned by age. The feed's position is a row of `sync_state` with source `servicenow_feed`.

**Primary key:** `source_table`, `sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `source_table` | VARCHAR(128) | no | CloudVision derived |
| `sys_id` | VARCHAR(32) | no | ServiceNow |
| `sys_created_on` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow |
| `sys_updated_on` | TIMESTAMP WITH TIME ZONE | yes | ServiceNow |
| `payload` | JSONB | no | ServiceNow |
| `run_id` | BIGINT | yes | CloudVision derived |
| `read_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

**Foreign keys:**

- `run_id` -> `sync_runs.id` (ON DELETE SET NULL)

**Indexes:**

- `ix_servicenow_feed_rows_table_updated` on `source_table`, `sys_updated_on`
- `ix_feed_rows_task_sla_task` on `(payload ->> 'task')` where `source_table = 'task_sla'`

(Migration 0044 dropped the three partial indexes that served the retired journal and request-variable rows.)

### `servicenow_request_claims`

**Ownership:** CloudVision metadata

The hourly request budget, kept durable. A *slot* is one turn of the schedule on a fixed grid (`anchor + k * interval`, the anchor being a row of `sync_state` with source `servicenow_schedule`). A table's request in a slot is **claimed before it is sent**: one row here, inserted `ON CONFLICT DO NOTHING`, so exactly one caller wins and every other finds the row - a second worker that starts after the first finished, a start-up catch-up inside the same hour, a manual command run twice. A fresh run id changes nothing: the budget is the slot, not the run. `state` is `attempting`, `completed` or `failed`; a process that dies after claiming leaves `attempting`, and in strict mode that table is not asked again until the next slot, which takes the whole gap (whether the request had left cannot be known after a crash).

Since migration 0046 the budget is the **physical instance's table**, whoever asks: the key is `(source_instance, source_table, slot_start)` and the consumer's name (`source_name`) is attribution only. A claim is a reservation; the transport **dispatches** it - `dispatch_count` goes 0 -> 1 in one atomic `UPDATE` as the request is about to leave - and refuses a request for which no claim is waiting or whose claim was already dispatched (see `docs/operations/HOURLY_SYNC.md`, section 6.1). A claim with `dispatch_count = 0` is a request that never left. `source_instance = ''` is a claim written before the instance was part of the key; it binds its slot for whichever instance asks.

**Primary key:** `source_instance`, `source_table`, `slot_start`

| Column | Type | Null | Origin |
|---|---|---|---|
| `source_instance` | VARCHAR(255) | no | CloudVision metadata |
| `source_table` | VARCHAR(128) | no | CloudVision metadata |
| `slot_start` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `source_name` | VARCHAR(64) | no | CloudVision metadata |
| `claimed_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `run_id` | BIGINT | yes | CloudVision metadata |
| `state` | VARCHAR(16) | no | CloudVision metadata |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `note` | VARCHAR(200) | yes | CloudVision metadata |
| `dispatch_count` | INTEGER | no | CloudVision metadata |
| `dispatched_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |

**Foreign keys:**

- `run_id` -> `sync_runs.id` (ON DELETE SET NULL)

### `servicenow_dispatches`

**Ownership:** CloudVision metadata

The transport's own record of what it admitted - and of what it refused before it left. One row per physical GET: a table read (`resource = 'table'`) or one file's bytes (`resource = 'binary'`, `resource_key` the attachment's `sys_id`). Written by the dispatch gate in the same transaction that spends the slot's budget, so the evidence and the budget cannot disagree. `slot_start` is the slot the request **left** in (a request planned at the end of one slot and sent in the next is the next slot's); `budgeted` says it was admitted against a claim, `false` that it was an explicit unbudgeted action of an operator (a catch-up, discovery, the nightly comparison) or ran with the gate in record mode; `admitted = false` is a request that did not leave, with `refusal` (`unreserved`, `already_dispatched`, `claim_closed`, `unknown_endpoint`, `lease_lost`, `budget_store_unavailable`). `status_code` / `error` (a class name, never a message) / `finished_at` are filled when the request ends. The traffic report (`python -m app.jobs.servicenow_metrics`) counts these rows; it never counts claims as requests.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision metadata |
| `source_instance` | VARCHAR(255) | no | CloudVision metadata |
| `resource` | VARCHAR(16) | no | CloudVision metadata |
| `source_table` | VARCHAR(128) | no | CloudVision metadata |
| `resource_key` | VARCHAR(64) | yes | CloudVision metadata |
| `slot_start` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `dispatched_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `context` | VARCHAR(16) | no | CloudVision metadata |
| `purpose` | VARCHAR(48) | yes | CloudVision metadata |
| `run_id` | BIGINT | yes | CloudVision metadata |
| `budgeted` | BOOLEAN | no | CloudVision metadata |
| `admitted` | BOOLEAN | no | CloudVision metadata |
| `refusal` | VARCHAR(32) | yes | CloudVision metadata |
| `status_code` | INTEGER | yes | CloudVision metadata |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `error` | VARCHAR(64) | yes | CloudVision metadata |
| `pid` | INTEGER | yes | CloudVision metadata |

**Foreign keys:**

- `run_id` -> `sync_runs.id` (ON DELETE SET NULL)

**Indexes:**

- `ix_servicenow_dispatches_key` on `(source_instance, source_table, slot_start)`
- `ix_servicenow_dispatches_dispatched_at` on `dispatched_at`

### `servicenow_last_requests`

**Ownership:** CloudVision metadata

The last request of the regular pull that left for each table of an instance, with its **exact address**. The dispatch gate replaces the table's row in the same transaction that admits the request (one row per `(source_instance, source_table, phase)`, so the table never grows: the hourly pull's last request of a table and the general sync's last request of the same table are two rows, and neither takes the other's place - `phase` is `hourly` or `general`, migration `0058`), and fills the end of the request when it ends: `status_code` (or `error`, a class name, never a message), `finished_at`, and `result_rows` - how many rows the answer held, `0` being `{"result": []}`. `request_url` is the address as the client sent it (percent-encoded; never a credential - the `Authorization` header is not part of it). Only the regular pull is kept (`delta_scan`, `feed_sync`, `first_response`, `request_variables`, `sla_matches`, `parent_refresh`, `version_revalidation`, `files_window_list`) and the general sync (`general_sync`, phase `general`): a tool's read (schema discovery, a comparison, the nightly inventory), a request with no purpose, a file's bytes and a request the budget refused never replace it. It also keeps **the answer** (`output_json`, `output_bytes`, `output_omitted`; migration `0055`): the body the instance sent, byte for byte, when it fits `SERVICENOW_LAST_ANSWER_BYTES` (default 200000; `0` keeps none), else its first records as valid JSON with the number of records left out. `output_json` is deferred - the window's list reads only `output_bytes` to know there is something to show - and is NULL for a request that ended without an answer, so a row never carries the answer of the request before it. `output_dispatch_id` is the request the answer is the answer *of*: the answer is shown only while it equals `dispatch_id`, so a writer that replaces the row and does not know about answers (the scheduler of the version before this column, during a rolling restart) cannot leave its old answer beside the address of another request. Read by `GET /api/servicenow/queries` and `GET /api/servicenow/queries/{table}/output` (the "ServiceNow queries" window of the knowledge sources popup). A failure to write it is logged and never stops the request.

**Primary key:** `(source_instance, source_table, phase)`

| Column | Type | Null | Origin |
|---|---|---|---|
| `source_instance` | VARCHAR(255) | no | CloudVision metadata |
| `source_table` | VARCHAR(128) | no | CloudVision metadata |
| `phase` | VARCHAR(16) | no | CloudVision metadata |
| `request_url` | TEXT | no | CloudVision metadata |
| `requested_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `context` | VARCHAR(16) | no | CloudVision metadata |
| `purpose` | VARCHAR(48) | yes | CloudVision metadata |
| `run_id` | BIGINT | yes | CloudVision metadata |
| `dispatch_id` | BIGINT | yes | CloudVision metadata |
| `status_code` | INTEGER | yes | CloudVision metadata |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `error` | VARCHAR(64) | yes | CloudVision metadata |
| `result_rows` | INTEGER | yes | CloudVision metadata |
| `output_json` | TEXT | yes | CloudVision metadata |
| `output_bytes` | INTEGER | yes | CloudVision metadata |
| `output_omitted` | INTEGER | yes | CloudVision metadata |
| `output_dispatch_id` | BIGINT | yes | CloudVision metadata |

**Foreign keys:**

- `run_id` -> `sync_runs.id` (ON DELETE SET NULL)
- `dispatch_id` -> `servicenow_dispatches.id` (ON DELETE SET NULL)

**Indexes:**

- `ix_servicenow_last_requests_dispatch` on `dispatch_id`

### `grafana_last_requests`

**Ownership:** CloudVision metadata

The last request that left for Grafana for each purpose, and what Grafana answered (the owner, 2026-11-21; migration `0061`). It exists so that what Grafana returns can be *seen*: the company's Grafana answers differently from the one the DCI source contract was written against, and reading the answer is the first step to a mapping. One row per `(source_host, phase, purpose)`, replaced by the next request of the same purpose, so the table never grows. `phase` is `sync` (the DCI source's own reads, every `GRAFANA_SYNC_INTERVAL_MINUTES`) or `inspection` (the wider look - health, the dashboards the token can see, the datasources, the configured dashboard with all its panels - once a day by the scheduler, or by hand with `python -m app.jobs.grafana_inspect`). `purpose` is `health`, `search`, `datasources`, `dashboard` or `panel:<id>`. `request_path` is the path and query as sent - never a host, never a header - and `request_json` the JSON body of a query. `summary_json` is always kept and is small whatever Grafana sent (a dashboard's panels and variables, a query's frames with their fields, types and a few rows); `output_text` is the answer itself up to `GRAFANA_LAST_ANSWER_BYTES` (default 262144; `0` keeps none), cut and marked `output_truncated` when it is longer. A list of datasources keeps its summary only: it names other systems. The token is never stored. A failure to write the row is logged and never stops the request. Read by `GET /api/grafana/overview` and `GET /api/grafana/requests/{phase}/{purpose}/output` (the Grafana category of the sources window).

**Primary key:** `(source_host, phase, purpose)`

| Column | Type | Null | Origin |
|---|---|---|---|
| `source_host` | VARCHAR(255) | no | CloudVision metadata |
| `phase` | VARCHAR(16) | no | CloudVision metadata |
| `purpose` | VARCHAR(64) | no | CloudVision metadata |
| `method` | VARCHAR(8) | no | CloudVision metadata |
| `request_path` | TEXT | no | CloudVision metadata |
| `request_json` | TEXT | yes | CloudVision metadata |
| `requested_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `elapsed_ms` | INTEGER | no | CloudVision metadata |
| `attempts` | INTEGER | no | CloudVision metadata |
| `status_code` | INTEGER | yes | CloudVision metadata |
| `error_kind` | VARCHAR(48) | yes | CloudVision metadata |
| `error_message` | VARCHAR(400) | yes | CloudVision metadata |
| `response_bytes` | INTEGER | yes | CloudVision metadata |
| `content_type` | VARCHAR(96) | yes | CloudVision metadata |
| `summary_json` | TEXT | no | CloudVision metadata |
| `output_text` | TEXT | yes | CloudVision metadata |
| `output_bytes` | INTEGER | yes | CloudVision metadata |
| `output_truncated` | BOOLEAN | no | CloudVision metadata |

**Check constraints:**

- `ck_grafana_last_requests_phase_allowed`: `phase IN ('sync', 'inspection')`

### `servicenow_general_syncs`

**Ownership:** CloudVision metadata

One run of the **general sync** - the system's first sync (the owner, 2026-11-10; migration `0058`). The hourly sync reads what *changed* since a position and cannot begin on an empty database, so the first sync reads, of every table the system reads, every record **created** in the last `months` calendar months, once, in pages, and then gives the hourly sync its position. The row is the run's window and where it ended: `window_from` .. `anchor_at` (the anchor is the moment the run began, in whole seconds, the upper bound of every request of every table), `handover_at` (the position the hourly sync was handed: the anchor less the clock-skew allowance - the moment the run *read up to*, never the moment it ended, so what changed while it read is the hourly sync's), `started_at`, `finished_at` and how it ended (`running`, `succeeded`, `partial`, `failed`). A run that did not end is continued with the same window by running the command again; another run, with a new window, is begun only when the last one succeeded. While a run is `running` and has written within the last six hours, the hourly rounds wait (see `docs/operations/GENERAL_SYNC.md`). Read by the general-sync category of `GET /api/servicenow/queries` and by the doctor.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision metadata |
| `source_instance` | VARCHAR(255) | no | CloudVision metadata |
| `status` | VARCHAR(16) | no | CloudVision metadata |
| `months` | INTEGER | no | CloudVision metadata |
| `window_from` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `anchor_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `handover_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `started_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `note` | TEXT | yes | CloudVision metadata |

**Check constraints:**

- `ck_servicenow_general_syncs_months_positive`: `months >= 1`
- `ck_servicenow_general_syncs_status_allowed`: `status IN ('running', 'succeeded', 'partial', 'failed')`

**Indexes:**

- `ix_servicenow_general_syncs_instance` on `source_instance`, `id`

### `servicenow_general_sync_tables`

**Ownership:** CloudVision metadata

One table of a run of the general sync: where it stands, the position of its last committed page (`continuation`, so a run resumes after the last page that was written), and its counters. `family` says how the table's rows are written and its hourly position handed over: `mirror` (the four record tables, through the hourly round's own page writer), `feed` (the staged tables - `task_sla`, `contract_sla`, `kb_category` - into `servicenow_feed_rows`), `children` (the activity's related `u_*` tables), `files` (the files' metadata) and `journal` (the Urgent tickets' first answer, kept in memory). `status` walks `pending -> running -> loaded -> handed_over`, or ends `failed` or `skipped` (`detail.reason` says why a table was not read). `window_from` is NULL for a reference table, which is read whole. `scope` is the extra condition every request of the table carries beside the window (a journal's `name=incident`, the two SLA definitions of `task_sla`). `expected_rows` is the instance's own count of the table's window at the first page.

**Primary key:** `(run_id, source_table)`

| Column | Type | Null | Origin |
|---|---|---|---|
| `run_id` | BIGINT | no | CloudVision metadata |
| `source_table` | VARCHAR(128) | no | CloudVision metadata |
| `family` | VARCHAR(16) | no | CloudVision metadata |
| `status` | VARCHAR(16) | no | CloudVision metadata |
| `date_field` | VARCHAR(48) | no | CloudVision metadata |
| `window_from` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `scope` | TEXT | yes | CloudVision metadata |
| `continuation` | JSONB | yes | CloudVision metadata |
| `expected_rows` | BIGINT | yes | CloudVision metadata |
| `requests` | INTEGER | no | CloudVision metadata |
| `rows_received` | BIGINT | no | CloudVision metadata |
| `rows_written` | BIGINT | no | CloudVision metadata |
| `rows_failed` | BIGINT | no | CloudVision metadata |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `handed_over_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `error` | TEXT | yes | CloudVision metadata |
| `detail` | JSONB | no | CloudVision metadata |

**Check constraints:**

- `ck_servicenow_general_sync_tables_family_allowed`: `family IN ('mirror', 'feed', 'children', 'files', 'journal')`
- `ck_servicenow_general_sync_tables_status_allowed`: `status IN ('pending', 'running', 'loaded', 'handed_over', 'failed', 'skipped')`

**Foreign keys:**

- `run_id` -> `servicenow_general_syncs.id` (ON DELETE CASCADE)

### `servicenow_fences`

**Ownership:** CloudVision metadata

The fencing counter of each run lock. A cycle is serialised by a PostgreSQL advisory lock, which is released when its holder's connection ends and cannot tell a holder that lost it. Whoever takes a lock increments `token` here (`lock:<advisory key>`) and carries the value through its run; the dispatch gate and `watermark.set_cursor` check, in the transaction that does the work, that the value is still the current one (`SELECT ... FOR SHARE`). A worker that lost its lock finds a newer token and sends nothing more and commits nothing more. One row per lock name, written only by the holder of that lock.

**Primary key:** `name`

| Column | Type | Null | Origin |
|---|---|---|---|
| `name` | VARCHAR(80) | no | CloudVision metadata |
| `token` | BIGINT | no | CloudVision metadata |
| `holder` | VARCHAR(64) | yes | CloudVision metadata |
| `acquired_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |

### `servicenow_users`

**Ownership:** CloudVision derived

The people a record shows: a name and a phone per ServiceNow user, with a clock of their own. Not a mirror of `sys_user`: the narrow people plan (`docs/operations/HOURLY_SYNC.md`, section 4) reads `sys_id,name,mobile_phone,sys_updated_on` of the users the local records name, in the round's one request. `checked_through` is the moment up to which the row was confirmed against the source (a user asked about and not returned is still confirmed through that round); `source_updated_at` is the user's own `sys_updated_on`. `resolution = 'not_found'` keeps an identity the instance did not return so it is not asked for every hour. `phone_state` tells a phone the source returned empty (`empty`: cleared, nothing older is shown in its place) from one it did not return at all (`unknown`: access rules may have omitted it, the stored one stands) and from a phone it returned (`known`). The phone is a string; it is never an identity.

**Primary key:** `sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `sys_id` | VARCHAR(32) | no | CloudVision derived |
| `name` | TEXT | yes | CloudVision derived |
| `mobile_phone` | TEXT | yes | CloudVision derived |
| `resolution` | VARCHAR(16) | no | CloudVision derived |
| `phone_state` | VARCHAR(16) | no | CloudVision derived |
| `source_updated_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision derived |
| `checked_through` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `fetched_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |
| `run_id` | BIGINT | yes | CloudVision derived |

**Indexes:**

- `ix_servicenow_users_checked_through` on `checked_through`

### `sla_definitions`

**Ownership:** CloudVision derived

Every SLA definition (`contract_sla`): its identity and name, nothing else, refreshed a few times a day by the `sla_matches` step (a catalogue of SLAs changes rarely and a few dozen rows is one request). The False Urgent card finds "its" SLA by name (`FALSE_URGENT_SLA_NAME`): none with that name means the card cannot be computed, and two with that name mean a name cannot say which is meant - both are said on the card, never guessed.

**Primary key:** `sys_id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `sys_id` | VARCHAR(32) | no | CloudVision derived |
| `name` | TEXT | yes | CloudVision derived |
| `checked_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision derived |

### `source_imports`

**Ownership:** CloudVision metadata

One manually supplied import: a WhatsApp export or the historical load.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision metadata |
| `source_name` | VARCHAR(64) | no | CloudVision metadata |
| `source_identifier` | VARCHAR(512) | no | CloudVision metadata |
| `content_hash` | VARCHAR(64) | yes | CloudVision metadata |
| `status` | VARCHAR(16) | no | CloudVision metadata |
| `started_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `file_name` | VARCHAR(512) | yes | CloudVision metadata |
| `file_size` | BIGINT | yes | CloudVision metadata |
| `sync_run_id` | BIGINT | yes | CloudVision metadata |
| `metadata` | JSONB | no | CloudVision metadata |

**Unique constraints:**

- `uq_source_imports_identifier` on `source_name`, `source_identifier`

**Check constraints:**

- `ck_source_imports_status_allowed`: `status IN ('running', 'succeeded', 'failed')`

**Indexes:**

- `ix_source_imports_source_name_content_hash` on `source_name`, `content_hash`

**Foreign keys:**

- `sync_run_id` -> `sync_runs.id`

### `source_records`

**Ownership:** CloudVision metadata

Table-scoped cross-source identity index. Identity only - the mirrors own the facts.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision metadata |
| `source_name` | VARCHAR(64) | no | CloudVision metadata |
| `source_table` | VARCHAR(128) | no | CloudVision metadata |
| `source_record_id` | VARCHAR(64) | no | CloudVision metadata |
| `source_record_number` | VARCHAR(64) | yes | CloudVision metadata |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |

**Unique constraints:**

- `uq_source_records_identity` on `source_name`, `source_table`, `source_record_id`

**Indexes:**

- `ix_source_records_number` on `source_name`, `source_table`, `source_record_number`

### `sync_runs`

**Ownership:** CloudVision metadata

One execution of an import or synchronisation job, with its counters.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision metadata |
| `source_name` | VARCHAR(64) | no | CloudVision metadata |
| `source_table` | VARCHAR(128) | yes | CloudVision metadata |
| `run_type` | VARCHAR(32) | no | CloudVision metadata |
| `status` | VARCHAR(16) | no | CloudVision metadata |
| `parent_run_id` | BIGINT | yes | CloudVision metadata |
| `started_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `watermark_from` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `watermark_to` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `records_seen` | INTEGER | no | CloudVision metadata |
| `records_inserted` | INTEGER | no | CloudVision metadata |
| `records_updated` | INTEGER | no | CloudVision metadata |
| `records_unchanged` | INTEGER | no | CloudVision metadata |
| `error_summary` | TEXT | yes | CloudVision metadata |
| `metadata` | JSONB | no | CloudVision metadata |

**Check constraints:**

- `ck_sync_runs_records_seen_non_negative`: `records_seen >= 0`
- `ck_sync_runs_run_type_allowed`: `run_type IN ('initial_import', 'incremental_sync', 'manual_sync', 'whatsapp_import', 'grafana_sync', 'activity_children_sync', 'activity_children_reconcile', 'feed_sync', 'variables_sync', 'first_response_sync', 'user_contacts_sync', 'general_sync')`
- `ck_sync_runs_status_allowed`: `status IN ('running', 'succeeded', 'failed', 'partial')`

**Indexes:**

- `ix_sync_runs_parent_run_id` on `parent_run_id`
- `ix_sync_runs_source_name_source_table` on `source_name`, `source_table`
- `ix_sync_runs_started_at` on `started_at`
- `ix_sync_runs_status` on `status`

**Foreign keys:**

- `parent_run_id` -> `sync_runs.id`

### `sync_state`

**Ownership:** CloudVision metadata

Persisted per-source, per-table synchronisation watermark.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision metadata |
| `source_name` | VARCHAR(64) | no | CloudVision metadata |
| `source_table` | VARCHAR(128) | no | CloudVision metadata |
| `last_successful_watermark` | TIMESTAMP WITH TIME ZONE | yes | CloudVision metadata |
| `watermark_sys_id` | VARCHAR(32) | yes | CloudVision metadata |
| `last_successful_run_id` | BIGINT | yes | CloudVision metadata |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision metadata |

**Unique constraints:**

- `uq_sync_state_source` on `source_name`, `source_table`

**Foreign keys:**

- `last_successful_run_id` -> `sync_runs.id`

### `sys_user_group`

**Ownership:** ServiceNow mirror

**Primary key:** `sys_id`

| Column | Type | Null | Origin | CloudVision logical name |
|---|---|---|---|---|
| `sys_id` | VARCHAR(32) | no | ServiceNow source field | sys_id |
| `sys_updated_on` | TIMESTAMP WITH TIME ZONE | no | ServiceNow source field | sys_updated_on |
| `name` | VARCHAR(80) | yes | ServiceNow source field | name |
| `parent` | VARCHAR(32) | yes | ServiceNow source field | parent |

**Indexes:**

- `ix_sys_user_group_name` on `name`
- `ix_sys_user_group_sys_updated_on` on `sys_updated_on`

**Since 2026-11-07** the table is filled from the records (the record-facts step `team_names`: name from
`assignment_group_ref`, parent from a request's `group_parent`), not read from the instance; its
`sys_updated_on` is the newest record's that names the group. Rows the old mirror left are kept.

### `team_memberships`

**Ownership:** CloudVision local

A person's role in a team, bounded in time.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `team_id` | BIGINT | no | CloudVision local |
| `person_id` | BIGINT | no | CloudVision local |
| `role` | VARCHAR(32) | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `valid_from` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `valid_to` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |

**Check constraints:**

- `ck_team_memberships_role_allowed`: `role IN ('member', 'team_leader')`

**Indexes:**

- `ix_team_memberships_person_id` on `person_id`
- `ix_team_memberships_team_id` on `team_id`

**Foreign keys:**

- `person_id` -> `people.id`
- `team_id` -> `teams.id`

### `teams`

**Ownership:** CloudVision local

A cloud team, optionally owned by an organisational unit.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `team_key` | VARCHAR(128) | no | CloudVision local |
| `display_name` | VARCHAR(256) | no | CloudVision local |
| `org_unit_id` | BIGINT | yes | CloudVision local |
| `servicenow_group_sys_id` | VARCHAR(32) | yes | CloudVision local |
| `active` | BOOLEAN | no | CloudVision local |
| `metadata` | JSONB | no | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `valid_from` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `valid_to` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |

**Unique constraints:**

- `uq_teams_team_key` on `team_key`

**Indexes:**

- `ix_teams_org_unit_id` on `org_unit_id`

**Foreign keys:**

- `org_unit_id` -> `org_units.id`

### `whatsapp_message_occurrences`

**Ownership:** WhatsApp provenance

Evidence that a canonical message appeared in one specific import.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | WhatsApp provenance |
| `whatsapp_message_id` | BIGINT | no | WhatsApp provenance |
| `source_import_id` | BIGINT | no | WhatsApp provenance |
| `source_message_index` | INTEGER | no | WhatsApp provenance |
| `source_line_start` | INTEGER | yes | WhatsApp provenance |
| `source_line_end` | INTEGER | yes | WhatsApp provenance |
| `raw_timestamp_text` | TEXT | yes | WhatsApp provenance |
| `raw_sender_text` | TEXT | yes | WhatsApp provenance |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | WhatsApp provenance |

**Unique constraints:**

- `uq_whatsapp_occurrence_position` on `source_import_id`, `source_message_index`

**Indexes:**

- `ix_whatsapp_message_occurrences_message_id` on `whatsapp_message_id`

**Foreign keys:**

- `source_import_id` -> `source_imports.id`
- `whatsapp_message_id` -> `whatsapp_messages.id`

### `whatsapp_messages`

**Ownership:** WhatsApp source

One canonical logical WhatsApp message, identified by `source_key`.

`source_key` is `(epoch_seconds << 20) | ordinal_within_second`: when the
message was sent, and its position among the messages sharing that second. It is
the identity, the chronological order and the ingestion watermark in one
`BIGINT`. Migration `0027` introduced it and removed seven columns with it —
`fingerprint`, `fingerprint_version`, `kind`, `message_timestamp`,
`sender_normalized`, `normalized_text` and `edited`.

A NULL `sender_raw` is how a system line is recorded; that is the parser's own
definition of the dropped `kind` column.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | WhatsApp source |
| `source_key` | BIGINT | no | WhatsApp source |
| `sender_raw` | TEXT | yes | WhatsApp source |
| `message_text` | TEXT | no | WhatsApp source |
| `noc_origin` | BOOLEAN | no | WhatsApp source |
| `ingest_batch_id` | BIGINT | yes | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Unique constraints:**

- `uq_whatsapp_messages_source_key` on `source_key`

**Foreign keys:**

- `ingest_batch_id` -> `whatsapp_ingest_batches.id` (`ON DELETE SET NULL`)

**Indexes:**

- `ix_whatsapp_messages_source_key` on `source_key`

### `whatsapp_sync_state`

**Ownership:** CloudVision local

How far WhatsApp ingestion has got. Pipeline state in one row per stream, shaped
like ServiceNow's `sync_state` for the same reason: "how far have we ingested" is
one fact, and storing it per message would be a million copies of one answer.

`last_source_key` advances only when a batch's database work **commits**, in the
same transaction as the rows it describes, and only ever forward.
`search_acked_source_key` is separate and lags whenever indexing failed — the
state that must leave owed work rather than roll the database back.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `stream_name` | VARCHAR(64) | no | CloudVision local |
| `last_source_key` | BIGINT | yes | CloudVision local |
| `search_acked_source_key` | BIGINT | yes | CloudVision local |
| `last_batch_id` | BIGINT | yes | CloudVision local |
| `semantics` | VARCHAR(255) | yes | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Unique constraints:**

- `uq_whatsapp_sync_state_stream` on `stream_name`

**Foreign keys:**

- `last_batch_id` -> `whatsapp_ingest_batches.id` (`ON DELETE SET NULL`)

### `whatsapp_ingest_batches`

**Ownership:** CloudVision local

One ingestion of one export, as compact provenance. It records which boundary a
run moved, how much it stored and how much it recognised as already-held
history — the questions that used to be answerable only by writing an occurrence
row for every message in every export.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `status` | VARCHAR(32) | no | CloudVision local |
| `started_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `watermark_before` | BIGINT | yes | CloudVision local |
| `watermark_after` | BIGINT | yes | CloudVision local |
| `messages_inserted` | INTEGER | no | CloudVision local |
| `messages_skipped_historical` | BIGINT | no | CloudVision local |
| `source_file_name` | VARCHAR(255) | yes | WhatsApp source |
| `source_file_size` | BIGINT | yes | WhatsApp source |
| `source_sha256` | VARCHAR(64) | yes | WhatsApp source |
| `failure_reason` | TEXT | yes | CloudVision local |

**Indexes:**

- `ix_whatsapp_ingest_batches_status` on `status`

### `whatsapp_monitor_state`

**Ownership:** CloudVision local

The content hash is the only authority on whether the watched export changed.
Migration `0028` removed the `(signature_mtime_ns, signature_size)` pair that let
a cycle answer "unchanged" without reading the file: a replacement preserving the
modification time and length was indistinguishable from no change, so every cycle
hashes now.

**Primary key:** `id`

| Column | Type | Null | Origin |
|---|---|---|---|
| `id` | BIGINT | no | CloudVision local |
| `monitored_path` | TEXT | no | CloudVision local |
| `content_hash` | VARCHAR(64) | yes | CloudVision local |
| `semantics` | VARCHAR(200) | yes | CloudVision local |
| `source_import_id` | BIGINT | yes | CloudVision local |
| `stage` | VARCHAR(32) | no | CloudVision local |
| `verified_at` | TIMESTAMP WITH TIME ZONE | yes | CloudVision local |
| `last_outcome` | VARCHAR(64) | yes | CloudVision local |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | CloudVision local |

**Unique constraints:**

- `uq_whatsapp_monitor_path` on `monitored_path`

**Check constraints:**

- `ck_whatsapp_monitor_state_monitor_stage_allowed`: `stage IN ('imported', 'projected', 'indexed')`

**Foreign keys:**

- `source_import_id` -> `source_imports.id`
