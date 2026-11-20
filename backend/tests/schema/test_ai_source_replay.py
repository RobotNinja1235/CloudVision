"""CV-15.8-CP-001: a reopened answer must cite what the live answer cited.

The AI page renders a source card from the payload the turn returned - its
title, its score, which chunks matched, the structured value and the filters
that produced it. History is not a summary of that turn; it is that turn. If
reopening a conversation returns a thinner object than the live answer did, the
same answer is presented two different ways depending on how the reader arrived
at it, and the difference is invisible until someone compares them.

So the comparison here is against the live serialisation itself, not against a
dictionary copied out of the replay code. A projection can only be checked
against the thing it projects.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.assistant import conversations, sessions
from app.services.assistant.evidence import EvidencePackage, RecordEvidence
from app.services.assistant.plans import PlanFilters, StructuredOperation, TimeRange
from app.services.assistant.structured_queries import StructuredFact

pytestmark = pytest.mark.integration


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM ai_message_sources"))
            connection.execute(text("DELETE FROM ai_messages"))
            connection.execute(text("DELETE FROM ai_conversations"))

    wipe()
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)
    wipe()


def record(evidence_id: str, identity: str, *, reference: str, title: str) -> RecordEvidence:
    """A retrieved record carrying every field the card can render."""
    return RecordEvidence(
        evidence_id=evidence_id,
        evidence_type="semantic",
        source_kind="servicenow",
        source_table="change_request",
        source_identity=identity,
        source_reference=reference,
        title=title,
        source_timestamp=datetime(2026, 8, 19, 12, 30, tzinfo=UTC),
        search_generation_id=5,
        search_document_id=4321,
        chunk_indexes=[0, 2],
        excerpts=["a matching passage"],
        score=0.8125,
        metadata={"table_label": "פעילויות", "u_state": -1},
    )


def fact(evidence_id: str) -> StructuredFact:
    """An aggregate, with a real value and the filters that produced it."""
    return StructuredFact(
        evidence_id=evidence_id,
        operation=StructuredOperation.COUNT_RECORDS,
        table="incident",
        value=17,
        unit="records",
        time_range=TimeRange(
            start=datetime(2026, 8, 1, tzinfo=UTC),
            end=datetime(2026, 9, 1, tzinfo=UTC),
            label="אוגוסט",
        ),
        filters=PlanFilters(teams=("Software",)),
        contributing_count=17,
        representative=({"number": "INC0010132"},),
    )


def turn(
    factory: sessionmaker[Session],
    conversation_id: int | None,
    question: str,
    package: EvidencePackage,
) -> int:
    """One assistant turn, written through the production writer."""
    with factory() as session:
        conversation = conversations.ensure(session, conversation_id, question)
        new_id = conversation.id
        conversations.append_turn(
            session,
            new_id,
            question=question,
            answer="תשובה",
            route="semantic",
            status="answered",
            package=package,
            cited=[item.evidence_id for item in package.records]
            + [item.evidence_id for item in package.facts],
            model_id="test",
            latency_ms=3,
            insufficient_evidence=False,
            timings={},
        )
        session.commit()
    return new_id


def replayed(factory: sessionmaker[Session], conversation_id: int) -> list[list[dict]]:
    """Each assistant answer's sources, as reopening the conversation returns them."""
    with factory() as session:
        detail = sessions.session_detail(session, conversation_id)
    assert detail is not None
    return [
        list(message["sources"])  # type: ignore[index]
        for message in detail["messages"]  # type: ignore[union-attr]
        if message["role"] == "assistant"  # type: ignore[index]
    ]


class TestAReopenedAnswerCitesWhatTheLiveAnswerCited:
    """Two answers, different evidence, compared field for field."""

    def packages(self) -> tuple[EvidencePackage, EvidencePackage]:
        first = EvidencePackage(
            records=[record("S1", "a" * 32, reference="CHG0030162", title="שדרוג ברוקר")],
            facts=[fact("S2")],
        )
        second = EvidencePackage(
            records=[record("S1", "b" * 32, reference="CHG0030199", title="החלפת אשכול")],
        )
        return first, second

    def test_every_live_field_survives_the_round_trip(self, factory: sessionmaker[Session]) -> None:
        first, second = self.packages()
        conversation_id = turn(factory, None, "ראשונה", first)
        turn(factory, conversation_id, "שנייה", second)

        answers = replayed(factory, conversation_id)

        assert len(answers) == 2
        for package, sources in zip([first, second], answers, strict=True):
            live = [item.as_dict() for item in package.records] + [
                item.as_dict() for item in package.facts
            ]
            assert sources == live

    def test_the_structured_fact_keeps_its_value_and_filters(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The fields a reader uses to judge an aggregate.

        A count with no value, no filters and no contributing count is not a
        weaker citation - it is an unreadable one.
        """
        first, _ = self.packages()
        conversation_id = turn(factory, None, "ראשונה", first)

        structured = [s for s in replayed(factory, conversation_id)[0] if s["evidence_id"] == "S2"]

        assert len(structured) == 1
        assert structured[0]["value"] == 17
        assert structured[0]["contributing_count"] == 17
        assert structured[0]["filters"]["teams"] == ["Software"]
        assert structured[0]["operation"] == str(StructuredOperation.COUNT_RECORDS)

    def test_the_record_keeps_what_the_card_draws(self, factory: sessionmaker[Session]) -> None:
        first, _ = self.packages()
        conversation_id = turn(factory, None, "ראשונה", first)

        card = [s for s in replayed(factory, conversation_id)[0] if s["evidence_id"] == "S1"][0]

        assert card["title"] == "שדרוג ברוקר"
        assert card["source_kind"] == "servicenow"
        assert card["score"] == 0.8125
        assert card["chunk_indexes"] == [0, 2]
        assert card["search_document_id"] == 4321
        assert card["metadata"]["table_label"] == "פעילויות"
        assert card["source_timestamp"] == "2026-08-19T12:30:00+00:00"

    def test_each_answer_keeps_its_own_evidence(self, factory: sessionmaker[Session]) -> None:
        """No leakage between messages, and no duplicates."""
        first, second = self.packages()
        conversation_id = turn(factory, None, "ראשונה", first)
        turn(factory, conversation_id, "שנייה", second)

        answers = replayed(factory, conversation_id)

        assert [s["source_identity"] for s in answers[0] if "source_identity" in s] == ["a" * 32]
        assert [s["source_identity"] for s in answers[1] if "source_identity" in s] == ["b" * 32]
        assert len(answers[1]) == 1

    def test_a_historical_row_without_a_payload_is_still_readable(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Rows written before the payload existed must not break, or lie.

        They carry the columns they always carried and nothing invented: a
        field the row never stored comes back absent, not as a plausible
        default.
        """
        first, _ = self.packages()
        conversation_id = turn(factory, None, "ראשונה", first)
        with factory() as session:
            session.execute(text("UPDATE ai_message_sources SET metadata = '{}'::jsonb"))
            session.commit()

        sources = replayed(factory, conversation_id)[0]

        card = [s for s in sources if s["evidence_id"] == "S1"][0]
        assert card["source_kind"] == "servicenow"
        assert card["source_reference"] == "CHG0030162"
        # Never stored on this row, so never guessed.
        assert card.get("title") is None
        assert "value" not in [key for key in card if key == "value" and card[key] == 0]


def activities_listing() -> StructuredFact:
    """A table of activities, as the executor builds it: one waiting to run, one finished."""
    waiting = {
        "sys_id": "w" * 32,
        "number": "CHG0030116",
        "short_description": "העברת שירות תורים",
        "state": -3,
        "state_label": None,
        "planned_start": "2026-10-25T04:00:00+00:00",
        # What ChangeForge copies in from the plan: not a start in fact.
        "actual_start": "2026-10-25T04:00:00+00:00",
        "actual_end": None,
    }
    finished = {
        "sys_id": "f" * 32,
        "number": "CHG0030089",
        "short_description": "שדרוג",
        "state": 3,
        "state_label": None,
        "planned_start": "2026-10-07T07:00:00+00:00",
        "actual_start": "2026-10-07T07:00:00+00:00",
        "actual_end": "2026-10-07T09:45:00+00:00",
    }
    return StructuredFact(
        evidence_id="Q1",
        operation=StructuredOperation.LIST_RECORDS,
        table="change_request",
        value=[waiting, finished],
        unit="records",
        contributing_count=2,
        representative=(waiting, finished),
    )


class TestAReopenedTableIsDrawnAsANewOneIs:
    """The table's own words and columns do not depend on when the answer was written.

    An answer written before the table said "ממתין לביצוע" stored ``-3`` and no word, and one
    written before it knew which activities had started stored whatever ``db_actual_start_date``
    held. Reopened, it is brought to what a new answer says - the word from the ladder in use now,
    a start in fact only for an activity that has started, and the table's columns.
    """

    def test_a_new_listing_carries_its_columns(self, factory: sessionmaker[Session]) -> None:
        package = EvidencePackage(facts=[activities_listing()])
        conversation_id = turn(factory, None, "פעילויות", package)

        card = replayed(factory, conversation_id)[0][0]

        assert [column["key"] for column in card["columns"]] == [
            "number",
            "name",
            "status",
            "team",
            "service",
            "planned_start",
            "actual_start",
        ]

    def test_an_old_listing_is_labelled_and_given_its_columns_on_the_way_out(
        self, factory: sessionmaker[Session]
    ) -> None:
        package = EvidencePackage(facts=[activities_listing()])
        conversation_id = turn(factory, None, "פעילויות", package)
        with factory() as session:
            # As it was stored before the columns existed.
            session.execute(
                text("UPDATE ai_message_sources SET metadata = metadata #- '{payload,columns}'")
            )
            session.commit()

        card = replayed(factory, conversation_id)[0][0]

        waiting, finished = card["value"]
        assert waiting["state_label"] == "ממתין לביצוע"
        assert finished["state_label"] == "הסתיים"
        # The rows are as they were stored; the column says when the start in fact is drawn.
        assert waiting["actual_start"] == "2026-10-25T04:00:00+00:00"
        assert finished["actual_start"] == "2026-10-07T07:00:00+00:00"
        assert finished["actual_end"] == "2026-10-07T09:45:00+00:00"
        assert card["columns"][-1]["field"] == "actual_start"
        assert card["columns"][-1]["visible_when"] == {"field": "state", "in": [-1, 3]}
        # The same rows are the representatives, labelled the same way.
        assert card["representative_records"][0]["state_label"] == "ממתין לביצוע"
