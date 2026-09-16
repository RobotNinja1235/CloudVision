# `whatsapp_messages`: the eight requested column removals

> ## Superseded by Phase 17.1 (migration `0027_whatsapp_source_key`)
>
> **All five `BLOCKED_FOR_CORRECTNESS` columns below have since been removed**,
> together with `message_timestamp` and `edited`. The analysis under them was
> not wrong, and it has not been rewritten: it is kept as the record of what was
> decided, on what evidence, and which premise later stopped holding.
>
> **The premise.** Every block below reduces to one sentence: *the fingerprint
> is the canonical identity, and these columns are its inputs, so removing one
> changes what identity means.* That was true of the schema as it then stood.
>
> **What changed.** Phase 17.1 replaced the identity itself. `source_key` is
> `(epoch_seconds << 20) | ordinal_within_second` - one ordered `BIGINT` derived
> from what the export says and where the message sits in it, not from a hash of
> its content. With identity no longer computed *from* anything, "this column is
> a fingerprint input" ceased to be a reason to keep a column, and each of the
> five turned out to be either derivable or empty:
>
> | Column | Why it could then go |
> |---|---|
> | `fingerprint` | The `ON CONFLICT` target moved to `source_key`, which is what now makes two exports agree that a message is the same message. 64 hex characters per row became 8 bytes. |
> | `fingerprint_version` | It existed to stop two identity schemes coexisting. A structural key cannot be computed two ways, so the mixture it guarded against is unconstructible - see the removed `_guard_fingerprint_scheme`. |
> | `kind` | A pure function of `sender_raw`: the parser *defines* it as `SYSTEM if sender_raw is None else AUTHORED` and nothing else ever set it. Reconstructed wherever it is needed, including in 0027's downgrade. |
> | `sender_normalized` | A lower-cased copy of `sender_raw` in every row. Normalising for comparison is a query-time concern once identity no longer depends on the stored value. |
> | `normalized_text` | The same, for `message_text`. `normalize_body` is cheap and is applied at read time; `message_text` was always stored unchanged beside it. |
> | `message_timestamp` | The key's high bits. The parser builds `datetime(y, m, d, h, m, s)` and never constructs a microsecond, so `source_key.occurred_at` decodes the instant exactly - verified against the live corpus, where zero rows carried a fractional second. |
> | `edited` | `false` in every row, and read by nothing. |
>
> **What the reversal cost.** One behaviour changed, deliberately: two identical
> lines in a single export are now two canonical rows rather than one row with
> two occurrences, because the ordinal is positional. Deciding that two lines are
> "the same message" requires comparing their bodies, and the incremental skip
> path has to reach its verdict from the key alone - before normalisation and
> before any database contact - which is what lets a successor export skip a
> million messages without reading them. Cross-export deduplication is unaffected:
> the key is derived deterministically, so re-processing an export reuses rows.
>
> The guard in `tests/schema/test_migrations.py` has been inverted to match
> (`test_the_seven_columns_0027_removed_are_gone`), rather than this document
> being left to contradict the schema.

---

The product owner asked for eight columns to be removed. This is the
dependency analysis behind each answer, and the answers themselves.

Three are **REMOVED**. Five are **BLOCKED_FOR_CORRECTNESS** with the specific
guarantee each one carries. A blocked column is not a column that was awkward to
remove - it is one whose removal would change what CloudVision knows, and each
entry below names exactly what would be lost and what evidence says so.

**Size is not the argument.** The whole table with its indexes is about 112 KiB.
Nothing here is a memory or disk opportunity, and nothing below was kept or
removed on those grounds. This is schema and product cleanup.

## Method

For each column: every production reference (`app/`), every index and
constraint, whether it participates in canonical identity, what reads it, and
what the live data actually contains. Reference counts are from the shipped
tree; row counts are from a read-only probe of the live DEVELOPMENT database
(25 canonical messages).

## Summary

Dispositions are as decided at the time. The five blocks were **reversed by
Phase 17.1** once `source_key` replaced the identity they all depended on; the
banner above says why, and the "then" column records what actually happened.

| Column | Refs | Disposition (then) | One-line reason | Now |
|---|---:|---|---|---|
| `fingerprint` | 125 | `BLOCKED_FOR_CORRECTNESS` | the `ON CONFLICT` canonical identity | **REMOVED** in 0027 |
| `fingerprint_version` | 60 | `BLOCKED_FOR_CORRECTNESS` | prevents two identity schemes coexisting | **REMOVED** in 0027 |
| `kind` | 63 | `BLOCKED_FOR_CORRECTNESS` | a fingerprint input and the noise policy's authority | **REMOVED** in 0027 |
| `sender_normalized` | 12 | `BLOCKED_FOR_CORRECTNESS` | a fingerprint input, and the value identity was computed from | **REMOVED** in 0027 |
| `normalized_text` | 6 | `BLOCKED_FOR_CORRECTNESS` | a fingerprint input, and the indexed searchable text | **REMOVED** in 0027 |
| `metadata` | 2 | **`REMOVED`** | replaced by two typed boolean columns; no fact lost | removed in 0026 |
| `updated_at` | 0 | **`REMOVED`** | structurally incapable of differing from `created_at` | removed in 0026 |
| `reply_to_message_id` | 1 | **`REMOVED`** | nothing writes it, nothing reads it, no row uses it | removed in 0026 |

Two columns 0027 removed were not part of the original eight and so have no row
above: `message_timestamp` (the key's high bits) and `edited` (`false` in every
row, read by nothing). Both are covered in the banner.

---

## `fingerprint` — BLOCKED_FOR_CORRECTNESS

**What it is.** The canonical identity of a logical message:
`uq_whatsapp_messages_fingerprint`, and the `index_elements` of the
`ON CONFLICT DO NOTHING` in `repository.upsert_messages`.

**Why it cannot go.** It is not a redundant display hash - it is the mechanism
by which two overlapping exports agree that a message is the *same* message.
Remove it and the upsert has no conflict target, so a second export
re-inserts every message it shares with the first, and every count of
operational activity silently doubles.

A content hash is **not** a replacement. The fingerprint is computed from
timestamp, kind, normalised sender and normalised body together
(`normalization.message_fingerprint`); a digest of the raw line would make two
genuinely identical messages sent a second apart into one, and a re-exported
message whose whitespace changed into two.

**What removal would require.** A new identity algorithm, proven to produce
byte-identical identities for the existing 25 canonical rows and to behave
identically across overlap, concurrency and restart. §15 forbids introducing an
unreviewed replacement identity algorithm, which is what this would be.

## `fingerprint_version` — BLOCKED_FOR_CORRECTNESS

**What it is.** Which scheme computed the identity in `fingerprint`. Read by
`repository.distinct_fingerprint_versions` and enforced by the importer's
`_guard_fingerprint_scheme`.

**Why it cannot go.** It is the only thing that stops two fingerprint schemes
existing in one table. Two schemes means the same real-world message can be
present twice, once under each, and every count doubles with no visible symptom.
The guard refuses to import into a mixed table - and without this column there
is nothing to compare, so the refusal cannot happen.

It is also half of the import's semantic identity
(`repository.source_identifier_prefix`), which is what makes a deliberate scheme
change re-importable rather than permanently blocked by the exact-file no-op.

## `kind` — BLOCKED_FOR_CORRECTNESS

**What it is.** Which grammar the parser read the line with: `authored` or
`system`. It participates in the fingerprint, and it is the authority the
Phase 17.1 ingestion noise policy depends on.

**Why it cannot go.** Two reasons, either sufficient.

It is a fingerprint input, so removing it changes every canonical identity.

And it is what makes the noise policy safe. `noise.classify` only applies the
membership-notice templates to a line the *parser* judged to be a system event;
an authored message saying "I left the bridge" can never reach them. Without
`kind` that filter becomes a keyword list applied to human sentences, which is
precisely the over-filtering the policy is written to avoid.

## `sender_normalized` — BLOCKED_FOR_CORRECTNESS

**What it is.** The sender, normalised by `normalization.normalize_sender`.
Indexed (`ix_whatsapp_messages_sender_normalized`), a fingerprint input, and
read for display by the Problem detail endpoint and the Big Project message
list.

**Why it cannot go.** It is derived from `sender_raw`, so recomputing it on read
looks free - and it is not. The stored value is the one the message's identity
was **computed from**. Normalisation is versioned with the fingerprint scheme,
so a future change to `normalize_sender` would alter what a recomputed column
displayed while the stored fingerprints stayed put: the displayed sender and the
identity would then disagree, and nothing would say so.

**What removal would require.** Either accepting that display may diverge from
identity, or bumping the fingerprint scheme so both move together - which is a
migration of every canonical identity, not a column removal.

## `normalized_text` — BLOCKED_FOR_CORRECTNESS

**What it is.** The message body, normalised by `normalization.normalize_body`.
A fingerprint input, and the text the search-document builder prefers
(`search/sources.py`) when building the WhatsApp conversation document.

**Why it cannot go.** The same argument as `sender_normalized`, plus one more:
§11 requires that any computed replacement "must not collapse meaningful
internal whitespace or punctuation". `normalize_body` is deliberately lossy in
ways that are correct for *matching* and wrong for *display* - which is exactly
why `message_text` is stored separately and unchanged. Deriving the normalised
form on read is possible; deriving it correctly, under a normaliser that may be
versioned later, without changing what identity was computed from, is not.

---

## `metadata` — REMOVED

**Replaced by two typed columns:** `edited BOOLEAN NOT NULL` and
`noc_origin BOOLEAN NOT NULL`.

**What the live data contains.** Every one of the 25 rows carries both keys, and
they carry real variation rather than constant padding:

| `edited` | `noc_origin` | rows |
|---|---|---:|
| false | false | 16 |
| true | true | 5 |
| false | true | 3 |
| true | false | 1 |

Nine of twenty-five messages are NOC-origin and six are edited. Those are
source-backed facts about the export and deleting them would lose information.

**Why removal is nonetheless right.** The column is written in exactly one place
(`repository.build_message_row`) and read nowhere. It is an opaque JSONB holding
two booleans that have been fixed since the schema was written - which is the
worst of both: not queryable without a JSON operator, not indexable usefully,
not self-documenting, and not actually flexible in practice.

Two real boolean columns keep every fact, make both queryable and indexable,
and remove a JSONB payload from the hot canonical table. That is the
simplification the request asked for, and it is the one case of the eight where
the column can go without anything being lost.

**Migration.** Additive first, backfilled from the JSONB, then the old column is
dropped. The downgrade restores the JSONB from the booleans, so the round trip
is lossless in both directions.

## `updated_at` — REMOVED

**Why it can go, decisively.** `repository.upsert_messages` uses
`ON CONFLICT DO NOTHING`, deliberately: *"a message that another export already
contributed is the same message, and rewriting its text because a second export
repeated it would let a later, differently-normalised import quietly alter
history."*

A canonical row is therefore **never updated after insert**. `updated_at` is
structurally incapable of ever differing from `created_at`, so it is not a
freshness signal, not a provenance fact, and not information. It is a column
that can only ever repeat its neighbour.

**Dependencies:** none. No production code reads
`WhatsAppMessage.updated_at`; no index, constraint or foreign key mentions it;
no serializer exposes it; the search index does not consult it (WhatsApp
document freshness is decided by the projection boundary, not by a message row's
timestamp).

`created_at` is retained: when a row was first stored is a real fact.

## `reply_to_message_id` — REMOVED

**Dependencies:** one - its own model definition. Nothing writes it: the parser
has no reply-threading support, and `build_message_row` never sets it. Nothing
reads it. It carries a self-referential foreign key that no row uses.

**Live data:** `0 of 25` rows non-null. Not "few" - none, and none ever.

**On the "zero rows is not obsolescence" rule.** That rule is right, and it is
why the DCI and organisation tables below are protected rather than dropped.
It applies to a column a future phase has a *stated* need for. This one has
none: it was speculative when it was added, no phase has claimed it since, and
WhatsApp text exports do not carry reply threading at all - the information it
would hold is not in the source format. Reinstating it, if a future export
format ever carries replies, is one additive migration.

The owner's request is the explicit retirement decision §11 asks for.

---

## What was not done

**No blanket drop.** Five of eight columns stay, and each entry above says what
would break.

**No new identity algorithm.** Every blocked column is blocked because removing
it would change or endanger canonical message identity, and a replacement
identity scheme is a deliberate migration with its own parity proof - not a side
effect of schema tidying.

**No data destroyed.** The one column carrying facts (`metadata`) is replaced
rather than dropped, and its migration is lossless in both directions.
