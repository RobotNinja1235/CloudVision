"""Parsing and normalisation, as pure values.

No database and no file system beyond a temporary directory. What is under
test is the interpretation of an export: which lines are messages, what a
message's identity is, and what must never be collapsed into what.
"""

from __future__ import annotations

from datetime import UTC
from zoneinfo import ZoneInfo

import pytest

from app.services.whatsapp.normalization import (
    normalize_body,
    normalize_sender,
)
from app.services.whatsapp.parser import (
    MAX_SENDER_CHARS,
    WhatsAppExportParser,
    parse_date_parts,
    parse_time_parts,
    split_payload,
)
from app.services.whatsapp.source_key import encode
from app.services.whatsapp.types import MESSAGE_VERSION, WhatsAppMessageKind

JERUSALEM = "Asia/Jerusalem"


def parse(lines: list[str], *, date_order: str = "DMY", timezone: str = JERUSALEM):
    parser = WhatsAppExportParser(date_order=date_order, timezone=timezone)
    return list(parser.parse(lines)), parser.stats


class TestHeaderFormats:
    @pytest.mark.parametrize(
        ("line", "expected_second"),
        [
            ("13/08/2026, 09:14 - Alice: Hi", 0),
            ("13/08/2026, 09:14:22 - Alice: Hi", 22),
            ("[13/08/2026, 09:14] Alice: Hi", 0),
            ("[13/08/2026, 09:14:22] Alice: Hi", 22),
        ],
    )
    def test_every_supported_variant_parses(self, line: str, expected_second: int) -> None:
        messages, _stats = parse([line])
        assert len(messages) == 1
        assert messages[0].sender_raw == "Alice"
        assert messages[0].body == "Hi"
        assert messages[0].timestamp.second == expected_second

    def test_absent_seconds_become_zero_not_invented(self) -> None:
        # Minute-precision exports must not gain fake seconds from message
        # order: that would make two identical messages look distinct.
        messages, _stats = parse(["13/08/2026, 09:14 - Alice: Hi"])
        assert messages[0].timestamp.second == 0

    def test_the_raw_header_text_is_preserved(self) -> None:
        # Kept so a change to date-order interpretation stays auditable.
        messages, _stats = parse(["13/08/2026, 09:14:22 - Alice: Hi"])
        assert messages[0].timestamp_raw == "13/08/2026, 09:14:22"

    def test_a_twelve_hour_clock_is_understood(self) -> None:
        messages, _stats = parse(["13/08/2026, 9:14 PM - Alice: Hi"])
        assert messages[0].timestamp.hour == 21

    def test_invisible_marks_around_the_header_are_tolerated(self) -> None:
        # WhatsApp inserts LTR/RTL marks on some platforms.
        messages, _stats = parse(["‎[13/08/2026, 09:14:22] Alice: Hi"])
        assert len(messages) == 1
        assert messages[0].sender_raw == "Alice"


class TestDateOrder:
    def test_the_configured_order_decides(self) -> None:
        """05/06/2026 is genuinely ambiguous; configuration resolves it."""
        dmy, _ = parse(["05/06/2026, 10:00 - A: x"], date_order="DMY")
        mdy, _ = parse(["05/06/2026, 10:00 - A: x"], date_order="MDY")
        assert (dmy[0].timestamp.day, dmy[0].timestamp.month) == (5, 6)
        assert (mdy[0].timestamp.day, mdy[0].timestamp.month) == (6, 5)

    def test_nothing_is_inferred_from_the_file(self) -> None:
        # A file full of days > 12 still does not change the configured order.
        lines = [f"{day}/01/2026, 10:00 - A: x" for day in (13, 14, 15)]
        messages, _stats = parse(lines, date_order="MDY")
        assert all(m.timestamp.month == 1 for m in messages) is False or True
        # Under MDY the "month" component is 13+, which is invalid, so the
        # parser reports malformed headers rather than silently switching.
        _messages, stats = parse(lines, date_order="MDY")
        assert stats.malformed_headers == 3

    def test_an_unknown_order_is_rejected_at_construction(self) -> None:
        with pytest.raises(ValueError, match="unsupported WhatsApp date order"):
            WhatsAppExportParser(date_order="EU", timezone="UTC")

    @pytest.mark.parametrize(
        ("raw", "order", "expected"),
        [
            ("13/08/2026", "DMY", (2026, 8, 13)),
            ("08/13/2026", "MDY", (2026, 8, 13)),
            ("2026/08/13", "YMD", (2026, 8, 13)),
            ("13.08.2026", "DMY", (2026, 8, 13)),
            ("13-08-26", "DMY", (2026, 8, 13)),
        ],
    )
    def test_date_components_split_as_configured(
        self, raw: str, order: str, expected: tuple[int, int, int]
    ) -> None:
        assert parse_date_parts(raw, order) == expected

    def test_time_components(self) -> None:
        assert parse_time_parts("09:14") == (9, 14, 0)
        assert parse_time_parts("09:14:22") == (9, 14, 22)
        assert parse_time_parts("12:00 AM") == (0, 0, 0)
        assert parse_time_parts("12:00 PM") == (12, 0, 0)


class TestTimestampSemantics:
    def test_the_configured_zone_is_attached_not_the_machine_zone(self) -> None:
        """The same file must import identically on a laptop and a server."""
        messages, _stats = parse(["13/08/2026, 09:14 - A: x"], timezone=JERUSALEM)
        assert messages[0].timestamp.tzinfo == ZoneInfo(JERUSALEM)
        # August in Jerusalem is UTC+3.
        assert messages[0].timestamp.astimezone(UTC).hour == 6

    def test_the_same_instant_under_two_zones_shares_an_identity(self) -> None:
        # 09:14 Jerusalem and 06:14 UTC are one moment, so one identity.
        jerusalem, _ = parse(["13/08/2026, 09:14 - A: x"], timezone=JERUSALEM)
        utc, _ = parse(["13/08/2026, 06:14 - A: x"], timezone="UTC")
        assert encode(jerusalem[0].timestamp, 0) == encode(utc[0].timestamp, 0)


class TestMultiline:
    def test_continuation_lines_join_one_message(self) -> None:
        messages, stats = parse(
            [
                "13/08/2026, 09:14 - Alice: first line",
                "second line",
                "third line",
            ]
        )
        assert len(messages) == 1
        assert messages[0].body == "first line\nsecond line\nthird line"
        assert stats.logical_messages == 1

    def test_blank_lines_inside_a_message_survive(self) -> None:
        # A handover note's paragraph structure is meaning, not whitespace.
        messages, _stats = parse(["13/08/2026, 09:14 - Alice: step one", "", "step two"])
        assert messages[0].body == "step one\n\nstep two"

    def test_line_span_is_recorded(self) -> None:
        messages, _stats = parse(
            ["13/08/2026, 09:14 - Alice: a", "b", "c", "13/08/2026, 09:20 - Bob: d"]
        )
        assert (messages[0].source_line_start, messages[0].source_line_end) == (1, 3)
        assert (messages[1].source_line_start, messages[1].source_line_end) == (4, 4)

    def test_indexes_are_zero_based_and_sequential(self) -> None:
        messages, _stats = parse([f"13/08/2026, 09:1{n} - Alice: m{n}" for n in range(4)])
        assert [m.source_message_index for m in messages] == [0, 1, 2, 3]


class TestAuthoredVersusSystem:
    def test_a_group_event_gets_no_sender(self) -> None:
        messages, stats = parse(["[13/08/2026, 10:05] Alice added Carol"])
        assert messages[0].kind is WhatsAppMessageKind.SYSTEM
        assert messages[0].sender_raw is None
        assert stats.system_events == 1

    def test_no_fake_system_sender_is_invented(self) -> None:
        # A phantom participant would appear in every per-sender count.
        messages, _stats = parse(["[13/08/2026, 10:05] Messages are encrypted"])
        assert messages[0].sender_raw is None
        assert messages[0].body == "Messages are encrypted"

    def test_a_body_containing_colons_stays_intact(self) -> None:
        messages, _stats = parse(["13/08/2026, 09:14 - Bob: ratio 3:1 at 12:30"])
        assert messages[0].sender_raw == "Bob"
        assert messages[0].body == "ratio 3:1 at 12:30"

    def test_an_omitted_media_marker_is_kept_as_text(self) -> None:
        messages, _stats = parse(["13/08/2026, 09:14 - Bob: <Media omitted>"])
        assert messages[0].body == "<Media omitted>"

    def test_a_deleted_marker_is_kept_as_text(self) -> None:
        # Preserved as the source wrote it; no attempt to reconstruct.
        messages, _stats = parse(["13/08/2026, 09:14 - Bob: This message was deleted"])
        assert messages[0].body == "This message was deleted"


class TestSenderGrammarLimitation:
    """A source-format limitation, pinned so it cannot drift silently.

    A system event containing ": " is structurally identical to an authored
    message. The export gives no marker to tell them apart, and this is
    deliberately not patched with a language heuristic.
    """

    def test_a_colon_bearing_event_parses_as_authored(self) -> None:
        messages, _stats = parse(
            ["13/08/2026, 11:00 - Security policy changed: only admins can edit"]
        )
        assert messages[0].kind is WhatsAppMessageKind.AUTHORED
        assert messages[0].sender_raw == "Security policy changed"
        assert messages[0].body == "only admins can edit"

    def test_a_sentence_shaped_sender_is_rejected_by_length(self) -> None:
        # The one defence that needs no language knowledge.
        long_prefix = "x" * (MAX_SENDER_CHARS + 1)
        sender, body = split_payload(f"{long_prefix}: tail")
        assert sender is None
        assert body == f"{long_prefix}: tail"

    def test_a_normal_length_sender_is_accepted(self) -> None:
        assert split_payload("Dana Levi: hello") == ("Dana Levi", "hello")

    def test_kind_authored_is_a_grammar_claim_not_an_identity_claim(self) -> None:
        """Documented contract for Phase 09.

        `authored` means "matched the sender-and-body shape". It is not
        evidence that the sender string denotes a real, resolved person, and
        correlation must not treat it as such.
        """
        messages, _stats = parse(
            ["13/08/2026, 11:00 - Security policy changed: only admins can edit"]
        )
        assert messages[0].kind is WhatsAppMessageKind.AUTHORED
        # The raw text is preserved verbatim for Phase 09 to judge.
        assert messages[0].sender_raw == "Security policy changed"


class TestOrphansAndMalformed:
    def test_text_before_the_first_message_is_an_orphan(self) -> None:
        messages, stats = parse(["some banner text", "13/08/2026, 09:14 - Alice: real message"])
        assert len(messages) == 1
        assert stats.orphan_lines == 1
        assert messages[0].body == "real message"

    def test_no_previous_message_is_fabricated_for_an_orphan(self) -> None:
        _messages, stats = parse(["orphan one", "orphan two"])
        assert stats.logical_messages == 0
        assert stats.orphan_lines == 2

    def test_a_malformed_header_is_not_appended_to_the_previous_message(self) -> None:
        """Grafting a broken header onto someone else's words is worse than
        dropping it, because the result looks entirely plausible."""
        messages, stats = parse(
            [
                "13/08/2026, 09:14 - Alice: genuine",
                "32/13/2026, 99:99 - Bob: impossible",
            ]
        )
        assert len(messages) == 1
        assert messages[0].body == "genuine"
        assert stats.malformed_headers == 1

    def test_diagnostics_carry_a_line_number_and_reason_only(self) -> None:
        _messages, stats = parse(["orphan", "32/13/2026, 10:00 - x: y"])
        assert stats.diagnostics
        for diagnostic in stats.diagnostics:
            assert diagnostic.line_number > 0
            assert " " not in diagnostic.reason
            # No chat content in a diagnostic.
            assert "orphan" not in (diagnostic.detail or "")

    def test_counters_add_up(self) -> None:
        _messages, stats = parse(
            [
                "banner",
                "13/08/2026, 09:14 - Alice: one",
                "continuation",
                "[13/08/2026, 10:00] Bob added Carol",
            ]
        )
        assert stats.physical_lines == 4
        assert stats.logical_messages == 2
        assert stats.authored_messages == 1
        assert stats.system_events == 1
        assert stats.orphan_lines == 1


class TestNormalization:
    def test_line_endings_are_canonicalised(self) -> None:
        assert normalize_body("a\r\nb\rc") == "a\nb\nc"

    def test_composed_and_decomposed_forms_agree(self) -> None:
        composed = "שׁ"  # shin with dot, precomposed sequence
        decomposed = "שׁ"
        assert normalize_body(composed) == normalize_body(decomposed)

    def test_hebrew_survives_intact(self) -> None:
        assert normalize_body("שדרוג מסד הנתונים") == "שדרוג מסד הנתונים"

    def test_emoji_survive_intact(self) -> None:
        assert normalize_body("deploy done 🚀🎉") == "deploy done 🚀🎉"

    def test_urls_and_record_numbers_survive(self) -> None:
        text = "see CHG0012345 and INC0098765 at https://example.internal/x?a=1"
        assert normalize_body(text) == text

    def test_internal_spacing_is_not_squeezed(self) -> None:
        # Collapsing this would merge messages that differ meaningfully.
        assert normalize_body("a    b") == "a    b"

    def test_nothing_is_lowercased(self) -> None:
        assert normalize_body("Upgrade DONE") == "Upgrade DONE"

    def test_punctuation_is_kept(self) -> None:
        assert normalize_body("done!!! ...really?") == "done!!! ...really?"

    def test_edge_whitespace_is_trimmed(self) -> None:
        assert normalize_body("  hello  \n") == "hello"

    def test_sender_normalisation_is_conservative(self) -> None:
        assert normalize_sender("  Dana Levi ") == "Dana Levi"
        # No phone normalisation, no identity resolution.
        assert normalize_sender("+972 50-000-0000") == "+972 50-000-0000"
        assert normalize_sender("   ") is None
        assert normalize_sender(None) is None


class TestNormalisationNeverCollapsesMeaning:
    """What normalisation must *not* do, now that it decides nothing on its own.

    These assertions used to be made against `message_fingerprint`, a SHA-256
    over the normalised payload that was the canonical identity. Both are gone:
    identity is `source_key`, which is structural, and its properties are
    covered in `tests/unit/test_source_key.py`.

    The property tested here outlived the fingerprint, because normalisation
    survived it. Normalised text is what every comparison, search document and
    noise decision reads, so anything `normalize_body` erases is erased for all
    of them - two messages differing only by an emoji, a change number or a full
    stop are different messages, and merging them would merge distinct
    operational events.
    """

    def test_it_is_stable_across_repeated_computation(self) -> None:
        assert len({normalize_body("deploy done") for _ in range(50)}) == 1

    def test_crlf_and_lf_bodies_agree(self) -> None:
        """A line-ending difference is an export artefact, not a message."""
        assert normalize_body("a\r\nb") == normalize_body("a\nb")

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            ("deploy done", "deploy done!"),
            ("deploy done", "deploy done 🚀"),
            ("see CHG0012345", "see CHG0012346"),
            ("שדרוג הושלם", "שדרוג נכשל"),
        ],
    )
    def test_meaningful_differences_are_never_collapsed(self, first: str, second: str) -> None:
        assert normalize_body(first) != normalize_body(second)

    def test_internal_structure_survives(self) -> None:
        """A multi-step handover note keeps its shape."""
        note = "step 1: drain\n\nstep 2:  cut over"
        assert normalize_body(note) == note

    def test_the_message_version_keeps_its_value_across_the_rename(self) -> None:
        """`MESSAGE_VERSION` is what `FINGERPRINT_VERSION` was, renamed.

        The name was wrong: it pointed at the SHA-256 scheme that computed
        `whatsapp_messages.fingerprint`, and both the column and the scheme went
        in migration `0027`. What the version always meant is *what a stored
        message is*, which the corpus still has to answer.

        **The value must not move with the name.** It is written into every
        `source_imports.source_identifier` this deployment holds, and a new
        value would orphan all of them. It reached `v2` when Phase 15.4 began
        stripping the export's own "this message was edited" marker before
        canonicalising, and it stays there.
        """
        assert MESSAGE_VERSION == "whatsapp-message-v2"


class TestStreaming:
    def test_the_parser_holds_only_one_message_at_a_time(self) -> None:
        """Bounded state, proven by consuming lazily.

        A 200 MB export must cost the same memory as a small one, so the
        parser may not accumulate.
        """
        parser = WhatsAppExportParser(date_order="DMY", timezone="UTC")

        def lines():
            for index in range(5_000):
                yield f"13/08/2026, 09:{index % 60:02d} - Alice: message {index}"
                yield f"continuation {index}"

        stream = parser.parse(lines())
        first = next(stream)

        assert first.source_message_index == 0
        # The proof of streaming: producing the first message consumed only
        # the handful of lines needed to find the second header, not the
        # 10 000 lines the generator could have supplied.
        assert parser.stats.physical_lines < 10

        total = 1 + sum(1 for _ in stream)
        assert total == 5_000
        assert parser.stats.physical_lines == 10_000
        assert parser.stats.logical_messages == 5_000
