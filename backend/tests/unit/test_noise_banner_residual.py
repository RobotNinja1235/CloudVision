"""The encryption banner must not take authored content with it.

The defect: the rule was a bare prefix match, so any message *beginning* with
the banner was classified as noise and dropped before persistence. That includes

    Messages and calls are end-to-end encrypted.
    During migration SSO failed; rollback remains blocked.

which is an operational report with a pasted banner on top of it. It was
discarded silently - before fingerprinting, so it left no row, no occurrence and
no trace anywhere for anybody to notice.

The corrected rule: the message is the banner only when *nothing substantive*
remains after the client's own clauses are removed. An unrecognised remainder
keeps the message, which is the safe direction - a surviving banner is one
visible row somebody can report; a discarded report is invisible.

These build `ParsedWhatsAppMessage` values the way the parser does, including
the multiline bodies the parser really produces, rather than testing the regex
in isolation.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.services.whatsapp.noise import (
    CATEGORY_ENCRYPTION_BANNER,
    classify,
    is_noise,
)
from app.services.whatsapp.types import ParsedWhatsAppMessage, WhatsAppMessageKind

AT = datetime(2026, 9, 8, 10, 58, tzinfo=UTC)

#: The banner exactly as the client emits it.
REAL_BANNER = (
    "Messages and calls are end-to-end encrypted. Only people in this chat can "
    "read, listen to, or share them."
)
REAL_BANNER_HE = (
    "ההודעות והשיחות מוצפנות מקצה לקצה. רק אנשים בצ'אט הזה יכולים לקרוא אותן, "
    "להאזין להן או לשתף אותן."
)


def parsed(
    body: str,
    *,
    kind: WhatsAppMessageKind = WhatsAppMessageKind.AUTHORED,
    sender: str | None = "Alice",
) -> ParsedWhatsAppMessage:
    return ParsedWhatsAppMessage(
        source_message_index=0,
        source_line_start=0,
        source_line_end=0,
        timestamp_raw="08/09/2026, 10:58",
        timestamp=AT,
        kind=kind,
        sender_raw=None if kind is WhatsAppMessageKind.SYSTEM else sender,
        body=body,
    )


class TestTheClientsOwnBannerIsStillFiltered:
    """The corrected rule must not stop filtering the real artefact."""

    def test_the_exact_english_banner(self) -> None:
        assert classify(parsed(REAL_BANNER)) == CATEGORY_ENCRYPTION_BANNER

    def test_the_exact_hebrew_banner(self) -> None:
        assert classify(parsed(REAL_BANNER_HE)) == CATEGORY_ENCRYPTION_BANNER

    def test_the_variant_with_the_other_middle_clause(self) -> None:
        body = (
            "Messages and calls are end-to-end encrypted. No one outside of this "
            "chat, not even WhatsApp, can read or listen to them."
        )
        assert classify(parsed(body)) == CATEGORY_ENCRYPTION_BANNER

    def test_the_variant_with_a_learn_more_suffix(self) -> None:
        assert classify(parsed(REAL_BANNER + " Tap to learn more.")) == (CATEGORY_ENCRYPTION_BANNER)

    def test_the_lead_alone(self) -> None:
        """Some client versions emit only the first sentence."""
        assert classify(parsed("Messages and calls are end-to-end encrypted.")) == (
            CATEGORY_ENCRYPTION_BANNER
        )

    def test_trailing_whitespace_does_not_save_it(self) -> None:
        assert is_noise(parsed(REAL_BANNER + "   \n  ")) is True


class TestAuthoredResidualContentSurvives:
    """R06. The reported defect, and its neighbours."""

    def test_the_reported_case(self) -> None:
        body = (
            "Messages and calls are end-to-end encrypted.\n"
            "During migration SSO failed; rollback remains blocked."
        )

        assert classify(parsed(body)) is None, "an operational report was discarded"

    def test_the_full_banner_followed_by_operational_text(self) -> None:
        body = REAL_BANNER + "\nBridge is open, two services still blocked."

        assert classify(parsed(body)) is None

    def test_hebrew_banner_followed_by_operational_text(self) -> None:
        body = REAL_BANNER_HE + "\nהפעילות הסתיימה, שני שירותים נותרו חסומים."

        assert classify(parsed(body)) is None

    def test_a_person_quoting_the_banner_to_ask_about_it(self) -> None:
        body = "Messages and calls are end-to-end encrypted - does that cover the export?"

        assert classify(parsed(body)) is None

    def test_a_banner_like_sentence_embedded_in_operational_text(self) -> None:
        body = (
            "Reminder for the audit: messages and calls are end-to-end encrypted, "
            "so the export is the only record we control."
        )

        assert classify(parsed(body)) is None

    def test_a_multiline_authored_message_beginning_with_the_banner(self) -> None:
        body = (
            f"{REAL_BANNER}\n"
            "Timeline:\n"
            "  09:15 bridge opened\n"
            "  09:40 SSO failed\n"
            "  10:05 rollback blocked"
        )

        assert classify(parsed(body)) is None

    @pytest.mark.parametrize(
        "suffix",
        [
            "PRB0000123 still open.",
            "4 of 6 services migrated.",
            "see the runbook.",
            "12:40 update follows.",
        ],
    )
    def test_any_substantive_suffix_keeps_the_message(self, suffix: str) -> None:
        assert classify(parsed(f"{REAL_BANNER} {suffix}")) is None


class TestTheFilterStaysNarrow:
    """Nothing here widens what is treated as noise."""

    def test_ordinary_operational_text_is_untouched(self) -> None:
        for body in (
            "מתחילים בפעילות התחזוקה",
            "הפעילות הסתיימה בהצלחה",
            "סבב בוקר: הכול תקין",
            "Bridge closed, all services migrated.",
        ):
            assert classify(parsed(body)) is None

    def test_an_authored_message_is_never_a_membership_notice(self) -> None:
        """The parser's verdict still decides, independently of this change."""
        assert classify(parsed("Dana left")) is None

    def test_a_system_membership_notice_still_filters(self) -> None:
        message = parsed("Dana left", kind=WhatsAppMessageKind.SYSTEM)
        assert classify(message) is not None
