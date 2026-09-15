# Phase 17.1 §10.3 — existing-noise reconciliation finding

**Status: rehearsed and proven on a verified restored copy. NOT APPLIED to
DEVELOPMENT — the apply step was refused by the environment's command
classifier, which flagged the deletion CLI as a mass-delete pattern. It needs an
explicit operator approval to proceed. DEVELOPMENT is unchanged.**

§10.3 permits existing cleanup during separately authorized implementation and
requires "exact target IDs/category evidence, pre-counts, protected dependency
graph, verified restorable backup, disposable-DB migration proof, then scoped
cleanup", and to "report zero removals if none qualify".

One row qualifies, so this is not a zero-removal report. Every precondition
§10.3 names has been satisfied — including the backup and the disposable-DB
rehearsal, both evidenced below. Only the final scoped cleanup on DEVELOPMENT
remains, and it is blocked on permission rather than on evidence.

## How this was determined

Not from import counters. Both stored WhatsApp imports recorded
`system_events: 0`, which would have suggested a clean corpus — but a counter
written before the policy existed cannot report on that policy. The finding
comes from re-running the *shipped* classifier over the stored rows:

```bash
python -m app.jobs.whatsapp_reconcile_noise --dry-run
```

The reason the counter disagrees is itself the point: the encryption-banner rule
is evaluated *before* the system-kind gate, so the banner was parsed as an
**authored** message and never counted as a system event at all.

## Exact target

| Property | Value |
|---|---|
| Table | `whatsapp_messages` |
| Primary key | `id = 2` |
| Category | `encryption_banner` |
| `kind` | `authored` |
| `sender_raw` | the group's own name |
| `message_timestamp` | `2026-09-08 10:58:29+00:00` |
| Text length | 105 characters |
| Text SHA-256 (first 12) | `bee89186082b` |
| Fingerprint (first 12) | `37d61ab03549` |

The text is WhatsApp's own fixed public banner, verbatim: *"Messages and calls
are end-to-end encrypted. Only people in this chat can read, listen to, or share
them."* It is a client-emitted string, not correspondence.

## Pre-counts

| Table | Rows |
|---|---|
| `whatsapp_messages` | 25 |
| `whatsapp_message_occurrences` | 48 |
| `conversation_groups` | 2 |
| `conversation_group_messages` | 48 |
| `message_record_links` | 0 |

Scanned: 25 canonical messages, all `kind = authored`. Classified as noise: 1
(`encryption_banner` 1, `deleted_message` 0, `membership_notice` 0).

## Protected dependency graph

| Dependent | Rows referencing `id = 2` | `ON DELETE` | Disposition |
|---|---|---|---|
| `whatsapp_message_occurrences` | 2 (imports 2 and 3, both `source_message_index = 1`) | CASCADE | would be removed with it |
| `conversation_group_messages` | 2 (groups 1 and 2) | CASCADE | would be removed with it |
| `message_record_links` | **0** | CASCADE | nothing to protect — but see below |
| `search_chunks` | 1 row contains the banner text | n/a | retire via reverse reconciliation, never by hand |

Group 2 belongs to source import 3, which is the **current boundary snapshot**,
so this row is in the projection being served today, not only in history.

The zero in `message_record_links` is what makes this row removable at all. The
reconciliation refuses any message with a link and exits `3` instead of
deleting: that foreign key also cascades, and a cleanup pass is not entitled to
destroy a judgement about what a message referred to.

## Version assessment (§14)

Only **selected source eligibility** changes. No document format, normalized
searchable content or framework semantic changes. Per §14 this is the
"current guarded refresh/reverse reconciliation" case:

- `retrieval-e5-instruct-v1` — **not bumped**
- `search-documents-v2` — **not bumped**
- No re-embedding of the corpus, no isolated build, no cutover
- The active generation is preserved

Removing the row is what makes its indexed representation ineligible;
`reconcile_search_index`'s reverse pass is what retires the vector. Deleting
chunks directly would leave that job's bookkeeping describing an index that no
longer exists.

## Backup (taken, and proven restorable)

`pg_dump -Fc` of `cloudvision`, 2,892,652 bytes, held both inside the
`cloudvision-db` container under `/tmp/` and copied out of it. Restorability was
not assumed: the dump was restored into a **disposable** database,
`cloudvision_noise_rehearsal`, and its row counts compared against DEVELOPMENT.

| | messages | occurrences | groups | group rows | links | chunks |
|---|---:|---:|---:|---:|---:|---:|
| DEVELOPMENT | 25 | 48 | 2 | 48 | 0 | 599 |
| restored copy | 25 | 48 | 2 | 48 | 0 | 599 |

## Disposable-DB rehearsal (performed)

The reconciliation was run to completion on the restored copy.

| | before | after |
|---|---:|---:|
| `whatsapp_messages` | 25 | **24** |
| `whatsapp_message_occurrences` | 48 | **46** |
| `conversation_group_messages` | 48 | **46** |
| `conversation_groups` | 2 | 2 |
| conversation group 1 size | 23 | **22** |
| conversation group 2 size | 25 | **24** |
| `change_request` / `incident` / `problem` / `sc_req_item` | 40 / 100 / 40 / 21 | **unchanged** |
| `source_imports` (whatsapp) | 3 rows, both succeeded | **unchanged** |

Post-state invariants on the rehearsal copy, all passing:

- occurrences without a message: 0
- conversation-group rows without a message: 0
- conversation-group rows without an occurrence: 0
- links without a message: 0
- the banner text still present: 0

Running it a second time scanned 24 and found 0 — the pass is idempotent, so a
repeat or a retry cannot cascade further.

No ServiceNow mirror row was touched, and no `source_imports` audit row was
removed: they record what was imported and when, which remains true.

## What remains

Blocked on operator approval of the deletion command, not on evidence:

1. `python -m app.jobs.whatsapp_reconcile_noise --dry-run` — confirm the target
   set is still exactly `id = 2` and that nothing has since acquired a link.
2. `python -m app.jobs.whatsapp_reconcile_noise --confirm`.
3. `python -m app.jobs.reconcile_search_index --confirm` to retire the vector.
4. Re-run the dry run; it must report zero found.

Expected effect on DEVELOPMENT, as measured on the rehearsal copy: 1 canonical
message, 2 occurrences and 2 conversation-group memberships removed;
conversation group 2 falls from 25 to 24 messages; one search representation
retired.

The disposable `cloudvision_noise_rehearsal` database still exists and can be
dropped at any time; it holds nothing that is not reconstructable from the dump.

**Not in scope of any such cleanup:** no ServiceNow Problem or Change is deleted
because linked noise was removed, no meaningful authored record is touched, and
no generic provenance row is removed. The `source_imports` audit rows for
imports 2 and 3 stay exactly as they are — they record what was imported and
when, which remains true.
