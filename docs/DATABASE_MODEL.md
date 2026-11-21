# CloudVision Database Model

The schema that every later phase builds on. It is created by Alembic
migrations `0002`–`0004` and is deliberately empty of operational data: only
the seven project-defined change-type lookup rows ship with it.

---

## 1. Design principles

### 1.1 Five layers, one database

| Layer | Question it answers | Tables |
|---|---|---|
| **Source facts** | What did the source system say? | `problem`, `change_request`, `incident`, `sc_req_item`, `whatsapp_messages` |
| **Provenance** | Which run or import produced this? | `sync_runs`, `sync_state`, `source_imports`, `whatsapp_message_occurrences` |
| **Normalised identity** | Which real thing is this? | `source_records`, `people`, `org_units`, `teams`, `dci_sites`, `dci_links` |
| **Correlation** | Which records describe the same event? | `message_record_links`, `conversation_groups`, `conversation_group_messages` |
| **Derived facts** | What did CloudVision calculate? | `*_db` columns on `change_request`, `change_state_history`, `change_classifications` |
| **Carried-in reference** | How does this technology work, generally? | `knowledge_documents`, `knowledge_imports` |

They share one PostgreSQL database but never blur: a reader can tell from a
column name alone which layer a value belongs to.

The last layer is the newest and the one most easily misread. Everything above
it describes *this* deployment - what ServiceNow recorded, what an operator
wrote, what CloudVision computed. `knowledge_documents` describes a technology
and nothing else: it was written elsewhere, prepared into a pack, and carried in
deliberately. Section 4.4 covers why that distinction is enforced rather than
merely documented.

### 1.2 Source facts keep their source names

A ServiceNow mirror table is named after the **validated internal table
name**, and each source column after the **validated internal field name** —
both taken from `docs/servicenow/discovery.json`, never from a label,
translation, or the planning document.

The planning material used several names that turned out to be wrong. The
instance decided:

| Planning name | Reality |
|---|---|
| `request_change` / `change_request` | **`change_request`** |
| `item_req_sc` | **`sc_req_item`** |
| `on_updated_sys` | **`sys_updated_on`** |

No compatibility alias was created for the wrong spellings. A second column
carrying the same fact under a different name is exactly the confusion the
project set out to avoid.

### 1.3 Derived facts are visibly derived

CloudVision-calculated columns live on `change_request` because the project
requires them there, and every one carries the `db_` **prefix**:

```text
db_duration           db_actual_start_date       db_actual_end_date
db_actual_duration    db_actual_unused_percents  db_actual_percents_exceeded
db_delay_duration     db_change_type
```

No ServiceNow field begins with `db_`, so the prefix is an unambiguous marker.
A test asserts both halves of that claim.

This matters most where source and derived facts look alike:

| Source fact | CloudVision-derived |
|---|---|
| `start_date`, `end_date` — the planned window | `db_actual_start_date`, `db_actual_end_date` — when it ran |
| `u_duration` — planned duration (`glide_duration`) | `db_duration` — the decoded `INTERVAL` CloudVision reasons with |
| `u_type` — the instance's own activity type | `db_change_type` — CloudVision's AI classification |
| `u_state` — the lifecycle ladder | — |

> **This is the ChangeForge contract**, and it replaced a Phase 03-06 one that
> used a `_db` **suffix** (`date_start_actual_db`, `duration_actual_db`,
> `change_type_db`). Those columns do not exist. Change reads the instance's
> custom `u_state` and `u_type` rather than the built-in `state` and `type`,
> and `work_start`, `work_end` and `calendar_duration` are not mirrored at all.
> Migrations `0013`-`0016` are the record; the amendment is in
> [`PHASES.md`](PHASES.md).

`db_change_type` is written only by an accepted CloudVision AI classification
through the approved deployment-profile LLM backend. `u_type` is never
written, and the two are not mappings of each other: there is no
correspondence between the instance's values and the seven CloudVision
categories in either direction. See
[`operations/CHANGE_TYPE_CLASSIFICATION.md`](operations/CHANGE_TYPE_CLASSIFICATION.md).
`change_classifications` keeps every attempt, including failures; the row
flagged `is_current` is the one `db_change_type` reflects, and a partial
unique index makes a second current row impossible.

#### Duration semantics

```text
planned duration = db_duration            (decoded from u_duration)
actual duration  = db_actual_end_date - db_actual_start_date
```

Planned duration is **not** `end_date - start_date`. Phase 02 discovery
resolved `planned_duration -> u_duration`, a custom `glide_duration` column on
`change_request`; ChangeForge made it the authority, because moving a planned
window is not the same as changing how long the work was planned to take.

`db_actual_start_date` / `db_actual_end_date` come from the ChangeForge
lifecycle engine, which compares the persisted old source row against the
incoming one — entering `u_state = -1` (Implement) sets the start, entering
`u_state = 3` (Closed) sets the end. `change_state_history` is still recorded
for audit but is not the authority: it cannot express a planner moving
`start_date`, which under this contract overrides an observed Implement
timestamp.

A change CloudVision has not seen move keeps NULL derived values, even when it
is currently Closed: the historical import is a snapshot, so inferring a close
time from `sys_updated_on` would be a confident, wrong claim. See
[`operations/CHANGE_TIMING_METRICS.md`](operations/CHANGE_TIMING_METRICS.md).

#### Percentage precision

`db_actual_unused_percents` and `db_actual_percents_exceeded` are
`NUMERIC(12, 3)`. They began as `NUMERIC(7, 3)`, which caps at `9999.999` -
about 100x the plan - and the exceeded percentage is deliberately uncapped. A
15-minute window that actually ran two days is `19 100 %`, an ordinary
overrun that the narrower type rejected outright with `numeric field
overflow`. Because the projection runs inside the sync page transaction, that
error would have aborted the page and stalled the table's watermark
permanently. Migration `0007` widened both columns; the scale is unchanged,
so no stored value moved.

Discovery **did** find a dedicated planned-duration column: `u_duration`, a
custom `glide_duration` defined directly on `change_request`, verified against
both `sys_dictionary` and a live sample. An earlier reading of discovery
concluded none existed, which is why the retired contract computed a planned
duration by subtraction instead.

`calendar_duration` is a different field, inherited from the parent `task`
table, whose business semantics discovery never established. It is **not
mirrored**, and it was never renamed into `u_duration` — the two were never
one field.

### 1.4 Identity is table-scoped

A ServiceNow `sys_id` is unique **within a table**, not across the platform,
and a record `number` is not globally unique either. So:

- each mirror table has `sys_id` as its primary key;
- `source_records` is unique on `(source_name, source_table, source_record_id)`;
- nothing is unique on `number` alone.

The same `sys_id` may legitimately exist in `change_request` and `incident`,
and both are representable.

### 1.5 Duplicate protection lives in PostgreSQL

Every rule below is a database constraint, not a Python check. Python checks
are bypassed by a second importer, a manual fix, or two runs racing.

| Guarantee | Constraint |
|---|---|
| No duplicate source row | `PRIMARY KEY (sys_id)` per mirror |
| No duplicate cross-source identity | `UNIQUE(source_name, source_table, source_record_id)` |
| No duplicate canonical message | `UNIQUE(source_key)` |
| One ingestion boundary per stream | `UNIQUE(stream_name)` on `whatsapp_sync_state` |
| No duplicate provenance row | `UNIQUE(source_import_id, source_message_index)` |
| No duplicate correlation | `UNIQUE(whatsapp_message_id, source_record_id)` |
| No duplicate group membership | `UNIQUE(conversation_group_id, whatsapp_message_occurrence_id)` |
| One grouping per import, version and gap | `UNIQUE(source_import_id, algorithm_version, effective_gap_seconds, start_source_message_index) WHERE source_import_id IS NOT NULL` |
| One watermark per source table | `UNIQUE(source_name, source_table)` |
| No duplicate state observation | `UNIQUE(change_sys_id, source_sys_updated_on, previous_state, new_state) NULLS NOT DISTINCT` |
| No duplicate DCI reading | `UNIQUE(dci_link_id, observed_at)` |

`NULLS NOT DISTINCT` (PostgreSQL 15+) is deliberate: the first transition
CloudVision ever observes has no previous state, and under default NULL
semantics two such rows would both be accepted.

### 1.6 Raw values, not labels

Reference columns store the referenced `sys_id` in `VARCHAR(32)`, and `state`
stores the raw integer code. Display labels change; identities and codes do
not. Labels are resolved for presentation, never persisted as identity.

No foreign keys point at ServiceNow tables CloudVision does not mirror
(`sys_user`, `sys_user_group`, `cmdb_ci_service`, `core_company`,
`sc_request`). A speculative FK would break ingestion the first time a record
referenced an unmirrored row.

---

## 2. Entity relationships

```mermaid
erDiagram
    change_request ||--o{ change_state_history : "observed transitions"
    change_request ||--o{ change_classifications : "AI classifications"
    change_type_values ||--o{ change_request : "db_change_type"
    change_type_values ||--o{ change_classifications : "value"

    sync_runs ||--o{ sync_state : "last successful run"
    sync_runs ||--o{ source_imports : "produced by"
    sync_runs ||--o{ change_state_history : "observed during"

    source_imports ||--o{ whatsapp_message_occurrences : "contained"
    whatsapp_messages ||--o{ whatsapp_message_occurrences : "seen in imports"
    whatsapp_messages ||--o{ conversation_group_messages : "grouped into"
    whatsapp_message_occurrences ||--o{ conversation_group_messages : "positioned in"
    conversation_groups ||--o{ conversation_group_messages : "contains"
    source_imports ||--o{ conversation_groups : "grouping scope"

    cmdb_ci_service ||--o| cloud_service_knowledge : "described by"
    cmdb_ci_service ||--o{ cloud_service_dependencies : "requires"
    cmdb_ci_service ||--o{ customer_system_services : "used by"
    customers ||--o{ customer_systems : "owns"
    customer_systems ||--o{ customer_system_services : "uses"

    whatsapp_messages ||--o{ message_record_links : "correlates to"
    source_records ||--o{ message_record_links : "correlated from"

    people ||--o{ team_memberships : "member or leader of"
    teams ||--o{ team_memberships : "has members"
    org_units ||--o{ teams : "owns"
    org_units ||--o{ org_units : "parent of"
    people ||--o{ org_relationships : "manages / owns"
    org_units ||--o{ org_relationships : "managed by"

    search_index_generations ||--o{ search_documents : "one vector space"
    search_documents ||--o{ search_chunks : "retrievable units"

    dci_sites ||--o{ dci_links : "site A"
    dci_sites ||--o{ dci_links : "site B"
    dci_links ||--o{ dci_observations : "status over time"

    change_request {
        varchar sys_id PK "ServiceNow identity"
        timestamptz sys_updated_on "sync watermark, indexed"
        integer u_state "SOURCE lifecycle, custom field"
        integer u_type "SOURCE activity type, custom field"
        timestamptz start_date "planned start"
        timestamptz end_date "planned end"
        interval u_duration "SOURCE planned duration"
        text assignment_group "SOURCE, stored as display name"
        interval db_duration "DERIVED from u_duration"
        timestamptz db_actual_start_date "DERIVED old-vs-new"
        interval db_actual_duration "DERIVED"
        varchar db_change_type "DERIVED, FK lookup"
    }
    problem {
        varchar sys_id PK
        timestamptz sys_updated_on
        integer state
    }
    incident {
        varchar sys_id PK
        timestamptz sys_updated_on
        integer priority
        text comments "latest journal entry only"
    }
    sc_req_item {
        varchar sys_id PK
        timestamptz sys_updated_on
        varchar request "parent sc_request, not mirrored"
    }
    source_records {
        bigint id PK
        varchar source_name
        varchar source_table
        varchar source_record_id "table-scoped identity"
    }
    whatsapp_messages {
        bigint id PK
        bigint source_key UK "identity, instant and order in one"
        text sender_raw "NULL means a system line"
        text message_text
        bigint ingest_batch_id FK "which upload introduced it"
    }
    whatsapp_sync_state {
        bigint id PK
        varchar stream_name UK "one row per stream"
        bigint last_source_key "committed ingestion boundary"
        bigint search_acked_source_key "lags when indexing failed"
    }
    whatsapp_ingest_batches {
        bigint id PK
        varchar status "running/published/failed"
        bigint watermark_before "the boundary it moved"
        bigint watermark_after
    }
    whatsapp_message_occurrences {
        bigint id PK
        bigint source_import_id FK
        integer source_message_index "unique within import"
    }
    conversation_groups {
        bigint id PK
        bigint source_import_id FK "which snapshot"
        varchar algorithm_version "grouping version"
        integer effective_gap_seconds "part of identity"
        integer start_source_message_index "part of identity"
    }
    conversation_group_messages {
        bigint id PK
        bigint whatsapp_message_occurrence_id FK "membership is per appearance"
        integer position "order within the group"
    }
    message_record_links {
        bigint id PK
        numeric confidence "0..1"
        jsonb evidence "all signals for this ONE pair"
    }
    people {
        bigint id PK
        varchar display_name "indexed, NOT unique"
        varchar external_key UK "nullable"
    }
    dci_links {
        bigint id PK
        varchar link_key UK "several links per site pair"
        varchar link_type "data | OOB"
    }
```

---

## 3. Decisions worth knowing

### 3.0 The cloud knowledge graph, and where a service comes from

The operational tables record what *happened*. Six tables record what things
*are*: which services the company runs, who owns them, which customers depend on
them and what the company knows about running them. That is what lets "if
PostgreSQL is affected, who is hit" be answered at all — no amount of incident
history contains it.

**`cmdb_ci_service` in ServiceNow is the authoritative catalogue, and
CloudVision mirrors it.** The mirror is a fifth ServiceNow table beside
`problem`, `change_request`, `incident` and `sc_req_item`, fetched by the same
GET-only importer and advanced by the same incremental sync. Its contract came
from live discovery, like every other mirror: eight verified columns, and no
others.

Three of those eight are worth stating:

- **`assignment_group` is the ownership fact**, stored as the group's *display
  name*. Discovery found `support_group`, `managed_by_group`, `owned_by`,
  `managed_by` and `change_control` all present on the table and empty on every
  row; `assignment_group` carries the owning cloud team on twenty-five of
  twenty-six. It is a reference to `sys_user_group`, and the name is stored
  rather than the identity because `teams` holds no group mapping to resolve one
  against — a `sys_id` would render the owning team as thirty-two hex characters
  everywhere. Change stores its own the same way, for the same reason.
- **`operational_status`, not `state`.** A configuration item's lifecycle is
  `operational_status`; the inherited `state` column means something else and is
  not mirrored.
- **There is no `description`.** `cmdb_ci_service` carries `short_description`
  alone, so the mirror does too. It deliberately does not inherit the core mixin
  the four event tables share, which would have added a column the source can
  never fill.

**There is no CloudVision-owned service table.** An earlier version of this
model had one — `cloud_services`, with a `source` column that permitted locally
created placeholder services — and migration `0019` removed it. Two catalogues
of the same real things are free to drift, and nothing downstream could tell
which one the company actually runs. Every relation below now references
`cmdb_ci_service.sys_id` directly, which is what makes it impossible to attach
knowledge to a service that does not exist.

**Deletes never cross the source boundary, and the rules are asymmetric on
purpose.** Ownership cascades downward inside CloudVision: remove a customer and
its systems go, remove a system and its service links go, because those rows
have no meaning without their owner. Every foreign key *into* the mirror
restricts instead — a service that customer systems depend on, that another
service requires, or that carries a knowledge profile cannot be deleted until
those references are cleared. Synchronisation is upsert-only and removes no
mirror row, so the rule costs nothing in practice; what it buys is that no local
relation is ever the reason a source fact disappears, and no human-written
knowledge evaporates as a side effect.

Nothing in either migration is seeded. Services arrive from ServiceNow;
customers and their systems are entered by an operator.

### 3.0.1 Populating it

There is no management UI yet — Phase 15.5 builds one — but the shape an
operator will fill in is fixed:

| To record | Write to | Notes |
|---|---|---|
| a customer or project | `customers` | `customer_key` is the canonical identifier and is unique; the display name is prose and need not be |
| a system that customer runs | `customer_systems` | `customer_id` is required; names are unique *within* a customer, so two customers may each have a "Billing" |
| which cloud services that system uses | `customer_system_services` | one row per (system, service), the service chosen from the mirrored catalogue; `usage_note` says what breaks, not just that something does |
| that one service needs another | `cloud_service_dependencies` | directional, both endpoints from the catalogue. Declare both rows if the dependency really is mutual — it is never inferred |
| what the company knows about a service | `cloud_service_knowledge` | one profile per service, every field optional; a half-written profile is more useful than none |

**Services and their owners are not written here at all.** The catalogue and the
assignment group that owns each service come from ServiceNow, and CloudVision
has no path that creates either — no local service table, no "create service"
API, and none planned. A future Knowledge Management UI *chooses* a service from
the mirror; it does not author one. If a service is missing or its owner is
wrong, the fix is in ServiceNow, and the next synchronisation brings it across.

### 3.1 A message and its occurrences are different things

WhatsApp exports overlap. If the same conversation is exported twice, the
second import must not create a second message — otherwise every count of
operational events is inflated.

```text
Export A ─┐
          ├─► one row in whatsapp_messages          (UNIQUE source_key)
Export B ─┘   one occurrence for the import that introduced it
```

Provenance grows; facts do not.

**Identity is `source_key`**: `(epoch_seconds << 20) | ordinal_within_second`,
one ordered `BIGINT` holding when the message was sent and where it sat within
that second — and nothing about where it was *seen*. A file name, import id or
message index in the payload would give the same message a different identity in
every export, destroying exactly the deduplication this split exists to provide.

Because it is ordered, it is also the ingestion watermark. Since Phase 17.1 an
import writes occurrences only for the messages it **introduced**: a successor
export repeats the whole conversation, and everything at or below
`whatsapp_sync_state.last_source_key` is skipped before any work is done on it.
That is why Export B above adds no second occurrence for a message it merely
repeats. See
[`operations/WHATSAPP_EXPORT_INGESTION.md`](operations/WHATSAPP_EXPORT_INGESTION.md).

A consequence worth stating: **no single import holds the whole conversation**,
so conversation grouping reads the canonical message stream ordered by
`source_key` rather than one import's occurrences. Scoping it to an import would
make the published projection the last upload's tail.

It replaced a SHA-256 fingerprint over (timestamp, kind, sender, normalised
body) in migration `0027_whatsapp_source_key`, which removed six columns with
it — see
[`architecture/WHATSAPP_COLUMN_REVIEW.md`](architecture/WHATSAPP_COLUMN_REVIEW.md).

`source_imports.source_identifier` carries the semantic versions alongside the
file digest — `parser_version+message_version+noise_version:sha256` — while
`content_hash` keeps the raw digest. The generic
`UNIQUE(source_name, source_identifier)` would otherwise let a successful import
under one set of semantics permanently block reprocessing the same bytes under a
later one.

`message_version` was `fingerprint_version` until the fingerprint architecture
was retired; the value is unchanged, because it is written into every stored
identifier. What it names is which rules turn a parsed line into a stored
message — not a hashing scheme, which is what the old name pointed at and which
no longer exists.

A scheme change needs no *mixture* gate any more. It used to: identity was the
fingerprint, so two schemes in one table meant one message could exist twice, and
a structural key cannot be computed two ways. What a version bump does still
need is that the previous reading be cleared first — under new rules the same
lines take different keys, so importing on top of the old reading would store
both. That refusal is the interpretation guard, and `--reinterpret` is the way
through it.

### 3.2 One link per pair, many evidences

A WhatsApp message and a change may be connected by several independent
signals: a change number in the text, a close timestamp, a matching service,
semantic similarity. Those are **evidence for one link**, not four
relationships.

So `message_record_links` is unique on `(whatsapp_message_id,
source_record_id)`, and signals accumulate inside its `evidence` JSONB. This
is what lets analytics combine ServiceNow and WhatsApp without counting the
same real-world event twice.

Signals carry an `owner`. A rebuild replaces only the signals it wrote and
preserves everything else, so a review decision is not erased by a recompute;
a link left holding no evidence at all is deleted. See
[`operations/WHATSAPP_CORRELATION.md`](operations/WHATSAPP_CORRELATION.md).

### 3.2a A conversation is scoped, not floating

A conversation group is identified by **which algorithm version** decided its
boundaries, **which gap** that algorithm used, and the **`source_key` of its
first message**. Without the first two, a rerun cannot tell "the same grouping
again" from "a different grouping that happens to overlap", and changing the gap
would silently reuse rows computed under the old one. The third is what makes a
conversation the same conversation across uploads. A partial unique index
(`uq_conversation_groups_identity`) makes that a database guarantee and stays
partial, so a future grouping not derived from the canonical stream is not forced
into this shape.

**The import is provenance, not identity.** Until migration `0029` the identity
was `(source_import_id, algorithm_version, gap, start_index)`, where the index
was a position within one import. Under incremental ingestion an import is only
the messages it introduced, so both halves moved on every upload: a conversation
nobody had touched acquired a new identity each time a successor export arrived,
its search documents were retired and rebuilt for nothing, and the same
conversation accumulated one row per import. `start_source_key` is a global,
ordered, content-derived fact instead, so an untouched conversation keeps its
identity for ever and one that gains messages at its end keeps it too.
`source_import_id` still records which run last wrote the group, and nothing
selects by it.

Membership points at an **occurrence**, not at the canonical message. Phase 03
assumed a message appears at most once per group; real exports disproved it,
because minute precision meant two identical messages seconds apart shared one
fingerprint and one canonical row while being two distinct positions in the
conversation. Migration `0010` replaced the constraint.

Since Phase 17.1 that no longer arises, and the constraint is kept for the
weaker reason that membership is genuinely a property of an appearance. Two
identical lines now get two `source_key` values and so are two messages, and the
grouping stream is deduplicated on the canonical message — so one message
belongs to exactly one conversation. The context-conflict rule below is
therefore a guard with nothing left to reconcile: a repeated message whose
occurrences implied *different* records used to receive no context-only link,
because one row cannot assert two mutually exclusive subjects.

The scope columns also changed meaning slightly. A grouping run still records
which import it was attributed to, but it groups the **whole corpus**, and
`start_source_message_index` is the group's position in that run's own stream
rather than an offset into one export.

### 3.3 One person, many roles

There is no CEO table, no manager table, no team-leader table. There is
`people`, plus relationships:

- **team leader** → `team_memberships.role = 'team_leader'`
- **manager** → `org_relationships.relationship_type = 'manager'`
- **CEO** → `org_relationships.relationship_type = 'executive_owner'` on the
  root `org_unit`

`display_name` is **not** unique — two colleagues may share a name, and
enforcing uniqueness would make the org editor reject valid data.
Relationships carry `valid_from` / `valid_to`, so last quarter's reporting
line stays reconstructable instead of being overwritten.

### 3.4 Several DCI links between the same two sites

Two data centres routinely have multiple circuits — two data links and an OOB
link, say — each monitored separately. Uniqueness is therefore on `link_key`,
the identity the source provides, and explicitly **not** on
`(site_a_id, site_b_id)`, which would silently collapse real circuits into
one.

`status` includes `unknown` as a first-class value: when Grafana is
unreachable the UI must show that the state is unknown rather than invent an
up or down.

### 3.5 The watermark table ships empty

`sync_state` is created with no rows. Seeding a watermark with the deployment
timestamp would make the first incremental sync skip every record older than
the deployment — a silent, permanent data gap.

### 3.5a What a watermark means

`sync_state` remembers a **position in the source**, not a moment in
CloudVision's day. Two columns hold it:

```text
(last_successful_watermark, watermark_sys_id)
```

> the greatest source row already committed for this table

It is stored **unadjusted**, written in the same transaction as the page whose
last row it names, and it never moves backwards.

#### Why it takes two columns

`sys_updated_on` has one-second resolution and is not unique. A bulk update, a
workflow or an integration stamps many rows with the same second, and a
boundary that remembers only the second cannot say which of those rows were
already processed. It is then forced to choose between two wrong answers:
re-read the whole second every cycle, or step past it and lose whatever it did
not reach. With a page size of 500 and 700 rows sharing a second, stepping past
loses 200 records permanently, and nothing about the next run looks unhealthy.

`sys_id` is unique, immutable and orderable, so `(sys_updated_on, sys_id)` is a
total order over the table and names exactly one row. Reading resumes strictly
after that row.

#### A null `watermark_sys_id` is a second, not a row

The column is nullable, and the null carries meaning: *this second is a
boundary, no row inside it is claimed*. Three things produce it — the
historical import's `import_to`, a pre-Phase-15.7 watermark carried over by
migration `0023`, and a downgrade past that migration.

An inexact cursor is re-read **inclusively** (`>=`, and the overlap below is
applied to it), so every row in the second is offered again. Every write is an
idempotent upsert on `sys_id`, so replaying them changes nothing. The opposite
choice — assuming the second was drained — would skip rows on the first cycle
after every migration.

#### Overlap applies only to an inexact cursor

```text
query_from = last_successful_watermark - SERVICENOW_SYNC_OVERLAP_SECONDS
```

Overlap is applied when **reading**, never when storing. Keeping the two apart
is what prevents it being applied twice — once on write and again on read —
which would make each sync reach further back than the one before it.

It covers boundary precision: inclusive/exclusive comparison at the edge, and
clock or query-timing tolerance between CloudVision and the source. An exact
cursor has neither problem, because it names a row rather than an edge, so no
overlap is applied to it and the same records are not re-fetched every cycle.

The overlap has never been there to rescue records updated after the boundary.
A record updated at `15:31:20` when the boundary is `15:31:08` is simply newer
than the watermark and is picked up by the next run in the ordinary way.

### 3.6 Type mapping is explicit and total

`app/db/source_types.py` maps each ServiceNow internal type to a PostgreSQL
type and **raises** on anything unmapped, rather than defaulting to JSONB or
TEXT. A schema change on the instance then surfaces as a loud failure instead
of a quietly wrong column.

| ServiceNow | PostgreSQL | Note |
|---|---|---|
| `GUID` | `VARCHAR(32)` | `sys_id` |
| `reference` | `VARCHAR(32)` | referenced `sys_id`, never a label |
| `glide_date_time` | `TIMESTAMPTZ` | an instant; raw value is UTC |
| `glide_date` | `DATE` | a calendar date; no timezone |
| `glide_duration` | `INTERVAL` | an elapsed duration; decoded on import |
| `integer` | `INTEGER` | raw state codes |
| `boolean` | `BOOLEAN` | |
| `string`, `html`, `journal_input` | `TEXT` | no truncation risk |

### ServiceNow temporal wire formats

Three formats that look similar and mean entirely different things:

| ServiceNow type | Raw wire value | Semantic | PostgreSQL |
|---|---|---|---|
| `glide_date_time` | `2026-06-13 02:38:20` | a UTC instant | `TIMESTAMPTZ` |
| `glide_date` | `2026-06-13` | a calendar date | `DATE` |
| `glide_duration` | `1970-01-08 06:55:44` | **elapsed duration** from a zero epoch | `INTERVAL` |

The `glide_duration` encoding is the trap. `1970-01-08 06:55:44` is **not a
date in 1970** — it is an offset from `1970-01-01 00:00:00`, meaning
7 days 6 hours 55 minutes 44 seconds (629,744 seconds). Likewise
`1970-01-05 03:02:01` is 4 days 3 hours 2 minutes 1 second (356,521 seconds).

It is decoded at the ingestion boundary and stored as an `INTERVAL`, because
CloudVision is an analytics system: `SUM`, `AVG`, comparison and timestamp
arithmetic all have to be correct. Text storage would give lexical ordering
(`'10:00:00' < '2:00:00'`), and a `TIMESTAMP` would make every duration
aggregate meaningless.

Precision is kept to the second. Durations are never stored as float hours or
days — numeric hours are a presentation value, computed at query time:

```sql
-- Average planned duration per month, as an interval
SELECT date_trunc('month', start_date) AS month,
       AVG(db_duration)                AS avg_planned
FROM change_request
WHERE start_date >= :from_ts AND start_date < :to_ts
  AND db_duration IS NOT NULL
GROUP BY 1 ORDER BY 1;

-- Chart-friendly decimal hours
SELECT date_trunc('month', start_date) AS month,
       EXTRACT(EPOCH FROM AVG(db_actual_duration)) / 3600.0 AS avg_actual_hours
FROM change_request
WHERE db_actual_duration IS NOT NULL
GROUP BY 1 ORDER BY 1;
```

An unset duration stays `NULL`, never zero: an unknown duration is not a
duration of zero, and coercing it would drag every average down.

### 3.7 Journal fields are shallow

`incident.comments` and `incident.work_notes` are `journal_input` columns. The
Table API returns only the most recent entry through them; the full
conversation lives in `sys_journal_field`. Phase 03 mirrors what the column
gives and defers the history decision.

---

## 4. Migrations

| Revision | Contents |
|---|---|
| `0001_enable_pgvector` | pgvector extension (Phase 01) |
| `0002_sync_and_provenance` | `sync_runs`, `sync_state`, `source_imports`, `source_records` |
| `0003_servicenow_mirror` | mirror tables, change `*_db` columns, state history, classifications, change-type seed |
| `0004_whatsapp_org_dci` | WhatsApp, conversation groups, correlation, organisation, DCI |
| `0005_sync_run_parent_link` | `sync_runs.parent_run_id`, so a multi-table import shows per-table status |
| `0006_calendar_duration_interval` | `change_request.calendar_duration` becomes `INTERVAL`, decoding existing values losslessly |
| `0007_widen_percent_columns` | change percentage columns become `NUMERIC(12, 3)`; the narrower type rejected ordinary overruns |
| `0008_classification_provenance` | `change_classifications` gains `input_fingerprint`, `prompt_version`, `status`, `failure_reason` |
| `0009_whatsapp_message_kind` | `whatsapp_messages` gains `kind` (authored/system) and `fingerprint_version` |
| `0010_conversation_occurrences` | conversation membership becomes occurrence-based; groups gain their import, gap and index span |
| `0011_search_index` | `search_index_generations`, `search_documents`, `search_chunks` - the incremental search index (Phase 10) |
| `0012_ai_conversations` | `ai_conversations`, `ai_messages`, `ai_message_sources` - the assistant's conversation trail and the evidence each answer cited (Phase 11) |
| `0013_changeforge_change_contract` | the ChangeForge Change contract: `db_*` derived columns replace the `*_db` ones |
| `0014_changeforge_source_exact` | the Change source column set reduced to what the contract actually reads |
| `0015_change_u_state_u_type` | Change lifecycle and activity type move to the instance's custom `u_state` / `u_type` |
| `0016_change_display_names` | `assignment_group` and `business_service` stored as display names, as `TEXT` |
| … | |
| `0025_whatsapp_monitor_state` | `whatsapp_monitor_state` — what the scheduler knows about the watched export |
| `0026_whatsapp_message_columns` | `whatsapp_messages` loses `metadata`, `updated_at` and `reply_to_message_id`; the JSONB payload becomes typed booleans |
| `0027_whatsapp_source_key` | **compact identity**: `source_key` replaces `fingerprint` and six columns with it; adds `whatsapp_sync_state` (the ingestion watermark) and `whatsapp_ingest_batches` |
| `0028_monitor_signature` | `whatsapp_monitor_state` loses `signature_mtime_ns` / `signature_size` — a timestamp-preserving replacement of equal length was invisible to them. (The hash-every-cycle rule that briefly replaced them is also gone: since Phase 17.1 the upload is the arrival, and an idle cycle reads no file at all.) |
| `0029_publication_authority` | **publication is not ingestion**: `whatsapp_sync_state` gains `published_source_key` / `published_at`, and conversation identity becomes `(algorithm_version, gap, start_source_key)` — the import-scoped `uq_conversation_groups_scope` is dropped |
| `0030_repair_published_projection` | repairs the membership `0029`'s collapse of overlapping-but-not-nested copies dropped, and clears a search acknowledgement that claimed coverage under identities the projection had stopped using |
| `0031_activity_approval_events` | `activity_approval_events` — what the coordination meeting approved. Append-only (an approval or a withdrawal per row; the latest row for a Change is its state), keyed by the Change's `sys_id` with **no foreign key** so a mirror re-import neither blocks nor erases it, and each approval stores the planned window the activity had when it was given (a record of what the meeting saw; nothing compares it later - an approval does not depend on the schedule). Its downgrade drops the table, which is the one non-lossless step: the approvals exist nowhere else |
| `0038_dashboard_record_facts` | what the Tickets, Requests and Problems dashboards read that the mirrors did not hold: `u_new_status` on `incident`, `problem` and `sc_req_item`, `incident.closed_at`, and the derived-fact tables `record_classifications`, `incident_first_responses` and `request_item_variables`. Nothing existing is changed or removed; the new mirror columns are NULL until ServiceNow next reports a row (or `--refresh-existing` backfills them), and the downgrade drops only what this revision added |
| `0041_updated_ticket_fields` | the owner's updated fields, all nullable and nothing existing changed: `incident.u_project` / `u_project_name` (a reference's identity and its display text, from one response) and `u_first_response_at`; `problem.closed_at`; `sc_req_item.u_project` / `u_project_name`, the four resources `u_cpu`, `u_memory`, `u_object`, `u_block` (`NUMERIC(18,3)`, each its own column) and `urgent_production_issue_raw` (the text of the request's `is_an_urgent_production_issue` variable as returned). Existing rows hold NULL until ServiceNow next reports them. The mapping and the inventory of reads are in [`servicenow/FIELD_MAPPING.md`](servicenow/FIELD_MAPPING.md) |
| `0042_servicenow_feeds` | the hourly feeds: `servicenow_feed_rows` (what each feed read from a source table - table + `sys_id`, the fields the local jobs need as JSON) and `servicenow_feed_baselines` (where each feed's coverage starts, written only by the bootstrap command); and `sync_runs.run_type` accepts `feed_sync`. Positions are rows of the existing `sync_state` (source `servicenow_feed`). No existing row or position is touched; the downgrade drops the two tables and narrows the check |
| `0043_registry_variables_claims` | the schema registry (`config/servicenow_schema.toml`) and the plans it drives, all additive: `attributes` (JSONB, `{}`) on `incident`, `problem` and `sc_req_item` (the registry's open-ended fields, so a field added to the file needs no migration); the typed columns for what is filtered, grouped or searched on - `incident.category`, `incident.u_environment`, `problem.u_internal_info` (the company's text of a problem), `problem.work_start`, `problem.work_end`, `problem.u_reason_incident` (all nullable, nothing backfilled); `request_variables` (one row per variable ownership: the only local home of what a request's form said, with the ownership clock and the answer's clock kept apart and `source_oldest_updated_on` as a generated display column); `servicenow_request_claims` (the durable hourly request budget: a table's request in a slot is claimed before it is sent); five columns on `incident_first_responses` (the journal entry, the evidence level, the rule version, the coverage, the cohort); `sync_runs.run_type` accepts `variables_sync` and `first_response_sync`. The downgrade drops what was added (claims and variables are re-derived by the next rounds) and keeps every mirror row and position |
| `0047_servicenow_fences` | `servicenow_fences` (one fencing counter per run lock: whoever takes an advisory lock increments it and carries the value through the run; the dispatch gate and the position write check it in their own transaction, so a worker that lost its lock sends and commits nothing more). The downgrade drops the table |
| `0048_servicenow_users` | `servicenow_users` (a name and a phone per referenced ServiceNow user, with the user's own clock - `checked_through`; not a mirror of `sys_user`) and the `sync_runs.run_type` `user_contacts_sync`. The downgrade drops the table and its runs |
| `0051_classification_decisions` | `classification_decisions` (the label a classification chose for a given content, kept apart from the model: the same text gets the same label whichever model runs). The downgrade drops it |
| `0052_drop_u_new_status` | the custom `u_new_status` column of `incident`, `problem` and `sc_req_item` goes: the dashboards read the stage of a record from the native `state` (the owner's decision, 2026-10-20). The downgrade restores the empty column |
| `0053_request_service` | `sc_req_item` gains `business_service` (a reference to `cmdb_ci_service`, the service the request is for) and `closed_at` (the end of its timeline); both nullable, read when the request is next read (`--refresh-existing` for the ones already mirrored). The downgrade drops them |
| `0055_servicenow_last_answers` | `servicenow_last_requests` gains `output_json` (the answer to the table's last request: the body itself when it fits `SERVICENOW_LAST_ANSWER_BYTES`, else its first records as valid JSON), `output_bytes`, `output_omitted` and `output_dispatch_id` (the request the answer is the answer of: it is shown only while it equals `dispatch_id`); all nullable, replaced with the row by the next request. The downgrade drops the four columns. Same caution as `0054` for a checkout that lacks the revision |
| `0054_servicenow_last_requests` | `servicenow_last_requests` (the last request of the regular pull for each table of an instance: its exact address, when it left, how it ended and how many rows the answer held; one row per table, replaced by the next request). Additive; the downgrade drops it. A database at this revision cannot be started by a checkout that does not have it (`Can't locate revision`): the shared development database `cloudvision` receives it only when the 5173 environment is next started from this checkout |
| `0050_servicenow_handoff` | `servicenow_handoff` (who may read an instance for this database and from which grid boundary; written once by `servicenow_handoff --declare`). The downgrade drops it |
| `0058_general_sync` | the general sync, the system's first sync (2026-11-10): `servicenow_general_syncs` (one row per run: its window, the position the hourly sync was handed, how it ended) and `servicenow_general_sync_tables` (one row per table of a run: its state, the position of its last committed page, its counters); `servicenow_last_requests` gains `phase` (`hourly` for every row that exists, `general` for the new kind) as part of its primary key, so a table's last hourly request and its last general request are two rows; and `sync_runs.run_type` accepts `general_sync`. Additive: no existing row changes meaning. The downgrade removes the general rows, the column and the two tables |
| `0059_sla_responses` | `incident_sla_responses`: one row per ticket and nothing else - when the first SLA cycle of its Priority definition began, when it ended (the ticket's first answer) and the newest `sys_updated_on` of the rows it is made of (2026-11-19). The `task_sla` rows are judged in memory and none is kept; no foreign key, because the SLA read and the ticket read are separate jobs. Additive; the downgrade drops the table |
| `0060_problem_natures` | the nature of a problem is its cause (2026-11-20): the CHECK on `record_classifications.label` is swapped for the seven causes, and the rows and remembered decisions of the old twelve areas are deleted (an area is not a cause: they are asked again). The downgrade restores the old constraint and removes the new vocabulary's rows |
| `0061_grafana_last_requests` | `grafana_last_requests` (2026-11-21): the last request that left for Grafana for each purpose, how it ended and what Grafana answered - a summary always, the answer itself up to `GRAFANA_LAST_ANSWER_BYTES`; one row per `(host, phase, purpose)`, replaced by the next request. Shown by the Grafana category of the sources window. Additive; the downgrade drops it |
| `0049_servicenow_bootstrap` | `servicenow_bootstrap` (the state of the first load of each table: strategy, scope fingerprint, anchor, continuation, counters, evidence; separate from the delta's position). The downgrade drops it |
| `0046_dispatch_gate` | the request budget belongs to the physical instance, and every physical GET leaves a record: `servicenow_request_claims` gains `source_instance` (part of the new primary key `(source_instance, source_table, slot_start)`; the consumer's `source_name` stays as attribution; rows written before it have `''` and bind their own slot for whichever instance asks), `dispatch_count` and `dispatched_at` (the second phase of a claim: the transport sets them atomically as the request leaves); `servicenow_dispatches` (the append-only record of every GET the transport admitted or refused before it left, with the slot it left in, whether it was budgeted, and how it ended). The downgrade drops the evidence and returns the claim key to the consumer, keeping the earliest of two consumers' claims for one table and slot |
| `0045_variables_projection_names` | `request_item_variables.projection_names` (`text[]`, default `'{}'`): the variable names the last decision took from the `request_variables` projection, so a name that stops being in it (a variable renamed on the instance, an ownership re-linked to another request) is removed from the request's facts at the next decision while a fact that never came from the projection is kept. The downgrade drops the column |
| `0044_retire_staged_copies` | removes the local copies the earlier feed design staged and nothing reads any more: the `servicenow_feed_rows` of `sys_journal_field`, `sys_user`, `sc_item_option`, `item_option_new` and `sc_item_option_mtom`, the baselines and positions of the first four (the variables plan keeps `sc_item_option_mtom`'s), and the three partial indexes that served them. `task_sla` and `contract_sla` staging stays (the owner may switch those pulls on). No business table is dropped. The downgrade recreates the indexes; the staged rows are not restored - they are copies of source rows |
| `0040_record_fact_steps` | `record_fact_steps`: how each record-facts step last ended (`ok`, `failed` with `servicenow_unavailable` or `servicenow_forbidden`, `disabled`), so a card can say *why* it has no figure. The downgrade drops it |
| `0039_sla_group_parent_cpu_gb` | `sys_user_group.parent` (the group a team sits under: the Requests dashboard's customers-and-supporters filter), `request_item_variables.cpu_vcpu` renamed `cpu_gb` (a rename, not a conversion - the owner's CPU figure is in GB), and the False Urgent card's SLA facts: `sla_definitions`, `incident_slas`, `incident_sla_checks`. The downgrade reverses all of it |

Ordered so foreign keys always resolve: provenance first, then mirrors that
reference `sync_runs`, then everything referencing both.

Downgrade drops only CloudVision-created tables. The `vector` extension is
left installed — it is a database-wide object other schemas may depend on.

Verified: `upgrade head` from an empty database, and a full downgrade and
re-upgrade across the data-carrying migrations with rows present.

> **`alembic check` does not currently pass, and saying so is the point.** This
> section used to claim an empty autogenerate diff. It is not empty: the
> comparison reports a missing `ix_change_request_u_type`, two check constraints
> whose generated names differ from the ones in the migrations
> (`cloud_service_dependencies`, `company_search_revisions`), a dropped
> `ck_change_request_db_change_type_allowed`, and a server default on
> `company_search_revisions.revision`.
>
> None of it is WhatsApp, search or projection state; it is ChangeForge and
> company-knowledge drift that predates Phase 17.1, and it is recorded here
> rather than repaired here because repairing it means a migration against
> tables this phase has no business touching. **The claim was the problem** - a
> document asserting a gate that fails is worse than one naming the gap.

### 4.1 AI deployment-profile amendment has no relational migration

The Phase 01 AI Gateway Amendment is configuration/transport architecture, not
a new source or persisted business fact. It therefore adds no database
migration by itself.

The existing classification provenance already records the model-facing facts
needed by Phase 07 (`model_name`, `model_version`, classifier/prompt version,
input fingerprint, status and failure reason). Gateway URLs, API tokens,
deployment-profile allowlists and TLS settings are runtime configuration and
must **not** be persisted in classification rows.

The LLM gateway and embedding backend are deliberately separate. Phase 10 may
add search/index tables needed for embedding provenance, including model,
semantic version/revision, vector dimension, document/input hash and index
version. Those schema changes belong to Phase 10, not this amendment.

`DATA_DICTIONARY.md` remains generated from the SQLAlchemy models. When an
architecture/configuration amendment changes no models, the generated data
dictionary should remain unchanged.

### 4.2 Phase 10 search/index persistence, as implemented

`0011_search_index` adds three tables. The split between them is the design.

```text
search_index_generations   one compatible vector space, with a lifecycle
search_documents           one source record's searchable form, in one generation
search_chunks              one retrievable unit, with its vector
```

`source_boundary` holds two different kinds of fact and the distinction is
load-bearing. The WhatsApp half - the selected import id - is a genuine frozen
boundary, because an import id is immutable. The ServiceNow half is
**provenance only**: the highest `sys_updated_on` each mirror held when the
build began, recorded so an operator can see what the generation reflects.

It is deliberately not an eligibility filter. Filtering by `sys_updated_on`
looks like freezing a slice and is not - the sync moves that column - so a
record updated during a build fell out of the enumeration and out of the
completeness proof at the same time, and the generation activated holding
nothing for it. ServiceNow coverage is proven over *identities*, which an
update cannot change.

**A generation is one compatible vector space.** Embedding backend, model,
model version, vector dimension and document framework version together decide
whether two vectors mean anything when compared, so they are folded into a
`compatibility_key` and recorded on the row. Retrieval binds to exactly one
`active` generation. That is what makes a rebuild safe: the new space fills up
as `building` while the old one keeps answering, and activation is a single row
update rather than a migration.

Lifecycle: `building` → `complete` → `active` → `superseded`, or `failed`.

**A document is one source record's current searchable form inside one
generation.** It records where it came from, which version of the source it
reflects, and the SHA-256 hash of the text that was embedded. Freshness is a
fact about this row - never a global watermark.

**A chunk is a retrievable unit.** One document may produce several, and its
replacement is all-or-nothing, so chunks carry a deterministic index within
their document and are replaced inside one transaction.

#### Constraints that carry the invariants

| Constraint | What it prevents |
|---|---|
| `uq_search_index_generations_active` — partial unique index on the constant `(1)` `WHERE status = 'active'` | Two active generations. A concurrent double activation becomes an integrity error rather than a race nobody notices. |
| `uq_search_documents_source` on `(generation_id, source_kind, source_table, source_identity)` | Two representations of one record in one generation. It is also what makes a retried refresh converge instead of accumulating duplicates. |
| `uq_search_chunks_position` on `(document_id, chunk_index)` | A retried publication appending a second copy of a chunk instead of overwriting it. |
| `dimension_positive`, `status_allowed`, `source_kind_allowed` | Nonsense rows reaching a query. |

Source identity stays **table-scoped**, exactly as in `source_records`: a
`sys_id` is unique within a ServiceNow table, not across the platform, and a
`number` is not globally unique either. WhatsApp identity is the Phase 09
deterministic `conversation_key`, not the conversation group row id - group ids
change on every correlation rerun, and using them would re-embed the whole
projection each time.

#### The vector column has no declared dimension

`search_chunks.embedding` is `vector` without a typmod. The company embedding
model is `Multilingual-e5-Large-Instruct` and its width is settled in Phase 25;
guessing it here would bake a wrong number into a migration.

That choice moves the burden into the application, so validation is not
optional. Before any vector is persisted, the response is checked for: a
positive dimension, one width across the whole batch, a width matching the
generation's, a model and model version matching the generation's, and finite
values throughout. PostgreSQL will happily store an 8-wide vector in a 16-wide
space; nothing would fail, and every later similarity score in that generation
would be meaningless.

A dimension-specific ANN index (HNSW or IVFFlat) becomes possible once that
width is real. Phase 10 uses an exact scan deliberately - correctness first,
and an index tuned for a dimension nobody has measured is premature.

#### No global indexing watermark

There is no `last_model_learned_at`, no `last_indexed_at`, and no fourth table
holding one. The question a watermark answers - "when did indexing last run" -
is not the question. The question is per record: *does a successfully indexed
representation of this record's current searchable form exist in this
generation?* Asking it that way catches, with one rule, the record a failed run
dropped, the record a replayed import backdated, the record created long before
search existed, and the record whose document semantics changed under it.

Phase 07 classification provenance stays separate from index provenance: they
answer different questions, rerun on different triggers, and merging them would
tie a classifier decision to an embedding version it has nothing to do with.
See `PROJECT_SPEC.md` §7.4.

---

### 4.3 Phase 11 assistant conversations, as implemented

```
ai_conversations     one thread, with the question that started it
ai_messages          one turn, user or assistant
ai_message_sources   one citation an assistant turn actually stood on
```

Three tables, and the shape of the third is the point.

**What is stored is the trail, never a copy of a source record.**
`ai_message_sources` holds *identities* - the table, the `sys_id`, the record
number, the Phase 10 generation, document and chunk that produced the excerpt.
It does not hold the change's description, its state or its dates. A follow-up
question inherits the identities so it can be understood as being about the
same record, and what that record currently says is read again from the mirror
on every turn.

That distinction is the freshness guarantee in relational form. Storing the
record's text here would make an answer given at 10:00 into evidence at 10:30,
and no amount of care elsewhere would undo it.

**Only cited evidence is written.** Retrieval returns *k* candidates and an
answer typically uses three. Recording the rest as sources would tell a reader
the answer rested on records it never mentioned. The filter runs before the
insert, against the evidence package the application built - not against what
the model claimed to have used.

| Constraint | What it prevents |
|---|---|
| `ai_messages.conversation_id` → `ai_conversations.id`, `ON DELETE CASCADE` | Turns outliving the thread they belong to. |
| `ai_message_sources.message_id` → `ai_messages.id`, `ON DELETE CASCADE` | A citation outliving the answer that made it. |
| `ix_ai_messages_conversation_id`, `ix_ai_message_sources_message_id` | The two reads every turn performs - recent turns, and the sources of a transcript - degrading to sequential scans as the trail grows. |

`ai_message_sources.evidence_type` separates a retrieved record from a
deterministic database result. They are evidence of different things: a count
over two hundred records is evidenced by the query that computed it, not by
whichever chunks happened to rank beside it, and presenting them identically
would misattribute the number.

There is no foreign key from `ai_message_sources` to `search_documents` or to
any mirror table. Deliberately: an index generation is disposable and a source
record can be deleted at the source, and neither should be able to cascade a
past conversation out of existence or block a rebuild. The identities are
recorded as values, and a citation whose record no longer exists reads as
exactly what it is - something CloudVision cited when it was true.

---

### 4.4 Phase 15.4 offline knowledge, as implemented

```
knowledge_imports    one run of the import job, successful or not
knowledge_documents  one version of one reference document
```

Two tables, and both exist to answer questions that come up months later:
*where did this come from*, and *what did it say when we cited it*.

**Nothing here is a company fact.** These documents explain how PostgreSQL
replication works, what an API gateway does, how SSO is usually structured.
They say nothing about which services this company runs, and the schema keeps
that separable: `search_documents.source_kind` distinguishes
`general_knowledge` from `company_knowledge`, so a retrieval result can always
be traced back to which of the two it is. The precedence rule - company
evidence wins whenever the two disagree about a local fact - is applied in
`app/services/assistant/evidence.py` and stated in the assistant's prompt, but
it is only expressible at all because the two never share a bucket.

**Carried in, never fetched.** A pack is a directory of Markdown and a
`manifest.json`, prepared somewhere with a network and copied to the machine
that imports it. `app/jobs/knowledge_import.py` opens files, hashes them and
writes rows; it makes no HTTP request of any kind, and a test severs sockets
and runs the whole command to keep it that way. Production runs disconnected,
so a job that quietly reached for the network would pass on the machine that
built the pack and fail in the only environment that matters. Nothing is
scraped and nothing is mirrored in bulk; each document carries its licence,
author and organisation as columns, not as a footnote.

**No knowledge body ships in a migration.** Migration `0020` creates the two
tables and widens the `search_documents.source_kind` check constraint. It
inserts no documents. Content arrives only through the job, which means every
document in the database has an import row explaining when it arrived and from
which pack version - and a fresh database is empty rather than pre-loaded with
whatever was true when the migration was written.

**One current version per key, enforced by the database.**

| Constraint | What it prevents |
|---|---|
| `uq_knowledge_documents_current` — partial unique on `canonical_key WHERE is_current` | Two versions of one document both claiming to be current. Application code maintains this today; the index is what holds when a future writer forgets. |
| `uq_knowledge_documents_version` — unique on (`canonical_key`, `version`) | A second row silently occupying a version number that was already published. |
| `knowledge_documents.import_id` → `knowledge_imports.id`, `ON DELETE RESTRICT` | A document with no account of how it got here, and an import row being deleted out from under the documents it explains. |
| `ck_knowledge_documents_version_positive` | Version zero, or a negative one, from a writer doing arithmetic on an empty history. |

Superseding writes a new row and clears `is_current` on the old one; it never
overwrites. That is not tidiness. An answer the assistant gave last month cited
a document, and being able to read what that document actually said is the
whole difference between a citation and a decoration.

**Retirement is explicit and absence is not.** A key vanishing from a manifest
means nothing - packs get split, renamed and rebuilt, and treating absence as
withdrawal would empty a library because somebody reorganised a folder. A
`retired` list in the manifest is what clears `is_current` and stamps
`retired_at`.

**Re-importing an identical pack is a no-op.** `knowledge_imports.manifest_hash`
identifies a pack by content, and a successful row for that hash means the
import returns immediately. Operators re-run imports routinely - after a
restore, on a second environment, when they are not sure whether it took - and
a version history full of identical entries tells nobody anything.

A failed import is recorded too, with `status = 'failed'` and a summary. The
documents are absent either way; the row is what distinguishes *nobody imported
this* from *somebody tried and it broke*.

---

### 4.5 Phase 15.5 remediation: an authoritative revision for company documents

```
company_search_revisions   how many times one company document's inputs changed
```

One table, added after the Phase 15.5 checkpoint found three defects that
turned out to be one defect seen from three directions.

**What was wrong.** A `company_knowledge / cloud_service_profile` document is
assembled from five tables - the mirrored service, its knowledge profile, the
customer systems that consume it, the customers behind those systems, and the
dependency edges in both directions - and the version it carried was
`cmdb_ci_service.sys_updated_on`. That is ServiceNow's timestamp for the
catalogue row, and it does not move when somebody writes an internal knowledge
profile, renames a customer, links a system or declares a dependency.

Three consequences, all real:

- Two refresh workers holding *different* content compared equal, so the one
  that finished last decided what the index said.
- Some of those edits *delete* a row - a system stops using a service, a
  customer is removed - and after a delete there is no surviving row whose
  timestamp could have moved at all.
- A change arriving from ServiceNow reached the mirror but never the derived
  document, because the post-sync index hook only knows tables that are
  documents in their own right, and `cmdb_ci_service` deliberately is not one.

**What the table does.** One row per document identity, holding a counter
advanced by `INSERT ... ON CONFLICT DO UPDATE SET revision = revision + 1`
inside the same transaction as the write it describes. Two concurrent writers
serialise on that row's lock and leave two distinct increasing values, so
monotonicity comes from PostgreSQL rather than from application coordination or
a clock.

`source_table` names a *document* identity - `cloud_service_profile`,
`customer_profile`, `customer_system_profile` - not a physical table. A service
profile is assembled from five tables and is not any of them, and filing the
revision under the document identity is what lets the publication rule compare
like with like.

| Constraint | What it prevents |
|---|---|
| `pk_company_search_revisions` on (`source_table`, `source_identity`) | Two counters for one document, which is two answers to "is this current". |
| `ck_company_search_revisions_positive` | Revision zero, so "no row" and "never changed" stay the same statement and an indexed document carrying no revision compares as strictly older. |

**Where the number travels.** In `search_documents.metadata`, beside the
accepted-classification revision that has been there since Phase 07 - the
payload is already written and read on every publication, so a column would be
a migration for a value an existing structure carries correctly.

**Read before building, never after.** The revision is read *before* the
document text is assembled. If a write lands mid-build the document may
describe revision 11 while claiming 10, which publishes without regressing
anything and is corrected by the next pass. The opposite - content built at 10
labelled 11 - is the one failure the mechanism exists to prevent, because a
later worker holding genuine revision-11 content would then be refused.

**The ordering rule is stricter than the two beside it.** For ServiceNow
documents, equal versions publish: two workers at one `sys_updated_on` build
byte-identical text, so equality is idempotent. For company documents, equal
revision with *different* content is refused. Because revisions are read before
content, a stored document is always at least as new as the revision it claims,
so a newcomer at the same revision holding different text is holding older
text. It cannot wedge: the disagreement resolves the moment the revision
advances, and if no write is coming then the stored content *is* the current
content. A refusal is counted as `superseded` and logged, so an out-of-band SQL
edit that changes a row without advancing its revision is visible rather than
silent.

**No content lives here.** Identities and counters. Nothing a reader could
mistake for a fact about the cloud.

#### The closure, and where it stops

A service profile renders three kinds of borrowed text, so a change to one row
can move several documents:

| A change to | Also changes |
|---|---|
| a service's source facts | its own profile; the profiles of the services on either end of a dependency edge with it; the documents of the customer systems that consume it, and those systems' customers |
| a customer | its own document; its systems' documents; the profiles of the services those systems consume |
| a customer system | its own document; its customer's document; the profiles of the services it consumes |
| a usage link | the system's document; the service's profile; the customer's document |
| a dependency edge | both endpoints' profiles |
| a service knowledge profile | that service's profile |

The dependency traversal is **one hop, in both directions, from the services
whose own facts changed** - and it stops there because that is what the builder
renders. A profile names its immediate neighbours and says nothing about
theirs, so pulling in dependencies-of-dependencies would mark documents whose
text cannot have moved. A service reached through a *system* is not traversed
either: its consumer list changed, not its name, and a neighbour renders only
the name.

One function, `resolve_company_closure`, answers this for both the revision
advance and the refresh target, so the set marked changed and the set rebuilt
cannot drift apart.

#### Targeted and full materialisation are one text

`load_service_profile_documents` takes an optional subset. The subset decides
**which documents come back** and never how they read.

That distinction was not always enforced, and the failure was instructive. The
dependency-name lookup was built from the subset being rebuilt, so a dependency
endpoint outside it rendered as a raw `sys_id` in targeted mode and as a name in
full mode - two texts for one document, at one authoritative revision, because
nothing in the database had changed. The ordering rule then refused whichever
correction arrived second, making the wrong text permanent.

The endpoints of every dependency edge touching a target are now resolved
explicitly, in one batched statement, whether or not they are themselves being
rebuilt. Migration `0022` advanced the revision of every dependency-connected
profile once, so any document already written with a raw `sys_id` became owed
and was republished with the canonical text.

### 4.6 Dashboard status and derived record facts (migration 0038)

The Tickets, Requests and Problems dashboards read one deliberate status field the product owner
added to three ServiceNow tables, and three facts ServiceNow does not hold. Both kinds follow the
rule of 1.3: what the instance says stays in the mirror under its own name; what CloudVision
concludes lives in a table of its own, keyed by the record it is about, with the evidence that
produced it.

**`u_new_status` was dropped (migration `0052`).** It was the instance's custom status choice, kept raw on three tables. The stage a dashboard draws a record at is now read from the native `state` through the registry's state ladders (`incident_state`, `problem_state`, `request_state` in `config/servicenow_schema.toml`; the `key` of a state is its stage), and a state a ladder hides (a ticket On Hold or Canceled; a request On Hold or Closed Incomplete) is in no count, list or dialog. A record with no `state` is *unclassified*; one with a state the ladder gives no stage is *unsupported*.

**`incident.closed_at`.** When the incident was closed. It is not `resolved_at`: an incident is
resolved first and closed after, and the instance's closed tickets carry the closure and no
resolution time. A closed ticket's handling time is `closed_at - opened_at`; a closed ticket with
no `closed_at` is counted as *not measured*, never as zero and never as ended at "now".

**Three derived-fact tables**, all `CloudVision derived`, none of them mirrors:

| Table | Holds | Written by | Key |
|---|---|---|---|
| `record_classifications` | what a model decided about a record for one task (today: the nature of a problem), with confidence, classifier version, model and the revision of the record it read | the `problem_nature` step | `(source_table, source_sys_id, task)` |
| `incident_first_responses` | when a ticket was first answered in its customer-visible journal, and by whom; NULL time means "looked, nobody yet", no row means "not looked at yet" (the demonstration's source since 2026-11-19) | the `first_response` step | `incident_sys_id` (FK, cascade) |
| `incident_sla_responses` | when a ticket was first answered, as the end of its first SLA cycle says (the company's source, every priority): the cycle's start, its end and the newest row's `sys_updated_on`; one row per ticket, no foreign key (it may arrive before its ticket) | the first-answer SLA read (`feeds` step and the first sync) | `incident_sys_id` |
| `request_item_variables` | what a request item's catalogue form said: the urgent-production-issue flag, project, planned date and resources in one canonical unit each, plus every variable as read | the `request_variables` step | `request_item_sys_id` (FK, cascade) |

Design points worth knowing:

- **The vocabulary is closed in the database.** `record_classifications` stores a label if and
  only if the attempt was `accepted`, and only one of the task's own values (13 for
  `problem_nature`); both are CHECK constraints, so a model that invents a fourteenth category
  cannot get it into the table. `TAXONOMY_VERSION` is part of the classifier version: a changed
  taxonomy re-asks the model, an unchanged one never does. A classification is never written to
  ServiceNow.
- **Absence is a fact.** A missing urgent flag is *unclassified*, not *normal*; a missing first
  response is *not measured*, not zero; a resource the form does not ask for is NULL, not 0. The
  dashboards report how many records each figure could and could not be computed for.
- **Provenance travels with the value.** Every request quantity and project carries where it was
  read from (`variables`, `description` or `title`), and the raw variables are kept beside the
  columns drawn from them. Nothing is estimated by a model.
- **Reads are GET-only and batched.** The three steps ask ServiceNow through the one access
  policy, under their own purposes (`first_response`, `request_variables`); a page of records is
  one batched query, never one request per record. Each step reads only what is missing or whose
  `sys_updated_on` moved, so a quiet cycle asks nothing. See
  [`operations/SERVICENOW_INCREMENTAL_SYNC.md`](operations/SERVICENOW_INCREMENTAL_SYNC.md),
  "Record facts".
- **Deleting a derived row loses nothing the source cannot give back**; the next cycle reads it
  again. The downgrade of `0038` therefore drops the three tables and the four columns without a
  data-loss caveat beyond the model's classifications, which are re-asked.

### 4.7 Customers and supporters, the CPU unit, and SLA facts (migration 0039)

**A team's parent.** `sys_user_group` was mirrored for one fact, a group's name; it now carries a second, `parent` (a sys_id, NULL for a top-level group), because the Requests dashboard separates *supporters* from *customers* by it: a request is a supporter's when its assignment group sits directly under the configured support group (`SUPPORT_PARENT_GROUP_NAME`, `Compute-Switch-CTS`), and a customer's when its group sits anywhere else, under another group or under none. A request with no group, or with a group the mirror does not know, is neither and is in "all" only. One level, as ServiceNow stores it: still no hierarchy walk, no membership, no manager. Existing rows hold NULL until reported again; `python -m app.jobs.initial_servicenow_import --confirm --refresh-existing --table sys_user_group` backfills them. **Since 2026-11-07 the table is not read from the instance at all:** the record-facts step
`team_names` fills its name and parent from the records' own answers (`assignment_group_ref`, and `group_parent` on a
request) with no request - see `operations/HOURLY_SYNC.md`, *The group names come with the records*. The backfill
above is now `initial_servicenow_import --confirm --refresh-existing --table sc_req_item` and then
`refresh_record_facts --only team_names`.

**The CPU unit.** The CPU resource card was in "vCPU"; the owner meant a figure in GB. `request_item_variables.cpu_vcpu` is renamed `cpu_gb` (the stored numbers were read as written and are the same numbers). A form or description that says `8 vCPU` still reads as 8, in GB; a byte unit (`512 MB`, `1 TB`) is converted to GB.

**The urgent checkbox.** `is_an_urgent_production_issue` is a catalogue *checkbox*. Verified on the development instance: variable definition `fa8e7b5fc37f4f94d3819a2ed40131f3` of type `7` ("CheckBox") on the catalogue item `10 Things`; the stored answer of a ticked box is the string `true`. **No stored `false` exists there** (the other 20 requests of that item were made by script and carry no answer at all), so the unchecked spelling is the platform's documented `false`/`0`, not an observed one, and **a missing answer is never read as unchecked**: it is unclassified. Only `true`/`1` and `false`/`0` are answers; `yes`, `on` or any other non-empty string is not a checkbox's answer and is NULL, never true. An answer is a record with its own `sys_updated_on`, which moves when the box is ticked or cleared while the request's does not, so the record-facts step also polls the answers to the urgent question changed in the last three days (two small GET reads, and none when nothing changed) and reads again the requests whose stored facts predate the change.

**SLA facts.** `sla_definitions` (every `contract_sla` by name), `incident_slas` (one row per `task_sla`: the ticket and its definition) and `incident_sla_checks` (the ticket was read, when) are the False Urgent card's source, filled by the `sla_matches` step. A ticket counts when it carries an SLA whose definition is named `FALSE_URGENT_SLA_NAME` and its Impact is not Urgent (`INCIDENT_IMPACT_URGENT_VALUE`; a ticket with no Impact is not Urgent). There is no date condition (the owner confirmed the definition has none); the page's range, on the ticket's creation time, is the only time bound. **Superseded by the hourly feeds (0042), and since the owner cancelled the pull (0044) switched off:** the SLA step no longer reads ServiceNow; the `task_sla` and `contract_sla` plan reads each table once per round **when enabled**, and the step joins what it holds. With the pull off the card says `sla_source_off` and shows no figure (see `docs/operations/HOURLY_SYNC.md`). False Urgent is the existing definition **and** a known environment that is not Production (`u_environment != 2`); an empty or unlisted environment is *unknown* and counted apart. The reads described below are what it did before. **Diagnosis (a 2026-10-14 fault).** The card said `Priority Critical - Iron Swords` was not found on an instance that had it. Two causes, both in how the facts were kept fresh, neither in the query: the definitions were read once and not again for six hours, so a definition created in between was called "not found" by a table that was merely old; and the SLA engine *inserts a `task_sla` row without touching the ticket*, so a ticket read before the SLA existed stayed "without it" for good. Now the definitions are read again on every run while the wanted one is missing (one small GET), and every run asks for the `task_sla` rows *created* in the last three days (one small GET, nothing when none) and reads again the tickets among them last looked at before the row appeared. The definition can be named by its exact `sys_id` (`FALSE_URGENT_SLA_SYS_ID`, per environment), in which case the name is only a label; by name it must match exactly and, if two share it, the card says it is ambiguous. Definitions whose names merely *resemble* the wanted one are listed for diagnosis and never chosen. `record_fact_steps` records how the step last ended, so a failed read is said as a failed read (`sla_read_failed`: the instance could not be reached; `sla_read_forbidden`: the integration user may not read `contract_sla` / `task_sla`) and never as "not found". The card says when it cannot be computed - SLAs not read, the read failed or was refused, definition not found or ambiguous - and when it is partial (how many of how many tickets were read); zero is only a computed zero.

---

## 5. Schema drift before production deployment

This schema was verified against the **CloudVision development PDI**
(`dev436519.service-now.com`), not against the company's production
ServiceNow instance. Table names, field names, field types and state choice
values can legitimately differ between instances — a production instance may
carry custom `u_*` columns, a different state choice list, or a customised
request-item model.

Before deploying CloudVision against the real company instance:

1. **Re-run schema discovery** against that instance:

   ```bash
   cd backend
   python -m app.jobs.servicenow_discover --output-dir ../docs/servicenow/production
   ```

2. **Compare** the new artifact with the current
   `docs/servicenow/discovery.json`: table names, field internal names, field
   types, required-field status, and change state choice values.

3. **Report the differences** for review. Treat any of the following as
   blocking until decided by a human:
   - a different internal table name for a logical dataset
   - a missing or renamed required field (`sys_id`, `sys_updated_on`,
     `state`, planned start/end)
   - different raw state codes for Implement / Closed / Cancelled
   - a type change that alters the PostgreSQL column type

4. **Do not modify the database automatically.** No startup migration, no
   auto-`alembic upgrade`, no dynamic table creation. Schema drift is never
   resolved by inference.

5. **Apply required differences through a reviewed Alembic migration**, the
   same way `0002`–`0004` were applied.

Automated drift detection is deliberately **not** implemented. Comparing two
discovery artifacts is a manual review step, because the decision that
matters — whether a difference is a rename, a new field, or a genuine
semantic change — is a judgement call, not a diff.

---

## 6. Related documents

- [`DATA_DICTIONARY.md`](DATA_DICTIONARY.md) — every table and column
- [`servicenow/SCHEMA_DISCOVERY.md`](servicenow/SCHEMA_DISCOVERY.md) — the verified source schema
- [`servicenow/discovery.json`](servicenow/discovery.json) — machine-readable mapping this schema was built from
