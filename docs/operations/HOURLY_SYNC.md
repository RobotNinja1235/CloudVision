# Runbook: the hourly ServiceNow sync

CloudVision reads ServiceNow **once an hour** and asks each source table **at most once per hour**.
Everything local - dashboards, the assistant, the record page - reads PostgreSQL; nothing a person
does asks ServiceNow for anything.

ServiceNow stays read-only: there is no POST, PATCH, PUT or DELETE anywhere, and the transport refuses
them before a byte leaves.

## 1. What runs, and when

| Job | Reads | Cadence |
|---|---|---|
| Mirror cycle (`servicenow_incremental_sync`) | `change_request`, `incident`, `problem`, `sc_req_item` every round; `cmdb_ci_service` and `sys_user_group` are **not read** (their names come with the records; a service's team from `kb_category`, once a week - see *The group names come with the records; services without the catalogue*) | every `SERVICENOW_SYNC_INTERVAL_MINUTES` (default **60**) |
| Activity children (`activity_children_sync`) | the six `u_*` activity tables, `sys_attachment` (the files window) | the same, 90 seconds behind the mirror |
| **Source round** (`record_facts`, step `feeds`) | **the company:** the completed rows of the four Priority SLA definitions in `task_sla`, judged in memory into one row per ticket (*First response of every ticket*, 2026-11-19). **The demonstration:** the journal of the Urgent tickets that have no answer yet. (`sc_item_option_mtom` is **not read** since 2026-11-07: the request variables are asked for by name in the `sc_req_item` read, section 4.) The staged `task_sla` and `contract_sla` of the False Urgent card are in the plan and **switched off** for the company | the same, 150 seconds behind the mirror |

The interval is a fixed rate: the next round is **one interval after the previous round started**, not
after it finished. A round that overruns is not joined by another (`max_instances=1`, and a PostgreSQL
advisory lock across processes), and after downtime one catch-up round covers the whole gap, because the
window comes from each table's stored position, never from "now minus an hour".

**Unattended or on demand - say which.** "Hourly" means two different things, and the deployment decides:
`DEPLOYMENT_PROFILE=company` is **unattended** (the round runs every hour whether or not anybody has the
application open); any other profile is **on demand** - interval rounds wait for a browser to be open
(the browser says so once a minute) and the start-up catch-up and the nightly comparison do not. Set
`SERVICENOW_SYNC_REQUIRES_BROWSER=true|false` only to force one. The scheduler logs the policy of each
ServiceNow job at start-up (`polling=unattended|while_a_browser_is_open`). On demand, the data on a page
can be up to one round old, and a round missed because nobody was looking is covered by the next; a
start-up catch-up followed by hours of silence is **not** an hourly sync, which is why a target
deployment must not run on demand.

> **The first sync.** The hourly sync needs a position, and a database that was never loaded has none. The
> system's first sync is the **general sync** (`docs/operations/GENERAL_SYNC.md`): every record created in
> the last twelve months of every table, once, in pages, instead of the `sys_updated_on` windows below; the
> hourly rounds then carry on from the moment it read up to, and **wait** while it runs.

## 2. One request per table

* **The window.** Each table is asked for *everything changed since its stored position, up to the
  round's own moment `T`*: `sys_updated_on > position ^ <= T`, or - for the exact row the position
  names - the rest of that second `^NQ` everything later, with `T` (and the table's scope) written on
  **both** branches, so neither can return a row from after `T`. While a walk is running its
  position is the compound `(sys_updated_on, sys_id)` of the **last row actually read**, sealed below
  the seconds the source may still be writing into. It is never the moment the round ended.
* **A window read to its end is closed (2026-10-23).** When the walk reaches the end of its window - every
  page, no cut-off answer - the position moves to the newest *closed* second of the window
  (`closed_through(T, clock skew)`: the second `T` falls in, and the skew allowance, stay open). It is
  never `T`. The feeds always did this for an empty answer; the mirror and the activity children's
  streams now do it for every complete read. The effect, and the reason: the next read starts at
  `closed - overlap`, not at the newest row, so **a table that has not changed answers the next round
  with nothing** (before, a quiet table asked for its newest row, and was handed it back, every hour for
  as long as it stayed quiet). A row edited in the last `overlap` seconds before a round is read again
  once, by the following round, and counted unchanged; that replay is the whole cost of the overlap.
  What the closed position gives up: a row that becomes visible *later than the overlap* after the
  timestamp it carries is no longer found by the next read of a quiet table. The overlap is the
  deployment's one knob for that (`SERVICENOW_SYNC_OVERLAP_SECONDS`; **300** since 2026-11-03 - the
  owner's rule is that every table is read for *the last hour and 5 minutes*: the hour between two
  rounds and this overlap. Their `.env` had 60 before, which asked for the hour and one minute.
  The scheduler reads the setting when it starts, so it is applied by a restart).
* **Boundary rows and late rows.** The lower boundary is inclusive in effect: rows that share the
  position's second are not skipped. The read also reaches back by `SERVICENOW_SYNC_OVERLAP_SECONDS`
  (default 300) **from an exact position too**: a position names the last row *read*, and says nothing
  about a row that becomes visible afterwards at or before it (a transaction that commits after the
  timestamp it stamped on its rows, a row written late into a second already left) - a query for what
  follows the row strictly would never ask for it. The few rows read twice are upserted in place and
  counted as unchanged, and the position still never moves backwards. A finite overlap cannot promise
  rows that appear arbitrarily late: that is a limitation of the source's clock, not something to
  paper over by asking for more. (The activity-children detection streams still read from the exact
  position in the non-strict catch-up; in the strict cycle they reach back by the overlap too, because
  the rows are applied by `sys_id` and a replayed row changes nothing. In the catch-up a replayed child
  row would mark its activity waiting again, which is why it keeps the exact position.)
* **No state filter.** A table is never narrowed by `active`, `open` or an impact: a row that was closed
  or reclassified must still arrive.
* **One GET, no paging, no retry.** `SERVICENOW_SYNC_STRICT_SINGLE_REQUEST=true` (default). A failed
  request is not repeated; the table is tried again by the next slot, from the position it still holds.
* **No links in a two-sided answer (2026-11-06).** Every read with `sysparm_display_value=all` also
  carries `sysparm_exclude_reference_link=true` (`ServiceNowClient._build_params`): each reference then
  arrives as `{display_value, value}` without its `link` - a URL nothing reads. Measured on the
  demonstration instance: twenty incidents of nine fields, 20 715 bytes become 14 397. A one-sided read
  (`false`) is left alone: without the link a reference is a bare string, a shape not every reader takes.
  The wire rules (`request_rules`) know the parameter and accept only `true` or `false`.
* **An answer must show it is the whole window, or it blocks the table.** One place decides
  (`app/services/servicenow/completeness.py`), for every reader - the mirror, the activity-children
  streams, the files list, the source round. The answer is complete only if the instance's
  `X-Total-Count` is present and **equals** the rows received, the rows are **fewer** than
  `SERVICENOW_SYNC_STRICT_PAGE_LIMIT` (default 10000 - the instance's own default page), and the answer
  names no next page (`Link rel="next"`). **No request names a `sysparm_limit`** (the owner's rule,
  2026-11-06): the instance answers with its own default page, and the answer is judged against it.
  Otherwise **nothing is written and the position does not move**, and no second request
  is made. Two labels, because the remedy differs: `blocked_capacity` (it fills the instance's page, the
  count says more, or a next page is named - the window holds more than one answer can) and
  `incomplete_response` (no count, a count that is
  not a number, or a count *below* the rows received - look at what the instance sends). A short answer
  is not proof (a limit can be applied before access rules remove rows), and **no count is not "nothing
  more"**: without one nothing says the rows received are all there are. Only for an instance that really
  cannot send a count (a proxy that strips the header) `SERVICENOW_SYNC_REQUIRE_TOTAL_COUNT=false`
  accepts a short answer without one - a deployment decision, said in the run record, that gives up
  detecting what a limit applied before access rules left out. What clears a block is a larger limit; a
  position that is stuck never "catches up" by skipping rows. For one catch-up run after a long outage an
  operator can set `SERVICENOW_SYNC_STRICT_SINGLE_REQUEST=false` (the mirror then pages, as before) and
  turn it back on.
* **An answer in the wrong shape blocks it too.** The request-variables read asks the instance, through
  dot-walking, for the answer and the question in the same rows. If the rows come back without those
  keys (the company's REST API may not allow what its list view does - **not yet run against it**), the
  table is `capability_missing`: nothing is written, the position stays, and no "try another way"
  request follows.
* **Measured at the transport.** Every attempt - answered or failed, first try or retry - is counted per
  table in the run's request ledger *before it leaves*. Inside a strict run a second attempt at a table
  is refused (`ServiceNowDuplicateRequestPrevented`, a policy violation and not a "ServiceNow is down"
  error) and counted as `duplicate_request_prevented`. Each round logs
  `servicenow_feed_round_completed` with the planned, fetched, succeeded and blocked tables, the HTTP
  attempts and the prevented duplicates; each table run records its window, request count, position
  before and after, and any blockage on its `sync_runs` row.

### 2.1 Every request of a round, and the window it asks for (audit of 2026-11-03)

The owner's rule: every table is read **for what changed on ServiceNow's clock in the last hour and
5 minutes** - `sys_updated_on`, written in Israel's clock since 2026-11-06 as
`javascript:gs.dateGenerate('2026-11-06','17:03:42')` (`SERVICENOW_QUERY_LITERAL_ZONE`, the zone of the
API account; `UTC` would send plain text; see `TIME_ZONES.md`) - so that the
answer says what to add or update in the database. One hour is **13 GETs** (17 until `sys_user` was
switched off on 2026-11-06, 16 until `sc_item_option_mtom` was on 2026-11-07, 15 until `sys_user_group` stopped
being asked and `cmdb_ci_service` went weekly on the same day, and the catalogue stopped on 2026-11-09 for the
weekly `kb_category`; the one hour in a week that holds the categories has 14), in three groups behind each other (a slot is claimed before its requests leave; a restart
inside a slot sends nothing). A related table that has nothing to say waits for a quiet round (see 5.1 and
the quiet bullet below), so an ordinary quiet hour is fewer still:

| Group (UTC) | Table | Purpose | What bounds it |
|---|---|---|---|
| `hh:06:11` | `change_request`, `incident`, `problem`, `sc_req_item` | `delta_scan` | `sys_updated_on >= position - overlap` `^ <= T` |
| *not read* | `cmdb_ci_service` | - | switched off on 2026-11-09 (the owner): a service's name comes with the records (`business_service_ref`), its team from the weekly `kb_category` read (next row); `[sources.cmdb_ci_service] enabled = true` brings the read back |
| `hh:08:41`, **once a week** | `kb_category` | `feed_sync` | the knowledge categories, a few dozen rows, from the feed's own position (`refresh_every_hours = 168`; baseline: `servicenow_feed --bootstrap kb_category --since 2000-01-01T00:00Z`) |
| *not read* | `sys_user_group` | - | switched off on 2026-11-07 (the owner): the group names ride the records' own reads (`assignment_group`, and `assignment_group.parent` on a request), see *The group names come with the records*; `[sources.sys_user_group] enabled = true` brings the read back |
| `hh:07:41` | the six `u_*` activity tables | `delta_scan` | the same |
| `hh:07:43` | `sys_attachment` | `files_window_list` | two branches: **all the files of the activities the round pulled** (their ids - only those), and the files changed on the attachment table's own `sys_updated_on` since its position (2026-11-06, see *The files*) |
| *not read* | `sc_item_option_mtom` | - | switched off on 2026-11-07 (the owner): the variables CloudVision uses are asked for **by name** in the request's own read (`variables.requested_cpu`, `requested_ram`, `requested_block_storage`, `requested_object_storage`, `variables.cluster`, `variables.u_project`, `variables.is_an_urgent_production_issue`) - changing a variable moves the request's `sys_updated_on`; `[sources.request_variables] enabled = true` brings the plan back |
| *not read* | `sys_user` | - | switched off on 2026-11-06 (the owner): a person's name and phone are dot-walked in the record's own read (see *People*); `[sources.sys_user] enabled = true` brings the plan back |
| `hh:08:41` | `sys_journal_field` | `feed_sync` | **the demonstration only** (off for the company since 2026-11-19): the journal's own `sys_created_on` (its only clock) since the oldest look, **naming no ticket**; only a ticket never read whole is named (2026-11-06, clock corrected 2026-11-07, see *First response*) |
| `hh:08:41` | `task_sla` | `feed_sync` | `sys_updated_on >= position - overlap` `^ <= T`. **The company:** `^ slaIN<the four ids> ^ stage=completed`, and the read is **not sent while no ticket moved** (*First response of every ticket*) |

* **The window is the hour and the overlap.** `position - overlap` is the closed second of the previous
  round less `SERVICENOW_SYNC_OVERLAP_SECONDS` (300): a round at `02:06:11` UTC asks for
  `01:01:09 .. 02:06:11` - 65 minutes, which on Israel's clock (UTC+2 in winter, UTC+3 in summer) is
  `03:01:09 .. 04:06:11`. After a missed round the window is longer, never shorter: the position does not
  move past what was not read.
* **The time is proved from what the instance answered, not asked again.** `python -m app.jobs
  .servicenow_time_report` prints, for every table, the window of its last request in UTC and in the
  viewers' zone with its width in minutes and a verdict (*the last hour and the overlap* / *longer* /
  *waited* / *shorter* / *no window*), and checks that every row that came back sits inside the window its text
  names (so the instance reads the text as UTC) and that every shown date-time equals its value in the
  configured zone. The doctor has the same two checks (`what window each read asks for`).
  *Waited* (2026-11-07) is a window longer than the hour **on purpose**: a related table whose read the quiet
  rule left out of a round asks the whole gap from its position, and the rule has no longest age, so any width
  is a wait (`servicenow_queries.waiting_bound_minutes`). Only the reads the rule covers are judged that way
  (the related tables, the files list, the journal) - the SLA reads and the record tables are not - so a longer
  window anywhere else is still *longer*: a round was missed, and with the rule off nothing waits.
  A table that is not asked for at all (the group names) has no window and is not in the report.
  *The first read after the first sync* (2026-11-19) is shorter by design: it asks from the general
  sync's hand-over (less the overlap), not from an hour ago, so a window shorter than the rule whose start
  is at or before the hand-over is said to be that (`after_handover`) and is not a warning
  (`time_evidence.judge_window(low=, handover_at=)`); a short window that starts later is still a second
  round in the hour.
* **After a change of the overlap, restart the scheduler**: it reads the setting at start, and until then
  the doctor says the windows are shorter than the rule (the first round after the restart is the first
  with 65 minutes).
* **The one read that is not a window: the files list (`sys_attachment`).** It lists *every* file of the
  activities from last week to next month, once an hour, because a complete list is the only way to see a
  file somebody **deleted** (a window shows what changed, and a deleted row is not in it). Windowing it
  (new and changed files by `sys_updated_on`, plus one complete list a day for the deletions) is possible
  and was **not** done: it changes how soon the coordination page learns that a file is gone, which is the
  owner's to choose.
* **Measured cost.** Round of `04:06` Israel, 2026-11-03: 17 GETs, 3.7 s of request time in all (0.23-0.7 s
  each; the three-branch `sc_item_option_mtom` is the slowest), 15 answered `{"result": []}`; the busiest
  answer was 9 incidents, 26.9 KB, of which the reference `link` texts are 3.4 KB (12.5 %). `sysparm_
  exclude_reference_link=true` would save that and nothing else, changes the shape of every reference and
  could not be proved against the instance without an extra request: not used. The client already sends
  `Accept-Encoding: gzip`.

## 3. Who reads which table (one owner each)

A source table has exactly one reader, and **the registry says which** (`config/servicenow_schema.toml`,
`managed_by = "registry" | "plan" | "code"`). Nothing is staged for another job to join: the local steps
read only what a plan stored in its own table.

| Table | Owner | Position | What is kept | Consumers |
|---|---|---|---|---|
| `change_request`, `incident`, `problem`, `sc_req_item` | mirror cycle (every round) | `(sys_updated_on, sys_id)` | the mirror's typed columns, plus the registry's `attributes` JSONB on incident / problem / request | dashboards, search, ChangeForge, the assistant |
| `cmdb_ci_service` | **nobody reads it from the instance** since 2026-11-09; the record-facts step `service_names` fills it (no request) | - | the service's name and its team | the knowledge graph, the assistant, the coordination record |
| `kb_category` | the source round (generic window plan, **weekly**) | `(sys_updated_on, sys_id)` | staged rows in `servicenow_feed_rows` (label, parent) | `service_names` |
| `sys_user_group` | **nobody reads it from the instance** since 2026-11-07; the record-facts step `team_names` fills it from the records (no request) | - | the group's name and parent | every team name on the dashboards, the search and the assistant |
| the six `u_*` activity tables, `sys_attachment` | activity-children job (one claimed request per stream, and one for the files list, per slot; a changed row is applied from that request) | `(sys_updated_on, sys_id)` | the sections' columns, file metadata | the coordination record |
| `sc_item_option_mtom` | **nobody - not read** since 2026-11-07 (the variables plan below is switched off; the budget answers ride the `sc_req_item` read) | - | - (`request_variables` keeps its old rows, unused) | - |
| `sys_user` | **people plan** (only the users the local records name) | the user's own check (`checked_through`), per user | name and phone in **`servicenow_users`** | the record dialogs |
| `sys_journal_field` (`element=comments`) of **Urgent tickets with no answer yet** | **first-response plan** (the demonstration only since 2026-11-19) | none: the cohort comes from the mirror | the *result* in `incident_first_responses`; the entries are kept in memory and forgotten | first-response chart |
| `task_sla`, completed rows of the four Priority definitions (**the company**) | **first-answer SLA plan** (`SlaResponsePlan`) | `sys_updated_on`; the first sync reads by `sys_created_on` | **one row per ticket** in `incident_sla_responses` (the key and three moments); the SLA rows are judged in memory and forgotten | first-response chart and record dialog, every priority |
| `task_sla`, `contract_sla` | generic window plan | `sys_updated_on` | `servicenow_feed_rows` | False Urgent - **off**, see below |
| `sc_item_option`, `item_option_new` | **nobody - not read** | - | - | - |

**Which table hangs on which (2026-11-07).** A read *hangs on* another when it is sent because of it, or can be
left unsent because of it. The window of the last requests (the mark beside the ServiceNow link, "ServiceNow
queries") draws it: a **family** at a time, each in one colour, the parent first, what hangs on it indented under
it and saying what it hangs on, and what the last round decided about the read (sent, skipped, and why). The map
is `servicenow_queries.dependency_of` / `lineage_of`, one place, pinned by tests:

| Family | Parent | Hangs on it |
|---|---|---|
| activities (blue) | `change_request` | the six related `u_*` tables (every `u_*` table the activity cycle reads), `sys_attachment` (the files list) |
| tickets (orange) | `incident` | `sys_journal_field` (the journal of Urgent tickets with no answer; the demonstration's), `task_sla` (the company's first answers; the staged feed with `contract_sla` under it is off for the company) |
| faults (violet) | `problem` | nothing |
| requests (teal) | `sc_req_item` | `sc_item_option_mtom` (off since 2026-11-07) |
| name dictionaries (slate) | `sys_user_group` and `cmdb_ci_service` (both built from the records, no request), `kb_category` (weekly) | they hang on nothing; the others use their names |

The request-variables answer and question arrive through dot-walking of one request, so there is no local
copy of `sc_item_option` (hundreds of thousands of rows) or of `item_option_new`. There is no `sys_user`
mirror either: the people plan (section 4) reads only the users the local records name, four fields each.
The request item's own read also carries **one** variable by dot-walking (`variables.is_an_urgent_production_issue`,
the Impact); every other variable comes from the variables plan, not from the `sc_req_item` request.

### What changed in the code, and what it replaced

**The real cause of the extra requests.** Before (measured from the live scheduler log, 33 cycles): the
12 mirror and children delta tables already cost one request per cycle, but the record-facts job asked for
`task_sla` up to **50** times in one run, `sc_item_option_mtom` up to **37**, `sc_item_option` up to **34**,
`sys_user` and `sys_journal_field` **12** each. These were not retries or a second process: they were
**`sys_id IN (...)` lists of 50 tickets per request**, one run paging through its candidates - the cost
grows with the number of tickets, not with the number of tables.

After: each table is one request per slot, no `IN` list over tickets, no per-record lookup. The two
tables that used to be staged and joined locally (`sc_item_option`, `item_option_new`) are not read at
all; the journal is read once per round for the one cohort that needs it; and the SLA pull is off.

## 4. The plans: positions, baselines, and what "covered" means

### Request variables BY NAME (since 2026-11-07)

The owner's decision: the variables CloudVision uses are fields of the **one `sc_req_item` request**, named
`variables.<name>`, and nothing else is asked about a form. The registry's `request_item` source declares them:

| Request field | Kept as | Read by |
|---|---|---|
| `variables.requested_cpu`, `variables.requested_ram`, `variables.requested_block_storage`, `variables.requested_object_storage` | the text it arrived as, under `sc_req_item.attributes` (`requested_cpu` ...) | the record-facts step `request_variables` (`app/services/record_facts/request_variables.py`) -> `request_item_variables` (CPU / memory in GB, storage in TB; GiB is converted exactly) -> the Requests dashboard's four resource panels and the dialog |
| `variables.u_project` (a Reference variable) | the typed columns `u_project` (identity) and `u_project_name` (display text), from one two-sided answer | the dashboards' project grouping, the dialog |
| `variables.cluster` | the typed column `cluster` (display text) | the Requests page filter / column, the dialog |
| `variables.is_an_urgent_production_issue` | the typed column `urgent_production_issue_raw` | the Requests dashboard's Impact |

A request's **person** is the request's own column `u_requested_for` (not a variable): `u_requested_for`,
`u_requested_for.name`, `u_requested_for.mobile_phone` (registry binding `request_requester`).

A request's **group parent** is walked in the same read: `assignment_group.parent` (registry field `group_parent`,
`{value, label}` under `sc_req_item.attributes`, 2026-11-07). The Requests page tells supporters (the request's
group sits directly under `SUPPORT_PARENT_GROUP_NAME`) from customers (any other group, with or without a parent)
by it - `request_items.requester_filter` - so the group table is not needed for that (and, since the same day, is not
asked for at all). A group
with no parent is stored as `null` (a customer's team); a request not read since the field was added has no
`group_parent` key and is in neither kind, only in "all". A group moved under another parent is seen on the
requests that change after the move, or by `initial_servicenow_import --confirm --refresh-existing --table
sc_req_item`; the old mirror saw it at once for every request.

* **Why one request is enough.** A change to a variable of a request moves that request's `sys_updated_on` on the
  instance (the owner checked it), so the request's own window sees it. There is no second table to read and
  no second clock: an hour is one GET fewer.
* **Not returned is not cleared.** A catalogue item that has no such variable returns nothing for it, and the
  stored answer is left alone; a variable returned empty clears it (the key is carried as `null`).
* **A new name** is a registry field (`store = "attributes"`, source `variables.<name>`) and a line in
  `config/request_form_variables.toml` saying which fact it feeds; a test keeps the two files in step. A re-read
  (`initial_servicenow_import --confirm --refresh-existing --table sc_req_item`) fills it for history, and the
  facts step decides the request again because its attributes now carry a name it was not decided with.
* **The old plan** (below) is switched off. Its code, its tests and `request_variables` stay for an instance
  that wants every answer of a form listed; with it off the dialog lists none and says nothing about coverage.

#### The old variables plan (`sc_item_option_mtom`) - switched off

One request with the dot-walked fields, kept as one row per ownership in `request_variables`:

```text
sys_id, sys_created_on, sys_updated_on                          the ownership row
request_item                                                    which request
sc_item_option, .sys_created_on, .sys_updated_on, .value        the answer and its clock
sc_item_option.item_option_new, .name                           the question
```

* **Three clocks, one window.** An answer changes on `sc_item_option` (the ownership row does not move);
  a form is re-linked on the ownership row (the answer does not move); a question is renamed, re-ordered
  or retyped on `item_option_new` (neither of the others moves). The window asks for rows where *any*
  moved: three branches of one `^NQ` query, each with the whole scope and bounded above by `T`. The
  three clocks have **separate positions** (the answer's and the ownership's are also stored apart).
  `source_oldest_updated_on` (their minimum, a generated column) is a figure for a person to read; it is
  **never a position to resume from**.
* **Which requests.** From the baseline on: `request_item.sys_created_on >= baseline`. A historical read
  is chosen by an operator, never by a schedule.
* **Which questions (the owner's contract, 2026-10-19).** Only the questions whose text starts
  `Additional Amount of` - the four budget questions of "Increase Your Budget" (CPU (Limits), RAM (GiB),
  Block Storage (GiB), Object Storage (GiB)) - and, when the profile binds a catalogue item
  (`budget_catalog_item`, a sys_id local to the instance, never copied from the demonstration), only that
  item. Both conditions are on **both** `^NQ` branches. The technical names the dashboards read them by
  are in `config/request_form_variables.toml`, with the unit a bare number is in (`[units]`: GiB). A GiB is
  not a GB: `526` GiB of RAM is 564.788 GB, a storage answer of `1070` GiB is 1.149 TB; an answer that carries
  its own unit keeps it; `0` and `0.0` are answers. The old `sc_req_item` columns `u_cpu`, `u_memory`,
  `u_object`, `u_block` are not the source any more; where a row still holds one it wins over the form
  (a legacy of the demonstration) - the company has only the form.
* **A question renamed or re-ordered with no answer touched** is read through its own clock: its rows
  come back and the label, order and type are refreshed. A database that predates that clock starts it
  from the oldest position the plan had already vouched for, never from before. A question that *leaves*
  the prefix is not deleted (nothing is); its stored rows stay until an answer moves.
* **What is stored.** A variable with content; an empty one only if it is already known (so a cleared answer
  disappears from the dialog). `0`, `false` and `"0"` are answers. A variable whose name says it is a
  secret is masked; technical payloads the registry names (`d_metadata`) are not even asked for.
* **The ownership row is the relationship.** When it is re-linked to another answer, the newer ownership
  wins even if the new answer was last touched long ago; an answer's own clock only orders *that*
  answer. A copy older than what is stored (an older ownership, or an older copy of the same answer) is
  **discarded and counted** (`discarded` on the run), not reported as a write.
* **Derived facts follow the projection.** The urgent flag, project and resources
  (`request_item_variables`) are rebuilt when a request's *set of variable names* changes - a variable
  renamed on the instance, or an ownership re-linked to another request, which leaves the old request with
  no newer row at all. A name the last decision took from the projection and that is no longer in it is
  removed (`projection_names`); a fact that came from the title, the description or from before the
  baseline was never projection-owned and stays.
* **What the dialog says when the form was not read.** An empty "form fields" section means either that the
  request has no answers or that nobody read its form. The request dialog carries `variables_coverage`:
  `covered` (an empty form really is empty), `off`, `no_baseline`, `before_baseline`, `not_read_yet`,
  `blocked` (the last attempt did not complete). Anything but `covered` is said in words under the form.

### The group names come with the records; the catalogue is read weekly (since 2026-11-07)

The owner cancelled two reads that only fill a dictionary.

* **`sys_user_group` is not read** (`[sources.sys_user_group] enabled = false`,
  `derived_from = ["incident", "problem", "sc_req_item"]`). Every record names its group with its identity *and*
  its display name in the same answer: the identity is `assignment_group`, the pair is kept as
  `attributes.assignment_group_ref = {value, label}` on the incident, the problem and the request, and a request
  also walks `assignment_group.parent` (`attributes.group_parent`). The record-facts step **`team_names`**
  (`app/services/record_facts/team_names.py`; `refresh_record_facts --only team_names`; it reads PostgreSQL and
  writes PostgreSQL, **no request**) turns those into the `sys_user_group` rows that the dashboards, the search
  and the assistant already read: one row per group a record names, with the name from the newest record that
  carries it; a request's group with its parent; and a row for each parent a request names. It never writes an
  empty name, never forgets a group no record mentions (the rows the old mirror left stay until a record says
  otherwise), and a second pass with nothing new writes nothing. The Change table stores its team as the display
  name already and gives no identity, so it adds nothing. A group that no record names is not in the dictionary
  (the old mirror listed every group of the instance); no page needed it - a record cannot point at a group it
  does not name. A group renamed on the instance shows with the next record that carries the new name;
  `initial_servicenow_import --confirm --refresh-existing --table <incident|problem|sc_req_item>` and then
  `refresh_record_facts --only team_names` bring every record up to date at once.
* **Services without the catalogue (2026-11-09).** Of a service only its name and its team are wanted. The name
  comes with the records: `business_service` is asked for as `attributes.business_service_ref = {value, label}` on
  the incident, the problem and the request (the change stores the name already). The team is, in the company,
  **not a field of the service**: it is the *parent* of the service's knowledge category (the service `Object
  Storage` is a category under the category `Storage`; `Storage` is the team). It cannot be dot-walked from a
  record (a knowledge category refers to the service, not the other way round), so it comes from one small read a
  week of `kb_category` (a generic window plan, staged into `servicenow_feed_rows`, `refresh_every_hours = 168`;
  the feed plan honours the rhythm on the schedule only, so `servicenow_feed --once` reads it whenever it is run).
  The record-facts step **`service_names`** (`app/services/record_facts/service_names.py`; `refresh_record_facts
  --only service_names`; no request) turns both into the `cmdb_ci_service` rows every page reads: a row under the
  record's own identity with the name and, when a category of that name sits under a team (a top-level category,
  whose parent is a knowledge base), the team; a service no record names yet still becomes a row under its
  category's identity, and moves to the record's identity when a record names it (left, with its own row for the
  record, if something already hangs on it). A row the old catalogue left is matched by name and gets its team; a
  team is never emptied and nothing is deleted. A first read needs a baseline: `servicenow_feed --bootstrap
  kb_category --since 2000-01-01T00:00Z` (no request). **Not measured on the company:** that the integration user
  may read `kb_category`, and that the category carries the service's name; the PDI is shaped like the company's by
  a script (see the phase notes). The assistant opens every answer about a service with *"הצוות X אחראי על שירות
  ה-Y"* and one short sentence; a question that asks for an explanation or for how the service is used adds lines
  after the same opening.
* **The doctor watches the two things nothing else reports** (`python -m app.jobs.cloudvision_doctor`, group
  `names`, no request): *team names* says how many records carry their group's name (`WARN` when none does -
  they were read before the field existed - with the two commands above), and *customers and supporters* says
  how many requests carry a group parent. A `WARN` there when requests carry the key but **none** has a parent
  means the integration user may not read `assignment_group.parent`: every request would be called a customer's.
  The company instance is not measured for this yet.
* **To bring either back**: `enabled = true` on the group source, or delete `refresh_every_hours` on the
  catalogue. No code changes.

### People (`sys_user`)

> **Not read since 2026-11-06 (the owner's decision).** The record carries its person: the incident's
> read asks `caller_id.name` and `caller_id.mobile_phone`, a request's asks `variables.requested_for.name`
> and `.mobile_phone`, an activity's participants arrive with the `u_user` display name and the row's own
> `u_number_mobile` - all in the one read the record's table already gets. That snapshot **is** the
> contact in the dialogs (`contacts.contact`, `people_read` off): shown as the record's own copy, true as
> of the record's last update, never "pending". The price is that a phone changed in ServiceNow while the
> ticket did not is shown at the ticket's next update. An old row of `servicenow_users` is not looked at.
> The window of the "GET requests" screen no longer lists `sys_user` (a table the registry switched off
> is not part of the pull). What follows describes the plan, which
> `[sources.sys_user] enabled = true` brings back (for an instance whose account may not dot-walk
> `sys_user` fields).

A phone that travels with an incident or a request is a snapshot of the moment that record was read: a
user whose phone changes while their tickets do not is never sent again. The people plan keeps a name
and a phone per user with a clock of their own, **without mirroring `sys_user`**:

* **What is asked.** `sys_id,name,mobile_phone,sys_updated_on` of the users the local records name (an
  incident's caller, a request's requester - the registry attribute `requester_id` or the PDI's
  `requested_for` - and an activity's participants), in the round's **one** request. Nobody named means
  **no request and no slot spent**.
* **Two branches of one query, and no list of every user (2026-11-06).** `refresh`:
  `sys_updated_on >= <the oldest check - overlap> ^ <= T` - every user ServiceNow edited since, **naming
  nobody**; the plan keeps only the ones a local record points at, so the address does not grow with the
  number of people the system knows. `resolve`: the users never read, by identity and with no clock
  (their own edit may be years old), at most `max_pending` (registry) - the only ids in the address. A user
  the instance does not return is kept as `not_found` and asked about again only after
  `retry_not_found_days`.
* **The user's own clock** is `checked_through`. A known user the window covered and did not return
  (unchanged) is confirmed through `T`; the window starts at the oldest check among the known users. A
  known user last checked longer ago than `window_max_hours` (registry, 72) is resolved by id again
  instead of widening the window for everybody.
* **A phone** is a string (a leading zero or `+` kept). Returned empty, it is cleared and nothing older
  stands in its place; not returned at all (access rules may omit it), the stored one stands.
* **What the dialog shows** (`contacts`): the person's own row first; the record's snapshot only while the
  person is not read yet, was not found, or the source gave no phone - marked as a snapshot with when it was
  true; "no contact defined" when the record names nobody (no one is picked to fill the place); two people
  with one name stay two people.
* **Budget.** This is a table of its own in the round, with its own claim: the demonstration's 13 requests
  an hour become 14 (and one more again when the variables plan has a baseline). Nothing is asked in a
  round in which no record names a user. Switch it off with `[sources.sys_user] enabled = false`.

### First response of every ticket (the company, 2026-11-19)

The company has no `incident.u_first_response_at`, and its journal cannot tell a person from a bot or
from the customer. What it has is `task_sla`: each priority has an SLA definition (`Priority Low`,
`Priority Moderate`, `Priority High - Iron Swords`, `Priority Critical - Iron Swords`) whose row **starts**
when a ticket opens - or when the customer answers - and **stops** when the support team moves the ticket
on (`Pending`, `On Hold`, resolved). The end of a ticket's **first** cycle is its first answer
(`app/services/sync/sla_response.py`).

* **One value per ticket, nothing else kept.** A ticket has about four rows (67,280 for 17,631 tickets in
  twelve months). Each is read, judged in memory and forgotten; `incident_sla_responses` keeps the ticket,
  when its first cycle began, when it ended and the newest row's `sys_updated_on` - 88 bytes a row,
  measured **2.9 MB for 17,631 tickets** with the key's index (the staged design would have cost about
  112 MB).
* **The request** is `slaIN<the four ids>^stage=completed` on the instance's own `sys_updated_on` window,
  **no ticket named** and no `sysparm_limit`, in the one request of the round. A row completes by being
  updated, so the window brings it; a running row is not asked for (the SLA engine rewrites it all day).
  The four ids are `FIRST_RESPONSE_SLA_SYS_IDS` (one per definition, per instance); **with none written the
  read is not built at all**, because it would ask for every SLA of the instance. The rows come back with
  their definition and an answer that holds another one is **refused whole** (the instance did not apply
  the condition), like the staged SLA feed's.
* **The rule.** A *cycle* is the rows that start in the same second or overlap in time. Changing a ticket's
  priority stops the old definition on the spot (not an answer) and starts the new one **from the opening**:
  the two overlap and the answer is the end of the later one (INC0084455: `Priority High` stopped at
  14:10:09, `Priority Low` ran from the same start to 14:15:32). A row that starts after the cycle's end is
  a later cycle - the customer answered again - and is ignored; a row that ended before the stored cycle
  began is an earlier cycle and replaces it (pages may come in another order than time). The result does not
  depend on the order the rows arrive in; the tests run every order of the owner's own seven tickets.
* **The first cycle must have been seen.** The readers use a stored answer only when its cycle began within
  a day of the ticket's `opened_at` (`SLA_FIRST_CYCLE_MAX_LAG`): a ticket opened before the first sync's
  window and woken since would otherwise be answered by one of its later cycles. It is then *not measured*.
* **No foreign key.** The SLA read and the ticket read are separate jobs (the round runs 150 seconds behind
  the mirror), so an answer may arrive before its ticket; it waits.
* **The read waits while no ticket moved** (the owner's rule, 2026-11-07): an SLA row completes because its
  ticket changed, and a changed ticket moves its own `sys_updated_on`. No ticket of the mirror moved since
  the SLA read's position (less the overlap) means no request - never a skip of the data, only a wait: the
  next read asks for everything since the position. The first read, a read after a failed one and a
  person's own run are always sent. `DEPENDENT_QUIET_ENABLED=false` asks every hour.
* **The first sync** reads the same rows by `sys_created_on` over twelve months (68 requests of 1000 for the
  owner's 67,280) after the incident table, judges each page the same way and hands the hourly read its
  position at the anchor. `servicenow_general_sync --dry-run` prints the exact address.
* **What the run says.** `sync_runs.extra` of the `task_sla` run (and the table's record in the general
  sync) carries `rows`, `incidents`, `stored`, `opened`, `extended`, `repeated`, `later_cycle`,
  `replaced_earlier`, `multi_definition_cycles` and `skipped_invalid`; `cloudvision_doctor` prints the
  last. `multi_definition_cycles` is how many tickets had their priority changed; `later_cycle` is the
  rows ignored. The doctor also **warns when the first sync read no row at all** (twelve months of
  tickets have completed SLA rows, so none means the four sys_ids or the instance's stage value for a
  completed SLA - the request asks for `stage=completed` - are not what the instance has).
* **The demonstration, once its ids are named.** `[sources.sla_response]` lists `company` and `pdi_demo`: the
  demonstration instance has the same four definitions (a Scripts - Background script makes them there, with
  fixed sys_ids) and reads them as the company does when `FIRST_RESPONSE_SLA_SYS_IDS` is written in its `.env`.
  Then the journal read is not built, and the card's own staged feed of the same table is not built beside it
  (one owner per table): **one request serves both** (`sla_response.combined`). It names the four definitions
  and the card's (`FALSE_URGENT_SLA_SYS_ID`, the demonstration's is "Priority Critical - Iron Swords" since
  2026-11-19), asks no stage and is not held back by the quiet rule (a new SLA row does not move its ticket,
  and the card needs it); a completed row of the four is judged into a first answer, a row of the card's
  definition is staged for the card whatever its stage, and a cancelled row is neither an answer nor lost to
  the card. With no ids written the demonstration keeps the journal and the staged feed, as before. The
  company has no such card (its `task_sla` source is off): its request stays the completed rows of the four.
* **Time.** The answer is wall-clock elapsed time from the opening, as the dashboards always counted it;
  the SLA's own *business* elapsed time is not read.

### First response of an Urgent ticket (the demonstration)

The instance's own `incident.u_first_response_at` still wins, wherever the mirror has it. For **Urgent
tickets still without an answer**, one request reads their `comments` journal, finds the earliest entry
written after the ticket opened by someone who is neither the caller nor a registry-listed automation
author, stores only that result (`incident_first_responses`: the moment, the author, the evidence level,
the rule version, the coverage) and forgets the entries. A ticket that is not Urgent and has no
`u_first_response_at` has **no measurement** - the chart says how many were measured out of how many.

* More Urgent tickets **needing their whole journal read** than `cohort_max_ids` (registry) wait for the
  next round; they are never split into a second request. (A ticket read before is covered by the journal's
  window and takes no place in the address, however many there are.) **They are taken fairly**:
  never-looked-at tickets first, then the ones looked at least
  recently, newest first among equals - newest-first alone would name the same tickets every hour for as
  long as they stayed unanswered, and the rest would wait for ever.
* A ticket whose caller's user name has not arrived yet is left out (`pending_caller`) rather than decided
  on a guess.
* **A window, not the whole journal, after the first look (2026-11-03).** The owner's rule is that every
  table is read for what changed in the last hour and 5 minutes. A ticket whose journal was read whole
  and trusted, with nobody having answered, is asked only for the entries written since that look
  (`sys_created_on >= its last look - overlap ^ <= T`); the first look at a ticket, and any ticket whose
  stored result cannot be vouched for, read the whole journal once, as before. The request is one GET
  with up to two `^NQ` branches (the registry's scope on both), and with every ticket new it is the single
  branch it always was. The oldest look among the tickets read before is the window's floor.
  **Since 2026-11-06 that window names no ticket**: it is the journal's own clock, every comment written
  since the floor whichever ticket it belongs to, and the plan keeps the ones of the cohort; the ids are
  written only for tickets that need their journal read whole (never read, or last looked at longer ago than
  `window_max_hours`, 48). The window is never wider than that, so a long silence cannot make one answer
  hold more than the instance's page.
  First-response semantics are unchanged: everything before a look was seen and was not an answer.
* **The journal's clock is `sys_created_on`, and it was not applied before 2026-11-07.** `sys_journal_field`
  has no `sys_updated_on` (an entry is written once, never edited): its columns are `sys_id`, `element`,
  `element_id`, `name`, `value`, `sys_created_by`, `sys_created_on`. ServiceNow does **not** refuse a
  condition on a column a table lacks - it ignores it - so from 2026-11-06 the window (written on
  `sys_updated_on`) returned the **whole comment journal of every incident, every hour**. Measured on the
  demonstration instance on 2026-11-07 with read-only GETs: `sys_updated_on>=2099-01-01` returned all 58
  entries, `sys_created_on>=2099-01-01` none; the runs of the plan received 58 rows each hour for a cohort of
  22 tickets. On a real journal that is the largest table the sync touches, and an answer past the page would
  have blocked the plan. Now the window is `sys_created_on`, so an hour brings the entries of that hour
  (plus the overlap) and nothing else; once a ticket has its first answer it leaves the check and its later
  messages are never stored. Every other table the sync reads was probed the same way: a future bound
  returns 0 rows on all of them (`incident`, `problem`, `sc_req_item`, `change_request`, `cmdb_ci_service`,
  `sys_user_group`, `sys_attachment`, `task_sla`, `contract_sla`, `u_risk_management`,
  `u_list_activity_promotions`). The wire rules (`request_rules`) know `sys_created_on` as a window clock
  (both ends required), the time report and the doctor read the journal's window on it, and the tests'
  mock instance ignores a condition on a column the journal lacks, as ServiceNow does
  (`tests/schema/plan_instance.py: REAL_COLUMNS`).
* The earlier local journal table is gone; nothing replaces it with a full copy.
* **What may be counted.** A stored result is counted as a first answer only if it carries the plan's
  current evidence level and rule version and full coverage (`first_response_evidence.verified_columns`).
  A result without them - written before they were kept - or under another rule is a *candidate*: it is not
  in any average, the chart says how many such tickets there are (`unverified_journal`, part of "not
  measured"), and the ticket is read again, so the next result replaces it whatever it finds.
* **What is still only a candidate rule.** "Somebody other than the caller, not an automation author" does
  not establish that the author belongs to the support team; no user or group-membership table is read, and
  the business definition of a responder is still to be given. The evidence label says exactly what is
  checked (`journal_comments_by_other_than_caller`); do not read the chart as "answered by the team".

### SLA pulls (`task_sla`, `contract_sla`) - off

The owner cancelled these pulls, and the registry keeps them `enabled = false`. **The False Urgent card
depends on them**: until they are read it says `sla_source_off` and shows no figure, instead of one that
might be about the wrong population. This is reported, not undone.

**The definitions table is not read when its id is given.** The demonstration profile reads `task_sla`
(the SLAs the tickets carry) and, to know the wanted definition, `contract_sla`. With
`FALSE_URGENT_SLA_SYS_ID` set, the definition is known by its id and its name is `FALSE_URGENT_SLA_NAME`,
so the round does not build the `contract_sla` plan at all (`build_round_service`) and `sla_matches`
writes that one definition into `sla_definitions` from the settings. That is one request an hour less
for a table that answers "nothing changed" almost every time, and the step no longer needs a
`contract_sla` baseline. Without the id the old behaviour stays (the definitions are read by name). The
id is per instance: the demonstration instance's `Priority Critical - Iron Swords` is
`9dff9923c3bb8f94d3819a2ed4013180`; the company's instances each have their own.

### The two SLA definitions (2026-11-10, the owner)

An incident gets exactly **one** SLA definition when it is first opened: an incident opened as **Urgent**
gets `Priority Critical - Iron Swords` (the definition that watches what later turns out to be a false
Urgent); one opened as High, Normal or Low gets `Resolved Incident`. The `task_sla` request therefore carries
one more condition than the window: **the rows of those two definitions, and no other SLA of the instance**
(`app/services/sync/sla_scope.py`, on both branches of the `^NQ` union):

| Ids written | The condition the request carries |
|---|---|
| both `FALSE_URGENT_SLA_SYS_ID` and `RESOLVED_INCIDENT_SLA_SYS_ID` | `slaIN<id>,<id>` |
| one of them | `sla=<id>^ORsla.name=<the other's name>` |
| neither | `sla.name=<name>^ORsla.name=<name>` |

`^OR` binds to the one condition before it (`a^b^ORc` is `a AND (b OR c)`), so the window in front of the scope
holds; the three forms were probed on the demonstration instance (`IN` and `^OR` give the same rows inside a
narrow window). **Write both ids.** An id is exact and the same on every instance that has it; a name can be
edited or shared, and a dot-walked condition (`sla.name`) depends on the integration user being allowed to
read the definition table. The setting names are the owner's global variables, `.env`:

```dotenv
FALSE_URGENT_SLA_SYS_ID=<the sys_id of "Priority Critical - Iron Swords" on this instance>
RESOLVED_INCIDENT_SLA_SYS_ID=<the sys_id of "Resolved Incident" on this instance>
```

A value that is not 32 hexadecimal characters, or the same id twice, stops the start (a typo would not fail
anywhere else: the request would come back empty every hour). The names (`FALSE_URGENT_SLA_NAME`,
`RESOLVED_INCIDENT_SLA_NAME`) are labels and the fallback condition.

**Checked on the way back.** An instance that does not apply a condition answers with the whole table. With
both ids known, an answer that holds a row of a third definition is **refused whole**
(`capability_missing`: nothing is written, the position does not move) instead of being stored as the
narrowed one. The same check guards the general sync.

**What it costs.** The two definitions together are about one row per incident (20,000 `task_sla` rows at the
owner's 17,000 incidents), so the narrowed pull is the whole table and nothing else: one request an hour,
about 1.7 KB of database a row (`servicenow_feed_rows` and `incident_slas`), 33 MB for the 20,000 rows.
`Resolved Incident` adds the 17,000-odd non-Urgent incidents' rows and **nothing to the memory or the
processor** worth naming; the Urgent definition alone is a tenth of that. The ids of the two definitions are
written into `sla_definitions` from the settings, so `contract_sla` is still never read when
`FALSE_URGENT_SLA_SYS_ID` is given.

### Baselines

A plan that reads by time has no baseline until one is written. Of the plans above only the request
variables (and the two SLA tables, when switched on) take one. `python -m app.jobs.servicenow_feed
--bootstrap` writes it, makes **no request**, and says which kind it is:

```bash
cd backend
python -m app.jobs.servicenow_feed --status
# only new requests matter; the history is NOT covered:
python -m app.jobs.servicenow_feed --bootstrap sc_item_option_mtom --from-now
# or: start somewhere, in the first round's one request (blocked if that is more than one answer holds)
python -m app.jobs.servicenow_feed --bootstrap sc_item_option_mtom --since 2026-10-01T00:00:00+00:00
python -m app.jobs.servicenow_feed --once        # one round now (manual context, same lock, same slot)
```

A baseline is not moved once it exists. Until a plan has one, its step reports `disabled` with
`feed_baseline_missing`, writes nothing, and asks ServiceNow nothing.

## 5. Failures

| Situation | What happens |
|---|---|
| timeout, 5xx, 429, connection error, 401 | the table fails, **no second request**, the rest of the round is skipped untouched (no sleeping, no queue); the next slot retries from the same position and takes the whole gap |
| 403 on one table | that table fails (`servicenow_forbidden`); the others carry on |
| invalid JSON or a payload that is not the shape asked for | `capability_missing` / failure; the position stays |
| database error while writing | rolled back: no rows, no position; the next slot reads the window again |
| answer that may be cut off | `blocked_capacity`; nothing written; position kept |
| process killed between the request and the commit | nothing was written; the claim stays `attempting`, and in strict mode the table is not asked again until the **next slot**, which takes the whole gap |
| another round holds the lock | this round does nothing and makes no request |
| the table was already requested in this slot | `slot_claimed`: not an error, the round that holds the claim covers it |

A round with some tables not advanced is `partial`, never `succeeded`. The False Urgent card and
`record_fact_steps` carry the reason (`servicenow_unavailable`, `servicenow_forbidden`,
`feed_blocked_capacity`, `feed_failed`, `sla_source_off`).

### 5.1 When the system was down (the owner's rule, 2026-11-07)

The rule is: **say it, wait for the next hour on the grid, and read from where it stopped.**

* **It says so, on every page.** `GET /api/sync/health` (`app/services/sync/health.py`) answers from what is
  stored - `sync_state` and `sync_runs` - and asks nobody, so it works when the instance or the scheduler is
  what is down. It is `ok` while every source's last success is within `SERVICENOW_SYNC_DELAYED_AFTER_MINUTES`
  (90), `delayed` after that (one round was missed), `out_of_sync` after `SERVICENOW_SYNC_STALE_AFTER_MINUTES`
  (180), `never_synced` before the first success and `not_configured` where there is no ServiceNow. The
  general sync's hand-over of a table counts as a success of it (2026-11-19: until then the page called a
  database whose first sync had just finished "never synchronised" for up to an hour). The
  sources judged are the mirror's tables and the activity cycle (which completes every hour, whatever dependent
  reads it skipped on purpose). The page shows a strip under the header (`SyncBanner`, polled once a minute)
  only while it is not `ok`: since when the data is surely current (the *oldest* last success - one source
  behind is enough), how many rounds did not complete, when the next round runs, **from where it will read**
  (the oldest stored position, never "an hour back from now"), and which sources are behind and why a failed
  run failed. The first round that completes clears it within a minute. Nothing is asked of the person.
* **It does not retry in a burst.** An interval job fires once on the grid (`anchor + k * interval`) after a
  gap - `coalesce=True`, `misfire_grace_time=None` - not once per missed hour; a failed request is not
  repeated; a table is asked once per slot (`servicenow_request_claims`). A start-up (`SERVICENOW_SYNC_RUN_ON_START`)
  is one catch-up round that claims the slot it runs in, and the grid carries on at its next point; a machine
  that slept is woken once (`handle_resume`) and waits for the network before it asks anything.
* **It reads from the last synchronisation, not from "now minus an hour".** Every read is a window from the
  table's stored position to the round's moment (section 2): the position moves only after a complete answer has
  been applied, in the same transaction, and never past what was not read. So one round after a gap of hours
  asks for the whole gap - in one request per table, which is judged complete or blocks the table - and a table
  that failed keeps its position for the next slot. Pinned by `test_a_long_outage_is_covered_in_one_cycle`
  (the mirror), `test_the_next_slot_asks_again_and_takes_the_whole_gap_from_the_cursor` (the related tables),
  `test_a_late_round_asks_for_the_whole_gap` (the files list), `test_the_next_round_takes_the_whole_gap_of_the_table_that_failed`
  (the feeds) and `tests/schema/test_quiet_dependents_db.py` (a stretch of skipped hours, then the gap in one
  read). The one limit is the journal's: a ticket last looked at longer ago than `window_max_hours` (48) is
  read whole again instead of widening the window for everybody.

## 6. The slot: a durable request budget

A *slot* is one turn of the schedule, named by its start on a fixed grid, `anchor + k * interval` in UTC.
The anchor is written once (a row of `sync_state`, source `servicenow_schedule`) and never moves, so
"which slot is this" has the same answer for every worker, restart and manual command.

A table's request in a slot is **claimed before it is sent**: one row of `servicenow_request_claims`,
inserted `ON CONFLICT DO NOTHING`, so exactly one caller wins. That is what stops a second worker that
starts after the first finished, a start-up catch-up inside the same hour, and a manual command run twice
from asking for the same table again. A fresh run id changes nothing: the budget is the slot, not the run.
Statuses: `attempting`, `completed`, `failed`.

**The budget is the instance's table, not the consumer's.** The key is `(source_instance, source_table,
slot_start)`: the physical instance (its host), the table, the slot. The name of whoever claimed it
(`servicenow`, `servicenow_feed`) is attribution only - two consumers of one table share one request, and
a demo instance and the company's have budgets of their own. A claim written before the instance was part
of the key (migration 0046) binds its own slot for whichever instance asks, so a restart on the day of the
upgrade cannot ask again for a table the old code had already claimed.

### 6.1 The dispatch gate: the budget is enforced where the request leaves

A claim is a *reservation*; nothing about it stops code that holds it - or code that never took one - from
sending a second request (a page, a retry, a fill, a manual command). So the transport asks a gate for
**every** GET (`app/services/servicenow/dispatch.py`, `app/services/sync/dispatch_gate.py`) and a request
it does not admit **never leaves** (`ServiceNowDispatchRefused`, with the reason, before any I/O):

| In the gate's mode | A request leaves only if |
|---|---|
| `enforce` (the schedule's start-up and interval runs, and a manual sync, while `SERVICENOW_SYNC_STRICT_SINGLE_REQUEST=true`) | the claim of its table in the slot **it leaves in** is `attempting` and not yet dispatched - and the transport flips it to *dispatched* (`dispatch_count` 0 -> 1) in one atomic `UPDATE` as it leaves. A second request to the table is refused whoever asks: `already_dispatched` |
| `record` (the nightly comparison, a command released with `--unbudgeted`, the manual *tools*, a deployment with the strict mode off) | always - and each request is written down as **unbudgeted** |

Refusals carry their reason: `unreserved` (nobody claimed the table in this slot - including a claim
made at 10:59:58 for a request that leaves at 11:00:02), `already_dispatched`, `claim_closed`,
`unknown_endpoint` (not a table read and not a file), `lease_lost` (below),
`budget_store_unavailable` (a request that cannot be shown to be within the budget does not leave). A file's
bytes (`/api/now/attachment/<id>/file`) are not a table read: they are admitted only for the purpose that
downloads files, bounded by their own settings (round size, bytes and attempts per run), and every one is
recorded (`resource = binary`). Whether the bytes stay is an owner decision.

Every decision - admitted or refused - is a row of **`servicenow_dispatches`**, written in the same
transaction that spends the budget: instance, table (or the file), the slot it *left* in, the execution
(`startup` / `scheduled` / `nightly` / `manual`), its purpose and run, whether it was `budgeted`, whether it
was `admitted`, the refusal, and - when it ended - the status code or the error class. This is what the
traffic report counts (section 10); a claim is what a service *reserved*, never what was sent.

**The last request of each table is kept, address and all** (`servicenow_last_requests`, migration `0054`).
The dispatch row says that a GET left, never what it asked; the address - the window of `sys_updated_on`,
the field list, the page size - is what tells one hour's request from the next, and what an operator needs
to run the same query by hand and see whether the instance answers `{"result": []}`. The gate replaces the
table's row in the transaction that admits the request (a savepoint, so a failure to write it loses that
record and never stops the request), the end of the request fills in the status or the error class, and the
client adds how many rows the answer held. One row per table, so it never grows; only the regular pull is
kept (a tool's read, a request with no purpose and a file's bytes are not). The address is stored as it went
on the wire and shown the way the instance's own transaction log writes it (`>=`, `^`, a space between the
date and the time). It is read by `GET /api/servicenow/queries` and shown in the **ServiceNow queries**
window beside the instance link of the knowledge sources popup, with a copy button; it makes no request.

The same row keeps **the answer** (migration `0055`): the body the instance sent, byte for byte, when it
fits `SERVICENOW_LAST_ANSWER_BYTES` (default 200000 bytes per table; `0` keeps none), else its first records
as valid JSON with the count of those left out. The window's list only says that an output exists; the
**הצג output** button asks for it, one table at a time (`GET /api/servicenow/queries/{table}/output`), so
opening the window never reads the answers. What is kept is the answer to the pull's own request, replaced
by the next one: it holds the records as the instance wrote them (as the mirror tables do), so it is
bounded and can be switched off. A request that ended without an answer keeps none.

`SERVICENOW_DISPATCH_GATE=enforce|record|off` (default `enforce`). `record` and `off` give up the
guarantee on purpose and are said so in the log; the schedule is enforced only while the single-request
mode is on, because only then do services claim.

### 6.2 Manual commands

Every command-line tool enters its ServiceNow context through one door (`app/jobs/manual_context.py`) and
says which kind it is:

* **A sync is on the budget.** `python -m app.jobs.servicenow_sync --once`, `servicenow_feed --once` and
  `refresh_record_facts` claim a table's request like the schedule does, so running one twice, or right
  after the scheduler, asks the instance nothing the second time. There is no "force".
* **A tool is explicitly outside it.** Discovery, the historical import, the cutover and every
  `activity_children_sync` command (including `--cycle`, the children's catch-up) read as they always did
  and are recorded as unbudgeted; the command logs `servicenow_manual_unbudgeted` once. `servicenow_sync
  --unbudgeted` (and `--dry-run`, which asks for a first page the schedule may already have) releases a
  sync from the budget for one catch-up after a long outage, page after page; nothing is silent.

**Running the round now on the 5273 database.** The schedule spends a slot's budget when the slot starts
(`HH:06:11` UTC with the present grid), so a sync run by hand in the rest of that hour asks nothing - the
**ServiceNow queries** window shows when the next round starts. To ask again inside the slot, explicitly:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\rehearsal-sync-now.ps1 -Check       # what would run; contacts nothing
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\rehearsal-sync-now.ps1 -DryRun      # first page of each mirrored table, writes nothing
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\rehearsal-sync-now.ps1 -Unbudgeted  # the sync, outside the budget
```

`-Unbudgeted` runs `servicenow_sync --once --unbudgeted` (the tables the registry reads - five since
2026-11-07, the group names are no longer asked for - from the position each holds) and `activity_children_sync --cycle` (the activities' related tables and the files' list), both
recorded as `manual` and unbudgeted. The feeds (journal, request answers, users, SLAs) have no command
outside the budget and wait for the next slot. The script passes the 5273 settings as process variables
and **refuses the development database**. The address a run like this leaves in the queries window is the
run's own (a page-by-page walk, not the round's single request) and is marked `ידני`; the next scheduled
round replaces it. A UI button for this does not exist and will not: ServiceNow is never read because a
person used the application.

### 6.3 Fencing: a worker that lost its lock cannot go on

The cycles are serialised by PostgreSQL advisory locks, released when the holder's connection ends. A
worker whose connection dropped can go on believing it holds a lock another process now holds. Each lock
therefore has a **fencing token** (`servicenow_fences`): whoever takes the lock increments it and carries
the value through its run, and two places check it *in the transaction that does the work* - the gate (as
it spends the budget: `lease_lost`) and `watermark.set_cursor` (the one place a position is written down,
so the rows a stale worker read roll back with its position: `LeaseLost`). The check is `SELECT ... FOR
SHARE`, so a newer holder's increment waits for the transaction that checked instead of slipping between
the check and its commit.

The promise is **at most one authorised dispatch per (instance, table, slot) and idempotent local
writes** - not exactly-once. A lock lost in the instant between the gate's check and the request leaving
lets that one request leave; it is the request the budget was spent on, so the new holder cannot send
another for that table and slot, the old worker's answer is discarded at its next position write, and the
window stays uncovered until the next slot, which starts from the old position.

### 6.4 The instance the database belongs to

The positions, the mirrored rows and the claims say nothing about which ServiceNow they came from. Point
the application at another instance - the development PDI, then the company's - and the first round would
read the new instance from the old one's positions and write its rows beside the old ones, with no error
anywhere. So the database remembers **one** instance (a row of `sync_state`, source `servicenow_instance`,
the host in `source_table`) and the gate refuses every request to a different one (`instance_mismatch`,
with the instance the database belongs to in the message) until an operator decides:

* `python -m app.jobs.servicenow_instance --status` - which instance is on record, which is configured,
  and whether requests are allowed (exit 1 on a mismatch);
* `python -m app.jobs.servicenow_instance --adopt <host> --confirm` - this database now belongs to `<host>`.
  It changes nothing else: no position and no row moves, so adopting an instance whose data differs from
  what the database holds mixes the two. **Moving from the demonstration to the company means an empty
  database** (the reviewed specification, section 22.3); `--adopt` is for the operator who keeps the
  database and accepts that.

The first request on a database that remembers none adopts the instance it is addressed to (logged:
`servicenow_instance_adopted`) - that is what every existing database already is. Only what *writes* is
held to it; discovery and the source comparison, which only look, may look at another instance.
`SERVICENOW_INSTANCE_GUARD=false` switches the guard off.

## 7. The schema registry and the profile

`config/servicenow_schema.toml` is the one place that says what is read and how it is shown: sources, fields
(type, where stored - a typed column or `attributes` JSONB -, label, whether shown, whether the assistant may
use it), choice lists with Hebrew labels and a severity `rank`, bindings per profile, and `show_when`
conditions as data. `docs/servicenow/FIELD_CATALOG.md` is **generated** from it
(`python -m app.jobs.export_servicenow_schema --write`); a test fails if it drifts.

* **Profile.** `SERVICENOW_SCHEMA_PROFILE` (or, if empty, `DEPLOYMENT_PROFILE`: `company` -> `company`,
  otherwise `pdi_demo`). Everything read under `pdi_demo` is demo data.
* **Add a field.** Add a `[[sources.<source>.fields]]` entry with its `source` (the ServiceNow name or a dot
  path; or a `binding` the profiles resolve), `type`, `store` (`column:<name>` for what is filtered,
  grouped or searched on - this needs a migration for the column - or `attributes`, which needs none), a
  Hebrew `label_he`, `show`/`order`/`group`, and `ai_expose` if the assistant may filter on it. The file is
  read once per process: restart the scheduler and the API (`start-cloudvision.cmd -Restart`) and the next
  round asks for the field in the request the table already gets; the dialog shows it when a record has a
  value. A round that is running never sees an edit.
* **Remove a field.** Delete the entry, or set `fetch = false` (kept, no longer asked for) or list it under
  `[sources.<source>.excluded]` with the reason. A column is never dropped by this.
* **A value its type cannot read does not stop the table.** A registry attribute is optional: when the instance
  sends one in a shape its declared type cannot read (the development PDI keeps `2026-09-02 00:47:50` where
  `problem.u_past_problem_date` is declared a date), that field alone is stored as the text it arrived as,
  flagged `{"value": "...", "quality": "unreadable"}`, and the rest of the record and of the table is stored.
  The dialog says it as plain text, never as a date or a number it is not; the log names the table, the field
  and the declared type once (never the value); `python -m app.jobs.servicenow_metrics` lists, per mirror table
  and attribute, how many rows hold one. A later read of a proper value replaces the flagged one. Before this
  rule one such value failed the whole `problem` read every hour (from 17 October 01:06 UTC) and the mirror
  stood still; a required clock or identity is not an attribute and still fails the table.
* **Wrong or missing name.** A field with no resolved name is catalogued as *not bound* and never requested;
  nothing is filled in its place.
* **A record that omits an added field does not freeze it for the others.** An access rule can make the
  response of one record leave out a field the rest of the page carries. The page is upserted in batches by
  *which* added fields each row omitted, so the rows that carried a new value update it and the row that
  omitted it keeps what it had.
* **What the assistant can ask about (`ai_expose`).** A registry *attribute* is filterable by the assistant
  when it is text, a number, a yes/no or a choice (a choice by its stored value); a value kept as text
  because its type could not read it is never compared as a number or a yes/no. A date, a reference or a
  list kept under `attributes` is not one plain value, and the assistant says it cannot filter by it.
* **What a registry edit does *not* govern yet.** The three mirrors' *attributes* follow the file end to end
  (fetched, stored, shown, filterable, removable with `fetch = false`). The dialog's **core** fields (number,
  name, description, status, impact, team, service, project, times) and the Change, services, groups, children
  and attachments contracts are still code: hiding a core field in the registry does not hide it in the
  dialog. Moving them under the registry's `show` and `ai_expose` is the open part of finding F09.

## 8. What is deliberately not here

* **No deletion sync.** Nothing deletes a local row because a delta did not mention it, and no plan reads
  deletions. The activity children's nightly inventory is off by default
  (`ACTIVITY_CHILDREN_NIGHTLY_RECONCILE_ENABLED=false`).
* **No backfill, no cursor reset.** Existing positions are untouched; migrations only add (and, in 0044,
  remove local copies of tables that are no longer read).
* **No per-record lookups**: no count query, no `sys_id` lookup, no per-user or per-ticket read, no `IN`
  list of records.
* **No attachment bytes** are fetched by a plan.
* **No seed script.** Nothing here invents rows to make a page look full.

## 9. Enabling, moving over, rolling back

Migrations (all additive except the cleanup of 0044):

| Revision | Adds / removes | Rollback |
|---|---|---|
| `0042_servicenow_feeds` | `servicenow_feed_rows`, `servicenow_feed_baselines`, `sync_runs.run_type = feed_sync` | drops those two tables and narrows the check |
| `0043_registry_variables_claims` | `attributes` (JSONB) on incident / problem / sc_req_item; typed `incident.category`, `incident.u_environment`, `problem.u_internal_info`, `work_start`, `work_end`, `u_reason_incident`; `request_variables`; `servicenow_request_claims`; five columns on `incident_first_responses`; run types `variables_sync`, `first_response_sync` | drops what it added; claims and variables are re-derived by the next rounds; every mirror row and position stays |
| `0044_retire_staged_copies` | deletes the staged rows of `sys_journal_field`, `sys_user`, `sc_item_option`, `item_option_new`, `sc_item_option_mtom` from `servicenow_feed_rows`, their baselines and positions (not `sc_item_option_mtom`'s own), and three partial indexes | recreates the indexes; the staged rows are **not** restored (they are copies of source rows) |
| `0045_variables_projection_names` | `request_item_variables.projection_names` (`text[]`, default `'{}'`): the variable names the last decision took from the projection | drops the column; the facts stay, and the names are re-recorded by the next decision |
| `0046_dispatch_gate` | `servicenow_request_claims` is keyed by the physical instance (`source_instance`) and gains `dispatch_count` / `dispatched_at`; `servicenow_dispatches`, the transport's record of every GET (section 6.1) | drops the record and returns the claim key to the consumer (the earliest of two consumers' claims for a table and slot is kept) |
| `0047_servicenow_fences` | `servicenow_fences`, one fencing counter per run lock (section 6.3) | drops the table |
| `0048_servicenow_users` | `servicenow_users`, a name and a phone per referenced user with the user's own clock (section 4, People); allows `sync_runs.run_type = user_contacts_sync` | drops the table and its runs |
| `0049_servicenow_bootstrap` | `servicenow_bootstrap`, the state of the first load of each table (`BOOTSTRAP.md`) | drops the table |
| `0051_classification_decisions` | `classification_decisions`, the decisions of the two classifiers kept apart from the model (`CLASSIFICATION_MEMORY.md`) | drops the table |
| `0050_servicenow_handoff` | `servicenow_handoff`, who may read the instance for this database and from which grid boundary (`FIRST_CONNECTION.md`) | drops the table |

The instance guard (section 6.4) needs no revision: the instance is a row of `sync_state`.

**The first load of a table** - what was there before the delta's position - is a separate job with its
own state machine, three ways in (an offline snapshot, staged batches inside the hourly budget, or batches
under an explicit exception) and a recorded hand-over to the delta: see
[`BOOTSTRAP.md`](BOOTSTRAP.md). The delta never reads history, and a new database cannot say "no old
records".

**0044 deleted local evidence with no archive.** It removed the staged rows before anything had extracted or
compared what they held, and its downgrade recreates indexes only - "they can be read again" is not a
recovery path under a one-request ceiling and no authorised backfill. It is already applied on the
development database; nothing is lost that the plans do not re-derive, but for the **target** deployment
the same cleanup must be preceded by a local archive of whatever the replacement will not hold (a restore
drill with all source requests blocked), and a migration that deletes derived evidence should record a
completion gate rather than assume the replacement is active.

1. Deploy the code and run `alembic upgrade head`. No mirror row, position or table of business data is touched.
   The dispatch gate (section 6.1) starts **enforcing** with the code: a scheduled or manual-sync request
   leaves only against a claim. A claim written by the previous version in the slot in progress binds that
   slot (its instance is `''`), so restarting inside the hour of the upgrade asks the instance nothing.
   The children's cycle no longer discovers its mapping by itself: on a fresh database run
   `python -m app.jobs.activity_children_sync --discover --accept` once before the first scheduled cycle.
2. Set the profile (section 7). Restart the scheduler (`start-cloudvision.cmd -Restart`). The interval is
   read at start-up; the first round runs at start-up, then every hour.
3. Nothing to bootstrap for the variables since 2026-11-07: they are fields of the `sc_req_item` read (section 4,
   *Request variables BY NAME*), so the facts step needs no baseline - fill history with step 4. (Only an
   instance that switches the old variables plan back on bootstraps `sc_item_option_mtom`.) The first-response
   plan needs no bootstrap.
4. Existing mirror rows keep NULL in a column added by 0043 until ServiceNow sends them again; to fill history
   deliberately, run the initial import with `--refresh-existing` and then `refresh_record_facts` - **this is a
   reading of the source and is the operator's decision, not the system's**.
5. `python -m app.jobs.servicenow_feed --status` shows each plan's baseline, position and row count;
   `--once` runs a round by hand.

Rollback of the code and configuration needs no data change: set `SERVICENOW_SYNC_INTERVAL_MINUTES=10` and
`SERVICENOW_SYNC_STRICT_SINGLE_REQUEST=false`, deploy the previous version, and (if you want the schema
back) `alembic downgrade 0041_updated_ticket_fields`. Each downgrade is described in the table above; every
mirror row and position is kept through all three.

## 10. Measuring it

* **Requests, per table, per slot.** Count the `servicenow_request` log lines of the process in question (they
  are written at the transport, before the request leaves, with `sn_purpose` saying why). For a one-hour window
  the expected number is **one per table** from the mirror cycle and the children's detection and files list,
  plus at most **two** from the source round (variables, first-response journal) - also in a slot in which
  an activity changed, because a changed child row is applied from the request its table already gets
  (section 11). `servicenow_request_claims` records the claimed requests from the database (one row per
  `(instance, table, slot)`): it is the budget the services *reserved*, **not** a count of what was sent.
  What was sent is the transport's own record, `servicenow_dispatches` (section 6.1): one row per GET that
  was admitted or refused before it left, with the slot it left in. `python -m app.jobs.servicenow_metrics`
  counts those rows - the most requests to one table in one slot is **measured** from them, reported
  separately for the budgeted ones and for everything including an operator's unbudgeted actions, and a
  claim that never became a request is reported as `claimed_but_never_sent`. How the requests that left
  ended is counted by HTTP status and by the class of error (`table_request_outcomes`: `200`, `429`,
  `ReadTimeout`, ... and `unfinished` for one whose end the process never saw) - an attempt counts
  whatever it ended in. The run's `requests_by_table` (`sync_runs.metadata`: what the transport counted in
  that execution, per table) and the log lines remain evidence too. **Verified live** (dev, 02:06 UTC
  slot under the enforcing gate): 13 table requests admitted against 13 claims, each `200`, none refused,
  none unbudgeted, at most one request to any table in the slot.
* **What was received, stored and rejected.** Each table run is a `sync_runs` row: `records_seen`,
  `records_inserted`, `records_updated` and `records_unchanged`, the window (`watermark_from` /
  `watermark_to`), and in `extra` the requests made and any blockage; the round's summary is the
  `servicenow_feed_round_completed` log line.
* **Storage.** `SELECT pg_total_relation_size('request_variables')` and the same for `servicenow_feed_rows`
  (now empty of everything but SLA rows). The earlier design staged the journal and the option tables; the
  difference is the avoided mirror.
* **Classification calls avoided.** `record_classifications` stores the content hash of what the model read; a
  problem is asked once, and again only when its title, its description or a field in `classification_inputs`
  changes, or the classifier version moves. A dashboard load never calls the model.

* **One report.** `python -m app.jobs.servicenow_metrics [--hours N] [--json]` reads PostgreSQL only - it makes
  no request to ServiceNow - and prints the requests claimed per table in the window; every table run (HTTP
  attempts, rows seen / inserted / updated / unchanged, and the reason when a table did not advance:
  `blocked_capacity`, `capability_missing`, ...); the rows and bytes of what the plans keep; the size of the
  JSONB `attributes` on a sample of mirror rows (the cost of a registry field before it is added); the
  attributes kept as text because their type could not read them (table, attribute, row count; never the value);
  the source tables that are not read or kept; and the classification calls avoided (an upper bound, labelled an
  estimate). A figure that would need a request to ServiceNow, such as a table's size there, is reported as
  *not measured*.

Figures in this section that are not read from a running system are **estimates**, and are labelled so where
they appear in a report.

## 11. Limits that remain

* **Volume that does not fit one answer.** A table whose window holds more rows than the limit is blocked
  until the limit is raised (or the gap is closed in a one-off non-strict run). There is no general way to
  guarantee both one request and every row for unbounded volume, and this mode never trades the second for
  the first.
* **A window answer with rows is not proof that someone edited.** The window is `sys_updated_on`, and the
  instance moves that value for its own reasons too. Measured on the demonstration instance (2026-11-06):
  nine active priority-1 incidents that carry running SLA records (21 of their 34 SLA records are
  `in_progress`) show `sys_updated_by = system`, all inside two seconds (`15:34:27`-`15:34:28` UTC). The
  hourly answers of the `incident` table since 2026-11-05 held those nine rows in the windows that end at
  12:06, 18:06, 22:06, 00:06, 02:06 and 16:06 UTC and none in the ones that end at 21:06, 23:06, 01:06 and
  15:06: a platform job, every second hour, not a person. The SLA records were not touched (their newest
  `sys_updated_on` is 2026-10-19) and `sys_audit` holds no row for the incident table in that hour. Two full
  snapshots of two of the nine, taken before and after the tick of `17:34:28` UTC, differ in exactly three
  fields: `activity_due` (moved two hours on, `17:34:28` -> `19:34:28`), `sys_mod_count` (+1) and
  `sys_updated_on`. The platform pushes `activity_due` two hours ahead every two hours (an unaudited
  field, which fits the empty `sys_audit`). The sync stores such a row like any other
  change (`records_updated` counts "`sys_updated_on` advanced", not "a field changed") and never writes back.
* **Activity children: a changed row is learned from the one request.** The job's detection streams (the six
  related tables) and the files window's list are on the slot budget like every other table: one claimed
  request per table and slot, strict (no second page, no retry, `blocked_capacity` / `incomplete_response` when
  the answer may be cut off), so a start-up inside the hour asks none of them again. A stream asks for the
  *approved columns* of the rows that changed and **applies them in the transaction that moves its position**
  (`app/services/activity_children/delta.py`): new rows are added, known ones updated, a row that moved leaves
  its old activity by itself, and nothing is marked "waiting" to be read again - so a changed row costs no
  second request. The fill (reading the related tables of the changed activities in batches) is the explicit
  catch-up's: `python -m app.jobs.activity_children_sync --cycle`. **Measured before** (the development
  scheduler's own log, 2026-10-18): an idle slot sent exactly **13** requests (six mirror tables, six `u_*`
  tables, one `sys_attachment` list); the slot in which 129 child rows changed sent **20**, because the fill
  asked every `u_*` table and `sys_attachment` a second time (`purpose=parent_refresh`), outside the budget.
  What the delta cannot say, and where each limit goes:
  * *The first look at an activity.* An activity that already existed when the streams started has related rows
    older than any cursor, so the delta does not hold them. One **created after** the streams started has every
    child stamped after it existed, so once every related-table stream has read through the cycle it is
    published by the cycle itself (`published_new` in the run record; the moment the streams started is
    `sync_state` `__streams_started__`). An older unpublished activity stays unpublished, and `--status` counts
    it as waiting, until the operator runs the catch-up (`--cycle`). After upgrading from the fill-based
    cycle, run it once to settle whatever was marked waiting before.
  * *Deletions* are not synchronised (the owner's rule); the nightly inventory is off by default.
  * *The Change's own file columns* are read by the catch-up; the strict cycle does not compare them.
  * *The files window off* (`ACTIVITY_FILES_WINDOW_ENABLED=false`) brings back the `sys_attachment` scan, which
    can only mark the activity waiting for the catch-up.
  * *More published activities in the window than one list may name* (`ACTIVITY_FILES_WINDOW_MAX_ACTIVITIES`,
    100): the 100 nearest to today are listed and the rest are counted (`files_window.truncated`, the window is
    then not `complete`); a list that is not shown to be whole is not split into halves. The catch-up splits.
  * *The files' bytes* remain one request per file, a separately bounded budget, and are stored for the version
    the list observed: the second `sys_attachment` read that used to check the versions after a round of
    downloads is skipped under the strict mode. A file edited between the list and the download is replaced by
    the next slot's list.
* **Dependent reads that their parent gives no reason for (2026-11-07, the owner's idea).** Some reads hang on
  another table: the six related `u_*` tables and the files list on the Change mirror, the journal on the
  incident mirror. In a quiet period they returned nothing (on the demonstration instance the six
  tables returned nothing in 101 to 103 of 103 consecutive cycles) and each empty answer is still a request.
  `app/services/sync/quiet.py` decides, per dependent and per round, whether the request leaves. **The
  owner's rule (2026-11-07): if the parent table's output is empty, the tables that hang on it are not
  asked for at all** - no longest age, no exception for a table that returned rows last time or for an activity
  planned around now. It is only ever a wait, never forgetting: every read is a window from a stored position
  to the round's moment, so a slot that sends nothing leaves the position where it is and the next read that is
  sent asks for the whole gap. A read is sent for exactly four reasons: `off` (`DEPENDENT_QUIET_ENABLED=false`),
  `never_read` (no position, or no read on record: the first look), `retry` (the dependent's last attempt failed
  or was cut off: a failure is tried again at the next slot, as section 5 says) and `parent_moved` (the Change
  mirror holds an activity that moved after the dependent's position). Otherwise it is skipped. **What this
  accepts:** a child row changing says nothing about its parent (editing a roll-back step stamps the step's own
  `sys_updated_on`; a file attached to an activity does not touch the activity), so a change made only on a
  related row or a file is learned when the parent next moves - and then in one request that asks for the
  whole gap. The strict hourly cycle only - the explicit catch-up (`activity_children_sync --cycle`) asks every
  table. A skipped stream is recorded as `status = skipped`, `blockage = quiet_dependent`, `decision = quiet`,
  spends no slot claim, and is not a failure; every sent read records the reason it was sent. The files list that
  is skipped records no `files_window` outcome (the page keeps speaking of the last list that was sent) and
  writes `files_decision` on the cycle's run. **The journal is the one dependent for which the parent is a
  proof, not a hint:** a customer-visible comment is a field of its ticket, so adding one moves the ticket's
  own `sys_updated_on`, and the incident mirror has already read every ticket that moved. The journal request
  is therefore not sent when no ticket of the cohort was touched since its look and none is owed a whole read
  (a ticket last looked at more than the plan's own window, `window_max_hours`, ago is owed one).
* **`Retry-After`.** A 429 stops the round at once and is not retried, so the instance is next asked an hour
  later; the header's value is not stored.
* **Hand-edited rows that skip `sys_updated_on`**, and journal entries edited after they were written, are not
  seen by a delta.
* **Baselines.** A plan started `--from-now` knows nothing before it; the requests older than it keep no
  variables.
* **Unverified against the company's instance** (`COMPANY_UNVERIFIED`): the dot-walk read of
  `sc_item_option_mtom`; the technical names of the incident body fields; the spelling of `u_environment`;
  the types of the problem reason and impact fields.
* **Services outside this project** that read ServiceNow with the same account (a Grafana plugin, another
  integration) are not changed by any of this; their requests appear in the same transaction log. CloudVision
  identifies itself with the `User-Agent` `CloudVision-sync/1 (context=...; run=...; purpose=...)`.
