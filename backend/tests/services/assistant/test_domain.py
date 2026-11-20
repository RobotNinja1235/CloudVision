"""The domain handbook as a contract, not as prose.

These tests treat CloudVision's durable knowledge the way the rest of the suite
treats its queries: as something that can be wrong, and therefore as something
worth pinning. Nothing here asserts a sentence character-for-character - a
handbook that cannot be reworded is a handbook nobody will maintain. What they
assert is that the *knowledge* is present, internally consistent, and agrees
with the code that acts on it.

The failure they exist to prevent is the one the handbook itself exists to
prevent: a beautiful document that drifts away from the implementation, so the
model is taught one thing and the executor does another. Every derived fact
below is checked against its source rather than restated here, which is what
makes drift a red test instead of a wrong answer.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.models.servicenow import (
    CHANGE_TABLE,
    CHANGE_U_STATE_LABELS,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    SERVICE_TABLE,
)
from app.services.assistant import domain, planner, rendering
from app.services.assistant.identifiers import NUMBER_PREFIXES
from app.services.assistant.plans import STRUCTURED_TABLES, GroupDimension, TimeAxis
from app.services.assistant.structured_queries import default_axis, supports_dimension
from app.services.search.builders import WHATSAPP_PROJECTION_TABLE


class TestEveryDatasetIsDescribed:
    def test_every_structured_table_has_an_entity(self) -> None:
        """A dataset the planner can query and the handbook cannot explain is a
        dataset the model has to guess about."""
        described = {entity.table for entity in domain.QUERYABLE}
        assert described == set(STRUCTURED_TABLES)

    def test_the_service_catalogue_is_first_class(self) -> None:
        """It is not a search corpus. "מהו שירות MongoDB" is a catalogue lookup,
        and the model has to know that before it can choose it."""
        assert SERVICE_TABLE in domain.ENTITIES
        assert domain.ENTITIES[SERVICE_TABLE].authority is domain.Authority.STRUCTURED

    def test_every_relationship_points_somewhere_real(self) -> None:
        for entity in domain.ENTITIES.values():
            for relationship in entity.relationships:
                assert relationship.to in domain.ENTITIES, (
                    f"{entity.key} claims a relationship to unknown {relationship.to}"
                )

    def test_every_confusion_names_a_real_entity(self) -> None:
        for entity in domain.ENTITIES.values():
            for other in entity.distinct_from:
                assert other in domain.ENTITIES


class TestIncidentIsNotProblem:
    """The distinction the whole vocabulary turns on.

    The two were routed the wrong way round once already, and the symptom was a
    correct number over the wrong dataset - nothing in the answer showed it.
    """

    def test_they_are_separate_entities_with_separate_words(self) -> None:
        incident = domain.ENTITIES[INCIDENT_TABLE]
        problem = domain.ENTITIES[PROBLEM_TABLE]

        assert not set(incident.hebrew) & set(problem.hebrew)
        assert not set(incident.english) & set(problem.english)

    def test_the_handbook_says_so_out_loud(self) -> None:
        """Not left to be inferred from two definitions sitting near each other."""
        assert PROBLEM_TABLE in domain.ENTITIES[INCIDENT_TABLE].distinct_from
        assert INCIDENT_TABLE in domain.ENTITIES[PROBLEM_TABLE].distinct_from

    @pytest.mark.parametrize("word", ["טיקט", "טיקטים"])
    def test_a_ticket_word_names_the_incident_dataset(self, word: str) -> None:
        assert word in domain.ENTITIES[INCIDENT_TABLE].hebrew

    @pytest.mark.parametrize("word", ["תקלה", "תקלות", "בעיה", "בעיות"])
    def test_a_problem_word_names_the_problem_dataset(self, word: str) -> None:
        assert word in domain.ENTITIES[PROBLEM_TABLE].hebrew

    def test_their_state_ladders_are_different(self) -> None:
        """Same column name, different enumerations. 3 is "בהמתנה" on an
        incident and does not exist on a problem at all."""
        incident = domain.ENTITIES[INCIDENT_TABLE].states
        problem = domain.ENTITIES[PROBLEM_TABLE].states
        assert set(incident) != set(problem)
        assert not set(incident) & set(problem)


class TestOneSourceOfTruth:
    """Derived, not restated. Drift here is a red test rather than a wrong answer."""

    def test_the_planner_routes_by_the_handbook(self) -> None:
        assert planner._TABLE_WORDS is domain.ENTITY_WORDS

    def test_the_renderer_names_answers_from_the_handbook(self) -> None:
        assert rendering.TABLE_NOUNS is domain.ENTITY_NOUNS

    def test_the_state_ladders_are_the_words_the_pages_say(self) -> None:
        """An activity's is its own ``u_state`` ladder; the other three are what the Cloud
        Statistics page of the table calls each state - the stage its rail draws it at."""
        assert domain.ENTITIES[CHANGE_TABLE].states == dict(CHANGE_U_STATE_LABELS)
        # A ticket Resolved and Closed are both "נסגר": the last shape of the Tickets rail.
        assert domain.ENTITIES[INCIDENT_TABLE].states == {
            1: "חדש",
            2: "בטיפול",
            3: "בהמתנה",
            4: "ממתין לפונה",
            6: "נסגר",
            7: "נסגר",
            8: "בוטל",
        }
        problems = domain.ENTITIES[PROBLEM_TABLE].states
        assert set(problems.values()) == {"בתחקור", "נפתר"}
        assert problems[106] == problems[107] == "נפתר"
        assert problems[101] == "בתחקור"

    def test_the_number_prefixes_come_from_the_identifier_parser(self) -> None:
        for prefix, table in NUMBER_PREFIXES.items():
            assert domain.ENTITIES[table].number_prefix == prefix

    def test_the_time_axes_come_from_the_executor(self) -> None:
        for entity in domain.QUERYABLE:
            assert entity.default_time_axis is default_axis(str(entity.table))

    def test_the_dimensions_come_from_the_executor(self) -> None:
        for entity in domain.QUERYABLE:
            for dimension in GroupDimension:
                expected = supports_dimension(str(entity.table), dimension)
                assert (dimension in entity.dimensions) is expected


class TestTimeSemantics:
    def test_an_activity_is_placed_by_when_it_ran(self) -> None:
        """A change opened in June and executed in August happened in August."""
        assert domain.ENTITIES[CHANGE_TABLE].default_time_axis is TimeAxis.ACTIVITY_START

    @pytest.mark.parametrize("table", [INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE])
    def test_a_ticket_is_placed_by_when_it_was_opened(self, table: str) -> None:
        """A ticket has no execution window, so the only honest clock is the
        one that says when somebody raised it."""
        assert domain.ENTITIES[table].default_time_axis is TimeAxis.CREATED

    def test_the_two_are_not_the_same_clock(self) -> None:
        assert (
            domain.ENTITIES[CHANGE_TABLE].default_time_axis
            is not domain.ENTITIES[INCIDENT_TABLE].default_time_axis
        )


class TestSourceAuthority:
    def test_structured_outranks_everything(self) -> None:
        assert domain.AUTHORITY_ORDER[0] is domain.Authority.STRUCTURED

    def test_inference_is_last(self) -> None:
        assert domain.AUTHORITY_ORDER[-1] is domain.Authority.INFERENCE

    def test_a_correlated_link_outranks_a_similar_paragraph(self) -> None:
        """Something deterministic decided the first; ranking decided the second."""
        order = domain.AUTHORITY_ORDER
        assert order.index(domain.Authority.CORRELATED) < order.index(domain.Authority.SEMANTIC)

    def test_the_mirror_is_structured_and_whatsapp_is_not(self) -> None:
        assert domain.ENTITIES[INCIDENT_TABLE].authority is domain.Authority.STRUCTURED
        assert domain.ENTITIES[WHATSAPP_PROJECTION_TABLE].authority is domain.Authority.SEMANTIC

    def test_a_whatsapp_link_to_an_incident_is_correlated_not_structured(self) -> None:
        """It is a stored link, so it may enrich. It is not a row, so it may not
        establish that anything happened."""
        links = {
            relationship.to: relationship
            for relationship in domain.ENTITIES[WHATSAPP_PROJECTION_TABLE].relationships
        }
        assert links[INCIDENT_TABLE].authority is domain.Authority.CORRELATED


class TestWhatsAppBoundary:
    def test_a_conversation_is_not_a_dataset_a_question_can_count(self) -> None:
        assert not domain.ENTITIES[WHATSAPP_PROJECTION_TABLE].is_queryable

    def test_it_is_marked_apart_from_the_records_it_could_be_mistaken_for(self) -> None:
        whatsapp = domain.ENTITIES[WHATSAPP_PROJECTION_TABLE]
        assert CHANGE_TABLE in whatsapp.distinct_from
        assert INCIDENT_TABLE in whatsapp.distinct_from

    def test_the_change_entity_says_activities_are_not_discovered_from_chat(self) -> None:
        card = domain.entity_card(CHANGE_TABLE)
        assert "וואטסאפ" in card


class TestCapabilities:
    """What CloudVision can do, said out loud.

    Asked "מהו שירות MongoDB", the assistant once answered that it had no access
    to service information while MongoDB sat in the catalogue under BSN0001058.
    A model cannot reach for a capability nobody mentioned.
    """

    def test_every_capability_names_real_entities(self) -> None:
        for capability in domain.CAPABILITIES:
            assert capability.entities, f"{capability.key} applies to nothing"
            for key in capability.entities:
                assert key in domain.ENTITIES

    def test_a_service_lookup_is_advertised(self) -> None:
        keys = {capability.key for capability in domain.CAPABILITIES}
        assert "lookup_service" in keys

    def test_no_capability_promises_a_filter_its_table_lacks(self) -> None:
        """``sc_req_item`` has no service column. Promising the filter there
        would make the model offer something the executor refuses."""
        by_key = {capability.key: capability for capability in domain.CAPABILITIES}
        assert REQUEST_ITEM_TABLE not in by_key["filter_service"].entities
        assert INCIDENT_TABLE in by_key["filter_service"].entities

    def test_a_named_state_is_offered_where_a_ladder_is_known(self) -> None:
        """A request has its six confirmed states since the owner listed them (2026-10-16); a
        table with no ladder in the registry is still not offered a state filter."""
        by_key = {capability.key: capability for capability in domain.CAPABILITIES}
        assert REQUEST_ITEM_TABLE in by_key["filter_state"].entities

    def test_open_and_closed_are_offered_everywhere(self) -> None:
        """``active`` is a documented source fact, so the lifecycle question is
        answerable even where the state ladder is not."""
        by_key = {capability.key: capability for capability in domain.CAPABILITIES}
        assert REQUEST_ITEM_TABLE in by_key["filter_lifecycle"].entities

    def test_averages_are_offered_only_on_changes(self) -> None:
        by_key = {capability.key: capability for capability in domain.CAPABILITIES}
        assert by_key["average"].entities == (CHANGE_TABLE,)


class TestBriefingIsComposedNotDumped:
    """Requirement of the design: send what this question needs, not the book.

    The handbook is thousands of tokens. Sending all of it on every turn pushes
    the evidence further from the model's attention and buys latency with it.
    """

    def test_a_service_question_does_not_carry_the_incident_ladder(self) -> None:
        text = domain.briefing([SERVICE_TABLE])
        assert "שירות" in text
        assert "בהמתנה" not in text, "an unrelated state ladder rode along"

    def test_an_incident_question_does_not_carry_the_change_field_dictionary(self) -> None:
        text = domain.briefing([INCIDENT_TABLE])
        assert "db_actual_start_date" not in text

    def test_states_arrive_only_when_the_question_is_about_a_state(self) -> None:
        without = domain.briefing([INCIDENT_TABLE], include_states=False)
        with_states = domain.briefing([INCIDENT_TABLE], include_states=True)
        assert "בהמתנה" not in without
        assert "בהמתנה" in with_states

    def test_a_request_carries_its_six_confirmed_states(self) -> None:
        """A request's ladder is the owner's (USER_CONFIRMED), so the briefing gives it - and no
        longer says the ladder was not verified, which it told the model for as long as the table
        had no words (the table under the answer shows these words)."""
        text = domain.briefing([REQUEST_ITEM_TABLE], include_states=True)
        # The words the Requests page says (the stage each state is drawn at), not the registry's.
        assert "6=ממתין לפונה" in text
        assert "1=נפתחה" in text
        assert "3=נסגרה" in text
        assert "לא אומת" not in text

    def test_a_table_with_no_ladder_says_so_rather_than_going_quiet(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Silence would read as "no states here". The truth would be "CloudVision has no words
        for them", which is why a named state is refused - said for a table that lacks a ladder."""
        monkeypatch.setattr(domain, "state_ladder", lambda table: {})
        text = domain.briefing([REQUEST_ITEM_TABLE], include_states=True)
        assert "לא אומת" in text

    def test_the_briefing_names_the_clock(self) -> None:
        text = domain.briefing([CHANGE_TABLE])
        assert "לאחרונה" in text

    def test_an_unknown_key_is_skipped_rather_than_raising(self) -> None:
        """A plan naming a corpus the handbook has no card for should degrade to
        less knowledge, never to a failed turn."""
        assert domain.briefing(["not_a_table"]) == ""


class TestTheWrittenDocumentKeepsUp:
    """The document explains the structure; the structure is the authority.

    A handbook maintained as prose beside the code drifts away from the code,
    and then the model is taught one thing while the executor does another. This
    is the cheapest possible guard against that: a dataset added to the code and
    not to the document fails here rather than going unmentioned for a year.
    """

    @staticmethod
    def _document() -> str:
        path = (
            Path(__file__).resolve().parents[3].parent
            / "docs"
            / "architecture"
            / "AI_DOMAIN_HANDBOOK.md"
        )
        return path.read_text(encoding="utf-8")

    def test_it_exists_where_the_code_says_it_does(self) -> None:
        assert self._document().startswith("# The CloudVision Domain Handbook")

    @pytest.mark.parametrize("key", sorted(entity.key for entity in domain.QUERYABLE))
    def test_every_queryable_dataset_is_named_in_it(self, key: str) -> None:
        assert key in self._document()

    def test_the_service_catalogue_is_named_in_it(self) -> None:
        assert SERVICE_TABLE in self._document()

    def test_it_points_at_the_module_that_holds_the_knowledge(self) -> None:
        """So a reader who wants the authority knows where to go."""
        assert "domain.py" in self._document()
