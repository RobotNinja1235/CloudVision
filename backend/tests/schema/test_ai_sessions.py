"""Chat history as a person experiences it: kept, found, renamed, put away.

These run against real PostgreSQL because every behaviour here is a property of
the query, not of the Python around it: ``NULLS LAST`` ordering, an
``ILIKE`` escape, a partial-index-shaped filter, and a soft delete that has to
be invisible to one query and irrelevant to another.

Sessions are built through the production writers - :func:`conversations.ensure`
and :func:`conversations.append_turn` - rather than by inserting rows. A test
that hand-wrote its own conversations would keep passing after the real path
stopped setting the column they sort on.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.assistant import AiConversation, AiMessage, AiMessageSource
from app.services.assistant import conversations, sessions
from app.services.assistant.evidence import EvidencePackage

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 8, 12, 0, tzinfo=UTC)


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    """A clean history for each test."""
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)
    with maker() as session:
        session.execute(text("DELETE FROM ai_conversations"))
        session.commit()
    yield maker
    with maker() as session:
        session.execute(text("DELETE FROM ai_conversations"))
        session.commit()


def start(factory: sessionmaker[Session], question: str, *, at: datetime | None = None) -> int:
    """One conversation with one turn in it, written the way production does."""
    with factory() as session:
        conversation = conversations.ensure(session, None, question)
        conversation_id = conversation.id
        conversations.append_turn(
            session,
            conversation_id,
            question=question,
            answer="בסדר",
            route="semantic",
            status="answered",
            package=EvidencePackage(),
            cited=[],
            model_id="test",
            latency_ms=1,
            insufficient_evidence=False,
            timings={},
        )
        if at is not None:
            session.get(AiConversation, conversation_id).last_message_at = at  # type: ignore[union-attr]
        session.commit()
    return conversation_id


class TestATitleComesFromTheQuestion:
    def test_the_first_question_names_the_conversation(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Deterministic, and free. Naming a thread is not worth a model call."""
        conversation_id = start(factory, "מה קרה עם צוות Software השבוע?")

        with factory() as session:
            page = sessions.list_sessions(session)

        assert page.sessions[0].id == conversation_id
        assert page.sessions[0].title == "מה קרה עם צוות Software השבוע?"

    def test_a_long_question_is_truncated_but_the_message_is_not(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The title is a label. The question is what the user actually asked."""
        question = "מה " * 200
        conversation_id = start(factory, question)

        with factory() as session:
            stored = sessions.get_session(session, conversation_id)
            first = (
                session.query(AiMessage)
                .filter(AiMessage.conversation_id == conversation_id)
                .order_by(AiMessage.id)
                .first()
            )

        assert stored is not None
        assert len(stored.title or "") <= conversations.TITLE_LENGTH
        assert first is not None
        assert first.content == question

    def test_a_question_of_whitespace_still_lists(self, factory: sessionmaker[Session]) -> None:
        """A NULL title must not render as an empty row nobody can click."""
        start(factory, "   ")

        with factory() as session:
            page = sessions.list_sessions(session)

        assert page.sessions[0].title == sessions.UNTITLED


class TestHistoryIsOrderedByActivity:
    def test_the_most_recently_used_conversation_is_first(
        self, factory: sessionmaker[Session]
    ) -> None:
        older = start(factory, "ישן", at=NOW - timedelta(days=3))
        newer = start(factory, "חדש", at=NOW - timedelta(minutes=5))

        with factory() as session:
            page = sessions.list_sessions(session)

        assert [item.id for item in page.sessions] == [newer, older]

    def test_continuing_an_old_conversation_moves_it_to_the_top(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The behaviour the activity column exists for."""
        old = start(factory, "ישן", at=NOW - timedelta(days=3))
        start(factory, "חדש", at=NOW - timedelta(minutes=5))

        with factory() as session:
            conversations.append_turn(
                session,
                old,
                question="ומה עכשיו?",
                answer="בסדר",
                route="semantic",
                status="answered",
                package=EvidencePackage(),
                cited=[],
                model_id="test",
                latency_ms=1,
                insufficient_evidence=False,
                timings={},
            )
            session.commit()

        with factory() as session:
            page = sessions.list_sessions(session)

        assert page.sessions[0].id == old

    def test_renaming_does_not_move_a_conversation(self, factory: sessionmaker[Session]) -> None:
        """Renaming is not talking.

        `updated_at` moves when the title changes, which is exactly why the
        list cannot sort on it: correcting a typo would report a conversation
        from last week as this minute's activity.
        """
        old = start(factory, "ישן", at=NOW - timedelta(days=3))
        newer = start(factory, "חדש", at=NOW - timedelta(minutes=5))

        with factory() as session:
            sessions.rename(session, old, "שם חדש לגמרי")
            session.commit()

        with factory() as session:
            page = sessions.list_sessions(session)

        assert [item.id for item in page.sessions] == [newer, old]

    def test_the_order_is_stable_when_timestamps_tie(self, factory: sessionmaker[Session]) -> None:
        """Without a second key a page boundary can repeat or skip a row."""
        same = NOW - timedelta(hours=1)
        first = start(factory, "א", at=same)
        second = start(factory, "ב", at=same)
        third = start(factory, "ג", at=same)

        with factory() as session:
            page = sessions.list_sessions(session)

        assert [item.id for item in page.sessions] == [third, second, first]

    def test_an_interrupted_turn_still_has_an_activity_stamp(
        self, factory: sessionmaker[Session]
    ) -> None:
        """`ensure` commits before the model is called.

        A turn that fails afterwards leaves a conversation with no messages. It
        must not be left with a NULL activity signal: `NULLS LAST` would file
        it below the entire history permanently, where the person who asked the
        question would never find it again.
        """
        with factory() as session:
            interrupted = conversations.ensure(session, None, "נקטעה")
            session.commit()
            interrupted_id = interrupted.id

        with factory() as session:
            stored = sessions.get_session(session, interrupted_id)
            listed = {item.id for item in sessions.list_sessions(session).sessions}

        assert stored is not None
        assert stored.last_message_at is not None
        assert interrupted_id in listed


class TestPagination:
    def test_a_page_is_bounded_and_reports_the_whole(self, factory: sessionmaker[Session]) -> None:
        for index in range(5):
            start(factory, f"שאלה {index}", at=NOW - timedelta(minutes=index))

        with factory() as session:
            page = sessions.list_sessions(session, limit=2)

        assert len(page.sessions) == 2
        assert page.total == 5
        assert page.has_more is True

    def test_paging_visits_every_conversation_exactly_once(
        self, factory: sessionmaker[Session]
    ) -> None:
        expected = {start(factory, f"שאלה {i}", at=NOW - timedelta(minutes=i)) for i in range(7)}

        seen: list[int] = []
        offset = 0
        while True:
            with factory() as session:
                page = sessions.list_sessions(session, limit=3, offset=offset)
            seen.extend(item.id for item in page.sessions)
            if not page.has_more:
                break
            offset += page.limit

        assert sorted(seen) == sorted(expected)
        assert len(seen) == len(set(seen))

    def test_the_last_page_says_there_is_no_more(self, factory: sessionmaker[Session]) -> None:
        for index in range(4):
            start(factory, f"שאלה {index}", at=NOW - timedelta(minutes=index))

        with factory() as session:
            page = sessions.list_sessions(session, limit=2, offset=2)

        assert page.has_more is False

    def test_an_absurd_limit_is_capped(self, factory: sessionmaker[Session]) -> None:
        start(factory, "אחת")

        with factory() as session:
            page = sessions.list_sessions(session, limit=10_000)

        assert page.limit == sessions.MAX_PAGE_SIZE


class TestSearch:
    def test_a_word_from_the_middle_of_a_title_finds_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        wanted = start(factory, "מה מצב שירות PostgreSQL?")
        start(factory, "תקלות פתוחות אצל לקוחות")

        with factory() as session:
            page = sessions.list_sessions(session, query="שירות")

        assert [item.id for item in page.sessions] == [wanted]

    def test_search_is_case_insensitive(self, factory: sessionmaker[Session]) -> None:
        wanted = start(factory, "סטטוס PostgreSQL")

        with factory() as session:
            page = sessions.list_sessions(session, query="postgresql")

        assert [item.id for item in page.sessions] == [wanted]

    def test_total_counts_the_matches_not_the_table(self, factory: sessionmaker[Session]) -> None:
        start(factory, "שירות אחד")
        start(factory, "משהו אחר")
        start(factory, "שירות שני")

        with factory() as session:
            page = sessions.list_sessions(session, query="שירות")

        assert page.total == 2

    def test_a_percent_sign_is_searched_for_literally(self, factory: sessionmaker[Session]) -> None:
        """Unescaped, `%` would match every conversation in the history."""
        wanted = start(factory, "חריגה של 35% בצוות")
        start(factory, "שאלה אחרת לגמרי")

        with factory() as session:
            page = sessions.list_sessions(session, query="35%")

        assert [item.id for item in page.sessions] == [wanted]

    def test_an_underscore_is_searched_for_literally(self, factory: sessionmaker[Session]) -> None:
        wanted = start(factory, "בדיקת change_type")
        start(factory, "בדיקת changeXtype")

        with factory() as session:
            page = sessions.list_sessions(session, query="change_type")

        assert [item.id for item in page.sessions] == [wanted]

    def test_an_empty_search_returns_the_whole_history(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Clearing the box is not a filter that matches nothing."""
        start(factory, "אחת")
        start(factory, "שתיים")

        with factory() as session:
            assert sessions.list_sessions(session, query="   ").total == 2
            assert sessions.list_sessions(session, query=None).total == 2


class TestRename:
    def test_the_title_changes(self, factory: sessionmaker[Session]) -> None:
        conversation_id = start(factory, "שם ישן")

        with factory() as session:
            sessions.rename(session, conversation_id, "שם חדש")
            session.commit()

        with factory() as session:
            assert sessions.get_session(session, conversation_id).title == "שם חדש"  # type: ignore[union-attr]

    def test_the_messages_are_untouched(self, factory: sessionmaker[Session]) -> None:
        conversation_id = start(factory, "מה קרה?")

        with factory() as session:
            before = [row["content"] for row in conversations.transcript(session, conversation_id)]
            sessions.rename(session, conversation_id, "משהו אחר לגמרי")
            session.commit()

        with factory() as session:
            after = [row["content"] for row in conversations.transcript(session, conversation_id)]

        assert after == before

    def test_a_blank_title_is_refused(self, factory: sessionmaker[Session]) -> None:
        conversation_id = start(factory, "שם")

        with factory() as session, pytest.raises(ValueError):
            sessions.rename(session, conversation_id, "    ")

    def test_whitespace_is_normalised(self, factory: sessionmaker[Session]) -> None:
        conversation_id = start(factory, "שם")

        with factory() as session:
            renamed = sessions.rename(session, conversation_id, "  שם   עם   רווחים  ")
            session.commit()

        assert renamed is not None
        assert renamed.title == "שם עם רווחים"

    def test_renaming_an_unknown_conversation_finds_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            assert sessions.rename(session, 10_000_000, "שם") is None


class TestSoftDelete:
    def test_a_deleted_conversation_leaves_the_history(
        self, factory: sessionmaker[Session]
    ) -> None:
        kept = start(factory, "נשארת")
        removed = start(factory, "נמחקת")

        with factory() as session:
            sessions.soft_delete(session, removed)
            session.commit()

        with factory() as session:
            page = sessions.list_sessions(session)

        assert [item.id for item in page.sessions] == [kept]
        assert page.total == 1

    def test_a_deleted_conversation_is_not_found_by_search(
        self, factory: sessionmaker[Session]
    ) -> None:
        removed = start(factory, "שירות שנמחק")

        with factory() as session:
            sessions.soft_delete(session, removed)
            session.commit()

        with factory() as session:
            assert sessions.list_sessions(session, query="שירות").total == 0

    def test_a_deleted_conversation_cannot_be_reopened(
        self, factory: sessionmaker[Session]
    ) -> None:
        removed = start(factory, "נמחקת")

        with factory() as session:
            sessions.soft_delete(session, removed)
            session.commit()

        with factory() as session:
            assert sessions.session_detail(session, removed) is None
            assert sessions.get_session(session, removed) is None

    def test_the_messages_and_their_sources_survive(self, factory: sessionmaker[Session]) -> None:
        """The whole reason delete is soft.

        An assistant answer is a record of what CloudVision said and what it
        stood on. Tidying a list is not a reason to destroy one.
        """
        removed = start(factory, "נמחקת")

        with factory() as session:
            sessions.soft_delete(session, removed)
            session.commit()

        with factory() as session:
            remaining = (
                session.query(AiMessage).filter(AiMessage.conversation_id == removed).count()
            )

        assert remaining == 2

    def test_deleting_twice_is_not_found_the_second_time(
        self, factory: sessionmaker[Session]
    ) -> None:
        removed = start(factory, "נמחקת")

        with factory() as session:
            first = sessions.soft_delete(session, removed)
            session.commit()
        with factory() as session:
            second = sessions.soft_delete(session, removed)
            session.commit()

        assert first is not None
        assert second is None

    def test_a_question_sent_to_a_deleted_conversation_starts_a_new_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        """A stale tab must not resurrect what somebody chose to be rid of."""
        removed = start(factory, "נמחקת")
        with factory() as session:
            sessions.soft_delete(session, removed)
            session.commit()

        with factory() as session:
            replacement = conversations.ensure(session, removed, "שאלה חדשה")
            session.commit()
            replacement_id = replacement.id

        assert replacement_id != removed
        with factory() as session:
            assert sessions.get_session(session, removed) is None
            assert sessions.get_session(session, replacement_id) is not None


class TestReopening:
    def test_opening_a_conversation_creates_nothing(self, factory: sessionmaker[Session]) -> None:
        """Reading history is reading."""
        conversation_id = start(factory, "שאלה")

        with factory() as session:
            before = sessions.list_sessions(session).total
            sessions.session_detail(session, conversation_id)
            sessions.session_detail(session, conversation_id)
            after = sessions.list_sessions(session).total

        assert before == after == 1

    def test_continuing_reuses_the_same_conversation(self, factory: sessionmaker[Session]) -> None:
        conversation_id = start(factory, "שאלה ראשונה")

        with factory() as session:
            same = conversations.ensure(session, conversation_id, "שאלה שנייה")
            session.commit()
            same_id = same.id

        with factory() as session:
            assert sessions.list_sessions(session).total == 1

        assert same_id == conversation_id

    def test_the_detail_carries_the_turns_in_order(self, factory: sessionmaker[Session]) -> None:
        conversation_id = start(factory, "ראשונה")
        with factory() as session:
            conversations.append_turn(
                session,
                conversation_id,
                question="שנייה",
                answer="תשובה שנייה",
                route="semantic",
                status="answered",
                package=EvidencePackage(),
                cited=[],
                model_id="test",
                latency_ms=1,
                insufficient_evidence=False,
                timings={},
            )
            session.commit()

        with factory() as session:
            detail = sessions.session_detail(session, conversation_id)

        assert detail is not None
        roles = [message["role"] for message in detail["messages"]]  # type: ignore[index,union-attr]
        contents = [message["content"] for message in detail["messages"]]  # type: ignore[index,union-attr]
        assert roles == ["user", "assistant", "user", "assistant"]
        assert contents[0] == "ראשונה"
        assert contents[2] == "שנייה"

    def test_an_unknown_conversation_is_not_found(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            assert sessions.session_detail(session, 10_000_000) is None


class TestTheListDoesNotReadEveryMessage:
    def test_a_summary_carries_a_count_not_a_transcript(
        self, factory: sessionmaker[Session]
    ) -> None:
        conversation_id = start(factory, "שאלה")

        with factory() as session:
            page = sessions.list_sessions(session)

        summary = page.sessions[0]
        assert summary.id == conversation_id
        assert summary.message_count == 2
        assert not hasattr(summary, "messages")

    def test_listing_costs_the_same_two_queries_whatever_the_page_holds(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        """The N+1 guard, measured rather than asserted in prose.

        Three statements: the count, the page, and one grouped count for the
        whole page. A per-conversation query would make this grow with the
        number of rows, which is exactly the shape a sidebar cannot afford.
        """
        for index in range(6):
            start(factory, f"שאלה {index}", at=NOW - timedelta(minutes=index))

        statements: list[str] = []
        from sqlalchemy import event

        def record(_conn, _cursor, statement, *_args) -> None:  # type: ignore[no-untyped-def]
            statements.append(statement)

        event.listen(schema_engine, "before_cursor_execute", record)
        try:
            with factory() as session:
                page = sessions.list_sessions(session, limit=6)
        finally:
            event.remove(schema_engine, "before_cursor_execute", record)

        assert len(page.sessions) == 6
        selects = [item for item in statements if item.lstrip().upper().startswith("SELECT")]
        assert len(selects) == 3, selects


class TestSourcesStayWithTheirOwnAnswer:
    def test_two_answers_do_not_share_evidence(self, factory: sessionmaker[Session]) -> None:
        """Sources belong to a message, not to a conversation.

        Written at the storage level here because it is a schema property: the
        foreign key is to ``ai_messages``, and a reopened conversation renders
        whatever that key says.
        """
        conversation_id = start(factory, "ראשונה")

        with factory() as session:
            messages = (
                session.query(AiMessage)
                .filter(AiMessage.conversation_id == conversation_id)
                .order_by(AiMessage.id)
                .all()
            )
            first_answer = messages[1].id
            session.add(
                AiMessageSource(
                    message_id=first_answer,
                    evidence_id="S1",
                    evidence_type="semantic",
                    ordinal=0,
                    # A real evidence row always records where it came from;
                    # the replay has to carry it back.
                    source_kind="servicenow",
                    source_table="change_request",
                    source_reference="CHG0030162",
                )
            )
            session.commit()

        with factory() as session:
            conversations.append_turn(
                session,
                conversation_id,
                question="שנייה",
                answer="תשובה שנייה",
                route="semantic",
                status="answered",
                package=EvidencePackage(),
                cited=[],
                model_id="test",
                latency_ms=1,
                insufficient_evidence=False,
                timings={},
            )
            session.commit()

        with factory() as session:
            detail = sessions.session_detail(session, conversation_id)

        assert detail is not None
        answers = [m for m in detail["messages"] if m["role"] == "assistant"]  # type: ignore[index,union-attr]
        assert [source["source_reference"] for source in answers[0]["sources"]] == ["CHG0030162"]
        assert answers[1]["sources"] == []

        # This row was inserted directly, the way rows written before the
        # canonical payload existed look: typed columns and no stored payload.
        # It comes back as the columns it actually holds - `source_kind` among
        # them, which is what the page renders as the badge on a source card -
        # and nothing is invented for the fields it never had.
        #
        # `display_label` is the one field that is *computed* rather than stored,
        # and it is the difference between a card headed "ServiceNow ·
        # CHG0030162" and one headed "S1". It is built from columns this row
        # does hold, so an old conversation reads like a new one instead of
        # falling back to a citation token that names nothing.
        #
        # The full live-to-replay equality is proved against real turns in
        # `tests/schema/test_ai_source_replay.py`.
        replayed = answers[0]["sources"][0]
        assert replayed["source_kind"] == "servicenow"
        assert replayed["source_reference"] == "CHG0030162"
        assert replayed["display_label"] == "ServiceNow · CHG0030162"
        assert set(replayed) == {
            "evidence_id",
            "evidence_type",
            "display_label",
            "source_kind",
            "source_table",
            "source_identity",
            "source_reference",
            "search_generation_id",
            "search_document_id",
            "score",
            "source_timestamp",
        }
        assert replayed["score"] is None
        assert "title" not in replayed, "a field this row never held was invented"
