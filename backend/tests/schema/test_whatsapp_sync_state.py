"""The ingestion watermark: one row, forward-only, two positions.

R04's core. The old model inferred "current" from the latest successful
*import*, which meant a successful parse made data authoritative before its
projection existed. The watermark replaces that with an explicit published
position that only moves when the database work commits.

Exercised against real PostgreSQL because the forward-only guarantee is a
conditional `UPDATE ... WHERE`, and an in-memory stand-in would prove nothing
about whether the statement actually refuses.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.whatsapp import DEFAULT_STREAM
from app.services.whatsapp import sync_state
from app.services.whatsapp.source_key import EMPTY_WATERMARK, encode

pytestmark = pytest.mark.integration

AT = datetime(2026, 9, 8, 13, 58, 29, tzinfo=UTC)
KEY_A = encode(AT, 0)
KEY_B = encode(AT, 1)
KEY_LATER = encode(datetime(2026, 9, 9, 10, 0, 0, tzinfo=UTC), 0)


@pytest.fixture(autouse=True)
def _clean(db: Session) -> Any:
    def empty() -> None:
        db.rollback()
        db.execute(text("DELETE FROM whatsapp_sync_state"))
        db.commit()

    empty()
    yield
    empty()


class TestAnEmptyStream:
    def test_a_stream_that_has_accepted_nothing_reads_as_empty(self, db: Session) -> None:
        mark = sync_state.current(db)

        assert mark.last_source_key == EMPTY_WATERMARK
        assert mark.search_acked_source_key == EMPTY_WATERMARK

    def test_every_real_key_is_greater_than_the_empty_watermark(self, db: Session) -> None:
        """So callers need no `None` special case."""
        empty = sync_state.current(db).last_source_key

        assert empty < KEY_A

    def test_reading_creates_no_row_at_all(self, db: Session) -> None:
        """Stronger than "it does not create two", and for a concrete reason.

        Reading used to go through the create-on-first-use helper, which takes a
        row lock. `current` is called from every Big Project page render and
        every search build, so a reader that locks queues behind whatever
        ingestion transaction is holding that row - a page blocking behind a long
        import. It was found as a hang between a test's open arranging session
        and the indexer's own session, and the production shape is the same.

        An absent row is an answer: nothing has been ingested.
        """
        assert sync_state.current(db).last_source_key == EMPTY_WATERMARK
        sync_state.current(db)
        db.commit()

        rows = db.execute(text("SELECT count(*) FROM whatsapp_sync_state")).scalar_one()
        assert rows == 0

    def test_a_writer_still_creates_the_row_exactly_once(self, db: Session) -> None:
        """The other half: writers do create it, and concurrently-safely."""
        sync_state.advance(db, to_source_key=KEY_A)
        sync_state.advance(db, to_source_key=KEY_LATER)
        db.commit()

        rows = db.execute(text("SELECT count(*) FROM whatsapp_sync_state")).scalar_one()
        assert rows == 1


class TestAdvancing:
    def test_it_moves_forward(self, db: Session) -> None:
        assert sync_state.advance(db, to_source_key=KEY_A) is True
        db.commit()

        assert sync_state.current(db).last_source_key == KEY_A

    def test_it_moves_forward_again(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_A)
        sync_state.advance(db, to_source_key=KEY_LATER)
        db.commit()

        assert sync_state.current(db).last_source_key == KEY_LATER

    def test_it_advances_within_a_second_by_ordinal(self, db: Session) -> None:
        """The same-second boundary, at the watermark rather than the parser."""
        sync_state.advance(db, to_source_key=KEY_A)
        moved = sync_state.advance(db, to_source_key=KEY_B)
        db.commit()

        assert moved is True
        assert sync_state.current(db).last_source_key == KEY_B

    def test_it_records_the_batch_and_semantics(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_A, semantics="parser=v2;noise=v1")
        db.commit()

        assert sync_state.current(db).semantics == "parser=v2;noise=v1"


class TestItNeverMovesBackward:
    """A stale worker must not be able to undo a newer publication."""

    def test_an_older_key_is_refused(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_LATER)
        db.commit()

        moved = sync_state.advance(db, to_source_key=KEY_A)
        db.commit()

        assert moved is False
        assert sync_state.current(db).last_source_key == KEY_LATER

    def test_an_equal_key_is_refused(self, db: Session) -> None:
        """Re-publishing the same boundary is not progress."""
        sync_state.advance(db, to_source_key=KEY_A)
        db.commit()

        assert sync_state.advance(db, to_source_key=KEY_A) is False

    def test_an_older_ordinal_in_the_same_second_is_refused(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_B)
        db.commit()

        assert sync_state.advance(db, to_source_key=KEY_A) is False
        assert sync_state.current(db).last_source_key == KEY_B

    def test_the_empty_watermark_is_never_an_advance(self, db: Session) -> None:
        assert sync_state.advance(db, to_source_key=EMPTY_WATERMARK) is False


class TestSearchAcknowledgementIsSeparate:
    """R02/§32: a committed batch whose indexing failed owes work.

    **Publishing is now the middle step**, and these tests say so by taking it.
    The search boundary is measured against `published_source_key`, not against
    ingestion: there is nothing to index until there is a projection, and an
    acknowledgement above the published one is refused outright. An independent
    review reproduced a refresh that indexed projection 100, read the ingestion
    watermark afterwards - by then 120 - and acknowledged 120, so twenty
    messages were never indexed and never owed again.
    """

    def test_the_database_can_be_ahead_of_search(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_LATER)
        sync_state.publish(db, to_source_key=KEY_LATER)
        db.commit()

        mark = sync_state.current(db)

        assert mark.last_source_key == KEY_LATER
        assert mark.search_acked_source_key == EMPTY_WATERMARK
        assert mark.search_owes_work is True

    def test_acknowledging_clears_the_debt(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_LATER)
        sync_state.publish(db, to_source_key=KEY_LATER)
        sync_state.acknowledge_search(db, to_source_key=KEY_LATER)
        db.commit()

        assert sync_state.current(db).search_owes_work is False

    def test_a_partial_acknowledgement_still_owes(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_LATER)
        sync_state.publish(db, to_source_key=KEY_LATER)
        sync_state.acknowledge_search(db, to_source_key=KEY_A)
        db.commit()

        assert sync_state.current(db).search_owes_work is True

    def test_search_acknowledgement_never_moves_backward(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_LATER)
        sync_state.publish(db, to_source_key=KEY_LATER)
        sync_state.acknowledge_search(db, to_source_key=KEY_LATER)
        db.commit()

        assert sync_state.acknowledge_search(db, to_source_key=KEY_A) is False
        assert sync_state.current(db).search_acked_source_key == KEY_LATER

    def test_it_cannot_acknowledge_past_the_published_projection(self, db: Session) -> None:
        """F03, at the level the guarantee actually lives.

        Ingestion has run ahead while indexing was in flight. The refresh
        covered the published projection and nothing more, so an acknowledgement
        naming the ingestion boundary is refused rather than written - leaving
        the difference owed, which is the safe direction.
        """
        sync_state.advance(db, to_source_key=KEY_A)
        sync_state.publish(db, to_source_key=KEY_A)
        sync_state.advance(db, to_source_key=KEY_LATER)
        db.commit()

        assert sync_state.acknowledge_search(db, to_source_key=KEY_LATER) is False

        mark = sync_state.current(db)
        assert mark.search_acked_source_key == EMPTY_WATERMARK
        assert mark.published_source_key == KEY_A
        assert mark.projection_owes_work is True


class TestPublicationIsItsOwnBoundary:
    """F02: ingesting says bytes are stored; publishing says they are grouped."""

    def test_a_projection_cannot_claim_messages_that_were_never_ingested(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_A)
        db.commit()

        assert sync_state.publish(db, to_source_key=KEY_LATER) is False
        assert sync_state.current(db).published_source_key == EMPTY_WATERMARK

    def test_publication_never_moves_backward(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_LATER)
        sync_state.publish(db, to_source_key=KEY_LATER)
        db.commit()

        assert sync_state.publish(db, to_source_key=KEY_A) is False
        assert sync_state.current(db).published_source_key == KEY_LATER

    def test_an_ingestion_alone_leaves_the_projection_owed(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_LATER)
        db.commit()

        mark = sync_state.current(db)
        assert mark.has_projection is False
        assert mark.projection_owes_work is True
        # And not owed *indexing*: there is nothing to index yet.
        assert mark.search_owes_work is False

    def test_the_three_boundaries_stay_ordered(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_LATER)
        sync_state.publish(db, to_source_key=KEY_A)
        sync_state.acknowledge_search(db, to_source_key=KEY_A)
        db.commit()

        mark = sync_state.current(db)
        assert mark.search_acked_source_key <= mark.published_source_key
        assert mark.published_source_key <= mark.last_source_key

    def test_acknowledging_does_not_move_the_database_watermark(self, db: Session) -> None:
        sync_state.acknowledge_search(db, to_source_key=KEY_LATER)
        db.commit()

        assert sync_state.current(db).last_source_key == EMPTY_WATERMARK


class TestItCommitsWithItsCaller:
    """The watermark and the rows it describes must be one transaction.

    A watermark that became durable independently of the messages it describes
    would declare messages ingested that are not there, and every later upload
    would skip them for ever.

    The assertion is that `advance` does not commit *by itself* - it leaves the
    decision to the caller, which is what lets the ingestion transaction carry
    both. It cannot be written as "advance then roll back" here, because this
    suite's session is itself nested inside a transaction the fixture unwinds.
    """

    def test_advancing_does_not_commit_on_its_own(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_A)

        assert db.in_transaction(), "the watermark committed without its caller"

    def test_acknowledging_does_not_commit_on_its_own(self, db: Session) -> None:
        sync_state.acknowledge_search(db, to_source_key=KEY_A)

        assert db.in_transaction()

    def test_the_value_is_visible_to_the_caller_before_commit(self, db: Session) -> None:
        """Uncommitted but readable: the ingestion transaction must be able to
        see the boundary it is about to publish."""
        sync_state.advance(db, to_source_key=KEY_A)

        assert sync_state.current(db).last_source_key == KEY_A


class TestStreamsAreIndependent:
    def test_a_named_stream_has_its_own_position(self, db: Session) -> None:
        sync_state.advance(db, to_source_key=KEY_LATER, stream=DEFAULT_STREAM)
        sync_state.advance(db, to_source_key=KEY_A, stream="other")
        db.commit()

        assert sync_state.current(db, DEFAULT_STREAM).last_source_key == KEY_LATER
        assert sync_state.current(db, "other").last_source_key == KEY_A
