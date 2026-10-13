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
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

#: Bumped when chunking rules change meaning. Part of the compatibility
#: identity, because chunks embedded under different rules are not
#: interchangeable even from the same model.
#:
#: ``v2``: chunks are sized by estimated *tokens* against the embedding model's input
#: limit rather than by characters, split at section boundaries, and every chunk of a
#: multi-chunk document repeats the document's identity line.
CHUNK_VERSION = "search-chunk-v2"

#: The most tokens one chunk may be estimated to hold.
#:
#: The embedding service truncates silently at its input limit (512 tokens for the
#: configured model), and a 2,000-character Hebrew chunk is about 700 of them: the
#: end of the text would be cut off without any sign, and the vector would describe a
#: record that stops mid-sentence. 380 leaves a margin for the estimator being wrong
#: by a fifth, which on a measured sample it can be.
MAX_CHUNK_TOKENS = 380

#: Characters per token of the embedding tokenizer, measured on indexed text: Hebrew
#: runs from 2.86 up, English from 2.5 up. The estimate uses the pessimistic end so
#: that a chunk is never *under*-counted.
_HEBREW_CHARS_PER_TOKEN = 2.7
_OTHER_CHARS_PER_TOKEN = 3.0

#: A block smaller than this is merged into its neighbour rather than embedded alone.
_TINY_BLOCK_TOKENS = 60

#: Kept for callers that think in characters. Derived, not independent.
MAX_CHUNK_CHARS = int(MAX_CHUNK_TOKENS * _HEBREW_CHARS_PER_TOKEN)

#: Separator between a field's label and its value in the searchable text.
#: Labels are included because "Implementation plan: restart the node" reads
#: as language to a model in a way a bare fragment does not.
FIELD_SEPARATOR = "\n"


def estimate_tokens(value: str) -> int:
    """A deliberately pessimistic token count for the embedding model.

    Not a tokenizer - there is none to call from a pure value - but conservative
    enough that a chunk it accepts is accepted by the real one. Hebrew letters cost
    more per character than Latin ones, so they are counted separately.
    """
    hebrew = sum(1 for char in value if "\u0590" <= char <= "\u05ff")
    other = len(value) - hebrew
    return int(hebrew / _HEBREW_CHARS_PER_TOKEN + other / _OTHER_CHARS_PER_TOKEN) + 1


_HEADING = re.compile(r"^(#{1,4})\s+(.*\S)\s*$")
_SENTENCE_END = re.compile(r"(?<=[.!?:;])\s+")


def _blocks(body: str) -> list[tuple[str, str]]:
    """``(heading path, block text)`` pairs: the body split at markdown headings.

    A block holds its own heading line and everything up to the next heading, and
    carries the path of headings above it so a chunk from the middle of a long
    article still says which part of the article it is.
    """
    stack: list[tuple[int, str]] = []
    blocks: list[tuple[str, list[str]]] = [("", [])]
    for line in body.split("\n"):
        heading = _HEADING.match(line)
        if heading is not None:
            level, title = len(heading.group(1)), heading.group(2)
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            blocks.append((" > ".join(title for _, title in stack), [line]))
        else:
            blocks[-1][1].append(line)
    return [(path, "\n".join(lines).strip()) for path, lines in blocks if "".join(lines).strip()]


def _pieces(block: str, budget: int) -> list[str]:
    """One block cut into pieces that each fit ``budget`` tokens.

    Paragraphs first, then lines, then sentences, and only then a hard cut: the
    earlier the boundary, the better the piece embeds.
    """
    if estimate_tokens(block) <= budget:
        return [block]
    for separator in ("\n\n", "\n"):
        parts = [part for part in block.split(separator) if part.strip()]
        if len(parts) > 1:
            return _pack([(part,) for part in parts], budget, separator)
    sentences = [part for part in _SENTENCE_END.split(block) if part.strip()]
    if len(sentences) > 1:
        return _pack([(part,) for part in sentences], budget, " ")
    limit = max(int(budget * _OTHER_CHARS_PER_TOKEN), 1)
    return [block[index : index + limit] for index in range(0, len(block), limit)]


def _pack(units: list[tuple[str]], budget: int, joiner: str) -> list[str]:
    """Greedy packing of units into pieces under the budget, recursing into oversized ones."""
    pieces: list[str] = []
    current = ""
    for (unit,) in units:
        if estimate_tokens(unit) > budget:
            if current:
                pieces.append(current)
                current = ""
            pieces.extend(_pieces(unit, budget))
            continue
        candidate = f"{current}{joiner}{unit}" if current else unit
        if estimate_tokens(candidate) <= budget:
            current = candidate
        else:
            pieces.append(current)
            current = unit
    if current:
        pieces.append(current)
    return pieces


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
    #: The identity lines repeated at the top of every chunk after the first - the
    #: record number and title, or the article's name and aliases. A chunk is
    #: embedded and retrieved on its own, so a later chunk of a long Change
    #: description with no record number in it can be found and cannot be cited.
    #: Not hashed separately: the builder derives it from the text it hashes.
    chunk_context: str = ""

    @property
    def document_hash(self) -> str:
        return document_hash(self.document_version, self.text)

    @property
    def key(self) -> tuple[str, str, str]:
        """The identity a generation holds at most one representation of."""
        return (self.source_kind, self.source_table, self.source_identity)

    def chunks(self) -> tuple[str, ...]:
        """Split into retrievable units, deterministically.

        Whole when it fits the token budget - structured operational records almost
        always do. Otherwise cut at markdown headings, then paragraphs, lines and
        sentences, each chunk carrying the document's identity line and the path of
        headings above it so it can be understood, and cited, on its own.

        Always at least one chunk, even for an empty document: a record with no
        searchable text is still a record, and its absence from the index would be
        indistinguishable from a failure.
        """
        if estimate_tokens(self.text) <= MAX_CHUNK_TOKENS:
            return (self.text,)

        context = self.chunk_context
        body = self.text
        if context and body.startswith(context):
            body = body[len(context) :].lstrip("\n")
        overhead = estimate_tokens(context) + 12 if context else 12
        budget = max(MAX_CHUNK_TOKENS - overhead, 60)

        pieces: list[tuple[str, str]] = []
        carry = ""
        for path, block in _blocks(body):
            for piece in _pieces(block, budget):
                if carry:
                    merged = f"{carry}\n{piece}"
                    piece = merged if estimate_tokens(merged) <= budget else piece
                    carry = "" if piece == merged else carry
                if estimate_tokens(piece) < _TINY_BLOCK_TOKENS:
                    # A heading with nothing under it is not worth a vector of its own;
                    # it travels with whatever follows.
                    carry = piece if not carry else f"{carry}\n{piece}"
                    continue
                pieces.append((path, piece))
        if carry:
            if pieces:
                path, last = pieces[-1]
                pieces[-1] = (path, f"{last}\n{carry}")
            else:
                pieces.append(("", carry))

        chunks: list[str] = []
        for path, piece in pieces:
            lines = [context] if context else []
            if path:
                lines.append(f"Section: {path}")
            lines.append(piece)
            chunks.append("\n".join(lines))
        return tuple(chunks) or (self.text,)


__all__ = [
    "CHUNK_VERSION",
    "FIELD_SEPARATOR",
    "MAX_CHUNK_CHARS",
    "MAX_CHUNK_TOKENS",
    "estimate_tokens",
    "SearchableDocument",
    "build_text",
    "document_hash",
    "normalize_text",
]
