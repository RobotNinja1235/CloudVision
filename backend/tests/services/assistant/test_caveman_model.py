"""What a model that knows nothing about CloudVision is actually told.

The scenario these tests hold to: a competent chat model is dropped into a
closed network tomorrow. It has never heard of this company, this schema,
ServiceNow, or the word "תקלות". Everything it needs in order to behave like an
experienced CloudVision operator has to arrive in the prompt, because there is
nowhere else for it to come from.

So each case builds the real prompt for a real plan and asks the question that
matters: **could a reader with no prior knowledge act on this?** Not "does the
prompt contain this sentence" - the wording is free to change - but "is the fact
present at all".

The inverse matters just as much and is tested beside it: a service lookup must
not carry the incident state dictionary. Sending the whole handbook every turn
would be easy and would push the evidence out of the model's attention while
paying latency for the privilege.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    REQUEST_ITEM_TABLE,
    SERVICE_TABLE,
)
from app.services.assistant import domain
from app.services.assistant.evidence import RecordEvidence
from app.services.assistant.generation import build_prompt
from app.services.assistant.plans import (
    GroupDimension,
    PlanFilters,
    QuestionPlan,
    Route,
    StructuredOperation,
    StructuredRequest,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.structured_queries import StructuredFact
from tests.services.assistant.support import package_of

NOW = datetime(2026, 9, 17, 12, 0, tzinfo=UTC)


def _plan(
    *,
    table: str,
    operation: StructuredOperation = StructuredOperation.COUNT_RECORDS,
    route: Route = Route.STRUCTURED,
    filters: PlanFilters | None = None,
    time_range: TimeRange | None = None,
    question: str = "שאלה",
    group_by: GroupDimension | None = None,
) -> QuestionPlan:
    if operation is StructuredOperation.GROUP_COUNT and group_by is None:
        group_by = GroupDimension.STATE
    return QuestionPlan(
        route=route,
        question=question,
        normalized_question=question,
        source_tables=() if route is Route.STRUCTURED else (table,),
        time_range=time_range,
        filters=filters or PlanFilters(),
        structured_request=StructuredRequest(operation=operation, table=table, group_by=group_by),
    )


def _fact(table: str, value: object = 0, **kwargs: object) -> StructuredFact:
    return StructuredFact(
        evidence_id="Q1",
        operation=StructuredOperation.COUNT_RECORDS,
        table=table,
        value=value,
        unit="records",
        **kwargs,  # type: ignore[arg-type]
    )


class TestTheModelIsTaughtWhatItIsLookingAt:
    def test_it_learns_what_the_dataset_means(self) -> None:
        """ "incident" is a word. What it *is* here - the ticket dataset, the
        place open faults live - is not something a model can infer from a
        table name it has never seen."""
        prompt = build_prompt(
            "כמה תקלות?", package_of(_fact(INCIDENT_TABLE)), _plan(table=INCIDENT_TABLE)
        )

        assert "תקלה" in prompt
        assert "פנייה תפעולית" in prompt

    def test_it_learns_the_hebrew_and_english_names_for_it(self) -> None:
        prompt = build_prompt(
            "כמה תקלות?", package_of(_fact(INCIDENT_TABLE)), _plan(table=INCIDENT_TABLE)
        )

        for word in ("טיקטים", "incidents"):
            assert word in prompt

    def test_it_learns_which_clock_recent_means(self) -> None:
        """The distinction nothing infers: a change is placed by when it ran, a
        ticket by when it was opened."""
        change = build_prompt(
            "כמה שינויים?", package_of(_fact(CHANGE_TABLE)), _plan(table=CHANGE_TABLE)
        )
        incident = build_prompt(
            "כמה תקלות?", package_of(_fact(INCIDENT_TABLE)), _plan(table=INCIDENT_TABLE)
        )

        assert "התחלה בפועל" in change
        assert "נפתחה" in incident

    def test_it_learns_the_source_hierarchy_before_anything_else(self) -> None:
        """Present on every turn, because it governs every turn."""
        prompt = build_prompt(
            "כמה תקלות?", package_of(_fact(INCIDENT_TABLE)), _plan(table=INCIDENT_TABLE)
        )

        assert "עובדה מובנית מהמסד" in prompt
        assert "אל תענה ממקור חלש" in prompt

    def test_it_learns_that_an_incident_is_not_a_problem(self) -> None:
        prompt = build_prompt(
            "כמה תקלות?", package_of(_fact(INCIDENT_TABLE)), _plan(table=INCIDENT_TABLE)
        )

        assert "אין לבלבל עם" in prompt

    def test_it_learns_what_cloudvision_can_do(self) -> None:
        """The failure this addresses: refusing a service question CloudVision
        can answer, because nobody told the model the lookup exists."""
        prompt = build_prompt(
            "מהו שירות MongoDB",
            package_of(),
            _plan(
                table=CHANGE_TABLE,
                route=Route.HYBRID,
                filters=PlanFilters(services=("MongoDB", "a" * 32)),
            ),
        )

        assert "מה אני יכול לעשות" in prompt
        assert "לאתר שירות בקטלוג" in prompt


class TestTheBriefingIsScopedToTheQuestion:
    def test_a_service_question_gets_the_service_card(self) -> None:
        prompt = build_prompt(
            "מהו שירות MongoDB",
            package_of(),
            _plan(
                table=CHANGE_TABLE,
                route=Route.HYBRID,
                filters=PlanFilters(services=("MongoDB", "a" * 32)),
            ),
        )

        assert "קטלוג השירותים" in prompt

    def test_a_count_does_not_carry_the_field_dictionary(self) -> None:
        """Nothing in "how many" needs to know what ``db_actual_end_date``
        means, and every token spent on it is a token of attention taken from
        the evidence."""
        prompt = build_prompt(
            "כמה שינויים?", package_of(_fact(CHANGE_TABLE)), _plan(table=CHANGE_TABLE)
        )

        assert "db_actual_end_date" not in prompt

    def test_a_listing_does_carry_it(self) -> None:
        """Records are being shown, so the fields being shown need meanings."""
        listing = StructuredFact(
            evidence_id="Q1",
            operation=StructuredOperation.LIST_RECORDS,
            table=CHANGE_TABLE,
            value=[{"number": "CHG0000001", "short_description": "x"}],
            unit="records",
            contributing_count=1,
        )
        prompt = build_prompt(
            "אילו שינויים?",
            package_of(listing),
            _plan(table=CHANGE_TABLE, operation=StructuredOperation.LIST_RECORDS),
        )

        assert "db_actual_start_date" in prompt

    def test_a_state_question_carries_the_ladder_of_that_table_only(self) -> None:
        prompt = build_prompt(
            "כמה תקלות סגורות?",
            package_of(_fact(INCIDENT_TABLE)),
            _plan(table=INCIDENT_TABLE, filters=PlanFilters(states=(7,))),
        )

        assert "בהמתנה" in prompt, "the incident ladder is what the question is about"
        assert "ניתוח שורש" not in prompt, "the problem ladder rode along"

    def test_an_unrelated_dataset_gets_no_card(self) -> None:
        """The standing contract names all four datasets - a model has to know
        what CloudVision holds before it can decide anything. What it does not
        get is the *card*: the fields, the clock and the notes for a dataset
        this question is not about."""
        prompt = build_prompt(
            "כמה תקלות?", package_of(_fact(INCIDENT_TABLE)), _plan(table=INCIDENT_TABLE)
        )

        assert f"## {domain.ENTITIES[INCIDENT_TABLE].singular}" in prompt
        assert f"## {domain.ENTITIES[REQUEST_ITEM_TABLE].singular}" not in prompt


class TestTheWhatsAppBoundaryTravelsWithTheEvidence:
    def test_a_chat_excerpt_brings_its_own_limits(self) -> None:
        """The rule is in the standing instructions; the *reason* arrives with
        the evidence, so the model is told what it is holding rather than only
        what not to do with it."""
        record = RecordEvidence(
            evidence_id="S1",
            evidence_type="semantic",
            source_kind="whatsapp",
            source_table="conversation_groups",
            source_identity="1",
            excerpts=["דיברנו על התקלה"],
        )
        prompt = build_prompt(
            "מה קרה עם התקלה?",
            package_of(records=[record]),
            _plan(table=INCIDENT_TABLE, route=Route.HYBRID),
        )

        assert "שיחה" in prompt
        assert "לעולם לא מקור לגילוי פעילות" in prompt

    def test_a_turn_with_no_chat_evidence_does_not_pay_for_the_card(self) -> None:
        prompt = build_prompt(
            "כמה תקלות?", package_of(_fact(INCIDENT_TABLE)), _plan(table=INCIDENT_TABLE)
        )

        assert "לעולם לא מקור לגילוי פעילות" not in prompt


class TestZeroIsNotIgnorance:
    def test_an_empty_result_arrives_with_the_source_date(self) -> None:
        """ "No incidents in the last seven days" and "CloudVision has nothing"
        are different answers, and a bare zero reads as the second."""
        empty = _fact(INCIDENT_TABLE, 0, source_newest=datetime(2026, 9, 8, tzinfo=UTC))
        prompt = build_prompt(
            "כמה תקלות בשבוע האחרון?",
            package_of(empty),
            _plan(
                table=INCIDENT_TABLE,
                time_range=TimeRange(NOW, NOW, TimeAxis.CREATED, label="7 הימים האחרונים"),
            ),
        )

        assert "08/09/2026" in prompt
        assert "אל תאמר שאין מידע" in prompt

    def test_a_non_empty_result_carries_no_freshness_note(self) -> None:
        """The standing rule about zero stays - it governs every turn. What a
        non-empty result does not get is the per-fact annotation, because the
        executor never ran the query that would produce it."""
        prompt = build_prompt(
            "כמה תקלות?", package_of(_fact(INCIDENT_TABLE, 12)), _plan(table=INCIDENT_TABLE)
        )

        assert "אל תאמר שאין מידע" not in prompt


class TestNothingUnboundedReachesThePrompt:
    def test_a_breakdown_is_capped(self) -> None:
        """A grouping's value is a dictionary of every distinct value, and
        nothing bounded it on the way to the model. A dimension with thousands
        of values - which a larger deployment will have - would have gone into
        the context window whole."""
        buckets = {f"team-{index}": index for index in range(200)}
        fact = StructuredFact(
            evidence_id="Q1",
            operation=StructuredOperation.GROUP_COUNT,
            table=INCIDENT_TABLE,
            value=buckets,
            unit="team",
            contributing_count=sum(buckets.values()),
        )
        prompt = build_prompt(
            "כמה תקלות לפי צוות?",
            package_of(fact),
            _plan(table=INCIDENT_TABLE, operation=StructuredOperation.GROUP_COUNT),
        )

        assert "team-199" in prompt, "the largest buckets should be the ones shown"
        assert "team-0" not in prompt, "every bucket reached the prompt"
        assert "ועוד" in prompt, "the reader is not told the list was cut"

    def test_a_small_breakdown_is_untouched(self) -> None:
        fact = StructuredFact(
            evidence_id="Q1",
            operation=StructuredOperation.GROUP_COUNT,
            table=INCIDENT_TABLE,
            value={"סגור": 35, "בטיפול": 29},
            unit="state",
            contributing_count=64,
        )
        prompt = build_prompt(
            "כמה תקלות לפי סטטוס?",
            package_of(fact),
            _plan(table=INCIDENT_TABLE, operation=StructuredOperation.GROUP_COUNT),
        )

        assert "ועוד" not in prompt
        assert "בטיפול" in prompt


class TestProviderIndependence:
    """Nothing the model is taught depends on which model it is."""

    @pytest.mark.parametrize("vendor", ["qwen", "llama", "mistral", "gpt", "claude"])
    def test_the_prompt_names_no_vendor(self, vendor: str) -> None:
        prompt = build_prompt(
            "כמה תקלות?", package_of(_fact(INCIDENT_TABLE)), _plan(table=INCIDENT_TABLE)
        )

        assert vendor not in prompt.lower()

    def test_the_knowledge_is_readable_without_building_a_prompt(self) -> None:
        """A different consumer - tool schemas, a fine-tuning corpus, another
        serialization - reads the same objects rather than parsing this text."""
        from app.services.assistant import domain

        entity = domain.ENTITIES[SERVICE_TABLE]
        assert entity.meaning
        assert entity.hebrew
        assert domain.CAPABILITIES
