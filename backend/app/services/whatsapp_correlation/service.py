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
from app.services.whatsapp import sync_state
from app.services.whatsapp.types import MESSAGE_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation import candidates as extraction
from app.services.whatsapp_correlation import repository, resolver, snapshot
from app.services.whatsapp_correlation.evidence import (
    EvidenceSignal,
    MergeResult,
    has_evidence,
    replace_owned_signals,
)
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
    #: ``"append"`` for the ordinary incremental path, ``"rebuild"`` for a
    #: deliberate whole-corpus recomputation, ``"none"`` for a run that found
    #: nothing owed and therefore did nothing at all.
    mode: str = "append"
    #: The boundary this run published, when it published one.
    published_source_key: int | None = None
    #: Whether this run genuinely did nothing: no scan, no grouping, no
    #: correlation, no publication. See :meth:`WhatsAppCorrelationService.run`.
    no_op: bool = False


@dataclass
class _Projection:
    """The computed result, before anything is written."""

    conversations: list[Conversation] = field(default_factory=list)
    #: (canonical message id, source record id) -> the signals justifying it.
    desired: dict[tuple[int, int], list[EvidenceSignal]] = field(default_factory=dict)
    #: Every canonical message this run reconsidered. Used to scope stale-link
    #: cleanup to the conversations actually recomputed, so an append cannot
    #: delete links belonging to history it never looked at.
    affected_messages: set[int] = field(default_factory=set)
    #: The boundary this run's groups cover, published in the same transaction.
    published_to: int | None = None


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
        message_version: str = MESSAGE_VERSION,
        batch_size: int = DEFAULT_BATCH_SIZE,
        resolve_batch: int = DEFAULT_RESOLVE_BATCH,
    ) -> None:
        self._session_factory = session_factory
        self._config = config
        self._parser_version = parser_version
        self._message_version = message_version
        self._batch_size = max(batch_size, 1)
        self._resolve_batch = max(resolve_batch, 1)

    def run(
        self,
        *,
        dry_run: bool = False,
        source_import_id: int | None = None,
        rebuild: bool = False,
    ) -> CorrelationOutcome:
        """Compute and, unless this is a dry run, publish the projection.

        One session and one transaction. The reads that build the projection and
        the writes that publish it see the same snapshot, so a concurrently
        finishing import cannot be half-included.

        **Three paths, and the ordinary one does no historical work.**

        *Nothing owed.* If the published boundary already covers everything that
        has been ingested, the run returns immediately having scanned nothing,
        grouped nothing, correlated nothing and published nothing. An
        independent review found that even an exactly repeated upload - the same
        bytes, zero new messages - re-grouped the entire corpus, which is a
        million-message rebuild triggered by an operator pressing the button
        twice.

        *Append.* The normal path. Only messages above the published boundary
        are read, plus the single conversation at the end of the existing
        projection, which is the only one messages arriving later can affect -
        everything before it is closed by a silence that cannot be reopened. The
        tail group is **extended in place**, keeping its identity; genuinely new
        conversations are inserted. Nothing historical is deleted, renormalised
        or renumbered.

        *Rebuild.* A whole-corpus recomputation, for a bootstrap or a deliberate
        reinterpretation. This is what the run used to do every time, and it is
        now what it does only when asked or when there is no projection at all.

        **Publication is the last thing in the transaction.** The boundary moves
        in the same commit as the groups it describes, so a reader can never see
        a published boundary whose projection is not there - and a run that
        fails simply never reaches it, leaving the previous projection current.
        That is the whole of the review's F02: ingesting says bytes are stored;
        this says they have been grouped.
        """
        with self._session_factory() as session:
            watermark = sync_state.current(session)
            record = snapshot.select_snapshot(
                session,
                parser_version=self._parser_version,
                message_version=self._message_version,
                source_import_id=source_import_id,
            )
            outcome = CorrelationOutcome(
                source_import_id=record.id,
                source_identifier=record.source_identifier,
                grouping_version=self._config.grouping_version,
                gap_seconds=self._config.gap_seconds,
                dry_run=dry_run,
            )

            full = rebuild or not watermark.has_projection
            if not full and not watermark.projection_owes_work:
                # Truthfully nothing to do. Reported rather than performed.
                outcome.mode = "none"
                outcome.no_op = True
                outcome.published_source_key = watermark.published_source_key
                outcome.counters.groups_untouched = repository.count_groups(
                    session, grouping_version=self._config.grouping_version
                )
                session.rollback()
                return outcome

            outcome.mode = "rebuild" if full else "append"
            if full:
                projection = self._rebuild(session, record.id, outcome, dry_run=dry_run)
            else:
                projection = self._append(session, record.id, outcome, watermark, dry_run=dry_run)

            self._synchronise(
                session,
                projection.desired,
                outcome.counters,
                dry_run=dry_run,
                scope=None if full else projection.affected_messages,
            )

            if not dry_run and projection.published_to is not None:
                # Last, and in this transaction. A boundary that moved without
                # its groups would point readers at a projection that is not
                # there; groups that committed without the boundary would be
                # invisible and would be rebuilt on the next cycle.
                sync_state.publish(session, to_source_key=projection.published_to)
                outcome.published_source_key = projection.published_to

            if dry_run:
                # Nothing was written, but a stray flush could still emit
                # SQL; the rollback makes "writes nothing" unconditional.
                session.rollback()
            else:
                session.commit()

        return outcome

    # -- the two write paths ----------------------------------------------

    def _rebuild(
        self, session: Session, source_import_id: int, outcome: CorrelationOutcome, *, dry_run: bool
    ) -> _Projection:
        """Recompute the whole projection from the canonical stream.

        Deliberate and comparatively rare: a bootstrap, or an operator asking
        for a reinterpretation. It is the only path that deletes existing
        groups, and it deletes all of them, because a partial replacement of a
        wholly recomputed grouping would leave two interpretations side by side.
        """
        projection = self._project(session, source_import_id, outcome, after_source_key=None)

        if not dry_run:
            # The grouping computation above is the expensive half and no
            # cutover cares about it, so the barrier starts here: from the
            # first authoritative write to the commit that publishes it. A
            # search generation therefore cannot activate against the old
            # projection while the new one is being written - it would go live
            # citing conversation groups this transaction is deleting.
            join_source_publication(session)
            outcome.groups_deleted = repository.delete_grouping(
                session, source_import_id, self._config.grouping_version
            )
            outcome.counters.groups_deleted = outcome.groups_deleted
            for conversation in projection.conversations:
                repository.insert_conversation(session, conversation)
                outcome.groups_created += 1
            outcome.counters.groups_created = outcome.groups_created
        return projection

    def _append(
        self,
        session: Session,
        source_import_id: int,
        outcome: CorrelationOutcome,
        watermark: sync_state.Watermark,
        *,
        dry_run: bool,
    ) -> _Projection:
        """Group only what is new, against the one conversation it can reach.

        The tail group is the entire historical context an append needs. A burst
        grouping closes a conversation when the silence before the next message
        exceeds the gap, so every conversation except the last is sealed: no
        message arriving later can be within the gap of a message that was
        already followed by a longer silence. Loading the tail is two indexed
        lookups; loading the corpus is the cost this path exists to avoid.
        """
        tail = repository.read_tail_group(
            session,
            grouping_version=self._config.grouping_version,
            gap_seconds=self._config.gap_seconds,
        )

        # Grouping first, correlation second - deliberately two passes on this
        # path. The rebuild interleaves them so a corpus never has to be
        # resident; a delta is small, and separating them is what lets the tail
        # group's existing messages be folded into the first conversation
        # *before* anything is correlated. Correlation is a property of a whole
        # conversation - a context anchor is "this conversation names exactly
        # one record" - so correlating the new messages alone would reach a
        # different verdict from correlating the conversation they joined.
        conversations, highest = self._group_delta(
            session, source_import_id, outcome, after_source_key=watermark.published_source_key
        )
        projection = _Projection(published_to=highest)
        if not conversations:
            return projection

        leading = conversations[0]
        continues = (
            tail is not None
            and leading.started_at >= tail.ended_at
            and (leading.started_at - tail.ended_at) <= self._config.gap
        )

        if continues and tail is not None:
            conversations[0] = self._merge_with_tail(session, tail, leading)

        self._correlate(session, conversations, projection, outcome)
        projection.published_to = highest

        if not dry_run:
            join_source_publication(session)
            if continues and tail is not None:
                # Extended in place: same row, same identity, same
                # `conversation_key`. Only the new memberships and the end
                # bounds are written, which is what lets a search document
                # derived from this conversation stay the same document.
                repository.extend_conversation(session, tail, leading.messages)
                outcome.counters.groups_extended += 1
                remaining = conversations[1:]
            else:
                remaining = list(conversations)

            for conversation in remaining:
                repository.insert_conversation(session, conversation)
                outcome.groups_created += 1
            outcome.counters.groups_created = outcome.groups_created
            outcome.counters.groups_deleted = 0
            outcome.counters.groups_untouched = max(
                repository.count_groups(session, grouping_version=self._config.grouping_version)
                - outcome.groups_created
                - outcome.counters.groups_extended,
                0,
            )
        return projection

    def _merge_with_tail(
        self, session: Session, tail: repository.TailGroup, leading: Conversation
    ) -> Conversation:
        """The tail group's existing messages plus the new ones, as one conversation.

        Bounded by one conversation, which is what keeps this affected-context
        work rather than a corpus scan. The result is what gets correlated; what
        gets *written* is only the new memberships, because the old ones are
        already there.
        """
        rows = repository.load_group_members(session, tail.group_id)
        existing = [
            repository.to_correlation_message(row, leading.source_import_id, position)
            for position, row in enumerate(rows)
        ]
        new_keys = {message.source_key for message in leading.messages}
        combined = [message for message in existing if message.source_key not in new_keys]
        combined.extend(leading.messages)
        combined.sort(key=lambda message: message.source_key)
        return Conversation(
            source_import_id=leading.source_import_id,
            grouping_version=leading.grouping_version,
            effective_gap_seconds=leading.effective_gap_seconds,
            messages=tuple(combined),
        )

    def _group_delta(
        self,
        session: Session,
        source_import_id: int,
        outcome: CorrelationOutcome,
        *,
        after_source_key: int,
    ) -> tuple[list[Conversation], int | None]:
        """Group everything above the published boundary. Nothing below it is read.

        Returns the conversations and the highest ``source_key`` seen, which is
        the boundary this run will publish.
        """
        counters = outcome.counters
        grouper = ConversationGrouper(source_import_id, self._config)
        conversations: list[Conversation] = []
        highest: int | None = None
        seen: set[int] = set()

        for message in self._iter_timeline(
            session, source_import_id, after_source_key=after_source_key
        ):
            counters.occurrences_scanned += 1
            seen.add(message.whatsapp_message_id)
            highest = message.source_key if highest is None else max(highest, message.source_key)
            closed = grouper.add(message)
            if closed is not None:
                conversations.append(closed)
        final = grouper.finish()
        if final is not None:
            conversations.append(final)

        counters.timestamp_regressions += grouper.timestamp_regressions
        counters.canonical_messages_seen = len(seen)
        counters.conversations = len(conversations)
        return conversations, highest

    def _correlate(
        self,
        session: Session,
        conversations: list[Conversation],
        projection: _Projection,
        outcome: CorrelationOutcome,
    ) -> None:
        """Compute the signals these conversations justify, and nothing else.

        `projection.conversations` is filled by `_process` as it goes, in the
        order given, so the caller does not set it separately.
        """
        proposals: list[_Proposal] = []
        for conversation in conversations:
            for message in conversation.messages:
                projection.affected_messages.add(message.whatsapp_message_id)

        # In `_resolve_batch`-sized groups, the same batching the rebuild path
        # uses: conversations are small, and resolving one at a time would mean
        # a round trip per conversation.
        buffered: list[Conversation] = []
        buffered_messages = 0
        for conversation in conversations:
            buffered.append(conversation)
            buffered_messages += len(conversation.messages)
            if buffered_messages >= self._resolve_batch:
                self._process(session, buffered, projection, proposals, outcome.counters)
                buffered = []
                buffered_messages = 0
        if buffered:
            self._process(session, buffered, projection, proposals, outcome.counters)

        self._apply_context(proposals, projection.desired, outcome.counters)
        self._count_link_kinds(projection.desired, outcome.counters)

    # -- projection --------------------------------------------------------

    def _project(
        self,
        session: Session,
        source_import_id: int,
        outcome: CorrelationOutcome,
        *,
        after_source_key: int | None,
    ) -> _Projection:
        """Group the whole canonical stream and compute every signal it justifies.

        The rebuild path only. Grouping and correlation are interleaved here so
        a corpus of any size streams rather than becoming resident; the append
        path separates them, because it needs to fold the tail group's existing
        messages into the first conversation before anything is correlated.
        """
        counters = outcome.counters
        projection = _Projection()
        desired = projection.desired
        proposals: list[_Proposal] = []
        seen_messages: set[int] = set()
        highest: int | None = None

        grouper = ConversationGrouper(source_import_id, self._config)
        buffered: list[Conversation] = []
        buffered_messages = 0

        for message in self._iter_timeline(
            session, source_import_id, after_source_key=after_source_key
        ):
            counters.occurrences_scanned += 1
            seen_messages.add(message.whatsapp_message_id)
            projection.affected_messages.add(message.whatsapp_message_id)
            highest = message.source_key if highest is None else max(highest, message.source_key)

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
        projection.published_to = highest
        return projection

    def _iter_timeline(
        self, session: Session, source_import_id: int, *, after_source_key: int | None = None
    ):
        """Stream the whole canonical conversation in order, page by page.

        Keyset on ``source_key`` rather than on an occurrence index: the stream
        spans every import now (see `repository.read_timeline_batch`), and an
        import-local index repeats across imports, so it cannot page a global
        stream. `source_key` is unique and already the ordering.

        ``position`` is this run's own 0-based numbering of what it read, and is
        what the group bounds are expressed in. It is assigned here because it
        belongs to the *run*: it is not stored anywhere, and two runs over a
        growing corpus legitimately number the same message differently.

        ``after_source_key`` is what makes an append an append. Passed the
        published boundary, this yields only what has not been grouped yet - so
        the million historical messages below it are never fetched, never
        decoded, never normalised and never offered to the grouper. Passed
        ``None``, it yields the whole stream, which is the rebuild.
        """
        after: int | None = after_source_key if after_source_key else None
        position = 0
        while True:
            rows = repository.read_timeline_batch(
                session,
                after_source_key=after,
                batch_size=self._batch_size,
            )
            if not rows:
                return
            for row in rows:
                # No "missing timestamp" guard any more, and its absence is the
                # point rather than an omission. The guard existed because
                # `message_timestamp` was a nullable column, so a row with no
                # instant was representable and had to be refused before it
                # could be assigned to whichever conversation happened to be
                # open. The instant is now the high bits of `source_key`, which
                # is NOT NULL and is the row's identity, so the state the guard
                # defended against cannot be constructed - see migration 0027.
                yield repository.to_correlation_message(row, source_import_id, position)
                position += 1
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
        scope: set[int] | None = None,
    ) -> None:
        """Bring stored links into agreement with the computed projection.

        Both directions matter. Links this run justifies are created or
        updated; links a *previous* run justified and this one does not have
        their signals removed, and disappear entirely if nothing else is left
        holding them up.

        **Scoped, on the append path.** ``scope`` is the set of canonical
        messages this run actually reconsidered. A link belongs to a canonical
        message, and a message in no recomputed conversation cannot have had its
        justification changed by messages that arrived afterwards - so its links
        are neither compared nor touched. Without the scope an append would diff
        every link in the database against a projection covering only the last
        few hundred messages, and delete the rest: a global comparison is only
        correct for a global recomputation.

        ``scope=None`` is that global recomputation, and is what a rebuild
        passes.
        """
        owned = {
            (link.whatsapp_message_id, link.source_record_id): link
            for link in (
                repository.load_owned_links(session)
                if scope is None
                else repository.load_owned_links_for_messages(session, sorted(scope))
            )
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
    "REASON_SOURCE_RECORD_MISSING",
    "CorrelationOutcome",
    "WhatsAppCorrelationService",
]
