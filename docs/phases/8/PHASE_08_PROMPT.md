# CloudVision — PHASE_08_PROMPT.md
## WhatsApp Export Ingestion and Duplicate Protection

Implement **Phase 08 only**. Do not start Phase 09.

Before changing code, inspect the current repository and accepted Phase 01–07 artifacts, especially `PROJECT_SPEC.md`, `PHASES.md`, the current DB/data-dictionary docs, the Phase 03 WhatsApp/provenance schema, `source_imports`, `whatsapp_messages`, `whatsapp_message_occurrences`, existing CLI/job patterns, logging, migrations, and tests. The current repository is the source of truth for actual names and revision IDs.

## 1. Objective

Implement deterministic local ingestion of exported WhatsApp group-chat text files into PostgreSQL.

Phase 08 must:
- use the canonical `input-export/` directory
- select the newest eligible export by default
- allow an explicit file override
- parse authored messages, multiline messages, and system/event lines
- preserve Hebrew, English, mixed RTL/LTR text, emoji, URLs, and record numbers
- create stable canonical message fingerprints
- deduplicate canonical messages across overlapping full exports
- preserve one occurrence for every appearance in every imported export
- detect byte-identical export reruns by exact file SHA-256
- be idempotent and safely retryable after partial failure
- write provenance through the existing Phase 03 schema
- make zero ServiceNow, Grafana, AI, or public-internet calls

Do not implement Phase 09 correlation, identity resolution, AI, RAG, embeddings, summarization, dashboards, or file watching.

## 2. Canonical directory

The canonical directory is:

```text
input-export/
```

Do not use the old name:

```text
export-input/
```

`input-export/` and any real exports beneath it must remain git-ignored. Do not commit chat exports.

## 3. CLI and selection

Provide an explicit manual job, using repository conventions, conceptually:

```bash
python -m app.jobs.ingest_whatsapp_export --dry-run
python -m app.jobs.ingest_whatsapp_export --confirm
python -m app.jobs.ingest_whatsapp_export --confirm --file input-export/<export>.txt
```

A persistent run requires `--confirm`.

Default selection:
1. explicit `--file` if supplied
2. otherwise newest eligible regular `.txt` file directly under `input-export/`
3. sort by filesystem `mtime_ns` descending
4. use one documented deterministic filename tie-breaker

Ignore:
- directories
- archive subdirectory
- `.tmp`, `.part`, editor temp files
- unsupported extensions
- zero-byte files unless explicitly supported

Do not process every file by default.

## 4. Supported scope

Phase 08 supports WhatsApp exported **text chat history** (`.txt`).

Do not silently add broad zip/media extraction.

If the operator supplies a zip/bundle, fail clearly with the supported-input policy.

Media binaries are out of scope. Textual placeholders such as omitted-media markers may be stored as source text when present.

## 5. Encoding

Read UTF-8 safely, including UTF-8 BOM.

Do not transliterate or strip Hebrew/emoji.

If decoding fails:
- fail clearly
- identify the file without leaking message content
- do not partially mark the import successful
- do not silently replace undecodable bytes with replacement characters

## 6. Supported WhatsApp header formats

Implement explicit parser strategies/patterns rather than one hidden brittle regex.

Support and test at least the project-relevant structural forms:

```text
13/08/2026, 09:14 - Alice: Message
13/08/2026, 09:14:22 - Alice: Message
[13/08/2026, 09:14] Alice: Message
[13/08/2026, 09:14:22] Alice: Message
```

Do not silently guess ambiguous date order.

Use an explicit configuration, conceptually:

```text
WHATSAPP_EXPORT_DATE_ORDER=DMY
WHATSAPP_EXPORT_TIMEZONE=<defaults explicitly to APP_TIMEZONE>
```

Validate configuration.

If more formats are already required by repository samples, support them explicitly and document them.

## 7. Timestamp semantics

WhatsApp export timestamps normally have no timezone suffix.

Interpret them in the configured WhatsApp export timezone, never the machine OS timezone.

Flow:

```text
raw export local timestamp
→ parsed naive datetime
→ attach configured ZoneInfo
→ aware datetime
→ PostgreSQL TIMESTAMPTZ
```

If seconds are absent, preserve the source precision by treating seconds as `00`; do not invent seconds from message order.

Store/preserve the original raw timestamp text in provenance where the current schema allows.

## 8. Multiline messages

One logical message may span many physical lines.

A recognized message header starts a new logical message.

Non-header lines after a valid message are continuations of that logical message until the next valid header or EOF.

Preserve meaningful embedded newlines.

Do not split one multiline message into several canonical messages.

## 9. Orphan and malformed lines

A non-header line before any valid first message is an orphan unless it matches an explicitly supported WhatsApp banner/event rule.

Do not fabricate a previous message.

A line that resembles a timestamped message header but is malformed must not automatically be appended to the previous message.

Track/report:
- orphan lines
- malformed headers
- unsupported timestamped lines

Prefer a strict default. Correctness is more important than best-effort silent ingestion.

## 10. Authored vs system/event messages

Do not pretend every timestamped export event is a user-authored message.

For authored messages:

```text
kind = authored
sender = parsed sender text
body = message body
```

For system/group events:

```text
kind = system
sender = NULL
body = raw event text after the timestamp
```

Do not create a fake sender named `System`.

Do not semantically decompose group events yet.

If the current Phase 03 schema lacks a message-kind concept required for correctness, add the minimum reviewed migration.

## 11. Sender semantics

Preserve source sender display text conservatively.

Do not:
- create `people` rows
- merge senders by display name
- phone-normalize senders into employees
- resolve senders to ServiceNow users
- infer identity or hierarchy

Phase 08 is ingestion only.

## 12. Canonical message vs occurrence

Use the Phase 03 split exactly:

```text
whatsapp_messages
= canonical deduplicated logical messages

whatsapp_message_occurrences
= each appearance of a canonical message in a specific imported export
```

Example:

Three overlapping exports contain the same message:

```text
whatsapp_messages: 1 row
whatsapp_message_occurrences: 3 rows
```

Do not discard later occurrences; they are provenance.

## 13. Exact source-file identity

Compute:

```text
file_sha256 = SHA-256 of exact file bytes
```

This answers:

```text
Have we already imported this exact export content?
```

Do not use filename as identity.

A renamed byte-identical export is still the same exact source content.

Store the digest in `source_imports` or the minimal existing provenance structure.

Prefer storing basename, size, and relative metadata; avoid durable absolute workstation paths.

## 14. Exact same file rerun

If an exact file SHA-256 already has a successful import:
- default to a clear no-op
- create no duplicate canonical messages
- create no duplicate occurrences
- do not create a misleading duplicate successful import row

A diagnostic `--force` is optional only if provenance remains coherent.

A previously **failed** import of the same exact file must remain retryable.

## 15. Canonical message fingerprint

Use a cryptographic digest:

```text
SHA-256
```

Never Python `hash()`.

Define/version the algorithm, e.g.:

```text
fingerprint_version = whatsapp-message-v1
```

The canonical fingerprint must exclude export-specific occurrence data.

Recommended semantic inputs:

```text
canonical timestamp
message kind
normalized sender when authored
normalized body
```

Do **not** include:
- source file name
- file hash
- source import ID
- source message index
- physical line number
- ingestion timestamp
- DB ID

## 16. Canonical normalization

Use conservative normalization only.

Recommended:
- Unicode NFC
- CRLF/CR → LF
- trim source-artifact leading/trailing whitespace where documented
- preserve paragraph breaks
- preserve punctuation
- preserve emoji
- preserve URLs
- preserve CHG/INC/PRB/RITM-like strings
- preserve Hebrew content

Do not:
- lowercase everything
- remove punctuation
- remove emoji
- strip incident/change numbers
- collapse meaningful multiline content
- perform semantic rewriting

## 17. Canonical serialization

Use deterministic serialization, e.g.:

```json
{
  "version": "whatsapp-message-v1",
  "timestamp": "<UTC ISO-8601>",
  "kind": "authored",
  "sender": "<normalized sender or null>",
  "body": "<normalized body>"
}
```

Serialize in a deterministic UTF-8 form with stable key ordering/separators, then SHA-256.

## 18. Same semantic fingerprint twice in one import

Text exports do not provide a globally unique WhatsApp message ID.

Two genuinely different messages can theoretically have identical:
- timestamp at export precision
- sender
- kind
- body

Do not hide this source limitation.

If the same fingerprint appears twice within one export:
- keep one canonical `whatsapp_messages` row
- keep two occurrence rows because positions differ
- increment a diagnostic collision/repeat counter
- do not add occurrence index to the canonical fingerprint, because that would break cross-export dedupe

Document this limitation for Phase 09.

## 19. Occurrence identity/order

Use the existing PostgreSQL uniqueness equivalent to:

```text
UNIQUE(source_import_id, source_message_index)
```

`source_message_index` is the deterministic **logical message order**, not physical line number.

Choose 0-based or 1-based indexing once, document it, and test it.

Store source line start/end additionally if the schema supports it or a minimal migration is justified.

Within one export, `source_message_index` is the authoritative tie-breaker when timestamps are equal.

Do not rely on DB insertion IDs for conversation order.

## 20. PostgreSQL duplicate authority

Canonical duplicate protection must be enforced by PostgreSQL:

```text
UNIQUE(fingerprint)
```

Occurrence duplicate protection must also be database-backed.

Use `INSERT ... ON CONFLICT ...` or repository-consistent equivalents.

Do not rely only on Python `SELECT-then-INSERT`.

## 21. `source_imports`

Create/reuse one import provenance row per accepted source-export processing attempt according to the existing schema.

Capture, where supported:

```text
source_name = whatsapp
file SHA-256
basename
file size
mtime
parser version
fingerprint version
status
started/finished timestamps
message counters
```

Do not store the full export in JSONB.

Use explicit statuses following repository conventions, e.g. running/succeeded/failed.

Success is recorded only after parsing and DB reconciliation complete.

## 22. Parser versioning

Define explicit versions:

```text
whatsapp-parser-v1
whatsapp-message-v1
```

Store them in provenance.

If parser/fingerprint semantics materially change later, bump versions rather than silently changing historical interpretation.

## 23. Streaming and batching

Do not read the full chat history into one giant list.

Recommended flow:

```text
open stable file
→ stream physical lines
→ parser yields one logical ParsedWhatsAppMessage at a time
→ bounded DB batch
→ canonical upsert
→ occurrence insert
→ commit batch
```

The parser should retain only bounded current-message state.

A reasonable import-local set of fingerprints for diagnostics is acceptable for ordinary exports, but do not retain full message objects unnecessarily.

## 24. Partial-failure recovery

Use a safe recovery model.

Preferred:

```text
source_import begins running
batch 1 commits
batch 2 commits
batch 3 fails
source_import becomes failed
```

Committed canonical/occurrence data may remain.

Rerunning the same exact file must safely replay and complete missing data without duplicate canonical rows or duplicate occurrence indexes.

Prefer resuming/reusing the failed source import for the same file hash if the current schema makes that coherent.

Do not let one failed row permanently block exact-file retry.

## 25. File stability

Protect against ingesting a file that is still being copied/modified.

At minimum:
1. stat size/mtime before read
2. hash/read the exact bytes
3. verify file stat/content stability after read
4. if changed during ingestion, fail and do not mark success

Do not process known temp/partial suffixes.

## 26. Dry-run

`--dry-run` must perform:
- selection
- exact file hash
- decoding
- parsing
- normalization
- fingerprints
- counters/diagnostics
- exact-file duplicate detection

But write nothing to:
- `source_imports`
- `whatsapp_messages`
- `whatsapp_message_occurrences`

Dry-run must not archive/delete files.

It must make zero network calls.

## 27. Confirmation guard

A persistent run requires `--confirm`.

Bare command:
- exits distinctly non-zero
- performs no DB mutation
- preferably stops before expensive ingestion

Follow existing Phase 04/06/07 CLI conventions.

## 28. File lifecycle

Project policy allows older exports to be archived/deleted only after successful processing.

For Phase 08, use the conservative default:

```text
process newest export
leave all source files in place
```

Do **not** delete files by default.

Optional archival is acceptable only if explicit and safe, e.g.:

```text
input-export/archive/
```

If implemented:
- archive directory is ignored by selector
- archive only after DB import succeeded
- never archive during dry-run/failure
- move rather than delete by default
- if archive move fails after DB success, keep DB import succeeded and report cleanup failure separately

Hard deletion is not recommended in Phase 08.

## 29. Malformed/import counters

Provide meaningful counters, at least conceptually:

```text
physical_lines
logical_messages
authored_messages
system_events
orphan_lines
malformed_headers
canonical_inserted
canonical_reused
occurrences_inserted
occurrences_existing
same_import_fingerprint_repeats
```

At successful completion reconcile:

```text
logical_messages
=
occurrences_inserted + occurrences_existing
```

for that import/retry model.

Canonical inserted/reused counters are a different dimension and need not sum the same way.

## 30. Privacy-safe logging

Do not log full chat content or sender phone-number lists by default.

Prefer:

```text
source_import_id
file hash prefix
logical message index
line number
reason code
```

Do not persist/log secrets merely because they appeared in a message.

Do not put absolute user-home paths in durable provenance unless truly required.

## 31. No Phase 09 work

Do not create `message_record_links`.

Do not search message bodies to create ServiceNow correlations.

Do not resolve:
- CHG numbers
- INC numbers
- PRB numbers
- RITM numbers
- employees
- teams
- aliases

Preserve source text exactly enough for Phase 09 to do that later.

## 32. No AI / Grafana / ServiceNow

Phase 08 must make:

```text
ServiceNow calls = 0
ServiceNow writes = 0
AI calls = 0
Grafana calls = 0
public internet calls = 0
```

No summarization, embeddings, RAG, or classification.

## 33. No scheduler

Do not add a directory watcher or recurring ingestion scheduler unless `PHASES.md` explicitly already assigns one to Phase 08.

The required deliverable is a reliable manual/local CLI ingestion path.

## 34. Existing schema first

Reuse the Phase 03 schema.

Do not create duplicate WhatsApp tables.

Add the minimum migration only if required for correctness, such as missing:
- message kind
- exact file SHA-256
- source message index/line provenance
- parser/fingerprint version
- required unique/index constraints

Do not rewrite previous migrations.

After any migration:
- upgrade
- test downgrade/upgrade where appropriate
- Alembic autogenerate must be empty

## 35. Recommended typed parser model

Conceptually:

```python
@dataclass(frozen=True)
class ParsedWhatsAppMessage:
    source_message_index: int
    source_line_start: int
    source_line_end: int
    timestamp_raw: str
    timestamp: datetime
    sender_raw: str | None
    kind: WhatsAppMessageKind
    body: str
```

And:

```python
class WhatsAppMessageKind(str, Enum):
    AUTHORED = "authored"
    SYSTEM = "system"
```

Use repository conventions if equivalent.

## 36. Required acceptance tests

At minimum include:

### A. Basic export
3 authored messages → 3 canonical, 3 occurrences, 1 succeeded source import.

### B. Multiline
One message spans multiple physical lines → 1 logical message with newlines preserved.

### C. Hebrew + emoji
Round-trip semantic text without corruption.

### D. Supported header variants
Minute and second precision, bracketed and unbracketed supported forms.

### E. System event
No fake human sender.

### F. Exact same file rerun
No new canonical rows, no new occurrences, no duplicate successful import.

### G. Renamed identical file
Same bytes under different filename still no-op as exact source content.

### H. Overlapping exports
Export A = M1 M2 M3.
Export B = M1 M2 M3 M4 M5.

After both:

```text
5 canonical messages
8 occurrence rows
2 successful source imports
```

### I. Same canonical message across different exports
One canonical row, one occurrence per import.

### J. Same fingerprint twice within one export
One canonical, two occurrences, diagnostic repeat count incremented.

### K. Same timestamp/different body
Distinct canonical rows.

### L. Same body/different timestamp
Distinct canonical rows.

### M. Same body/timestamp/different sender
Distinct canonical rows.

### N. Normalization
Documented CRLF/LF/NFC equivalence produces same intended fingerprint.

### O. Meaningful difference
Punctuation/emoji/change-number difference must not be accidentally collapsed.

### P. Dry-run
Full parse/hash/report; zero DB writes.

### Q. No-confirm
Zero DB writes.

### R. Mid-import failure
Import marked failed; retry completes safely and idempotently.

### S. Decode failure
No success marker.

### T. Orphan/malformed first line
No fabricated continuation.

### U. File mutates during ingestion
Fail, no success marker.

### V. No eligible file
Clear no-op/error, zero DB writes.

### W. Newest selection
Deterministic correct newest file.

### X. Explicit `--file`
Overrides newest selection.

### Y. Archive behavior if implemented
Only after success; never on dry-run/failure.

### Z. Network isolation
Complete Phase 08 import works with network access blocked.

## 37. Large-file behavior

Add a synthetic bounded test sufficient to prove:
- parser streams
- importer batches
- no whole-export message list is accumulated

Do not make the test suite excessively slow.

## 38. Documentation

Create:

```text
docs/operations/WHATSAPP_EXPORT_INGESTION.md
```

Document:
- canonical `input-export/`
- supported `.txt`
- newest-file rule
- `--file`
- `--dry-run`
- `--confirm`
- encoding
- date-order and timezone policy
- supported header patterns
- multiline behavior
- authored/system behavior
- exact-file SHA-256
- canonical message fingerprint
- occurrence semantics
- overlapping exports
- exact-file rerun
- same-fingerprint collision limitation
- malformed/orphan policy
- partial-failure recovery
- archive/delete policy
- privacy/logging policy
- zero external-system calls

Update README with a short operator section.

Update DB/data dictionary only if schema changes.

## 39. Verification

Run:
- WhatsApp parser tests
- normalization/fingerprint tests
- PostgreSQL importer integration tests
- rerun/idempotency tests
- partial-failure recovery tests
- Phase 04–07 regressions
- full backend suite
- frontend regression
- Ruff check + format
- ESLint
- TypeScript
- frontend tests/build
- Alembic upgrade
- Alembic autogenerate drift check
- secret scan

Explicitly verify:

```text
input-export/ canonical
export-input/ absent from active docs/config
exports git-ignored
file duplicate identity = exact SHA-256
canonical duplicate identity = message fingerprint
occurrences preserve every import appearance/order
ServiceNow calls/writes = 0
AI calls = 0
Grafana calls = 0
public internet calls = 0
```

## 40. Required completion report

Return:

```markdown
## Phase 08 completed

### Architecture
- Parser:
- Input selector:
- Fingerprint service:
- Import service:
- CLI:
- Batch/transaction model:

### Input policy
- Canonical directory:
- Supported extensions:
- Newest-file rule:
- Explicit-file override:
- Timestamp date order:
- Timestamp timezone:
- Encoding:

### Parser
- Supported header formats:
- Multiline behavior:
- System event behavior:
- Orphan/malformed policy:
- Hebrew/emoji verification:

### Identity and deduplication
- File identity:
- Message fingerprint:
- Fingerprint version:
- Fingerprint inputs:
- Excluded occurrence inputs:
- Same-import identical-fingerprint behavior:

### Provenance
- source_imports:
- whatsapp_messages:
- whatsapp_message_occurrences:
- source_message_index semantics:
- source line metadata:

### Ingestion verification
- selected file:
- source SHA-256 prefix:
- file size:
- physical lines:
- logical messages:
- authored:
- system events:
- malformed/orphans:
- canonical inserted:
- canonical reused:
- occurrences inserted:
- occurrences existing:
- same-import repeats:

### Idempotency
- exact same file rerun:
- renamed identical file:
- overlapping export test:
- partial failure retry:

### File lifecycle
- default behavior:
- archive option:
- deletion behavior:

### Database
- migrations:
- key constraints:
- indexes:
- Alembic drift:

### Tests
- parser:
- PostgreSQL integration:
- regressions:
- backend total:
- frontend:
- lint/type/build:

### Security/privacy
- exports committed: 0
- full message logging: disabled
- ServiceNow calls: 0
- ServiceNow writes: 0
- AI calls: 0
- Grafana calls: 0
- public internet calls: 0

### Phase 09 readiness
- YES / NO
- blockers:
```

Do not start Phase 09.
