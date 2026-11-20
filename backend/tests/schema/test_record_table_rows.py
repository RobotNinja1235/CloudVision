"""The rows a table of records is drawn from, built by the executor against real PostgreSQL.

``test_record_tables.py`` holds the definition; this is the proof that the executor follows it for
every table, with the names that come from lookups (the service, the team) and not the identifiers
the mirror stores. The failures it exists to prevent were all quiet ones: a status that was a raw
``-3``, a "start in fact" on an activity that had not started, a service column that was empty for
every row of a table, a request called by its old title. Nothing raised; the page just showed it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    ChangeRequest,
    CmdbCiService,
    Incident,
    Problem,
    RequestItem,
    SysUserGroup,
)
from app.services.assistant import record_tables
from app.services.assistant.plans import (
    PlanFilters,
    StructuredOperation,
    StructuredRequest,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.structured_queries import StructuredFact, execute

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
SERVICE = "s" * 32
GROUP = "g" * 32

TABLES = (
    "change_request",
    "incident",
    "problem",
    "sc_req_item",
    "cmdb_ci_service",
    "sys_user_group",
)


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)

    def clean() -> None:
        with maker() as session:
            for table in TABLES:
                session.execute(text(f"DELETE FROM {table}"))
            session.commit()

    clean()
    yield maker
    clean()


def _common(index: int) -> dict[str, object]:
    stamp = NOW - timedelta(hours=index)
    return {"sys_updated_on": stamp, "sys_created_on": stamp}


def _listing(session: Session, table: str) -> StructuredFact:
    return execute(
        session,
        StructuredRequest(operation=StructuredOperation.LIST_RECORDS, table=table, limit=10),
        filters=PlanFilters(),
        time_range=None,
    )


@pytest.fixture
def world(factory: sessionmaker[Session]) -> sessionmaker[Session]:
    with factory() as session:
        session.add_all(
            [
                CmdbCiService(sys_id=SERVICE, sys_updated_on=NOW, name="API Gateway"),
                SysUserGroup(sys_id=GROUP, sys_updated_on=NOW, name="Storage"),
                # An activity waiting to run whose actual start is the plan's (the ChangeForge
                # rule), one in execution, one finished and one cancelled that kept a stray start.
                ChangeRequest(
                    sys_id="1" * 32,
                    number="CHG1",
                    short_description="waiting",
                    u_state=-3,
                    start_date=NOW + timedelta(days=1),
                    end_date=NOW + timedelta(days=2),
                    db_actual_start_date=NOW + timedelta(days=1),
                    business_service="Kafka",
                    assignment_group="Software",
                    **_common(1),
                ),
                ChangeRequest(
                    sys_id="2" * 32,
                    number="CHG2",
                    short_description="running",
                    u_state=-1,
                    start_date=NOW,
                    end_date=NOW + timedelta(hours=2),
                    db_actual_start_date=NOW,
                    business_service="Kafka",
                    assignment_group="Software",
                    **_common(2),
                ),
                ChangeRequest(
                    sys_id="3" * 32,
                    number="CHG3",
                    short_description="done",
                    u_state=3,
                    start_date=NOW - timedelta(days=1),
                    end_date=NOW - timedelta(days=1, hours=-2),
                    db_actual_start_date=NOW - timedelta(days=1),
                    db_actual_end_date=NOW - timedelta(days=1, hours=-2),
                    business_service="Kafka",
                    assignment_group="Software",
                    **_common(3),
                ),
                ChangeRequest(
                    sys_id="4" * 32,
                    number="CHG4",
                    short_description="cancelled",
                    u_state=4,
                    start_date=NOW,
                    db_actual_start_date=NOW,
                    **_common(4),
                ),
                Incident(
                    sys_id="5" * 32,
                    number="INC1",
                    short_description="latency",
                    state=4,
                    opened_at=NOW,
                    business_service=SERVICE,
                    assignment_group=GROUP,
                    u_project_name="Polaris",
                    **_common(1),
                ),
                Problem(
                    sys_id="6" * 32,
                    number="PRB1",
                    short_description="root cause",
                    state=106,
                    opened_at=NOW,
                    business_service=SERVICE,
                    assignment_group=GROUP,
                    **_common(1),
                ),
                RequestItem(
                    sys_id="7" * 32,
                    number="RITM1",
                    short_description="old title",
                    state=6,
                    opened_at=NOW,
                    business_service=SERVICE,
                    assignment_group=GROUP,
                    u_project_name="CV-DEMO Project Finance",
                    cluster="cl-prod-1",
                    attributes={"catalog_item_name": "Increase Your Budget"},
                    **_common(1),
                ),
                RequestItem(
                    sys_id="8" * 32,
                    number="RITM2",
                    short_description="no service",
                    state=1,
                    opened_at=NOW - timedelta(hours=1),
                    assignment_group=GROUP,
                    u_project_name="CV-DEMO Project Analytics",
                    **_common(2),
                ),
            ]
        )
        session.commit()
    return factory


class TestActivities:
    def test_each_status_is_its_word_and_the_start_in_fact_is_the_columns_to_hide(
        self, world: sessionmaker[Session]
    ) -> None:
        with world() as session:
            fact = _listing(session, CHANGE_TABLE)

        rows = {row["number"]: row for row in fact.value}
        assert rows["CHG1"]["state_label"] == "ממתין לביצוע"
        assert rows["CHG2"]["state_label"] == "בביצוע"
        assert rows["CHG3"]["state_label"] == "הסתיים"
        # A cancelled activity is not listed at all (the owner, 2026-11-09).
        assert "CHG4" not in rows
        # Waiting and cancelled kept a start in fact in the mirror, and the row says so: an answer
        # about one record needs it to say the data is inconsistent. What is drawn is the column's
        # rule - the start in fact is shown for an activity in execution or finished only.
        assert rows["CHG1"]["actual_start"] is not None
        rule = fact.as_dict()["columns"][-1]["visible_when"]
        shown = {
            number: row["state"] in rule["in"] and row["actual_start"] is not None
            for number, row in rows.items()
        }
        assert shown == {"CHG1": False, "CHG2": True, "CHG3": True}
        assert rows["CHG3"]["actual_end"] is not None
        # The plan is always there.
        assert all(row["planned_start"] for row in rows.values())

    def test_the_service_and_the_team_are_names(self, world: sessionmaker[Session]) -> None:
        with world() as session:
            fact = _listing(session, CHANGE_TABLE)

        row = next(row for row in fact.value if row["number"] == "CHG1")
        assert (row["service"], row["team"]) == ("Kafka", "Software")


class TestTicketsProblemsAndRequests:
    def test_a_ticket_has_its_word_its_names_and_its_project(
        self, world: sessionmaker[Session]
    ) -> None:
        with world() as session:
            row = _listing(session, INCIDENT_TABLE).value[0]

        assert row["state_label"] == "ממתין לפונה"
        assert row["service"] == "API Gateway"
        assert row["team"] == "Storage"
        assert row["project"] == "Polaris"

    def test_a_problem_has_its_word_and_its_names(self, world: sessionmaker[Session]) -> None:
        with world() as session:
            row = _listing(session, PROBLEM_TABLE).value[0]

        assert row["state_label"] == record_tables.state_word(PROBLEM_TABLE, 106)
        assert row["service"] == "API Gateway"
        assert row["team"] == "Storage"
        assert "project" not in row

    def test_a_request_is_called_by_its_catalogue_item_and_shows_its_project(
        self, world: sessionmaker[Session]
    ) -> None:
        with world() as session:
            fact = _listing(session, REQUEST_ITEM_TABLE)

        first, second = fact.value
        assert first["short_description"] == "Increase Your Budget"
        assert first["state_label"] == "ממתין לפונה"
        assert first["service"] == "API Gateway"
        # No service on this request: the table says so with an empty cell, and the project is
        # there - the column that is filled for the requests of this deployment.
        assert second["service"] is None
        assert second["project"] == "CV-DEMO Project Analytics"
        assert second["short_description"] == "no service"

    def test_a_listing_says_which_columns_it_is_drawn_with(
        self, world: sessionmaker[Session]
    ) -> None:
        with world() as session:
            fact = _listing(session, REQUEST_ITEM_TABLE)

        assert fact.as_dict()["columns"] == record_tables.column_payload(REQUEST_ITEM_TABLE)

    def test_no_column_is_empty_for_every_row_of_a_table_that_has_the_data(
        self, world: sessionmaker[Session]
    ) -> None:
        """A column the table draws and no row fills is a column that is broken, not empty."""
        with world() as session:
            for table in record_tables.RECORD_TABLE_COLUMNS:
                rows = _listing(session, table).value
                for column in record_tables.columns_for(table):
                    filled = any(row.get(column.field) not in (None, "") for row in rows)
                    assert filled, f"{table}.{column.key} is empty on every row"


class TestAProblemIsOpenedWhenItsFaultBegan:
    """The Problems page dates a problem by ``work_start`` - the record's ``opened_at`` for one with
    none - by the owner's decision of 2026-10-20. The answer said ``opened_at``: another day for the
    same record, and "last week" found other problems than the page's rail counted that week."""

    def _problem(
        self,
        session: Session,
        n: int,
        *,
        opened_at: datetime,
        work_start: datetime | None,
    ) -> None:
        session.add(
            Problem(
                sys_id=f"{n}" * 32,
                number=f"PRB{n}",
                short_description=f"problem {n}",
                state=101,
                opened_at=opened_at,
                work_start=work_start,
                **_common(n),
            )
        )

    def test_the_row_says_the_day_the_page_says(self, factory: sessionmaker[Session]) -> None:
        began = NOW - timedelta(days=10)
        with factory() as session:
            self._problem(session, 1, opened_at=NOW, work_start=began)
            self._problem(session, 2, opened_at=NOW - timedelta(days=3), work_start=None)
            session.commit()
            rows = {row["number"]: row for row in _listing(session, PROBLEM_TABLE).value}

        assert rows["PRB1"]["opened_at"] == began.isoformat()
        assert rows["PRB2"]["opened_at"] == (NOW - timedelta(days=3)).isoformat()

    def test_a_window_places_a_problem_where_the_page_does(
        self, factory: sessionmaker[Session]
    ) -> None:
        week = TimeRange(NOW - timedelta(days=7), NOW + timedelta(hours=1), TimeAxis.CREATED)
        with factory() as session:
            # The record was opened this week, the fault began long before: not "this week's".
            self._problem(session, 1, opened_at=NOW, work_start=NOW - timedelta(days=30))
            # The fault began this week, the record is older: this week's.
            self._problem(session, 2, opened_at=NOW - timedelta(days=30), work_start=NOW)
            # No fault start: the record's own opening decides.
            self._problem(session, 3, opened_at=NOW - timedelta(days=2), work_start=None)
            session.commit()
            fact = execute(
                session,
                StructuredRequest(
                    operation=StructuredOperation.LIST_RECORDS, table=PROBLEM_TABLE, limit=10
                ),
                filters=PlanFilters(),
                time_range=week,
            )

        assert sorted(row["number"] for row in fact.value) == ["PRB2", "PRB3"]
        # And newest first by that same day.
        assert [row["number"] for row in fact.value] == ["PRB2", "PRB3"]
