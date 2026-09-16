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
owns a WhatsApp domain job that finishes what an upload starts — noise
filtering, projection, correlation, search publication — and resumes any stage a
previous cycle left owed.

**It does not watch the file.** Source arrival is an upload: the Knowledge
Sources page validates, imports and records what it did, so an idle cycle
discovers that there is nothing to do from two database rows rather than from
the export. The `(mtime_ns, size)` signature this job once used, and the
hash-every-cycle rule that briefly replaced it, are both gone — see
[RUNTIME_ORCHESTRATION.md](RUNTIME_ORCHESTRATION.md) for why each was wrong. The
cost is that a file dropped into `input-export/` by hand is no longer picked up
on its own; the commands in this runbook are how it gets imported, and they are
also the operator recovery tools.

### Uploading a new export from the browser

The ordinary way to supply a new export, and the same act as replacing the file
by hand: **Knowledge sources** (the database icon in the header) → the WhatsApp
card → **ייבוא קובץ ייצוא חדש**.

**Two steps, and the separation is the point.** Choosing a file in a dialog used
to import it, so picking the wrong one replaced the live export before anybody
could read a word about it.

```text
POST /api/knowledge/whatsapp/validate   body: the .txt file itself (not multipart)
     -> { token, messages_in_file, messages_new, already_imported, semantics_drift }

POST /api/knowledge/whatsapp/import     body: { token }
     -> { accepted, messages_new, messages_skipped, projected, stage, canonical_replaced }
```

Validation streams the body to a staging file beside `_chat.txt` (refusing
anything over 256 MB as it streams), checks it decodes as UTF-8 and parses,
refuses a changed interpretation, and keeps the candidate under a name derived
from **its own SHA-256** — which is the token. Confirmation takes the WhatsApp
writer lock, re-reads the candidate that token names, imports the delta,
publishes the projection, and only then replaces `_chat.txt`. The ordering and
the reasons behind it are in
[§11b](#11b-how-an-export-arrives-staging-confirmation-promotion).

**A refused upload changes nothing.** The live export is replaced last, after
everything else has succeeded, so an empty file, a PDF, a CSV, a cancelled
browser tab or a dropped connection all leave the current export exactly as it
was.

**A lost response is not a refusal.** If the reply never arrives, the browser
knows the request was sent and nothing more: the server may have promoted the
new file and died on the way back. The page reports that the final state could
not be confirmed and says to refresh and check the source status — it does
**not** claim the previous file is unchanged. Only structured evidence from the
server may claim that, which is what `canonical_replaced: false` is for.

**There is no filename parameter**, and the destination is computed from
configuration. Path traversal is not filtered here; it is impossible, because
nothing the client sends contributes to where the file lands.

Both responses are counters and states only — no message text, no sender, no
path. `messages_skipped` is the history the watermark recognised; on a successor
export it should be nearly the whole file, see §7a.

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
| Have we imported this content *under these semantics*? | `parser_version+message_version[+noise_version]:sha256` | `source_imports.source_identifier` |
| Have we seen this exact message? | `source_key` | `whatsapp_messages.source_key` |
| How far has ingestion got? | `last_source_key` | `whatsapp_sync_state` |

### File identity

SHA-256 of the exact bytes, never the filename. Exports are routinely
re-downloaded under a new name, and a rename does not make a conversation new.

### The versioning contract

Three things are versioned independently, and they answer different
questions:

| Version | Decides |
|---|---|
| `file_sha256` | which bytes these are |
| `parser_version` | what the messages **are**: which lines are headers, how a multiline body is joined |
| `message_version` | which rules turn one parsed line into one stored message |

**`message_version` was `fingerprint_version`.** The old name pointed at the
SHA-256 scheme that computed `whatsapp_messages.fingerprint`, and both the
column and the scheme went in migration `0027`: identity is `source_key`, which
is structural. The version outlived them because it never only meant "which
hash" — it means what a stored message *is*, which the corpus still has to
answer, and `v2` is what it reached when the export's own "this message was
edited" marker began being stripped.

Two things about the rename are worth knowing:

* **the value did not change.** `whatsapp-message-v2` is written into every
  `source_imports.source_identifier` this deployment holds, and a new value
  would orphan all of them;
* **identities recorded under the old field name still compare correctly.** The
  interpretation identity now reads `message=…` where it used to read
  `fingerprint=…`, and a stored one carrying the old name is translated when it
  is parsed — so it is neither mistaken for a drift nor allowed to hide one.

`source_imports` has a generic `UNIQUE(source_name, source_identifier)`, which
admits exactly one row per value. Keying it on the digest alone would mean a
successful import under one set of semantics **permanently blocked** ever
reprocessing the same file under new ones — the versioning would exist but
could never be acted on.

**The policy: both semantic versions participate in the identity.**

```text
source_identifier = "<parser_version>+<message_version>+<noise_version>:<file_sha256>"
content_hash      = "<file_sha256>"
```

| Situation | Result |
|---|---|
| Same file, same semantics, previously succeeded | no-op |
| Same file, same semantics, previously failed | resumed and completed |
| Same file, renamed, same semantics | no-op — identity is the bytes |
| Same file, **new parser version** | eligible by identifier, and refused until the old reading is cleared — see below |
| Same file, **new message version** | the same |

The raw digest stays in `content_hash`, so "have we ever seen this file" is
answerable on its own, across every semantic version.

Nothing re-imports automatically. Nothing polls the file either; a version bump
makes a file *eligible*, and an operator still has to run the command.

### Changing a semantic version

**Eligible is not the same as safe, and the two are decided separately.**

The identifier decides eligibility. Keying it on the digest alone would mean a
success under one interpretation permanently blocked the file from ever being
read under another, so both semantic versions participate in it and a bump makes
the file importable again.

The interpretation guard decides safety, and it refuses. Under new rules the
same lines mean different instants or different messages, so every message takes
a different `source_key`; importing on top of the stored reading writes a second
copy of the conversation rather than replacing the first. The importer stops
before anything is written, names the fields that moved, and points at
`--confirm --reinterpret`, which removes the old reading first — see
[§11b](#11b-how-an-export-arrives-staging-confirmation-promotion).

> **What is *not* the reason.** There used to be a separate gate specifically
> for the fingerprint scheme, with an `--allow-fingerprint-migration`
> acknowledgement. Its hazard was different: message identity *was* a SHA-256
> fingerprint, so the same real-world message stored under two schemes was two
> rows and every operational count doubled. Migration
> `0027_whatsapp_source_key` replaced the identity itself with
> `(epoch_seconds << 20) | ordinal`, derived from what the export says rather
> than from a hash of its content, so two schemes cannot produce two rows. That
> gate, the `fingerprint_version` column, `FingerprintVersionMismatchError` and
> `repository.distinct_fingerprint_versions()` are all gone. What remains is the
> general rule above, which is about not keeping two readings at once and
> applies to every field of the interpretation equally.

What a *parser* bump means is unchanged, and it is the case that still matters:
it makes a file eligible for deliberate reprocessing, because a different parser
may genuinely read different messages out of the same bytes.

### Message identity: `source_key`

```text
source_key = (epoch_seconds << 20) | ordinal_within_second
```

`epoch_seconds` is the message's own timestamp in UTC. `ordinal` is its position
among the messages sharing that exact second, **counted from the start of the
export, every time**.

It contains **only** what makes a message itself. Excluded deliberately: file
name, file hash, source import id, line number, ingestion time, database id.
Including any of them would give the same message a different identity in every
export, destroying the cross-export deduplication this exists to provide.

Three properties follow, and the pipeline rests on all three:

- **Deterministic.** Reading the same export twice yields the same keys, so a
  reprocessing reuses rows rather than duplicating them.
- **Ordered.** The key sorts chronologically, so it doubles as the ingestion
  watermark - see §7a.
- **Exact within a second.** Because the ordinal is *inside* the key, a boundary
  falls between two messages of one second rather than through them, which a
  timestamp watermark cannot express.

It replaced a SHA-256 fingerprint over (timestamp, kind, sender, body). At the
million-message scale this system is designed for, that was ~64 MB of hex before
its index, against 8 MB of ordered integers.

One behaviour changed with it, deliberately: **two identical lines in one export
are now two messages**, where the fingerprint made them one row with two
occurrences. Declaring two lines "the same message" requires comparing their
bodies, and the incremental skip below must reach its verdict from the key
alone - before normalisation and before any database contact - which is what
lets a successor export skip a million messages without reading them.

### 7a. Incremental ingestion — the watermark

**An ordinary import is incremental.** WhatsApp exports are cumulative: today's
file contains everything yesterday's did, plus what was said since. Ingestion
reads the stored boundary and skips everything at or below it:

```text
key <= last_source_key   ->  skipped_historical += 1, no further work
key >  last_source_key   ->  classify, normalise, store
```

The skip happens before noise classification, before normalisation and before
any database contact, so a successor export carrying 1,000,000 unchanged
messages and 700 new ones does 700 messages' worth of work.

`skipped_historical` in the run summary is what makes that checkable rather than
claimed. On a successor export it should be nearly the whole file.

**The boundary moves with the rows, not after them.** Each page of new messages
commits its rows, its occurrences and the watermark advance in one transaction.
So a run killed halfway through leaves a boundary that names exactly what
survived: the next run resumes there rather than reprocessing, and no message is
ever declared ingested when it is not there.

`whatsapp_sync_state.last_source_key` only ever moves **forward**. The advance is
a conditional `UPDATE`, so a slow worker that began before a newer batch
committed cannot drag it back.

Search acknowledgement is tracked separately (`search_acked_source_key`): a batch
whose database work committed and whose indexing failed must leave the database
boundary forward and the search boundary behind, so the next cycle still owes
the publication.

Each run also writes one `whatsapp_ingest_batches` row - status, the boundary
before and after, how much it stored and how much it skipped, and the file it
read. That is the provenance that used to be an occurrence row per message per
export.

**To reprocess an export from the beginning**, which is what a parser bump
wants:

```bash
python -m app.jobs.ingest_whatsapp_export --confirm --from-start
```

It is safe: the key is derived from the export rather than from a hashing rule,
so reprocessing reuses every row it already has, and the conditional advance
means a run from zero cannot pull the boundary backwards.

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
reason as the rule. An export taken before an edit and one taken after carry the
same message, and the stored body should be the message rather than a note the
client appended to it.

It mattered more under the old identity than it does now. Canonical identity
*was* a hash of the normalised body, so leaving the marker in made the two
exports disagree about the same message and produced exactly the duplicate that
hash existed to prevent — which is why the scheme reached `whatsapp-message-v2`
and stopped at `v1`. Under `source_key` the message keeps its identity either
way, because the key is its position in time rather than a digest of its text.
The marker is still stripped, because it is an artefact WhatsApp appends rather
than something anybody typed.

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

## 10. Two identical lines in one export

Text exports carry no globally unique message id. Two genuinely different
messages can share a timestamp (at export precision), sender and body, and are
then indistinguishable by content alone.

`source_key` resolves it positionally: the key is
`(epoch_seconds << 20) | ordinal_within_second`, so the first and second
retained line of that second take different ordinals. Two identical lines in one
export are therefore **two canonical messages**, each with its own occurrence.

> **This reverses Phase 08's answer, deliberately.** Under the SHA-256
> fingerprint the pair was *one* canonical row with two occurrences, and a
> `same_import_fingerprint_repeats` counter reported the ambiguity. Both the
> fingerprint and that counter are gone. Deciding that two lines are "the same
> message" requires comparing their bodies, and the skip path that makes
> ingestion incremental has to reach its verdict from the key alone — before
> normalisation and before any database contact — which is what lets a successor
> export skip a million messages without reading them.

Cross-export deduplication is unaffected: the key is derived deterministically
from the export's own content and position, so re-processing an export reuses
the rows it already wrote rather than creating a second copy.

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

## 11b. How an export arrives: staging, confirmation, promotion

An export reaches CloudVision through the Knowledge Sources page, and the upload
is **two calls**, not one:

```text
POST /api/knowledge/whatsapp/validate     (the file as the request body)
    stage the candidate as input-export/.staging/<its own sha256>.txt
    parse it, count its messages, prove its source order
    compare it against the stored watermark and interpretation
    -> { token, messages_in_file, messages_new, already_imported,
         semantics_drift, semantics_changed_fields }
    *** nothing has changed ***

POST /api/knowledge/whatsapp/import?token=<the token above>
    take the single WhatsApp writer lock
    refuse if the interpretation has drifted
    ingest the candidate delta            (still reading from .staging/)
    group and publish the projection
    promote the candidate to input-export/_chat.txt     <- the file moves HERE
    record what was done
```

Three things this ordering buys, each of which an independent review found
missing:

**A failed import cannot destroy the live export.** The canonical file used to
be replaced *before* ingestion was attempted, so a file that parsed and then
failed to ingest left the system with no good export and an error message that
said nothing had changed. Promotion is now the last step, and every failure
before it leaves `_chat.txt` byte-for-byte as it was. The API says so honestly:
`stage` is one of `ingested`, `projected` or `promoted`, and
`canonical_replaced` is the file's own truth.

**Choosing a file does not import it.** The single-call endpoint imported on
selection, so picking the wrong file in a browser dialog replaced a year of
history before anybody could read a word. The operator is now shown what the
candidate holds and what would change, and must confirm.

**A candidate is addressed by its own content, so two of them cannot collide.**
The token is the candidate's SHA-256, and it is also the staging filename:
`.staging/<sha256>.txt` with `.staging/<sha256>.json` beside it. There was one
staging path for a while, which is worse than it sounds - validating A, then B,
then confirming A promoted **B's** bytes under A's token, because the second
validation had overwritten the first candidate in place. Confirmation loads the
candidate the token names and re-verifies its digest before promoting it, so a
confirmation can never be applied to bytes the operator never saw.

**One writer.** `cloudvision:whatsapp:writer` is held across the whole
transition - ingest, publish *and* the filesystem promotion - because the
canonical file and the published boundary are two halves of one fact. A lock
around only the database work would let two uploads race on the file.

### A staged candidate that is never confirmed

It stays under `input-export/.staging/` as `<sha256>.txt` with `<sha256>.json`
beside it recording its digest, size, message count and how far it got. That is
deliberate: a crash between ingestion and promotion is recoverable because the
candidate is still identifiable by the token the operator was given. A later
validation does **not** overwrite it - a different file has a different digest
and so a different name - and abandoned candidates are swept after twelve hours,
with whatever is currently staged left alone. A candidate is never mistaken for
an export to import: selection iterates the export directory for *files*, and a
candidate is inside a subdirectory.

### Interpretation drift

Every ingestion path - upload, CLI, monitor, bootstrap and recovery - builds one
identity from settings (`app.services.whatsapp.semantics`):

```text
parser | message | grouping | noise | date_order | timezone | gap_minutes
```

If the stored rows were produced under different values for any field both
identities carry, the upload is **refused before anything is mutated** and the
recorded identity is left alone. Importing under changed rules would store the
new reading *beside* the old one rather than replacing it - a corrected
`date_order` moves every message by months and so gives every message a
different `source_key` - which would silently double the corpus.

The importer's identity used to carry only three of those fields, and the upload
used to overwrite the recorded one with the current settings on every upload,
which turned the drift detector into a drift eraser. Reconciling a real drift is
an operator decision and an operator command, never a scheduled one.

The `message` field was recorded as `fingerprint` until the fingerprint
architecture was retired. An identity stored under the old name is translated
when it is read, so it compares field for field against a freshly built one
rather than name for name — it is neither mistaken for a drift nor allowed to
hide one.

---

## 12. File safety

The file is stat-ed, hashed byte for byte, then stat-ed again. If size or
mtime moved, the import fails and is **not** marked successful — a copy still
in flight would otherwise be stored as a whole conversation. Stability is
re-checked after parsing, before success.

A file that is not valid UTF-8 fails loudly. Errors are never replaced with
substitution characters: a mangled Hebrew message would import successfully,
look plausible, and stay in the corpus as a canonical message nobody wrote.

## 13. File lifecycle

**Nothing is ever deleted or moved.** The newest export is processed and every
file stays exactly where it is. "The import worked" and "it is safe to remove
the source" are different claims, and only the first is established here.

`input-export/archive/` is excluded from selection, so an operator may move
processed exports there by hand without them being re-selected.

## 14. Counters

```text
Parsed:                        Stored:              Not stored:
  physical_lines                 canonical_inserted   filtered[category]
  logical_messages               canonical_reused     skipped_historical
  authored_messages              occurrences_inserted
  system_events                  occurrences_existing
  orphan_lines
  malformed_headers
```

The dimensions do not sum together, deliberately.
`occurrences_inserted + occurrences_existing` equals
`logical_messages - filtered_total`; `canonical_inserted + canonical_reused`
counts logical *identities* and is smaller whenever exports overlap.

`skipped_historical` is the counter that makes "this import was incremental"
checkable rather than claimed: for a successor export it should be almost the
whole file — 1,000,000 skipped against 700 inserted, not 1,000,700 processed.

> **`same_import_fingerprint_repeats` is gone**, along with the fingerprint it
> counted. It reported the same fingerprint at two positions in one export. Two
> identical lines now take different within-second ordinals and so are two
> canonical messages, which the counter could only ever report as zero — see
> [§10](#10-two-identical-lines-in-one-export).

| Exit | Meaning |
|---|---|
| 0 | imported, or this exact file had already been imported |
| 1 | the import failed |
| 2 | confirmation missing — nothing read or written |
| 3 | no eligible export, or an unsupported file |

A changed *interpretation* — date order, timezone, conversation gap, parser or
noise version — also exits `1`, naming the fields that moved and leaving the
stored reading untouched. (There is no fingerprint-scheme refusal any more; that
gate and its `--allow-fingerprint-migration` acknowledgement went with the
fingerprint.)

## 15. Dry run

Selects, hashes, decodes, parses, normalises, derives each `source_key`, detects
an already-imported file, and reports every counter — while writing **nothing**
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
| No duplicate canonical message | `UNIQUE(source_key)`, enforced by PostgreSQL |
| A message's identity is its place in the conversation | `source_key = (epoch_seconds << 20) \| ordinal` |
| An export that steps backwards in time is refused | source order is validated before anything is written |
| No duplicate occurrence | `UNIQUE(source_import_id, source_message_index)` |
| Occurrences grow by the delta only | an import writes occurrences for the messages it introduced |
| An exact rerun changes nothing | content+parser identity on `source_identifier`, and a no-op projection run |
| A rename is not new content | identity is the digest, never the filename |
| A future parser can reprocess | the identifier carries `parser_version` |
| A changed interpretation is refused, not applied | one semantics identity, compared field-wise; `semantics_drift` |
| Ingesting is not publishing | `published_source_key` advances only when a grouping run commits |
| The previous projection stays visible until a replacement exists | readers resolve the published boundary, never the newest import |
| Search acknowledges only what it indexed | the boundary is captured before the refresh and cannot pass `published_source_key` |
| An upload cannot destroy the live export | the candidate is staged, and promoted only after it is published |
| A failed import stays retryable | the row is reused, not blocked; the candidate is kept |
| A half-copied file cannot be stored | stat, hash, stat again, and re-check after parsing |
| A mangled encoding cannot be stored | strict UTF-8, no replacement characters |
| No source file is lost | nothing is deleted or moved |
| No chat content in logs | identifiers, counters and reason codes only |
| Nothing external is contacted | no ServiceNow, Grafana, AI or network call anywhere in the path |

> **Historical note.** Until Phase 17.1 the first row read
> `UNIQUE(fingerprint)` and a row below it said *every export appearance is
> retained, never deduplicated by fingerprint*, alongside a
> `--allow-fingerprint-migration` gate. None of that describes the current
> system: the SHA-256 fingerprint column, the migration gate and the
> per-import full-occurrence growth were all removed in this phase. An
> independent review found this table still asserting them, which is why the
> distinction between *what the system does* and *what it used to do* is now
> marked rather than left to the reader. The historical design is described in
> [§7](#7-identity-source_key) and in the phase report; it is not guidance.
