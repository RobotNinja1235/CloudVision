"""The compact identity, and the boundary rule that makes it safe.

The property that matters most: a watermark comparison must never fall *through*
a group of messages sharing one second. A timestamp-only watermark does exactly
that - `timestamp > watermark` drops the second message of any pair written in
the same second - which is why the ordinal lives inside the key.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.services.whatsapp.source_key import (
    EMPTY_WATERMARK,
    MAX_ORDINAL,
    ORDINAL_BITS,
    NonMonotonicTimestampError,
    OrdinalAssigner,
    SourceKeyError,
    encode,
    epoch_seconds,
    occurred_at,
    ordinal,
)

JERUSALEM = ZoneInfo("Asia/Jerusalem")
AT = datetime(2026, 9, 8, 13, 58, 29, tzinfo=JERUSALEM)


class TestTheKeyRoundTrips:
    def test_the_timestamp_survives_exactly(self) -> None:
        key = encode(AT, 0)
        assert occurred_at(key) == AT.astimezone(UTC)

    def test_the_ordinal_survives(self) -> None:
        assert ordinal(encode(AT, 7)) == 7

    def test_a_whole_second_is_recoverable(self) -> None:
        assert epoch_seconds(encode(AT, 3)) == int(AT.timestamp())

    def test_the_zone_does_not_change_the_key(self) -> None:
        """The same instant is the same message, however it is spelled."""
        assert encode(AT, 0) == encode(AT.astimezone(UTC), 0)

    def test_every_real_key_is_above_the_empty_watermark(self) -> None:
        """Why the watermark can be 0 rather than None, with no special case."""
        assert encode(AT, 0) > EMPTY_WATERMARK

    def test_the_smallest_key_in_a_second_is_its_ordinal_zero(self) -> None:
        """What `second_floor` computed, asserted on the encoding directly.

        The helper is gone: it existed for a "re-read the whole second the
        watermark stopped in" window, and a positional ordinal makes the
        boundary exact, so there is no ambiguous second to widen back out to.
        """
        assert encode(AT, 0) < encode(AT, 9) < encode(AT + timedelta(seconds=1), 0)


class TestOrderingIsChronological:
    def test_a_later_second_sorts_after(self) -> None:
        assert encode(AT + timedelta(seconds=1), 0) > encode(AT, MAX_ORDINAL)

    def test_a_later_ordinal_sorts_after_within_a_second(self) -> None:
        assert encode(AT, 1) > encode(AT, 0)

    def test_sorting_keys_sorts_messages(self) -> None:
        keys = [encode(AT, 2), encode(AT + timedelta(seconds=5), 0), encode(AT, 0)]
        assert sorted(keys) == [encode(AT, 0), encode(AT, 2), encode(AT + timedelta(seconds=5), 0)]


class TestTheSameSecondBoundary:
    """R01/§6: the reason an ordinal is inside the key at all."""

    def test_a_timestamp_only_watermark_would_skip_the_second_message(self) -> None:
        """The defect this design prevents, stated as arithmetic.

        Two messages in one second. A timestamp watermark set to that second
        excludes both under `>`, or re-reads both under `>=`. Neither is right.
        """
        first, second = encode(AT, 0), encode(AT, 1)
        timestamp_watermark = int(AT.timestamp())

        # A timestamp comparison cannot separate them: they have one timestamp.
        assert epoch_seconds(first) == epoch_seconds(second) == timestamp_watermark

        # The key comparison can.
        assert first < second
        assert second > first

    def test_the_boundary_falls_between_two_messages_in_one_second(self) -> None:
        keys = [encode(AT, index) for index in range(4)]
        watermark = keys[1]

        newer = [key for key in keys if key > watermark]

        assert newer == [keys[2], keys[3]], "a same-second message was skipped or repeated"

    def test_nothing_is_lost_when_the_watermark_is_the_last_of_its_second(self) -> None:
        keys = [encode(AT, index) for index in range(3)]
        later = encode(AT + timedelta(seconds=1), 0)

        newer = [key for key in [*keys, later] if key > keys[-1]]

        assert newer == [later]


class TestTheAssigner:
    def test_it_numbers_within_a_second(self) -> None:
        assigner = OrdinalAssigner()
        keys = [assigner.assign(AT) for _ in range(3)]
        assert [ordinal(key) for key in keys] == [0, 1, 2]

    def test_it_restarts_on_a_new_second(self) -> None:
        assigner = OrdinalAssigner()
        assigner.assign(AT)
        assigner.assign(AT)
        later = assigner.assign(AT + timedelta(seconds=1))
        assert ordinal(later) == 0

    def test_it_is_bounded_memory(self) -> None:
        """A handful of scalars, not a map of every timestamp in the export.

        `_position` and `_previous` were added with the source-order rule: an
        export whose timestamps go backwards is refused, and the refusal names
        the position and the instant it stepped back from. Both are single
        values, so the guarantee this test exists for - that streaming a
        million-message export costs constant memory - is unchanged.
        """
        assert set(OrdinalAssigner.__slots__) == {"_second", "_next", "_position", "_previous"}

    def test_the_same_export_read_twice_yields_the_same_keys(self) -> None:
        """The property everything else rests on.

        The watermark decides "already held" by comparing keys, and the
        canonical upsert reuses a row by matching one. Both are only correct if
        reading a file a second time produces the keys it produced the first
        time - so the ordinal is the message's position within its second *in
        the export*, counted from the start of the file every time.

        This replaces four tests of `OrdinalAssigner.resuming_after`, which
        started numbering after a watermark's ordinal. That was wrong for the
        only stream there is: a WhatsApp export is cumulative and always replays
        from the beginning, so the first message in the watermark's second is
        one already stored - and resuming at the next ordinal gave it a second,
        higher key, which the skip then failed to recognise and the upsert
        stored again.

        The export used here is non-decreasing, which is now a requirement
        rather than an assumption - see `TestSourceOrder`.
        """
        export = [
            AT,
            AT,
            AT + timedelta(seconds=1),
            AT + timedelta(seconds=1),
            AT + timedelta(seconds=2),
        ]

        first = [OrdinalAssigner().assign(moment) for moment in export[:1]]
        one, two = OrdinalAssigner(), OrdinalAssigner()

        assert [one.assign(moment) for moment in export] == [
            two.assign(moment) for moment in export
        ]
        assert first  # the single-message pass agrees with the first of the run
        assert first[0] == OrdinalAssigner().assign(export[0])

    def test_a_later_message_in_a_shared_second_is_above_an_earlier_one(self) -> None:
        """So a watermark can fall *between* two messages of one second."""
        assigner = OrdinalAssigner()
        first = assigner.assign(AT)
        second = assigner.assign(AT)

        assert second > first
        assert epoch_seconds(first) == epoch_seconds(second)


class TestRefusals:
    def test_a_naive_timestamp_is_refused(self) -> None:
        with pytest.raises(SourceKeyError):
            encode(datetime(2026, 9, 8, 13, 58, 29), 0)

    def test_a_naive_timestamp_is_refused_by_the_assigner(self) -> None:
        with pytest.raises(SourceKeyError):
            OrdinalAssigner().assign(datetime(2026, 9, 8, 13, 58, 29))

    @pytest.mark.parametrize("bad", [-1, MAX_ORDINAL + 1])
    def test_an_out_of_range_ordinal_is_refused(self, bad: int) -> None:
        with pytest.raises(SourceKeyError):
            encode(AT, bad)

    def test_a_pre_epoch_timestamp_is_refused(self) -> None:
        with pytest.raises(SourceKeyError):
            encode(datetime(1969, 1, 1, tzinfo=UTC), 0)


class TestSourceOrder:
    """F07: an export whose timestamps go backwards is not a well-ordered source.

    The ordinal restarts whenever the second changes, which silently assumed a
    second is never returned to. An independent review supplied the
    counter-example - `T`, `T+1`, `T` - and the first and third messages were
    assigned ordinal 0 of the same second: **one identity for two different
    messages**. The upsert would have treated the later as a repeat of the
    earlier, the watermark would have skipped it for ever, and a line of the
    conversation would have been lost without any error anywhere.
    """

    def test_the_exact_reproduction_is_refused(self) -> None:
        assigner = OrdinalAssigner()
        assigner.assign(AT)
        assigner.assign(AT + timedelta(seconds=1))

        with pytest.raises(NonMonotonicTimestampError):
            assigner.assign(AT)

    def test_the_refusal_names_where_the_file_steps_back(self) -> None:
        """An operator's first question is "where", and the second is "by how much"."""
        assigner = OrdinalAssigner()
        assigner.assign(AT)
        assigner.assign(AT + timedelta(seconds=1))

        with pytest.raises(NonMonotonicTimestampError) as caught:
            assigner.assign(AT)

        assert caught.value.position == 3
        assert caught.value.previous == AT + timedelta(seconds=1)
        assert caught.value.current == AT

    def test_no_colliding_key_is_ever_produced(self) -> None:
        """The property the refusal exists to guarantee."""
        assigner = OrdinalAssigner()
        keys = [assigner.assign(AT), assigner.assign(AT + timedelta(seconds=1))]

        with pytest.raises(NonMonotonicTimestampError):
            keys.append(assigner.assign(AT))

        assert len(set(keys)) == len(keys)

    def test_equal_timestamps_are_not_a_regression(self) -> None:
        """Several messages in one second is ordinary, and stays ordinary."""
        assigner = OrdinalAssigner()
        keys = [assigner.assign(AT) for _ in range(3)]

        assert [ordinal(key) for key in keys] == [0, 1, 2]

    def test_a_non_decreasing_export_is_accepted_whole(self) -> None:
        assigner = OrdinalAssigner()
        moments = [AT, AT, AT + timedelta(seconds=1), AT + timedelta(minutes=5)]

        keys = [assigner.assign(moment) for moment in moments]

        assert keys == sorted(keys)
        assert len(set(keys)) == len(keys)

    def test_a_refusal_is_a_source_key_error(self) -> None:
        """So every existing handler of the family catches it."""
        assert issubclass(NonMonotonicTimestampError, SourceKeyError)


class TestItFitsTheScaleItWasDesignedFor:
    def test_a_million_messages_per_second_fit(self) -> None:
        assert MAX_ORDINAL >= 1_000_000

    def test_keys_stay_inside_a_signed_bigint_for_centuries(self) -> None:
        far_future = datetime(2200, 1, 1, tzinfo=UTC)
        assert encode(far_future, MAX_ORDINAL) < 2**63 - 1

    def test_the_live_corpus_range_fits_comfortably(self) -> None:
        """Measured bounds from DEVELOPMENT, not an assumption."""
        assert encode(datetime(2026, 9, 8, 15, 20, 19, tzinfo=UTC), MAX_ORDINAL) < 2**63 - 1

    def test_the_ordinal_bits_are_what_the_encoding_assumes(self) -> None:
        assert MAX_ORDINAL == (1 << ORDINAL_BITS) - 1
