"""The native ``state`` (and an incident's ``closed_at``) through the sync.

The Tickets, Requests and Problems rails read the stage of a record from ``state`` and nothing
else (the owner's decision, 2026-10-20). These tests pin what would otherwise fail silently: that
``state`` is asked for and stored as the integer the instance holds, that an empty value is NULL
and the record is kept, that the retired custom ``u_new_status`` is neither asked for nor stored,
and that reading it is only ever a GET.
"""

# ruff: noqa: F811 - the imported fixtures are used by name as test parameters

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.services.servicenow.models import LogicalDataset
from tests.schema.test_incremental_sync import (  # noqa: F401 - the fixtures are the point
    SYNC_TO,
    PagedInstance,
    clean_tables,
    make_service,
    seed_watermark,
    session_factory,
    sync_schema,
    sys_id,
)

pytestmark = pytest.mark.integration


def _record(
    table: str, seed: str, *, updated: str, state: str | None, **extra: Any
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "sys_id": sys_id(seed),
        "sys_updated_on": updated,
        "sys_created_on": "2026-01-01 08:00:00",
        "number": f"{NUMBER_PREFIX[table]}{seed}",
        "active": "true",
        "short_description": "record",
        "description": "",
        "assignment_group": "",
        "assigned_to": "",
        "opened_at": "2026-08-10 09:00:00",
    }
    if state is not None:
        base["state"] = state
    if table == "incident":
        base.update(
            caller_id="", business_service="", company="", resolved_at="", closed_at="",
            priority="5", impact="2", urgency="2", comments="", work_notes="",
        )  # fmt: skip
    elif table == "problem":
        base.update(resolved_at="", cause_notes="", business_service="")
    else:
        base.update(
            priority="4", urgency="3", requested_for="", opened_by="", company="", cat_item="",
            request="",
        )  # fmt: skip
    base.update(extra)
    return base


NUMBER_PREFIX = {"incident": "INC", "problem": "PRB", "sc_req_item": "RITM"}


def incident(seed: str, *, updated: str, state: str | None, **extra: Any) -> dict[str, Any]:
    return _record("incident", seed, updated=updated, state=state, **extra)


def problem(seed: str, *, updated: str, state: str | None) -> dict[str, Any]:
    return _record("problem", seed, updated=updated, state=state)


def request_item(seed: str, *, updated: str, state: str | None) -> dict[str, Any]:
    return _record("sc_req_item", seed, updated=updated, state=state)


def stored(db: Session, table: str, seed: str, column: str) -> Any:
    db.expire_all()
    return db.execute(
        text(f"SELECT {column} FROM {table} WHERE sys_id = :id"),  # noqa: S608 - fixed names
        {"id": sys_id(seed)},
    ).scalar_one()


def run(
    session_factory: sessionmaker[Session],
    sync_schema: Any,
    instance: PagedInstance,
    dataset: LogicalDataset,
    table: str,
) -> None:
    seed_watermark(session_factory, table)
    make_service(instance, session_factory, sync_schema).sync_all(datasets=[dataset])


TABLES = [
    ("incident", LogicalDataset.INCIDENTS, incident, "1"),
    ("problem", LogicalDataset.PROBLEMS, problem, "101"),
    ("sc_req_item", LogicalDataset.REQUEST_ITEMS, request_item, "6"),
]


@pytest.mark.parametrize(("table", "dataset", "build", "state"), TABLES)
class TestTheStateIsMirroredAsTheInstanceHoldsIt:
    def test_the_field_is_asked_for_and_stored_as_the_integer(
        self, session_factory, sync_schema, db: Session, table, dataset, build, state
    ) -> None:
        instance = PagedInstance(
            {table: [[build("1", updated="2026-08-19 12:01:00", state=state)]]}
        )

        run(session_factory, sync_schema, instance, dataset, table)

        assert stored(db, table, "1", "state") == int(state)
        fields = instance.requests[0].url.params.get("sysparm_fields", "").split(",")
        assert "state" in fields

    def test_the_retired_custom_status_is_not_asked_for_and_not_stored(
        self, session_factory, sync_schema, db: Session, table, dataset, build, state
    ) -> None:
        instance = PagedInstance(
            {table: [[build("1", updated="2026-08-19 12:01:00", state=state)]]}
        )

        run(session_factory, sync_schema, instance, dataset, table)

        fields = instance.requests[0].url.params.get("sysparm_fields", "").split(",")
        assert "u_new_status" not in fields
        columns = db.execute(
            text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"),
            {"t": table},
        ).scalars()
        assert "u_new_status" not in set(columns)

    def test_an_empty_state_is_null_and_the_record_is_kept(
        self, session_factory, sync_schema, db: Session, table, dataset, build, state
    ) -> None:
        record = build("1", updated="2026-08-19 12:01:00", state="")
        instance = PagedInstance({table: [[record]]})

        run(session_factory, sync_schema, instance, dataset, table)

        assert stored(db, table, "1", "state") is None
        assert stored(db, table, "1", "number") is not None

    def test_a_change_of_state_updates_the_row_and_a_replay_does_not(
        self, session_factory, sync_schema, db: Session, table, dataset, build, state
    ) -> None:
        first = PagedInstance({table: [[build("1", updated="2026-08-19 12:01:00", state=state)]]})
        run(session_factory, sync_schema, first, dataset, table)

        # The second cycle runs after the first one's window was closed, and a little after the
        # edit it reads - as a real one does.
        second = PagedInstance({table: [[build("1", updated="2026-08-19 12:40:00", state="2")]]})
        later = SYNC_TO + timedelta(minutes=15)
        make_service(second, session_factory, sync_schema, now=later).sync_all(datasets=[dataset])
        assert stored(db, table, "1", "state") == 2

        replay = make_service(second, session_factory, sync_schema, now=later).sync_all(
            datasets=[dataset]
        )
        assert replay.tables[0].counts.updated == 0
        assert stored(db, table, "1", "state") == 2

    def test_reading_it_is_only_ever_a_get(
        self, session_factory, sync_schema, table, dataset, build, state
    ) -> None:
        instance = PagedInstance(
            {table: [[build("1", updated="2026-08-19 12:01:00", state=state)]]}
        )

        run(session_factory, sync_schema, instance, dataset, table)

        assert instance.methods == {"GET"}


class TestAnIncidentsClosingTime:
    def test_closed_at_is_stored_apart_from_resolved_at(
        self, session_factory, sync_schema, db: Session
    ) -> None:
        record = incident(
            "1",
            updated="2026-08-19 12:01:00",
            state="7",
            closed_at="2026-08-12 10:00:00",
            resolved_at="",
        )
        instance = PagedInstance({"incident": [[record]]})

        run(session_factory, sync_schema, instance, LogicalDataset.INCIDENTS, "incident")

        assert stored(db, "incident", "1", "closed_at") == datetime(2026, 8, 12, 10, 0, tzinfo=UTC)
        assert stored(db, "incident", "1", "resolved_at") is None

    def test_an_empty_closing_time_is_null(self, session_factory, sync_schema, db: Session) -> None:
        instance = PagedInstance(
            {"incident": [[incident("1", updated="2026-08-19 12:01:00", state="1")]]}
        )

        run(session_factory, sync_schema, instance, LogicalDataset.INCIDENTS, "incident")

        assert stored(db, "incident", "1", "closed_at") is None
