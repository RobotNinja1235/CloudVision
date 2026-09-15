# Resource diagnostics and deployment topology

How to find out what CloudVision is actually running, how big the corpus is, and
where the memory and disk are going - without improvising a `psql` session and
without a screenshot of that session carrying a password into a chat log.

```bash
python -m app.jobs.resource_report          # human-readable
python -m app.jobs.resource_report --json   # machine-readable
```

The report is **read-only and repeatable**. It issues `SELECT`s against the local
database and reads the process's own configuration. It starts nothing, changes no
setting, prunes nothing, and contacts no source system: there is no ServiceNow
call, no embedding call and no Ollama call in it. A diagnostic that wakes a
service in order to describe it is measuring itself.

## What it will never print

Nothing in the output is a credential, a message body or a record's contents.

Connection strings are reported by **shape** - backend, host, port, database -
and the credential is dropped rather than masked, because a masked password
still reports its presence and its length in a document somebody may paste
anywhere. `pg_stat_activity` is read for connection *counts* by state and never
for `query` text, since a statement can carry a literal from any table in the
system.

This is why the report is safe to attach to a ticket. It is also why it cannot
answer "which query is slow" - that question needs a tool with different
promises.

## The topology, as actually deployed

CloudVision is not one process. Five things run, and they fail independently -
which is the entire reason this page exists, because "the AI is broken" has five
different meanings depending on which of them is down.

| Component | Where | What it is | If it is down |
|---|---|---|---|
| API | `:8000`, uvicorn | FastAPI application; serves every `/api` route | The product is unreachable; nothing else matters |
| Database | `:5433`, container `cloudvision-db` (`pgvector/pgvector:pg16`) | Every mirror, the WhatsApp projection and the search index | The API answers 5xx; no component degrades gracefully past this |
| Embeddings (TEI) | `:8081`, container `cloudvision-e5` | `intfloat/multilingual-e5-large-instruct`, 1024-dim | Indexing and retrieval stop; **ingestion and sync continue** |
| LLM (Ollama) | `:11434` | `qwen3:8b` | The assistant cannot compose an answer; retrieval and every dashboard are unaffected |
| Scheduler | in-process or separate | ServiceNow incremental sync and the WhatsApp export monitor | Data stops becoming current; everything already stored still serves |

The frontend dev server (`:5173`) is a development convenience, not a deployed
component; in production the built assets are static files.

**Source ingestion never depends on the embedding backend.** A TEI outage marks
index work as owed and leaves the mirror current; the next reconciliation repairs
it. This is deliberate and is the reason the two are separate rows in the table
above rather than one "AI" box.

**ServiceNow access is GET-only.** The transport refuses any other method before
the socket is opened, so the report states `read-only (GET)` as a property of the
deployment rather than as a hope about its callers.

## Reading the corpus section

Row counts for the mirrors, the WhatsApp projection and the derived index.

The one relationship worth knowing: `search_documents` and `search_chunks` are
*derived*. They are rebuilt from the sources and are never authority for
anything. If the corpus counts look right and the chunk count does not, the
answer is a reconciliation, not a restore:

```bash
python -m app.jobs.reconcile_search_index --dry-run
python -m app.jobs.reconcile_search_index --confirm
```

`conversation_group_messages` exceeding `whatsapp_messages` is normal and not a
duplication bug: exports overlap by design, one canonical message appears in the
groups of every import that contained it, and the occurrence rows are the
provenance that makes that auditable.

## Reading the storage section

Total database size, then the fifteen largest tables with their heap and index
bytes separated.

`search_chunks` is normally the largest by a wide margin and is almost entirely
vector data. That is expected; it is one 1024-dimension vector per chunk, and it
is the cost of retrieval working at all.

Separate **reclaimable** from **durable** when reading these numbers. Dead tuples
awaiting vacuum, an inactive-but-retained index generation and a genuinely large
table look identical in a size column and mean completely different things.

## Reading the connections section

Connection counts by state, plus the server's own memory settings.

A handful of `idle` connections is the API's pool at rest, not a leak - the pool
holds connections open precisely so requests do not pay to establish them. It is
a baseline to observe, not a number to force downward.

## What this report deliberately does not do

- It does not start, restart or wake anything.
- It does not change a setting, drop a cache or prune a volume.
- It does not infer utilisation from telemetry, or conclude that a component is
  oversized. Current TEI settings (27 tokenisation workers, 512 max concurrent
  requests, 16384 max batch tokens) are **measurements, not proof of
  oversizing**; changing them is a benchmark exercise with a before-and-after,
  not a diagnostic conclusion.
- It does not describe containers or volumes it cannot see. Unrelated volumes on
  the same Docker host belong to other projects and are never CloudVision's to
  reason about, let alone reclaim.
