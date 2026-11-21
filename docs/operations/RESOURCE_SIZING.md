# What CloudVision needs to run: RAM, CPU, block storage, object storage

Written 2026-11-10 for the owner's request of resources for the company deployment. The inputs are the
owner's own record counts for **twelve months** of the company's ServiceNow; every per-row size is
**measured** on the owner's own database (`cloudvision_fresh_20261019`, built from the development
instance) unless it says *assumption*. Nothing here is a benchmark of the company's machine: replace an
assumption with a number from the company and the table below recomputes by hand.

## 1. The answer

| Resource | Ask for | Minimum that still works | Why, in one line |
|---|---|---|---|
| **RAM** | **16 GB** | 12 GB | the embedding model alone is 6.8 GB resident (measured) |
| **CPU** | **8 vCPU** | 4 vCPU | the first search index of ~86,000 chunks is the only heavy job: ~1.5-2 hours on 8, ~4 on 4 |
| **Block storage** | **50 GB** (a 20 GB system disk and a 30 GB data disk) | 30 GB | the database is **2.1 GB** after the first sync; the rest is the system, the model and headroom |
| **Object storage** | **20 GB** | none | CloudVision keeps its files in PostgreSQL; object storage is only for the backups |

The language model is **not** counted: in the company deployment the assistant reaches an approved internal
gateway (`AI_LLM_*`), not a model on this machine. A model of 8 billion parameters on the same machine would
add about 10 GB of RAM (or a GPU).

## 2. The inputs

| Table | Records (12 months) | Where they go |
|---|---|---|
| `sc_req_item` (requests) | 40,000 | the mirror, the source records, the request variables, the search index |
| `incident` | 17,000 | the mirror, the SLA matches, the first responses, the search index |
| `change_request` (activities) | 500 | the mirror, the related tables (about 16 rows each), the files, the search index |
| `problem` | 150 | the mirror, the search index |
| `sys_journal_field` | 152,000 | **read, not stored**: only the first answer of each Urgent ticket is kept (the demonstration; **not read by the company since 2026-11-19**) |
| `task_sla` | 20,000 | the staging table and the incident-to-SLA table (the earlier two-definition design; the company's four-definition read is section 8b) |

The tables the owner did not list, added from their dependencies: `source_records` (one identity per
mirrored row), `request_item_variables` (one per request), `incident_sla_checks` (one per incident),
`incident_first_responses` (the Urgent tickets - assumed a tenth of the incidents), `activity_child_rows`
(measured: 16 related rows per activity), the activity files (**assumption: 1,000 files**, the owner gave no
figure) with their bytes, `search_documents` and `search_chunks` (one vector of 1024 numbers per chunk;
**assumption: 1.5 chunks per record**, the demonstration has 1.0 on short texts), and what only grows with
time: `sync_runs`, `servicenow_dispatches`, `servicenow_request_claims`, the DCI observations of Grafana and
the assistant's conversations (all at the rates measured over 22 days).

## 3. The database

| Table | Rows | Bytes a row | MB | Basis |
|---|---:|---:|---:|---|
| `sc_req_item` | 40,000 | 4.5 KB | 176 | measured 3.4 KB, plus longer text |
| `incident` | 17,000 | 8 KB | 133 | measured 3.8 KB, plus the comments and work notes of the journal fields |
| `change_request` | 500 | 8 KB | 4 | measured 5.0 KB, plus longer text |
| `problem` | 150 | 8 KB | 1 | measured 5.5 KB, plus longer text |
| `source_records` | 57,650 | 0.7 KB | 39 | measured |
| `request_item_variables` | 40,000 | 1.0 KB | 39 | measured |
| `servicenow_feed_rows` (`task_sla`) | 20,000 | 0.95 KB | 19 | measured |
| `incident_slas` | 20,000 | 0.74 KB | 15 | measured |
| `incident_sla_checks` | 17,000 | 0.45 KB | 8 | measured |
| `incident_first_responses` | 1,700 | 1 KB | 2 | assumption: a tenth are Urgent |
| classifications, history | 3,000 | 1 KB | 3 | measured, order of magnitude |
| `activity_child_rows` | 8,000 | 2.5 KB | 20 | measured, 16 per activity |
| activity files, metadata | 1,000 | 0.5 KB | 0.5 | assumption |
| **activity files, bytes (in PostgreSQL)** | 1,000 | 642 KB | **627** | assumption: 1,000 files at the measured average |
| `search_documents` | 57,650 | 1.5 KB | 84 | measured |
| `search_chunks` (vector and text) | 86,475 | 7 KB | 591 | measured 6.8 KB |
| `sync_runs`, dispatches, claims (a year) | 243,000 | 0.55 KB | 130 | measured rates |
| DCI observations (a year) | 970,000 | 0.29 KB | 275 | measured rate |
| assistant conversations (a year) | 6,500 | 3.5 KB | 22 | measured rate |
| last requests (two phases, 200 KB of answer each) | 40 | 200 KB | 8 | ceiling |
| **Total** | | | **2,195 MB = 2.1 GB** | heap, indexes and TOAST |

Three things move this number most, and all three are the owner's to give: **the files** (627 MB of the 2,195
are the bytes of files - one thousand files is a guess; each file is at most 25 MB, `MAX_FILE_BYTES`), **the
length of the texts** (the incident and request rows), and **the search chunks**. If the activities carry
five times as many files, add 2.5 GB. The journal is not in the table: its 152,000 entries are 33 MB on the
wire (four fields each) and none is stored.

The search has no vector index: a question scans every vector (86,000 × 4 KB = 350 MB) and costs one core
for a few tenths of a second. It wants those pages in memory - they are a part of the 3 GB the database is
given below.

## 4. RAM - 16 GB

| Part | GB | Basis |
|---|---:|---|
| The embedding service (TEI, `multilingual-e5-large-instruct`, CPU) | 6.8 | **measured**, the running container |
| PostgreSQL: `shared_buffers` 2 GB, `work_mem` and the page cache of the 2.1 GB | 3.0 | `shared_buffers` default is 128 MB; 25% of what the data needs |
| The API (uvicorn), four workers | 1.0 | measured 70 MB idle each; 250 MB under load |
| The scheduler and its sync (1000-row pages; at most 0.5 GB during the first sync) | 0.5 | measured 66 MB idle |
| Operating system, the static frontend, logs | 1.5 | |
| **Subtotal** | **12.8** | |
| **Ask for** | **16** | a fifth of headroom |

## 5. CPU - 8 vCPU

The steady state is light: the hourly sync is about two hundred requests a day and a few hundred rows; the
API answers a dashboard in milliseconds. The one heavy job is the **first search index**: ~86,000 chunks.
Measured on the owner's machine (a 20-core desktop, 8 threads for the service): **22 chunks a second**, so
about 65 minutes; a server's vCPU is slower, so plan 1.5-2 hours on 8 and ~4 hours on 4. After that, ~160
records a day embed in seconds. Count: PostgreSQL 2, API 2, scheduler 1, embeddings 4 (the service is
configured for 8 threads).

## 6. Block storage - 50 GB

| Disk | GB | What |
|---|---:|---|
| System | 20 | the operating system, the Python environment (1.2), the container images (about 2), **the 2.1 GB embedding model**, the logs |
| Data | 30 | PostgreSQL: 2.1 GB after the first sync, ~4.3 GB after a year of the hourly sync, WAL (up to 1.5 GB), the room `VACUUM`, `REINDEX` and a dump need (about the size of the data again) |

At the measured growth (about 2 GB a year) the data disk lasts the better part of a decade; the headroom is
for the files, if there are more than assumed.

## 7. Object storage - 20 GB

CloudVision does not use object storage: the files' bytes are in PostgreSQL (`activity_attachment_content`),
the exports it reads are local files. Ask for object storage for the **backups**: a compressed dump is about
1.1 GB today (the files' bytes do not compress) and ~2 GB after a year; fourteen copies (a week of dailies,
four weeklies and three monthlies) are about 20 GB. Every further copy is about 1.5 GB.

## 8. The two SLA definitions - what `Resolved Incident` costs

An incident gets one of two definitions when it opens: `Priority Critical - Iron Swords` if it was opened as
Urgent, `Resolved Incident` otherwise. `task_sla` is asked for those two only, in the **same** one request an
hour (no extra GET). A `task_sla` row costs 1.7 KB of database (`servicenow_feed_rows` 0.95 KB and
`incident_slas` 0.74 KB), so:

| | Rows (assuming a tenth Urgent) | Database |
|---|---:|---:|
| `Priority Critical - Iron Swords` | ~1,700 | ~3 MB |
| `Resolved Incident` | ~18,300 | ~31 MB |
| both (the owner's 20,000) | 20,000 | **33 MB** |

In the first sync it is 20 requests of 1,000 rows. In memory it is one page of ~0.3 MB. It adds nothing to
the processor worth naming: **`Resolved Incident` costs about 31 MB of disk and nothing else.**

## 8b. The company's first answer from the four Priority SLAs (2026-11-19)

Sections 3 and 8 priced the earlier design (the two definitions staged, `Resolved Incident` included, and the
journal read for the Urgent tickets). The company now reads the first answer of **every** ticket from the
completed rows of `Priority Low`, `Priority Moderate`, `Priority High - Iron Swords` and `Priority Critical -
Iron Swords`, and keeps **one row per ticket** (`incident_sla_responses`: the key and three moments).

| | Rows | Database |
|---|---:|---:|
| `task_sla` rows read in the first sync (the owner's year; none is kept) | 67,280 | 0 |
| `incident_sla_responses` (one per ticket answered) | 17,631 | **2.9 MB** (heap 1.6, key index 1.3) |
| the same rows staged and joined (the earlier design, 1.7 KB a row) | 67,280 | ~112 MB |

The 2.9 MB is measured, not estimated: 17,631 rows of 88 bytes inserted in random key order into the real
table and sized with `pg_total_relation_size`. About 3 MB more for each further year of tickets. In section 3
the company no longer fills `servicenow_feed_rows` (`task_sla`) 19 MB, `incident_slas` 15 MB,
`incident_sla_checks` 8 MB or `incident_first_responses` 2 MB (the journal and the staged SLA feed are off for
the company): the total of 2,195 MB becomes about **2,154 MB**.

The first sync asks for the SLA rows in 68 requests of 1,000, and **not** for the 152,000 journal entries
(152 requests): about **127 requests** instead of 231. The hourly read is one request, and none in an hour in
which no ticket moved. Nothing of the rows needs the processor or the memory beyond one page (~0.3 MB).

## 9. The first sync itself

At 1,000 rows a page and a second between requests, the first sync is about **231 requests** (40 for the
requests, 17 incidents, 152 journal pages, 20 SLA pages, a few for the rest) - minutes, not hours. (The
company, since 2026-11-19, reads no journal and 68 pages of SLA rows: about 127 - section 8b.) It holds
one page in memory at a time and writes about 500 MB (the rows, the identities and the variables); the files'
bytes come after it, from the scheduler's own bounded cycles; the first search index is built by
`build_search_index --confirm` (the hours of CPU of section 5).

## 10. How to replace the assumptions with the company's numbers

1. Run `python -m app.jobs.servicenow_general_sync --dry-run` on the company's instance: it prints the count
   of every table of the window, including the files and the journal - the figures this document guesses.
2. After the first sync open the sources window (the database icon in the header, then the mark of the *Postgres DB* card) → *Postgres DB*: the real row count and the real size of every table, heap, large values and indexes apart, and the size of the whole database.
3. `python -m app.jobs.resource_report` prints the size of the fifteen largest tables (heap and indexes
   apart) and the memory settings; divide a table's size by its rows for the real bytes a row.
4. `docker stats` shows the embedding service's memory.
