# Runbook: WhatsApp export ingestion

Imports exported WhatsApp chat history into PostgreSQL, without ever
duplicating a message that two exports both contain.

```bash
cd backend
python -m app.jobs.ingest_whatsapp_export --dry-run    # parse and report
python -m app.jobs.ingest_whatsapp_export --confirm    # import
python -m app.jobs.ingest_whatsapp_export --confirm --file input-export/chat.txt
```

Local files and the local database only. No ServiceNow, no Grafana, no model,
no network. No export file is ever deleted.

---

## 1. Input policy

| | |
|---|---|
| Canonical directory | `input-export/` (**not** `export-input/`) |
| Supported input | WhatsApp exported text chat history, `.txt` |
| Default selection | newest eligible file, by `mtime_ns` descending, then filename ascending |
| Override | `--file`, which must resolve inside `input-export/` |
| Encoding | UTF-8, BOM tolerated, errors never replaced |
| Date order | `WHATSAPP_EXPORT_DATE_ORDER`, default `DMY` |
| Timezone | `WHATSAPP_EXPORT_TIMEZONE`, defaulting explicitly to `APP_TIMEZONE` |

Exports are git-ignored and must never be committed.

Ignored during selection: directories (so `input-export/archive/` is never
scanned), non-`.txt` files, `.tmp` / `.part` / `.crdownload` / editor
leftovers, dotfiles, and zero-byte files — an empty file is almost always an
interrupted download that would import as zero messages and mark itself
successful.

The filename tie-breaker matters: two files written in the same nanosecond
would otherwise be picked by directory order, which is filesystem-dependent,
and the same directory would import differently on two machines.

A `.zip` or media bundle is **refused with an explicit message**, not silently
ignored — "nothing happened" is a poor answer to "I put the export in the
folder". Export the chat *without media* and supply the `.txt`.

`--file` is checked on the **resolved** path, so a relative argument cannot
walk out of the directory with `../..`, and a symlink is judged by its target.

### The directory is relative to the repository, not to you

`WHATSAPP_EXPORT_DIR` is resolved against the **repository root** by
`app.core.paths`, which is the one place that decides it. This is enforced
rather than documented: it used to be resolved against the process working
directory, so the same configuration meant two different directories —

```
cd CloudVision         && python -m app.jobs...   # monitor ran
cd CloudVision\backend && python -m app.jobs...   # "no_export_directory"
```

— and the second form silently disabled ingestion behind a message that looked
like ordinary configuration. An absolute `WHATSAPP_EXPORT_DIR` is still honoured
exactly as written.

The same resolver accepts either spelling of `--file`, from any directory:

```powershell
python -m app.jobs.ingest_whatsapp_export --confirm --file _chat.txt
python -m app.jobs.ingest_whatsapp_export --confirm --file input-export/_chat.txt
```

That widens the accepted *spelling*, never the reach: containment is still
checked on the resolved path.

### The automatic path

Day to day, nothing above is typed. `python -m app.jobs.cloudvision_scheduler`
owns a WhatsApp domain job that watches `input-export/_chat.txt` and runs the
whole pipeline — import, noise filtering, projection, correlation, search
publication — when, and only when, the file actually changed or work is owed.
See [RUNTIME_ORCHESTRATION.md](RUNTIME_ORCHESTRATION.md). The commands in this
runbook are operator recovery tools.

## 2. Timestamps

WhatsApp writes local wall-clock time with no offset:

```text
raw export timestamp -> naive datetime -> configured ZoneInfo -> TIMESTAMPTZ
```

The zone is configuration, never the machine's: otherwise the same file would
import differently on a laptop and on the server.

Date order is configuration too, never inferred. `05/06/2026` is the fifth of
June or the sixth of May depending on who exported it, and no amount of
scanning the file makes that knowable. Guessing would shift a whole
conversation by months. Under a wrong setting, impossible dates are reported
as malformed headers rather than silently reinterpreted.

If the export omits seconds they are `00`. They are **not** invented from
message order — that would make two genuinely identical messages look
distinct and defeat deduplication.

## 3. Supported header formats

Four explicit patterns, each separately tested:

```text
13/08/2026, 09:14 - Alice: Message
13/08/2026, 09:14:22 - Alice: Message
[13/08/2026, 09:14] Alice: Message
[13/08/2026, 09:14:22] Alice: Message
```

A 12-hour clock (`9:14 PM`) is understood, and the LTR/RTL marks WhatsApp
inserts on some platforms are stripped before matching.

Explicit strategies rather than one permissive regex: a single clever
expression would match things it should reject and be impossible to reason
about when a real export failed to parse.

## 4. Multiline messages

A recognised header starts a new logical message; every following non-header
line belongs to it until the next header or end of file.

Embedded newlines and blank lines are preserved — a multi-step handover note
is one message, and flattening it destroys its structure. One multiline
message is **one** canonical row, never several.

## 5. Authored versus system

| | `kind` | `sender` |
|---|---|---|
| `Alice: deploying now` | `authored` | `Alice` |
| `Alice added Carol` | `system` | `NULL` |

A group event gets **no** sender rather than a fabricated one. Inventing
`System` would put a phantom participant into every per-sender count.

### The `": "` ambiguity — a source-format limitation

A system event containing `": "` is *structurally identical* to an authored
message:

```text
Security policy changed: only admins can edit   ->  sender = "Security policy changed"
Dana Levi: only admins can edit                 ->  sender = "Dana Levi"
```

The text export carries no marker distinguishing them, so no amount of
parsing resolves it. The only defence that needs no language knowledge is a
length bound (80 characters), which catches sentence-shaped "senders" and
leaves short ones ambiguous.

This is deliberately **not** patched with a keyword or language heuristic. An
English-and-Hebrew rule list would misfire on real names, would need
maintaining forever, and would convert a visible limitation into an invisible
one. The behaviour is deterministic and pinned by a regression test.

### What `kind = authored` actually means

It means **this line matched the authored-message grammar**. It is *not*
evidence that the sender string denotes a real, resolved person.

**Phase 09 must treat this field conservatively.** Correlation and identity
resolution may not take `kind = authored` alone as verified person identity —
`sender_raw` is preserved verbatim precisely so that later work can judge it
with more context.

## 6. Orphan and malformed lines

| Situation | Behaviour |
|---|---|
| Text before the first recognised message | counted as `orphan_lines`; no previous message is fabricated |
| A timestamp-shaped line matching no supported pattern | counted as `malformed_headers`; **not** appended to the previous message |
| A header with an impossible date or time | counted as `malformed_headers`; skipped |

Refusing to append a broken header to the previous message matters: grafting
one person's words onto another's produces a result that looks entirely
plausible and is wrong.

Diagnostics carry a line number and a reason code only — never the line's
text, which is chat content.

### The noise policy — lines that are never stored as messages

Three kinds of line in an export are artefacts of the medium rather than
anything a person said, and the importer drops them **before** canonical
persistence:

| Category | What it is |
|---|---|
| `encryption_banner` | The client's own end-to-end-encryption notice |
| `deleted_message` | The tombstone left where somebody deleted a message |
| `membership_notice` | Joined / left / added / removed / subject-changed notices |

Stored as messages they inflate every count, become "evidence" inside a
conversation group, and land in the search index as retrievable company text.
The drop happens before the row exists because a row that exists is a row
something can already have pointed at.

The policy is **narrow and deliberately hard to widen**:

- The deletion tombstone is matched as an *exact* normalised string, not a
  substring — "you deleted this message from the runbook" is somebody talking
  about a runbook.
- The encryption banner is anchored to the start of the line, so a message
  *quoting* it is a person talking about encryption.
- Membership notices require the **parser's own verdict**: only a line read with
  the system grammar (no sender before the delimiter) can match them. Somebody
  typing "Dana left" is authored text and can never reach those patterns, which
  is what makes a keyword list safe here and unsafe anywhere else.

Operational routine is **not** noise. `מתחילים בפעילות`, `הפעילות הסתיימה`, a
bridge notice and a NOC roll-call are all real things real people wrote, and
every one of them is evidence. Whether such a message is a meaningful *progress
update* is a separate, later question answered by
`big_project.messages.is_routine`, which labels and never removes.

`NOISE_VERSION` participates in the import's semantic identity, so tightening a
rule means the same bytes are deliberately reprocessed under the new policy
rather than skipped as already imported.

### Reconciling data imported before the policy

The filter protects everything imported after it shipped. It can do nothing
about rows that were already canonical — and nothing in a later import mentions
them, so no ordinary code path will ever revisit them.

```bash
python -m app.jobs.whatsapp_reconcile_noise --dry-run
python -m app.jobs.whatsapp_reconcile_noise --confirm
python -m app.jobs.reconcile_search_index --confirm   # then retire the vectors
```

It re-runs the shipped classifier over the stored rows — rather than trusting a
counter recorded at import time, which cannot report on a policy that did not
exist yet — and deletes what today's policy would have refused, together with
the occurrence and conversation-group rows that pointed at it.

It **refuses to delete a message carrying a correlation link**, reporting it and
exiting `3` instead. Those links are a judgement about what a message referred
to, the foreign key would cascade them away silently, and a cleanup pass is not
entitled to destroy them. A surviving banner is one visible row somebody can
report; a destroyed correlation has no symptom at all.

Removing the row is what makes its indexed representation ineligible; the search
index's own reverse reconciliation is what retires the vectors. Run it after any
`NOISE_VERSION` change.

| Exit | Meaning |
|---|---|
| 0 | the pass ran; nothing remains that can be removed |
| 1 | the pass failed |
| 2 | confirmation missing — nothing read or written |
| 3 | rows were found that must not be removed automatically |

## 7. Two identities

Ingestion answers two different questions, and conflating them causes real
damage:

| Question | Value | Where |
|---|---|---|
| Have we seen these exact bytes? | `file_sha256` | `source_imports.content_hash` |
| Have we imported this content *under these semantics*? | `parser_version+fingerprint_version:sha256` | `source_imports.source_identifier` |
| Have we seen this exact message? | message fingerprint | `whatsapp_messages.fingerprint` |
| Which scheme decided that message's identity? | `fingerprint_version` | `whatsapp_messages.fingerprint_version` |

### File identity

SHA-256 of the exact bytes, never the filename. Exports are routinely
re-downloaded under a new name, and a rename does not make a conversation new.

### The versioning contract

Three things are versioned independently, and they answer different
questions:

| Version | Decides |
|---|---|
| `file_sha256` | which bytes these are |
| `parser_version` | what the messages **are** |
| `fingerprint_version` | what makes two messages **the same** |

`source_imports` has a generic `UNIQUE(source_name, source_identifier)`, which
admits exactly one row per value. Keying it on the digest alone would mean a
successful import under one set of semantics **permanently blocked** ever
reprocessing the same file under new ones — the versioning would exist but
could never be acted on.

**The policy: both semantic versions participate in the identity.**

```text
source_identifier = "<parser_version>+<fingerprint_version>:<file_sha256>"
content_hash      = "<file_sha256>"
```

| Situation | Result |
|---|---|
| Same file, same semantics, previously succeeded | no-op |
| Same file, same semantics, previously failed | resumed and completed |
| Same file, renamed, same semantics | no-op — identity is the bytes |
| Same file, **new parser version** | a new interpretation, importable |
| Same file, **new fingerprint version** | eligible, but gated — see below |

The raw digest stays in `content_hash`, so "have we ever seen this file" is
answerable on its own, across every semantic version.

Nothing re-imports automatically. There is no scheduler and no watcher; a
version bump makes a file *eligible*, and an operator still has to run the
command.

### Changing the fingerprint scheme

Message identity **is** the fingerprint. Importing under a new scheme beside
rows written under an old one means the same real-world message exists twice —
once per scheme — and every count of operational events silently doubles.
`whatsapp_messages.fingerprint_version` makes the two distinguishable after
the fact, but nothing would have warned anybody at the time.

So the reconciliation is an explicit decision, enforced rather than merely
documented. Before writing, the importer checks which fingerprint schemes the
message table already holds:

```text
stored schemes ⊆ {current}   ->  proceed
otherwise                    ->  refuse, naming both schemes and the way forward
```

The refusal is not an ingestion failure; it is a migration prompt. An operator
who genuinely intends the change acknowledges it:

```bash
python -m app.jobs.ingest_whatsapp_export --confirm --allow-fingerprint-migration
```

A fresh database never trips the gate, and a `--dry-run` never trips it either
— it writes nothing, so it cannot create a mixture, and refusing the
diagnostic exactly when it is needed would be perverse.

**Reconciling** means deciding what happens to the existing rows before
mixing: re-fingerprint them under the new scheme, or archive them, or accept
the mixture knowingly and have analytics filter on `fingerprint_version`.
Phase 08 deliberately does not choose for you — the right answer depends on
what changed and on how much history exists.

`repository.distinct_fingerprint_versions()` reports what is stored, so a
reconciliation can find what it has to reconcile.

### Message fingerprint

```json
{
  "version": "whatsapp-message-v2",
  "timestamp": "<UTC ISO-8601>",
  "kind": "authored",
  "sender": "<normalized sender or null>",
  "body": "<normalized body>"
}
```

Serialised with sorted keys, fixed separators and UTF-8 (not escaped, so the
digest is over the real Hebrew and emoji), then SHA-256.

It contains **only** what makes a message itself. Excluded deliberately: file
name, file hash, source import id, message index, line number, ingestion
time, database id. Including any of them would give the same message a
different identity in every export, destroying the cross-export deduplication
this exists to provide.

## 8. Canonical messages versus occurrences

```text
Export A = M1 M2 M3
Export B = M1 M2 M3 M4 M5

whatsapp_messages             5 rows   (logical identities)
whatsapp_message_occurrences  8 rows   (appearances)
source_imports                2 rows   (succeeded)
```

Provenance grows; facts do not. Later occurrences are never discarded — they
are the record of which export contained which message.

`source_message_index` is **0-based logical message order**, not physical line
number, and is the authoritative tie-breaker within an export when timestamps
are equal. Database ids are never used for conversation order.

## 9. Normalisation

Conservative by design, because anything removed becomes invisible to
deduplication forever.

Applied: Unicode NFC, CRLF/CR to LF, trimming of leading and trailing
whitespace on the whole body.

**Not** applied: lowercasing, punctuation stripping, emoji removal, internal
whitespace squeezing, URL rewriting, or removal of `CHG` / `INC` / `PRB` /
`RITM` strings. Two messages differing only in an emoji or a change number are
different messages.

### The two markers the export writes about itself

Both are textual facts the export states, and the discipline in both cases is
the same: record what the marker says, infer nothing further.

**`<This message was edited>`** is appended by WhatsApp. It is removed before
the body is normalised, and the fact that an edit happened is kept on the
message.

This is the one exception to the conservatism above, and it exists for the same
reason as the rule. An export taken before an edit and one taken after carry
the same message; leaving the marker in would fingerprint them differently and
produce exactly the duplicate the fingerprint exists to prevent. Because it
changes canonical identity, it is why the scheme is `whatsapp-message-v2` and
not `v1` — see [Changing the fingerprint scheme](#changing-the-fingerprint-scheme).

Only a marker at the *end* of the message is removed, which is where the client
puts it. A message quoting the phrase mid-text keeps it.

What the message said before the edit is **not** stored, because the export does
not contain it. There is no `original_body`, no `previous_body` and no
reconstruction. A field implying otherwise would invite a reader to believe
CloudVision had seen text it never saw.

**`צוות NOC כתבו:`** at the start of a message marks an official NOC update, and
it is the only thing that does. It is recorded on the message as `noc_origin`.

Sender identity establishes nothing. In this deployment one person relays
everything, so treating a name as authority would mark the entire export
official — including their ordinary messages. A message quoting the phrase
mid-text is not an NOC update either; the marker is anchored to the start.

## 10. The minute-precision limitation

Text exports carry no globally unique message id. Two genuinely different
messages can share a timestamp (at export precision), sender, kind and body,
and are then indistinguishable.

When that happens inside one export:

- **one** canonical `whatsapp_messages` row — the content is identical;
- **two** occurrence rows — the positions differ and provenance is kept;
- `same_import_fingerprint_repeats` is incremented so it is visible.

The occurrence index is deliberately **not** added to the canonical
fingerprint. Doing so would make the same message hash differently in every
export and break cross-export deduplication entirely — trading a rare,
visible ambiguity for a permanent, silent one.

Phase 09 should treat multiplicity as an occurrence-level fact.

## 11. Partial-failure recovery

```text
source_import -> running
batch 1 commits
batch 2 commits
batch 3 fails
source_import -> failed          (committed batches remain)
```

Rerunning the same file resumes the *same* import row and replays the
positions it already wrote; `ON CONFLICT DO NOTHING` on
`(source_import_id, source_message_index)` absorbs them, and the missing tail
is filled in.

Success is recorded only after reconciliation:

```text
occurrences_inserted + occurrences_existing == logical_messages
```

A failed exact file is never permanently un-importable.

## 12. File safety

The file is stat-ed, hashed byte for byte, then stat-ed again. If size or
mtime moved, the import fails and is **not** marked successful — a copy still
in flight would otherwise be stored as a whole conversation. Stability is
re-checked after parsing, before success.

A file that is not valid UTF-8 fails loudly. Errors are never replaced with
substitution characters: a mangled Hebrew message would import successfully,
look plausible, and carry a wrong fingerprint forever.

## 13. File lifecycle

**Nothing is ever deleted or moved.** The newest export is processed and every
file stays exactly where it is. "The import worked" and "it is safe to remove
the source" are different claims, and only the first is established here.

`input-export/archive/` is excluded from selection, so an operator may move
processed exports there by hand without them being re-selected.

## 14. Counters

```text
Parsed:                        Stored:
  physical_lines                 canonical_inserted
  logical_messages               canonical_reused
  authored_messages              occurrences_inserted
  system_events                  occurrences_existing
  orphan_lines                   same-import repeats
  malformed_headers
```

The two stored dimensions do not sum together, deliberately.
`occurrences_inserted + occurrences_existing` equals `logical_messages`;
`canonical_inserted + canonical_reused` counts logical *identities* and is
smaller whenever exports overlap.

| Exit | Meaning |
|---|---|
| 0 | imported, or this exact file had already been imported |
| 1 | the import failed |
| 2 | confirmation missing — nothing read or written |
| 3 | no eligible export, or an unsupported file |

A fingerprint-scheme refusal exits `1` with a message naming both schemes and
the flag that accepts the migration.

## 15. Dry run

Selects, hashes, decodes, parses, normalises, fingerprints, detects an
already-imported file, and reports every counter — while writing **nothing**
to `source_imports`, `whatsapp_messages` or
`whatsapp_message_occurrences`. It archives nothing and deletes nothing.

## 16. Privacy

No message body, sender list or phone number is logged. Logs and diagnostics
carry the source import id, a file-hash prefix, a message index, a line number
and a reason code. Provenance stores counters and versions — never the export
text.

## 17. What Phase 08 does not do

It does not touch ServiceNow. A message saying an activity was approved for
12:00 is evidence about a change; it is not the change's lifecycle, and nothing
in the ingestion path writes to a ServiceNow mirror at all. Where the two
disagree about a state, a planned start or an actual end, ServiceNow is the
answer.

No conversation grouping, no ServiceNow correlation, no `message_record_links`,
no extraction of CHG/INC/PRB/RITM numbers into links, no `people` rows, no
sender-to-employee resolution, no AI, no embeddings, no summarisation, no
directory watcher, no scheduler.

Record numbers and sender text are preserved exactly so Phase 09 can do that
work with full information. It now does:
[`WHATSAPP_CORRELATION.md`](WHATSAPP_CORRELATION.md) describes how one import
is selected, grouped into conversations and correlated to the ServiceNow
mirrors — and, importantly, how the three version fields this document
defines decide which stored messages are eligible to take part.

## 18. Guarantees

| Guarantee | How |
|---|---|
| No duplicate canonical message | `UNIQUE(fingerprint)`, enforced by PostgreSQL |
| No duplicate occurrence | `UNIQUE(source_import_id, source_message_index)` |
| Every appearance is kept | occurrences are inserted per import, never deduplicated by fingerprint |
| An exact rerun changes nothing | content+parser identity on `source_identifier` |
| A rename is not new content | identity is the digest, never the filename |
| A future parser can reprocess | the identifier carries `parser_version` |
| A future fingerprint scheme can be applied | the identifier carries `fingerprint_version` |
| Two fingerprint schemes never mix silently | the importer refuses until the migration is acknowledged |
| A failed import stays retryable | the row is reused, not blocked |
| A half-copied file cannot be stored | stat, hash, stat again, and re-check after parsing |
| A mangled encoding cannot be stored | strict UTF-8, no replacement characters |
| No source file is lost | nothing is deleted or moved |
| No chat content in logs | identifiers, counters and reason codes only |
| Nothing external is contacted | no ServiceNow, Grafana, AI or network call anywhere in the path |
