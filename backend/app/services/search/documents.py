"""The searchable document: what gets embedded, and what decides whether to.

A document is a *pure value*. It knows where it came from, what version of the
source it reflects, what text a reader would search, and the hash of that
text. It knows nothing about the ORM row it was built from, the generation it
will live in, or the backend that will embed it - which is what makes builders
and hashing testable without a database.

The hash is the load-bearing part. ServiceNow advances `sys_updated_on` for
changes that touch nothing anybody would search - a state code, a
reassignment - and re-embedding on every one of those would cost a model call
per record per cycle forever. So the timestamp only ever earns a record a
rebuild-and-compare, and the hash alone authorises the embedding.

That means the hash has to be stable against everything *except* meaning:
field order, whitespace, Unicode composition and empty values are all
normalised away, and the semantic version is folded in so that changing how a
document is built forces a rebuild instead of silently mixing two conventions.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

#: Bumped when chunking rules change meaning. Part of the compatibility
#: identity, because chunks embedded under different rules are not
#: interchangeable even from the same model.
CHUNK_VERSION = "search-chunk-v1"

#: Roughly how much text one chunk may hold. Characters rather than tokens:
#: the real limit is the embedding model's, which is not known until Phase 25,
#: and a character budget is deterministic across models where a token count
#: is not. Structured operational records almost always fit in one chunk.
MAX_CHUNK_CHARS = 2000

#: Separator between a field's label and its value in the searchable text.
#: Labels are included because "Implementation plan: restart the node" reads
#: as language to a model in a way a bare fragment does not.
FIELD_SEPARATOR = "\n"


def normalize_text(value: str) -> str:
    """Canonical form of one field's text.

    NFC composition, so a Hebrew word typed with combining marks hashes
    identically to the same word composed; CRLF and CR to LF, because that
    varies with whoever exported the record rather than with what they wrote;
    trailing whitespace per line and around the whole value removed.

    Internal spacing, punctuation, emoji and record numbers survive exactly -
    they are content.
    """
    text = unicodedata.normalize("NFC", value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    return "\n".join(lines).strip()


def build_text(fields: list[tuple[str, str | None]]) -> str:
    """Assemble labelled fields into one searchable body.

    Order is the caller's, and it is deliberately fixed per builder: a
    dictionary's iteration order is an implementation detail, and letting it
    reach the hash would make the same record hash differently on different
    runs.

    Empty and whitespace-only values are dropped rather than emitted as an
    empty label. A record that gains a description should hash differently; a
    record whose blank field stays blank should not.
    """
    parts: list[str] = []
    for label, value in fields:
        if value is None:
            continue
        normalized = normalize_text(value)
        if not normalized:
            continue
        parts.append(f"{label}: {normalized}")
    return FIELD_SEPARATOR.join(parts)


def document_hash(document_version: str, text: str) -> str:
    """SHA-256 over the versioned normalised text.

    The version is inside the hash, not beside it, so a change to how
    documents are built produces different hashes for identical source text -
    which is exactly the signal that a rebuild is owed.

    Never Python's `hash()`: PYTHONHASHSEED randomises it per process, so two
    workers would disagree about whether anything had changed.
    """
    payload = f"{document_version}\n{text}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SearchableDocument:
    """One source record's searchable form, as a pure value."""

    source_kind: str
    #: Table-scoped for ServiceNow. A `sys_id` is unique within a table, not
    #: across the platform, and a `number` is not globally unique either.
    source_table: str
    source_identity: str
    #: Display provenance - a change number, a conversation key. Useful in a
    #: result; never the identity.
    source_reference: str | None
    #: The source version this reflects. Advanced even when the hash does not
    #: move, so the record is not re-examined every cycle forever.
    source_version: datetime | None
    document_version: str
    text: str
    #: Filterable facts. Deliberately *not* hashed unless they also appear in
    #: the text: a metadata-only change alters what a filter matches, not what
    #: the vector means, and re-embedding for it would be waste.
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def document_hash(self) -> str:
        return document_hash(self.document_version, self.text)

    @property
    def key(self) -> tuple[str, str, str]:
        """The identity a generation holds at most one representation of."""
        return (self.source_kind, self.source_table, self.source_identity)

    def chunks(self) -> tuple[str, ...]:
        """Split into retrievable units, deterministically.

        Paragraph boundaries first, because a break mid-sentence embeds worse
        than one between fields. A single paragraph longer than the budget is
        cut on the budget rather than dropped - losing text would be worse
        than an awkward split, and structured operational records rarely reach
        it.

        Always at least one chunk, even for an empty document: a record with
        no searchable text is still a record, and its absence from the index
        would be indistinguishable from a failure.
        """
        if len(self.text) <= MAX_CHUNK_CHARS:
            return (self.text,)

        chunks: list[str] = []
        current = ""
        for paragraph in self.text.split(FIELD_SEPARATOR):
            candidate = f"{current}{FIELD_SEPARATOR}{paragraph}" if current else paragraph
            if len(candidate) <= MAX_CHUNK_CHARS:
                current = candidate
                continue
            if current:
                chunks.append(current)
                current = ""
            while len(paragraph) > MAX_CHUNK_CHARS:
                chunks.append(paragraph[:MAX_CHUNK_CHARS])
                paragraph = paragraph[MAX_CHUNK_CHARS:]
            current = paragraph
        if current:
            chunks.append(current)
        return tuple(chunks) or (self.text,)


__all__ = [
    "CHUNK_VERSION",
    "FIELD_SEPARATOR",
    "MAX_CHUNK_CHARS",
    "SearchableDocument",
    "build_text",
    "document_hash",
    "normalize_text",
]
