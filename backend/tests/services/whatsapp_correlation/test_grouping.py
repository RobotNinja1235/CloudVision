"""Conversation grouping, as pure values.

No database and no export file. Grouping is arithmetic over timestamps in a
fixed order, and everything worth pinning about it - where the boundary
falls, what equality does, what a backwards clock does - is visible here.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.services.whatsapp_correlation.grouping import ConversationGrouper, group_messages
from app.services.whatsapp_correlation.types import (
    GROUPING_VERSION,
    CorrelationCounters,
    CorrelationMessage,
    GroupingConfig,
)

IMPORT_ID = 7
GAP = GroupingConfig(gap=timedelta(minutes=30))


def message(index: int, minutes: float, *, message_id: int | None = None) -> CorrelationMessage:
    return CorrelationMessage(
        occurrence_id=1000 + index,
        source_import_id=IMPORT_ID,
        source_message_index=index,
        whatsapp_message_id=message_id if message_id is not None else 500 + index,
        timestamp=datetime(2026, 8, 13, 9, 0, tzinfo=UTC) + timedelta(minutes=minutes),
        kind="authored",
        body=f"message {index}",
        fingerprint_version="whatsapp-message-v1",
    )


def group(messages: list[CorrelationMessage], config: GroupingConfig = GAP):
    return list(group_messages(IMPORT_ID, messages, config))


class TestBoundaries:
    def test_a_short_silence_keeps_one_conversation(self) -> None:
        groups = group([message(0, 0), message(1, 5), message(2, 12)])

        assert len(groups) == 1
        assert [m.source_message_index for m in groups[0].messages] == [0, 1, 2]

    def test_a_long_silence_starts_a_new_conversation(self) -> None:
        groups = group([message(0, 0), message(1, 31)])

        assert len(groups) == 2
        assert [len(g.messages) for g in groups] == [1, 1]

    def test_exactly_at_the_threshold_stays_in_the_same_conversation(self) -> None:
        # The pinned equality case. `>` not `>=`: a message arriving exactly
        # at the gap is still part of the exchange, and flipping the operator
        # would silently re-cut every conversation in the database.
        groups = group([message(0, 0), message(1, 30)])

        assert len(groups) == 1
        assert len(groups[0].messages) == 2

    def test_one_second_past_the_threshold_splits(self) -> None:
        first = message(0, 0)
        second = message(1, 30)
        later = CorrelationMessage(
            **{
                **second.__dict__,
                "timestamp": second.timestamp + timedelta(seconds=1),
                "source_message_index": 1,
            }
        )

        assert len(group([first, later])) == 2

    def test_the_gap_is_measured_from_the_previous_message_not_the_start(self) -> None:
        # A slow but continuous conversation is one conversation, however
        # long it runs.
        groups = group([message(index, index * 25) for index in range(5)])

        assert len(groups) == 1
        assert len(groups[0].messages) == 5


class TestOrdering:
    def test_equal_timestamps_preserve_occurrence_order(self) -> None:
        # Minute precision means ties are ordinary. Occurrence order is the
        # only authority; sorting by timestamp would shuffle them.
        groups = group([message(0, 0), message(1, 0), message(2, 0)])

        assert [m.source_message_index for m in groups[0].messages] == [0, 1, 2]

    def test_a_backwards_timestamp_keeps_source_order_and_is_counted(self) -> None:
        counters = CorrelationCounters()
        timeline = [message(0, 0), message(1, 5), message(2, -60)]
        groups = list(group_messages(IMPORT_ID, timeline, GAP, counters))

        assert counters.timestamp_regressions == 1
        # Nothing was reordered: the regressing message keeps position 2.
        assert [m.source_message_index for g in groups for m in g.messages] == [0, 1, 2]

    def test_a_backwards_timestamp_starts_a_new_conversation(self) -> None:
        # A negative gap is never "close enough". Treating it as one would
        # merge two exchanges that the export happened to interleave.
        groups = group([message(0, 0), message(1, 5), message(2, -60)])

        assert len(groups) == 2
        assert [len(g.messages) for g in groups] == [2, 1]


class TestIdentity:
    def test_the_key_carries_every_input_that_can_change_the_result(self) -> None:
        conversation = group([message(4, 0), message(5, 1)])[0]

        assert conversation.key == f"import={IMPORT_ID}|{GROUPING_VERSION}|gap=1800|start=4"

    def test_a_different_gap_is_a_different_identity(self) -> None:
        messages = [message(0, 0), message(1, 10)]
        wide = group(messages, GroupingConfig(gap=timedelta(minutes=30)))[0]
        narrow = group(messages, GroupingConfig(gap=timedelta(minutes=5)))[0]

        assert wide.key != narrow.key

    def test_a_different_algorithm_version_is_a_different_identity(self) -> None:
        messages = [message(0, 0)]
        current = group(messages)[0]
        future = group(messages, GroupingConfig(gap=timedelta(minutes=30), grouping_version="v2"))[
            0
        ]

        assert current.key != future.key

    def test_the_span_is_the_first_and_last_positions(self) -> None:
        conversation = group([message(3, 0), message(4, 1), message(5, 2)])[0]

        assert (conversation.start_index, conversation.end_index) == (3, 5)
        assert conversation.started_at < conversation.ended_at

    def test_the_end_is_the_last_occurrence_not_the_latest_timestamp(self) -> None:
        # Occurrence order stays authoritative even where it disagrees with
        # the clock; quietly repairing that would hide the regression.
        conversation = group([message(0, 0), message(1, 10), message(2, 5)])[0]

        assert conversation.ended_at == conversation.messages[-1].timestamp


class TestStreaming:
    def test_a_group_closes_as_soon_as_it_is_known_to_be_complete(self) -> None:
        # Streaming is what keeps a large export off the heap.
        grouper = ConversationGrouper(IMPORT_ID, GAP)

        assert grouper.add(message(0, 0)) is None
        assert grouper.add(message(1, 5)) is None
        closed = grouper.add(message(2, 100))

        assert closed is not None
        assert len(closed.messages) == 2

    def test_an_empty_stream_produces_nothing(self) -> None:
        assert group([]) == []

    def test_finishing_twice_does_not_repeat_the_last_group(self) -> None:
        grouper = ConversationGrouper(IMPORT_ID, GAP)
        grouper.add(message(0, 0))

        assert grouper.finish() is not None
        assert grouper.finish() is None
