"""A problem in the company's profile: its text is ``u_internal_info``, and 101 / 102 are both
"in investigation".

Two things the owner stated and one consequence of them, asserted wherever a problem's words or
status reach a person or the model:

* the description is the registry's **bound** column - ``u_internal_info`` in the company's
  profile, the standard ``description`` in the development instance - for the search document, the
  assistant's text search and snippets, and the nature classification; the other column is never a
  silent fallback. The dialog is the one place that says more (owner, 2026-10-27): its description
  is the bound text with the operational significance and the details of the reason two lines
  under it, and ``u_internal_info`` last - see ``test_record_dialog.TestAProblem``;
* ``101`` (Open) and ``102`` (Investigating) are one word, "בתחקור", ``107`` is "סגור", and the raw
  state is kept so the two are still told apart;
* so a question about problems "in investigation" is both states, not the first it meets.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import PROBLEM_TABLE, Problem
from app.services.analytics import problem_activity
from app.services.assistant import vocabulary as assistant_vocabulary
from app.services.assistant.planner import PlanningContext, plan
from app.services.assistant.plans import PlanFilters, StructuredOperation, StructuredRequest
from app.services.assistant.structured_queries import execute
from app.services.dashboards import details
from app.services.record_facts import problem_nature
from app.services.search.builders import build_problem_document
from app.services.servicenow import registry, vocabulary
from tests.schema.test_record_facts import ScriptedModel, nature_service

pytestmark = pytest.mark.integration

MOMENT = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
NETWORK = {"category": "network", "confidence": 0.9, "reason": "fabric resets"}


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text("TRUNCATE problem, record_classifications RESTART IDENTITY CASCADE")
            )

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


@pytest.fixture
def company() -> Iterator[None]:
    with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
        yield


def add(
    factory: sessionmaker[Session], seed: str, *, state: int | None = 101, **fields: object
) -> Problem:
    values: dict[str, object] = {
        "sys_id": seed * 32,
        "number": f"PRB{seed * 6}",
        "short_description": f"problem {seed}",
        "sys_updated_on": MOMENT,
        "opened_at": MOMENT,
        "state": state,
        "description": "STANDARD description text",
        "u_internal_info": "INTERNAL info text",
        **fields,
    }
    row = Problem(**values)
    with factory() as session, session.begin():
        session.add(row)
    return row


class TestTheDescriptionIsTheBoundColumn:
    def test_the_binding_is_the_profiles(self, company: None) -> None:
        assert vocabulary.problem_description_column() == "u_internal_info"
        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
            assert vocabulary.problem_description_column() == "description"

    def test_the_dialog_shows_u_internal_info_in_the_company(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        add(factory, "a")

        with factory() as session:
            shown = details.problem(session, "a" * 32)

        assert shown is not None
        assert shown["description"] == "INTERNAL info text"

    def test_the_dialog_starts_with_the_standard_description_in_the_development_instance(
        self, factory: sessionmaker[Session]
    ) -> None:
        add(factory, "a")

        with factory() as session:
            shown = details.problem(session, "a" * 32)

        assert shown is not None
        # The standard description, then the company's text two lines under it: the owner's join.
        assert shown["description"] == "STANDARD description text\n\nINTERNAL info text"
        assert shown["names"]["description"] == "description + u_internal_info"

    def test_an_empty_internal_info_is_empty_and_not_the_standard_text(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        add(factory, "a", u_internal_info=None)
        add(factory, "b", u_internal_info="   ")

        with factory() as session:
            first = details.problem(session, "a" * 32)
            second = details.problem(session, "b" * 32)

        assert first is not None and first["description"] is None
        assert second is not None and second["description"] is None

    def test_the_analytics_detail_agrees(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        add(factory, "a")

        with factory() as session:
            record = problem_activity.detail(session, "a" * 32)

        assert record is not None and record["description"] == "INTERNAL info text"

    def test_the_search_document_holds_the_bound_text_only(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        row = add(factory, "a")

        document = build_problem_document(row)

        assert "INTERNAL info text" in document.text
        assert "STANDARD description text" not in document.text

    def test_the_search_document_version_moved_with_the_source_of_its_text(self) -> None:
        from app.services.search.builders import PROBLEM_DOCUMENT_VERSION

        assert PROBLEM_DOCUMENT_VERSION != "search-problem-v1"

    def test_a_snippet_in_the_assistant_comes_from_it(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        add(factory, "a")

        with factory() as session:
            fact = execute(
                session,
                StructuredRequest(StructuredOperation.LIST_RECORDS, PROBLEM_TABLE, limit=5),
                filters=PlanFilters(),
                time_range=None,
            )

        assert fact.value[0]["description"] == "INTERNAL info text"

    def test_a_word_only_the_standard_field_holds_does_not_match(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        add(factory, "a", description="only-in-the-standard-field")
        add(factory, "b", u_internal_info="only-in-internal-info")

        with factory() as session:
            standard = execute(
                session,
                StructuredRequest(StructuredOperation.COUNT_RECORDS, PROBLEM_TABLE),
                filters=PlanFilters(text_terms=("only-in-the-standard-field",)),
                time_range=None,
            )
            internal = execute(
                session,
                StructuredRequest(StructuredOperation.COUNT_RECORDS, PROBLEM_TABLE),
                filters=PlanFilters(text_terms=("only-in-internal-info",)),
                time_range=None,
            )

        assert standard.value == 0 and internal.value == 1


class TestTheNatureReadsTheBoundText:
    def test_the_classifier_is_shown_u_internal_info_and_not_the_standard_text(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        add(factory, "a")
        model = ScriptedModel(NETWORK)

        problem_nature_service = nature_service(factory, model, now=MOMENT)
        problem_nature_service.run()

        assert len(model.prompts) == 1
        assert "INTERNAL info text" in model.prompts[0]
        assert "STANDARD description text" not in model.prompts[0]

    def test_a_change_of_the_irrelevant_column_does_not_ask_the_model_again(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        add(factory, "a")
        model = ScriptedModel(NETWORK)
        service = nature_service(factory, model, now=MOMENT)
        service.run()

        with factory() as session, session.begin():
            session.execute(text("UPDATE problem SET description = 'something else entirely'"))
        service.run()

        assert len(model.prompts) == 1  # the standard column is not what was classified

    def test_a_change_of_the_internal_info_does_ask_it_again(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        add(factory, "a")
        model = ScriptedModel(NETWORK)
        service = nature_service(factory, model, now=MOMENT)
        service.run()

        with factory() as session, session.begin():
            session.execute(text("UPDATE problem SET u_internal_info = 'a new account'"))
        service.run()

        assert len(model.prompts) == 2
        assert "a new account" in model.prompts[1]

    def test_the_classifier_module_asks_the_registry_not_a_column_name(self) -> None:
        import inspect

        source = inspect.getsource(problem_nature.ProblemNatureService._owed)
        assert "problem_description_of" in source
        assert "Problem.description" not in source


class TestOneAndOnTwoAreInvestigation:
    def test_the_ladder_in_the_company(self, company: None) -> None:
        assert vocabulary.state_ladder("problem", hebrew=True) == {
            101: "בתחקור",
            102: "בתחקור",
            106: "נפתר",
            107: "סגור",
        }
        assert vocabulary.state_ladder("problem", hebrew=False) == {
            101: "Open",
            102: "Investigating",
            106: "Resolved",
            107: "Closed",
        }

    def test_the_analytics_label_keeps_the_two_apart_by_their_source_words(
        self, company: None
    ) -> None:
        assert problem_activity.state_label(101) == ("בתחקור", "Open")
        assert problem_activity.state_label(102) == ("בתחקור", "Investigating")
        assert problem_activity.state_label(107) == ("סגור", "Closed")

    def test_a_state_the_company_does_not_list_is_its_number_and_nothing_else(
        self, company: None
    ) -> None:
        assert problem_activity.state_label(103) == ("מצב 103", None)

    def test_the_raw_state_is_kept_whatever_the_label(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        add(factory, "a", state=101)
        add(factory, "b", state=102)

        with factory() as session:
            first = problem_activity.detail(session, "a" * 32)
            second = problem_activity.detail(session, "b" * 32)

        assert first is not None and second is not None
        assert (first["state"], second["state"]) == (101, 102)
        assert first["state_label"] == second["state_label"] == "בתחקור"
        assert (first["state_display_value"], second["state_display_value"]) == (
            "Open",
            "Investigating",
        )

    def test_a_question_about_problems_in_investigation_is_both_states(self, company: None) -> None:
        assert assistant_vocabulary.states("כמה תקלות בתחקור", PROBLEM_TABLE) == (101, 102)
        assert assistant_vocabulary.states("תקלות שנמצאות בתחקור", PROBLEM_TABLE) == (101, 102)

    def test_closed_is_a_lifecycle_word_and_not_a_state_phrase(self, company: None) -> None:
        assert assistant_vocabulary.states("כמה תקלות סגורות", PROBLEM_TABLE) == ()

    def test_the_count_of_problems_in_investigation_includes_both(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        add(factory, "a", state=101)
        add(factory, "b", state=102)
        add(factory, "c", state=107)

        with factory() as session:
            fact = execute(
                session,
                StructuredRequest(StructuredOperation.COUNT_RECORDS, PROBLEM_TABLE),
                filters=PlanFilters(states=(101, 102)),
                time_range=None,
            )

        assert fact.value == 2

    def test_the_development_instance_keeps_its_own_ladder(self) -> None:
        assert problem_activity.state_label(102) == ("בהערכה", "Assess")
        assert assistant_vocabulary.states("תקלות בהערכה", PROBLEM_TABLE) == (102,)

    def test_the_planner_filters_on_both(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        """End to end through the planner: the words become the two codes."""
        with factory() as session:
            planned = plan(
                session, "כמה תקלות בתחקור", PlanningContext(timezone="Asia/Jerusalem", now=MOMENT)
            )

        assert planned.structured_request is not None
        assert planned.structured_request.table == PROBLEM_TABLE
        assert planned.filters.states == (101, 102)


class TestTheNatureReadsTheRecordsOwnReasonAndImpactAsContext:
    """The registry names the fields a classifier may read; they are context, not the answer."""

    def row(self, factory: sessionmaker[Session], **fields: object) -> None:
        add(
            factory,
            "a",
            u_reason_incident="3",
            attributes={
                "reason_details": "disk failure on node 7",
                "impact_list": {"values": ["3"], "label": "השבתה מלאה"},
                "monitored": True,
            },
            **fields,
        )

    def test_they_are_in_the_prompt_as_source_fields(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        self.row(factory)
        model = ScriptedModel(NETWORK)

        nature_service(factory, model, now=MOMENT).run()

        prompt = model.prompts[0]
        assert "SOURCE FIELDS" in prompt
        assert "disk failure on node 7" in prompt
        assert "תקלה תשתיתית" in prompt  # the recorded reason, said as the dialog says it
        assert "השבתה מלאה" in prompt

    def test_the_instructions_forbid_repeating_them_as_the_answer(self) -> None:
        assert "SOURCE FIELDS" in problem_nature.SYSTEM_INSTRUCTIONS
        assert "never repeat one as the category" in problem_nature.SYSTEM_INSTRUCTIONS

    def test_a_change_of_an_input_asks_again(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        self.row(factory)
        model = ScriptedModel(NETWORK)
        service = nature_service(factory, model, now=MOMENT)
        service.run()

        with factory() as session, session.begin():
            session.execute(text("UPDATE problem SET u_reason_incident = '1'"))
        service.run()

        assert len(model.prompts) == 2 and "טעות אנוש" in model.prompts[1]

    def test_a_field_that_is_not_an_input_does_not(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        self.row(factory)
        model = ScriptedModel(NETWORK)
        service = nature_service(factory, model, now=MOMENT)
        service.run()

        with factory() as session, session.begin():
            session.execute(
                text(
                    "UPDATE problem SET attributes = jsonb_set(attributes, '{monitored}', 'false')"
                )
            )
        service.run()

        assert len(model.prompts) == 1  # whether it was seen by monitoring is not evidence of kind

    def test_the_source_fields_alone_are_not_enough_to_place_a_fault(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        self.row(factory, short_description=None, u_internal_info=None)
        model = ScriptedModel(NETWORK)

        nature_service(factory, model, now=MOMENT).run()

        assert model.prompts == []

    def test_the_model_cannot_overwrite_what_the_source_recorded(
        self, factory: sessionmaker[Session], company: None
    ) -> None:
        self.row(factory)

        nature_service(factory, ScriptedModel(NETWORK), now=MOMENT).run()

        with factory() as session:
            reason = session.execute(text("SELECT u_reason_incident FROM problem")).scalar_one()
        assert reason == "3"  # the nature is a separate, derived row
