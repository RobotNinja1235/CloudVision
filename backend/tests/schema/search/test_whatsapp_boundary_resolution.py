"""S3: asking which export is current must not cost four mirror aggregates.

`current_whatsapp_boundary` used to call `capture_boundary` and discard
everything but the WhatsApp half, which meant every caller also ran
`max(sys_updated_on)` over the Problem, Change, Incident and Request mirrors and
threw all four results away. That was invisible while the only caller was a
periodic reconciliation pass. The Big Project page asks the question on every
request.

The optimisation is only safe if the answer did not change, so both halves are
asserted here: the boundary is identical to the one `capture_boundary` produces,
*and* it is reached without the four aggregates. Either assertion alone would
pass for a broken implementation - a function that returns the right answer
expensively, or a cheap one that returns the wrong export.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.models.servicenow import SERVICENOW_INDEXED_TABLES
from app.models.sync import SourceImport
from app.services.search.sources import capture_boundary, current_whatsapp_boundary
from app.services.whatsapp import repository as ingestion
from app.services.whatsapp.types import MESSAGE_VERSION, PARSER_VERSION

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 14, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clean(db: Session) -> Any:
    def empty() -> None:
        db.rollback()
        db.execute(text("DELETE FROM source_imports WHERE source_name = 'whatsapp'"))
        db.execute(text("DELETE FROM whatsapp_sync_state"))
        db.commit()

    empty()
    yield
    empty()


def an_import(db: Session, *, suffix: str) -> int:
    """A successful import **and** the publication that makes it resolvable.

    An import alone no longer produces a boundary, and that is the change: the
    boundary is the *published projection*, so a run that ingested and was never
    grouped resolves to nothing rather than becoming the current answer.
    """
    record = SourceImport(
        source_name=ingestion.SOURCE_WHATSAPP,
        source_identifier=(
            f"{ingestion.source_identifier_prefix(PARSER_VERSION, MESSAGE_VERSION)}{suffix}"
        ),
        status=ingestion.STATUS_SUCCEEDED,
        finished_at=NOW,
    )
    db.add(record)
    db.flush()
    publish(db, int(record.id))
    db.commit()
    return int(record.id)


def publish(db: Session, marker: int) -> int:
    """Move all three boundaries to a value that stands for "this much".

    The tests here are about *resolution* rather than about messages, so the
    boundary is a number rather than a corpus; `marker` only has to grow.
    """
    key = 1_000_000 + marker
    db.execute(
        text(
            """
            INSERT INTO whatsapp_sync_state (stream_name, last_source_key,
                                             published_source_key, search_acked_source_key,
                                             published_at, created_at, updated_at)
                 VALUES ('default', :key, :key, :key, NOW(), NOW(), NOW())
            ON CONFLICT (stream_name) DO UPDATE
                    SET last_source_key = GREATEST(
                            COALESCE(whatsapp_sync_state.last_source_key, 0), :key),
                        published_source_key = GREATEST(
                            COALESCE(whatsapp_sync_state.published_source_key, 0), :key),
                        search_acked_source_key = GREATEST(
                            COALESCE(whatsapp_sync_state.search_acked_source_key, 0), :key),
                        published_at = NOW(),
                        updated_at = NOW()
            """
        ),
        {"key": key},
    )
    db.flush()
    return key


def statements_for(db: Session, run) -> list[str]:  # noqa: ANN001
    recorded: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        recorded.append(" ".join(statement.split()))

    bind = db.get_bind()
    event.listen(bind, "before_cursor_execute", record)
    try:
        run()
    finally:
        event.remove(bind, "before_cursor_execute", record)
    return recorded


class TestTheAnswerIsUnchanged:
    def test_it_selects_the_same_import_capture_boundary_would(self, db: Session) -> None:
        an_import(db, suffix="older")
        newer = an_import(db, suffix="newer")
        db.commit()

        direct = current_whatsapp_boundary(db)
        via_capture = capture_boundary(db).whatsapp

        assert direct is not None
        assert direct.source_import_id == newer
        assert direct == via_capture

    def test_every_version_field_matches(self, db: Session) -> None:
        """Byte-for-byte, not merely the same import id.

        The boundary carries the parser, fingerprint and grouping versions that
        describe the projection; an id that matched while a version drifted
        would still be a different boundary.
        """
        an_import(db, suffix="only")
        db.commit()

        assert current_whatsapp_boundary(db).as_dict() == capture_boundary(db).whatsapp.as_dict()

    def test_no_eligible_import_is_none_from_both(self, db: Session) -> None:
        assert current_whatsapp_boundary(db) is None
        assert capture_boundary(db).whatsapp is None


class TestTheAggregatesAreGone:
    def test_the_four_mirror_aggregates_are_not_executed(self, db: Session) -> None:
        an_import(db, suffix="only")
        db.commit()

        executed = statements_for(db, lambda: current_whatsapp_boundary(db))

        aggregates = [s for s in executed if "max(" in s.lower()]
        assert aggregates == [], f"still running mirror aggregates: {aggregates}"

    def test_no_indexed_mirror_table_is_touched_at_all(self, db: Session) -> None:
        an_import(db, suffix="only")
        db.commit()

        executed = statements_for(db, lambda: current_whatsapp_boundary(db))

        touched = {
            table
            for table in SERVICENOW_INDEXED_TABLES
            for statement in executed
            if table in statement
        }
        assert touched == set(), f"read mirror tables to resolve a WhatsApp boundary: {touched}"

    def test_it_costs_strictly_fewer_statements_than_capture_boundary(self, db: Session) -> None:
        an_import(db, suffix="only")
        db.commit()

        direct = statements_for(db, lambda: current_whatsapp_boundary(db))
        whole = statements_for(db, lambda: capture_boundary(db))

        assert len(direct) < len(whole)
        # One aggregate per indexed mirror is exactly what was being discarded.
        assert len(whole) - len(direct) == len(SERVICENOW_INDEXED_TABLES)


class TestCaptureBoundaryStillCapturesEverything:
    """The optimisation must not have hollowed out the general function.

    A generation freezes what it is responsible for, and that is both halves.
    """

    def test_capture_boundary_still_reports_every_mirror(self, db: Session) -> None:
        boundary = capture_boundary(db)

        assert set(boundary.servicenow) == set(SERVICENOW_INDEXED_TABLES)

    def test_capture_boundary_can_still_skip_whatsapp_on_request(self, db: Session) -> None:
        an_import(db, suffix="only")
        db.commit()

        assert capture_boundary(db, include_whatsapp=False).whatsapp is None
        assert capture_boundary(db).whatsapp is not None
