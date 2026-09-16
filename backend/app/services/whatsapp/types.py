"""Typed values produced by WhatsApp ingestion.

Free of SQLAlchemy and of any file handle, so the parser, the normaliser and
the counters can all be exercised as plain values.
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

#: Version of the rules that turn one parsed line into one stored message.
#:
#: **This was called the fingerprint version,** and the rename is the point. It named the
#: SHA-256 scheme that computed `whatsapp_messages.fingerprint`, and both the
#: column and the scheme went in migration `0027`: identity is `source_key`,
#: which is structural rather than hashed. The version outlived them because it
#: never only meant "which hash" - it means *what a stored message is*, which is
#: a question the corpus still has to answer, and answering it "fingerprint"
#: pointed every reader at a mechanism that no longer exists.
#:
#: What it still does, unchanged: it sits in
#: `source_imports.source_identifier` and in the interpretation identity, so
#: bumping it makes an already-imported file eligible for deliberate
#: reprocessing and defeats an "unchanged" no-op.
#:
#: **The value is deliberately not changed by the rename.** It is written into
#: every stored `source_identifier`, and a new value would orphan every import
#: this deployment has ever recorded.
#:
#: ``v2``: the export's own "this message was edited" marker is removed before
#: the body is canonicalised. It is an artefact WhatsApp appends, not something
#: anybody typed, and an export taken before an edit and one taken after should
#: not disagree about what the message is.
MESSAGE_VERSION = "whatsapp-message-v2"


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

    Three dimensions that deliberately do not sum together:

    * **Occurrences** - ``occurrences_inserted + occurrences_existing`` equals
      ``logical_messages - filtered_total`` for a completed import. Every
      *retained* appearance is provenance and none is discarded.
    * **Canonical** - ``canonical_inserted + canonical_reused`` counts logical
      *identities*. A re-processed export reuses rows, because ``source_key``
      is derived from the export's own content and position and so comes out
      the same both times.
    * **Filtered** - lines the noise policy refused to store at all, by
      category. Counted rather than silently dropped, because "the export had
      23 messages and we stored 21" is a question an operator must be able to
      answer without re-reading the file.
    """

    parser: ParseStats = field(default_factory=ParseStats)
    canonical_inserted: int = 0
    canonical_reused: int = 0
    occurrences_inserted: int = 0
    occurrences_existing: int = 0
    # `same_import_fingerprint_repeats` was here: the same *fingerprint* at two
    # positions in one export, which under content-based identity was one
    # canonical row with two occurrences and worth reporting as expected source
    # ambiguity.
    #
    # `source_key` is positional - the Nth retained message in a second - so two
    # identical lines are two identities and the counter could only ever report
    # zero. The behaviour change is deliberate: deciding that two lines are
    # "the same message" requires comparing their bodies, and the skip path that
    # makes incremental ingestion cheap must reach its verdict from the key
    # alone, before normalisation and before any database contact.
    #: Logical messages recognised as already-accepted history and skipped
    #: before any work was done on them - no normalisation, no identity
    #: comparison, no database contact.
    #:
    #: The counter that makes "this import was incremental" checkable rather
    #: than claimed. For a successor export it should be almost the whole file:
    #: 1,000,000 skipped against 700 inserted, not 1,000,700 processed.
    skipped_historical: int = 0
    #: Noise category -> how many lines it excluded. See `whatsapp.noise`.
    filtered: dict[str, int] = field(default_factory=dict)

    @property
    def occurrences_total(self) -> int:
        return self.occurrences_inserted + self.occurrences_existing

    @property
    def filtered_total(self) -> int:
        return sum(self.filtered.values())

    def record_filtered(self, category: str) -> None:
        self.filtered[category] = self.filtered.get(category, 0) + 1

    def reconciles(self) -> bool:
        """Whether every parsed message was stored, excluded, or already held.

        The arithmetic nothing is allowed to escape: a logical message is
        retained as an occurrence, counted in ``filtered``, or recognised as
        history this system already accepted. There is no fourth outcome, and
        in particular there is no "vanished".

        ``skipped_historical`` is the term incremental ingestion added. Before
        it, every export was processed whole and the identity was
        `occurrences + filtered == logical_messages`; now the overwhelming
        majority of a successor export is skipped, and that portion has to be
        *counted* rather than simply absent - otherwise a bug that silently
        dropped a thousand new messages would satisfy the same equation as a
        correct run.
        """
        accounted = self.occurrences_total + self.filtered_total + self.skipped_historical
        return accounted == self.parser.logical_messages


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
    "MESSAGE_VERSION",
    "MAX_DIAGNOSTICS",
    "PARSER_VERSION",
    "ExportFile",
    "ImportStats",
    "ParseDiagnostic",
    "ParseStats",
    "ParsedWhatsAppMessage",
    "WhatsAppMessageKind",
]
