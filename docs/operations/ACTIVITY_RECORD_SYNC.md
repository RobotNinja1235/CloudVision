# Activity record synchronisation

How the coordination record - its related tables and its **files, bytes included** - gets
from ServiceNow into PostgreSQL, why the page reads PostgreSQL and nothing else, and what
an operator does.

Everything toward ServiceNow here is a **GET**. No ServiceNow write, no change to a
ServiceNow table, field, ACL, business rule or scheduled job, no upload of a file and no
test data are made or needed.

## The rule: who may read ServiceNow

ServiceNow is contacted from exactly three kinds of execution:

| Context | When | How |
| --- | --- | --- |
| **A. Scheduled synchronisation** | at start-up, then every `SERVICENOW_SYNC_INTERVAL_MINUTES` (default **10**) **while a browser has CloudVision open** (below) | `cloudvision_scheduler`, job `activity_children_sync` |
| **B. Nightly comparison** | **03:00 `Asia/Jerusalem`**, once per local date, with bounded retries until 06:00 | `cloudvision_scheduler`, job `activity_children_reconcile` |
| **C. Explicit manual tools** | when an operator runs them | `python -m app.jobs.activity_children_sync ...` (`--discover`, `--cycle`, `--reconcile`, `--attachments`, `--compare`) |

One execution can make many GET requests; the rule is about *why* a request is made. A
request a person makes in the browser is never a reason, **whatever it is**. **None of the
following contacts ServiceNow**: loading the coordination page, using any of its filters (a preset,
a view, a step, a day, a week), moving between views, the browser's background load of records,
opening an activity, closing and reopening it, opening a related table, opening / previewing /
downloading a file, the search box, retrying a failed local request, polling the API, a health or
readiness check, a cache miss in a request handler. A request a person makes never starts a
synchronisation as a fallback, either. The files of the activities on the board are kept current by
the scheduled synchronisation itself ("The files window", below), so there is nothing for a filter
to ask.

This is enforced in code, not by convention, and the default is **no**:

* **Default deny, at the last point before the network.** A request leaves only from code that
  has *entered* one of four named contexts - `startup` and `scheduled` (context A), `nightly`
  (B), `manual` (C) - through `access.synchronization(...)`. Having no context is a refusal; so
  is merely *not being an HTTP request*, so a thread an endpoint started, a stray script or a
  test is refused like any other caller. The check runs in every network entry point of the
  ServiceNow client (`get_records`, `get_record`, `download_attachment`, ...) **before any
  I/O**, and again in the client's transport, so code that reaches past the client's methods -
  another `httpx` client built on the same transport, a retry, a method added later - meets it
  too. The transport also allows only a `GET`, and only to the configured instance's host.
* **A refusal is not an outage.** It raises `ServiceNowPolicyViolation`, deliberately *not* a
  `ServiceNowError`, so no `except ServiceNowError` (a fallback, a lazy field-label lookup, an
  error handler, `table_exists`) can turn it into an ordinary "ServiceNow is down" answer. Every
  refusal is logged as `servicenow_policy_violation` with what was attempted.
* **A request cannot authorize itself.** The HTTP layer marks each request it serves *and
  clears any context the request task inherited*; `synchronization()` refuses to be entered
  while that mark is set. A background task or a thread a request starts has no context and is
  refused. The context is a context variable: it travels with the work it covers into the pool
  threads of a synchronisation (`access.submit`, the only way those pools are fed - a test lists
  every `submit` in the application) and nowhere else, and concurrent runs do not share it.
* **Who enters a context.** Only the scheduler (`run_job`: `startup` for the catch-up at start,
  `scheduled` for the interval, `nightly` for the 03:00 comparison - and only for the ServiceNow
  domains; WhatsApp and Grafana get none) and the five command-line tools
  (`activity_children_sync`, `servicenow_sync`, `initial_servicenow_import`,
  `servicenow_discover`, `changeforge_cutover`: `manual`). A test lists those modules, and the
  places a client is constructed, so a new one has to be looked at
  (`tests/servicenow/test_request_boundary.py`).
* `ACTIVITY_RECORD_SOURCE` has one value, `db`. The old `live` and `shadow` modes - which
  sent a person's request to ServiceNow - are **refused at start-up**, with a message that
  says what to do, not ignored;
* tests rig the network transport itself to fail on first use while the real application
  serves a configured instance (`tests/schema/test_activity_record_db_only_api.py`).

### Only while a browser is open

The interval turns (A) of every ServiceNow job - the Change mirror and this one - are made **only while somebody has
CloudVision open**. The open application says so once a minute (`POST /api/presence`: no body, nothing returned; it
writes one timestamp, in `client_presence`, and contacts nothing), and the scheduler, a separate process, reads it:
if no browser was seen for `SERVICENOW_SYNC_BROWSER_GRACE_SECONDS` (default 180) the turn is **skipped** - logged as
`status=skipped reason=no_browser_open`, no request made. **Not affected:** the 03:00 comparison (B), which runs with every
browser closed, and the run at start-up. Other sources (WhatsApp, Grafana) are not ServiceNow and are not held.
Consequences, plainly: with nobody looking the copy ages; the first turn after a browser opens comes at the next tick
(up to an hour), so the data can be up to that old when somebody opens it after a closed night; and a presence check
that cannot be made never stops a synchronisation. `SERVICENOW_SYNC_REQUIRES_BROWSER=false` restores the old behaviour.
A presence beat is not a reason to read ServiceNow - it only makes the scheduler willing to run the turn it would have run.

### Telling who asked, in ServiceNow's own log

Every request carries `User-Agent: CloudVision-sync/1 (context=<startup|scheduled|nightly|manual>;
run=<activity_children run id>; purpose=<delta_scan|parent_refresh|attachment_download|
version_revalidation|reconciliation_inventory|files_window_list|schema_discovery|manual_comparison>)`. ServiceNow
records the user agent with each transaction (`syslog_transaction.user_agent`), so CloudVision's
requests can be told from a person's browser, from another integration that shares the same
account (UI and integrations here all use `admin`, so the user name cannot), and from one execution
to another - without anything being written to the instance. CloudVision's own log carries the same
fields with each `servicenow_request` line (`sn_context`, `sn_run_id`, `sn_purpose`, `sn_has_query`,
`sn_query_shape`, `sn_limit`, `sn_offset`, `pid`), never the query, the field list or an answer.

To audit: read the transaction log by user agent, group by the *parsed request path* (not by a
substring of the URL: `/api/now/guided_tours/...`, `/api/now/embeddedhelp/...`, `/change_request.do`,
`/syslog_transaction.do` and `/syslog_transaction_list.do` are the ServiceNow UI's own traffic and
are not CloudVision's), and compare counts per ten-minute window with CloudVision's log. Requests
sent before this header existed were `python-httpx/<version>`, which any script on the machine shares;
there the comparison with CloudVision's own log is the evidence (see "Verified on the development
instance"). Timestamps in the API are UTC; the ServiceNow UI shows the viewing user's own zone.

## The files: the activities the round pulled, one list per cycle

> **Changed 2026-11-06 (the owner's rule).** The list no longer names every published activity of a
> window of dates. It names **the activities the Change mirror pulled since the last complete read**
> (read from the mirror: `change_request.sys_updated_on` between the cohort's position and the
> mirror's own), and a second branch with **the files that changed on the attachment table's own clock**.
> The two positions are `sync_state` rows (`sys_attachment#activities`, `sys_attachment#files`) that
> move only with a complete, applied answer. The request carries no `sysparm_limit`. A file added to an
> activity nobody touched is found by its own clock; a file *deleted* from one is noticed when the
> activity next moves (a deleted file leaves no row for a clock to find). Everything below describes the
> earlier date-window list and is kept for what it still says about completeness, deletions and the
> status line; where it names the window as the list's population, the cohort above is meant.

### (earlier design) last week to next month

The files of the activities that fall between **last week and next month** are kept current by the
scheduled cycle, in **one request** every hour. Nothing a person does on the page asks for
them, and nothing the page does reaches ServiceNow: it reads PostgreSQL, which this keeps up to date.

**Which dates.** From `ACTIVITY_FILES_WINDOW_PAST_DAYS` days ago (default 7) to
`ACTIVITY_FILES_WINDOW_FUTURE_MONTHS` months ahead (default 1), on the clock in `APP_TIMEZONE`, then each
end moved *outward* to the end of its week (Sunday to Saturday). A reader who reaches any date of the
window therefore gets the whole of that date's week, not the part of it the window happened to cut.
On Thursday 8 October the window is 27 September to 14 November (inclusive); on Sunday 11 October it
moves a week. The page says which dates in one quiet line under the search box ("the files were updated
at 11:55", and for a board outside the window "the files are updated only for activities between 27.09
and 14.11"); `GET /api/activity-coordination/files/window` is that line, a read of PostgreSQL.

**Which activities.** The board's own: a valid planned interval touching the window, not in a cancelled
state (the same predicates as the board's query, so the files are kept for exactly the activities a
week of the board shows). An activity the copy has never published is not in the list - its first
refresh reads all its files whatever their timestamps.

```
cycle:  detect (strict: apply the changed rows)  | catch-up only: fill (waiting and unpublished activities)
        -> ONE list GET  sys_attachment ? table_sys_id IN <every published activity of the window>
                                          ^ table_name IN change_request, ZZ_YYchange_request
        -> complete?  (X-Total-Count == rows <= the request's limit)   no: not applied (the catch-up splits, never pages)
        -> apply it   new / newer -> pending;  absent -> retired (bytes deleted), unless it looks like a read problem
        -> bytes      the files of the window first, then everything else (as always)
```

**The request.** `sysparm_query=table_sys_idIN<ids>^table_nameIN...^ORDERBYsys_created_on^ORDERBYsys_id`,
`sysparm_fields=` the nine fields the copy keeps, `sysparm_limit=1000`, `sysparm_display_value=false`,
purpose `files_window_list` (the User-Agent says so in ServiceNow's own log, the cycle's log line has
`sn_purpose=files_window_list`). The identities are the server's own, from the mirror, validated, and encoded
by the HTTP library. A window of more than `ACTIVITY_FILES_WINDOW_MAX_ACTIVITIES` (100) activities is read
in as few requests as fit - the list is in the request's address - each complete on its own - **by the
operator's catch-up only**. The scheduled cycle (strict single request) promises one request: it lists the
100 activities whose planned start is **nearest to today** and counts the rest in `files_window.truncated`
(the window is then not `complete`); the farther ones keep what they had until they come nearer.

**Complete, or nothing.** The instance's own `X-Total-Count` must equal the rows received and be within the
limit. A list that is not (a cap reached, no count, a different count) is **not applied**. The operator's
catch-up splits it in two by activities and reads each half again, down to one activity; the scheduled cycle
does not - the halves would be more requests to a table the slot has already spent - so the whole list keeps
what it had. An activity whose files cannot be listed in one request, or whose request failed, keeps exactly
what it had, and the cycle's record says so (`files_window.incomplete_activities`, state `failed`). It is
never paged: the answer to an offset moves under it. Nothing is retired on an answer that is not provably
whole.

**What the list does that the incremental scan cannot.** The scan finds *rows that changed after a cursor*;
it cannot see a file whose timestamp predates the cursor, and it cannot see a deletion. The list is the
whole answer for the window, so a new file, a replaced file and a deleted file are all applied from it - at
the next cycle, not the next night. Applying it is the batch refresh's own code
(`refresh.apply_file_listing`): a new or newer file is `pending` in the same transaction, and the content step
fetches it in the same cycle; an unchanged file is not written again, not re-fetched, and does not lose its
back-off or its terminal `oversize` state, however many cycles list it.

**Deletions in the window.** A file the list no longer holds is retired in that cycle - its bytes deleted with
it, the metadata row kept as the tombstone - **including the only file of an activity**, which is the commonest
deletion there is. What is *held back* as a possible read problem (`activity_child_state.pending_removals`, applied by a
later complete list at least `ACTIVITY_CHILDREN_REMOVAL_CONFIRM_MINUTES`, default 360, after the first) is a
loss of many files at once: at least five files and more than `ACTIVITY_CHILDREN_MAX_REMOVAL_FRACTION` (20%) of the
window's files vanishing together - which is what a lost permission looks like. Outside the window nothing
changes: the nightly comparison and the activity-by-activity refresh work as described under "Deletions".

**One request for the files, not two.** While the window is on, the files' change scan (`delta_scan` on
`sys_attachment`) is **not made**: the window's list is the only request the cycle makes to that table, so the
files cost one GET like every other table. The consequence is stated plainly: a changed file of an activity
*outside* the window is no longer found by a scan every hour; it is found when that activity is refreshed
for another reason (a change in one of its related tables, which still has its own scan) and by the 03:00
comparison. Inside the window nothing is lost - the list sees more than the scan did. Switch the window off
(`ACTIVITY_FILES_WINDOW_ENABLED=false`) and the scan returns. In the strict mode the scan can only mark the
file's activity *waiting*; the read that would settle it is the catch-up's (`--cycle`), so the record shows
"waiting" until an operator runs it. That is the price of turning the window off under the hourly budget.

**What it costs.** One GET per cycle - the idle cycle is **13 requests** (mirror 6, children 7, the files' one among
them) - plus, only when something changed, the bytes of what is new (counted apart: list, download and revalidation
requests are separate counters in the cycle's record). The record of each cycle carries it:

```sql
SELECT id, started_at, status,
       metadata->'files_window'->>'complete'        AS complete,
       metadata->'files_window'->>'list_requests'   AS list_requests,
       metadata->'files_window'->>'rows'            AS files_listed,
       metadata->'files_window'->>'files_added'     AS added,
       metadata->'files_window'->>'files_changed'   AS changed,
       metadata->'files_window'->>'files_retired'   AS retired
FROM sync_runs WHERE source_name = 'activity_children' AND metadata ? 'files_window'
ORDER BY id DESC LIMIT 20;
```

**Settings.** `ACTIVITY_FILES_WINDOW_ENABLED` (default true), `_PAST_DAYS` (7), `_FUTURE_MONTHS` (1),
`_MAX_ACTIVITIES` (100). The files of activities *outside* the window are as they were: the batch refresh and
the nightly comparison keep reading and fetching them, and the window's files are simply fetched first.
**Verified on the development instance (2026-10-08, read-only).** After a restart the scheduler's own log shows the
window's request once per cycle - `files_window_list`, `limit=1000`, 52 activities, 5 files listed with
`X-Total-Count` 5, nothing added, changed or retired - and an idle turn of **13 `GET`s** (mirror 6, children 7, one request to `sys_attachment`),
the same shape every turn. A list naming 150 activities (an address of 5,046 characters) was accepted; one of
250 (8,346 characters) was refused with **HTTP 414**, which is why a request names at most 100. The page made
0 requests that were not reads, and none to any ServiceNow host, while the filters were used; it reads
`GET /files/window` (PostgreSQL) once a minute. **Not verified against a real instance:** a file added, replaced or
deleted at the source (the source is read-only for this work: fixtures only), a window of more than one request,
two processes at once, the company instance.

Migration `0036_drop_file_snapshots` removes the tables of the earlier, filter-triggered refresh
(`activity_file_snapshots`, `_snapshot_activities`, `_snapshot_files`, `activity_file_cache_content`,
`activity_file_refresh_runs`); the permanent copy is not touched.

## What this is for

The activity record (the window that opens from a card on the coordination board) shows ten
fields of the Change, the files attached to it, and six related tables. The Change's own
fields were already in the PostgreSQL mirror. The rest used to be read live from
ServiceNow every time somebody opened an activity - and every time a filter was chosen,
because the page loads a board's records in the background. A batch of twenty activities
cost about eight ServiceNow requests, repeated for every user and every filter; opening a
file cost two more, and its speed was ServiceNow's.

The background synchronisation now reads that data **once, on a schedule**, into PostgreSQL:
the related tables, the files' metadata, and the files' bytes. The board, the record, a
section, a preview and a download are all answered from PostgreSQL. A ServiceNow outage does
not stop anybody from opening a record or a file that was synchronised before it.

"Always up to date" here means **polling**, not instant: see "What freshness means".

## What runs

### The cycle (start-up, then every `SERVICENOW_SYNC_INTERVAL_MINUTES`)

The Change mirror's cycle and this one are separate scheduler jobs on the same cadence. This one
takes its turn **90 seconds after** the mirror's (`ACTIVITY_CHILDREN_OFFSET`, also at start-up):
a Change the mirror publishes in a turn is then in the mirror when this job looks, so its related
data is read in the *same* ten-minute turn instead of the next. It is a head start, not a lock - if
the mirror overruns, the rest follows next turn, as before.

**An idle cycle** (nothing changed anywhere) is bounded delta checks and nothing else: measured on
the development instance, **13 `GET`s** per turn for both jobs together - one for each of the five
mirror tables and `cmdb_ci_service`, one for each of the six related tables and one for the files (the
window's list; see "The files window") - and **no binary download, no dictionary or schema read, no per-activity read**. (It
was 19: the Change, incident, problem, request-item, group and attachment tables each paid *two*
requests - "the rest of the cursor's second", then "everything after it" - which are now the two branches
of one query; see `SERVICENOW_INCREMENTAL_SYNC.md`, "One query per page".)

1. **Mapping.** The first time, discovery proposes the verified mapping (below). A mapping
   verified against a *different* instance is not used: the cycle stops and says so (below).
2. **Detect.** Each related table and the Change's attachments has its own cursor,
   `(sys_updated_on, sys_id)`, walked in keyset pages exactly as the Change mirror's is. A
   row that changed marks its activity *waiting*; a row that moved between two activities
   marks both. The cursor and the marks are written in one transaction. A child changing
   does not touch its Change, so the Change's own watermark cannot find it - which is why the
   streams exist. With the strict single request on (the default) each stream is **one
   request, with no second page and no retry**, claimed for the hourly slot before it is sent
   (`servicenow_request_claims`): a start-up after a restart inside the same hour finds the
   claim and asks none of them again (`slot_claimed`, not a failure - the next slot takes the whole gap from the
   cursor). An answer that may be cut off - it fills `SERVICENOW_SYNC_STRICT_PAGE_LIMIT`, or the
   instance counts more rows than came - **blocks that stream** (`blocked_capacity`): nothing is
   marked and its cursor stays, while the other streams carry on. An operator's catch-up with
   the strict mode off pages as before and has no budget. Each cycle's run record carries every
   stream's `blockage`.

   **The rows themselves are applied from that one read.** In the strict mode a related table's
   stream asks for the *approved columns* of the rows that changed (`display_value=all`, the same
   list the refresh reads) and stores them in the very transaction that moves the cursor: a new row
   is added, a known one is updated in place, a row that moved to another activity leaves the old
   one by itself, a copy older than the stored one is ignored, and a row with no parent belongs to
   no activity. A row of an activity the mirror does not hold yet is kept. Nothing is marked
   waiting and nothing is read again, so **a changed row costs no second request** - measured
   before this, an idle slot sent 13 requests and the slot in which 129 child rows changed sent 20,
   because the refresh asked every `u_*` table and `sys_attachment` a second time. The run
   record's `requests_by_table` is the evidence (what the transport saw, not the claims).

   **A stream that read its window to the end closes it (2026-10-23):** its position moves to the
   newest closed second (`closed_through`), so a stream with nothing new asks for nothing next time.
   **The request reaches back by the overlap** (`SERVICENOW_SYNC_OVERLAP_SECONDS`, 300): a row
   that became visible late - committed after the timestamp it carries, at or before the
   stream's position - is behind a cursor that asks only for what follows, and would never be
   seen. The few rows read twice are applied again in place and change nothing; the position
   still never moves backwards. A finite overlap cannot promise rows that appear arbitrarily
   late: that is a limitation of the source's clock.
3. **Fill - the operator's catch-up, not the scheduled cycle.** Waiting activities, then
   activities never published - upcoming ones first, nearest first - are refreshed in batches of
   at most twenty, until none is left or the cycle's time budget
   (`ACTIVITY_CHILDREN_CYCLE_BUDGET_SECONDS`) is spent. It is a second request to every table it
   touches, which the hourly budget does not allow, so the strict cycle does not do it; it is
   what `python -m app.jobs.activity_children_sync --cycle` runs. What the strict cycle does
   instead of publishing through the fill: once every related-table stream has read through the
   cycle, an activity **created after the streams started** is published - every one of its
   related rows was stamped after it existed, so every one is in the delta already applied. The
   moment the streams started is kept in `sync_state` (`__streams_started__`; written when a
   stream's cursor is created, or - for streams that were already running - the first time a
   strict cycle completes, which is the conservative answer). An activity **older** than that is
   not guessed to be complete: it stays unpublished (and `--status` counts it) until the
   catch-up gives it its first look. A stream that was blocked, failed or skipped in the cycle
   publishes nothing in it.
4. **Files window.** One list request for the files of every published activity from last week to next
   month; what it finds new, replaced or deleted is applied from that one answer (see "The files window").
   Its table (`sys_attachment`) is claimed for the slot like a stream's, so a start-up inside the hour does
   not list the files again.
5. **Files.** After the metadata is published, every file whose current version is not
   stored yet is fetched, the window's first (next section). This is the same cycle, the same lock, the same
   process: there is no second scheduler, no attachment poller and no job that wakes up to
   "check ServiceNow".

**A batch is read whole and published whole** (the refresh - the catch-up's, and the repair of the nightly comparison). Every stream of the batch's activities (file
columns, file metadata, each mapped table) is read, and only when all were read is anything
written, in one transaction. If any read fails, nothing is written, the activities keep what
they had, and the failure is remembered so the next cycle backs off (two to the power of the
failures, in minutes, capped at an hour). A table with more rows for a batch than one read
takes splits the batch; a single activity over the cap fails rather than being cut short.

First run for a stream: the cursor starts five minutes before now. Everything older is
covered by the fill, which reads every activity not yet published.

### The nightly comparison (03:00 `Asia/Jerusalem`)

A row ServiceNow *deleted* has no new `sys_updated_on`, so no cursor sees it; and an activity
whose only change is a deleted child or file is never marked waiting. The nightly comparison
reads an inventory of `(sys_id, parent, sys_updated_on)` of the source's rows - the related
tables **and the files of the activities in the mirror** - compares it with the copy, and
marks every activity that differs as waiting; the fill then corrects it, and the files' step
then **repairs** whatever has missing or older bytes, with four times a cycle's budget.
Files whose bytes are complete are not fetched again because the inventory ran. It also
compares the stored mapping with the instance's metadata.

* **03:00 on the clock in Israel**, summer and winter time included - not every 24 hours from
  when the process started, and independent of the host's, the browser's or Windows's time
  zone. It is a cron trigger bound to `Asia/Jerusalem`.
* **One successful run per local date.** The run records its local date; a second run the
  same date is refused (`already_done_today`), as is one while another is running.
* **A missed night is not run in the middle of the day.** If the system was off at 03:00
  nothing is started on start-up (the start-up catch-up leaves it out), and a scheduler that
  wakes more than two hours late skips the run. It waits for the next night; nothing makes
  up for it with a daytime full scan. A manual run (`--reconcile --force`) is always
  possible.
* **A failed night is retried** at most three times, until 06:00 local time.
* **Only a complete read concludes anything.** An inventory that failed, was refused (403),
  timed out part-way, or stopped at its page cap says nothing about what is gone: that stream
  is reported `incomplete`, no activity is marked, nothing is retired.
* **An interrupted run** (process killed mid-run) is closed as failed after two hours
  (`abandoned`), does not block the retry, and does not count as a success. Work that was
  waiting stays waiting - and so does the files' work, which is data, not a position in a
  scan.

## The files' bytes

### Where they are

`activity_attachment_content` holds, per file, the bytes (`BYTEA`, never JSONB, base64, a
filesystem or an external store) and the metadata *of that version*: its length, its SHA-256,
the source `sys_updated_on` it belongs to (parsed and as written), the name, the content type,
the size the source reported, and when it was published here. PostgreSQL itself checks that
the length and the digest describe the bytes. Nothing indexes the bytes, and no list query
selects them. Only the **current** version is stored - there is no archive of earlier ones.

`activity_attachment_files` holds the *observed* version (what the source last said), the
state of the work (`content_status`: `pending`, `available`, `failed`, `oversize`; the failure
classification, attempt time, count and back-off) and the `missing_at` tombstone. The two are
kept apart on purpose:

| Concept | Where |
| --- | --- |
| newest source version observed | `activity_attachment_files.source_updated_at` (+ `_raw`) |
| source version whose bytes were stored | `activity_attachment_content.source_updated_at` (+ `_raw`) |
| when the local content was published | `activity_attachment_content.published_at` |
| when the source was last checked successfully | the run record / `freshness.children_checked_at` |

**A file is `(source instance, sys_id)`** - not a name. Two files with the same name are two
files; the same `sys_id` on another instance (a clone shares them) is another file; switching
`SERVICENOW_URL` to the company instance never associates a demo file with a company file.
The instance is the bare host of `SERVICENOW_URL`.

**Serving does not depend on that setting being present.** The copy is *identified*, not configured: every
stored file carries its instance, every verified mapping the instance it was verified against. The pages
serve (`record_db.served_instance`) (1) the configured instance when `SERVICENOW_URL` is set - exactly as
before, so a copy of another instance is not served; (2) otherwise the single instance the stored copy
names; (3) if it names none, or more than one, nothing - the page says its files are not synchronised
instead of guessing. The identity is never inferred from a `sys_id` alone, and two instances' files can
never be mixed. (Before, an application started without `SERVICENOW_URL` listed no files at all - the
reason local files seemed to "disappear" when only the connectivity setting was missing.)

### What is work, and why a failed download cannot disappear

A file is *work* when it is not removed, not larger than the supported limit, its stored
version is absent or **older than the observed** one, and its back-off has passed. That is a
property of the data, not of a scan: it does not depend on a watermark, so advancing a
discovery cursor can never make a failed download vanish. It survives a worker exception, a
killed process, a restart and a half-finished cycle. The same query is the first backfill, the
retry of a failure, the repair of a file whose bytes were lost, and the catch-up after a
restart - and an unchanged file with complete content is not in it, so an unchanged cycle
makes **zero** binary downloads. The ten-minute cycle is the only thing that retries it; there
is no high-frequency loop.

`sys_updated_on` of the source's `sys_attachment` row is the change detector - never the local
download time, the file name or extension, a guessed time or a formatted date. A newer
version needs its bytes; the same version with stored bytes does not; a version that failed
stays eligible; older delayed work cannot overwrite a newer version. A checksum is an
integrity and de-duplication aid: if a newer version turns out to have **identical bytes**,
the stored version advances without rewriting the bytes.

An attachment of an activity that is not in the mirror yet is not lost: the activity's first
refresh reads all of its files whatever their timestamps.

### How a file is replaced

*The new version is received before anything is touched.*

1. The version to fetch is captured from the observed metadata.
2. The bytes are streamed (GET) into a temporary file, counted and hashed as they arrive. The
   limit is enforced on the bytes **received**, never on what a header or a record claims.
   Memory is a chunk; a few files are staged on disk at once (`ACTIVITY_ATTACHMENTS_ROUND_FILES`).
3. A *round* of staged files is **revalidated with one batched read** of the source's current
   `sys_updated_on` and size. A file whose version moved while it downloaded is not published
   (its bytes cannot be shown to belong to the version the metadata names); the newer
   version is recorded as the work and retried at once, a bounded number of times, then by a
   later run. A file the source no longer returns is a failed download, **not** a conclusion
   that it was deleted. **Not in the strict single-request mode:** that read is a second request to
   `sys_attachment` in a slot whose budget the files list has already spent, so the scheduled cycle
   stores the bytes for the version the list observed (the size check of step 4 still applies). A
   file edited between the list and the download is seen as changed by the next slot's list, and
   its bytes are fetched again - for up to an hour a file may hold bytes newer than the version it
   is labelled with, never older.
4. The received length is compared with the size the source reported.
5. Each validated file is published in a **short transaction**: its row is locked, an older
   version is refused if a newer one is stored, and the bytes and the metadata of their
   version are written together.
6. No transaction and no row lock is held while a file downloads.

If anything fails - interrupted, truncated, over the limit, a mismatch, a source change - nothing
partial is published, the failure is classified in a short non-sensitive word (`timeout`,
`connection`, `truncated`, `too_large`, `size_mismatch`, `changed_during_download`,
`source_missing`, `revalidation_failed`, `no_source_version`, `http_401`, `http_403`, `http_404`,
`http_429`, `http_5xx`), the **previous valid version keeps being served**, and the file waits out
a back-off of 2^failures minutes (2, 4, 8 ... capped at `ACTIVITY_ATTACHMENTS_RETRY_CAP_MINUTES`).

The record never presents a failed newer version's metadata as the stored file's: the name,
size and type shown for a file are those of the stored bytes. See "What a person sees".

### The size limit

**25 MiB = 26,214,400 bytes.** A file of exactly that size is stored; one byte more is not.
The limit is enforced on three things: the size the source reports (a larger file is never
requested), the declared `Content-Length` (refused before a byte is read - unless the response
is compressed, when that length is the compressed one and says nothing about the file), and
the bytes **actually received** (a body that crosses the limit is abandoned at that moment and
never read to its end, whatever the metadata or the header said). A body shorter than an
uncompressed `Content-Length`, or one the transport reports as cut off, is a truncated
download and is not published.

A file over the limit is a supported, **terminal** state for that version: no retry loop. The
record says so (`too_large`), and opening it never goes to ServiceNow - there is no "download
from ServiceNow" fallback. A later, smaller version of the same file starts over.

### Concurrency and bounds

**Switching the bytes off.** `ACTIVITY_ATTACHMENTS_DOWNLOAD_ENABLED=false` keeps the files' metadata and
makes no download request at all (the cycle reports `stopped_by = download_disabled`); the default,
`true`, is what the system has always done. Each download that does happen is a request recorded as a
`binary` dispatch (`servicenow_dispatches`), and its volume is bounded by the settings below, not by a
claim. Keeping the bytes or not is the owner's decision; nothing here approves a larger budget.

Defaults (all `ACTIVITY_ATTACHMENTS_*`, see `.env.example`): 2 downloads in flight, rounds of 8
files, at most 300 seconds and 256 MiB per ten-minute cycle (four times that at night), 2
attempts of one file per run. A first backfill of many large files is therefore several
cycles; each cycle says how far it got (`remaining`, `oldest_remaining_seconds`, `stopped_by`).
A cycle that is not finished when the next is due is not run twice: `max_instances=1` and an
advisory lock make the later one report `already_running` and ask ServiceNow nothing.

### The first backfill

Migration `0034_attachment_content` leaves every file that was in the mirror as metadata only
with `content_status = 'pending'` - **never** `available`. That *is* the backfill: the next cycle
(or `--attachments`) fetches them within its budget, resumably, without resetting any
watermark, and a restart does not start it over - the same query finds what is still missing.
Files added, changed, moved or deleted while it runs are handled by the same rules.

## What a person sees

Each file in the record says what is stored, in words (Hebrew in the UI), and offers nothing it
cannot deliver:

| State | `content_state` | What the page says |
| --- | --- | --- |
| stored, current | `available` | nothing - a link and a download |
| earlier version stored, newer on its way | `outdated` + `update_state=pending` | "הקובץ המקומי הוא מגרסה קודמת; הגרסה החדשה ממתינה לסנכרון" |
| earlier version stored, newer failed | `outdated` + `failed` | "עדכון הקובץ נכשל; מוצגת הגרסה האחרונה שנשמרה" |
| earlier version stored, newer too large | `outdated` + `too_large` | "הגרסה החדשה של הקובץ גדולה מהמגבלה הנתמכת (25MB); מוצגת הגרסה האחרונה שנשמרה" |
| nothing stored yet | `pending` | "ממתין לסנכרון הקובץ" (no link) |
| nothing stored, last fetch failed | `failed` | "סנכרון הקובץ נכשל; ייעשה ניסיון נוסף בסנכרון הבא" (no link) |
| above the limit | `too_large` | "הקובץ גדול מהמגבלה הנתמכת (25MB) ולכן אינו נשמר במערכת" (no link) |

Hovering a file names three moments that are easy to confuse - when the source last changed it,
which source version the stored bytes are, and when they were put here. The footer line says
"נתוני ServiceNow נכון ל-…" and its hover names when this activity was published, when the last
synchronisation check completed, and when the last complete comparison did. Other notes:
"הסנכרון האחרון לא הושלם" (the last run did not complete), a failed stream, a stale copy, and -
while a removal waits for confirmation - that something deleted at ServiceNow is still shown.
A *confirmed* removal is simply the file no longer being listed.

## Searching the activities

The coordination page has a search box (`GET /api/activity-coordination/search?q=...`,
`app/services/activity_coordination/search.py`). It searches **every field of every activity**
the board could show - not only the window on screen - in what the copy holds:

* the Change: number, title, description (as text, not markup), team, service, the *labels* of its
  status and type (what the page shows, not the integer behind them) and its classification;
* the **values of its six related tables** (display value, or the raw value when that is what the
  source holds), for rows the source still returns;
* the **names of its files** (files the source stopped returning, and files of another instance, do
  not count).

A query is split on whitespace; an activity matches when **every word** is found somewhere in it,
possibly in different fields, as a case-insensitive substring. `%`, `_` and `\` are ordinary
characters. At least two characters, at most 120 characters and six words. The activities are the
ones the board does not leave out (same cancellation rule). The answer carries up to 100 hits -
what is coming first, nearest first, then what has passed, most recent first - the exact count of
matches, and for each hit *where* it matched (the field or section, and the words around the
match; at most four places). Clicking a hit opens the activity's record; the search stays in the
address bar (`q`), so a reload, Back and a shared link keep it.

It is one more read of PostgreSQL: **a search never reaches ServiceNow**, and the HTTP layer would
refuse it if it tried (`tests/schema/test_activity_record_db_only_api.py`, `TestSearchIsAnotherReadOfTheCopy`).
There is no index: it scans the activities and their related rows. Measured on the development
copy (90 activities, 17 related rows, 8 files) a search takes 5-16 ms; the cost grows with the
number of activities and related rows, and a trigram index would be the next step if a company
instance makes it slow.

What it does not do: no stemming, no fuzzy matching, no phrase quoting, no search of file *contents*
(the bytes), of the approval history, or of fields the record does not show.

## Serving a file

`GET /api/activity-coordination/attachments/{id}/file` reads PostgreSQL and nothing else. Before it
returns a byte it checks, locally: the identity is known for the configured instance, its
activity is in the mirror, it has not been confirmed removed, and bytes are stored. The answer
is **404** (the same for a malformed, unknown, removed or foreign file), or a deliberate local
**409** for a file that is known but whose bytes are not stored (waiting, failed, too large) -
never a fetch, never a redirect to a source address.

* the name, type and length sent are the metadata of the *stored version*, read in the same
  statement as that version, so headers and bytes cannot disagree;
* `ETag` is `"<id>-<version token>"` and `Cache-Control: private, no-cache`: the browser
  revalidates every time, and the server checks that the file is **still available before it
  answers 304** - a removed or replaced file is never served from a stale cache;
* the page puts the version token in the address (`?v=`), so a replaced file is a new address;
* only png, jpeg, gif, webp and bmp are shown in place (`?inline=true`); everything else - SVG,
  HTML, anything - is sent as `application/octet-stream`, `Content-Disposition: attachment`,
  `X-Content-Type-Options: nosniff` and a sandboxing `Content-Security-Policy`;
* no ServiceNow address, credential or authenticated link appears in any payload; record
  responses (including the batch the page loads in the background) carry **no bytes**.

## Deletions

**Incremental scans cannot detect a deletion**: a deleted row has no readable `sys_updated_on`.
There is no dependency on `sys_audit_delete`, and no full inventory scan every hour.
Disappearance is discovered by the **nightly complete reconciliation**, or by any other
complete read of the activity (a refresh for another reason reads all its files).

**Not proof of deletion**: HTTP 401/403, a timeout, a failed or truncated page, a page cap, a
malformed response, a changed or invalid mapping, a suspicious empty section, an unexpected
collapse of the inventory. Each is reported and removes nothing.

* **The comparison only marks; the refresh decides.** Every difference marks its activity waiting.
  The refresh that reads it applies the removals - and holds back the ones that look like a read
  problem.
* **What is applied at once, and what is held back.** A removal is applied immediately when it
  is plausible: some rows or files of an activity that still has others, and not a large share of
  the batch. It is **held back** when an activity's section (or its files) that held rows now returns
  none (an empty page is exactly what a changed ACL or a filtered result looks like), or more than
  `ACTIVITY_CHILDREN_MAX_REMOVAL_FRACTION` of the batch's rows (default 20%, at least five) vanish at
  once, or a whole stream reads empty while the copy holds rows (reported `suspect`).
* A held-back removal is remembered on the activity (`activity_child_state.pending_removals`, with
  when it was first seen), the rows and files **stay listed and served as they were**, the record says
  that a removal is waiting. It is applied only by a later complete read, at least
  `ACTIVITY_CHILDREN_REMOVAL_CONFIRM_MINUTES` (default **360**) after the first, that still reports it; a read
  that sees them again **cancels** it and nothing is rewritten or fetched again.
* **When that later read happens.** The activity is not re-read every hour meanwhile: such a read
  could not decide anything before the time is up. It is read again by **the first ten-minute cycle at or after
  first-seen + 360 minutes** (`refresh.removal_due`) - or sooner if the source reports a real change to the
  activity (an ordinary change marks it waiting, as always). If that read is incomplete (a stream failed), it
  is retried with the usual back-off and stays due; it is not postponed to the next night. Only the *first
  sighting* depends on the nightly comparison.
* **A confirmed removal removes the bytes**: in the same transaction the file gets `missing_at`
  (a tombstone) and its `activity_attachment_content` row is deleted. The file leaves the listing, an
  old address answers 404 - even to a browser holding its `ETag` - and no bytes are kept as a hidden
  archive. (Deleting the row is not a promise of immediate erasure from PostgreSQL's physical storage or
  from backups; no backup-purge is part of this.)
* A file that comes back after a confirmed removal is a new version of work and is fetched again.
* A file re-filed under a table outside the Change domain is treated like a deleted one.

**How long a deletion takes to show.** For a file of an activity in **the files window** (last week to next month):
the next ten-minute cycle - its one list names every file the activity has (see "The files window"). For every other
activity: not within the hour. The nightly comparison finds it (03:00,
within 24 hours; later if a night is missed or failed - the comparison does not run by day). If it is
plausible (the activity keeps other files) it is applied by that same run's refresh. If it looks like a
read problem it is first seen by that refresh and applied by the first ten-minute cycle at or after six
hours later (about 09:00-09:10 the same morning - the revisit above, not the next night). A file deleted at
14:00 is therefore typically gone from here at about 09:10 the next morning, and in the worst case about
thirty hours after it was deleted (24 hours to the next 03:00, six hours, up to one interval) - longer for
every nightly run that fails or is skipped, and longer while the source or its credentials are unavailable.

**What this cannot tell apart.** The copy cannot tell a deletion from a file moved out of the account's
reach or a permission revoked, and does not claim to. A second successful empty read six hours later is
**not proof** that an ACL did not change: an access loss that *persists* past the confirmation time is
applied, because from here it is the same fact. What the guard buys is that a transient empty answer, a
mistaken filter or a failed page never hides or deletes anything.

## The mapping

`activity_child_sources` holds, per section, the verified mapping: the table, the column linking a row to
its Change, the order column, and the columns kept with their labels and types - and the instance it was
verified against. **The synchronisation reads only what is stored.**

Discovery (run on first use, nightly, and by `--discover`) asks the instance's metadata and proposes a
mapping. It adopts the answer on its own only where nothing was decided before. Afterwards:

| What the instance now says | What happens |
| --- | --- |
| nothing changed | nothing |
| the parent column changed, the table vanished, or a kept column changed type | the section is marked **`changed`**, its publication stops, the record says so, and the proposal is stored for a person to read. `--discover --accept` adopts it |
| columns added or removed | **not picked up**: what is kept is an explicit list. The proposal is stored |
| no parent column, or several, and no override | **`unmapped`**: never read on a guess, never shown as an empty table. Name it with `ACTIVITY_CHILDREN_PARENT_OVERRIDES=table=column` |
| a table that was missing appears, or an unmapped one resolves | adopted |
| **the configured instance is not the one the mapping was verified against** | **nothing is read**: the cycle fails with a message naming the sections, until `--discover --accept` verifies them against this instance |

An override is accepted only for a column whose dictionary entry is a reference to `change_request`.
`u_change` is the parent reference; `u_change_action` is an activity-preparation field and is never
mistaken for it. Legacy columns that are not part of the owner's lists are not kept. A schema-check failure
never produces an empty, successful section.

## Honest states

The record never turns "unknown" into "empty":

* `not_synced` - this activity's related data has not been published yet (or a section has no mapping yet);
* `unavailable` / `unmapped` / `forbidden` / `changed` / `error` - as above;
* `loaded` with zero rows is a real, successful answer.

`freshness` on a record says **whether its refresh failed** (`refresh_failed`), whether a change is
**waiting** (`waiting`), whether a removal is **waiting for confirmation** (`removal_pending`), and which
**streams failed in the latest cycle** (`failed_streams`). It carries three different moments:
**published** (this activity), **checked** (the last complete cycle) and **reconciled** (the last complete
nightly comparison). State `fresh` / `stale` (no complete cycle for `ACTIVITY_CHILDREN_STALE_AFTER_MINUTES`,
default 15) / `unknown` (none has ever completed). `sys_updated_on` is never used as the copy's age. A
successful discovery scan never makes a failed download look fresh, and a successful run does not imply
that nothing changed at the source afterwards.

## What freshness means

* A change at the source is normally reflected after **the next successful ten-minute cycle**: at most one
  interval plus the cycle's own length (a few seconds when healthy) for a change to a row or file of an
  activity the copy already holds - the mirror and this job run in the same turn, this one 90 seconds
  later, and the files' bytes follow in the same cycle's last step. A Change that is new at the source is
  in the mirror after the mirror's turn and has its related data in the same turn (before the offset it
  waited for the next one). There is no promise of an hour during failures, backlogs or large imports.
* A start-up synchronisation may reflect it sooner.
* Failures, backlogs, a first backfill and large downloads can extend that; the record says so (a failed
  stream, a stale copy, a file that is waiting or outdated).
* Deletions follow the rules above.
* **A related table is not asked for while the activities gave no output (2026-11-07, the owner's rule).** The
  six related tables and the files list hang on the activities (the Change mirror). In an hour in which no
  activity moved since a table's position, the request is not sent - the position stays and the next read asks
  for everything since. There is no longest age: a change made **only on a related row or a file** (which does
  not touch the activity) is learned when an activity next moves, and not before. The first look of a table and
  the retry of a failed read are always sent. The cycle itself still completes every hour, so the "checked"
  moment above is the cycle's. `DEPENDENT_QUIET_ENABLED=false` asks every table every hour, as before; the
  window of the requests shows, per table, whether the last round sent or skipped its read, and why.
* **User interaction never revalidates against the source.** Opening a record or a file shows what the last
  synchronisation stored, and says how old that is.

## Where the limits of the design are

* **Source reads are not a snapshot.** A batch reads its streams with several GETs; ServiceNow does not give a
  transactional view across them. PostgreSQL publication is atomic per batch, but a change made *between* two
  of the batch's reads can land in one and not the other. It is handled, not prevented: the changed row carries
  a `sys_updated_on` newer than the cycle's window, so the next cycle marks its activity waiting and it is read
  again. Until then a record can briefly mix two moments of one activity.
* **Order of rows.** A table's rows are ordered by its `u_order` column when that column is among the columns
  kept, else by creation time and identity.
* **Authorization.** CloudVision has no sign-in; nothing here adds one (see "Permissions and privacy").
* **Source-version behaviour: partly verified.** The design assumes that replacing a file's content changes its
  `sys_attachment.sys_updated_on` (or creates a new attachment). Read-only evidence from the development
  instance: of the 1,000 most recently updated `sys_attachment` records, 268 have `sys_updated_on` later than
  `sys_created_on` (for example Change attachments updated two seconds after their creation, and system theme
  assets whose record was updated in 2026 though created in 2024) and `sys_mod_count` takes many values, so
  attachment records **do** change after creation and the timestamp advances when they do. That is *not* proof
  for a user's replacement of a Change's file: the ServiceNow UI offers no in-place "replace" (a file is deleted
  and added, which is a new `sys_id` and is handled as a new file), and no owner-made replacement was available
  to observe. A binary change the source does not represent by a changed timestamp is **not detected**, and the
  design does not compensate by downloading every file on every cycle. If this matters, the check is: replace a
  file's content in the demo, then run `--compare N --content` after a cycle (see below).
* **Range requests** are not supported by the file route; a browser downloads or previews the whole file.

## What is stored

Roughly 48 000 rows of related data for 2 000 activities with six tables of four rows, plus about 200 file
records: 50-100 MB with indexes. **The files' bytes now dominate**: at most 25 MiB each, so 200 files are
bounded by 5 GiB and are, for documents and screenshots, typically a small fraction of that (TOAST compresses
what compresses). `--status` reports the bytes stored. They are part of every database backup. Rows of related data
are never deleted by the synchronisation (`missing_at`); a file's *bytes* are deleted when its removal is
confirmed. There is no other purge; a retention policy is a separate decision.

## Permissions and privacy

**What CloudVision enforces today: no per-user authorization.** There is no sign-in, no user identity and no
per-record permission in the API. The supported start-up binds the API to `127.0.0.1`, and CORS admits only the
configured front-end origin - a browser control, not an access control. Whoever can reach the API can read every
record **and every stored file** it serves; this work does not change that and does not add authentication.

The integration account is one account; the copy lets everyone who can open the page see what that account could
read. **Company deployment decision still open:** are all intended CloudVision viewers authorised to see the mirrored
content of these tables - and **the files themselves**? ServiceNow's per-user ACLs do not follow the copy. The
synchronisation keeps only the mapped columns, and never includes the copy in the search or AI indexes. Logs carry
counters, identifiers, versions, error categories and durations only - never a file's content, a name, a credential
or an authorization header.

## Operator commands

```
python -m app.jobs.activity_children_sync --discover [--accept]
python -m app.jobs.activity_children_sync --cycle
python -m app.jobs.activity_children_sync --reconcile [--force]
python -m app.jobs.activity_children_sync --attachments
python -m app.jobs.activity_children_sync --status
python -m app.jobs.activity_children_sync --compare 20 [--activity CHG0030071 ...] [--content]
```

* `--status` reads **PostgreSQL only**: coverage, what is waiting, the mapping per section, freshness, and where the files
  stand - stored (current), outdated, pending, failed, too large, removed; stored bytes; files waiting for bytes and the
  age of the oldest; removals awaiting confirmation; the last cycle's file counters.
* `--attachments` is the manual backfill / repair: only the files' bytes, with a nightly-sized budget, under the same lock,
  resumable and idempotent; it makes no discovery and moves no watermark.
* `--compare N` reads the N most recently published activities from the copy **and** from ServiceNow (GET) and lists
  differences; `--activity` (repeatable; a number or a sys_id) adds named activities, and `--compare 0 --activity ...`
  compares only those. "coverage" differences mean the copy has not caught up, "content" differences mean it is wrong.
  **`--content`** also downloads each of those activities' files from the source and compares **size and SHA-256** with the
  bytes PostgreSQL holds (`match`, `different`, `outdated`, `not_stored`, `not_in_copy`, `not_in_source`, `unreadable`);
  it prints identities and digests, never content or names.

`ACTIVITY_CHILDREN_PARENT_OVERRIDES=table=column,...` names the parent column. It is a decision, and the instance's
metadata is the check on it.

Scheduled runs go through `python -m app.jobs.cloudvision_scheduler`, the same process as the other sources, as two more
jobs: `activity_children_sync` (interval) and `activity_children_reconcile` (cron). A held advisory lock is a skip, not a
failure. Each run's record (`sync_runs.extra.attachments`) carries counters: files examined, new, updated, identical,
failed (by classification), too large, changed meanwhile, bytes downloaded, download and revalidation requests, remaining
work and its oldest age, and why a run stopped early.

## Activating DB-only operation on the demo

1. Apply the migration (`start-cloudvision.cmd` runs `alembic upgrade head`; revision `0034_attachment_content`).
2. Remove any `ACTIVITY_RECORD_SOURCE=live|shadow` from `.env` (the application refuses to start with one) and set
   `ACTIVITY_RECORD_SOURCE=db` explicitly.
3. `start-cloudvision.cmd -Restart` - replaces the backend, frontend and scheduler; PostgreSQL and the E5 container keep
   running.
4. The scheduler's start-up cycle backfills the files; `--status` shows the progress; `--compare 0 --activity <number> --content`
   proves bytes against the source.
5. Verify the running application, not a temporary process: the API's own log carries no `servicenow_request` line (the client
   logs every request it makes, and only the scheduler and manual commands make any).

## Recovery - without enabling user-triggered reads

* **ServiceNow is down or slow**: nothing to do for users - they keep opening everything synchronised. The record says the last
  synchronisation did not complete / the copy is stale. Cycles retry on their own.
* **A file shows "waiting" or "failed"**: it is retried every cycle after its back-off. `--status` lists the counts; `--attachments`
  runs the repair now; the failure classification says why (`http_403` is an access problem to take to the instance's
  administrators, not something this system can change).
* **Bytes are missing or damaged** (restored database, manual deletion): set the file back to work by deleting its
  `activity_attachment_content` row (or whole table); the next run fetches it. No watermark needs to be touched.
* **A mapping stopped the sync** (`changed`, `unmapped`, another instance): read the report of `--discover`, then
  `--discover --accept`.
* **To pause synchronisation**: `ACTIVITY_CHILDREN_SYNC_ENABLED=false`. The page keeps serving what is stored.
* **There is no rollback to live reads.** The old mode opened a file by asking ServiceNow while the person waited; it was removed
  because it contradicts the request policy, and nothing here brings it back as a fallback. Downgrading `0034` drops the stored bytes
  (they can be fetched again) and is only for the test database; reintroducing user-triggered reads would be a new, explicit decision
  of the owner.

## The development demo (verified 2026-10-06, on the running application)

The development instance (`dev285329.service-now.com`) holds the six related tables the owner created for CHG0030071 and, now,
files on four Changes. What was checked, with the client the synchronisation uses and the running application - not a temporary
process:

* **Related tables.** CHG0030071 holds participants 3, preparations 3, execution 4, rollback 3, rollback total 1 and risk 3 in
  PostgreSQL, and `--compare` against ServiceNow finds no difference for it (nor for CHG0030086, CHG0030089, CHG0030093): state, columns,
  row identities in order, totals, kind, raw value and display of every cell, file metadata.
* **Files.** The service account can read these - CHG0030071: `Untitled.png` (13,433 bytes, image/png) and `Document 1.docx`
  (11,342 bytes; the owner added them since the last check); CHG0030086: `AIpage.png` (110,494) and `Document 1.docx` (11,342);
  CHG0030089: `README.md` (1,524); CHG0030093: `Document 1.docx` (11,342). The six files were in the mirror as metadata only; migration
  `0034` left them `pending`, and the scheduler's start-up cycle fetched all six (159,477 bytes, no failure, nothing remaining) without
  moving a watermark.
* **Bytes.** `--compare 0 --activity CHG0030071 --activity CHG0030086 --activity CHG0030089 --activity CHG0030093 --content` downloads
  each file again from ServiceNow and compares it with PostgreSQL: **6 of 6 identical in size and SHA-256** (for example
  `Untitled.png` 13,433 bytes, `5dc4f518...0df4`; `AIpage.png` 110,494 bytes, `e2a9d4dd...e731`; `README.md` 1,524 bytes, `c73a87e8...4730`).
* **Users' operations.** The running API (`ACTIVITY_RECORD_SOURCE=db`, shown in its start-up log) opened the records of three Changes and
  served all five of their files in 0.22 s in all; each record took 21-39 ms and each file 5-16 ms, with **no `servicenow_request`
  line in the API process's log** - it logs every request it makes. The same file open on the previous, `live` process had made two
  ServiceNow requests (the attachment's record, 709 ms; its bytes, 265 ms) and took 1,162 ms. The served bytes match the stored ones, with
  an `ETag` carrying the stored version.
* **Real browser.** The record of CHG0030071 at 1344x752 in Chrome lists the two files, shows the picture's preview from the stored bytes, and
  scrolls (nothing collapses).
* **Not exercised on the demo.** A file in the `pending`, `failed`, `too_large` or `outdated` state (there was none, and ServiceNow is not
  written to): those states are verified through fixtures, in `tests/schema/test_attachment_content_*.py` and
  `frontend/tests/coordinationRecordFiles.test.tsx`. Neither is the field-attachment column (the demo has none on the Change form).

Measured at scale on the isolated test database (2,000 activities, 48,000 related rows, 200 files, the 25 MiB limit): see "Measured".

## Measured

At the repository's representative scale, on the **isolated test database** (never the development one), by
`python -m tests.perf.measure_activity_record_sync` (from `backend/`, with `TEST_DATABASE_URL` - a database whose name ends in
`_test` - and `DATABASE_URL` both set to it; it empties what the synchronisation owns before and after): 2,000 activities, 48,000 related rows (six tables of four rows), 200 files - 140
documents (8-250 KB), 49 screenshots (0.4-3.5 MB), 8 large files (9-18 MB), one of exactly 25 MiB and two above the limit - with the
shipped defaults. The source is an in-memory instance that honours the queries sent and streams the bytes from a generator, so there is
no network latency in these durations: they are the application's own cost; against ServiceNow the downloads and the page reads add
their own time. One run, on the development machine:

| What | Result |
| --- | --- |
| **Initial fill and file backfill** | one cycle, **24.1 s**: 2,000 activities refreshed; 968 source requests - 100 batches x 6 related tables (600 row reads), 100 per-batch file-metadata reads, 45 schema reads, **198 binary downloads**, **25 batched revalidations** (rounds of 8); **246,011,092 bytes** downloaded and stored (246 MiB in the content table); files: **198 stored, 2 unsupported** (above the limit; never requested), 0 failed |
| **An unchanged cycle** | **0.1 s**, **7 requests** (6 related-table cursors, 1 file-metadata cursor), **0 binary requests**, 0 files examined |
| **A cycle after 10 files changed** (5 new bytes, 3 touched with the same bytes, 2 renamed) | 0.32 s; **10 binary requests**, 2 revalidations; 5 stored anew, **5 advanced the version without a rewrite**, **188 unchanged files skipped**; source and local versions equal, bytes equal 10/10 |
| **A batch of 20 records through the application** (the page's background load) | median **35 ms**, 222 KB (40 files listed, no bytes), **15 SQL statements** - the same number for one record - and **none selecting any file's bytes**; 0 requests to the source |
| **A local download** of an 18.4 MB file | 18,406,132 bytes in 0.21 s, SHA-256 equal to the stored one, **0 requests to the source** |
| **Memory** | the process peaked at 144 MiB before the load (the fixture's own data), **210 MiB after moving 246 MB of files** into PostgreSQL - the bytes are staged on disk and published one file at a time, never held together - and 280 MiB after the 18 MB download |

The 246 MB fill is a *worst-ish* first backfill: it fits one cycle's 256 MiB budget here. A first backfill beyond the budget (or a slower
source, which makes the 300-second budget the limit) is several cycles, each saying how far it got; this was not measured against a slow
source. The database cost of keeping the bytes is the files' size (TOAST compresses what compresses; here random bytes do not): 246 MiB for
this set.

## Verified on the development instance (2026-10-06, request-policy audit)

What was *observed*, as opposed to guaranteed by code or covered by a fixture.

**Who asks ServiceNow.** The instance's own transaction log was read (read-only, `GET`, a manual
execution) and compared per ten-minute window with CloudVision's request log:

* On 2026-10-06 from 12:54 UTC (after a restart) the log held, per ten-minute window, 19 (12:50, the part after
  the restart), 28 (13:00, the start-up turn plus one turn), then 19, 19, 19, 19 (13:10-13:40) requests from a
  `python-httpx` client - exactly what the scheduler's own log counts in each of those windows, 0 difference.
  The two windows that differed afterwards (+6 at 13:50, +1 at 14:00) are this audit's own probes. On 2026-10-05,
  07:00-22:00 UTC, the two counts also agree hour by hour (65 = 65, 44 = 44, 46 = 46, ... 436 = 436, 562 = 562);
  the hours that differ coincide with development scripts and tests run by hand, whose requests go to their own
  output, not to the scheduler's log.
* An idle turn *was* 19 requests, in two jobs: the mirror's 11 (two reads each for the Change, incident,
  problem, request-item and group tables, one for `cmdb_ci_service`) and this job's 8 (one per related table,
  two for the Change's attachments); it is now 13 (6 + 7: the files' one request is the window's list), see "One query per page" and "The files window". No file download, no
  dictionary or schema read, no per-activity read.
* The **API process made no request to ServiceNow** in any log inspected (backend log: 0 `servicenow_request`
  lines, 0 `servicenow_policy_violation`), through this session's page loads, filters, records, file reads and
  navigation to every other page, in real Chrome against the real React application
  (`policy_e2e`: 70 API calls, 0 requests; the browser itself made 0 requests to any ServiceNow host).
* A bounded interval of 13 minutes (14:30-14:43 UTC) with a page reload, a record open and three file reads each
  minute (13 reloads, 39 file reads) spanned one scheduled turn: the API made 0 requests; the scheduler made 11
  (mirror, 14:35) and 8 (this job, 14:36:33, **90 seconds later**) = 19, all `context=scheduled`,
  `purpose=delta_scan`, no download.
* **Not CloudVision.** 889 `GET`s on `incident` and `sc_req_item` selecting `number,state` with a
  `javascript:gs.minutesAgo(10)` filter were found in the log since 2026-10-04 (origin application "Security
  Center" for most), sent by a `python-httpx/0.28.1` client from the same source address as CloudVision's own
  requests. The string and that query shape do not exist in this repository or its history (the only
  `minutesAgo` is an unrelated JavaScript helper in a frontend fixture script). In three of the hours where the polls occur (2026-10-06 08, 10 and 11 UTC) the scheduler's
  log has no request lines at all, and no such process was running when checked. It is therefore **not
  attributed to CloudVision, and not attributed to anything else either**: some other `httpx` program on this
  machine, or on another machine behind the same address, used the shared `admin` account. From now on a
  CloudVision request carries `CloudVision-sync/1` in the user agent and cannot be confused with it.
* The UI traffic seen alongside (`/api/now/guided_tours/...`, `/api/now/embeddedhelp/...`, `/change_request.do`,
  `/syslog_transaction.do`, `/syslog_transaction_list.do`, `/api/now/ui/...`, GraphQL) came from browsers; the
  non-browser callers other than `httpx` were `python-requests` (336 `GET /logout_redirect.do`, not from this
  machine's address), one Apache client, and the platform's own scheduled jobs (no user agent).
* Time. The Table API answers in UTC (transaction `sys_created_on` equalled the UTC clock). The instance's default
  time zone property and the integration account's own zone are both empty, so the ~7-hour offset the UI shows
  is the *viewing* account's display zone, not CloudVision's; it was not assumed to be Israel.

**What source-side change does to `sys_attachment`.** See "Where the limits of the design are".

**The files in the demo.** The six files of the three Changes the demo holds were compared with the source
earlier (size and SHA-256 identical). Five file states were also exercised through the real React application
against a scratch database (never the development one), with a fake source: a file that is available, one whose
replacement could not be downloaded (the last stored version is served and the row says the update failed), one
that never downloaded (no link; "the sync failed and will be retried"), one over the 25 MB limit (no link; says it
is over the supported limit), and a file whose removal is held back (still served, with "data deleted in
ServiceNow is still shown until the deletion is confirmed by another full read"). The API made no request to
ServiceNow in any of them.

## Before using the company instance

Demo verification does not establish the company's ACLs, schema or file-column representation. Before the company instance:

1. Set `SERVICENOW_URL` to it and run `--discover`: the mapping stored for the demo is refused until `--discover --accept`.
   Read the report: every section `mapped` with the parent column you expect, or named in `ACTIVITY_CHILDREN_PARENT_OVERRIDES`.
2. Let the first fill and the file backfill complete (`--status`: nothing waiting, nothing "waiting for bytes").
3. `--compare N --content` on a sample that covers all six sections and every kind of file (a file column - whose
   `ZZ_YY<table>` representation was only exercised through fixtures - and the paperclip). Differences of kind `content` must be
   explained before going on.
4. Check what replacing a file's content does to `sys_attachment.sys_updated_on` on the company instance (see "Where the limits").
5. Look at the real size distribution against the 25 MiB limit and the database growth and backup impact of storing the bytes.
6. Let several nights run; check `reconciled_at`, and that no stream was `suspect`.
7. Confirm that every intended viewer may see the mirrored tables and files (see "Permissions and privacy").

## What was not verified

* Against the company instance: everything in "Before using the company instance".
* Against any real instance: that a *user's* replacement of a Change's file advances its `sys_attachment.sys_updated_on` (attachment records are
  seen to change after creation and the timestamp to advance - see "Verified on the development instance" - but no replacement of a Change's
  file was available to observe; fixtures cover the rest); the field-attachment
  (`ZZ_YY<table>`) association of a file (the development instance has no file-attachment column on the Change form - fixtures
  only); behaviour at the 25 MiB boundary against the real Attachment API (verified with an in-memory double and a streaming
  transport that honours the queries and bytes the synchronisation sends).
* The six related tables exist on the development instance only as far as the owner created them for the demo (the company's
  own tables, their ACLs and their volume are unknown); the load figures above come from an in-memory source, not from ServiceNow.
* A first backfill that does not fit one cycle, against a slow source, and the behaviour of the real Attachment API under
  compression and rate limiting: fixtures only.
* Who sent the `minutesAgo(10)` polls of `incident` and `sc_req_item` (see above): not identified. The transaction log was read from the
  integration account; no other source of attribution (a record of which host or process) exists here.
* The whole transaction log was not audited: only rows since 2026-09-29 (the `minutesAgo` query) and since 2026-10-04 12:00 UTC (client and path
  counts) were read, by user agent and parsed path; the reported total of 18,139 filtered Table/Attachment API rows was not reproduced.
