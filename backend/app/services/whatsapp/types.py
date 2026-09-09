"""Typed values produced by WhatsApp ingestion.

Free of SQLAlchemy and of any file handle, so the parser, the normaliser and
the fingerprint can all be exercised as plain values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

#: Version of the parser's interpretation of an export. Bumped deliberately
#: when header handling, continuation rules or authored/system detection
#: change meaning, so an old import stays explainable by the version it was
#: made under rather than being silently reinterpreted.
PARSER_VERSION = "whatsapp-parser-v2"

#: Version of the canonical message fingerprint. Bumping it changes logical
#: identity for every message, so it is a deliberate, documented act.
#:
#: ``v2``: the export's own "this message was edited" marker is removed before
#: the body is canonicalised. It is an artefact WhatsApp appends, not something
#: anybody typed, and leaving it in made the same message fingerprint
#: differently depending on whether it happened to be edited after the previous
#: export was taken - which is precisely the duplicate the fingerprint exists
#: to prevent.
FINGERPRINT_VERSION = "whatsapp-message-v2"


class WhatsAppMessageKind(StrEnum):
    """What a timestamped export line actually is.

    A group-membership notice is not a message somebody wrote. Storing both
    as "authored" would put ``System`` in the sender column and inflate every
    per-person count.
    """

    AUTHORED = "authored"
    SYSTEM = "system"


@dataclass(frozen=True)
class ParsedWhatsAppMessage:
    """One logical message, which may span many physical lines."""

    source_message_index: int
    source_line_start: int
    source_line_end: int
    #: The header timestamp exactly as the export wrote it, kept so a change
    #: to date-order interpretation stays auditable against the original.
    timestamp_raw: str
    timestamp: datetime
    kind: WhatsAppMessageKind
    sender_raw: str | None
    body: str
    #: The export said this message had been edited. Recorded because it is
    #: true and worth knowing; the marker itself is stripped from the body.
    #:
    #: What is deliberately *not* recorded is any guess about what the message
    #: said before. WhatsApp exports only the current text, so an earlier
    #: version is unknowable, and a field implying otherwise would invite a
    #: reader to believe CloudVision had seen it.
    edited: bool = False
    #: The body opened with the export's NOC attribution line.
    #:
    #: This is a *textual* marker, and it is the only thing that establishes NOC
    #: origin. Sender identity does not: in this deployment one person relays
    #: everything, so treating a name as authority would mark the whole export
    #: as official - or, in a differently staffed group, mark genuine NOC
    #: updates as ordinary chatter.
    noc_origin: bool = False

    @property
    def is_authored(self) -> bool:
        return self.kind is WhatsAppMessageKind.AUTHORED


@dataclass(frozen=True)
class ParseDiagnostic:
    """One line the parser could not use.

    Carries a line number and a reason code - never the line's text, which
    is chat content.
    """

    line_number: int
    reason: str
    #: A short structural summary such as "timestamp-like header". Never the
    #: message body, and never a sender name.
    detail: str | None = None


@dataclass
class ParseStats:
    """What the parser saw. Counters only, no content."""

    physical_lines: int = 0
    logical_messages: int = 0
    authored_messages: int = 0
    system_events: int = 0
    orphan_lines: int = 0
    malformed_headers: int = 0
    diagnostics: list[ParseDiagnostic] = field(default_factory=list)

    def record(self, diagnostic: ParseDiagnostic) -> None:
        # Bounded: a pathological file must not turn diagnostics into a
        # second copy of the export held in memory.
        if len(self.diagnostics) < MAX_DIAGNOSTICS:
            self.diagnostics.append(diagnostic)


#: Ceiling on retained diagnostics. Counters keep counting past it.
MAX_DIAGNOSTICS = 50


@dataclass
class ImportStats:
    """What the importer did, on top of what the parser saw.

    Two dimensions that deliberately do not sum together:

    * **Occurrences** - ``occurrences_inserted + occurrences_existing`` equals
      ``logical_messages`` for a completed import. Every appearance is
      provenance and none is discarded.
    * **Canonical** - ``canonical_inserted + canonical_reused`` counts logical
      *identities*. Overlapping exports reuse rows, so this is smaller.
    """

    parser: ParseStats = field(default_factory=ParseStats)
    canonical_inserted: int = 0
    canonical_reused: int = 0
    occurrences_inserted: int = 0
    occurrences_existing: int = 0
    #: The same fingerprint at two positions in one export. Expected source
    #: ambiguity at minute precision, not database corruption.
    same_import_fingerprint_repeats: int = 0

    @property
    def occurrences_total(self) -> int:
        return self.occurrences_inserted + self.occurrences_existing

    def reconciles(self) -> bool:
        """Whether every parsed message ended up with an occurrence row."""
        return self.occurrences_total == self.parser.logical_messages


@dataclass(frozen=True)
class ExportFile:
    """A selected export, with the identity that makes reruns detectable."""

    path: str
    name: str
    size: int
    mtime_ns: int
    sha256: str

    @property
    def hash_prefix(self) -> str:
        """Short digest for logs. Enough to correlate, not to reconstruct."""
        return self.sha256[:12]


__all__ = [
    "FINGERPRINT_VERSION",
    "MAX_DIAGNOSTICS",
    "PARSER_VERSION",
    "ExportFile",
    "ImportStats",
    "ParseDiagnostic",
    "ParseStats",
    "ParsedWhatsAppMessage",
    "WhatsAppMessageKind",
]
