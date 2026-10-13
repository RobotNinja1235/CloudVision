"""The instance's custom ``u_new_status`` (and an incident's ``closed_at``) through the sync.

The Tickets, Requests and Problems rails read one deliberate field the product owner added to
three tables. These tests pin the three things that would otherwise fail silently: that the field
is asked for and stored exactly as the instance holds it, that an empty or unfamiliar value is
kept as what it is rather than made into something else, and that reading it never moved the
native ``state`` or turned the sync into anything but a GET.
"""

# ruff: noqa: F811 - the imported fixtures are used by name as test parameters

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.services.servicenow.models import LogicalDataset
from tests.schema.test_incremental_sync import (  # noqa: F401 - the fixtures are the point
    PagedInstance,
    clean_tables,
    make_service,
    seed_watermark,
    session_factory,
    sync_schema,
    sys_id,
)

pytestmark = pytest.mark.integration


def incident(seed: str, *, updated: str, status: str | None, **extra: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "sys_id": sys_id(seed),
        "sys_updated_on": updated,
        "sys_created_on": "2026-01-01 08:00:00",
        "number": f"INC{seed}",
        "state": "1",
        "active": "true",
        "short_description": "ticket",
        "description": "",
        "assignment_group": "",
        "assigned_to": "",
        "caller_id": "",
        "business_service": "",
        "company": "",
        "opened_at": "2026-08-10 09:00:00",
        "resolved_at": "",
        "closed_at": "",
        "priority": "5",
        "impact": "2",
        "urgency": "2",
        "comments": "",
        "work_notes": "",
    }
    if status is not None:
        record["u_new_status"] = status
    record.update(extra)
    return record


def problem(seed: str, *, updated: str, status: str | None) -> dict[str, Any]:
    record: dict[str, Any] = {
        "sys_id": sys_id(seed),
        "sys_updated_on": updated,
        "sys_created_on": "2026-01-01 08:00:00",
        "number": f"PRB{seed}",
        "state": "101",
        "active": "true",
        "short_description": "problem",
        "description": "",
        "assignment_group": "",
        "assigned_to": "",
        "opened_at": "2026-08-10 09:00:00",
        "resolved_at": "",
        "cause_notes": "",
        "business_service": "",
    }
    if status is not None:
        record["u_new_status"] = status
    return record


def request_item(seed: str, *, updated: str, status: str | None) -> dict[str, Any]:
    record: dict[str, Any] = {
        "sys_id": sys_id(seed),
        "sys_updated_on": updated,
        "sys_created_on": "2026-01-01 08:00:00",
        "number": f"RITM{seed}",
        "state": "1",
        "active": "true",
        "short_description": "request",
        "description": "",
        "assignment_group": "",
        "assigned_to": "",
        "priority": "4",
        "urgency": "3",
        "opened_at": "2026-08-10 09:00:00",
        "requested_for": "",
        "opened_by": "",
        "company": "",
        "cat_item": "",
        "request": "",
    }
    if status is not None:
        record["u_new_status"] = status
    return record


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
    ("incident", LogicalDataset.INCIDENTS, incident, "new"),
    ("problem", LogicalDataset.PROBLEMS, problem, "investigating"),
    ("sc_req_item", LogicalDataset.REQUEST_ITEMS, request_item, "awaiting_caller"),
]


@pytest.mark.parametrize(("table", "dataset", "build", "status"), TABLES)
class TestTheNewStatusIsMirroredAsTheInstanceHoldsIt:
    def test_the_field_is_asked_for_and_stored_raw(
        self, session_factory, sync_schema, db: Session, table, dataset, build, status
    ) -> None:
        instance = PagedInstance(
            {table: [[build("1", updated="2026-08-19 12:01:00", status=status)]]}
        )

        run(session_factory, sync_schema, instance, dataset, table)

        assert stored(db, table, "1", "u_new_status") == status
        fields = instance.requests[0].url.params.get("sysparm_fields", "")
        assert "u_new_status" in fields.split(",")

    def test_an_empty_value_is_null_and_the_record_is_kept(
        self, session_factory, sync_schema, db: Session, table, dataset, build, status
    ) -> None:
        record = build("1", updated="2026-08-19 12:01:00", status="")
        record["u_new_status"] = ""
        instance = PagedInstance({table: [[record]]})

        run(session_factory, sync_schema, instance, dataset, table)

        assert stored(db, table, "1", "u_new_status") is None

    def test_a_record_without_the_field_at_all_is_kept_with_none(
        self, session_factory, sync_schema, db: Session, table, dataset, build, status
    ) -> None:
        instance = PagedInstance(
            {table: [[build("1", updated="2026-08-19 12:01:00", status=None)]]}
        )

        run(session_factory, sync_schema, instance, dataset, table)

        assert stored(db, table, "1", "u_new_status") is None
        assert stored(db, table, "1", "number") is not None

    def test_a_value_nobody_defined_is_kept_verbatim_not_mapped(
        self, session_factory, sync_schema, db: Session, table, dataset, build, status
    ) -> None:
        instance = PagedInstance(
            {table: [[build("1", updated="2026-08-19 12:01:00", status="Waiting for vendor")]]}
        )

        run(session_factory, sync_schema, instance, dataset, table)

        assert stored(db, table, "1", "u_new_status") == "Waiting for vendor"

    def test_a_hebrew_label_is_never_what_is_stored(
        self, session_factory, sync_schema, db: Session, table, dataset, build, status
    ) -> None:
        instance = PagedInstance(
            {table: [[build("1", updated="2026-08-19 12:01:00", status=status)]]}
        )

        run(session_factory, sync_schema, instance, dataset, table)

        assert not any("֐" <= ch <= "׿" for ch in stored(db, table, "1", "u_new_status"))

    def test_a_change_of_status_updates_the_row_and_a_replay_does_not(
        self, session_factory, sync_schema, db: Session, table, dataset, build, status
    ) -> None:
        first = PagedInstance({table: [[build("1", updated="2026-08-19 12:01:00", status=status)]]})
        run(session_factory, sync_schema, first, dataset, table)

        second = PagedInstance(
            {table: [[build("1", updated="2026-08-19 12:10:00", status="in_progress")]]}
        )
        make_service(second, session_factory, sync_schema).sync_all(datasets=[dataset])
        assert stored(db, table, "1", "u_new_status") == "in_progress"

        replay = make_service(second, session_factory, sync_schema).sync_all(datasets=[dataset])
        assert replay.tables[0].counts.updated == 0
        assert stored(db, table, "1", "u_new_status") == "in_progress"

    def test_the_native_state_is_left_exactly_as_the_instance_sent_it(
        self, session_factory, sync_schema, db: Session, table, dataset, build, status
    ) -> None:
        instance = PagedInstance(
            {table: [[build("1", updated="2026-08-19 12:01:00", status=status)]]}
        )

        run(session_factory, sync_schema, instance, dataset, table)

        native = {"incident": 1, "problem": 101, "sc_req_item": 1}[table]
        assert stored(db, table, "1", "state") == native

    def test_reading_it_is_only_ever_a_get(
        self, session_factory, sync_schema, table, dataset, build, status
    ) -> None:
        instance = PagedInstance(
            {table: [[build("1", updated="2026-08-19 12:01:00", status=status)]]}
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
            status="closed",
            closed_at="2026-08-12 10:00:00",
            resolved_at="",
        )
        instance = PagedInstance({"incident": [[record]]})

        run(session_factory, sync_schema, instance, LogicalDataset.INCIDENTS, "incident")

        assert stored(db, "incident", "1", "closed_at") == datetime(2026, 8, 12, 10, 0, tzinfo=UTC)
        assert stored(db, "incident", "1", "resolved_at") is None

    def test_an_empty_closing_time_is_null(self, session_factory, sync_schema, db: Session) -> None:
        instance = PagedInstance(
            {"incident": [[incident("1", updated="2026-08-19 12:01:00", status="new")]]}
        )

        run(session_factory, sync_schema, instance, LogicalDataset.INCIDENTS, "incident")

        assert stored(db, "incident", "1", "closed_at") is None
