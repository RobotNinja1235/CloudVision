"""The compact identity of one WhatsApp message, and the ingestion watermark.

One ``BIGINT`` does the work six different columns used to do.

    source_key = (epoch_seconds << ORDINAL_BITS) | ordinal

``epoch_seconds`` is the message's own timestamp in UTC. ``ordinal`` is its
position among the messages that share that exact second, in the order the
export lists them.

**Why this replaces the SHA-256 fingerprint.** The old identity was a 64
character hex string, stored per message and indexed. At the million-message
scale this system is now designed for that is roughly 64 MB of text before the
index; the same identity here is 8 MB of integers, ordered, and directly
comparable. Measured on the live corpus: `avg(length(fingerprint)) = 64`.

**Why it can replace ``message_timestamp``.** The parser builds
``datetime(year, month, day, hour, minute, second)`` and never constructs a
microsecond, so second resolution is lossless *by construction* rather than by
luck - verified against the live corpus, where zero rows carry a fractional
second. The timestamp is therefore not lost when the column goes: it is the
high bits of the key, and :func:`occurred_at` decodes it exactly.

**Why it makes the same-second boundary safe.** A watermark of "the last
timestamp I accepted" cannot distinguish two messages inside one second, so
`timestamp > watermark` silently drops the second of them. Because the ordinal
lives *inside* the key, `source_key > watermark` is exact: the boundary falls
between two messages, never through a group of them.

**Why the ordinal is stable.** Exports are append-dominant: a successor repeats
the same historical lines in the same order, so a message's position within its
second does not move. A historical *deletion* would shift the ordinals after it
- an accepted trade-off, deliberately, because rescanning a million historical
messages on every upload to defend against a rare edit is the cost this design
exists to avoid.

``ORDINAL_BITS = 20`` allows 1,048,575 messages inside a single second. The live
corpus's busiest second holds two. The bound is generous on purpose: overflowing
it would corrupt ordering, so there is no reason to be clever about it.
"""

from __future__ import annotations

from datetime import UTC, datetime

#: Bits reserved for the within-second ordinal.
ORDINAL_BITS = 20

#: The largest ordinal one second can carry.
MAX_ORDINAL = (1 << ORDINAL_BITS) - 1

#: A watermark meaning "nothing has ever been accepted".
#:
#: Zero rather than None so comparisons need no special case: every real key is
#: positive, because epoch second 0 with ordinal 0 is 1970 and no WhatsApp
#: export predates that.
EMPTY_WATERMARK = 0


class SourceKeyError(ValueError):
    """A message could not be given a compact identity."""


class NonMonotonicTimestampError(SourceKeyError):
    """The export's timestamps went backwards, so identity is not well defined.

    Raised with the two instants and the position, because an operator's first
    question is always "where in the file" and the second is "by how much".
    """

    def __init__(self, *, previous: datetime, current: datetime, position: int) -> None:
        self.previous = previous
        self.current = current
        self.position = position
        super().__init__(
            f"the export's timestamps go backwards at message {position}: "
            f"{current.isoformat()} follows {previous.isoformat()}. A message's "
            "identity is its second plus its position within that second, so a "
            "step backwards would restart the within-second numbering and give a "
            "new message the identity of one already stored. The export is "
            "rejected rather than ingested under a colliding identity."
        )


def encode(moment: datetime, ordinal: int) -> int:
    """Build the key for a message at ``moment``, ``ordinal`` within its second.

    A naive datetime is refused rather than assumed to be UTC. The parser always
    attaches the configured zone, so a naive value here means a caller skipped
    it - and guessing would shift an entire conversation by the offset.
    """
    if moment.tzinfo is None:
        raise SourceKeyError(
            "a WhatsApp timestamp must carry a timezone before it becomes an "
            "identity; a naive value would be interpreted differently on two machines"
        )
    if ordinal < 0 or ordinal > MAX_ORDINAL:
        raise SourceKeyError(
            f"ordinal {ordinal} is outside 0..{MAX_ORDINAL}; more than "
            f"{MAX_ORDINAL + 1} messages in one second would corrupt ordering"
        )

    seconds = int(moment.astimezone(UTC).timestamp())
    if seconds < 0:
        raise SourceKeyError("a WhatsApp export cannot predate 1970")
    return (seconds << ORDINAL_BITS) | ordinal


def epoch_seconds(key: int) -> int:
    """The whole second this key belongs to."""
    return key >> ORDINAL_BITS


def ordinal(key: int) -> int:
    """This message's position among those sharing its second."""
    return key & MAX_ORDINAL


def occurred_at(key: int) -> datetime:
    """The message's own timestamp, in UTC.

    Exact, not approximate: the parser never produced a sub-second component,
    so nothing was rounded away on the way in.
    """
    return datetime.fromtimestamp(epoch_seconds(key), tz=UTC)


# `second_floor(key)` was here - the smallest key inside a key's second. It
# existed for "re-read everything in the second the watermark stopped in", a
# window that a boundary re-read was thought to need. It does not: the ordinal
# is positional and deterministic, so the boundary falls exactly between two
# messages and there is no ambiguous second to widen back out to.


class OrdinalAssigner:
    """Assigns stable within-second ordinals to a stream of messages.

    Stateful across one pass, and deliberately tiny: it remembers only the
    current second and the count inside it, so streaming a million-message
    export costs two integers rather than a dictionary of every timestamp seen.

    Messages must arrive in the order the export lists them, which is the order
    the parser yields them. **Every pass starts from the beginning of the file**,
    including a pass that will skip most of what it reads: the ordinal is the
    message's position within its second *in the export*, so the same file
    always yields the same keys. That determinism is what the watermark
    comparison and the canonical upsert both rest on.

    **Source order must be non-decreasing, and that is now enforced.** The
    ordinal restarts whenever the second changes, which quietly assumed that a
    second, once left, is never returned to. An independent review supplied the
    counter-example: ``T``, ``T+1``, ``T`` numbered the first and third messages
    ordinal 0 of the same second, so two different messages received one
    identity - the upsert would treat the later as a repeat of the earlier, the
    watermark would skip it for ever, and the conversation would silently lose a
    line.

    The alternatives were to make the ordinal cumulative per second (which needs
    a dictionary of every second seen, defeating the streaming design and still
    breaking determinism across runs), or to mint a surrogate identity (which
    would destroy the ordering the watermark depends on). Neither is acceptable,
    so the contract is stated instead: an export whose timestamps go backwards
    is not a well-ordered source and is refused. Nothing is ingested under a
    colliding identity, and the operator is told exactly where the file steps
    back.
    """

    __slots__ = ("_second", "_next", "_position", "_previous")

    def __init__(self) -> None:
        # Always from the start of the file. See the note below where
        # `resuming_after` used to be: a cumulative export replays from the
        # beginning, so numbering must too, or the same message gets two keys.
        self._second: int | None = None
        self._next = 0
        self._position = 0
        self._previous: datetime | None = None

    def assign(self, moment: datetime) -> int:
        """The key for the next message at ``moment``.

        Raises :class:`NonMonotonicTimestampError` if ``moment`` is earlier than
        the previous message's.
        """
        if moment.tzinfo is None:
            raise SourceKeyError("a WhatsApp timestamp must carry a timezone")
        seconds = int(moment.astimezone(UTC).timestamp())
        self._position += 1

        if self._second is not None and seconds < self._second:
            raise NonMonotonicTimestampError(
                previous=self._previous if self._previous is not None else moment,
                current=moment,
                position=self._position,
            )

        if seconds != self._second:
            self._second = seconds
            self._next = 0
        key = encode(moment, self._next)
        self._next += 1
        self._previous = moment
        return key

    # `resuming_after(watermark)` was here, and it was wrong for the only
    # stream that exists. It built an assigner that continued numbering after
    # the watermark's ordinal, on the reasoning that the tail of one export and
    # the head of the next can share a second and the new messages must not
    # restart the numbering.
    #
    # That reasoning holds for a stream of *new* messages. A WhatsApp export is
    # not one: it is cumulative, and always replays the conversation from the
    # beginning. So the first message the reader sees in the watermark's second
    # is the message already stored under ordinal 0 - and resuming at ordinal 1
    # gave that same message a brand new key. It was therefore *above* the
    # watermark, so the skip never fired, and it was stored a second time.
    #
    # The ordinal is positional instead: the Nth message of that second as the
    # file lists them, counted from the start of the file every time. That makes
    # a message's key a pure function of the export's own content and order, so
    # two runs over the same file agree exactly - which is what lets the
    # watermark comparison decide "already held" and the upsert reuse the row.


__all__ = [
    "EMPTY_WATERMARK",
    "MAX_ORDINAL",
    "ORDINAL_BITS",
    "NonMonotonicTimestampError",
    "OrdinalAssigner",
    "SourceKeyError",
    "encode",
    "epoch_seconds",
    "occurred_at",
    "ordinal",
]
