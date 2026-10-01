# Phase 19 — Grafana DCI Ingestion: implementation notes

Status: **Implemented, fixture-verified and live-verified against the demo Grafana.
The first independent review found eight defects (CV-19-001 … CV-19-008); the
second verified all eight fixed and found one more, CV-19-009 (§8). All nine are
remediated with regression tests and await a final check. Not accepted.**
The demo source reports line inventory and up/down status only. It reports no
measurements (capacity, throughput, utilisation, latency) and no sample
timestamps. Those parts of the contract can't be source-verified until a source
that has them is connected (see §7 and the production gates in §9).

This note records the discovered source contract, the design decisions and the
evidence. `PROJECT_SPEC.md` and `PHASES.md` were not edited by this phase.

## 1. Base and scope

| Item | Value |
| --- | --- |
| Base | `3c1bfe9 Complete Phase 18 activity coordination` (committed and pushed by the owner before Phase 19 started) |
| Branch | `phase-19-dci-grafana`, created from that commit |
| Alembic head | `0030_repair_published_projection` before and after. **No migration.** |
| Phase 20 UI | Not implemented. No frontend file changed. |

## 2. Discovered source contract (demo)

Read-only. Two calls, a dashboard GET and a datasource query POST.

| Property | Evidence |
| --- | --- |
| Grafana | Grafana Cloud 13.3, service-account token (Viewer reads succeed) |
| Dashboard | `han62lx`, "DCI Lines Status - Demo", version 13 |
| Panels | Panel 1 "OOB DCI Lines" and panel 2 "Data DCI Lines" run the *same* query. They differ only in a presentation filter (`filterByValue` on `type`) and in the Infinity parser. |
| Datasource | `yesoreyeram-infinity-datasource`, uid `grafanacloud-infinity`, **inline CSV** held in the dashboard |
| Server-side parse | Panel 1 uses `parser: backend`. `POST /api/ds/query` returns one frame, 40 rows, fields `dc, line, peer, status, type` (all strings). Panel 2 uses `parser: simple`, which parses in the browser, so the API gets a frame with **no fields**. Only panel 1 is usable, so it is configured explicitly. |
| Rows | Each of the 20 circuits appears twice, once from each end (`dc`/`peer` swapped) |
| Site identity | `dc` / `peer` values. No separate display label exists. |
| Site list | Custom dashboard variable `dc`, with values `TLV-DC1,TLV-DC2,JLM-DC1,HFA-DC1` |
| Circuit identity | `line` (`DCI-001` … `DCI-020`) |
| Family | `type`: `data`, `OOB` |
| Status | `status`: `up`, `down` |
| Timestamp | **None.** A sample is what the source says at query time. |
| Measurements | **None.** No capacity, throughput, utilisation or latency field. |
| History | **None in the source.** History is what CloudVision records, one observation per circuit per accepted poll. |
| Topology found | 4 sites, 20 circuits, **5 connected pairs** (4 circuits each, 2 DATA + 2 OOB). HFA-DC1↔JLM-DC1 has **no line**, so it is not a pair. |

The demo dashboard is discovery input only. Nothing in production code names a
site, a line, a panel or a dashboard. All of that is configuration (§4).

## 3. Architecture

`backend/app/services/dci/`:

- `config`: source contract from settings.
- `grafana`: read-only HTTP adapter.
- `source`: panel queries to rows, with a completeness check.
- `identity`: site, pair and circuit keys.
- `mapping`: builds a candidate, or rejects it.
- `ingest`: runs the lock, the run record and one publication transaction.
- `health`: line, family and pair state (the only implementation).
- `outages`: outage and recovery derivation.
- `read`: topology, pair and history.
- `runtime`: wiring.

| Concern | Decision |
| --- | --- |
| Source route | `GET /api/dashboards/uid/{uid}` resolves the configured panels' queries. `POST /api/ds/query` executes them server-side, **one request per panel, with the panel's own refIds** - server-side expressions refer to queries by refId, so renaming them would break those panels. Hidden queries are sent (an expression may need them) but their results are not read as inventory. The dashboard is where operators maintain the queries, so CloudVision does not keep a second copy. |
| Read-only guard | `ReadOnlyGrafanaTransport` allows GET, and POST to `/api/ds/query` only. Anything else raises before the network. The datasource query POST executes a query and changes no Grafana resource. |
| TLS | Always verified. There is no setting to disable it. |
| Completeness | Fails closed. Every visible query must have its own result: a missing result or a per-query error inside a 200 response is `partial_source_failure`, and two queries sharing a refId in one panel are rejected before anything is sent. Every returned table must, **on its own**, carry every configured field - two partial tables that between them name every field are not an inventory. A field named twice, a nameless field, a column that is not a list, a non-scalar cell or ragged columns are `response_malformed`. A table with no fields is `query_invalid` (a browser-parsed panel). A complete table with zero rows is a real empty answer. Duplicate panel ids, in the dashboard or in `GRAFANA_DCI_PANEL_IDS`, are rejected. |
| Site identity | Source value, NFC-normalised and trimmed. Sites are the union of line endpoints and the optional site variable. The variable is what lets a site with no line exist. |
| Circuit identity | `link_key` = JSON `[site_a, site_b, line]` in canonical site order. It is **pair-scoped**: a source that numbers lines per pair (`DATA-01` on every pair, as the Phase 20 references show) must not collapse real circuits. It is hashed if longer than 128 characters. |
| Pair identity | Unordered. The public id is `sha256([a, b])[:16]`: stable across database rebuilds and URL-safe. |
| Family mapping | Configured values, matched case-insensitively. An **unknown type rejects the run**; it is never guessed into DATA. |
| Status mapping | Configured values. An unknown or missing status becomes **UNKNOWN**, is counted in diagnostics, and the run still publishes. Two ends disagreeing at one instant gives UNKNOWN. |
| Observation time | The source time field if configured, otherwise the query instant (`metadata.basis = query_time`). |
| Freshness | `DCI_FRESHNESS_SECONDS` (900), evaluated at request time on the server. Exactly at the threshold is still fresh. A stale UP **or** DOWN is UNKNOWN. |
| Family / pair health | CRITICAL if a present family is completely and freshly DOWN. Otherwise UNKNOWN if any present family is unresolved. Otherwise PARTIAL. Otherwise HEALTHY. An ABSENT family is not a failure, and a pair with no lines does not exist. All 24 matrix cells are tested. |
| Publication | Sites, circuits, observations, the `sync_state(grafana, dci)` marker and the run's `succeeded` status commit in **one transaction**. Any failure before that changes only the run record. |
| Reading one publication | Writer atomicity is not reader consistency: under READ COMMITTED each SELECT takes a new snapshot, so a response built from several could straddle a publication. Every DCI route reads through `SnapshotSessionDep` (`app.db.session.open_snapshot_session`): a REPEATABLE READ, READ ONLY transaction, so the sites, pairs, lines, last changes and `published_run_id` in one response describe one publication. Read-only REPEATABLE READ never raises serialization failures, so no retry is needed; both settings are reset when the connection returns to the pool. |
| Rejection rules | Site count ≠ `DCI_EXPECTED_SITE_COUNT`; a row without site/peer/line; a self-loop; one line reported with two families; an unreadable or far-future time; missing fields. |
| Absence | A circuit missing from an accepted inventory is deactivated only after `DCI_LINK_ABSENCE_GRACE_RUNS` (3) consecutive accepted runs. Failed and rejected runs never count. A returning circuit keeps its id and history. A circuit whose site left the inventory is deactivated at once, so topology never references a site it does not return. **During the grace period the circuit is kept but not vouched for**: its effective state is UNKNOWN with `unknown_reason = missing_from_inventory`, however recent its last sample - that sample was not part of the answer the source just gave. |
| Idempotency | `UNIQUE(dci_link_id, observed_at)` with `ON CONFLICT DO NOTHING`. The inserted count comes from `RETURNING`. Repeating the same answer inserts nothing. |
| Sample corrections | Stored samples are **immutable**: the first report of an instant is kept. A re-report of the same instant with a different payload is counted in the run (`observation_conflicts`) and logged, never silently treated as agreement. With the demo this cannot happen (every poll is a new instant). Whether a real source may correct past samples is a production decision (§9). |
| Run audit | `sync_runs` with `run_type = grafana_sync` and `source_table = dci`. The error kind is in `metadata.error_kind`. Diagnostics and provenance (dashboard version, panel ids) are recorded. **Every run ends**: classified failures, rejections, database errors and unanticipated exceptions (`internal_error`) all finish the run as `failed`. A run whose process died is closed as `abandoned` by the next run, which holds the same lock and so knows no other run is live. The Knowledge Sources popup turned "ready" on its own; it now checks existence rather than counting every observation. |
| Scheduler | The existing `GrafanaDomainJob` in `cloudvision_scheduler`, not a new daemon. The default interval is 5 minutes (was an inert 60). `max_instances=1` plus a non-blocking PostgreSQL advisory lock. |
| History storage | Every accepted poll is kept: one row per circuit per poll, about 5.8k rows/day for the demo (≈2.1M/year). No retention or downsampling was added, because no measured query needed it. The history endpoint aggregates in SQL and is bounded to 93 days. |
| Outages | Derived on read from status events (changes, gaps, last in range) plus each line's **carried-in** sample - its last observation within one freshness threshold before the range. Down going into the range is an outage that started before the range, even when the first in-range sample is a recovery. UP→DOWN with no gap is a confirmed start. DOWN after a gap, after UNKNOWN, or first-ever is an unconfirmed start. DOWN→DOWN is the same outage, and gaps inside it are counted. DOWN→UP with no gap is a confirmed recovery. A gap is never downtime: durations are reported as bounds **only when both ends are confirmed and no gap lies inside**. Per-bucket outage starts are counted in SQL from every observation, so they stay complete when the outage list is capped (500 objects, 50,000 events); a line whose events were not read in full contributes no outage objects rather than ones derived from half its history. |
| Metrics | None implemented, because none is source-backed. The API types them as `null` and lists `unavailable_metrics`. |

## 4. Configuration

All new settings are in `.env.example`.

- **Grafana access:** `GRAFANA_URL`, `GRAFANA_SERVICE_ACCOUNT_TOKEN`, `GRAFANA_SYNC_INTERVAL_MINUTES`, `GRAFANA_REQUEST_TIMEOUT_SECONDS`.
- **Source contract:** `GRAFANA_DCI_DASHBOARD_UID`, `GRAFANA_DCI_PANEL_IDS`, `GRAFANA_DCI_SITE_VARIABLE`, `GRAFANA_DCI_FIELDS`, `GRAFANA_DCI_FAMILY_VALUES`, `GRAFANA_DCI_STATUS_VALUES`.
- **Thresholds:** `DCI_EXPECTED_SITE_COUNT`, `DCI_FRESHNESS_SECONDS`, `DCI_LINK_ABSENCE_GRACE_RUNS`.

The local `.env` points at the demo: dashboard `han62lx`, panel `1`, site variable `dc`. Credentials alone do not enable the job. Without a dashboard and panels it reports `disabled / not_configured` and names the missing settings.

## 5. API (for Phase 20)

| Route | Returns |
| --- | --- |
| `GET /api/dci/topology` | `as_of`; `source` (configured, `published_at`, `published_run_id`, age, threshold, `is_stale`, last attempt with error kind, expected/actual site count); `sites[]`; `pairs[]` — only pairs with ≥ 1 active circuit — with `state`, `reason`, line/DATA/OOB counts, per-family summary, newest/oldest observation, `is_stale`, `throughput: null`, `latency: null`; `available_metrics: []` |
| `GET /api/dci/pairs/{pair_id}` | Same `source`, the pair summary, and every circuit (DATA first) with effective `state`, `reported_state`, `unknown_reason` (`no_observation`, `stale`, `reported_unknown`, `missing_from_inventory`), `observed_at`, age, `is_stale`, `last_change {from_state, to_state, not_before, at}` and `null` measurements. Malformed or unknown id → 404 |
| `GET /api/dci/history?from&to&timezone[&pair]` | Shared Phase 12 range contract, half-open. Hourly buckets for ranges up to **3 local days** (UTC hours); daily buckets up to **93 local days** (application-zone midnights, so 23/25-hour days are real; both limits are local calendar days, so a range crossing a clock change is not refused for its extra hour). Per bucket: observations by status, lines observed, lines down, outage starts (complete regardless of any cap). Plus `outages[]` (≤ 500; `outages_truncated` when the list is incomplete for either cap), `available_metrics: []` and `unavailable_metrics`. Over 93 days or reversed → 422 |

The two current-state routes evaluate freshness at request time. A page left
open turns grey on its next refresh without computing anything itself.
`published_run_id` identifies the publication a response describes - within one
response it is guaranteed consistent with the data (snapshot read), and across
two responses it lets a client tell a genuine refresh from a contradiction.

## 6. Evidence

**Live, read-only, demo Grafana → development database** (`python -m app.jobs.sync_grafana_dci`):

- `--dry-run` reports 4 sites, 20 circuits and 5 pairs. The site pairs without lines are `[HFA-DC1, JLM-DC1]`, and `duplicate_rows = 20`, one per reversed row.
- `--confirm`, run 3640, published 4 sites, 20 links and 5 pairs, with 17 UP and 3 DOWN. This run reported `observations_inserted = 0` and `records_inserted = 0` even though 20 rows were written. The cause was a `rowcount` bug, fixed by switching to `RETURNING`. The audit row was left as recorded.
- `--confirm`, run 3641, reported `links_inserted = 0` and `observations_inserted = 20`.
- A source-to-API reconciliation, run against a separate Phase 19 API on port 8001, found that the source pairs equal the API pairs. For every pair, the source line set equals the pair-detail line set in label, family and state. `DATA + OOB = line_count`, and the detail count equals the summary count. The token appears nowhere in any response.
- The resulting pair states were PARTIAL for HFA-DC1↔TLV-DC1 (DCI-010 DATA down), HFA-DC1↔TLV-DC2 (DCI-019 OOB down) and TLV-DC1↔TLV-DC2 (DCI-004 OOB down). JLM-DC1↔TLV-DC1 and JLM-DC1↔TLV-DC2 were HEALTHY. HFA-DC1↔JLM-DC1 is absent.
- History shows the three down circuits as outages with an **unconfirmed** start. Their first observation was already DOWN, which is exactly the case the rule is for.
- **After the remediation (§8)**, against the scheduler's accumulated development data: `--dry-run` still validates (40 rows, 20 circuits, 5 pairs, HFA-DC1↔JLM-DC1 absent) under the stricter per-table checks, and the source-to-API reconciliation, run against a separate API with the remediated code, matches every pair and line again. A two-hour history window now reports the three long-down circuits as outages that **started before the range** (carried in), with zero outage starts inside it - previously the first in-range sample would have been counted as a new start.

**Automated** — see the final report for exact commands and counts:

- `tests/services/dci/`: config, adapter/source (including malformed, ambiguous and split tables and duplicate query ids), mapping, health (the full matrix), outages (including carried-in outages and gap-aware durations), history bounds in local calendar days, and log redaction on the job and scheduler-fallback paths. No database.
- `tests/core/test_logging.py::TestSecretValuesNeverReachALine`: secret values and credential-shaped text scrubbed from both formatters' output, traceback included.
- `tests/schema/test_dci_ingestion.py`: publication, idempotency, sample conflicts, rejection/failure preservation, malformed sources that must not advance absence, unanticipated errors, abandoned runs, the absence grace, reactivation and site removal. PostgreSQL, one rolled-back transaction per test.
- `tests/schema/test_dci_read.py`: topology, reconciliation invariants, freshness, missing-from-inventory lines, pair detail, history (hourly, half-open, DST daily, pair scope, decommissioned lines, carried-in outages, totals beyond both caps, bound) and the HTTP contract. PostgreSQL.
- `tests/schema/test_dci_committed.py`: what only shows across connections and real commits - the snapshot session's isolation and read-only mode, a publication interleaved inside a topology and a pair-detail response (with a READ COMMITTED control proving the test sees the split it guards against), and run records read back from a fresh connection after malformed, unanticipated and mid-publication failures and after an abandoned run.
- `tests/sync/test_scheduler.py`: configured/unconfigured job, outcome mapping, isolation from ServiceNow.

## 7. What is not verified, and why

- **Measurements.** The demo source has none, so nothing is claimed. Adding a metric means validating its unit, scope, direction and aggregation against a real source first (Phase 25 or a richer dev source). The API shape already reserves the fields as `null`.
- **Source sample time.** The demo has no time field. The optional `time` role (epoch ms or ISO-8601) is implemented and fixture-tested, not source-tested.
- **Production query shapes.** A Prometheus-style source may omit a series when a line is down, or interpolate dashboard variables (`$dc`) that the API cannot resolve. A datasource named by a variable is rejected explicitly. Whether a production query returns the complete inventory must be checked at cutover.
- **Retention.** Every poll is kept. Retention or downsampling should be decided on measured volume, not in advance (§9).
- **Runtime.** After the first report the owner restarted the runtime with the canonical scripts; the scheduler publishes every five minutes and port 8000 serves `/api/dci/*` (the independent review confirmed both). The remediation in §8 reaches that runtime only after the next restart.

## 8. Independent review and remediation

The independent review reproduced eight defects against real PostgreSQL and the
production code paths. Each is fixed at the layer that owned it, and each has a
regression test that encodes the review's own reproduction.

| Finding | Severity | Defect | Fix | Regression |
| --- | --- | --- | --- | --- |
| CV-19-001 | P1 | A circuit missing from accepted inventories stayed UP (or DOWN) through the grace period, keeping its pair HEALTHY | `health.effective_line_state(listed=…)`: not listed ⇒ UNKNOWN / `missing_from_inventory`, reported state kept for diagnosis | `TestMissingFromInventory` (omissions 1, 2, 3; previous DOWN; failed intervening poll; reappearance) |
| CV-19-002 | P1 | One response could mix two publications - edges whose endpoints were not in `sites`, or a `published_run_id` not describing the data | `SnapshotSessionDep` on every DCI route: REPEATABLE READ, READ ONLY | `TestOneResponseOneSnapshot` (topology and pair detail, publication committed mid-response through the real route) plus a READ COMMITTED control that must split |
| CV-19-003 | P1 | Duplicate field names silently overwrote values; required fields spread over incomplete tables were accepted as an (empty) inventory and could deactivate every circuit | Per-table validation in `source`: unique, named fields; every table carries every configured field; typed columns and scalar cells | `TestAmbiguousTablesAreRejected`; end to end, three split-table polls leave all circuits active with `missing_runs = 0` |
| CV-19-004 | P2 | An outage with an internal evidence gap reported a confirmed minimum duration | No duration bounds when `evidence_gaps > 0` | `TestOneOutageNotMany::test_a_gap_inside_an_outage_is_never_counted_as_downtime` |
| CV-19-005 | P2 | An outage entering the range vanished when its first in-range sample was the recovery | Carried-in sample seeds the walker; also covers UNKNOWN and no in-range sample | `TestCarriedIntoTheRange` (unit) and the two carried-in history tests (PostgreSQL) |
| CV-19-006 | P2 | Bucket outage counts were computed from the capped outage list (500 of 501) | Starts counted in the bucket SQL with the walker's definition; lines read only in part are excluded from the objects | `TestTotalsDoNotDependOnCaps` (501 outages; event cap) |
| CV-19-007 | P2 | Malformed frames raised unclassified exceptions and left runs `running` | Typed validation → `response_malformed`; a catch-all ends the run as `internal_error`; the next run closes `abandoned` ones | `TestEveryRunEnds`, read back through a fresh connection |
| CV-19-008 | P2 | Two queries with one refId became one result id; a missing required result went unnoticed | Per-panel requests with original refIds; duplicate or missing refIds rejected; every visible query must have its own result | `TestQueryIdentity`, `test_a_visible_query_with_no_result_is_a_partial_failure` |
| CV-19-009 | P0 | *(second review)* The new catch-all logged a traceback with `logger.exception`, and both formatters appended the raw exception text - so an unanticipated exception quoting the token printed it, although the stored `error_summary` was redacted | Redaction moved to the last step of **both** formatters (`app.core.logging.redact_text`): the whole formatted line - message, every extra value however nested, and the rendered traceback including chained causes - is scrubbed of every registered secret value (JSON-escaped form too) and of credential-shaped text (URL userinfo, long `Bearer`/`Basic` values, `glsa_` tokens). `configure_logging` registers every `SecretStr` in the settings and a URL's password; the DCI service, client and job register the token they use. Tracebacks stay - they are still the diagnosis. This covers every `logger.exception` in the application, the scheduler's `run_job` fallback included | `TestSecretValuesNeverReachALine` (both formatters, chained traceback, nested extras, settings registration, unregistered credential shapes, prose and short values left alone); `test_log_redaction.py` (job crash and scheduler fallback); `test_an_unexpected_error_does_not_print_the_token` (the review's own service-path reproduction). With `redact_text` disabled, 9 of these fail. |

Also addressed from the review's hypotheses: same-instant sample disagreements are
now counted (`observation_conflicts`) rather than silently ignored, and the
Knowledge Sources DCI check no longer counts the whole observation table.

From the second review's hypotheses:

* **"93 days" is 93 local calendar days.** The bound and the hourly/daily switch
  are measured on the range's own wall clock (`read.within_local_days`), not in
  elapsed hours. Otherwise the shared "last three months" preset - 93 local
  days that cross the autumn clock change and so last 93 days and one hour -
  would be refused every winter. Pinned in `test_history_bounds.py`.
* **The volume figures are repeatable.** `scripts/benchmark_dci_history.py`
  loads a synthetic inventory at a chosen circuit count and history length
  inside one rolled-back transaction, times the production read functions
  (first run and median of the rest, all runs printed) and, with `--show-plan`,
  prints the plans of the two history statements. It states what it does not
  measure: cold cache and concurrent load.

The review's full-suite run "stalled" on an advisory lock with pytest-randomly
disabled. Reproduced with the same options: the waiting test is
`tests/schema/search/test_company_knowledge_freshness.py::TestCompanyWritesJoinTheBarrier::test_every_write_waits_for_an_exclusive_cutover`,
which holds the source-publication barrier exclusively on purpose and expects
each of its parametrised writes to give up after the 30-second publish wait
(`DEFAULT_PUBLISH_WAIT_SECONDS`) - several minutes by design, not a deadlock.
The same deterministic-order run then completed: **5,182 passed, 0 failed, 0
skipped** in 19 min 09 s.

## 9. Production gates (before company deployment)

Demo success does not prove company-source compatibility. Each of these needs
evidence from the company Grafana before Phase 19 can be accepted there:

1. **Complete inventory during failure.** A down circuit must stay in the query
   result. A Prometheus-style series that disappears when a line fails would be
   read as absence and, after the grace period, decommissioning.
2. **Dashboard variables inside query expressions.** Datasource variables are
   rejected; a `$var` inside a query expression is forwarded and not resolved
   server-side. Company queries must be written to need no dashboard variable.
3. **Stable identities.** Identity is the source's site and line labels. A source
   with separate stable ids and display names needs an explicit mapping
   contract, including rename and endpoint-change behaviour.
4. **Sample corrections.** Today samples are immutable and conflicts are
   counted. Whether the company source corrects past samples - and whether the
   latest report should then win - is an owner decision.
5. **Metrics.** Capacity, throughput, utilisation and latency need validated
   units, scope, direction and aggregation before any is served.
6. **Retention and volume.** At five-minute polling: 20 circuits ≈ 2.1 million
   observations a year; 200 ≈ 21 million; 2,000 ≈ 210 million. A 93-day history
   request at 2,000 circuits covers ≈ 53.6 million samples, and response caps do
   not bound the window work that derives events.

   **Measured** (200 circuits × 93 days = 5,356,800 observations in
   `cloudvision_test`, one transaction, rolled back; production read functions;
   `work_mem = 4MB`; warm cache, one client). Reproduce - or re-run at the
   company's circuit count - with `python scripts/benchmark_dci_history.py
   --circuits 200 --days 93 --show-plan`:

   Script run (PostgreSQL 16.15, `shared_buffers` 128MB; first run, then median
   of the rest, three runs each):

   | Read | First | Median |
   | --- | ---: | ---: |
   | Topology (latest sample per circuit) | 43 ms | 7 ms |
   | Pair detail, 40 circuits (last change over full history) | 692 ms | 640 ms |
   | History 3 days, all circuits (hourly) | 304 ms | 285 ms |
   | History 30 days, all circuits (daily) | 3.1 s | 3.1 s |
   | History 93 days, all circuits (daily) | 22.0 s | 21.8 s |
   | History 93 days, one pair (daily) | 2.0 s | 2.0 s |

   The first hand-run measurement (best of 2–3) agreed within 10 % (e.g. 23.3 s
   for the 93-day case).

   `EXPLAIN ANALYZE` of the 93-day case (`--show-plan`): each of the two
   history statements reads all 5.36M rows through `uq_dci_observation_point`
   (index scan ≈ 7.6 s and ≈ 9.3 s, heap fetches in `(link, time)` order for the
   window functions; 12.6 s and 11.4 s in total); the bucket count additionally
   sorts to disk (`external merge`, 194 MB). Cost is linear in stored samples, so it
   scales with circuits × days. At demo scale (20 circuits) the same 93-day
   request is roughly a tenth of that. Topology and short-range history stay
   fast at 200 circuits.

   The decision this evidence supports - not taken here, because each option is
   a schema change with a write cost: per-circuit hourly rollups (counts by
   status and outage starts) maintained at publication, so long ranges read
   hours instead of samples; or a covering index on `(dci_link_id, observed_at)
   INCLUDE (status)` for index-only scans; plus a retention period for raw
   samples. Which one depends on the company circuit count and the ranges Phase
   20 actually offers.
7. **Operational status.** Knowledge Sources "ready" means DCI data exists, not
   that it is fresh. Freshness is `source.is_stale` on the topology.

## 10. Contract revision, 2026-10-01: how many lines are left, and when one fell

Requested by the owner after the Phase 20 page shipped. Lines of this kind rarely
fail, so *that* a line is down says little; what a failure means is **how many
lines of the same family are still up**. The pair states and the API were revised
to say that. No migration; Alembic head is unchanged by this revision.

**Family states.** A family with some lines down and exactly one up is now
`AT_RISK` (the next failure is an outage); two or more up is `PARTIAL`
(redundancy remains). `UP`, `DOWN`, `UNKNOWN` and `ABSENT` are as before, and
`UNKNOWN` still wins over both when any line has no fresh state.

**Pair states.** `AT_RISK` is new. Precedence, worst first: `CRITICAL` >
`AT_RISK` > `UNKNOWN` > `PARTIAL` > `HEALTHY`. `CRITICAL` keeps its wire name and
its meaning - a family has no line left - and is shown in the UI as **`השבתה`**;
only the label changed. New reasons: `data_family_last_line`,
`oob_family_last_line`, `all_families_last_line`. `family_partial` now means
"lines are down and at least two remain in every family".

**`down_lines`.** Every pair summary (and the pair of the detail response) carries
the lines that are down now: `{key, display_name, family, since, since_confirmed}`.
`since` is the first DOWN report of the line's *current* run - after the latest
report that was not DOWN - so a line that flapped ten times shows only its last
fall. `since_confirmed` is true when an earlier report had the line up, so the
fall happened after it; false means `since` is only the first time anyone saw the
line, and the page says so ("נצפה לראשונה למטה"). It is one query for however many
lines are down (two probes of the existing unique index
`(dci_link_id, observed_at)` per down line) and is bound with an expanding
parameter, never interpolated. The list and the family `down` counts are made from
the same readings; the frontend validator refuses a response where they disagree.

**Files.** `app/services/dci/contract.py`, `health.py`, `read.py`;
`app/schemas/dci.py`. Tests: `tests/services/dci/test_health.py` (the tiers and
the precedence), `tests/schema/test_dci_read.py` (against PostgreSQL: when a
line fell, only the last fall of one that flaps, `since_confirmed`, and that a
line that never fell costs no lookup).

**Needs the independent re-check.** This phase awaits its final review, and this
is a contract change after the review began: the reviewer should re-run the
state-matrix and read-contract checks against the revised rules. `PROJECT_SPEC.md`
§27.5.5 was **not** edited (the owner asked for the specification and `PHASES.md`
to stay as they are), so its state matrix still lists four pair states; the
carry-forward for the later specification pass is: add `AT_RISK`, rename
`CRITICAL` to the owner's "outage" wording in the UI column, and add `down_lines`.

## 11. Contract revision, 2026-10-01: finer history for hour ranges

The owner added hour presets to the DCI page ("שעה אחרונה", "3 שעות אחרונות", "12 שעות
אחרונות") and a custom range that holds a time as well as a day. An hourly bucket over
"the last hour" is one or two bars and says nothing, so the history now gets finer as
the range gets shorter. No migration; the Alembic head is unchanged.

**Buckets follow the elapsed span of the requested range**, not calendar days:

| Span | Bucket (`bucket` on the wire) | Bars |
| --- | --- | --- |
| up to 3 hours | `five_minutes` | at most 36 |
| up to 12 hours | `fifteen_minutes` | at most 48 |
| within `HOURLY_UP_TO` (3 local days) | `hour` | about 72 |
| longer (up to `MAX_HISTORY_DAYS`, 93) | `day` | at most 93 |

Five minutes is the finest bucket that can hold an observation, because the source is
read every five minutes. The two new buckets are aligned to the **epoch**, not to a
zone - `to_timestamp(floor(extract(epoch FROM observed_at) / step) * step)` - so they are
the same instants whatever the application's zone and never straddle an hour; the first
bucket may begin before the range does, as an hour already could. A bucket with no
observation is still "no evidence", never zero.

The response schema's `bucket` literal has the two new values (`app/schemas/dci.py`) and
the frontend validator accepts them (`api/dciValidate.ts`); the page labels them "לפי 5
דקות" and "לפי רבע שעה". Files: `app/services/dci/read.py`, `app/schemas/dci.py`. Tests:
`tests/schema/test_dci_read.py` (the thresholds at their edges - one minute, exactly
three hours, three hours and a minute, exactly twelve - and the aligned instants, and
the endpoint's `five_minutes` answer for an hour).

The independent re-check of this phase (§10) should include this table.
