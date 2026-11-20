"""Saying a structured fact without a model.

The renderer exists so an authoritative answer survives an unavailable
gateway. These tests pin the formatting; the numbers themselves are produced by
PostgreSQL and are not this module's business.

The property that matters most: every supported structured operation has a
rendering. An operation that falls through to something generic would lose the
answer just as effectively as the gateway outage did.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.services.assistant.plans import (
    AverageField,
    GroupDimension,
    Lifecycle,
    NameMatch,
    NameMode,
    PlanFilters,
    StructuredOperation,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.rendering import render_fact, render_facts, status_lead
from app.services.assistant.structured_queries import StructuredFact


def _fact(
    operation: StructuredOperation,
    value: object,
    *,
    unit: str | None = None,
    contributing: int = 0,
    table: str = "change_request",
) -> StructuredFact:
    return StructuredFact(
        evidence_id="Q1",
        operation=operation,
        table=table,
        value=value,
        unit=unit,
        filters=PlanFilters(),
        contributing_count=contributing,
    )


class TestCount:
    def test_the_number_is_in_the_text(self) -> None:
        """The whole point: a reader must see the count itself."""
        rendered = render_fact(_fact(StructuredOperation.COUNT_RECORDS, 17, contributing=17))
        assert "17" in rendered

    def test_zero_is_rendered_as_a_number_not_as_absence(self) -> None:
        """ "No changes" and "the query failed" are different answers."""
        assert "0" in render_fact(_fact(StructuredOperation.COUNT_RECORDS, 0))

    def test_the_table_is_named_in_the_words_the_question_used(self) -> None:
        """The result label agrees with the current dashboard vocabulary."""
        ticket = _fact(StructuredOperation.COUNT_RECORDS, 3, table="incident")
        internal = _fact(StructuredOperation.COUNT_RECORDS, 3, table="problem")

        assert "טיקטים" in render_fact(ticket)
        assert "תקלות" in render_fact(internal)

    def test_a_mention_search_says_it_is_not_the_services_own_count(self) -> None:
        """Request items carry no service. The count of those that name one is a different
        population, and the sentence has to say so - with the name, where they were looked
        for, and that others may exist."""
        fact = StructuredFact(
            evidence_id="Q1",
            operation=StructuredOperation.COUNT_RECORDS,
            table="sc_req_item",
            value=4,
            unit="records",
            filters=PlanFilters(text_terms=("MongoDB",)),
            contributing_count=4,
        )
        rendered = render_fact(fact)
        assert "4" in rendered
        assert "'MongoDB'" in rendered
        assert "בשדות התוכן" in rendered
        assert "לא הוכחה לשיוך מובנה לשירות" in rendered
        assert "ייתכנו רשומות רלוונטיות שאינן מזכירות אותו" in rendered


def _in_window(
    operation: StructuredOperation,
    value: object,
    *,
    label: str = "7 הימים האחרונים",
    axis: TimeAxis = TimeAxis.CREATED,
    table: str = "incident",
    unit: str | None = None,
    contributing: int = 0,
    filters: PlanFilters | None = None,
) -> StructuredFact:
    return StructuredFact(
        evidence_id="Q1",
        operation=operation,
        table=table,
        value=value,
        unit=unit,
        time_range=TimeRange(
            datetime(2026, 10, 5, tzinfo=UTC), datetime(2026, 10, 12, tzinfo=UTC), axis, label
        ),
        filters=filters or PlanFilters(),
        contributing_count=contributing,
    )


class TestPlainSentences:
    """The short, everyday sentences. No dates, no clock, no parentheses."""

    def test_a_count_says_the_window_the_way_it_was_asked(self) -> None:
        fact = _in_window(
            StructuredOperation.COUNT_RECORDS,
            2,
            table="change_request",
            axis=TimeAxis.ACTIVITY_START,
            filters=PlanFilters(teams=("Software",)),
            contributing=2,
        )
        assert render_fact(fact) == "נמצאו 2 פעילויות של צוות Software בשבוע האחרון."

    def test_a_breakdown_by_status_is_introduced_in_plain_words(self) -> None:
        fact = _in_window(
            StructuredOperation.GROUP_COUNT,
            {"1": 2, "6": 1},
            unit=str(GroupDimension.STATE),
            contributing=3,
        )
        # A ticket Resolved is "נסגר": the word the Tickets page says for the stage it sits in.
        assert render_fact(fact) == (
            "נציג את הטיקטים שנפתחו בשבוע האחרון לפי סטטוס:\n- חדש: 2\n- נסגר: 1"
        )

    def test_one_status_is_a_sentence_and_not_a_breakdown(self) -> None:
        fact = _in_window(
            StructuredOperation.GROUP_COUNT,
            {"1": 2},
            unit=str(GroupDimension.STATE),
            contributing=2,
        )
        assert render_fact(fact) == "ישנם 2 טיקטים על סטטוס 'חדש' בשבוע האחרון."

    def test_one_status_agrees_with_the_noun(self) -> None:
        feminine = _in_window(
            StructuredOperation.GROUP_COUNT,
            {"101": 3},
            table="problem",
            unit=str(GroupDimension.STATE),
            contributing=3,
        )
        single = _in_window(
            StructuredOperation.GROUP_COUNT,
            {"1": 1},
            unit=str(GroupDimension.STATE),
            contributing=1,
        )
        assert render_fact(feminine) == "ישנן 3 תקלות על סטטוס 'בתחקור' בשבוע האחרון."
        assert render_fact(single) == "יש טיקט אחד על סטטוס 'חדש' בשבוע האחרון."

    def test_no_window_means_no_window_words(self) -> None:
        fact = _fact(
            StructuredOperation.GROUP_COUNT,
            {"1": 2, "6": 1},
            table="incident",
            unit=str(GroupDimension.STATE),
            contributing=3,
        )
        assert render_fact(fact) == "נציג את הטיקטים לפי סטטוס:\n- חדש: 2\n- נסגר: 1"

    @pytest.mark.parametrize(
        ("label", "said"),
        [
            ("7 הימים האחרונים", "בשבוע האחרון"),
            ("30 הימים האחרונים", "בחודש האחרון"),
            ("היום", "היום"),
            ("אתמול", "אתמול"),
            ("השבוע", "השבוע"),
            ("החודש הקודם", "בחודש הקודם"),
            ("14 הימים האחרונים", "ב-14 הימים האחרונים"),
            ("3 החודשים האחרונים", "ב-3 החודשים האחרונים"),
            ("חודש ספטמבר 2026", "בספטמבר 2026"),
            ("לאחרונה (30 ימים אחרונים)", "ב-30 הימים האחרונים"),
            ("2026-10-05", "ב-05/10/2026"),
            ("2026-10-01..2026-10-10", "בין 01/10/2026 ל-10/10/2026"),
            # "From the first": the day and every day after it, up to now - said with both ends.
            ("מאז 2026-10-01", "מ-01/10/2026 ועד היום"),
            ("עד 2026-10-10", "עד 10/10/2026"),
        ],
    )
    def test_a_window_is_said_the_way_a_person_says_it(self, label: str, said: str) -> None:
        fact = _in_window(StructuredOperation.COUNT_RECORDS, 1, label=label, contributing=1)
        assert render_fact(fact).endswith(f" {said}.")

    def test_the_dates_and_the_clock_are_not_in_the_sentence(self) -> None:
        fact = _in_window(
            StructuredOperation.COUNT_RECORDS,
            2,
            table="change_request",
            axis=TimeAxis.ACTIVITY_START,
            contributing=2,
        )
        rendered = render_fact(fact)
        assert "05/10/2026" not in rendered
        assert "לפי מועד" not in rendered
        assert "התחלה בפועל" not in rendered

    def test_a_breakdown_of_open_records_keeps_the_article_on_the_adjective(self) -> None:
        fact = _in_window(
            StructuredOperation.GROUP_COUNT,
            {"101": 3, "106": 1},
            table="problem",
            unit=str(GroupDimension.STATE),
            contributing=4,
            filters=PlanFilters(lifecycle=Lifecycle.OPEN),
        )
        assert render_fact(fact).startswith("נציג את התקלות הפתוחות שנפתחו בשבוע האחרון לפי סטטוס:")

    def test_an_empty_breakdown_and_its_empty_listing_say_so_once(self) -> None:
        breakdown = _in_window(
            StructuredOperation.GROUP_COUNT, {}, unit=str(GroupDimension.STATE), contributing=0
        )
        listing = replace(
            _in_window(StructuredOperation.LIST_RECORDS, [], unit="records", contributing=0),
            evidence_id="Q2",
        )
        assert render_facts([breakdown, listing]) == "לא נמצאו טיקטים בשבוע האחרון."

    def test_the_word_for_dividing_never_appears(self) -> None:
        """The owner does not want to read "פילוח" in any answer, whatever the shape."""
        for operation, value, unit in (
            (StructuredOperation.GROUP_COUNT, {"1": 2, "6": 1}, str(GroupDimension.STATE)),
            (StructuredOperation.GROUP_COUNT, {"1": 2}, str(GroupDimension.STATE)),
            (StructuredOperation.GROUP_COUNT, {}, str(GroupDimension.TEAM)),
        ):
            rendered = render_fact(_in_window(operation, value, unit=unit, contributing=3))
            assert "פילוח" not in rendered
            assert "נחלק" not in rendered


def _page(
    *, rows: int = 2, groups: dict[str, int], table: str = "incident"
) -> tuple[StructuredFact, StructuredFact]:
    """A listing and the breakdown by status of the records it lists."""
    prefix = {"incident": "INC", "problem": "PRB", "sc_req_item": "RITM"}.get(table, "CHG")
    listing = replace(
        _in_window(
            StructuredOperation.LIST_RECORDS,
            [
                {
                    "number": f"{prefix}00100{index:02d}",
                    "short_description": f"d{index}",
                    "state": int(next(iter(groups), 1) or 1),
                }
                for index in range(1, rows + 1)
            ],
            table=table,
            unit="records",
            contributing=sum(groups.values()) or rows,
        ),
        evidence_id="Q1",
    )
    breakdown = replace(
        _in_window(
            StructuredOperation.GROUP_COUNT,
            groups,
            table=table,
            unit=str(GroupDimension.STATE),
            contributing=sum(groups.values()),
        ),
        evidence_id="Q2",
    )
    return listing, breakdown


class TestAPageOfRecords:
    """The line that presents the table, the rows, and the summary after them."""

    def test_a_listing_is_a_line_the_rows_and_a_summary(self) -> None:
        listing, breakdown = _page(groups={"1": 1, "6": 1})
        rendered = render_facts([listing, breakdown])
        # What follows the table is the line that introduces the statuses and a line for each: the
        # page draws them as chips (in the dashboards' colours, each opening its records).
        assert rendered.split("\n") == [
            "נמצאו 2 טיקטים בשבוע האחרון:",
            "- INC0010001: d1 · סטטוס: חדש",
            "- INC0010002: d2 · סטטוס: חדש",
            "",
            "לפי סטטוס:",
            "- חדש: 1",
            "- נסגר: 1",
        ]

    def test_the_statuses_are_listed_also_when_every_record_has_one(self) -> None:
        listing, breakdown = _page(rows=2, groups={"101": 21}, table="problem")
        assert render_facts([listing, breakdown]).endswith("\n\nלפי סטטוס:\n- בתחקור: 21")

    def test_a_question_about_status_is_answered_in_its_own_words(self) -> None:
        listing, breakdown = _page(groups={"1": 1, "6": 1})
        rendered = render_facts([breakdown, listing], question="מה מצב הטיקטים של הלקוחות?")
        assert rendered.split("\n") == [
            "מצב הטיקטים של הלקוחות:",
            "- INC0010001: d1 · סטטוס: חדש",
            "- INC0010002: d2 · סטטוס: חדש",
            "",
            "נציג את הטיקטים שנפתחו בשבוע האחרון לפי סטטוס:",
            "- חדש: 1",
            "- נסגר: 1",
        ]

    def test_a_status_question_without_the_usual_shape_falls_back_to_the_count_line(self) -> None:
        listing, breakdown = _page(groups={"1": 2})
        rendered = render_facts([breakdown, listing], question="תמונת מצב של הטיקטים")
        assert rendered.startswith("נמצאו 2 טיקטים בשבוע האחרון:\n")
        # One status under a table is still a chip: the page draws one for each, and a click on it
        # lists the records.
        assert rendered.endswith("\n\nנציג את הטיקטים שנפתחו בשבוע האחרון לפי סטטוס:\n- חדש: 2")

    def test_a_request_is_shown_with_the_word_its_dashboard_says(self) -> None:
        """State 1 is "Open" in ServiceNow and "נפתחה" on the Requests page - the table, the
        sentence and the chip say the page's word, not the registry's "פתוחה"."""
        listing, breakdown = _page(rows=2, groups={"1": 21}, table="sc_req_item")
        rendered = render_facts([listing, breakdown])
        assert "סטטוס: נפתחה" in rendered.split("\n\n")[0]
        assert rendered.endswith("\n\nלפי סטטוס:\n- נפתחה: 21")

    def test_an_unlisted_request_state_is_still_shown_as_its_number(self) -> None:
        listing, breakdown = _page(rows=2, groups={"9": 21}, table="sc_req_item")
        rendered = render_facts([listing, breakdown])
        assert "סטטוס: נפתחה" not in rendered
        assert rendered.endswith("\n\nלפי סטטוס:\n- מצב 9: 21")

    def test_a_longer_listing_does_not_say_it_is_truncated(self) -> None:
        """The table has arrows, so the sentences neither count the page nor offer to narrow it."""
        listing, breakdown = _page(rows=10, groups={"1": 31})
        rendered = render_facts([listing, breakdown])
        assert "להלן" not in rendered
        assert "לצמצם" not in rendered
        assert rendered.startswith("נמצאו 31 טיקטים בשבוע האחרון:\n")

    def test_the_older_pages_say_which_records_they_are(self) -> None:
        listing, breakdown = _page(rows=2, groups={"1": 31})
        later = replace(listing, offset=10)
        assert "נמצאו 31 טיקטים בשבוע האחרון. להלן רשומות 11-12:" in render_facts([later])

    def test_an_empty_page_says_so_once(self) -> None:
        listing, breakdown = _page(rows=0, groups={})
        assert render_facts([listing, breakdown]) == "לא נמצאו טיקטים בשבוע האחרון."


class TestTheLineForAStatusQuestion:
    @pytest.mark.parametrize(
        ("question", "line"),
        [
            ("מה מצב הטיקטים של הלקוחות?", "מצב הטיקטים של הלקוחות:"),
            ("מה המצב של התקלות?", "המצב של התקלות:"),
            ("ומה מצב הבקשות בשבוע האחרון?", "מצב הבקשות בשבוע האחרון:"),
            ("מהו מצב הפעילויות של צוות Software", "מצב הפעילויות של צוות Software:"),
            ("אילו תקלות פתוחות כרגע?", ""),
            ("תמונת מצב של הטיקטים", ""),
            ("מה מצבים אפשריים לטיקט?", ""),
        ],
    )
    def test_the_question_becomes_the_line_above_the_table(self, question: str, line: str) -> None:
        assert status_lead(question) == line


def _named(
    operation: StructuredOperation,
    value: object,
    names: tuple[NameMatch, ...],
    *,
    table: str = "change_request",
    teams: tuple[str, ...] = (),
    contributing: int = 0,
    source_newest: datetime | None = None,
) -> StructuredFact:
    return StructuredFact(
        evidence_id="Q1",
        operation=operation,
        table=table,
        value=value,
        unit="records",
        filters=PlanFilters(teams=teams, names=names),
        contributing_count=contributing,
        source_newest=source_newest,
    )


class TestSearchByName:
    """What a search by name says back: the records, and what their names do."""

    def test_activities_whose_names_start_with(self) -> None:
        fact = _named(
            StructuredOperation.COUNT_RECORDS,
            3,
            (NameMatch(NameMode.STARTS, "החלפת צומת"),),
            contributing=3,
        )
        assert render_fact(fact) == "נמצאו 3 פעילויות ששמן מתחיל ב'החלפת צומת'."

    def test_one_activity(self) -> None:
        fact = _named(
            StructuredOperation.COUNT_RECORDS,
            1,
            (NameMatch(NameMode.STARTS, "החלפת צומת"),),
            contributing=1,
        )
        assert render_fact(fact) == "נמצאה פעילות אחת ששמה מתחיל ב'החלפת צומת'."

    def test_the_name_agrees_with_a_masculine_record(self) -> None:
        many = _named(
            StructuredOperation.COUNT_RECORDS,
            4,
            (NameMatch(NameMode.ENDS, "DNS"),),
            table="incident",
            contributing=4,
        )
        one = _named(
            StructuredOperation.COUNT_RECORDS,
            1,
            (NameMatch(NameMode.ENDS, "DNS"),),
            table="incident",
            contributing=1,
        )
        assert render_fact(many) == "נמצאו 4 טיקטים ששמם נגמר ב'DNS'."
        assert render_fact(one) == "נמצא טיקט אחד ששמו נגמר ב'DNS'."

    def test_beside_a_team(self) -> None:
        fact = _named(
            StructuredOperation.COUNT_RECORDS,
            2,
            (NameMatch(NameMode.CONTAINS, "Redis"),),
            teams=("Software",),
            contributing=2,
        )
        assert render_fact(fact) == "נמצאו 2 פעילויות של צוות Software ששמן מכיל את 'Redis'."

    @pytest.mark.parametrize(
        ("match", "said"),
        [
            (NameMatch(NameMode.STARTS, "X", negate=True), "ששמן אינו מתחיל ב'X'"),
            (NameMatch(NameMode.ENDS, "X", negate=True), "ששמן אינו נגמר ב'X'"),
            (NameMatch(NameMode.CONTAINS, "X", negate=True), "ששמן אינו מכיל את 'X'"),
            (NameMatch(NameMode.EQUALS, "X"), "ששמן הוא 'X'"),
            (NameMatch(NameMode.EQUALS, "X", negate=True), "ששמן אינו 'X'"),
        ],
    )
    def test_every_way_a_name_is_compared(self, match: NameMatch, said: str) -> None:
        fact = _named(StructuredOperation.COUNT_RECORDS, 5, (match,), contributing=5)
        assert render_fact(fact) == f"נמצאו 5 פעילויות {said}."

    def test_two_phrases(self) -> None:
        fact = _named(
            StructuredOperation.COUNT_RECORDS,
            2,
            (NameMatch(NameMode.STARTS, "בדיקה"), NameMatch(NameMode.ENDS, "DNS")),
            contributing=2,
        )
        assert render_fact(fact) == "נמצאו 2 פעילויות ששמן מתחיל ב'בדיקה' ונגמר ב'DNS'."

    def test_a_listing_is_presented_by_what_the_names_do(self) -> None:
        rows = [{"number": "CHG0000001", "short_description": "החלפת צומת A", "state": 3}]
        fact = _named(
            StructuredOperation.LIST_RECORDS,
            rows,
            (NameMatch(NameMode.STARTS, "החלפת צומת"),),
            contributing=1,
        )
        assert render_fact(fact).split("\n")[0] == "נמצאה פעילות אחת ששמה מתחיל ב'החלפת צומת':"

    def test_nothing_found_does_not_offer_the_date_of_the_newest_record(self) -> None:
        """The words are what matched nothing; a date beside them reads as an excuse."""
        fact = _named(
            StructuredOperation.LIST_RECORDS,
            [],
            (NameMatch(NameMode.CONTAINS, "Zorblax"),),
            source_newest=datetime(2026, 10, 5, tzinfo=UTC),
        )
        assert render_fact(fact) == "לא נמצאו פעילויות ששמן מכיל את 'Zorblax'."


class TestAverage:
    @pytest.mark.parametrize(
        ("seconds", "said"),
        [
            (86_400 + 14 * 3_600 + 25 * 60, "יום אחד, 14 שעות ו-25 דקות"),
            (86_400 + 3_600 + 60, "יום אחד, שעה אחת ודקה אחת"),
            (2 * 3_600 + 30 * 60, "2 שעות ו-30 דקות"),
            (3_600, "שעה אחת"),
            (60, "דקה אחת"),
            (45 * 60, "45 דקות"),
        ],
    )
    def test_one_of_a_unit_is_said_as_one(self, seconds: float, said: str) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.AVERAGE_FIELD,
                float(seconds),
                unit=str(AverageField.DURATION_ACTUAL),
                contributing=2,
            )
        )
        assert f"ממוצע משך הביצוע: {said} (" in rendered

    def test_a_duration_is_readable_rather_than_seconds(self) -> None:
        """The executor hands intervals over as seconds. Nobody reads those."""
        rendered = render_fact(
            _fact(
                StructuredOperation.AVERAGE_FIELD,
                9000.0,  # 2h 30m
                unit=str(AverageField.DURATION_ACTUAL),
                contributing=4,
            )
        )
        assert "2 שעות" in rendered
        assert "30 דקות" in rendered
        assert "9000" not in rendered

    def test_a_duration_of_days_says_days(self) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.AVERAGE_FIELD,
                180_000.0,  # 2d 2h
                unit=str(AverageField.DURATION_DELAY),
                contributing=2,
            )
        )
        assert "2 ימים" in rendered

    def test_the_metric_is_named_so_the_number_means_something(self) -> None:
        """A bare number is not an answer to "what is the average delay?"."""
        rendered = render_fact(
            _fact(
                StructuredOperation.AVERAGE_FIELD,
                3600.0,
                unit=str(AverageField.DURATION_DELAY),
                contributing=5,
            )
        )
        assert "העיכוב" in rendered

    def test_a_percentage_is_rendered_as_one(self) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.AVERAGE_FIELD,
                12.5,
                unit=str(AverageField.EXCEEDED_PERCENT),
                contributing=6,
            )
        )
        assert "12.50%" in rendered
        assert "אחוז החריגה" in rendered

    def test_no_contributing_rows_says_so_rather_than_printing_none(self) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.AVERAGE_FIELD,
                None,
                unit=str(AverageField.DURATION_ACTUAL),
                contributing=0,
            )
        )
        assert "None" not in rendered
        assert "אין מספיק נתונים" in rendered

    def test_the_contributing_count_is_shown(self) -> None:
        """An average over three records deserves that context."""
        rendered = render_fact(
            _fact(
                StructuredOperation.AVERAGE_FIELD,
                3600.0,
                unit=str(AverageField.DURATION_ACTUAL),
                contributing=3,
            )
        )
        assert "3" in rendered


class TestEveryAverageFieldMeansWhatItSays:
    """One case per supported metric, checked for meaning and not just shape.

    The gap this closes let a real defect through: ``UNUSED_PERCENT`` was
    labelled "אחוז הניצול" - the *utilisation* percentage - which is the
    complement of what the column holds. A stored 20 became "utilisation: 20%"
    when the change had in fact used 80% of its window. Every part of that
    output was well-formed; only the meaning was inverted, and no test looked
    at meaning.

    So each case asserts three things: the value survives untouched, the label
    matches the column's real definition, and the label of every *other*
    metric is absent.
    """

    #: metric, stored value, the words that must appear, the words that must not
    CASES = [
        pytest.param(
            AverageField.DURATION_ACTUAL,
            9000.0,
            ["משך הביצוע", "2 שעות", "30 דקות"],
            ["העיכוב", "חריגה", "נוצל"],
            id="db_actual_duration",
        ),
        pytest.param(
            AverageField.DURATION_DELAY,
            7200.0,
            ["העיכוב", "2 שעות"],
            ["משך הביצוע", "חריגה", "נוצל"],
            id="db_delay_duration",
        ),
        pytest.param(
            AverageField.EXCEEDED_PERCENT,
            20.0,
            ["אחוז החריגה", "20.00%"],
            ["נוצל", "העיכוב", "משך הביצוע"],
            id="db_actual_percents_exceeded",
        ),
        pytest.param(
            AverageField.UNUSED_PERCENT,
            20.0,
            ["שלא נוצל", "20.00%"],
            ["אחוז הניצול", "אחוז החריגה", "העיכוב"],
            id="db_actual_unused_percents",
        ),
    ]

    @pytest.mark.parametrize(("field", "value", "expected", "forbidden"), CASES)
    def test_the_metric_is_named_correctly_and_not_confused_with_another(
        self,
        field: AverageField,
        value: float,
        expected: list[str],
        forbidden: list[str],
    ) -> None:
        rendered = render_fact(
            _fact(StructuredOperation.AVERAGE_FIELD, value, unit=str(field), contributing=4)
        )
        for phrase in expected:
            assert phrase in rendered, f"{field} did not report {phrase!r}"
        for phrase in forbidden:
            assert phrase not in rendered, f"{field} was described as {phrase!r}"

    def test_unused_percent_says_unused_and_never_utilisation(self) -> None:
        """The reported defect, stated as directly as it can be.

        20% unused is a change that used 80% of its window. Saying
        "utilisation: 20%" tells the reader the opposite.
        """
        rendered = render_fact(
            _fact(
                StructuredOperation.AVERAGE_FIELD,
                20.0,
                unit=str(AverageField.UNUSED_PERCENT),
                contributing=3,
            )
        )
        assert "שלא נוצל" in rendered
        assert "אחוז הניצול" not in rendered, "the unused percentage was labelled as utilisation"

    def test_the_stored_value_is_displayed_unchanged(self) -> None:
        """The wording is corrected; the number never is.

        Rendering ``100 - value`` would make the label read correctly by
        falsifying the figure. The column is authoritative and is shown as it
        stands.
        """
        rendered = render_fact(
            _fact(
                StructuredOperation.AVERAGE_FIELD,
                20.0,
                unit=str(AverageField.UNUSED_PERCENT),
                contributing=3,
            )
        )
        assert "20.00%" in rendered
        assert "80" not in rendered, "the stored percentage was inverted rather than relabelled"

    def test_the_two_percentages_are_not_interchangeable(self) -> None:
        """Both are percentages of the same planned window, and they are
        different facts: one is time left over, the other is time over."""
        unused = render_fact(
            _fact(
                StructuredOperation.AVERAGE_FIELD,
                20.0,
                unit=str(AverageField.UNUSED_PERCENT),
                contributing=3,
            )
        )
        exceeded = render_fact(
            _fact(
                StructuredOperation.AVERAGE_FIELD,
                20.0,
                unit=str(AverageField.EXCEEDED_PERCENT),
                contributing=3,
            )
        )
        assert unused != exceeded
        assert "חריגה" not in unused
        assert "נוצל" not in exceeded

    def test_every_declared_average_field_has_a_label(self) -> None:
        """A metric with no entry falls back to the raw column name.

        That is not a crash and would pass a shape-only test, which is exactly
        how a mislabelled metric survives review.
        """
        for field in AverageField:
            rendered = render_fact(
                _fact(StructuredOperation.AVERAGE_FIELD, 1.0, unit=str(field), contributing=1)
            )
            assert str(field) not in rendered, f"{field} rendered as its raw column name"


class TestGrouping:
    def test_every_group_and_its_count_appear(self) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.GROUP_COUNT,
                {"migration": 4, "upgrade": 2},
                unit=str(GroupDimension.CHANGE_TYPE),
                contributing=6,
            )
        )
        assert "4" in rendered
        assert "2" in rendered

    def test_change_type_keys_are_already_the_users_word(self) -> None:
        """ChangeForge collapsed the key and the label into one string.

        The stored value *is* מיגרציה, so rendering is an identity rather than
        a translation - and the value a reader sees is provably the value the
        database holds.
        """
        rendered = render_fact(
            _fact(
                StructuredOperation.GROUP_COUNT,
                {"מיגרציה": 4},
                unit=str(GroupDimension.CHANGE_TYPE),
                contributing=4,
            )
        )
        assert "מיגרציה" in rendered

    def test_an_unknown_change_type_is_shown_as_itself(self) -> None:
        """Never dropped: a silently shorter list has no visible symptom."""
        rendered = render_fact(
            _fact(
                StructuredOperation.GROUP_COUNT,
                {"משהו אחר": 2},
                unit=str(GroupDimension.CHANGE_TYPE),
                contributing=2,
            )
        )
        assert "משהו אחר" in rendered

    def test_state_codes_become_their_labels(self) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.GROUP_COUNT,
                {"3": 5, "4": 1},
                unit=str(GroupDimension.STATE),
                contributing=6,
            )
        )
        # The instance's own u_state labels. English names came from
        # ServiceNow's built-in ladder, which Change no longer reads.
        assert "\u05d4\u05e1\u05ea\u05d9\u05d9\u05dd" in rendered  # 3
        assert "\u05d1\u05d5\u05d8\u05dc" in rendered  # 4

    def test_a_reference_identity_is_shown_as_itself(self) -> None:
        """Teams group by sys_id and there is no local catalogue to invert.

        Showing the identity is honest; inventing a name would not be.
        """
        identity = "a" * 32
        rendered = render_fact(
            _fact(
                StructuredOperation.GROUP_COUNT,
                {identity: 3},
                unit=str(GroupDimension.TEAM),
                contributing=3,
            )
        )
        assert identity in rendered

    def test_groups_are_ordered_by_size(self) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.GROUP_COUNT,
                {"שדרוג": 1, "מיגרציה": 9},
                unit=str(GroupDimension.CHANGE_TYPE),
                contributing=10,
            )
        )
        assert rendered.index("מיגרציה") < rendered.index("שדרוג")

    def test_an_empty_grouping_says_nothing_matched(self) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.GROUP_COUNT,
                {},
                unit=str(GroupDimension.TEAM),
                contributing=0,
            )
        )
        assert "לא נמצאו" in rendered

    def test_a_missing_key_is_labelled_rather_than_blank(self) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.GROUP_COUNT,
                {"": 2, "Data": 1},
                unit=str(GroupDimension.TEAM),
                contributing=3,
            )
        )
        assert "(ללא ערך)" in rendered

    def test_a_single_missing_key_says_without(self) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.GROUP_COUNT,
                {"": 2},
                unit=str(GroupDimension.TEAM),
                contributing=2,
            )
        )
        assert rendered == "ישנן 2 פעילויות ללא צוות."

    def test_a_long_breakdown_is_bounded(self) -> None:
        """A chat answer is not a report."""
        groups = {f"{index:032d}": index for index in range(1, 40)}
        rendered = render_fact(
            _fact(
                StructuredOperation.GROUP_COUNT,
                groups,
                unit=str(GroupDimension.TEAM),
                contributing=sum(groups.values()),
            )
        )
        assert rendered.count("\n- ") <= 16
        assert "ועוד" in rendered


class TestRecordLists:
    def test_records_are_listed_with_their_numbers(self) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.LATEST_RECORDS,
                [{"sys_id": "a" * 32, "number": "CHG0012345", "short_description": "migration"}],
                unit="records",
                contributing=1,
            )
        )
        assert "CHG0012345" in rendered
        assert "migration" in rendered


class TestEveryOperationIsCovered:
    @pytest.mark.parametrize("operation", list(StructuredOperation))
    def test_no_operation_renders_empty(self, operation: StructuredOperation) -> None:
        """A silent fallthrough would lose the answer as surely as the outage.

        Whatever the operation, the renderer produces something a reader can
        use - never an empty string.
        """
        values: dict[StructuredOperation, object] = {
            StructuredOperation.COUNT_RECORDS: 3,
            StructuredOperation.SERVICE_COUNT: 3,
            StructuredOperation.GROUP_COUNT: {"migration": 3},
            StructuredOperation.AVERAGE_FIELD: 3600.0,
        }
        units = {
            StructuredOperation.GROUP_COUNT: str(GroupDimension.CHANGE_TYPE),
            StructuredOperation.AVERAGE_FIELD: str(AverageField.DURATION_ACTUAL),
        }
        rendered = render_fact(
            _fact(
                operation,
                values.get(operation, [{"sys_id": "a" * 32, "number": "CHG0000001"}]),
                unit=units.get(operation, "records"),
                contributing=3,
            )
        )
        assert rendered.strip(), f"{operation} rendered nothing"


class TestWholePackage:
    def test_no_facts_render_to_nothing(self) -> None:
        """The caller decides what to do with that; the renderer does not guess."""
        assert render_facts([]) == ""

    def test_an_applied_window_is_stated(self) -> None:
        """A range the user did not ask for must never be silent."""
        rendered = render_facts(
            [_fact(StructuredOperation.COUNT_RECORDS, 4, contributing=4)],
            window_label="החודש",
        )
        assert "החודש" in rendered
        assert "4" in rendered

    def test_several_facts_are_all_rendered(self) -> None:
        rendered = render_facts(
            [
                _fact(StructuredOperation.COUNT_RECORDS, 4, contributing=4),
                _fact(
                    StructuredOperation.AVERAGE_FIELD,
                    3600.0,
                    unit=str(AverageField.DURATION_ACTUAL),
                    contributing=4,
                ),
            ]
        )
        assert "4" in rendered
        assert "שעה אחת" in rendered
