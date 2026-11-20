# ServiceNow field mapping - the owner's updated incident, problem and request-item fields

> **Superseded for fields by the registry (2026-10-16).** The per-field mapping is now
> `config/servicenow_schema.toml`, and [`FIELD_CATALOG.md`](FIELD_CATALOG.md) is **generated** from it
> (`python -m app.jobs.export_servicenow_schema --write`; a test fails when it drifts): every field, the
> path asked for in each profile (`company`, `pdi_demo`), its type, where it is stored, whether it is shown
> and exposed to the assistant, and how sure we are of it (`USER_CONFIRMED`, `PHOTO_OBSERVED`, `REPO_VERIFIED`,
> `DEV_VERIFIED`, `COMPANY_UNVERIFIED`, `UNKNOWN`). This document stays as the 2026-10-14 record of what was
> changed and of the inventory of reads; the tables below are history, not the current list of fields.

Written 2026-10-14. This is the per-field mapping of the fields the owner added or re-pointed on the
Tickets (`incident`), Problems (`problem`) and Requests (`sc_req_item`) pages, and the inventory of
every place CloudVision reads ServiceNow, so that it can be seen - and a test pins - that adding the
fields **edited existing reads and added none**.

## 1. The rule this change was made under

- The connection to ServiceNow is **GET-only**. `ServiceNowClient` has one verb and refuses anything
  else (`ALLOWED_METHOD = "GET"`); a test fails if `client.py` ever calls `post`, `put`, `patch` or
  `delete`. Nothing here writes to, renames or deletes a ServiceNow table, field, record, variable
  or permission.
- **No read was added, removed or made more frequent.** The new fields are extra entries in the
  `sysparm_fields` of the reads that already exist for those three tables, plus
  `sysparm_display_value=all` on the `incident` and `sc_req_item` reads (so a reference arrives as
  its identity *and* its display text in the same response). No request is made per record, per
  project, per service or per variable, a `Reference`'s link URL is never followed, there is no
  second synchronisation, and no diagnostic or test call exists beyond the existing path.
- Nothing was backfilled and no cursor was reset. Rows already in the mirror hold `NULL` in the new
  columns until the existing synchronisation next reads them (a record ServiceNow updates, or an
  operator running the existing `--refresh-existing` import path on purpose).

## 2. The inventory of reads

**Update 2026-10-16.** The seven-table feed design below was replaced by plans: the request variables are one
dot-walked read of `sc_item_option_mtom` (`services/sync/variables_plan.py`), the first answer to an Urgent ticket one
journal read per round (`services/sync/first_response_plan.py`), and the SLA tables stay off. `sc_item_option`,
`item_option_new`, `sys_user` and `sys_journal_field` are not staged or mirrored at all. See
`docs/operations/HOURLY_SYNC.md` §3. **Update 2026-11-19:** the company's first answer, for every priority,
comes from the completed rows of the four Priority SLA definitions in `task_sla`, one row per ticket
(`services/sync/sla_response.py`, `incident_sla_responses`); the journal read is the demonstration's only.

**Moved (hourly sync).** `services/record_facts/{first_response,request_variables,sla}.py` no longer
read ServiceNow: their six call sites are gone. The tables they read (`sys_user`,
`sys_journal_field`, `task_sla`, `contract_sla`, `sc_item_option_mtom`, `sc_item_option`,
`item_option_new`) are read by `services/sync/feeds.py` - one `get_records_page` per table per round, by
time, for every consumer - and the steps read what it kept (`servicenow_feed_rows`). That is a read
replaced, not added: see `docs/operations/HOURLY_SYNC.md` for the table, the fields and the consumers.

Every call site of `get_records` / `iter_records` in `backend/app`, by module. The count per module
is pinned by `tests/servicenow/test_updated_fields.py::TestNoReadIsAddedOrRemoved`; a change to it is
a read added or taken away and has to be a decision, written down here.

| Module | Calls | Table(s) read (`GET /api/now/table/<table>`) | Fields (`sysparm_fields`) | Other parameters | When | Pagination |
|---|---:|---|---|---|---|---|
| `services/sync/servicenow_sync.py` | 2 | `incident`, `problem`, `sc_req_item`, `change_request`, ... (every dataset) | The dataset's mirror columns, **now including the owner's new fields (section 3)** | `sysparm_query` = the cursor window; `sysparm_display_value` = `all` for `incident`/`sc_req_item` (and the Change tables that already used it), `false` otherwise | The incremental synchronisation, every `SERVICENOW_SYNC_INTERVAL_MINUTES` (10) | `sysparm_limit` = page size, repeated while a page is full |
| `services/servicenow/importer.py` | 2 | The same datasets | The same field list, by the same function (`requested_fields`) | Same | The initial import / `--refresh-existing`, run by an operator | `sysparm_limit` + `sysparm_offset` |
| `services/servicenow/client.py` | 7 | Connectivity probe, schema reads, a Table API page | `sys_id`, or the caller's list | - | Probe at start-up; the rest on behalf of the callers above | `sysparm_limit`/`offset` |
| `services/servicenow/discovery.py` | 3 | Connectivity table; schema discovery (`sys_dictionary`, ...) | Dictionary columns | - | Only when discovery is run on purpose | One page per table |
| `services/activity_children/{detect,reconcile,streams}.py` | 1 + 1 + 3 | `change_request` children, `sys_attachment` | Activity and attachment fields | `IN` batches, cursors | The activity-children cycle (Activities, unchanged) | `limit`/`offset` |
| `services/activity_coordination/{metadata,record}.py` | 7 + 2 | `sys_dictionary`, `sys_ui_*`, `sys_db_object`, `change_request`, `sys_attachment` | Metadata and the change's fields | `IN` batches | Activity coordination (unchanged) | one page |

Only the first two rows were edited: the *field lists* (and the display-value mode) of the dataset
reads for the three tables. Every other row is exactly what it was.

## 3. The fields, one by one

`Local column` is on the table named in the first column; the model column name is the ServiceNow
internal name, as everywhere in the mirror (migration `0041_updated_ticket_fields`).

### `incident` (Tickets)

| ServiceNow field | Type | Local column | Notes |
|---|---|---|---|
| `number`, `opened_at`, `short_description`, `description`, `impact`, `assignment_group`, `business_service`, `sys_created_on`, `sys_updated_on` | as before | as before | Unchanged. `business_service` is a reference to `cmdb_ci_service`; the page shows that table's `name`, found by the stored identity in one lookup per page |
| `state` | choice (integer) | `state` | The stage of a ticket: New, In Progress, and Resolved or Closed as the last shape. On Hold and Canceled are not shown. The custom `u_new_status` is no longer read |
| `u_first_response_at` | glide_date_time | `u_first_response_at` | UTC instant. Time to first response = `u_first_response_at - opened_at`, averaged **per assignment-group id**; only a valid, non-negative pair counts. Zero counts as a response; missing is *no data*; negative is a source fault and is excluded; none is shown as 0 |
| `u_project` | **reference** | `u_project` (identity, `sys_id`) and `u_project_name` (display text) | Both sides arrive in the same response (`sysparm_display_value=all`). Grouping and filtering use the identity; two projects with one name are two projects. **Not** `u_cloudvision_project` |

### `problem` (Problems)

| ServiceNow field | Local column | Notes |
|---|---|---|
| `number`, `state`, `short_description`, `description`, `assignment_group`, `business_service`, `opened_at`, `sys_created_on`, `sys_updated_on` | as before | Unchanged |
| `closed_at` | `closed_at` | New. A resolved problem may have **no** closing time; none is invented and `sys_updated_on` is never used for it. The resolution duration is still `resolved_at - opened_at` (unchanged) |

A problem has no Project and no first response; neither is read or shown for it.

### `sc_req_item` (Requests; request items only, not `sc_request`)

| ServiceNow field | Type | Local column | Notes |
|---|---|---|---|
| `number`, `description`, `state`, `opened_at`, `sys_created_on`, `sys_updated_on` | as before | as before | Unchanged |
| `cat_item.name` | `short_description` (compatible title column) and `attributes.catalog_item_name` | text | The request's name. The company has no request `short_description` source field, so it is never requested; the dot-walked name travels in the same read, once. The dialog and request lists prefer the existing catalogue-name snapshot immediately, without a backfill or migration. |
| `u_project` | reference | `u_project`, `u_project_name` | As on an incident |
| `u_cpu`, `u_memory` | decimal | `u_cpu`, `u_memory` (`NUMERIC(18,3)`) | GB. Each its own column |
| `u_object`, `u_block` | decimal | `u_object`, `u_block` | TB. Each its own column |
| `variables.is_an_urgent_production_issue` | catalogue **variable** (not a `u_` column) | `urgent_production_issue_raw` (text) | Requested by that exact name in the same `sysparm_fields`; stored as the text that arrived |

The four resources are independent: a request that asked for CPU and block storage is **one** request
in the population and appears in the CPU panel and the block panel; nothing is summed across
resources. `NULL` (not asked for), `0` (asked for zero) and a value that does not parse (the
synchronisation fails that record's conversion loudly; it is never turned into 0) are three different
things in the mirror.

#### The urgent-production-issue answer

Normalised when read, never with a truthiness test: `true`/`1`/`yes` is **Urgent**; `false`/`0`/`no`
is **Normal**; anything else, or a variable that was not returned, is **unknown**. An explicit
`false` stays false and an unreturned variable is *not* false. The record dialog shows
**כן / לא / לא ידוע**. The SLA filter's **Normal** means *every request that is not Urgent* (false and
unknown alike), so it is not empty merely because forms were not read; **Urgent** is the answer
`true`. A request the variable was not returned for falls back to the value the record-facts job read
from its form.

## 4. What is verified against what

- **Against a real response payload:** the shape of a two-sided reference (`{value, display_value}`),
  of a `glide_date_time`, and of a flat `variables.<name>` key, as the Table API returns them for
  the tables that already used `sysparm_display_value=all` in this product's recorded fixtures.
- **Against the owner's screenshots / spec only:** the *names* `u_project`, `u_first_response_at`,
  `u_cpu`, `u_memory`, `u_object`, `u_block`, `closed_at` and `variables.is_an_urgent_production_issue`,
  and that `u_project` is a reference. No live call was made to confirm them (none was allowed); the
  approved types are recorded in `config/servicenow_source_overrides.toml`.
- **Against fixtures:** everything else (conversion, grouping, the dashboards' queries) is covered
  by the backend tests in `tests/servicenow/test_updated_fields.py` and `tests/schema/test_dashboards.py`.

### What can still be wrong

- If the instance does not return `variables.is_an_urgent_production_issue` for an item, the column
  stays `NULL` and the page falls back to the older form reading (and shows *unknown* where there is
  none). The API ignores a field name it does not know, so nothing breaks - and nothing proves the
  variable arrived until a row shows a value.
- The reference target of `u_project` (which table it points at) is not verified; only its identity
  and display text are used.
- Records that were synchronised before this change have `NULL` in the new columns until they are
  read again. **Transition fallback:** while a record's own column is `NULL`, the cards use what the
  record-facts job had already derived - the first response found in the journal
  (`incident_first_responses`) and the four resource quantities read from the request's form
  (`request_item_variables`). The record's own value always wins, an explicit zero is not `NULL`, and
  a record the sync has read after this change never uses the fallback. Project has no fallback:
  an old request with no `u_project` yet is in the "no project" bar. Each card says how many of the
  period's records it rests on.

## 5. The dashboards' dates and filters

- Created-versus-opened on each page is unchanged: the date filter keeps the axis it had.
- The Requests table's date column is the request's **opened** date. It used to be a "planned date"
  read from a form field that was never mapped, so it was always empty; ServiceNow holds no planned
  date for a request item.
- Filters are in the address (`impact`, `requester`, `team`, range), are part of every query's cache
  key, and changing one never calls ServiceNow: every dashboard reads the PostgreSQL mirror only.
