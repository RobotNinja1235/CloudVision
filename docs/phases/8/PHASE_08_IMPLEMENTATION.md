# CloudVision — PHASE_08_IMPLEMENTATION.md
## Technical implementation expectations for WhatsApp Export Ingestion and Duplicate Protection

This file complements `PHASE_08_PROMPT.md`. Follow current repository conventions; suggested names are not mandatory.

## 1. Recommended module split

```text
backend/app/services/whatsapp/
├─ __init__.py
├─ selector.py
├─ parser.py
├─ normalization.py
├─ fingerprint.py
├─ importer.py
├─ repository.py
├─ types.py
└─ exceptions.py

backend/app/jobs/
└─ ingest_whatsapp_export.py

backend/tests/services/whatsapp/
├─ test_selector.py
├─ test_parser.py
├─ test_normalization.py
└─ test_fingerprint.py

backend/tests/integration/
├─ test_whatsapp_ingestion_postgres.py
└─ test_whatsapp_ingestion_recovery.py
```

Keep file selection, parsing, identity, and persistence separate.

## 2. Streaming parser

Maintain only bounded parser state:

```text
current logical message
source line start
physical line number
next logical message index
diagnostic counters
```

A new valid header emits the prior message. EOF emits the final pending message.

Never accumulate all messages before yielding.

## 3. Header patterns

Implement explicit supported patterns and tests for:
- DMY minute precision
- DMY second precision
- bracketed variant
- unbracketed variant

Do not infer date order heuristically.

Configuration should make DMY/timezone assumptions explicit.

## 4. Authored parsing

For a recognized timestamped payload containing a valid sender delimiter:

```text
sender = content before first supported sender delimiter
body = remaining content
kind = authored
```

Be careful because body may itself contain colons.

## 5. System events

Timestamped payload without a valid authored sender structure becomes:

```text
kind = system
sender = None
body = payload
```

Do not invent a sender.

## 6. Multiline continuation

Non-header physical lines append:

```python
body += "\n" + line
```

If no current logical message exists, count/report as orphan.

## 7. Timestamp conversion

Recommended settings:

```text
WHATSAPP_EXPORT_DATE_ORDER=DMY
WHATSAPP_EXPORT_TIMEZONE=<explicitly default to APP_TIMEZONE>
```

Use `ZoneInfo`, not host-local timezone.

Persist aware datetimes to TIMESTAMPTZ.

## 8. Canonical body normalization

Recommended:
- NFC
- CRLF/CR → LF
- minimal documented edge whitespace cleanup
- preserve internal spaces/newlines/punctuation/emoji/URLs/record numbers

No lowercasing or semantic cleanup.

## 9. Sender normalization

Use conservative NFC + edge trim.

Do not phone-normalize or identity-resolve.

## 10. Message fingerprint

Conceptual payload:

```python
payload = {
    "version": "whatsapp-message-v1",
    "timestamp": timestamp.astimezone(timezone.utc).isoformat(),
    "kind": kind.value,
    "sender": normalized_sender,
    "body": normalized_body,
}
```

Serialize deterministically and SHA-256.

No occurrence/file/import fields.

## 11. Exact file hash

Use SHA-256 of exact bytes.

Prefer streaming hash.

A renamed file with identical bytes is the same exact import identity.

## 12. Selector

Candidates:
- regular direct children of `input-export/`
- `.txt`
- not temp/partial
- not archive subtree
- eligible size

Sort by:
```text
mtime_ns DESC
then documented deterministic filename order
```

`--file` explicitly overrides newest selection.

## 13. Safe explicit paths

If `--file` is intended to remain under the canonical directory, enforce that with resolved-path containment and block traversal.

If repository policy intentionally supports arbitrary absolute paths, document and test that instead.

Do not accidentally allow `../../` traversal through a relative CLI argument.

## 14. Import orchestration

Recommended flow:

```text
resolve file
→ confirm guard
→ preflight stat
→ exact SHA-256
→ exact successful-import lookup
→ no-op if already successful
→ create/reuse running/failed source_import
→ stream parse
→ bounded batches
→ canonical upsert
→ occurrence insert
→ commit
→ reconcile
→ mark import succeeded
→ optional archive
```

## 15. Canonical upsert

Use DB uniqueness on fingerprint.

Conceptually:

```sql
INSERT ...
ON CONFLICT (fingerprint) DO NOTHING
```

Then obtain/reuse canonical ID safely.

Do not overwrite existing canonical text merely because another export repeated it.

## 16. Occurrence insert

For each logical message:

```text
source_import_id
whatsapp_message_id
source_message_index
source_line_start
source_line_end
```

Use unique `(source_import_id, source_message_index)` or current equivalent.

Do not dedupe occurrences by fingerprint.

## 17. Same-import repeat

If fingerprint repeats at two logical positions:
- same canonical ID
- two occurrence rows
- diagnostic repeat counter +1

This is expected source ambiguity, not necessarily DB corruption.

## 18. Partial-failure recovery

Design retries deliberately.

Preferred if schema permits:
- failed exact-file import is resumed/reused
- replay existing occurrence indexes with `ON CONFLICT DO NOTHING`
- fill missing later indexes
- mark succeeded only after reconciliation

If using a new retry import row instead, document why and prove provenance remains unambiguous.

Never make a failed exact-file hash permanently un-importable.

## 19. Source import uniqueness

Use a DB-backed currentness/uniqueness model for successful exact-file hashes.

A failed import must not block retry.

Do not rely solely on an in-memory "seen hashes" set.

## 20. Dry-run

Dry-run performs parsing/hash/fingerprints/counters but has zero persistent writes.

It does not create a source-import audit row.

It does not archive/delete.

## 21. File mutation

Record pre-read stat.

After read/hash/parse, verify stability.

If source changes while processing:
- fail import
- do not mark success
- no archive

## 22. Archive

If implemented:
- archive directory excluded from selector
- move only after DB success
- atomic move when possible
- archive failure does not invalidate already-correct DB import
- report cleanup failure separately
- deletion disabled by default

## 23. Parser statistics

Recommended typed stats:

```text
physical_lines
logical_messages
authored_messages
system_events
orphan_lines
malformed_headers
```

Importer stats add:

```text
canonical_inserted
canonical_reused
occurrences_inserted
occurrences_existing
same_import_fingerprint_repeats
```

## 24. Malformed-line behavior

Do not append a timestamp-looking malformed line to prior body.

Return/raise a typed diagnostic with:
- line number
- reason code
- sanitized header summary

Do not log full message content.

## 25. Unicode tests

Test:
- Hebrew sender/body
- mixed Hebrew/English
- emoji
- RTL punctuation
- composed/decomposed NFC equivalents

Fingerprint equivalence should follow only the documented normalization.

## 26. Minute-only timestamp limitation

If timestamps only have minute precision, two same-sender identical-body messages in the same minute may be semantically indistinguishable.

Do not fix this by adding occurrence index to canonical fingerprint.

Occurrences preserve multiplicity.

Document this limitation.

## 27. Edited/deleted markers

Preserve explicit exported deleted/omitted-media markers as source text/events according to parser behavior.

Do not attempt to reconstruct removed content or infer stable identity links between old and deleted forms.

## 28. No identity resolution

Do not modify people/team relationships from WhatsApp senders.

Phase 08 only stores source sender text.

## 29. No correlation

Do not create message-record links or detect ServiceNow numbers into correlations yet.

Preserve strings exactly for Phase 09.

## 30. Network isolation

The entire ingestion path should work with sockets/network disabled.

Do not inject ServiceNow, Grafana, or local-model clients.

## 31. Regression expectations

Must remain true:
- ServiceNow GET-only behavior unchanged
- ServiceNow initial/import sync idempotency unchanged
- timing metrics unchanged
- change classification unchanged
- `calendar_duration` remains INTERVAL
- no new public API write trigger
- Phase 09 not started

## 32. Database migration policy

Inspect existing Phase 03 tables first.

Only add migration fields/constraints that are required for correct:
- exact file identity
- canonical message identity
- occurrence provenance/order
- kind
- parser/fingerprint versions

No speculative schema expansion.

Autogenerate must be empty afterward.

## 33. Completion invariants

At completion:

```text
canonical input = input-export/
default = newest eligible .txt
exact-file duplicate = SHA-256 no-op
canonical duplicate = message fingerprint
overlapping exports reuse canonical rows
every appearance becomes an occurrence
same-import identical message can have multiple occurrences
multiline remains one message
Hebrew/emoji preserved
system events have no fake sender
timestamps are aware
dry-run writes nothing
failed import retry is safe
no source files deleted by default
no ServiceNow/Grafana/AI/network calls
Phase 09 not started
```
