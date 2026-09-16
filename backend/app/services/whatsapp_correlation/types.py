"""Typed values used by WhatsApp conversation grouping and correlation.

Free of SQLAlchemy, so grouping, candidate extraction and evidence
canonicalisation can all be exercised as plain values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

#: Semantic version of the grouping rule. Part of a group's identity, so a
#: material change to how boundaries are decided produces new groups instead
#: of silently reinterpreting the old ones.
GROUPING_VERSION = "whatsapp-conversation-v1"

#: Semantic version of the correlation rule. Stamped on every signal Phase 09
#: writes, so a later rebuild can recognise and replace its own work.
CORRELATION_VERSION = "phase09-correlation-v1"

#: Shape version of the evidence payload.
EVIDENCE_SCHEMA_VERSION = "message-record-evidence-v1"

#: Who wrote a signal. Signals owned by anybody else survive a rebuild
#: untouched - a manual review decision must not be erased by a recompute.
EVIDENCE_OWNER = "phase09"

#: Discriminator stored on every group this phase creates.
GROUP_TYPE = "whatsapp_conversation"

SIGNAL_EXPLICIT_NUMBER = "explicit_number"
SIGNAL_EXPLICIT_SYS_ID = "explicit_sys_id"
SIGNAL_CONVERSATION_CONTEXT = "conversation_context"

#: Signal kinds this phase owns and may therefore remove on rebuild.
OWNED_SIGNAL_KINDS: frozenset[str] = frozenset(
    {SIGNAL_EXPLICIT_NUMBER, SIGNAL_EXPLICIT_SYS_ID, SIGNAL_CONVERSATION_CONTEXT}
)

EXPLICIT_SIGNAL_KINDS: frozenset[str] = frozenset({SIGNAL_EXPLICIT_NUMBER, SIGNAL_EXPLICIT_SYS_ID})

#: Two discrete tiers, deliberately not a calibrated probability. A message
#: that names a record is as certain as automated correlation gets; a message
#: that only sits in a conversation naming one is an inference. The evidence
#: payload is the explainable part - this number only orders the two.
CONFIDENCE_EXPLICIT = Decimal("1.0000")
CONFIDENCE_CONTEXT = Decimal("0.5000")

#: Every link Phase 09 writes is a candidate. `confirmed` is reserved for a
#: human decision; an exact reference is strong evidence, not review.
CORRELATION_STATUS = "candidate"

#: ServiceNow `sys_id` values are 32 lowercase hex characters.
SYS_ID_LENGTH = 32


@dataclass(frozen=True)
class CorrelationMessage:
    """One occurrence of a canonical message inside the selected import.

    The occurrence, not the canonical message, is the unit of ordering: the
    same message can occupy two positions in one export.
    """

    occurrence_id: int
    source_import_id: int
    source_message_index: int
    whatsapp_message_id: int
    #: The canonical row's compact identity: global, ordered, and derived from
    #: the message itself. Carried because a conversation's identity is now the
    #: key of its first message - see :attr:`Conversation.key`.
    source_key: int
    #: Always present. The instant is the high bits of the canonical row's
    #: ``source_key``, so "an occurrence with no timestamp" is not a state the
    #: schema can represent any more.
    timestamp: datetime
    #: The sender exactly as the export wrote it, or ``None`` for a system
    #: line. Carried rather than a ``kind`` string because it is what decided
    #: ``kind`` in the first place - see :attr:`is_authored`.
    sender_raw: str | None
    body: str

    @property
    def is_authored(self) -> bool:
        """Whether the *authored-message grammar* parsed this line.

        The parser's own definition - ``SYSTEM if sender_raw is None`` - read
        from the column that carries it, rather than from a ``kind`` string
        that could only ever repeat it.

        Not a claim about human identity: Phase 08 records which grammar
        matched, and a sender string has not been resolved to a person.
        """
        return self.sender_raw is not None


@dataclass(frozen=True)
class ResolvedSourceRecord:
    """A local mirror row that a candidate token resolved to.

    Identity is table-scoped. A ``number`` alone is never an identity: two
    ServiceNow tables may legitimately carry the same number, and the same
    ``sys_id`` may exist in two tables.
    """

    source_record_id: int
    source_table: str
    source_sys_id: str
    number: str | None


@dataclass(frozen=True)
class Conversation:
    """One deterministic conversation window inside a selected import."""

    source_import_id: int
    grouping_version: str
    effective_gap_seconds: int
    messages: tuple[CorrelationMessage, ...]

    @property
    def start_index(self) -> int:
        return self.messages[0].source_message_index

    @property
    def end_index(self) -> int:
        return self.messages[-1].source_message_index

    @property
    def started_at(self) -> datetime:
        return self.messages[0].timestamp

    @property
    def ended_at(self) -> datetime:
        """The last occurrence's timestamp, in occurrence order.

        Deliberately not ``max(...)``: occurrence order is authoritative, and
        a regression inside a group is a diagnostic rather than something to
        quietly repair by reordering.
        """
        return self.messages[-1].timestamp

    @property
    def start_source_key(self) -> int:
        """The identity of this conversation's first message.

        Global, ordered and content-derived, which is what makes it usable as
        the conversation's own identity.
        """
        return self.messages[0].source_key

    @property
    def end_source_key(self) -> int:
        """The identity of this conversation's last message."""
        return self.messages[-1].source_key

    @property
    def key(self) -> str:
        """Deterministic logical identity, stable across reruns **and uploads**.

        Carries every input that can change the result, so a different gap or a
        different algorithm version cannot masquerade as the same group.

        **It used to begin `import=…|…|start=<position>` and both halves were
        wrong.** An independent review found that a conversation nothing had
        touched acquired a brand-new identity every time a successor export
        arrived: `source_import_id` names the run, and `start_index` is a
        position *within one import's* stream, which under incremental
        ingestion is the last upload's tail. So every historical group was
        deleted and recreated under a new key on every upload, and every search
        document derived from one was retired and rebuilt for nothing.

        The identity is the `source_key` of the conversation's first message.
        That message either is or is not the start of a conversation, and no
        later upload changes which - so a conversation nobody touched keeps its
        identity for ever, and one that gains messages at its end keeps it too
        while its end moves.
        """
        return (
            f"{self.grouping_version}"
            f"|gap={self.effective_gap_seconds}"
            f"|start_key={self.start_source_key}"
        )


@dataclass
class CorrelationCounters:
    """What a run saw and did.

    Several dimensions overlap on purpose and must not be added together:

    * ``occurrences_scanned`` counts appearances; ``canonical_messages_seen``
      counts distinct identities among them, so the second is smaller
      whenever an export repeats a message.
    * A candidate can be counted once under ``number_candidates`` and once
      under ``unresolved_candidates`` - extraction and resolution are
      separate stages.
    * ``explicit_unique_links`` and ``context_unique_links`` count links by
      the evidence that justified them; one link can hold several signals, so
      ``evidence_signals_added`` is not a link count.
    """

    occurrences_scanned: int = 0
    canonical_messages_seen: int = 0
    conversations: int = 0
    timestamp_regressions: int = 0
    #: Messages read from *below* the published boundary - history this run
    #: normalised despite already having grouped it. The number an incremental
    #: append must keep at zero, and the one an independent review measured at
    #: the whole corpus.
    historical_messages_scanned: int = 0
    #: Existing groups this run destroyed. Zero for an append: a conversation
    #: closed by silence cannot be changed by messages arriving later.
    groups_deleted: int = 0
    #: Groups created for genuinely new conversations.
    groups_created: int = 0
    #: Existing groups extended in place, keeping their identity.
    groups_extended: int = 0
    #: Groups whose identity and contents this run left completely alone.
    groups_untouched: int = 0
    number_candidates: int = 0
    sys_id_candidates: int = 0
    explicit_unique_links: int = 0
    unresolved_candidates: int = 0
    ambiguous_candidates: int = 0
    multi_record_conversations: int = 0
    context_unique_links: int = 0
    context_skipped_ambiguous: int = 0
    canonical_repeat_context_conflicts: int = 0
    links_inserted: int = 0
    links_updated: int = 0
    links_deleted: int = 0
    evidence_signals_added: int = 0
    evidence_signals_removed: int = 0
    #: A mirror row exists but its cross-source identity does not. A
    #: data-integrity problem, never repaired by guessing an identity here.
    source_records_missing: int = 0
    #: Stable identifiers and reason codes only - never message text.
    warnings: list[tuple[str, str]] = field(default_factory=list)

    def warn(self, subject: str, reason: str) -> None:
        if len(self.warnings) < MAX_WARNINGS:
            self.warnings.append((subject, reason))


#: Ceiling on retained warnings. Counters keep counting past it.
MAX_WARNINGS = 50


@dataclass(frozen=True)
class GroupingConfig:
    """The grouping inputs that decide a group's identity."""

    gap: timedelta
    grouping_version: str = GROUPING_VERSION

    @property
    def gap_seconds(self) -> int:
        return int(self.gap.total_seconds())


__all__ = [
    "CONFIDENCE_CONTEXT",
    "CONFIDENCE_EXPLICIT",
    "CORRELATION_STATUS",
    "CORRELATION_VERSION",
    "EVIDENCE_OWNER",
    "EVIDENCE_SCHEMA_VERSION",
    "EXPLICIT_SIGNAL_KINDS",
    "GROUPING_VERSION",
    "GROUP_TYPE",
    "MAX_WARNINGS",
    "OWNED_SIGNAL_KINDS",
    "SIGNAL_CONVERSATION_CONTEXT",
    "SIGNAL_EXPLICIT_NUMBER",
    "SIGNAL_EXPLICIT_SYS_ID",
    "SYS_ID_LENGTH",
    "Conversation",
    "CorrelationCounters",
    "CorrelationMessage",
    "GroupingConfig",
    "ResolvedSourceRecord",
]
