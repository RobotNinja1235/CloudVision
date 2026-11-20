# Time zones

Five things are called "the time zone" here. They are different, and mixing them moves a window
by hours without any error. The code that keeps them apart is `app/services/servicenow/timebase.py`.

| Meaning | Setting | Decides |
|---|---|---|
| Canonical time | none (always UTC) | every stored, compared, counted or keyed instant (`TIMESTAMPTZ`), slot starts, record identity |
| Query literal zone | `SERVICENOW_QUERY_LITERAL_ZONE` (default `Asia/Jerusalem`) | the zone the *time written in the address* of a request is in: `UTC` writes plain text, any other zone writes a `gs.dateGenerate` the instance reads in the API account's zone; the only setting that changes a request |
| Instance zone | `SERVICENOW_TIMEZONE` (default `Asia/Jerusalem`) | how the ServiceNow UI shows an instant; display only |
| API account zone | `SERVICENOW_API_ACCOUNT_TIMEZONE` (empty = instance zone) | the zone of the `display_value` side of a response; display only |
| Viewer zone | `APP_TIMEZONE` (default `Asia/Jerusalem`) | the zone this application shows people and cuts days in; also the nightly job's clock |

Only IANA names are accepted (never `PST`, `IDT` or `UTC+3`); `tzdata` is bundled, so validation
needs no network. A bad value stops start-up, and the message does not repeat the value. Changing the
instance, account or viewer zone never changes a query, a slot or an identity (tests Z07, Z08).

## One hour in both systems (since 2026-11-02)

The ServiceNow instance and the API account show **Israel time**, the zone this application shows. A
person reading an incident in ServiceNow and in CloudVision reads the same hour for the same instant -
in winter UTC+2, in summer UTC+3, and across the two clock changes the same way in both, because both
use the IANA rules for `Asia/Jerusalem`. The four display settings above are all `Asia/Jerusalem` by
default, in `.env.example` and in the code (test Z11, Z14).

**There never was a correction in the code.** Nothing here converts between Los Angeles and Israel
or adds and subtracts hours; the instance used to show another zone and CloudVision never tried to
imitate it. What the system does with an instant, end to end:

1. **ServiceNow to the database.** The instance sends every date-time twice with
   `sysparm_display_value=all`: `value` (UTC) and `display_value` (its screen's zone). CloudVision stores
   `value`, as UTC, and nothing else (`parse_servicenow_datetime`; the display text is never parsed
   into an instant). The activity record keeps its date-times as ISO instants for the same reason
   (`activity_coordination/values.py`).
2. **The database to the screen.** The browser renders an instant in `APP_TIMEZONE`, passed explicitly
   to every formatter - never the browser's own zone (a workstation in another country reads the same
   hour). Day boundaries are cut in SQL with `AT TIME ZONE :zone`, so "today" starts at Israel's midnight.
   The one deliberate exception is the AI page's chat history, whose "today / yesterday" headings are the
   reader's own calendar days (`features/ai/grouping.ts`); every instant that comes from the system
   there - a source's last sync, a request's time - is written in `APP_TIMEZONE` (`useAppTimeZone`).
3. **The application to ServiceNow.** The time written in the address of a request is the instant on
   Israel's wall clock, as a `gs.dateGenerate` the instance reads in the API account's zone (see
   below; since 2026-11-06). It is the only place a clock reading is written for another system.

No step moves an instant. The only difference between the hour in a log line (UTC) and the hour a person
reads (Israel) is Israel's offset, which every request's `sn_time_trace` prints beside it, for the query's
literals, in all the zones.

Test Z18 simulates the instance for four days around each clock change, every 37 minutes: for every
instant, the instance's own screen text equals what this application renders for the instant it stored.

## Comparing the two systems: `servicenow_time_report`

```
python -m app.jobs.servicenow_time_report           # a readable report, no request
python -m app.jobs.servicenow_time_report --json
```

It asks ServiceNow nothing. It puts the clock of this machine beside the database's (both read in the
viewer zone), lists the configured zones, and reads the answers the hourly rounds **already received**
(`servicenow_last_requests`, the answer kept for each table) to prove two things:

* **How the instance shows an instant.** Every date-time of every kept answer has a `value` and a
  `display_value`. The report renders each `value` in the configured account zone and compares it
  with the instance's own text. All equal means the instance's screen and this application show the
  same hour. The offsets seen are listed (`+02:00` in winter, `+03:00` in summer; both appear when the
  answers hold rows from either side of a clock change).
* **How the instance reads the text of a query.** The window `sys_updated_on>=A^sys_updated_on<=B` is
  written in the configured literal zone. Read the same way, every row that comes back has its own
  `sys_updated_on` between `A` and `B`. A row outside is the instance reading the text in another
  zone: the window would sit hours away from the one asked for. It costs nothing - the round asked the
  question anyway.

Exit codes: `0` everything that could be compared agrees, `1` something does not, `2` nothing could be
compared yet. A round whose tables answered with no row says nothing about a clock, so a quiet hour is
"no evidence yet"; run it again after a round with edits (ServiceNow's own job edits the active Urgent
incidents every two hours, so an even UTC hour always has rows).

`python -m app.jobs.cloudvision_doctor` makes the same two checks (`time` group) and also says whether
the instance and the account show the viewers' hour (`one hour in both systems`). A window read in
another zone is a **FAIL** there; a screen in another zone is a warning (it changes only what a person
reads, never what is stored or asked).

## The instance's own clock

The `Date` header of every answer is the instance's clock in GMT, whatever zone it shows people.
`ServiceNowClient.server_date` keeps it and the request log carries it (`sn_server_date`), so the two
clocks can be set side by side from requests that were made anyway. The canary prints it beside ours
with the error it cannot beat (whole seconds plus half the round trip).

## The 37 h 36 m window (2026-10-19)

The log line `sys_updated_on>=2026-10-18 01:30:09 ... <=2026-10-19 15:06:11` is **not** a different clock
against Israel's. 15:06:11 UTC is 18:06:11 in Israel: one instant.

The lower bound is old because it is not a clock. It is the position of the newest row the table has
ever returned (`sync_state.last_successful_watermark` = `2026-10-18 01:35:09 UTC`) minus the 5-minute
overlap. `sys_user_group` has had no change since, so the window keeps growing from that row; every
hour it returns the same 3 rows (stored `2026-10-18 01:35:08` and `01:35:09`), which the upsert counts
as unchanged. A window that started "now" would be the real bug: it would skip rows. Test:
`test_a_window_that_starts_at_the_cursor_is_not_a_window_that_starts_now`.

### Since 2026-10-23: a quiet table's window is empty

The "same 3 rows every hour" above was the cost of anchoring the window at the table's newest row. A
read that reaches the end of its window now closes it (the cursor moves to `T - 1 s - clock skew`), so
the next window starts at `closed - overlap` and a table nobody touched answers with nothing. What
still comes back is a row edited within the overlap before the previous round (once), and the rows
that are *meant* to be asked for every round: the SLA rows that tick (`task_sla`), the journal of the
Urgent tickets still waiting for a first answer, and the attachment list of the activities in the
files list (its absence is how a removed file is noticed).

This is about **which rows** come back. It has nothing to do with the zone of the text: that is the
`SERVICENOW_QUERY_LITERAL_ZONE` measurement below.

## Measured: plain text is read as UTC, a `gs.dateGenerate` in the account's zone

The question "in what zone does the instance read the time written in `sysparm_query`?" has two
answers, one for each form a time can be written in (measured on the demonstration instance):

* **Plain text**, `2026-11-06 15:03:42`, is read as **UTC** whatever zone the account shows people
  (the first two measurements below, and 2026-11-06).
* **`javascript:gs.dateGenerate('2026-11-06','17:03:42')`** is read in the **zone of the API account**
  (2026-11-06, below).

Until 2026-11-06 the system sent only the first form, and the measurements that follow are why it
could. Since then it sends the second, in Israel's clock, so that the address says the hour on the
wall; the first form remains for `SERVICENOW_QUERY_LITERAL_ZONE=UTC` and for the one hour a year in
which Israel's wall clock names two instants. What follows is the history of the first form, then
2026-11-06.

The plain-text measurements, asked of the instance in two different ways, with the same answer:

* **2026-10-23, the canary** (one GET on `sys_user_group`, 05:06:26 UTC, evidence in
  `.runtime/evidence/time_canary.json`): a one-second window written as UTC text found the row stored at
  that instant. The account's display zone was then another one (display minus raw: -7 h); that is how
  the UI shows an instant, not how a literal is read.
* **2026-11-02, after the instance moved to Israel time**, from the answers the hourly round had kept
  (`servicenow_time_report`): see "The measurement of 2026-11-02" below.

So, for plain text, UTC. At 11:06:11 UTC plain text says `11:06:11`; the same instant is 13:06:11 in
Israel. Plain text written in Israel's clock would be read as UTC two hours later (three in summer): it
would lie in the future of the instance's own clock, return nothing, and every change made after the
question was asked would be missed for good. That is why Israel's clock is never written as plain text,
and why the second form exists.

### 2026-11-06: measured again, decided, and built

The owner asked, a third time, that the text of a window be written in Israel's clock ("a round at
the wall's 00:06 shows 22:06 in its address and looks late"). `servicenow_time_report` on that day's kept
answers: *"ServiceNow shows the same hour as this application: yes"*, 27 date-times shown at +02:00/+03:00 =
Asia/Jerusalem, and **36 rows inside their windows, 0 outside - the text is read as UTC**. A window written
in Israel's clock as plain text would therefore lie two hours (three in summer) in the instance's
future: the rows changed in that gap would be skipped for good.

The same evening the owner asked once more, and the question was put to the instance directly (three
read-only GETs on the demonstration instance, no kept answer involved). The newest incident, INC0010173, is
stored at `2026-11-06 15:34:28` (the `value` of its `sys_updated_on`) and shown at `2026-11-06 17:34:28`
(its `display_value`, Israel's clock). Asking for that one row with `sys_updated_on=2026-11-06 15:34:28`
**found it** - in the equality form and in the `>= ... ^ <= ...` form the hourly windows use - and asking
with `sys_updated_on=2026-11-06 17:34:28` **did not**. The account's display zone changes what the instance
*shows*; it does not change how the text of a query is read.

The two layers can be seen on a row nobody touches (INCCV000006, `sys_created_on`):
`sysparm_display_value=false` returns `2026-05-20 00:47:50` (the database, UTC) and
`sysparm_display_value=true` returns `2026-05-20 03:47:50` (the account's zone: +3 h that day, summer time;
+2 h in November). The zone is a setting of the API account (`sys_user.time_zone = 'Israel'`); the
instance's own default (`glide.sys.default.tz`) is empty. A database that stored Israel's clock would repeat
one hour every autumn and lack one every spring; UTC is one line without either.

**The second form.** `sys_updated_on>=javascript:gs.dateGenerate('2026-11-06','19:34:28')` finds the
incident stored at `17:34:28` UTC, and the same expression with `17:34:28` does not: the instance reads
the two strings in the zone of the account. The owner then decided (the same evening) that Israel's
clock is the only clock the product trusts - the people who use it are in Israel - and that the address
of every request must say the hour on the wall, not UTC. So `SERVICENOW_QUERY_LITERAL_ZONE` is
`Asia/Jerusalem` by default and every time in every address is written as the second form
(`timebase.render_literal`, the one place that decides). It had first been advised against, and what
it costs was written down; those costs are what the guards below are for:

* **It depends on the account's zone.** The text is read in the zone of the API account
  (`sys_user.time_zone`, `Israel` here). If that setting were changed, or another account read, every
  window would sit hours away from where it was written and rows would be skipped. Caught, not
  trusted - **the zone guard** (`app/services/servicenow/zone_guard.py`, called by the client for every
  list read): a request that carries the expression and is answered with `sysparm_display_value=all`
  has, for each row, `sys_updated_on` as `value` (UTC) and `display_value` (the account's zone); the
  guard renders the value in the configured zone and compares. A difference raises
  `ServiceNowZoneMismatchError` *before any row is used*, the table keeps its position and is tried
  again next round. It costs no request. It cannot see an empty answer or a one-sided read; the
  doctor (`address time zone is the account's`, `how the instance reads query text`) and
  `servicenow_time_report` read the same evidence from the kept answers.
* **It puts a script expression into every request.** The wire rules (`request_rules`) used to refuse
  every `javascript:`. They now accept exactly one: `gs.dateGenerate('YYYY-MM-DD','HH:MM:SS')`, whole,
  digits only, on a comparison of a time (`>= <= > < =`), naming one instant; anything else is still
  refused. A window is judged by its instants, so a plain bound beside a zoned one is compared
  correctly. A hardened instance may refuse a `javascript:` in a query; **the company's instance was
  not measured** (the sync never touches it from here). If it does, the first round fails loudly, and
  `SERVICENOW_QUERY_LITERAL_ZONE=UTC` is the way back - one setting, no other change.
* **The hour a clock repeats.** On the night the clocks go back, 01:00-02:00 on the wall happens twice;
  a wall-clock text cannot name which. An instant in that hour is written as plain UTC text instead
  (exact), so one bound of one window of the year differs in form from the rest. A hand-written
  wall-clock text in that hour (or in the hour the clocks skip) is refused by the wire rules.

**There is no plain-looking Israel form.** Asked by the owner ("why not simply
`sys_updated_on>=2026-11-06 21:01:09`?"), the instance was given the same ten-minute window around a
platform edit stored at `19:34:28` UTC (`21:34:28` in Israel) in several forms: plain UTC text
(`19:30:00`-`19:40:00`) returned the nine rows; **plain text with Israel's clock** (`21:30:00`-`21:40:00`)
returned none, because it is read as UTC and the window lies in the future; the `gs.dateGenerate` in
Israel's clock returned the nine; an ISO 8601 text with the Israel offset (`2026-11-06T21:30:00+02:00`,
also with the offset glued to a space-separated time, or after a blank) returned none, so the offset is
not honoured; `2026-11-06T19:30:00Z` returned the nine, which is only UTC again. So the choice is the
expression (Israel's clock, the default) or plain UTC (`SERVICENOW_QUERY_LITERAL_ZONE=UTC`); sending
plain text in Israel's clock would silently skip the rows changed in the two or three hours it lies
ahead.

**Measured equal.** For each of the 16 request shapes of the round (the address as the hourly round
sent it, read from `servicenow_last_requests`), as sent and with every lower bound moved seven days
back so that the answers hold rows, the form in Israel's clock and the form in plain UTC were sent
one after the other: the same HTTP status, the same `X-Total-Count`, the same rows, row for row -
including the `^NQ` unions, the dot-walked conditions of the request variables (six times in one
address) and the keyset boundary (`change_request` 85 rows, `incident` 9, `sc_req_item` 6,
`sys_journal_field` 58, `task_sla` 29, the other tables empty in both).

**The first round on the new form (2026-11-06, 20:06 UTC = 22:06 in Israel).** All 16 tables answered
`200`; every window was written as two `gs.dateGenerate` expressions in Israel's clock (six in the
request variables' address), none as plain text, none with a `sysparm_limit`; `incident` asked for
`21:14:56`-`22:06:11` and its nine rows (the platform's edit of 19:34:28 UTC) came back through the zone
guard; no run failed. `servicenow_time_report` on the kept answers: 31 date-times shown in
Asia/Jerusalem, "10 rows inside their window, 0 outside - read as Asia/Jerusalem, as configured";
verdict `agrees`.

**What is shown.** Under every address in the "GET requests" window the window is said again with its
date in the application's zone (`שעון ישראל`); the line adds the UTC of the address only for a bound
that is plain text (the repeated hour, or the zone `UTC`). The note at the bottom of the window says
which form the addresses are in (the API carries `query_literal_zone`). The log lines of the scheduler
remain UTC (their own `+00:00`), as do `sync_runs` and the claims. The test suite runs on the zone
`UTC` (`tests/conftest.py`), the plain form most of it asserts; `test_address_in_israels_clock.py`
pins the Israel form.

### The measurement of 2026-11-02

Taken from the round of 12:06 UTC (14:06 in Israel), the first with `display_value=all` rows after the
instance moved to Israel time, by `servicenow_time_report`:

* **The text of the window.** The round's `incident` request asked for
  `sys_updated_on>=2026-11-02 11:05:09^sys_updated_on<=2026-11-02 12:06:11` (UTC text) and got 9 rows,
  every one with `sys_updated_on` = `11:34:27` or `11:34:28` UTC: inside the window read as UTC. Had the
  instance read the text as Israel time its window would have been `09:05:09 .. 10:06:11` UTC and none of
  these rows would have come back. Together with the 28 `task_sla` and
  3 journal rows of the round before, 37 rows came back inside their window and none outside: **read as
  UTC, as configured**.
* **The screen.** The same answer carries, for each date-time, `value` (UTC) and `display_value` (what the
  instance shows): `sys_updated_on` `2026-11-02 11:34:27` is shown `2026-11-02 13:34:27` (+02:00, winter
  time); `opened_at` `2026-09-19 16:48:39` is shown `19:48:39` (+03:00, summer time, before the clocks
  went back on 25 October); `sys_created_on` `2026-10-04 21:34:56` is shown `2026-10-05 00:34:56`, across
  midnight. 27 date-times, offsets `+02:00` and `+03:00`, every one equal to what `Asia/Jerusalem` makes
  of the stored instant: the instance follows Israel's clock changes, not a fixed offset.
* **The clocks.** The machine and the database read `12:06:50 UTC` = `14:06:50` in Israel, 0.1 s apart.

Run it again whenever the instance's settings are touched; it takes no request.

## The canary: one read, one proof

```
python -m app.jobs.servicenow_time_canary --table incident                # shows the query, sends nothing
python -m app.jobs.servicenow_time_canary --table incident --send         # one GET, on the hourly budget
```

It asks for a one-second window around the stored instant of one old mirrored row, written as UTC
text, `^NQ` a control row, and - when the table holds a third - the newest mirrored row, so the answer
also shows how the account writes an instant of *today*. The control always comes back and shows the
real offset of the API account; every date-time of every returned row is compared with the configured
account zone (not only the control's offset), so a zone that agrees in summer and disagrees in winter
is caught; the window row comes back only if the literal is read as UTC. The instance's clock (the
`Date` header) is printed beside ours. The verdict is kept in `.runtime/evidence/time_canary.json` and
printed. It writes nothing to ServiceNow or the mirror, and it claims the table's request in the
current slot - which the schedule claims for every mirrored table at the start of each hour
(HH:06:11 UTC), so on an installation that is running it needs a table that has not been claimed yet:
stop the scheduler before that moment, run the canary, start the stack again. If the verdict is
`literal_is_not_utc`, plain text is not read as UTC on that instance: both forms in this document
(the plain text of the zone `UTC` and the one repeated hour) rest on it, so do not run the hourly sync
there until the contract has been re-measured. On a new instance this is the proof to run first; on a
running one `servicenow_time_report` is the proof that costs nothing. The canary always writes its
window as plain UTC text, whatever the literal zone is.

## Per-request trace

Every `servicenow_request` log line carries `sn_time_trace`: for each distinct time literal in the
query (at most 6), the text sent, the UTC instant it names under the configured literal zone, and the
same instant in the viewer, instance and account zones - now one and the same hour in the three - and
`sn_server_date`, the instance's own clock. Only timestamps: no identity and no value of a record. A
time in the hour a clock repeats is written as plain UTC text (a wall-clock reading would name two
instants there), and one written by hand in a wall clock that names no single instant is refused by the
wire rules. `sn_query_shape` masks both forms as `<T>`.

## History

Until 2026-11-02 the instance and the account showed another zone (Los Angeles), so the hour in
ServiceNow's screen was about ten hours away from the one this application shows, and the settings
above said so. That is why the query-text measurement of 2026-10-23 is worded as it is; the zone it
names was a display setting then and is Israel now.
