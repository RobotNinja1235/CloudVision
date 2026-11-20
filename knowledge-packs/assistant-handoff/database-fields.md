# Operational database: what the assistant may learn from

This is a **schema and authority guide**, not a snapshot of the DEVELOPMENT rows.
The exhaustive machine-readable inventory of the **local SQLAlchemy schema** is
`schema-inventory.json` (currently 71 tables and 781 columns). Regenerate it
from `backend/` with `python -m app.jobs.export_assistant_schema --out
..\knowledge-packs\assistant-handoff\schema-inventory.json` and validate the
result with `python -m app.jobs.validate_handoff_catalog`. It marks each local
column's type, source-field candidates, indexing and current assistant text
decision. Its `automatic_inventory_requires_business_and_source_review` status
is deliberate: it cannot discover fields never fetched from ServiceNow or
prove their business meaning. Do not treat it as a complete remote dictionary.
ServiceNow, Grafana and WhatsApp currently contain demo data. Never export those
rows into this pack as facts about the future company environment.

The current four ServiceNow event mirrors are `change_request` (activities),
`incident` (tickets), `problem` (faults), and `sc_req_item` (requests). Inspect
the current SQLAlchemy models in `backend/app/models/servicenow.py` and the
current Alembic head before extending this map. About 2,000 rows per table is
small enough to index incrementally; it is **not** a reason to send all rows to
the answering model.

| Data | Search/answer rule |
|---|---|
| `number`, `sys_id` | Exact identity; display `number`, never an evidence token. Do not infer record existence from a similar document. |
| `short_description`, `description` | Searchable authored content on all four mirrors; show only bounded, relevant excerpts. |
| `comments`, `work_notes` on Incident | Searchable latest journal entries, **not** the complete journal history. They are reports, not proof a fix occurred. |

The owner excluded further `comments`/`work_notes` analysis and journal-history
expansion from this completion pass (2026-10-11). This row describes existing
behavior only; it is not an instruction to import or inspect those fields now.
| `cause_notes` on Problem | Searchable cause text; distinguish an entered cause from a verified root cause. |
| `business_service`, `assignment_group` | Exact structured filters and display names. Change stores names; the other three store reference IDs, resolved via local catalog/group mirrors. A mention in prose does not establish formal ownership. |
| `state` / Change `u_state`, `active`, priorities, change type | Typed, table-specific facts; never guess one table's state semantics from another's code. |
| `opened_at`, `resolved_at`, Change planned/actual dates, `sys_updated_on` | Typed UTC instants with explicit query-time timezone and the correct clock for the question. |
| Derived ChangeForge durations/percentages | Compute from documented source fields; do not embed numbers as static prose. |
| `caller_id`, `company`, `assigned_to`, `requested_for`, `request`, `cat_item` | Opaque references unless a mirrored authoritative display mapping exists. Do not expose IDs as names. |

For a question about a service or concept, first identify whether it requests
general technology, a company catalog identity, an operational record set, or
both. Resolve actual company filters in PostgreSQL. Candidate discovery can
search the authored text above across relevant tables, but a text mention is
only a candidate, not a validated relationship. Aggregate counts and lists by
SQL over the filtered population; retrieve/rank a small number of relevant
record excerpts for explanation. Preserve the complete match count separately
from the bounded displayed rows and explain the source timestamp.

The executable field lists are in `backend/app/services/assistant/structured_queries.py`
and `backend/app/services/search/builders.py`. Adding a mirrored content field
requires source discovery, schema/sync handling, source-version bump, fresh
search representation, and a regression question. A file here alone adds no
runtime field or model knowledge. Do **not** blindly index audit metadata,
credentials, sync cursors, raw identifiers, or every column merely because it
exists.

`backend/tests/services/assistant/test_operational_field_coverage.py` guards the
current mirrored `Text` columns: every new prose column requires an explicit
decision to include it in both bounded SQL mention search and the search
document, or to keep it as typed/display metadata with a reason. The guard
cannot discover a ServiceNow field that CloudVision has never mirrored.

## Bounded scale check (11 October 2026)

In `cloudvision_test`, a rollback-only probe inserted 2,000 synthetic rows into
each of the four event mirrors (100 Redis-text matches per table) and ran the
production `LIST_RECORDS` query with a 10-row limit. Counts returned 100 while
only 10 detailed rows were materialized. Measured query times were 27.7 ms
for Change, 9.8 ms for Incident, 7.2 ms for Problem and 6.1 ms for Request.
The transaction was rolled back; a fresh read found zero probe rows in all
four tables. These figures cover the structured text-match path on this test
machine, not source synchronization, embedding, full assistant latency, or
production cardinality/selectivity. Repeat with representative real source
shapes and concurrent load before treating them as a service-level target.
