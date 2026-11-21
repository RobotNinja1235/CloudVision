# The general sync - the system's first sync

**What this is.** The hourly sync (the *delta*) reads what **changed** since a position. A database that was
never loaded has no position, so the system starts with a different job (the owner, 2026-11-10): instead of
the `sys_updated_on` windows of the hourly rounds, the general sync reads **every record created in the last
twelve months** of every table the system reads, once, in pages. When a table is loaded, the hourly sync is
given its position and carries on from there.

```bash
cd backend
python -m app.jobs.servicenow_general_sync --dry-run     # the count of each table; nothing is written
python -m app.jobs.servicenow_general_sync --confirm     # the pass
python -m app.jobs.servicenow_general_sync --status      # where it stands (no request)
```

Nothing here writes to ServiceNow: every request is a GET (the transport refuses any other method). The
pass is an operator's deliberate act - it is never started by a restart, a migration or the scheduler - and
every request it makes is recorded as **unbudgeted** (`servicenow_dispatches`), because a first sync is, by
nature, many requests to an instance other people use. It asks gently: `SERVICENOW_GENERAL_SYNC_PAGE_SIZE`
rows a request (default 1000, at most 10000) and `SERVICENOW_GENERAL_SYNC_PAUSE_SECONDS` between two
requests (default 1 second).

## 1. What it reads

| Family | Tables | The clock | How the rows are written |
|---|---|---|---|
| mirror | `problem`, `change_request`, `incident`, `sc_req_item` | `sys_created_on`, the last 12 months | the hourly round's own page writer (`ServiceNowSyncService.load_page`): the Change derivation, the observed transitions, the cross-source identities |
| feed | `task_sla` (the two SLA definitions only), `contract_sla` (only when the ids are not given), `kb_category` | `sys_created_on`; a reference table (`contract_sla`, `kb_category`) is read **whole** | `servicenow_feed_rows`, with the hourly plan's own row |
| feed, **the company's `task_sla`** | `task_sla`: the completed rows of the four Priority SLA definitions (`FIRST_RESPONSE_SLA_SYS_IDS`) | `sys_created_on`, the last 12 months; after `incident` | **in memory**: each page is judged and one row per ticket is kept (`incident_sla_responses`, 88 bytes a ticket); no SLA row is staged. The hourly read continues from the anchor |
| children | the activity's six related tables (`u_perform_change`, `u_risk_management`, `u_roll_back`, `u_total_roll_back`, `u_list_activity_promotions`, `u_preliminary_actions_preparations`) | `sys_created_on`, the last 12 months | `activity_child_rows`, as the hourly detection stream applies a changed row |
| files | `sys_attachment` (the activities' files) | `sys_created_on`, the last 12 months | `activity_attachment_files` (the metadata; the bytes are downloaded by the scheduler's own, bounded, cycles) |
| journal | `sys_journal_field` (`name=incident`, `element=comments`) - **the demonstration only**; the company's registry has it off since 2026-11-19 | `sys_created_on`, the last 12 months | **in memory**: the first answer of each Urgent ticket is kept (`incident_first_responses`), the entries are forgotten - as the hourly read does |

The order is the table above: the record tables first (the journal needs the tickets), the feeds, then the
children and files, then the journal.

**A table waits for what it reads from.** The journal's cohort is the Urgent tickets of the `incident`
table: read before they are all there, it would leave out the tickets still to come. So the journal is read
only when `incident` is loaded. In the same way the activities are published, and the positions of the
related tables and the files placed, only when `change_request`, the six related tables and the files are
**all** loaded. A table that has to wait is `pending` ("waits for incident"), not failed, and holds
nothing else up; the command, run again, takes it up.

**The clock is the creation time.** "The last twelve months" means *opened* in the last twelve months. An
incident opened three years ago and edited last week is not part of it (the Change mirror's historical
baseline has been defined this way since ChangeForge; this makes it the rule of every table). One consequence
to know: a record created more than twelve months ago and still open is **not loaded** by the pass - the
hourly sync loads it the first time it changes.

**A reference table is read whole.** A knowledge category created three years ago is still the answer to
what a service's team is, so `kb_category` and `contract_sla` have no lower end: only `sys_created_on<=<the
anchor>`.

**`task_sla` asks for the two definitions only** (`Priority Critical - Iron Swords` and `Resolved Incident`):
see `HOURLY_SYNC.md`, "The two SLA definitions". Its request carries the condition
`slaIN<id>,<id>` (or, for a definition whose id was not written, `sla.name=<name>`), on every branch, and an
answer that holds a row of another definition is refused whole: nothing is written.

**The company's `task_sla` asks for the four Priority definitions' completed rows**
(`slaIN<id>,<id>,<id>,<id>^stage=completed`, on every branch) and nothing is staged: 67,280 rows for the owner's
year are 68 requests of 1000, each page judged and the first cycle of each ticket kept. With
`FIRST_RESPONSE_SLA_SYS_IDS` empty the table is not read at all. An answer that holds another definition is
refused whole (the pages before it held only the named ones' rows and stay). The pass waits for `incident`.
`--dry-run` prints the exact address. The rule, and what the run counted (`rows`, `kept`, `later_cycle`,
`multi_definition_cycles` ...), are in `HOURLY_SYNC.md`, "First response of every ticket".

**The activity's related tables and files need a stored mapping.** If none is stored, the pass says so and
leaves them out; run `python -m app.jobs.activity_children_sync --discover --accept` once (an operator's
step: the mapping is verified against the instance), then the general sync again - the tables already
loaded are not read twice.

## 2. How a table is read

The rows come in the order `(sys_created_on, sys_id)`: a row's creation time never changes, so the position
of the last row read is a place that stays put (unlike an offset, which an edit can move). Each page
continues *after the last row of the page before* - the same keyset the hourly sync walks. **Every request
names both ends of the window**, whatever page it is, so an address copied out of the window always says what
was asked for:

```text
sys_created_on>=<the anchor, 12 months back>^sys_created_on<=<the anchor>^ORDERBYsys_created_on^ORDERBYsys_id
```

A page ends the read when it is empty, or when the instance's own count says nothing is left. A *short* page
is not an end (row-level access rules drop rows after the query, so a page can come back shorter than asked
while more is waiting). A read that does not move (the instance ignored the position and answered the same
page) or does not end (`SERVICENOW_GENERAL_SYNC_MAX_PAGES`) is an error, never a loop.

At the owner's figures (40,000 requests, 17,000 incidents, 500 activities, 150 problems, 152,000 journal
entries, 20,000 SLA rows) and 1000 rows a page, a pass is about **231 requests**: 40 + 17 + 1 + 1 + 152 + 20
(the related tables, the files and the categories add a few more). At one request a second that is minutes of
waiting, not hours.

## 3. The hand-over - from the anchor, not from the moment it ended

`anchor` is the moment the pass began, in whole seconds, and it is the upper bound of every request of every
table. The hourly sync's position of each table is placed at the anchor (less the clock-skew allowance), **not
at the moment the pass ended**: a pass that reads for an hour has read a row at the beginning of it and not
seen that row change in the last minutes. Everything the pass read, it read *as of the anchor*; what changed
after the anchor is what the hourly sync reads next, from its first round on. Handing over at the end would
lose the changes of the hour the pass took. The moment the pass ended is kept and shown beside the anchor
(`servicenow_general_syncs.finished_at`, and in the window).

**A position is placed only where a table has none.** A table whose position already exists is being read by
the hourly sync, which covers everything after its own position; moving it forward to the anchor would skip
what changed in the gap and was not created in the window (an old row edited yesterday). So a pass on an
empty database gives every table its position, and a pass on a database that is already running leaves the
positions alone.

The page notice (`GET /api/sync/health`) counts a table's hand-over as a look at it: right after the first
sync the page says nothing, and the first hourly round is judged like any other (`never_synced` is a table the
first sync did not hand over). `cv first-sync` / `cv fresh -Yes` (`scripts/cv.ps1`) run the whole sequence on the
environment that ran last.

**The nature of each activity and each problem** is asked of the classifier model by the record-facts job
(`refresh_record_facts`, steps `problem_nature` and `activity_nature`): a database built from empty has both a few
minutes after the first sync, whatever was in the database before - the first sync itself loads every activity
with the default type and asks no model. A pass asks about at most two hundred records of each kind and the
hourly job goes on; `refresh_record_facts --only activity_nature --drain` (or `problem_nature`) finishes the fill
at once. A record the model answers with something outside the closed list stays owed and is asked again.

Per family: the mirrors' positions are `sync_state` rows; a feed's position is its cursor, placed at the
hand-over, and its *coverage* (`servicenow_feed_baselines`, mode `since`) begins where the first sync began
reading - the window's lower end for a table read by the window (`task_sla`), the hand-over itself for a table
read whole (`kb_category`). A ticket opened inside the window is therefore "looked at" by the SLA feed, which
is what `incident_sla_checks` (the False Urgent card) needs; before 2026-11-19 the coverage began at the
hand-over and no ticket was ever marked looked at after a first sync. The six related tables and the files get their detection
streams' positions and the moment the streams started, and every activity created in the window is published
(its related rows and files were read up to the anchor); the journal needs none - each Urgent ticket's own
look (`incident_first_responses.checked_at`, the anchor) is its position.

## 4. A run that did not end

The run and each table's position are kept in the database (`servicenow_general_syncs`,
`servicenow_general_sync_tables`). An interrupted pass, or a table that failed (a 403 on one table, a 503
in the middle of another), goes on with **the same window** from the last page that was written when the
command is run again; nothing already loaded is read again. A failure of authentication or of the connection
ends the run (the rest is not tried); a failure of one table does not keep the others from the hourly sync.

A table that was **skipped** (the journal, when no Urgent ticket is owed an answer or its source is switched
off) is looked at again when the run goes on: its reason may have gone with the tables it was waiting for.

**A row that cannot be converted** (a value its column cannot hold) is not written and does not stop the
pass. It is counted (`rows_failed`, shown beside the table in the window), the first ten are listed in the
table's detail (the `sys_id` and the reason, never the row), and the doctor warns "rows not loaded" until
the hourly sync, or another pass, has loaded them. The rest of the page is written.

```bash
python -m app.jobs.servicenow_general_sync --confirm                      # go on
python -m app.jobs.servicenow_general_sync --confirm --table incident     # go on with one table
python -m app.jobs.servicenow_general_sync --confirm --new-run            # another pass, on purpose
```

A run that **succeeded** is not begun again unless `--new-run` is given (exit code 3). Exit codes: `0` every
table loaded and handed over; `1` some did not (run it again); `2` `--confirm` missing; `3` the last pass
already succeeded; `4` preflight failed.

## 5. The hourly rounds wait for it

A detection stream that finds no position starts one *now*, which is later than the anchor the pass reads up
to; what changed in between would be lost to it. So the scheduler's ServiceNow rounds **wait** (they are
skipped, not failed: `waiting_for_general_sync`, logged, nothing asked):

* while a general sync is `running` and has written within the last six hours (one that has gone quiet longer
  was abandoned and holds nothing up);
* on a database with **no position at all and no general sync ever begun** - an empty database whose first
  sync has not been started.

A database that was loaded another way (the historical import, the staged load) has positions and is not
held. A run that ended, whatever it ended as, holds nothing. `servicenow_sync --once` and the other manual
commands are not held: they are explicit.

## 6. Where it is seen

* **The window "פרטי בקשות GET לטבלאות בServiceNow"** is the ServiceNow category of the sources window (the
  mark beside the ServiceNow link in the knowledge-sources popup). It has two lists: *סנכרון שעתי* (the hourly
  pull, as it was) and *סנכרון כללי* (this: the window the pass read, when it ended, where the hourly sync took
  over, and for each table the last request the pass sent and how far it came). The window's other two
  categories are *Grafana* (what Grafana returns) and *Postgres DB* (CloudVision's own database: every
  table with its rows and what it weighs; it replaced the third list of this window on 2026-11-21). The last request of a table is
  kept per **phase** (`servicenow_last_requests.phase`), so the pass's request and the hourly request of the
  same table are two rows and neither takes the other's place.
* `python -m app.jobs.cloudvision_doctor` has a "first sync" group: not run (and the rounds wait), loaded
  another way, running, succeeded (with the window and the position), or not finished (with the tables), and a warning when rows
could not be converted.
* `sync_runs` has one `general_sync` run per table of a pass.

## 7. After the pass

```bash
python -m app.jobs.refresh_record_facts            # the derived facts: team and service names, SLA matches, ...
python -m app.jobs.build_search_index --dry-run    # how much work the first index is; no embedding
python -m app.jobs.build_search_index --confirm    # the first index of the loaded records (hours on a CPU)
```

The first search index is **built**, not refreshed: `refresh_search_index` adds what changed to the active
generation, and a database that never had an index has none (it stops with exit code 3). Once the first
build has been activated, the hourly round keeps the index current by itself.

The classification of the activities by a model (`classify_changes`) and the search index are enrichments
with jobs of their own; the pass writes the source rows and what the hourly round writes with them, and
calls neither a model nor the embedding service.

## 8. What was proved

On 2026-11-10, against the development instance (GET only), into an empty scratch database, with the
migrations from `0001` to `0058`:

* the count asked first (`--dry-run`) was the count loaded: 57 problems, 85 activities, 129 incidents, 105
  requests; the six related tables 1370 rows, the files 8, the categories 38, the SLA rows of the Iron
  Swords definition 5;
* the four record tables came out **identical** to the database the hourly rounds built from the same
  instance: the same ids, and no row that differs in the columns compared (number, state, impact, priority,
  opening time, description, group, caller, first response);
* the related rows and the files were the same 1370 and 8; the first responses were the same 26, plus one
  more - a ticket opened in May, outside the hourly plan's 90-day look, which the twelve-month window covers;
* every table was handed over at the anchor, the streams' start was placed, and all 85 activities were
  published;
* the whole pass took 13 seconds at one request a table.
