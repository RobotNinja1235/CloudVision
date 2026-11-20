"""A request the mirror hides is not ranked, whatever the index still remembers about it.

The registry hides requests in Closed Incomplete (4) and On Hold (5) from every list, count, search
and dialog. The lists and the dialogs read the mirror; the search statement used to read the
*indexed copy* of the state, so between a request moving to state 4 and the index being refreshed
(or for as long as a refresh keeps failing) the stale document was returned. These tests build a
real generation, move only the mirror, and ask the index - the counterexample the review found - and
the same in the other direction (a request that came back is not held out by a stale hidden copy).
"""

from __future__ import annotations

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import REQUEST_ITEM_TABLE, RequestItem
from app.services.assistant import identifiers
from app.services.search import retrieval
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from tests.schema.search.conftest import NOW, builder

pytestmark = pytest.mark.integration

VISIBLE, HIDDEN = 2, 4
QUESTION = "Increase your budget for the payments cluster"


def add_request(db: Session, sys_id: str, *, number: str, state: int) -> None:
    db.add(
        RequestItem(
            sys_id=sys_id,
            number=number,
            short_description=QUESTION,
            description="Requested by the payments team.",
            sys_updated_on=NOW,
            sys_created_on=NOW,
            opened_at=NOW,
            state=state,
        )
    )
    db.flush()


def move_mirror(session_factory: sessionmaker[Session], sys_id: str, state: int) -> None:
    """Only the mirror moves; the index is not refreshed (a failed or pending refresh)."""
    with session_factory() as session, session.begin():
        session.execute(update(RequestItem).where(RequestItem.sys_id == sys_id).values(state=state))


def ranked(
    session_factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend
) -> set[str]:
    results = retrieval.search(
        session_factory, backend, QUESTION, limit=10, source_tables=(REQUEST_ITEM_TABLE,)
    )
    return {result.source_identity for result in results}


class TestTheMirrorDecidesWhatIsRanked:
    def test_a_request_hidden_after_it_was_indexed_is_not_returned(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        sys_id = "a" * 32
        add_request(db, sys_id, number="RITM0000001", state=VISIBLE)
        db.commit()
        assert builder(session_factory, backend).build().activated
        assert ranked(session_factory, backend) == {sys_id}

        move_mirror(session_factory, sys_id, HIDDEN)

        assert ranked(session_factory, backend) == set()

    def test_a_request_that_came_back_is_not_held_out_by_a_stale_hidden_copy(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        sys_id = "b" * 32
        add_request(db, sys_id, number="RITM0000002", state=HIDDEN)
        db.commit()
        assert builder(session_factory, backend).build().activated
        assert ranked(session_factory, backend) == set()

        move_mirror(session_factory, sys_id, VISIBLE)

        assert ranked(session_factory, backend) == {sys_id}

    def test_only_the_hidden_one_is_held_out_of_a_mixed_population(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        add_request(db, "c" * 32, number="RITM0000003", state=VISIBLE)
        add_request(db, "d" * 32, number="RITM0000004", state=VISIBLE)
        db.commit()
        assert builder(session_factory, backend).build().activated

        move_mirror(session_factory, "d" * 32, 5)

        assert ranked(session_factory, backend) == {"c" * 32}


class TestNamingAHiddenRequestOutrightIsNotEnough:
    def test_its_number_does_not_resolve_to_a_record(
        self, db: Session, session_factory: sessionmaker[Session]
    ) -> None:
        add_request(db, "e" * 32, number="RITM0000005", state=HIDDEN)
        add_request(db, "f" * 32, number="RITM0000006", state=VISIBLE)
        db.commit()

        with session_factory() as session:
            found = identifiers.resolve(
                session, identifiers.extract("what about RITM0000005 and RITM0000006?")
            )

        assert [ref.number for ref in found] == ["RITM0000006"]

    def test_its_sys_id_does_not_resolve_either(
        self, db: Session, session_factory: sessionmaker[Session]
    ) -> None:
        add_request(db, "9" * 32, number="RITM0000007", state=HIDDEN)
        db.commit()

        with session_factory() as session:
            found = identifiers.resolve(session, identifiers.extract(f"open {'9' * 32}"))

        assert found == ()

    def test_other_tables_are_not_affected(
        self, db: Session, session_factory: sessionmaker[Session]
    ) -> None:
        from tests.schema.search.conftest import add_incident

        add_incident(db, "1" * 32, number="INC0000001")
        db.commit()

        with session_factory() as session:
            found = identifiers.resolve(session, identifiers.extract("INC0000001"))

        assert [ref.number for ref in found] == ["INC0000001"]
