# CloudVision — PHASE_09_PROMPT.md
## WhatsApp Conversation Grouping and ServiceNow Correlation

Implement **Phase 09 only**. Do not start Phase 10.

Before changing code, inspect the current repository and all accepted Phase 01–08 artifacts, especially:

- `PROJECT_SPEC.md`
- `PHASES.md`
- `docs/DATABASE_MODEL.md`
- `docs/DATA_DICTIONARY.md`
- `docs/operations/WHATSAPP_EXPORT_INGESTION.md`
- `docs/servicenow/discovery.json`
- `whatsapp_messages`
- `whatsapp_message_occurrences`
- the Phase 03 conversation-grouping foundation
- `source_imports`
- `source_records`
- `message_record_links`
- `change_request`
- `incident`
- `problem`
- `sc_req_item`
- the exact Phase 08 parser/fingerprint version constants and import-identity rules
- current CLI/job, logging, migration, and PostgreSQL patterns

The current repository is the source of truth for actual names and revision IDs.

---

# 1. Objective

Implement deterministic local grouping of WhatsApp messages into conversation windows and deterministic correlation of those messages to locally mirrored ServiceNow records.

Phase 09 must:

1. select one authoritative successful WhatsApp import snapshot
2. group its ordered occurrences into deterministic conversation groups
3. extract explicit ServiceNow record references from WhatsApp message text
4. resolve those references **only against local PostgreSQL mirrors**
5. create/update `message_record_links` with auditable evidence
6. optionally propagate a record correlation through a conversation only when the conversation is unambiguous
7. remain fully idempotent and rebuildable
8. never double-count messages from overlapping WhatsApp exports
9. never mix incompatible WhatsApp fingerprint semantics
10. make zero ServiceNow, Grafana, AI, or public-internet calls

Do not implement RAG, embeddings, fuzzy/semantic AI correlation, dashboards, or Phase 10 search indexing.

---

# 2. Local-only authority

Phase 09 is a local PostgreSQL job.

It uses:

```text
Phase 08 WhatsApp data
+
Phases 04/05 ServiceNow mirror data
```

It must not call ServiceNow, Grafana, AI, web APIs, or remote identity services.

If a referenced record is not present in the local mirrors, it remains unresolved locally.

---

# 3. Authoritative WhatsApp import snapshot

Do **not** correlate all occurrence rows from all overlapping exports.

Default scope is exactly one successful WhatsApp `source_imports` snapshot:

```text
latest successful WhatsApp import
whose parser_version == current parser version
and fingerprint_version == current fingerprint version
```

Use that import's occurrence order.

Allow an explicit operator override by source import ID if useful, but validate:

- source = WhatsApp
- status = succeeded
- parser version = active current version
- fingerprint version = active current version

Recommended CLI:

```bash
python -m app.jobs.build_whatsapp_correlations --dry-run
python -m app.jobs.build_whatsapp_correlations --confirm
python -m app.jobs.build_whatsapp_correlations --confirm --source-import-id <id>
```

Equivalent repository-consistent naming is acceptable.

---

# 4. Fingerprint-version safety

Phase 08 separated:

```text
file SHA-256
parser_version
fingerprint_version
```

Phase 09 must never blindly consume canonical messages from mixed fingerprint schemes.

Rules:

- correlation scope begins from occurrences of the selected successful import
- selected import must use the active parser and fingerprint versions
- old canonical rows that belong only to older fingerprint versions must not enter the current projection just because they still exist
- if current semantics cannot be determined safely, fail loudly

Do not do:

```sql
SELECT * FROM whatsapp_messages
```

and treat every row as a current operational message.

---

# 5. Occurrences are the ordering authority

Conversation grouping operates on:

```text
whatsapp_message_occurrences
```

for the selected source import, joined to canonical message semantic fields.

Order by:

```text
source_message_index ASC
```

This is authoritative because timestamps may tie and the same canonical fingerprint may occur more than once.

Do not use canonical DB insertion order.

---

# 6. Conversation grouping algorithm

Use a deterministic configurable temporal gap.

Recommended setting:

```text
WHATSAPP_CONVERSATION_GAP_MINUTES=30
```

If `PROJECT_SPEC.md` already defines another value, use it.

Start a new conversation when:

```text
current.timestamp - previous.timestamp > configured_gap
```

Pin equality:

```text
gap <= threshold -> same conversation
gap > threshold  -> new conversation
```

Do not split on sender changes.

Do not split merely because record references change.

No AI topic segmentation.

---

# 7. Timestamp regression

Occurrence order remains authoritative.

If a later occurrence has a timestamp earlier than the previous occurrence:

- do not silently reorder
- keep source order
- increment a diagnostic such as `timestamp_regressions`
- start a new group unless a safer repository-consistent rule is explicitly documented

---

# 8. System events

System events may remain in temporal groups to preserve timeline order.

Conservative rule:

```text
system event participates in grouping
system event receives no context-only ServiceNow link
```

It may receive an explicit link only if its own text contains a valid exact local ServiceNow reference and the implementation deliberately supports that.

Do not treat `kind=authored` as verified human identity.

---

# 9. Conversation persistence

Inspect the Phase 03 conversation foundation first and reuse it.

Do not create duplicate conversation tables.

The persisted grouping must answer:

- selected source import
- grouping algorithm/version
- effective gap
- start/end source-message indexes
- start/end timestamps
- which occurrence rows belong to the group

Membership should be **occurrence-based**.

If the Phase 03 schema cannot safely represent occurrence membership, add the minimum reviewed migration.

---

# 10. Grouping version/currentness

Define an explicit semantic grouping version, for example:

```text
whatsapp-conversation-v1
```

A material grouping-rule change must bump the semantic version.

A deterministic group identity may include:

```text
source_import_id
grouping_version
effective_gap_seconds
start_source_message_index
```

Changing the gap must not silently reuse indistinguishable grouping identity.

Rerunning unchanged input/config must not duplicate groups.

---

# 11. Correlation scope

Correlate only to:

```text
change_request
incident
problem
sc_req_item
```

Use `source_records` where `message_record_links` expects generic source identity.

Do not assume `number` or `sys_id` is globally unique across tables.

Identity remains table-scoped.

---

# 12. Explicit evidence types

At minimum support:

```text
exact ServiceNow record number
exact ServiceNow sys_id
```

Record numbers may commonly look like:

```text
CHG...
INC...
PRB...
RITM...
```

but prefixes are not the authority.

The local DB exact match is the authority.

---

# 13. Record-number candidate extraction

Do not permanently hard-code only four prefixes if production can differ.

Use a conservative generic record-like token extractor, then exact local lookup.

A candidate should generally:

- contain letters and digits
- have safe token boundaries
- have a reasonable min/max length
- preserve separators only if current number formats require them

The rule is:

```text
candidate extraction
+
exact local DB resolution
=
explicit number evidence
```

A regex match alone is never enough.

---

# 14. Exact number lookup

Resolve candidate tokens in batches against local mirror `number` columns.

If exactly one table-scoped local record matches:

```text
explicit_number -> link
```

If none:

```text
unresolved
```

If multiple:

```text
ambiguous -> no automatic link
```

Do not guess from prefix when the local DB is ambiguous.

Use a documented case-normalization policy, e.g. case-insensitive exact matching.

Never use substring matching.

---

# 15. Exact sys_id evidence

Recognize exact 32-hex ServiceNow sys_id candidates in message text and copied ServiceNow URLs.

Resolve locally across the four mirrors / `source_records`.

If exactly one table-scoped record resolves:

```text
explicit_sys_id -> link
```

If zero or multiple resolve, do not auto-link.

Do not fetch URLs.

---

# 16. Multiple explicit records

A message may reference multiple ServiceNow records.

If multiple references resolve unambiguously, create multiple links.

Do not force a primary record in this phase.

Explicit evidence always remains valid even if the wider conversation is multi-record.

---

# 17. Conversation-context propagation

After explicit links are resolved for a conversation, collect distinct explicitly referenced ServiceNow records from authored messages.

If exactly one distinct record exists:

```text
{R1} -> context propagation allowed
```

If none:

```text
{} -> no propagation
```

If multiple:

```text
{R1, R2, ...} -> ambiguous, no context-only propagation
```

Do not implement nearest-anchor guessing in multi-record conversations.

No AI.

---

# 18. Context targets

Context propagation applies only to authored messages that:

- belong to the same selected-import conversation
- do not have explicit contradictory record references
- are under current fingerprint semantics

System events receive no context-only links.

Explicit evidence wins over context.

---

# 19. Canonical repeated-occurrence guard

Phase 08 permits the same canonical message to appear at multiple occurrence positions.

Because `message_record_links` links the canonical message, not an occurrence:

- explicit evidence from the message's own text is safe
- context-only evidence is safe only if every occurrence of that canonical message in the selected import implies the same unique contextual record

If identical canonical occurrences fall into conversations implying different records:

```text
no context-only canonical link
```

Track a conflict diagnostic.

---

# 20. Evidence model

Use the existing unique pair:

```text
message_record_links
```

Do not create one row per evidence signal.

Multiple signals enrich one link.

Use a versioned deterministic JSON structure, conceptually:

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

Do not store full WhatsApp bodies in evidence.

---

# 21. Evidence deduplication

Every semantic signal needs deterministic identity.

Reruns must not append duplicate signals.

Canonicalize/sort signal lists deterministically.

Do not include volatile timestamps in semantic signal identity.

Preserve future/manual evidence kinds not owned by Phase 09.

---

# 22. Phase 09 evidence ownership and stale removal

Phase 09 must be rebuildable, not append-only forever.

Define owned evidence kinds/version namespace, such as:

```text
explicit_number
explicit_sys_id
conversation_context
```

plus algorithm version/owner.

On rebuild:

- recompute current Phase 09-owned signals for the selected scope
- replace/remove stale Phase 09-owned signals
- preserve non-Phase09 evidence
- if no evidence remains in a link after owned-signal removal, delete that empty link

This is required for corrected grouping or later-resolved local data.

---

# 23. Source-record integrity

For every resolved mirror row, use the corresponding `source_records` identity.

If a mirror row exists but required source provenance is unexpectedly missing:

- treat it as a data-integrity issue
- do not guess a link identity
- report clearly

Use existing accepted provenance repair helpers only if they reconstruct exact identity safely.

---

# 24. Rebuild after ServiceNow sync

A WhatsApp token may be unresolved on one run and become resolvable after a later ServiceNow sync.

The Phase 09 job must be rerunnable without re-ingesting WhatsApp.

Expected:

```text
run 1 -> unresolved
local ServiceNow mirror later contains record
run 2 -> explicit link appears
```

---

# 25. Canceled/inactive records

Do not remove a valid explicit link merely because the local ServiceNow record is canceled/inactive.

Correlation identifies the referenced record; UI filtering is separate.

---

# 26. Rebuild CLI and dry-run

Persistent run requires `--confirm`.

Dry-run must:

- select/validate the source import
- compute grouping
- extract candidates
- resolve local mirror matches
- compute explicit/context evidence
- report counters/ambiguities

Dry-run writes nothing to:

- conversation groups
- memberships
- `message_record_links`
- currentness state

No public POST trigger.

---

# 27. Performance

Avoid one DB query per token.

For bounded message batches:

1. extract unique number/sys_id candidates
2. batch-query local mirror tables
3. build local resolution maps
4. correlate messages

Avoid unbounded N+1 patterns for conversation membership and source-record lookup.

---

# 28. No fuzzy/semantic matching

Do not auto-correlate based on:

- similar descriptions
- service names
- dates alone
- lexical similarity
- embeddings
- local LLM
- public AI

Phase 09 automatic correlation is exact local identity evidence plus the strictly unambiguous conversation-context rule only.

---

# 29. No person identity inference

Do not resolve `sender_raw` to an employee in this phase unless an independently verified local mapping already exists from an accepted phase.

Do not infer identity from authored grammar.

---

# 30. Transaction/currentness model

A Phase 09 rebuild publishes derived local state.

Prefer a model where a failure cannot leave half the selected import on new grouping/evidence semantics and half on old semantics.

Acceptable:

- one atomic transaction if dataset size is reasonable
- staging/run-currentness model if batching is required

Do not silently expose a partial rebuild as current.

---

# 31. Concurrency

Prevent two persistent rebuilds from racing using PostgreSQL-backed coordination, preferably advisory lock.

Do not rely only on process-local locks.

Dry-run need not take a write lock unless required for snapshot consistency.

---

# 32. Required counters

Report at least:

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

Document overlapping dimensions.

---

# 33. Link counting

One link is the unique pair:

```text
whatsapp_message_id + source_record_id
```

If one message contains both number and sys_id for the same record:

```text
1 link
2 evidence signals
```

Signal count and unique-link count are separate dimensions.

---

# 34. Required acceptance tests

At minimum include PostgreSQL-backed tests for:

A. Latest successful current-version WhatsApp import selected; older overlapping import not double-processed.

B. Valid explicit source-import override; failed/wrong-source/wrong-version rejected.

C. Gap grouping inside/outside threshold.

D. Exactly-at-threshold stays same conversation.

E. Equal timestamps preserve occurrence order.

F. Timestamp regression preserves source order and pins diagnostic/new-group behavior.

G. System event can be grouped but gets no context-only link.

H. Exact Change number resolves.

I. Exact Incident number resolves.

J. Exact Problem number resolves.

K. Exact Request Item number resolves.

L. Unknown number -> no link.

M. Ambiguous number -> no automatic link.

N. Case-normalized exact matching works.

O. Token boundaries prevent substring false positives.

P. Hebrew sentence containing record number resolves.

Q. Exact 32-hex sys_id resolves.

R. ServiceNow URL sys_id resolves locally with zero network.

S. sys_id ambiguity -> no link.

T. Multiple explicit records in one message -> multiple links.

U. Number + sys_id for same record -> one link, two signals.

V. Single-record conversation -> safe context links.

W. Multi-record conversation -> no context-only propagation.

X. No-record conversation -> no links.

Y. Explicit contradictory message does not receive conflicting context.

Z. Repeated canonical occurrence with same contextual record -> context allowed.

AA. Repeated canonical occurrence with conflicting contexts -> no context-only canonical link.

AB. Idempotent rerun -> no duplicate groups, memberships, links, or JSON signals.

AC. Stale Phase 09 evidence is removed on rebuild while unrelated evidence survives.

AD. Empty link is deleted when no evidence remains.

AE. Previously unresolved local record becomes resolvable after mirror update -> rerun adds link.

AF. Canceled record still correlates.

AG. Old fingerprint-version canonical rows outside selected current import are ignored.

AH. Dry-run writes nothing.

AI. No-confirm writes nothing.

AJ. Concurrent persistent rebuild cannot race.

AK. Injected failure does not publish half-current projection.

AL. Network blocked; full job still works.

AM. Phase 08 canonical/occurrence rows remain unchanged.

AN. ServiceNow mirror rows remain unchanged.

---

# 35. Evidence canonicalization test

Two runs discovering the same signals in different internal processing orders must persist identical JSONB evidence.

No calculation timestamps may force a new value each run.

---

# 36. Performance test

Use a synthetic local dataset large enough to prove candidate lookups are batched and no one-query-per-token loop exists.

Keep the suite practical.

---

# 37. Documentation

Create:

```text
docs/operations/WHATSAPP_CORRELATION.md
```

Document:

- authoritative source-import selection
- active parser/fingerprint requirement
- occurrence-order authority
- conversation gap/equality rule
- grouping version/currentness
- timestamp regression behavior
- system-event behavior
- exact record-number evidence
- exact sys_id evidence
- local DB authority
- ambiguity rules
- single-record context propagation
- multi-record no-propagation
- repeated-canonical guard
- evidence schema/version
- evidence ownership and stale removal
- dry-run/confirm CLI
- no-network rule
- no fuzzy/AI correlation
- known limitations

Update README with a short operator section.

Update DB/data dictionary docs only if schema changes.

---

# 38. Migration policy

Inspect Phase 03 first.

Add a migration only if correctness requires missing:

- occurrence-based conversation membership
- selected source-import/grouping version/gap provenance
- deterministic grouping identity/currentness
- necessary uniqueness/indexes

Do not rewrite old migrations.

After migration:

- upgrade
- downgrade/upgrade where appropriate
- Alembic autogenerate must be empty

---

# 39. Security/privacy

Do not log full WhatsApp bodies.

Do not log sender phone lists.

Do not log full ServiceNow descriptions.

Use stable IDs, message indexes, compact candidate tokens, table-scoped source identity, and reason codes where needed.

No credentials or secrets in logs.

---

# 40. Verification

Run:

- grouping unit tests
- candidate extraction tests
- evidence canonicalization tests
- PostgreSQL correlation integration tests
- rebuild/idempotency/stale-evidence tests
- Phase 08 regression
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
one selected successful current-version WhatsApp import drives projection
overlapping exports are not double-processed
conversation order = source_message_index
one message/source-record pair = one link
multiple signals enrich one link
stale Phase 09 evidence can be removed
old fingerprint versions are not mixed into current projection
ServiceNow calls = 0
ServiceNow writes = 0
AI calls = 0
Grafana calls = 0
public internet calls = 0
```

---

# 41. Required completion report

Return:

```markdown
## Phase 09 completed

### Architecture
- Conversation grouping service:
- Candidate extraction:
- Local ServiceNow resolver:
- Evidence/link service:
- Rebuild CLI:
- Transaction/currentness model:

### Source snapshot
- Selected source import:
- Selection rule:
- Parser version:
- Fingerprint version:
- Old-version handling:
- Occurrence count:

### Conversation grouping
- Grouping version:
- Gap threshold:
- Equality behavior:
- Timestamp regression behavior:
- Groups created/reused:
- Membership authority:
- System-event policy:

### Explicit correlation
- Number candidate policy:
- Number lookup policy:
- sys_id policy:
- URL handling:
- Explicit number links:
- Explicit sys_id links:
- Unresolved:
- Ambiguous:

### Context correlation
- Single-record rule:
- Multi-record rule:
- System-event rule:
- Canonical-repeat guard:
- Context links:
- Context skipped ambiguous:

### Evidence
- Schema/version:
- Owned Phase 09 signal kinds:
- Unique-link semantics:
- Duplicate-signal prevention:
- Stale-evidence removal:
- Empty-link cleanup:
- Preservation of external evidence:

### Idempotency/rebuild
- First run:
- Second run:
- Mirror-later-resolution test:
- Grouping-change test:
- Failure/currentness test:

### Database
- Migrations:
- Conversation constraints:
- Link constraints:
- Indexes:
- Alembic drift:

### Tests
- grouping:
- correlation:
- PostgreSQL integration:
- regressions:
- backend total:
- frontend:
- lint/type/build:

### Security/privacy
- WhatsApp full-body logging: disabled
- ServiceNow calls: 0
- ServiceNow writes: 0
- AI calls: 0
- Grafana calls: 0
- public internet calls: 0
- secrets committed: 0

### Phase 10 readiness
- YES / NO
- blockers:
```

Do not start Phase 10.
