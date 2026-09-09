"""The two markers a real export carries, and what CloudVision may conclude from them.

Both are *textual* facts the export states about itself, and the discipline in
both cases is the same: record what the marker says, infer nothing further.

``<This message was edited>``
    WhatsApp appends it. The marker is removed before the body is canonicalised
    - otherwise a message edited between two exports fingerprints differently
    in each and deduplication produces the duplicate it exists to prevent - and
    the fact that it was edited is kept. What the message said *before* is
    unknowable: the export carries only the current text, and a field implying
    otherwise would invite a reader to believe CloudVision had seen it.

``צוות NOC כתבו:``
    The export's own attribution for an official NOC update, and the only thing
    that establishes NOC origin. Sender identity does not, because in this
    deployment one person relays everything - treating a name as authority
    would mark the entire export official.
"""

from __future__ import annotations

from datetime import UTC

import pytest

from app.services.whatsapp.parser import (
    WhatsAppExportParser,
    has_noc_marker,
    strip_edited_marker,
)
from app.services.whatsapp.types import FINGERPRINT_VERSION, PARSER_VERSION


def parse(lines: list[str]):
    parser = WhatsAppExportParser(date_order="DMY", timezone="UTC")
    return list(parser.parse(lines))


HEADER = "[08.09.2026, 14:01:19] Harel Mor: "


class TestTheEditMarkerIsRemoved:
    def test_it_is_stripped_from_the_body(self) -> None:
        body, edited = strip_edited_marker("מאושרת לשעה 10:30 ‎<This message was edited>")

        assert body == "מאושרת לשעה 10:30"
        assert edited is True

    def test_an_unedited_message_is_untouched(self) -> None:
        body, edited = strip_edited_marker("מתחילים בפעילות")

        assert body == "מתחילים בפעילות"
        assert edited is False

    def test_the_fact_of_the_edit_survives(self) -> None:
        messages = parse([f"{HEADER}שדרוג גרסה ‎<This message was edited>"])

        assert messages[0].edited is True
        assert "was edited" not in messages[0].body

    def test_the_same_message_edited_or_not_is_the_same_message(self) -> None:
        """The duplicate this strip exists to prevent.

        An export taken before an edit and one taken after carry the same
        message. Leaving the marker in would make them two.
        """
        plain = parse([f"{HEADER}שדרוג גרסת OpenShift"])[0]
        edited = parse([f"{HEADER}שדרוג גרסת OpenShift ‎<This message was edited>"])[0]

        assert plain.body == edited.body

    def test_a_message_merely_mentioning_the_phrase_keeps_it(self) -> None:
        """Anchored to the end, where the client puts it."""
        body, edited = strip_edited_marker("הוא אמר <This message was edited> ואז המשיך")

        assert body == "הוא אמר <This message was edited> ואז המשיך"
        assert edited is False

    def test_nothing_is_invented_about_the_earlier_text(self) -> None:
        message = parse([f"{HEADER}גרסה חדשה ‎<This message was edited>"])[0]

        assert not hasattr(message, "original_body")
        assert not hasattr(message, "previous_body")


class TestNocOriginComesFromTheMarker:
    def test_the_attribution_line_marks_it(self) -> None:
        assert has_noc_marker("צוות NOC כתבו:\nבוקר נפלא") is True

    def test_a_quotation_mid_message_does_not(self) -> None:
        """Somebody talking *about* the NOC is not the NOC talking."""
        assert has_noc_marker("אמרו לי שצוות NOC כתבו: משהו") is False

    def test_an_ordinary_message_is_not_noc(self) -> None:
        assert has_noc_marker("הקלאסטר תקין והשירות זמין") is False

    def test_the_parsed_message_carries_the_flag(self) -> None:
        messages = parse([f"{HEADER}צוות NOC כתבו:", "נפתח ticket urgent"])

        assert messages[0].noc_origin is True

    def test_the_same_sender_can_send_both_kinds(self) -> None:
        """The reason sender identity is not the signal.

        One person relays everything in this export. If the name decided it,
        every message would be an official NOC update.
        """
        messages = parse(
            [
                f"{HEADER}צוות NOC כתבו:",
                "פתיחת ציר רוחבית תקינה",
                "[08.09.2026, 14:09:45] Harel Mor: הקלאסטר תקין",
            ]
        )

        assert [message.sender_raw for message in messages] == ["Harel Mor", "Harel Mor"]
        assert [message.noc_origin for message in messages] == [True, False]

    def test_authority_is_never_derived_from_a_name(self) -> None:
        """A message from anybody, without the marker, is not NOC-origin."""
        messages = parse(["[08.09.2026, 14:01:19] NOC Team: משהו קרה"])

        assert messages[0].noc_origin is False


class TestVersionsMovedDeliberately:
    def test_the_fingerprint_scheme_advanced(self) -> None:
        """Canonicalisation changed, so identity changed, so the version did.

        Reusing v1 would let a message fingerprinted under the old rules and one
        under the new rules coexist as two rows for one message.
        """
        assert FINGERPRINT_VERSION == "whatsapp-message-v2"

    def test_the_parser_version_advanced(self) -> None:
        assert PARSER_VERSION == "whatsapp-parser-v2"


class TestWhatsAppDoesNotOverrideServiceNow:
    """Chatter about a change is evidence; it is not the lifecycle.

    The export discusses activities being approved and started. None of that
    reaches `change_request`: the parser produces messages and occurrences, and
    nothing in the WhatsApp package writes to a ServiceNow mirror at all.
    """

    def test_the_parser_produces_only_messages(self) -> None:
        messages = parse(
            [
                f"{HEADER}צוות NOC כתבו:",
                "החלפת תעודת SSL לשירות SSO מאושרת לשעה 12:00",
            ]
        )

        assert len(messages) == 1
        assert messages[0].timestamp.tzinfo is not None
        assert messages[0].timestamp.astimezone(UTC).year == 2026

    @pytest.mark.parametrize(
        "module",
        [
            "app.services.whatsapp.parser",
            "app.services.whatsapp.repository",
            "app.services.whatsapp.importer",
        ],
    )
    def test_no_whatsapp_module_writes_to_a_servicenow_mirror(self, module: str) -> None:
        """A schema-level guarantee, checked at the import boundary.

        WhatsApp says a change was approved at 12:00; ServiceNow says what its
        state actually is. Only one of those is the lifecycle, and the way to
        keep it that way is for the ingestion path to have no reference to the
        mirrors at all.
        """
        import importlib
        from pathlib import Path

        source = Path(importlib.import_module(module).__file__).read_text(encoding="utf-8")

        for mirror in ("ChangeRequest", "change_request", "Incident", "Problem", "RequestItem"):
            assert mirror not in source, f"{module} references {mirror}"
