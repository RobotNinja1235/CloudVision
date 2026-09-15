# `whatsapp_messages`: the eight requested column removals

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

| Column | Refs | Disposition | One-line reason |
|---|---:|---|---|
| `fingerprint` | 125 | `BLOCKED_FOR_CORRECTNESS` | the `ON CONFLICT` canonical identity |
| `fingerprint_version` | 60 | `BLOCKED_FOR_CORRECTNESS` | prevents two identity schemes coexisting |
| `kind` | 63 | `BLOCKED_FOR_CORRECTNESS` | a fingerprint input and the noise policy's authority |
| `sender_normalized` | 12 | `BLOCKED_FOR_CORRECTNESS` | a fingerprint input, and the value identity was computed from |
| `normalized_text` | 6 | `BLOCKED_FOR_CORRECTNESS` | a fingerprint input, and the indexed searchable text |
| `metadata` | 2 | **`REMOVED`** | replaced by two typed boolean columns; no fact lost |
| `updated_at` | 0 | **`REMOVED`** | structurally incapable of differing from `created_at` |
| `reply_to_message_id` | 1 | **`REMOVED`** | nothing writes it, nothing reads it, no row uses it |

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
