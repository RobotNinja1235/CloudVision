"""Orchestration: one WhatsApp import in, groups and correlation links out.

The whole phase in one sentence: read the occurrences of a single successful
import in source order, cut them into conversations at a fixed silence
threshold, and link a message to a ServiceNow record only when the message
names that record and exactly one local mirror row answers to the name.

Everything else follows from what that must *not* do:

* **Never invent an operational event.** A regex match is not a record; a
  similar description is not a match. Correlation is exact local identity,
  plus one strictly unambiguous inference described below.
* **Never double-count.** Exports overlap, so exactly one import is the
  snapshot, and a link is the unique pair (message, record) - several signals
  enrich one link rather than creating several.
* **Never publish half a rebuild.** The projection is computed, then written
  in one transaction. A failure leaves the previous projection intact.

The one inference: if every explicit reference made by the authored messages
of a conversation points at the same record, the rest of that conversation is
taken to be about it too. Replies routinely omit the change number. If the
conversation names two records, nothing is propagated - guessing which reply
belongs to which record is exactly the kind of plausible fabrication this
system is built to avoid.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.services.source_publication import join_source_publication
from app.services.whatsapp.types import FINGERPRINT_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation import candidates as extraction
from app.services.whatsapp_correlation import repository, resolver, snapshot
from app.services.whatsapp_correlation.evidence import (
    EvidenceSignal,
    MergeResult,
    has_evidence,
    replace_owned_signals,
)
from app.services.whatsapp_correlation.exceptions import CorrelationDataError
from app.services.whatsapp_correlation.grouping import ConversationGrouper
from app.services.whatsapp_correlation.types import (
    CONFIDENCE_CONTEXT,
    CONFIDENCE_EXPLICIT,
    EXPLICIT_SIGNAL_KINDS,
    SIGNAL_CONVERSATION_CONTEXT,
    SIGNAL_EXPLICIT_NUMBER,
    SIGNAL_EXPLICIT_SYS_ID,
    Conversation,
    CorrelationCounters,
    CorrelationMessage,
    GroupingConfig,
)

logger = get_logger(__name__)

#: Occurrences fetched per keyset page.
DEFAULT_BATCH_SIZE = 500

#: Messages buffered before candidates are resolved. Conversations are small,
#: so resolving one at a time would mean thousands of tiny round trips;
#: buffering across conversations keeps lookups genuinely batched.
DEFAULT_RESOLVE_BATCH = 500

REASON_SOURCE_RECORD_MISSING = "source_record_missing"
REASON_MISSING_TIMESTAMP = "occurrence_without_timestamp"


@dataclass
class CorrelationOutcome:
    """What a run selected, computed and wrote."""

    source_import_id: int
    source_identifier: str
    grouping_version: str
    gap_seconds: int
    counters: CorrelationCounters = field(default_factory=CorrelationCounters)
    groups_deleted: int = 0
    groups_created: int = 0
    dry_run: bool = False


@dataclass
class _Projection:
    """The computed result, before anything is written."""

    conversations: list[Conversation] = field(default_factory=list)
    #: (canonical message id, source record id) -> the signals justifying it.
    desired: dict[tuple[int, int], list[EvidenceSignal]] = field(default_factory=dict)


@dataclass
class _Proposal:
    """A context link this run would create, pending the repeat guard."""

    whatsapp_message_id: int
    source_record_id: int
    signal: EvidenceSignal


class WhatsAppCorrelationService:
    """Builds conversation groups and correlation links for one import."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        config: GroupingConfig,
        parser_version: str = PARSER_VERSION,
        fingerprint_version: str = FINGERPRINT_VERSION,
        batch_size: int = DEFAULT_BATCH_SIZE,
        resolve_batch: int = DEFAULT_RESOLVE_BATCH,
    ) -> None:
        self._session_factory = session_factory
        self._config = config
        self._parser_version = parser_version
        self._fingerprint_version = fingerprint_version
        self._batch_size = max(batch_size, 1)
        self._resolve_batch = max(resolve_batch, 1)

    def run(
        self, *, dry_run: bool = False, source_import_id: int | None = None
    ) -> CorrelationOutcome:
        """Compute and, unless this is a dry run, publish the projection.

        One session and one transaction. The reads that build the projection
        and the writes that publish it see the same snapshot, so a
        concurrently finishing import cannot be half-included.
        """
        with self._session_factory() as session:
            record = snapshot.select_snapshot(
                session,
                parser_version=self._parser_version,
                fingerprint_version=self._fingerprint_version,
                source_import_id=source_import_id,
            )
            outcome = CorrelationOutcome(
                source_import_id=record.id,
                source_identifier=record.source_identifier,
                grouping_version=self._config.grouping_version,
                gap_seconds=self._config.gap_seconds,
                dry_run=dry_run,
            )

            projection = self._project(session, record.id, outcome)

            if not dry_run:
                # The grouping computation above is the expensive half and no
                # cutover cares about it, so the barrier starts here: from the
                # first authoritative write to the commit that publishes it.
                # A search generation therefore cannot activate against the old
                # projection while the new one is being written - it would go
                # live citing conversation groups this transaction is deleting.
                join_source_publication(session)
                outcome.groups_deleted = repository.delete_grouping(
                    session, record.id, self._config.grouping_version
                )
                for conversation in projection.conversations:
                    repository.insert_conversation(session, conversation)
                    outcome.groups_created += 1

            self._synchronise(session, projection.desired, outcome.counters, dry_run=dry_run)

            if dry_run:
                # Nothing was written, but a stray flush could still emit
                # SQL; the rollback makes "writes nothing" unconditional.
                session.rollback()
            else:
                session.commit()

        return outcome

    # -- projection --------------------------------------------------------

    def _project(
        self, session: Session, source_import_id: int, outcome: CorrelationOutcome
    ) -> _Projection:
        """Group the import and compute every signal it justifies."""
        counters = outcome.counters
        projection = _Projection()
        desired = projection.desired
        proposals: list[_Proposal] = []
        seen_messages: set[int] = set()

        grouper = ConversationGrouper(source_import_id, self._config)
        buffered: list[Conversation] = []
        buffered_messages = 0

        for message in self._iter_timeline(session, source_import_id):
            counters.occurrences_scanned += 1
            seen_messages.add(message.whatsapp_message_id)

            closed = grouper.add(message)
            if closed is None:
                continue
            buffered.append(closed)
            buffered_messages += len(closed.messages)
            if buffered_messages >= self._resolve_batch:
                self._process(session, buffered, projection, proposals, counters)
                buffered = []
                buffered_messages = 0

        final = grouper.finish()
        if final is not None:
            buffered.append(final)
        if buffered:
            self._process(session, buffered, projection, proposals, counters)

        counters.timestamp_regressions += grouper.timestamp_regressions
        counters.canonical_messages_seen = len(seen_messages)
        counters.conversations = len(projection.conversations)

        self._apply_context(proposals, desired, counters)
        self._count_link_kinds(desired, counters)
        return projection

    def _iter_timeline(self, session: Session, source_import_id: int):
        """Stream the import's occurrences in source order, page by page."""
        after: int | None = None
        while True:
            rows = repository.read_timeline_batch(
                session,
                source_import_id,
                after_index=after,
                batch_size=self._batch_size,
            )
            if not rows:
                return
            for row in rows:
                message = repository.to_correlation_message(row, source_import_id)
                if message.timestamp is None:
                    # Phase 08 cannot produce this: a parsed message always
                    # carries its header timestamp. Assigning it to whichever
                    # conversation happened to be open would be an invented
                    # fact wearing a derived fact's clothes.
                    raise CorrelationDataError(
                        f"Occurrence {message.occurrence_id} (import "
                        f"{source_import_id}, position {message.source_message_index}) "
                        f"has no timestamp, so it cannot take part in temporal "
                        f"grouping. Reason: {REASON_MISSING_TIMESTAMP}."
                    )
                yield message
            after = rows[-1][1]

    def _process(
        self,
        session: Session,
        conversations: list[Conversation],
        projection: _Projection,
        proposals: list[_Proposal],
        counters: CorrelationCounters,
    ) -> None:
        """Resolve one buffer of conversations against the local mirrors."""
        extracted = {
            message.occurrence_id: extraction.extract_candidates(message.body)
            for conversation in conversations
            for message in conversation.messages
        }
        resolution = resolver.resolve(session, extraction.merge(*extracted.values()))

        for table_name, sys_id in resolution.missing_identities:
            counters.source_records_missing += 1
            counters.warn(f"{table_name}:{sys_id}", REASON_SOURCE_RECORD_MISSING)

        for conversation in conversations:
            projection.conversations.append(conversation)
            explicit = self._explicit(
                conversation, extracted, resolution, projection.desired, counters
            )
            self._propose_context(conversation, explicit, proposals, counters)

    def _explicit(
        self,
        conversation: Conversation,
        extracted: dict[int, extraction.Candidates],
        resolution: resolver.Resolution,
        desired: dict[tuple[int, int], list[EvidenceSignal]],
        counters: CorrelationCounters,
    ) -> dict[int, set[int]]:
        """Explicit references, per canonical message id within this group."""
        found: dict[int, set[int]] = {}

        for message in conversation.messages:
            found.setdefault(message.whatsapp_message_id, set())
            group = extracted[message.occurrence_id]
            counters.number_candidates += len(group.numbers)
            counters.sys_id_candidates += len(group.sys_ids)

            for candidate in group.numbers:
                self._record_explicit(
                    message,
                    candidate,
                    resolution.number_matches(candidate),
                    resolution.unique_number(candidate),
                    SIGNAL_EXPLICIT_NUMBER,
                    desired,
                    found,
                    counters,
                )
            for candidate in group.sys_ids:
                self._record_explicit(
                    message,
                    candidate,
                    resolution.sys_id_matches(candidate),
                    resolution.unique_sys_id(candidate),
                    SIGNAL_EXPLICIT_SYS_ID,
                    desired,
                    found,
                    counters,
                )

        return found

    @staticmethod
    def _record_explicit(
        message: CorrelationMessage,
        candidate: str,
        matches: int,
        record,  # ResolvedSourceRecord | None
        kind: str,
        desired: dict[tuple[int, int], list[EvidenceSignal]],
        found: dict[int, set[int]],
        counters: CorrelationCounters,
    ) -> None:
        if matches == 0:
            # Possibly a record the mirror has not synchronised yet. A later
            # rerun finds it with no WhatsApp reimport.
            counters.unresolved_candidates += 1
            return
        if matches > 1 or record is None:
            # `sys_id` is unique within a table, not across the platform, and
            # `number` is not globally unique either.
            counters.ambiguous_candidates += 1
            return

        desired.setdefault((message.whatsapp_message_id, record.source_record_id), []).append(
            EvidenceSignal(
                kind=kind,
                source_import_id=message.source_import_id,
                source_message_index=message.source_message_index,
                value=candidate,
            )
        )
        found[message.whatsapp_message_id].add(record.source_record_id)

    def _propose_context(
        self,
        conversation: Conversation,
        explicit: dict[int, set[int]],
        proposals: list[_Proposal],
        counters: CorrelationCounters,
    ) -> None:
        """Offer context links when the conversation names exactly one record.

        Only authored messages define the anchor and only authored messages
        receive one. A system event - "Alice added Bob" - is not somebody
        talking about a change, and giving it a link would put group
        housekeeping into operational analytics.
        """
        anchors: set[int] = set()
        for message in conversation.messages:
            if message.is_authored:
                anchors |= explicit.get(message.whatsapp_message_id, set())

        if len(anchors) > 1:
            counters.multi_record_conversations += 1
            counters.context_skipped_ambiguous += sum(
                1
                for message in conversation.messages
                if message.is_authored and not explicit.get(message.whatsapp_message_id)
            )
            return
        if not anchors:
            return

        anchor = next(iter(anchors))
        for message in conversation.messages:
            if not message.is_authored:
                continue
            own = explicit.get(message.whatsapp_message_id, set())
            if own:
                # Already explicit for this record, or explicit for a
                # different one. Either way a context signal adds nothing:
                # the first is redundant, the second is contradicted.
                continue
            proposals.append(
                _Proposal(
                    whatsapp_message_id=message.whatsapp_message_id,
                    source_record_id=anchor,
                    signal=EvidenceSignal(
                        kind=SIGNAL_CONVERSATION_CONTEXT,
                        source_import_id=message.source_import_id,
                        source_message_index=message.source_message_index,
                        value=conversation.key,
                    ),
                )
            )

    @staticmethod
    def _apply_context(
        proposals: list[_Proposal],
        desired: dict[tuple[int, int], list[EvidenceSignal]],
        counters: CorrelationCounters,
    ) -> None:
        """Admit context proposals that no other occurrence contradicts.

        A link points at the *canonical* message, so one message repeated in
        two conversations would carry both conversations' conclusions. If
        those conclusions differ, the message gets no context link at all -
        the alternative is a canonical row asserting two mutually exclusive
        subjects, which no consumer could resolve.
        """
        implied: dict[int, set[int]] = {}
        for proposal in proposals:
            implied.setdefault(proposal.whatsapp_message_id, set()).add(proposal.source_record_id)

        conflicted = {message_id for message_id, records in implied.items() if len(records) > 1}
        counters.canonical_repeat_context_conflicts += len(conflicted)

        for proposal in proposals:
            if proposal.whatsapp_message_id in conflicted:
                counters.context_skipped_ambiguous += 1
                continue
            desired.setdefault(
                (proposal.whatsapp_message_id, proposal.source_record_id), []
            ).append(proposal.signal)

    @staticmethod
    def _count_link_kinds(
        desired: dict[tuple[int, int], list[EvidenceSignal]],
        counters: CorrelationCounters,
    ) -> None:
        """Attribute each link to the strongest evidence that justifies it."""
        for signals in desired.values():
            if any(signal.kind in EXPLICIT_SIGNAL_KINDS for signal in signals):
                counters.explicit_unique_links += 1
            else:
                counters.context_unique_links += 1

    # -- publication -------------------------------------------------------

    def _synchronise(
        self,
        session: Session,
        desired: dict[tuple[int, int], list[EvidenceSignal]],
        counters: CorrelationCounters,
        *,
        dry_run: bool,
    ) -> None:
        """Bring stored links into agreement with the computed projection.

        Both directions matter. Links this run justifies are created or
        updated; links a *previous* run justified and this one does not have
        their signals removed, and disappear entirely if nothing else is left
        holding them up.
        """
        owned = {
            (link.whatsapp_message_id, link.source_record_id): link
            for link in repository.load_owned_links(session)
        }
        existing = dict(owned)
        existing.update(repository.load_links(session, list(desired)))

        for pair in sorted(set(existing) | set(desired)):
            signals = desired.get(pair, [])
            link = existing.get(pair)

            if link is None:
                if not signals:
                    continue
                merged = replace_owned_signals(None, signals)
                counters.links_inserted += 1
                counters.evidence_signals_added += merged.added
                if not dry_run:
                    repository.create_link(
                        session,
                        whatsapp_message_id=pair[0],
                        source_record_id=pair[1],
                        evidence=merged.payload,
                        confidence=_confidence(signals),
                    )
                continue

            merged = replace_owned_signals(link.evidence, signals)
            counters.evidence_signals_added += merged.added
            counters.evidence_signals_removed += merged.removed

            if not has_evidence(merged.payload):
                counters.links_deleted += 1
                if not dry_run:
                    repository.delete_link(session, link)
                continue

            if self._link_changed(link, merged, signals):
                counters.links_updated += 1
                if not dry_run:
                    link.evidence = merged.payload
                    if signals:
                        link.confidence = _confidence(signals)

    @staticmethod
    def _link_changed(link, merged: MergeResult, signals: list[EvidenceSignal]) -> bool:
        if merged.changed:
            return True
        if not signals:
            return False
        return link.confidence != _confidence(signals)


def _confidence(signals: list[EvidenceSignal]) -> Decimal:
    """Explicit beats context. Two tiers, not a calibrated probability."""
    if any(signal.kind in EXPLICIT_SIGNAL_KINDS for signal in signals):
        return CONFIDENCE_EXPLICIT
    return CONFIDENCE_CONTEXT


__all__ = [
    "DEFAULT_BATCH_SIZE",
    "DEFAULT_RESOLVE_BATCH",
    "REASON_MISSING_TIMESTAMP",
    "REASON_SOURCE_RECORD_MISSING",
    "CorrelationOutcome",
    "WhatsAppCorrelationService",
]
