# CloudVision — PHASE_09_IMPLEMENTATION.md
## Technical implementation expectations for WhatsApp Conversation Grouping and ServiceNow Correlation

This file complements `PHASE_09_PROMPT.md`.

Follow current repository conventions. Suggested names are guidance, not mandatory.

## 1. Recommended modules

```text
backend/app/services/whatsapp_correlation/
├─ __init__.py
├─ snapshot.py
├─ grouping.py
├─ candidates.py
├─ servicenow_resolver.py
├─ evidence.py
├─ repository.py
├─ service.py
├─ types.py
└─ exceptions.py

backend/app/jobs/
└─ build_whatsapp_correlations.py

backend/tests/services/whatsapp_correlation/
├─ test_grouping.py
├─ test_candidates.py
├─ test_evidence.py
└─ test_service.py

backend/tests/integration/
├─ test_whatsapp_correlation_postgres.py
└─ test_whatsapp_correlation_rebuild.py

docs/operations/
└─ WHATSAPP_CORRELATION.md
```

## 2. Snapshot selection

Default:

```text
latest successful WhatsApp source_import
with active parser_version
with active fingerprint_version
```

Do not choose by filename.

An explicit source-import override must pass source/status/version checks.

## 3. Occurrence timeline

Query:

```text
whatsapp_message_occurrences
JOIN whatsapp_messages
WHERE source_import_id = selected
ORDER BY source_message_index ASC
```

Occurrence order is authoritative.

Do not scan all canonical messages globally.

## 4. Typed timeline record

Conceptually:

```python
@dataclass(frozen=True)
class CorrelationMessage:
    occurrence_id: int
    source_import_id: int
    source_message_index: int
    whatsapp_message_id: int
    timestamp: datetime
    kind: str
    sender_raw: str | None
    body: str
    fingerprint_version: str
```

## 5. Grouping

Conceptually:

```python
for message in occurrence_order:
    if first:
        start_group(message)
        continue

    if message.timestamp < previous.timestamp:
        close_group()
        start_group(message)
        stats.timestamp_regressions += 1
        continue

    gap = message.timestamp - previous.timestamp

    if gap > threshold:
        close_group()
        start_group(message)
    else:
        append(message)
```

Pin:

```text
gap == threshold -> same group
```

## 6. Group identity

Use a deterministic logical key including:

```text
source_import_id
grouping_version
effective_gap_seconds
start_source_message_index
```

or repository-equivalent.

If using serial DB IDs, keep a deterministic unique key for reruns.

## 7. Membership

Prefer:

```text
conversation_group_id
whatsapp_message_occurrence_id
position_in_group
```

Membership is occurrence-based.

One occurrence belongs to one group within one grouping scope/version.

## 8. Candidate extraction

A generic number candidate should:
- be bounded by non-alphanumeric characters
- contain at least one letter
- contain at least one digit
- satisfy a reasonable length
- preserve configured valid separators if necessary

Candidate extraction is not correlation.

Exact DB resolution is required.

## 9. Number normalization

Use documented exact normalization, typically uppercase for lookup.

Compare exact normalized values.

Never substring-match.

Preserve mirrored original number for evidence/display.

## 10. sys_id extraction

Recognize exact 32-hex candidates and local URL representations such as `sys_id=<hex>`.

Do not fetch URLs.

Resolve locally.

## 11. Batched resolver

Per bounded batch:

1. deduplicate number candidates
2. deduplicate sys_id candidates
3. query all four local mirror tables in batched `IN` queries
4. map candidate to zero/one/multiple table-scoped records
5. resolve to `source_records`

Avoid one query per token.

## 12. Resolved record type

Conceptually:

```python
@dataclass(frozen=True)
class ResolvedSourceRecord:
    source_record_id: int
    source_table: str
    source_sys_id: str
    number: str | None
```

Never use number alone as internal identity.

## 13. Explicit evidence

Recommended owned signal kinds:

```text
explicit_number
explicit_sys_id
conversation_context
```

Each signal has deterministic semantic identity.

No wall-clock timestamp in the identity.

## 14. Link accumulation

If number and sys_id both resolve to R1:

```text
1 message_record_links row
2 evidence signals
```

If they resolve to different records:

```text
2 links
```

## 15. Conversation anchor set

For authored members:

```python
explicit_records = set(resolved_record_ids)
```

Rules:

```text
0 -> no context
1 -> unique context anchor
>1 -> no context propagation
```

## 16. Context propagation

For unique anchor R1:
- authored non-conflicting messages may receive context evidence to R1
- system events do not
- explicit contradictory record evidence blocks conflicting context
- explicit same-record messages do not need redundant context unless documented

## 17. Repeated canonical guard

Build:

```text
whatsapp_message_id -> selected-import occurrences/groups
```

For a repeated canonical message:
- explicit own-text evidence remains valid
- context link only if all context-eligible occurrences imply the same record
- conflicting implied anchors -> no context-only canonical link

## 18. Evidence JSON

Conceptual:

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

Sort signals deterministically.

Do not copy message bodies.

## 19. Evidence merge

Provide a function like:

```python
replace_owned_signals(existing, owner="phase09", new_signals=...)
```

It must:
- preserve non-Phase09 signals
- replace/remove stale Phase09 signals
- dedupe
- sort deterministically
- allow deletion of a link if no evidence remains

Do not blindly replace entire JSONB.

## 20. Rebuild strategy

Preferred for moderate local data:

1. acquire advisory lock
2. validate snapshot/version
3. compute desired grouping and Phase09 evidence
4. in one DB transaction:
   - upsert/replace grouping scope
   - synchronize Phase09-owned evidence
   - remove stale owned signals
   - delete empty links
   - update currentness if schema supports it
5. commit

If scale requires batching, use staging/currentness so partial results are never published as fully current.

## 21. Dry-run

Dry-run computes everything but persists nothing.

No group/member/link mutations.

No network.

## 22. Late mirror resolution

An unresolved reference can become resolvable after later ServiceNow sync.

A Phase09 rerun alone must add the link.

No WhatsApp reimport required.

## 23. Current fingerprint history

Old-version canonical rows may remain in DB.

Only selected current-version import occurrences drive correlation.

Add a regression fixture proving old-version orphan/currently-unselected canonical rows are ignored.

## 24. No source mutation

Do not modify:
- `whatsapp_messages`
- `whatsapp_message_occurrences`
- Phase08 source-import provenance
- ServiceNow mirror rows

Phase09 owns only derived grouping/correlation state.

## 25. Logging

Use:
- source_import_id
- conversation key/id
- source_message_index
- compact candidate token if needed
- table-scoped source identity
- reason code

Do not log full message bodies or full ServiceNow descriptions.

## 26. Counters

Recommended:

```text
occurrences_scanned
canonical_messages_seen
conversations
timestamp_regressions
number_candidates
sys_id_candidates
explicit_unique_links
unresolved_candidates
ambiguous_candidates
multi_record_conversations
context_unique_links
context_skipped_ambiguous
canonical_repeat_context_conflicts
links_inserted
links_updated
links_deleted
evidence_signals_added
evidence_signals_removed
```

## 27. Confirmation and locking

Persistent run requires `--confirm`.

Use PostgreSQL advisory lock with deterministic key.

Do not use Python `hash()`.

## 28. No scheduler

Do not add a recurring correlation scheduler in Phase09 unless the project phase plan explicitly requires one.

Manual rebuild is sufficient.

## 29. Database migration

Inspect Phase03 first.

Only add migration if required for correct:
- occurrence-based membership
- grouping scope/version/gap
- deterministic group identity/currentness
- justified indexes/constraints

No duplicate tables.

Autogenerate must be empty at completion.

## 30. Final invariants

At completion:

```text
one current WhatsApp import drives grouping/correlation
occurrence order drives groups
active parser/fingerprint version enforced
grouping deterministic and versioned
exact local number/sys_id evidence only
no fuzzy/AI correlation
single-record conversation may propagate context
multi-record conversation does not
system events get no context-only links
repeated canonical occurrence cannot leak conflicting context
one message/source-record pair = one link
multiple signals enrich one link
rerun evidence is deterministic
stale Phase09 evidence is removable
future/manual evidence is preserved
no WhatsApp or ServiceNow source rows are mutated
zero external calls
Phase10 not started
```
