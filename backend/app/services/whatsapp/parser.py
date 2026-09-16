"""Streaming parser for exported WhatsApp chat history.

One logical message may span many physical lines, so the parser holds exactly
one in-progress message and emits it when the next header arrives or the file
ends. Nothing accumulates: a 200 MB export costs the same memory as a 2 KB
one.

Two decisions are worth stating plainly because both could reasonably have
gone the other way:

**Header formats are explicit strategies, not one clever regex.** Four
supported shapes, each with its own pattern and its own test. A single
permissive expression would match things it should reject, and would be
impossible to reason about when a real export failed to parse.

**Date order is configuration, never inference.** ``05/06/2026`` is the fifth
of June or the sixth of May depending on who exported it, and no amount of
scanning the file makes that knowable with certainty. Guessing would silently
shift a whole conversation by months.

One limitation is inherent to the format and is documented rather than
papered over: a system event containing ``": "`` cannot be told apart from an
authored message. See :func:`split_payload`.

``kind`` records **which grammar parsed the line**, not who wrote it.
``authored`` means "this matched the sender-and-body shape"; it is not a claim
that the sender string has been resolved to a person. Identity resolution is
Phase 09's job and must stay conservative.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from app.services.whatsapp.types import (
    ParseDiagnostic,
    ParsedWhatsAppMessage,
    ParseStats,
    WhatsAppMessageKind,
)

#: Separator between sender and body in an authored message. WhatsApp always
#: writes the colon *and* a space, which is what lets a body containing
#: "12:30" or "ratio 3:1" survive: the split is on the first ": ", and the
#: sender candidate is then sanity-checked below.
SENDER_DELIMITER = ": "

#: Longest plausible sender. A group event like
#: "Security policy changed: only admins can edit" would otherwise be read as
#: a person called "Security policy changed". Real display names are short;
#: sentences are not.
MAX_SENDER_CHARS = 80

#: Narrow no-break space and LTR/RTL marks. WhatsApp inserts these around
#: timestamps on some platforms, and they would otherwise break the patterns
#: and corrupt sender text.
INVISIBLE = "‎‏‪‫‬  "

REASON_MALFORMED_HEADER = "malformed_header"
REASON_ORPHAN_LINE = "orphan_line"
REASON_UNSUPPORTED_TIMESTAMP = "unsupported_timestamped_line"


@dataclass(frozen=True)
class HeaderPattern:
    """One supported export header shape."""

    name: str
    pattern: re.Pattern[str]


#: Date and time groups are captured separately so date order stays a
#: configuration decision rather than something baked into the pattern.
_DATE = r"(?P<date>\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4})"
_TIME = r"(?P<time>\d{1,2}:\d{2}(?::\d{2})?(?:\s*[APap]\.?[Mm]\.?)?)"

HEADER_PATTERNS: tuple[HeaderPattern, ...] = (
    HeaderPattern(
        # [13/08/2026, 09:14:22] Alice: Message
        "bracketed",
        re.compile(rf"^\[\s*{_DATE}\s*,\s*{_TIME}\s*\]\s*(?P<payload>.*)$"),
    ),
    HeaderPattern(
        # 13/08/2026, 09:14 - Alice: Message
        "unbracketed",
        re.compile(rf"^{_DATE}\s*,\s*{_TIME}\s+-\s+(?P<payload>.*)$"),
    ),
)

#: Looks like a header but matches no supported pattern. Used to refuse to
#: append such a line to the previous message, which would silently graft one
#: person's words onto another's.
TIMESTAMP_LIKE = re.compile(r"^\s*\[?\s*\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}\s*,")

DATE_ORDERS: tuple[str, ...] = ("DMY", "MDY", "YMD")


#: What WhatsApp appends to a message that was edited after it was sent.
#:
#: Matched with the invisible direction marks that surround it in a real
#: export, and anchored to the end because that is where the client puts it -
#: a message whose *text* mentions the phrase is not an edited message.
EDITED_MARKER = re.compile(
    r"[\u200e\u200f\u202a-\u202e\s]*<This message was edited>[\u200e\u200f\s]*$"
)

#: The export's own attribution line for an official NOC update.
#:
#: Textual, and deliberately so - see :attr:`ParsedWhatsAppMessage.noc_origin`.
#: Anchored to the start: quoting the phrase mid-message is somebody talking
#: about the NOC, not the NOC talking.
NOC_MARKER = re.compile(r"^[\u200e\u200f\s]*צוות\s+NOC\s+כתבו\s*:")


def strip_invisibles(value: str) -> str:
    return value.translate({ord(char): None for char in INVISIBLE}).strip()


def strip_edited_marker(body: str) -> tuple[str, bool]:
    """Remove the export's edit marker. Returns the body and whether it was there.

    Only the marker goes. The message keeps every character somebody actually
    typed, including trailing whitespace inside the text, because the
    stored body is built from this and over-cleaning it merges distinct
    messages forever.
    """
    cleaned = EDITED_MARKER.sub("", body)
    return (cleaned, True) if cleaned != body else (body, False)


def has_noc_marker(body: str) -> bool:
    """Whether the body opens with the NOC attribution line."""
    return NOC_MARKER.search(body) is not None


def parse_date_parts(raw_date: str, date_order: str) -> tuple[int, int, int]:
    """Split a date under the configured order. Never inferred."""
    parts = re.split(r"[/.\-]", raw_date)
    if len(parts) != 3:
        raise ValueError("date does not have three components")
    numbers = [int(part) for part in parts]

    if date_order == "DMY":
        day, month, year = numbers
    elif date_order == "MDY":
        month, day, year = numbers
    elif date_order == "YMD":
        year, month, day = numbers
    else:
        raise ValueError(f"unsupported date order {date_order!r}")

    if year < 100:
        # A two-digit year in an operational export is this century. Stated
        # rather than guessed at read time.
        year += 2000
    return year, month, day


def parse_time_parts(raw_time: str) -> tuple[int, int, int]:
    """Hour, minute, second. Absent seconds are 00, never invented."""
    cleaned = raw_time.strip().lower().replace(".", "")
    meridiem: str | None = None
    if cleaned.endswith(("am", "pm")):
        meridiem = cleaned[-2:]
        cleaned = cleaned[:-2].strip()

    pieces = cleaned.split(":")
    if len(pieces) not in (2, 3):
        raise ValueError("time does not have two or three components")
    hour, minute = int(pieces[0]), int(pieces[1])
    second = int(pieces[2]) if len(pieces) == 3 else 0

    if meridiem == "pm" and hour != 12:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0
    return hour, minute, second


def split_payload(payload: str) -> tuple[str | None, str]:
    """Separate an authored sender from the body.

    Returns ``(None, payload)`` for anything that does not look like a person
    speaking. A system event gets no sender rather than a fabricated one:
    inventing ``System`` would put a non-existent participant into every
    per-sender statistic.

    **Known limitation of the export format.** A system event that contains
    ``": "`` is structurally identical to an authored message::

        Security policy changed: only admins can edit   ->  sender="Security policy changed"
        Dana Levi: only admins can edit                 ->  sender="Dana Levi"

    The text export carries no marker distinguishing the two, so no amount of
    parsing resolves it. The only defence that does not involve guessing at
    language is the length bound below, which catches sentence-shaped
    "senders" while leaving short ones ambiguous.

    This is deliberately *not* patched with a keyword or language heuristic:
    an English-and-Hebrew rule list would misfire on real names, would need
    maintaining forever, and would turn a visible limitation into an
    invisible one. The behaviour is deterministic and pinned by a regression
    test, and Phase 09 is told to treat ``kind=authored`` as "parsed with the
    authored grammar", never as verified person identity.
    """
    delimiter = payload.find(SENDER_DELIMITER)
    if delimiter == -1:
        return None, payload

    candidate = payload[:delimiter].strip()
    if not candidate or len(candidate) > MAX_SENDER_CHARS or "\n" in candidate:
        return None, payload
    return candidate, payload[delimiter + len(SENDER_DELIMITER) :]


class WhatsAppExportParser:
    """Turns physical lines into logical messages, one at a time."""

    def __init__(self, *, date_order: str = "DMY", timezone: str = "UTC") -> None:
        if date_order not in DATE_ORDERS:
            raise ValueError(
                f"unsupported WhatsApp date order {date_order!r}; expected one of "
                f"{', '.join(DATE_ORDERS)}"
            )
        self._date_order = date_order
        self._zone = ZoneInfo(timezone)
        self.stats = ParseStats()

    @property
    def timezone(self) -> ZoneInfo:
        return self._zone

    def match_header(self, line: str) -> tuple[str, str, str] | None:
        """Return ``(raw_date, raw_time, payload)`` for a supported header."""
        candidate = strip_invisibles(line)
        for header in HEADER_PATTERNS:
            match = header.pattern.match(candidate)
            if match:
                return match.group("date"), match.group("time"), match.group("payload")
        return None

    def to_timestamp(self, raw_date: str, raw_time: str) -> datetime:
        """Build an aware datetime in the configured export timezone.

        The export writes local wall-clock time with no offset. Attaching the
        *machine's* timezone would make the same file import differently on a
        developer laptop and on the server, so the zone is configuration.
        """
        year, month, day = parse_date_parts(raw_date, self._date_order)
        hour, minute, second = parse_time_parts(raw_time)
        return datetime(year, month, day, hour, minute, second, tzinfo=self._zone)

    def parse(self, lines: Iterable[str]) -> Iterator[ParsedWhatsAppMessage]:
        """Stream logical messages.

        Only one in-progress message is held. A new valid header emits the
        previous one; EOF emits the last.
        """
        pending: _Pending | None = None
        index = 0

        for line_number, raw_line in enumerate(lines, start=1):
            self.stats.physical_lines += 1
            line = raw_line.rstrip("\n").rstrip("\r")

            header = self.match_header(line)
            if header is not None:
                raw_date, raw_time, payload = header
                try:
                    timestamp = self.to_timestamp(raw_date, raw_time)
                except ValueError:
                    # Matched the shape but is not a real date or time -
                    # 32/13/2026, say. Deliberately not appended to the
                    # previous message: that would graft a broken header into
                    # somebody else's words.
                    self.stats.malformed_headers += 1
                    self.stats.record(
                        ParseDiagnostic(line_number, REASON_MALFORMED_HEADER, "invalid date/time")
                    )
                    continue

                if pending is not None:
                    yield pending.finish(index)
                    index += 1
                    self._count(pending)

                sender, body = split_payload(payload)
                pending = _Pending(
                    line_start=line_number,
                    line_end=line_number,
                    timestamp_raw=f"{raw_date}, {raw_time}",
                    timestamp=timestamp,
                    sender_raw=sender,
                    body_lines=[body],
                )
                continue

            if TIMESTAMP_LIKE.match(line):
                # Timestamp-shaped but unsupported by any pattern. Counted and
                # dropped rather than treated as a continuation.
                self.stats.malformed_headers += 1
                self.stats.record(
                    ParseDiagnostic(
                        line_number, REASON_UNSUPPORTED_TIMESTAMP, "timestamp-like header"
                    )
                )
                continue

            if pending is None:
                # Text before the first recognised message. No previous
                # message exists, and fabricating one would attribute it to
                # nobody in particular.
                self.stats.orphan_lines += 1
                self.stats.record(ParseDiagnostic(line_number, REASON_ORPHAN_LINE))
                continue

            pending.body_lines.append(line)
            pending.line_end = line_number

        if pending is not None:
            yield pending.finish(index)
            self._count(pending)

    def _count(self, pending: _Pending) -> None:
        self.stats.logical_messages += 1
        if pending.sender_raw is None:
            self.stats.system_events += 1
        else:
            self.stats.authored_messages += 1


@dataclass
class _Pending:
    """The single in-progress message. Bounded parser state."""

    line_start: int
    line_end: int
    timestamp_raw: str
    timestamp: datetime
    sender_raw: str | None
    body_lines: list[str]

    def finish(self, index: int) -> ParsedWhatsAppMessage:
        kind = (
            WhatsAppMessageKind.SYSTEM if self.sender_raw is None else WhatsAppMessageKind.AUTHORED
        )
        # Embedded newlines are preserved: a multi-step handover note is one
        # message, and flattening it would destroy its structure.
        body = "\n".join(self.body_lines)
        body, edited = strip_edited_marker(body)
        return ParsedWhatsAppMessage(
            source_message_index=index,
            source_line_start=self.line_start,
            source_line_end=self.line_end,
            timestamp_raw=self.timestamp_raw,
            timestamp=self.timestamp,
            kind=kind,
            sender_raw=self.sender_raw,
            body=body,
            edited=edited,
            noc_origin=has_noc_marker(body),
        )


__all__ = [
    "DATE_ORDERS",
    "HEADER_PATTERNS",
    "MAX_SENDER_CHARS",
    "REASON_MALFORMED_HEADER",
    "REASON_ORPHAN_LINE",
    "REASON_UNSUPPORTED_TIMESTAMP",
    "SENDER_DELIMITER",
    "WhatsAppExportParser",
    "parse_date_parts",
    "parse_time_parts",
    "split_payload",
    "strip_invisibles",
    "strip_edited_marker",
    "has_noc_marker",
    "EDITED_MARKER",
    "NOC_MARKER",
]
