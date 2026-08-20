# WhatsApp Conversation Grouping and ServiceNow Correlation

How CloudVision turns a stored WhatsApp export into conversations, and how it
decides that a message is about a particular ServiceNow record.

```bash
cd backend
python -m app.jobs.build_whatsapp_correlations --dry-run    # writes nothing
python -m app.jobs.build_whatsapp_correlations --confirm    # build
python -m app.jobs.build_whatsapp_correlations --confirm --source-import-id 12
```

Windows PowerShell:

```powershell
cd backend
.venv\Scripts\python -m app.jobs.build_whatsapp_correlations --dry-run
.venv\Scripts\python -m app.jobs.build_whatsapp_correlations --confirm
```

Entirely local. It reads PostgreSQL and writes PostgreSQL. It makes no
ServiceNow, Grafana, AI or internet request of any kind, and a pasted
ServiceNow URL is treated as text that happens to contain a `sys_id` - it is
never fetched.

---

## 1. What this produces, and what it refuses to produce

Two derived things:

| Table | Meaning |
|---|---|
| `conversation_groups` + `conversation_group_messages` | which messages form one discussion |
| `message_record_links` | which message is about which ServiceNow record, and why |

And one rule that shapes everything else:

> The same operational event must never be counted twice.

An outage discussed on WhatsApp and recorded in ServiceNow is **one** event.
Correlation records the connection between the two; it never creates a second
event, and it never creates a second link for a pair that already has one.

What it deliberately does **not** do:

- no fuzzy or semantic matching - not similar descriptions, not service
  names, not dates, not embeddings, not a local model, not a public one;
- no identity resolution - `sender_raw` is never turned into a person;
- no schedule - correlation is a projection of stored data, run on demand.

---

## 2. The snapshot: exactly one import

WhatsApp exports overlap. Phase 08 keeps every appearance of a message as
provenance, so the occurrence table legitimately contains the same afternoon
three times. Grouping across all of it would build conversations out of
duplicates.

So a run correlates **one import**:

```text
the most recently finished successful WhatsApp import
whose parser_version and fingerprint_version are the active ones
```

"Most recently finished", not most recently started: a long import that began
first can finish second, and the later conversation is what an operator means
by "the newest export".

`--source-import-id` chooses a different one, but it passes the same checks.
An override picks among valid snapshots; it is not a way past validation.
Rejected, with a distinct exit code:

| Situation | Why |
|---|---|
| not a WhatsApp import | correlating another source's provenance is meaningless |
| status is `running` or `failed` | a partial import is not a complete conversation |
| a different `parser_version` or `fingerprint_version` | those rows describe messages this build no longer recognises |
| the identifier and the recorded metadata disagree | provenance contradicting itself is a problem to resolve, not to pick a side in |

### Old fingerprint schemes are history, not input

Phase 08 keeps three independent versions: `file_sha256` says which bytes,
`parser_version` says what the messages are, `fingerprint_version` says what
makes two of them the same. Canonical rows written under a superseded
fingerprint scheme stay in the database - they are the record of what was
imported - but they do not enter the current projection merely by existing.
Only occurrences of the selected import do.

This is why no part of this job does `SELECT * FROM whatsapp_messages`.

---

## 3. Occurrence order is the authority

Grouping reads:

```sql
whatsapp_message_occurrences JOIN whatsapp_messages
WHERE source_import_id = <selected>
ORDER BY source_message_index ASC
```

Not by timestamp, and not by canonical insertion order. Exports record
minute precision, so ties are ordinary; and the same fingerprint can occupy
two positions in one file. `source_message_index` is what the export
actually said.

Occurrences are read in bounded keyset pages, and groups close as soon as
they are complete, so a very large export never has to be resident.

---

## 4. The grouping rule

A conversation is a **burst**: messages separated by less silence than the
configured gap.

```text
gap <= WHATSAPP_CONVERSATION_GAP_MINUTES  ->  same conversation
gap >  WHATSAPP_CONVERSATION_GAP_MINUTES  ->  new conversation
```

Default 30 minutes. Equality stays in the same conversation - `>`, not `>=`.

The gap is measured from the **previous message**, not from the start, so a
slow but continuous exchange is one conversation however long it runs.

That is the entire rule. No sender tracking, no topic detection, no AI. It
buys two things a cleverer rule would cost:

- **Determinism** - the same import and gap always produce the same groups,
  which is what makes a rebuild idempotent;
- **Explainability** - "these are one conversation because none of them is
  more than 30 minutes after the last" is a sentence an operator can check
  against the export.

### Backwards timestamps

If an occurrence carries a timestamp earlier than the one before it, the
order is **not** repaired. Occurrence order stays authoritative, a
`timestamp_regressions` counter increments, and a new conversation starts -
a negative gap is not "close enough", and treating it as one would merge two
exchanges the export happened to interleave.

### Missing timestamps

An occurrence whose canonical message has no timestamp stops the run with a
`CorrelationDataError`. Phase 08 cannot produce that, so it indicates a real
integrity problem; assigning it to whichever conversation happened to be open
would be an invented fact wearing a derived fact's clothes.

### System events

A system event (`kind = 'system'` - "Alice added Bob") takes part in
grouping, because it belongs to the timeline. It never receives a
context-only link. See §7.

`kind = 'authored'` records **which grammar parsed the line**. It is not
proof that the sender string has been resolved to a human.

---

## 5. Group identity

A group is identified by everything that can change it:

```text
source_import_id | algorithm_version | effective_gap_seconds | start_source_message_index
```

stored as real columns and enforced by a partial unique index
(`uq_conversation_groups_scope`, `WHERE source_import_id IS NOT NULL`). The
same key is written to `metadata.conversation_key` in readable form:

```text
import=12|whatsapp-conversation-v1|gap=1800|start=0
```

Changing the gap therefore produces genuinely different groups rather than
silently reusing rows computed under the old one. A material change to the
grouping rule must bump `GROUPING_VERSION`.

**A rebuild replaces.** Groups for `(import, algorithm version)` are deleted
and rewritten, whatever gap they were made with. Leaving the old gap's groups
in place would present two contradictory groupings of one import as equally
current.

### Membership is per occurrence

`conversation_group_messages` points at `whatsapp_message_occurrence_id`, not
just the canonical message. Phase 03 assumed a canonical message appears at
most once per group; real exports disproved it, because two identical
messages seconds apart share one fingerprint. Migration `0010` replaced the
constraint accordingly.

---

## 6. Explicit correlation

Two stages, and the separation is the whole design:

```text
candidate extraction   (generous, cheap, meaningless on its own)
+ exact local lookup   (strict, authoritative)
= explicit evidence
```

A regex match is never evidence. Getting a candidate wrong costs one failed
lookup; getting a correlation wrong costs a wrong operational fact.

### Candidate extraction

A token is a run of ASCII letters and digits with **non-alphanumeric
boundaries on both sides**, checked Unicode-aware:

| Text | Extracted | Why |
|---|---|---|
| `closing CHG0012345.` | `CHG0012345` | punctuation is a boundary |
| `סיימנו את CHG0012345 בהצלחה` | `CHG0012345` | ordinary Hebrew spacing |
| `שדרוגCHG0012345` | nothing | a Hebrew letter is alphanumeric too |
| `XCHG0012345` | `XCHG0012345` | a different token, so it will not resolve |
| `change_request.do` | nothing | `_` joins a token rather than splitting it |

A record-number candidate must contain at least one letter and one digit and
be 6-40 characters. A token of exactly 32 hexadecimal characters is treated
as a `sys_id` candidate and only that - no ServiceNow number has that shape.

No prefix is privileged. `CHG` / `INC` / `PRB` / `RITM` are conventions, not
authority; a production instance may number records differently and a prefix
allow-list would stop correlating the moment it did.

### Exact local lookup

Candidates are resolved in batches against the four mirrors -
`change_request`, `incident`, `problem`, `sc_req_item` - one query per table
per batch, never one per token. Numbers match case-insensitively
(`upper(number)`); `sys_id` values match exactly.

| Local matches | Result |
|---|---|
| exactly one | **link**, with `explicit_number` or `explicit_sys_id` evidence |
| none | `unresolved_candidates` - see below |
| more than one | `ambiguous_candidates`, no automatic link |

Ambiguity is real, not theoretical: `sys_id` is unique *within* a table, and
a record `number` is not globally unique either. Choosing by prefix would be
a guess dressed as a resolution.

**Unresolved is not a failure.** It usually means the mirror has not
synchronised that record yet. Run the job again after the next ServiceNow
sync and the link appears - no WhatsApp reimport is involved.

A message may reference several records. Each unambiguous reference gets its
own link; no primary record is chosen.

---

## 7. Conversation context: the one inference

Replies routinely omit the change number. So after explicit links are
resolved, each conversation is examined:

```text
distinct records explicitly named by the AUTHORED messages
  {}          ->  nothing propagates
  {R1}        ->  the rest of the conversation is taken to be about R1
  {R1, R2,…}  ->  nothing propagates
```

Multi-record conversations propagate nothing at all. Guessing which reply
belongs to which record - nearest anchor, most recent mention, anything of
that shape - is exactly the kind of plausible fabrication this system exists
to avoid.

Context links go only to authored messages that have no explicit reference of
their own. A message that already names the record does not need a redundant
signal, and a message naming a *different* record is not overridden - explicit
evidence always wins.

System events receive no context link. A group-membership notice is not
somebody discussing a change, and linking it would put housekeeping into
operational analytics.

### The repeated-canonical guard

A link points at the **canonical message**, not the occurrence. So if one
canonical message appears in two conversations that imply different records,
keeping both context links would make one row assert two mutually exclusive
subjects. It therefore gets **no context-only link at all**, and
`canonical_repeat_context_conflicts` increments.

Its own explicit evidence is untouched: a message that names a record names
it in every occurrence, because the text is the same text.

(A repeated canonical message always carries the same timestamp - the
timestamp is part of its fingerprint - so it reaches a second conversation
through the regression path of §4.)

---

## 8. Evidence

One link, many signals:

```json
{
  "schema_version": "message-record-evidence-v1",
  "signals": [
    {
      "owner": "phase09",
      "algorithm_version": "phase09-correlation-v1",
      "kind": "explicit_number",
      "source_import_id": 12,
      "source_message_index": 42,
      "value": "CHG0012345"
    }
  ]
}
```

A message containing both the number and the `sys_id` of one record produces
**one link with two signals**, not two links. Signal count and link count are
separate dimensions and must never be added.

Message bodies are never copied into evidence. `value` is the token that
justified the signal, or - for a context signal - the conversation key.

### Canonical and deterministic

A signal's identity is what it means: owner, algorithm version, kind, which
occurrence produced it, and the token. Signals are deduplicated and sorted
deterministically, and **nothing volatile takes part** - no computed-at
timestamp. Two runs reaching the same conclusion write byte-identical JSONB,
which is what makes a rerun a genuine no-op rather than a permanent diff.

### Ownership and stale removal

A rebuild replaces the signals it owns (`explicit_number`,
`explicit_sys_id`, `conversation_context`, owner `phase09`) and preserves
everything else - another owner's signals and any top-level key this phase
does not define. A review decision must survive a recompute.

If a link has no evidence left after its owned signals are removed, the link
is deleted. That is what makes a corrected gap actually withdraw the
inferences it invalidates.

### Confidence and status

| Evidence | `confidence` | `correlation_status` |
|---|---|---|
| any explicit reference | `1.0000` | `candidate` |
| conversation context only | `0.5000` | `candidate` |

Two discrete tiers, deliberately not a calibrated probability - the evidence
payload is the explainable part. Everything is `candidate`: `confirmed` is
reserved for a human decision, and exact evidence is strong, but it is not
review.

---

## 9. Rebuild, concurrency and failure

A persistent run needs `--confirm` and takes a PostgreSQL advisory lock
(`cloudvision:whatsapp:correlation_rebuild`). A second rebuild exits
immediately with code 4 rather than queueing behind work already in progress.
A dry run takes no lock: it publishes nothing, and refusing it while a
rebuild is in flight would remove the diagnostic exactly when it is wanted.

The projection is computed and published in **one transaction**. A failure
mid-publish leaves the previous projection completely intact - half a rebuild
is never exposed as current.

`--dry-run` does everything except write: it selects the import, groups,
extracts, resolves, and reports the counters a real run would produce.

---

## 10. Counters

```text
occurrences_scanned            canonical_messages_seen
conversations                  timestamp_regressions
number_candidates              sys_id_candidates
unresolved_candidates          ambiguous_candidates
explicit_unique_links          context_unique_links
multi_record_conversations     context_skipped_ambiguous
canonical_repeat_context_conflicts
links_inserted   links_updated   links_deleted
evidence_signals_added          evidence_signals_removed
```

**Overlapping dimensions - do not add these together:**

- `occurrences_scanned` counts appearances; `canonical_messages_seen` counts
  distinct identities among them, so the second is smaller whenever an export
  repeats a message.
- Extraction and resolution are separate stages, so one candidate is counted
  under `number_candidates` *and* under `unresolved_candidates`.
- Candidate counters are per occurrence: the same token in five messages is
  five extractions.
- `explicit_unique_links` and `context_unique_links` count links by the
  strongest evidence that justified them; one link may hold several signals,
  so `evidence_signals_added` is not a link count.

A dry run reports `links_inserted` / `links_updated` / `links_deleted` as
what a real run *would* do.

---

## 11. Configuration

| Variable | Default | Meaning |
|---|---|---|
| `WHATSAPP_CONVERSATION_GAP_MINUTES` | `30` | silence that ends a conversation |

Rejected at start-up if below 1: a zero gap would put every message in its
own conversation, which is not a grouping at all.

`--gap-minutes` overrides it for one run. Because the gap is part of group
identity, a run with a different gap replaces the grouping rather than adding
to it.

---

## 12. Exit codes

| Code | Meaning |
|---|---|
| 0 | completed |
| 1 | the rebuild failed |
| 2 | confirmation missing - nothing read or written |
| 3 | no eligible WhatsApp import, or the requested one is not eligible |
| 4 | another rebuild holds the lock - nothing was written |

---

## 13. Privacy

Logs and terminal output carry stable identifiers, occurrence indexes,
compact candidate tokens, table-scoped record identities and reason codes.
Never a message body, never a sender list, never a ServiceNow description,
never a credential.

---

## 14. Known limitations

- **Silence is the only boundary.** Two unrelated discussions inside one
  30-minute burst become one conversation. Deliberate: topic segmentation
  needs a model, and a wrong split or merge would silently move evidence.
- **No context in multi-record conversations.** Real coordination threads
  often mention several records, so context propagation covers fewer messages
  than it might. The alternative is guessing.
- **Adjacent-script references are missed.** `שדרוגCHG0012345` with no
  separator does not resolve. Conservative on purpose.
- **Case-insensitive number matching does not use an index.** `upper(number)`
  is not covered by `ix_<table>_number`. Local data volumes make this a
  non-issue; a functional index is the fix if that changes.
- **No person identity.** `sender_raw` stays raw text. "Dana" and "Dana Levi"
  and a phone number may be one colleague; deciding that is not this phase's
  job, and a wrong guess would merge two people permanently.
- **Source records must exist.** A mirror row whose `source_records` identity
  is missing is reported (`source_records_missing`) and not linked - a link
  identity is never invented.

---

## 15. Related documents

- [`WHATSAPP_EXPORT_INGESTION.md`](WHATSAPP_EXPORT_INGESTION.md) - where the
  messages, occurrences and version contract come from
- [`SERVICENOW_INCREMENTAL_SYNC.md`](SERVICENOW_INCREMENTAL_SYNC.md) - what
  keeps the mirrors current enough to resolve against
- [`../DATABASE_MODEL.md`](../DATABASE_MODEL.md) - the schema and why it is
  shaped this way
