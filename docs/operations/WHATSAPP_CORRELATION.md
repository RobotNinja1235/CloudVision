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

## 2. The published projection, and what a run reads

> **Publication authority (Phase 17.1 remediation).** Ingesting and publishing
> are different claims and are different numbers. `whatsapp_sync_state` carries
> three monotonic boundaries:
>
> ```text
> last_source_key          ingested   - bytes are stored
> published_source_key     projected  - groups exist and are what readers resolve
> search_acked_source_key  indexed    - the search index has caught up
> ```
>
> with `acked <= published <= last` enforced rather than assumed. **Readers
> resolve `published_source_key`**, never "the most recently finished successful
> import". An independent review reproduced what the old rule cost: a successful
> ingestion whose grouping then failed became the selected projection, and the
> Big Project page went from one message to none. The boundary advances in the
> *same transaction* as the groups it names, so a failed run simply never
> reaches it and the previous projection stays current.
>
> Search captures its target boundary **before** it starts and acknowledges
> exactly that value; `acknowledge_search` refuses anything above
> `published_source_key`. The review reproduced a refresh that indexed
> projection 100, read the watermark afterwards - by then 120 - and
> acknowledged 120, losing twenty messages that were then never owed again.

> **Changed in Phase 17.1 (§25).** A run used to group *the selected import's
> occurrences*, which was the whole conversation while every import carried the
> whole export. Incremental ingestion ended that: an import now writes
> occurrences only for the messages it **introduced**, so the selected import is
> the last upload's tail. Grouping therefore reads the canonical message stream.
> Selecting an import still decides which run the grouping is attributed to and
> which semantics it ran under; it no longer decides which messages exist.
>
> Had this not changed, the published projection after a second upload would
> have been the last few hundred messages, and the Big Project page and the
> search index - which both read it - would have lost every older message,
> silently.

A run still selects **one import**, and it is worth being precise about what
that selection is now for. It names the run this grouping is *attributed* to and
the semantics it ran under. It does not decide which messages exist - the
canonical stream does - and it does not decide what readers see - the published
boundary does.

```text
the most recently finished successful WhatsApp import
whose parser_version and message_version are the active ones
```

"Most recently finished", not most recently started: a long import that began
first can finish second, and the later conversation is what an operator means
by "the newest export".

`message_version` is the **import** semantics version carried in
`source_imports.source_identifier`, alongside `parser_version` and the file
digest: which rules turn a parsed line into a stored message. It was called
`fingerprint_version` until the fingerprint architecture was retired, and it has
not been a per-message column since migration `0027` — what makes two messages
the same is `source_key`. The value did not change with the name, so every
stored identifier still reads.

`--source-import-id` chooses a different one, but it passes the same checks.
An override picks among valid snapshots; it is not a way past validation.
Rejected, with a distinct exit code:

| Situation | Why |
|---|---|
| not a WhatsApp import | correlating another source's provenance is meaningless |
| status is `running` or `failed` | a partial import is not a complete conversation |
| a different `parser_version` or `message_version` | those rows describe messages this build no longer recognises |
| the identifier and the recorded metadata disagree | provenance contradicting itself is a problem to resolve, not to pick a side in |

### Old identity schemes are history, and no longer a second identity

Phase 08 kept three independent versions: `file_sha256` says which bytes,
`parser_version` says what the messages are, and a third - then called
`fingerprint_version`, now `message_version` - said what made two of them the
same.

The third no longer decides identity. `source_key` is structural, so the same
real-world message is one canonical row whatever scheme imported it - which is
what the old "only the selected import's occurrences enter the projection" rule
was protecting against. A message ingested a year ago under a superseded scheme
is part of the conversation, and excluding it would delete history from the page
rather than protect it.

What the version still decides is which *import* names the current projection,
and whether an export is eligible to be read again. That is why it is still in
the identifier and still checked here.

---

## 3. The conversation is ordered by `source_key`

Grouping reads:

```sql
SELECT DISTINCT ON (m.source_key) ...
FROM whatsapp_messages m
JOIN whatsapp_message_occurrences o ON o.whatsapp_message_id = m.id
ORDER BY m.source_key ASC, o.id ASC
```

`source_key` is `(epoch_seconds << 20) | ordinal`, so ordering by it is
chronological *and* total: minute-precision ties are broken by the within-second
ordinal rather than left to chance. `source_message_index` cannot order this -
it numbers positions within one import, so it repeats across imports.

`DISTINCT ON` keeps one row per message. A message reprocessed under a new
parser version has an occurrence in each import it appeared in; the earliest is
carried, so membership points at the first evidence this system holds. One
canonical message therefore belongs to exactly one conversation.

Rows are read in bounded keyset pages - on `source_key`, which is unique and
already the ordering - and groups close as soon as they are complete, so a very
large corpus never has to be resident.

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

The grouper still refuses to repair a backwards step - it increments
`timestamp_regressions` and starts a new conversation, because a negative gap is
not "close enough" - but the stream can no longer contain one. It is ordered by
`source_key`, which *is* the timestamp, so it is chronological by construction.
The handling is kept because the grouper is a pure function over any stream; the
guarantee belongs to the query that feeds it.

### Missing timestamps

Not representable. The instant is the high bits of `source_key`, which is
`NOT NULL` and is the row's identity, so an occurrence whose message has no
timestamp is not a state the schema can hold. The `CorrelationDataError` that
refused it is gone with the nullable column - see migration `0027`.

### System events

A system event - "Alice added Bob" - takes part in grouping, because it belongs
to the timeline. It never receives a context-only link. See §7.

It is recognised by having **no sender**. That is the parser's own definition of
the dropped `kind` column (`SYSTEM if sender_raw is None else AUTHORED`), and it
records which grammar parsed the line. It is not proof that a sender string has
been resolved to a human.

---

## 5. Group identity

A group is identified by everything that can change it, and by **nothing about
the run that wrote it**:

```text
algorithm_version | effective_gap_seconds | start_source_key
```

stored as real columns and enforced by a partial unique index
(`uq_conversation_groups_identity`, `WHERE start_source_key IS NOT NULL`). The
same key is written to `metadata.conversation_key` in readable form:

```text
whatsapp-conversation-v1|gap=1800|start_key=1875764890828800
```

`start_source_key` is the `source_key` of the conversation's **first message** -
a global, ordered fact derived from the message itself. That is what makes the
identity stable: a conversation nobody has touched keeps it for ever, and a
conversation that gains messages at its end keeps it too, while only its end
moves.

> **Changed in Phase 17.1 remediation.** The identity was
> `source_import_id | algorithm_version | gap | start_source_message_index`, and
> an independent review found that both the first and last components move on
> every upload: an import is the *new* messages only, and the position is an
> offset into one run's stream. So every historical conversation was deleted and
> recreated under a new key each time a successor export arrived, and every
> search document derived from one was retired and rebuilt for nothing.
> `source_import_id` is still on the row - it says which run last wrote the
> group - but it is **provenance, not authority**, and nothing selects by it.

Changing the gap therefore produces genuinely different groups rather than
silently reusing rows computed under the old one. A material change to the
grouping rule must bump `GROUPING_VERSION`.

### Append does not rebuild

An ordinary run is an **append**, and it does no historical work:

```text
published boundary ──┬── everything below: untouched, not even read
                     │
                     └── the last conversation: extended in place if the new
                         messages fall within the gap of its last message
                     └── everything above: grouped into new conversations
```

The only historical context an append loads is the **tail group** - two indexed
lookups. Burst grouping closes a conversation when the silence before the next
message exceeds the gap, so every conversation except the last is sealed: no
message arriving later can be within the gap of a message that was already
followed by a longer silence.

A run whose published boundary already covers everything ingested is a truthful
**no-op**: nothing is scanned, grouped, correlated or re-indexed. An exactly
repeated upload used to rebuild the entire corpus.

**A rebuild is the deliberate path**, for a bootstrap or a reinterpretation
(`run(rebuild=True)`). It is the only path that deletes groups, and it deletes
all of this algorithm version, because a partial replacement of a wholly
recomputed grouping would leave two interpretations side by side.

### Correlation is affected-context only

An append recomputes signals for the conversations it actually touched - the
extended tail and any new ones - and compares them against the links belonging
to *those* messages. A link belongs to a canonical message, and a message in no
recomputed conversation cannot have had its justification changed by messages
that arrived afterwards. A global desired/owned comparison is correct only for a
global recomputation, and a rebuild is what passes one.

### Membership is per occurrence

`conversation_group_messages` points at `whatsapp_message_occurrence_id`, not
just the canonical message. Phase 03 assumed a canonical message appears at
most once per group; real exports disproved it, because two identical messages
seconds apart shared one fingerprint. Migration `0010` replaced the constraint
accordingly.

Neither half of that is true since Phase 17.1: two identical lines get two
`source_key` values and so are two messages, and the stream is deduplicated on
the message. One canonical message is in exactly one conversation. The
occurrence-keyed constraint stays, for the weaker and still-correct reason that
membership is a property of an appearance.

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

(A repeated canonical message always carries the same timestamp - the second it
was sent is the high bits of its `source_key` - so it reaches a second
conversation through the regression path of §4. Since Phase 17.1 the stream is
deduplicated on the canonical message, so this guard has nothing left to
reconcile; it is kept because removing a guard on the strength of an invariant
holding *today* is how the case comes back.)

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
