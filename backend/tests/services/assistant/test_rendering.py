"""Saying a structured fact without a model.

The renderer exists so an authoritative answer survives an unavailable
gateway. These tests pin the formatting; the numbers themselves are produced by
PostgreSQL and are not this module's business.

The property that matters most: every supported structured operation has a
rendering. An operation that falls through to something generic would lose the
answer just as effectively as the gateway outage did.
"""

from __future__ import annotations

import pytest

from app.services.assistant.plans import (
    AverageField,
    GroupDimension,
    PlanFilters,
    StructuredOperation,
)
from app.services.assistant.rendering import render_fact, render_facts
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
        """`incident` is a תקלה here and `problem` is a בעיה.

        These are the words the planner routes on, by the product owner's
        ruling: asked "אילו תקלות פתוחות כרגע", they expect the incident
        dataset. The renderer said the opposite - a count the planner took over
        `incident` came back announced as "טיקטים" while a count over `problem`
        called itself "תקלות" - so the answer contradicted the question on its
        face, in the label rather than in the number.
        """
        ticket = _fact(StructuredOperation.COUNT_RECORDS, 3, table="incident")
        internal = _fact(StructuredOperation.COUNT_RECORDS, 3, table="problem")

        assert "תקלות" in render_fact(ticket)
        assert "בעיות" in render_fact(internal)


class TestAverage:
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
        assert "אין" in rendered

    def test_a_missing_key_is_labelled_rather_than_blank(self) -> None:
        rendered = render_fact(
            _fact(
                StructuredOperation.GROUP_COUNT,
                {"": 2},
                unit=str(GroupDimension.TEAM),
                contributing=2,
            )
        )
        assert "(ללא ערך)" in rendered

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
        assert "שעות" in rendered
