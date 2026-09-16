"""Deterministic temporal grouping of the canonical conversation.

A conversation here is a *burst*: messages separated by less silence than the
configured gap. That is the whole rule. No topic detection, no sender
tracking, no AI - an operational thread on WhatsApp is a rapid exchange, and
the next exchange hours later is a different discussion.

Two properties this buys, both of which a smarter rule would cost:

* **Determinism.** The same messages and the same gap always produce the same
  groups, which is what makes a rebuild idempotent.
* **Explainability.** "These messages are one conversation because none of
  them is more than 30 minutes after the last" is a sentence an operator can
  check against the export.

Grouping is streaming: a group can be closed the moment a message arrives
that is too far away, so a large corpus never has to be held in memory.

**The stream is the whole corpus, not one import.** It was one import's
occurrences until Phase 17.1, which was the same thing back when every import
carried the entire export. Incremental ingestion made an import the *new*
messages only, so grouping one import would have produced a conversation
consisting of the last upload - see `repository.read_timeline_batch`. The
grouper itself did not have to change: it consumes an ordered stream and does
not care where the order came from. `source_import_id` is still carried, and
still means "the run that produced these groups".
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from app.services.whatsapp_correlation.types import (
    Conversation,
    CorrelationCounters,
    CorrelationMessage,
    GroupingConfig,
)


class ConversationGrouper:
    """Accumulates occurrences in source order and emits closed groups."""

    def __init__(self, source_import_id: int, config: GroupingConfig) -> None:
        self._source_import_id = source_import_id
        self._config = config
        self._current: list[CorrelationMessage] = []
        self._previous: CorrelationMessage | None = None
        self.timestamp_regressions = 0

    def add(self, message: CorrelationMessage) -> Conversation | None:
        """Offer the next occurrence. Returns a group if this one closed it."""
        if self._previous is None:
            self._current = [message]
            self._previous = message
            return None

        closed: Conversation | None = None
        if message.timestamp < self._previous.timestamp:
            # Occurrence order stays authoritative - nothing is reordered.
            # But the gap arithmetic is meaningless across a backwards step,
            # and treating a negative gap as "close enough" would silently
            # merge two exchanges that an export happened to interleave.
            self.timestamp_regressions += 1
            closed = self._close()
            self._current = [message]
        elif message.timestamp - self._previous.timestamp > self._config.gap:
            closed = self._close()
            self._current = [message]
        else:
            # Exactly at the threshold stays in the same conversation.
            self._current.append(message)

        self._previous = message
        return closed

    def finish(self) -> Conversation | None:
        """Close the group still open, if any."""
        closed = self._close()
        self._previous = None
        return closed

    def _close(self) -> Conversation | None:
        if not self._current:
            return None
        conversation = Conversation(
            source_import_id=self._source_import_id,
            grouping_version=self._config.grouping_version,
            effective_gap_seconds=self._config.gap_seconds,
            messages=tuple(self._current),
        )
        self._current = []
        return conversation


def group_messages(
    source_import_id: int,
    messages: Iterable[CorrelationMessage],
    config: GroupingConfig,
    counters: CorrelationCounters | None = None,
) -> Iterator[Conversation]:
    """Group an ordered stream of occurrences into conversations."""
    grouper = ConversationGrouper(source_import_id, config)
    for message in messages:
        closed = grouper.add(message)
        if closed is not None:
            yield closed
    final = grouper.finish()
    if final is not None:
        yield final
    if counters is not None:
        counters.timestamp_regressions += grouper.timestamp_regressions


__all__ = ["ConversationGrouper", "group_messages"]
