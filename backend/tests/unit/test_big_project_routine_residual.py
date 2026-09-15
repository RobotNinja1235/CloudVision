"""A routine prefix does not make the rest of the line routine.

The defect (R13): the daily roll-call header was matched with a free,
unanchored `search`, so any line containing `הפעילויות להיום` was labelled
boilerplate no matter what followed it. That included

    הפעילויות להיום: הפרויקט הגדול הועברו 4 מתוך 6 שירותים; שניים נותרו חסומים

which reports a migration's progress and its blockers.

This is the same mistake the bridge-notice patterns in this module had already
been corrected for, left in one place because the accepted routine form -
"הפעילויות להיום: Big Project cutover" - carries a colon of its own, so the
colon rule used there could not be reused. The fix is to remove the header and
judge what remains.

CV-17-005 is unchanged by this: routineness is still a *label*, never
visibility. Every message here is shown either way.
"""

from __future__ import annotations

import pytest

from app.services.big_project.messages import is_routine
from app.services.big_project.terms import CANONICAL_PHRASE

TERMS = (CANONICAL_PHRASE,)


class TestTheReportedCase:
    def test_the_daily_list_with_counts_and_blockers_is_not_routine(self) -> None:
        text = "הפעילויות להיום: הפרויקט הגדול הועברו 4 מתוך 6 שירותים; שניים נותרו חסומים"

        assert is_routine(text, TERMS) is False

    def test_it_is_not_routine_without_the_term_argument_either(self) -> None:
        """Callers that do not pass terms must get the same verdict."""
        text = "הפעילויות להיום: הפרויקט הגדול הועברו 4 מתוך 6 שירותים; שניים נותרו חסומים"

        assert is_routine(text) is False


class TestTheHeaderAloneIsStillRoutine:
    """The correction must not stop recognising a real roll-call."""

    def test_the_bare_header(self) -> None:
        assert is_routine("הפעילויות להיום:", TERMS) is True

    def test_the_header_with_only_an_activity_name(self) -> None:
        """The accepted form this module already treated as routine."""
        assert is_routine("הפעילויות להיום: הפרויקט הגדול", TERMS) is True

    def test_the_header_with_a_latin_activity_name(self) -> None:
        assert is_routine("הפעילויות להיום: Big Project cutover", TERMS) is True

    def test_the_header_followed_by_a_schedule_line(self) -> None:
        text = "הפעילויות להיום:\nהפרויקט הגדול בשעה 10:00"

        assert is_routine(text, TERMS) is True


class TestSubstantiveResidualKeepsTheMessage:
    @pytest.mark.parametrize(
        "residual",
        [
            "הועברו 4 מתוך 6 שירותים",
            "שני שירותים נותרו חסומים",
            "הפעילות נכשלה",
            "תקלה במעבר",
            "CHG0030077 נדחה",
            "שלושה שירותים תקועים",
        ],
    )
    def test_a_reporting_residual_is_not_routine(self, residual: str) -> None:
        assert is_routine(f"הפעילויות להיום: {residual}", TERMS) is False

    def test_a_multiline_roll_call_with_one_reporting_line_is_not_routine(self) -> None:
        """One substantive line is enough; the message is a report."""
        text = (
            "הפעילויות להיום:\n"
            '"הפרויקט הגדול"\n'
            "מאושרת לשעה 12:00 @רועי\n"
            "הועברו 4 מתוך 6 שירותים, שניים נותרו חסומים"
        )

        assert is_routine(text, TERMS) is False


class TestTheExistingContractIsUnchanged:
    """Regressions the earlier phases already fixed must stay fixed."""

    def test_the_bridge_closure_carrying_its_result_is_not_routine(self) -> None:
        text = "סגירת ציר הפרויקט הגדול: הועברו 4 מתוך 6 שירותים, שני שירותים נותרו חסומים"

        assert is_routine(text, TERMS) is False

    @pytest.mark.parametrize(
        "text",
        [
            "מתחילים בפעילות הפרויקט הגדול",
            "הפעילות הסתיימה",
            "סגירת ציר הפרויקט הגדול",
            "פתיחת ציר הפרויקט הגדול",
            "הפרויקט הגדול בשעה 10:00",
        ],
    )
    def test_plain_boilerplate_is_still_routine(self, text: str) -> None:
        assert is_routine(text, TERMS) is True

    def test_an_ordinary_progress_message_is_not_routine(self) -> None:
        assert is_routine("הפרויקט הגדול: הועברו 4 מתוך 6 שירותים", TERMS) is False
