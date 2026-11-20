"""The Tickets, Requests and Problems dashboards, against real PostgreSQL.

These pin what a chart cannot show: which records a figure rests on, what happens to a record
that cannot be measured, and that the derived facts a panel draws (a model's choice, a first
response, a form's variable) never leak into a population they do not describe.

Every failure mode here still draws a believable page - an average that counted a missing
duration as zero, a rail that quietly dropped the records with no status, a status read from the
wrong field - so the assertions are about meaning, not shape.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text, update
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import get_settings
from app.main import create_app
from app.models.record_facts import (
    IncidentFirstResponse,
    IncidentSla,
    IncidentSlaCheck,
    IncidentSlaResponse,
    RecordClassification,
    RecordFactStep,
    RequestItemVariables,
    SlaDefinition,
)
from app.models.servicenow import Incident, Problem, RequestItem, SysUserGroup
from app.schemas.time_range import TimeRange
from app.services.dashboards import false_urgent, problems, request_items, tickets
from app.services.record_facts import first_response_evidence
from app.services.servicenow import registry

pytestmark = pytest.mark.integration

TZ = "Asia/Jerusalem"
TEAM_A = "a" * 32
TEAM_B = "b" * 32

AUGUST = TimeRange(
    start=datetime(2026, 8, 1, tzinfo=UTC), end=datetime(2026, 9, 1, tzinfo=UTC), timezone=TZ
)
IN_AUGUST = datetime(2026, 8, 10, 12, 0, tzinfo=UTC)
BEFORE = datetime(2026, 7, 10, 12, 0, tzinfo=UTC)

#: Far from every boundary here, so a figure that read it by mistake would be visibly wrong.
NEVER_AN_AXIS = datetime(2026, 12, 31, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text(
                    "TRUNCATE incident, problem, sc_req_item, sys_user_group, teams, "
                    "record_classifications, incident_first_responses, incident_sla_responses, "
                    "request_item_variables, "
                    "sla_definitions, incident_slas, incident_sla_checks, record_fact_steps "
                    "RESTART IDENTITY CASCADE"
                )
            )

    empty()
    try:
        yield
    finally:
        empty()


@pytest.fixture
def configure(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    """Set environment settings for one test and put the cached settings back after it."""

    def apply(**env: str | None) -> None:
        for key, value in env.items():
            if value is None:
                monkeypatch.delenv(key, raising=False)
            else:
                monkeypatch.setenv(key, value)
        get_settings.cache_clear()

    yield apply
    monkeypatch.undo()
    get_settings.cache_clear()


def company_registry() -> registry.Registry:
    return registry.load_registry(profile=registry.PROFILE_COMPANY)


@pytest.fixture
def company() -> Iterator[None]:
    """The company's profile: Urgent is Impact 4, the environment has its four choices."""
    with registry.use_registry(company_registry()):
        yield


@pytest.fixture
def sla_sources_on() -> Iterator[None]:
    """The company's registry with the two SLA sources switched on.

    They are off (the owner cancelled pulling ``task_sla``), and a card that depends on them says
    so; the card's own tests run with them on, in the profile that has the environment choices.
    """
    base = company_registry()
    changes = {
        name: dataclasses.replace(base.source(name), enabled=True)
        for name in ("task_sla", "contract_sla")
    }
    with registry.use_registry(base, **changes):
        yield


_UNSET: Any = object()

#: The stored ``state`` each stage of a page is made of (the registry's state ladders), so the
#: tests keep saying which stage a record is in and this puts it where the page reads it.
TICKET_STATES = {"new": 1, "awaiting_caller": 4, "in_progress": 2, "closed": 7}
PROBLEM_STATES = {"investigating": 101, "resolved": 106}
REQUEST_STATES = {"open": 1, "in_progress": 2, "closed": 3, "awaiting_caller": 6}


def _state_of(states: dict[str, int], status: str | None, state: Any) -> int | None:
    if state is not _UNSET:
        return state
    return None if status is None else states[status]


def ticket(
    db: Session,
    sys_id: str,
    *,
    opened_at: datetime | None = IN_AUGUST,
    closed_at: datetime | None = None,
    status: str | None = "in_progress",
    impact: int | None = 2,
    team: str | None = TEAM_A,
    state: Any = _UNSET,
    created_on: datetime | None = None,
    environment: str | None = "1",
) -> Incident:
    row = Incident(
        sys_id=sys_id,
        number=f"INC{sys_id[:7]}",
        short_description=f"ticket {sys_id[:4]}",
        sys_created_on=created_on or opened_at,
        sys_updated_on=NEVER_AN_AXIS,
        state=_state_of(TICKET_STATES, status, state),
        active=True,
        impact=impact,
        assignment_group=team,
        opened_at=opened_at,
        closed_at=closed_at,
        u_environment=environment,
    )
    db.add(row)
    db.flush()
    return row


def problem(
    db: Session,
    sys_id: str,
    *,
    opened_at: datetime | None = IN_AUGUST,
    resolved_at: datetime | None = None,
    status: str | None = "investigating",
    team: str | None = TEAM_A,
    state: Any = _UNSET,
) -> Problem:
    row = Problem(
        sys_id=sys_id,
        number=f"PRB{sys_id[:7]}",
        short_description=f"problem {sys_id[:4]}",
        sys_updated_on=NEVER_AN_AXIS,
        state=_state_of(PROBLEM_STATES, status, state),
        active=True,
        assignment_group=team,
        opened_at=opened_at,
        resolved_at=resolved_at,
        # A problem is opened at its work_start and closed at its work_end.
        work_start=opened_at,
        work_end=resolved_at,
    )
    db.add(row)
    db.flush()
    return row


def closed_request(db: Session, sys_id: str, **kwargs: Any) -> RequestItem:
    """A request in the closed stage: the only kind the four resource panels draw (2026-10-27)."""
    return request_item(db, sys_id, status="closed", **kwargs)


def request_item(
    db: Session,
    sys_id: str,
    *,
    opened_at: datetime | None = IN_AUGUST,
    status: str | None = "open",
    team: str | None = TEAM_A,
    state: Any = _UNSET,
    parent: Any = _UNSET,
) -> RequestItem:
    """A request. ``parent`` is the name of its assignment group's parent as the request's own read
    carried it (``assignment_group.parent``): a name, ``None`` for a group with no parent, or left
    out for a request whose read did not carry it yet."""
    attributes: dict[str, Any] = {}
    if parent is not _UNSET:
        attributes["group_parent"] = (
            None if parent is None else {"value": f"p-{parent}"[:32], "label": parent}
        )
    row = RequestItem(
        sys_id=sys_id,
        number=f"RITM{sys_id[:7]}",
        short_description=f"request {sys_id[:4]}",
        sys_updated_on=NEVER_AN_AXIS,
        state=_state_of(REQUEST_STATES, status, state),
        active=True,
        priority=4,
        assignment_group=team,
        opened_at=opened_at,
        attributes=attributes,
    )
    db.add(row)
    db.flush()
    return row


#: The old per-form columns and the request-item column each one now lives in. The dashboards read
#: the item's own columns; the tests keep saying "CPU of 64" and this helper puts it where it is.
_ITEM_COLUMNS = {
    "cpu_gb": "u_cpu",
    "memory_gb": "u_memory",
    "object_storage_tb": "u_object",
    "block_storage_tb": "u_block",
}


def variables(db: Session, row: RequestItem, **columns: object) -> RequestItemVariables:
    project = columns.pop("project", None)
    if project is not None:
        # A project is its identity beside its name; a test names the project and gets both.
        row.u_project = f"proj-{project}"[:32]
        row.u_project_name = str(project)
    for old, new in _ITEM_COLUMNS.items():
        if old in columns:
            setattr(row, new, columns.pop(old))
    facts = RequestItemVariables(
        request_item_sys_id=row.sys_id,
        variables={},
        source_updated_at=NEVER_AN_AXIS,
        checked_at=NEVER_AN_AXIS,
        **columns,
    )
    db.add(facts)
    db.flush()
    return facts


def nature_of(db: Session, row: Problem, label: str | None, **kw: object) -> None:
    status = kw.pop("status", "accepted" if label else "model_unavailable")
    db.add(
        RecordClassification(
            source_table="problem",
            source_sys_id=row.sys_id,
            task="problem_nature",
            label=label,
            status=status,
            confidence=Decimal("0.900") if label else None,
            input_fingerprint="f" * 64,
            classifier_version="pn-1",
            model_name="test-model",
            source_updated_at=NEVER_AN_AXIS,
            classified_at=NEVER_AN_AXIS,
        )
    )
    db.flush()


def keys(rows: list[dict], field: str) -> list:
    return [row[field] for row in rows]


class TestTicketRail:
    def test_a_ticket_is_in_the_stage_its_state_says(self, db: Session) -> None:
        ticket(db, "1" * 32, state=1)  # New
        ticket(db, "2" * 32, state=2)  # In Progress
        ticket(db, "3" * 32, state=2)
        ticket(db, "4" * 32, state=6)  # Resolved
        ticket(db, "5" * 32, state=7)  # Closed
        ticket(db, "6" * 32, state=4)  # Awaiting Caller

        result = tickets.board(db, AUGUST, team=None, impacts=())

        counts = {stage["key"]: stage["count"] for stage in result["stages"]}
        assert counts == {"new": 1, "awaiting_caller": 1, "in_progress": 2, "closed": 2}
        assert result["total"] == 6
        assert result["unclassified_count"] == 0
        assert result["unsupported_count"] == 0

    def test_on_hold_and_canceled_tickets_are_not_shown_anywhere(self, db: Session) -> None:
        from app.services.dashboards import details

        ticket(db, "1" * 32, state=2)
        ticket(db, "2" * 32, state=3)  # On Hold
        ticket(db, "3" * 32, state=8)  # Canceled

        result = tickets.board(db, AUGUST, team=None, impacts=())

        assert result["total"] == 1
        assert result["unclassified_count"] == 0
        assert result["unsupported_count"] == 0
        assert details.incident(db, "2" * 32) is None
        assert details.incident(db, "1" * 32) is not None

    def test_the_old_custom_status_is_not_a_column_any_more(self) -> None:
        assert not hasattr(Incident, "u_new_status")
        assert not hasattr(Problem, "u_new_status")
        assert not hasattr(RequestItem, "u_new_status")

    def test_the_stages_come_in_the_order_the_rail_draws_them_with_their_words(
        self, db: Session
    ) -> None:
        result = tickets.board(db, AUGUST, team=None, impacts=())

        assert keys(result["stages"], "key") == ["new", "awaiting_caller", "in_progress", "closed"]
        assert keys(result["stages"], "label") == ["חדש", "ממתין לפונה", "בטיפול", "נסגר"]

    def test_a_ticket_with_no_state_is_counted_apart_and_not_dropped(self, db: Session) -> None:
        ticket(db, "1" * 32, state=1)
        ticket(db, "2" * 32, state=None)
        ticket(db, "3" * 32, state=None)

        result = tickets.board(db, AUGUST, team=None, impacts=())

        assert result["total"] == 1
        assert result["unclassified_count"] == 2

    def test_a_state_the_page_does_not_know_is_unsupported_and_not_guessed(
        self, db: Session
    ) -> None:
        ticket(db, "1" * 32, state=1)
        ticket(db, "2" * 32, state=5)
        ticket(db, "3" * 32, state=9)

        result = tickets.board(db, AUGUST, team=None, impacts=())

        assert result["total"] == 1
        assert result["unsupported_count"] == 2

    def test_every_ticket_is_in_exactly_one_place(self, db: Session) -> None:
        for index, state in enumerate([1, 7, None, 5, 2, 1]):
            ticket(db, f"{index}" * 32, state=state)

        result = tickets.board(db, AUGUST, team=None, impacts=())

        assert result["total"] + result["unclassified_count"] + result["unsupported_count"] == 6

    def test_shares_are_fractions_of_the_classified_tickets(self, db: Session) -> None:
        for index in range(3):
            ticket(db, f"{index}" * 32, status="new")
        ticket(db, "9" * 32, status="closed")
        ticket(db, "8" * 32, status=None)

        result = tickets.board(db, AUGUST, team=None, impacts=())

        shares = {stage["key"]: stage["share"] for stage in result["stages"]}
        assert shares["new"] == pytest.approx(0.75)
        assert shares["closed"] == pytest.approx(0.25)
        assert shares["awaiting_caller"] == 0
        assert sum(shares.values()) == pytest.approx(1)

    def test_an_empty_period_has_no_share_rather_than_a_division_by_zero(self, db: Session) -> None:
        result = tickets.board(db, AUGUST, team=None, impacts=())

        assert result["total"] == 0
        assert all(stage["share"] is None for stage in result["stages"])

    def test_membership_is_the_opening_not_the_closing(self, db: Session) -> None:
        ticket(db, "1" * 32, opened_at=IN_AUGUST, status="new")
        ticket(db, "2" * 32, opened_at=BEFORE, closed_at=IN_AUGUST, status="closed")

        assert tickets.board(db, AUGUST, team=None, impacts=())["total"] == 1

    def test_a_team_narrows_by_identity(self, db: Session) -> None:
        ticket(db, "1" * 32, team=TEAM_A)
        ticket(db, "2" * 32, team=TEAM_B)

        assert tickets.board(db, AUGUST, team=TEAM_B, impacts=())["total"] == 1


class TestTicketImpact:
    @pytest.mark.parametrize(("value", "level"), [(1, "high"), (2, "normal"), (3, "low")])
    def test_impact_is_the_incidents_own_impact_field(
        self, db: Session, value: int, level: str
    ) -> None:
        ticket(db, "1" * 32, impact=value)

        others = tuple(other for other in ("low", "normal", "high") if other != level)

        assert tickets.board(db, AUGUST, team=None, impacts=(level,))["total"] == 1
        assert tickets.board(db, AUGUST, team=None, impacts=others)["total"] == 0

    def test_priority_and_urgency_have_no_say(self, db: Session) -> None:
        row = ticket(db, "1" * 32, impact=3)
        row.priority = 1
        row.urgency = 1
        db.flush()

        assert tickets.board(db, AUGUST, team=None, impacts=("low",))["total"] == 1
        assert tickets.board(db, AUGUST, team=None, impacts=("high",))["total"] == 0

    def test_selecting_every_level_is_no_restriction_and_keeps_an_unrated_ticket(
        self, db: Session
    ) -> None:
        ticket(db, "1" * 32, impact=None)
        ticket(db, "2" * 32, impact=9)

        every = ("low", "normal", "high", "urgent")
        assert tickets.board(db, AUGUST, team=None, impacts=every)["total"] == 2
        assert tickets.board(db, AUGUST, team=None, impacts=())["total"] == 2
        # Narrower than everything, a ticket with no usable impact has none to match.
        assert tickets.board(db, AUGUST, team=None, impacts=("high",))["total"] == 0

    def test_urgent_is_offered_but_matches_nothing_while_the_instance_has_no_such_value(
        self, db: Session
    ) -> None:
        for index, value in enumerate((1, 2, 3)):
            ticket(db, f"{index + 1}" * 32, impact=value)

        assert tickets.board(db, AUGUST, team=None, impacts=("urgent",))["total"] == 0
        # Narrowing to Urgent is an empty page, not "no restriction".
        assert tickets.board(db, AUGUST, team=None, impacts=("urgent", "low"))["total"] == 1

    def test_urgent_is_the_value_the_instance_defines_for_it(
        self, db: Session, configure: object
    ) -> None:
        configure(INCIDENT_IMPACT_URGENT_VALUE="4")  # type: ignore[operator]
        ticket(db, "1" * 32, impact=4)
        ticket(db, "2" * 32, impact=1)

        assert tickets.board(db, AUGUST, team=None, impacts=("urgent",))["total"] == 1
        assert tickets.board(db, AUGUST, team=None, impacts=("high",))["total"] == 1
        record = tickets.records(
            db, AUGUST, status="in_progress", team=None, impacts=("urgent",), limit=10
        )["records"][0]
        assert record["impact"] == "urgent"
        assert record["impact_label"] == "Urgent"

    def test_two_levels_are_an_or(self, db: Session) -> None:
        ticket(db, "1" * 32, impact=1)
        ticket(db, "2" * 32, impact=2)
        ticket(db, "3" * 32, impact=3)

        assert tickets.board(db, AUGUST, team=None, impacts=("high", "low"))["total"] == 2


class TestTicketDurations:
    def test_handling_time_is_closure_minus_opening_averaged_per_team(self, db: Session) -> None:
        ticket(db, "1" * 32, team=TEAM_A, status="closed", closed_at=IN_AUGUST + timedelta(hours=2))
        ticket(db, "2" * 32, team=TEAM_A, status="closed", closed_at=IN_AUGUST + timedelta(hours=4))
        ticket(db, "3" * 32, team=TEAM_B, status="closed", closed_at=IN_AUGUST + timedelta(hours=1))

        result = tickets.handling_duration(db, AUGUST, team=None, impacts=())

        by_team = {row["team_id"]: row for row in result["teams"]}
        assert by_team[TEAM_A]["average_seconds"] == pytest.approx(3 * 3600)
        assert by_team[TEAM_A]["count"] == 2
        assert by_team[TEAM_B]["average_seconds"] == pytest.approx(3600)
        assert keys(result["teams"], "team_id") == [TEAM_A, TEAM_B]

    def test_only_closed_tickets_have_a_handling_time(self, db: Session) -> None:
        ticket(db, "1" * 32, status="closed", closed_at=IN_AUGUST + timedelta(hours=2))
        # Still being worked on: it has an age, not a handling time, even if a stale closing
        # time is sitting on the row.
        ticket(db, "2" * 32, status="in_progress", closed_at=IN_AUGUST + timedelta(hours=50))
        ticket(db, "3" * 32, status="new")

        result = tickets.handling_duration(db, AUGUST, team=None, impacts=())

        assert keys(result["records"], "sys_id") == ["1" * 32]
        assert result["measured_count"] == 1
        assert result["population_count"] == 1

    def test_a_closed_ticket_with_no_closing_time_is_counted_and_not_averaged(
        self, db: Session
    ) -> None:
        ticket(db, "1" * 32, status="closed", closed_at=IN_AUGUST + timedelta(hours=2))
        ticket(db, "2" * 32, status="closed", closed_at=None)

        result = tickets.handling_duration(db, AUGUST, team=None, impacts=())

        assert result["teams"][0]["average_seconds"] == pytest.approx(2 * 3600)
        assert result["measured_count"] == 1
        assert result["population_count"] == 2

    def test_a_valid_zero_duration_is_a_duration(self, db: Session) -> None:
        ticket(db, "1" * 32, status="closed", closed_at=IN_AUGUST)
        ticket(db, "2" * 32, status="closed", closed_at=IN_AUGUST + timedelta(hours=2))

        result = tickets.handling_duration(db, AUGUST, team=None, impacts=())

        assert result["measured_count"] == 2
        assert result["teams"][0]["average_seconds"] == pytest.approx(3600)

    def test_a_closing_before_the_opening_is_a_fault_and_not_a_duration(self, db: Session) -> None:
        ticket(db, "1" * 32, status="closed", closed_at=IN_AUGUST - timedelta(hours=1))

        result = tickets.handling_duration(db, AUGUST, team=None, impacts=())

        assert result["teams"] == []
        assert result["measured_count"] == 0
        assert result["population_count"] == 1

    def test_resolved_at_is_not_a_closing_time(self, db: Session) -> None:
        row = ticket(db, "1" * 32, status="closed", closed_at=None)
        row.resolved_at = IN_AUGUST + timedelta(hours=3)
        db.flush()

        assert tickets.handling_duration(db, AUGUST, team=None, impacts=())["measured_count"] == 0

    def test_the_table_keeps_the_longest_and_carries_the_impact(self, db: Session) -> None:
        ticket(db, "1" * 32, impact=1, status="closed", closed_at=IN_AUGUST + timedelta(hours=1))
        ticket(db, "2" * 32, impact=3, status="closed", closed_at=IN_AUGUST + timedelta(hours=9))
        ticket(db, "3" * 32, impact=2, status="closed", closed_at=IN_AUGUST + timedelta(hours=5))

        result = tickets.handling_duration(db, AUGUST, team=None, impacts=(), limit=2)

        # The two that waited longest are the table; it lays them out by its SLA column first
        # (Normal before Low), so the nine-hour Low ticket is second.
        assert keys(result["records"], "sys_id") == ["3" * 32, "2" * 32]
        assert keys(result["records"], "impact_label") == ["Normal", "Low"]
        assert result["records"][1]["duration_seconds"] == pytest.approx(9 * 3600)
        assert result["records"][1]["ended_at"] is not None

    def test_first_response_is_the_instances_own_time(self, db: Session) -> None:
        answered = ticket(db, "1" * 32, team=TEAM_A)
        ticket(db, "2" * 32, team=TEAM_A)  # nobody has answered: no time, no duration
        ticket(db, "3" * 32, team=TEAM_A)
        answered.u_first_response_at = IN_AUGUST + timedelta(minutes=30)
        db.flush()

        result = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert result["teams"][0]["average_seconds"] == pytest.approx(30 * 60)
        assert result["teams"][0]["count"] == 1
        assert result["measured_count"] == 1
        assert result["population_count"] == 3
        assert keys(result["records"], "sys_id") == [answered.sys_id]

    def test_the_creation_time_is_never_a_response(self, db: Session) -> None:
        ticket(db, "1" * 32)

        result = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert result["measured_count"] == 0
        assert result["teams"] == []

    def test_a_first_response_before_the_ticket_opened_is_a_fault_and_not_a_duration(
        self, db: Session
    ) -> None:
        early = ticket(db, "1" * 32)
        early.u_first_response_at = IN_AUGUST - timedelta(minutes=5)
        db.flush()

        result = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert result["teams"] == []
        assert result["measured_count"] == 0

    def test_a_duration_panel_follows_the_same_impact_filter_as_the_rail(self, db: Session) -> None:
        ticket(db, "1" * 32, impact=1, status="closed", closed_at=IN_AUGUST + timedelta(hours=1))
        ticket(db, "2" * 32, impact=3, status="closed", closed_at=IN_AUGUST + timedelta(hours=7))

        result = tickets.handling_duration(db, AUGUST, team=None, impacts=("high",))

        assert keys(result["records"], "sys_id") == ["1" * 32]
        assert result["population_count"] == 1


class TestRequests:
    def test_the_rail_names_the_four_stages(self, db: Session) -> None:
        request_item(db, "1" * 32, status="open")
        request_item(db, "2" * 32, status="awaiting_caller")
        request_item(db, "3" * 32, status="in_progress")
        request_item(db, "4" * 32, status="closed")
        request_item(db, "5" * 32, status="closed")

        result = request_items.board(db, AUGUST, team=None, impacts=())

        assert keys(result["stages"], "key") == ["open", "awaiting_caller", "in_progress", "closed"]
        assert keys(result["stages"], "label") == ["נפתחו", "ממתין לפונה", "בטיפול", "נסגרו"]
        assert keys(result["stages"], "count") == [1, 1, 1, 2]

    def test_a_request_with_no_state_is_unclassified_and_an_unknown_one_unsupported(
        self, db: Session
    ) -> None:
        request_item(db, "1" * 32, status=None)
        request_item(db, "2" * 32, state=9)

        result = request_items.board(db, AUGUST, team=None, impacts=())

        assert result["total"] == 0
        assert result["unclassified_count"] == 1
        assert result["unsupported_count"] == 1

    def test_urgent_is_the_catalogue_variable_and_nothing_else(self, db: Session) -> None:
        urgent = request_item(db, "1" * 32, status="open")
        normal = request_item(db, "2" * 32, status="open")
        request_item(db, "3" * 32, status="open")  # no form read at all
        unanswered = request_item(db, "4" * 32, status="open")
        variables(db, urgent, urgent_production_issue=True)
        variables(db, normal, urgent_production_issue=False)
        variables(db, unanswered, urgent_production_issue=None)

        def total(*impacts: str) -> int:
            return request_items.board(db, AUGUST, team=None, impacts=impacts)["total"]

        assert total("urgent") == 1
        # Normal is everything that is not Urgent: the explicit false, the unanswered form and the
        # request nobody has read a form for - not only the one that said false.
        assert total("normal") == 3
        assert total("urgent", "normal") == 4
        assert total() == 4

    def test_priority_and_urgency_never_make_a_request_urgent(self, db: Session) -> None:
        row = request_item(db, "1" * 32)
        row.priority = 1
        row.urgency = 1
        db.flush()

        assert request_items.board(db, AUGUST, team=None, impacts=("urgent",))["total"] == 0

    def test_projects_are_summed_and_the_biggest_come_first(self, db: Session) -> None:
        one = closed_request(db, "1" * 32)
        two = closed_request(db, "2" * 32)
        three = closed_request(db, "3" * 32)
        variables(db, one, project="Atlas", object_storage_tb=Decimal("10"))
        variables(db, two, project="Atlas", object_storage_tb=Decimal("15"))
        variables(db, three, project="Nova", object_storage_tb=Decimal("20"))

        result = request_items.resource(db, AUGUST, kind="object_storage", team=None, impacts=())

        assert result["unit"] == "TB"
        assert [(p["project"], p["total"], p["request_count"]) for p in result["projects"]] == [
            ("Atlas", 25.0, 2),
            ("Nova", 20.0, 1),
        ]
        assert keys(result["requests"], "sys_id") == ["3" * 32, "2" * 32, "1" * 32]

    def test_the_whole_quantity_is_said_not_only_what_the_bars_draw(self, db: Session) -> None:
        # Seven projects, five bars: the figure at the foot of the chart is all seven.
        for index in range(7):
            row = closed_request(db, f"{index}" * 32)
            variables(db, row, project=f"P{index}", cpu_gb=Decimal(index + 1))

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert len(result["projects"]) == 5
        assert result["total_quantity"] == 28.0
        assert result["status_key"] == "closed"

    def test_an_empty_panel_has_a_total_of_zero(self, db: Session) -> None:
        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert result["total_quantity"] == 0.0
        assert result["measured_count"] == 0

    def test_only_closed_requests_are_in_the_panels_and_the_rail_still_counts_them_all(
        self, db: Session
    ) -> None:
        for sys_id, status in (
            ("1" * 32, "open"),
            ("2" * 32, "awaiting_caller"),
            ("3" * 32, "in_progress"),
            ("4" * 32, "closed"),
        ):
            row = request_item(db, sys_id, status=status)
            variables(db, row, cpu_gb=Decimal("8"), project="Atlas")
        unknown = request_item(db, "5" * 32, state=9)  # a state the page does not know
        variables(db, unknown, cpu_gb=Decimal("8"), project="Atlas")

        panel = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())
        bar = request_items.bar_records(
            db, AUGUST, kind="cpu", project="proj-Atlas", team=None, impacts=()
        )
        everything = request_items.bar_records(
            db, AUGUST, kind="cpu", project=None, team=None, impacts=()
        )

        assert keys(panel["requests"], "sys_id") == ["4" * 32]
        assert panel["population_count"] == panel["measured_count"] == 1
        assert panel["total_quantity"] == 8.0
        assert [(p["project"], p["total"]) for p in panel["projects"]] == [("Atlas", 8.0)]
        # The list behind a bar is the bar's own set: the closed request, and only it.
        assert keys(bar["records"], "sys_id") == keys(everything["records"], "sys_id") == ["4" * 32]
        assert bar["total"] == panel["projects"][0]["request_count"] == 1
        # The rail is not narrowed: every request is in the stage it is in now.
        board = request_items.board(db, AUGUST, team=None, impacts=())
        assert keys(board["stages"], "count") == [1, 1, 1, 1]
        assert board["unsupported_count"] == 1

    def test_a_request_that_did_not_ask_for_the_resource_is_in_neither_view(
        self, db: Session
    ) -> None:
        asked = closed_request(db, "1" * 32)
        other = closed_request(db, "2" * 32)
        no_form = closed_request(db, "3" * 32)
        zero = closed_request(db, "4" * 32)
        closed_request(db, "5" * 32)
        variables(db, asked, memory_gb=Decimal("512"))
        variables(db, other, cpu_gb=Decimal("64"))
        variables(db, no_form)
        variables(db, zero, memory_gb=Decimal("0"))
        del no_form

        result = request_items.resource(db, AUGUST, kind="memory", team=None, impacts=())

        assert keys(result["requests"], "sys_id") == ["1" * 32]
        assert result["unit"] == "GB"
        assert result["measured_count"] == 1
        assert result["population_count"] == 5

    def test_each_request_is_named_by_its_status(self, db: Session) -> None:
        row = closed_request(db, "1" * 32)
        variables(db, row, cpu_gb=Decimal("8"))

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert result["unit"] == "GB"
        assert result["requests"][0]["status_label"] == "נסגרה"
        assert result["requests"][0]["status_value"] == "3"

    def test_a_request_with_no_project_is_one_bucket_of_its_own(self, db: Session) -> None:
        row = closed_request(db, "1" * 32)
        variables(db, row, block_storage_tb=Decimal("3"))

        result = request_items.resource(db, AUGUST, kind="block_storage", team=None, impacts=())

        assert result["projects"][0]["project"] is None
        assert result["projects"][0]["project_id"] is None
        # The page has no planned date to show - ServiceNow holds none - so it shows when the
        # request was opened.
        assert "planned_date" not in result["requests"][0]
        assert result["requests"][0]["opened_at"] == IN_AUGUST.isoformat()

    def test_two_projects_with_one_name_are_two_bars(self, db: Session) -> None:
        one = closed_request(db, "1" * 32)
        two = closed_request(db, "2" * 32)
        for row, identity in ((one, "a" * 32), (two, "b" * 32)):
            row.u_project = identity
            row.u_project_name = "Atlas"
            row.u_object = Decimal("5")
        db.flush()

        result = request_items.resource(db, AUGUST, kind="object_storage", team=None, impacts=())

        assert [(p["project_id"], p["project"]) for p in result["projects"]] == [
            ("a" * 32, "Atlas"),
            ("b" * 32, "Atlas"),
        ]

    def test_a_request_for_cpu_and_block_is_one_request_in_two_independent_panels(
        self, db: Session
    ) -> None:
        row = closed_request(db, "1" * 32)
        row.u_cpu = Decimal("8")
        row.u_block = Decimal("150")
        db.flush()

        cpu = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())
        block = request_items.resource(db, AUGUST, kind="block_storage", team=None, impacts=())
        memory = request_items.resource(db, AUGUST, kind="memory", team=None, impacts=())

        assert [r["quantity"] for r in cpu["requests"]] == [8.0]
        assert [r["quantity"] for r in block["requests"]] == [150.0]
        assert memory["requests"] == []
        # Counted once in the population, whichever panel asks.
        assert cpu["population_count"] == block["population_count"] == 1
        assert request_items.board(db, AUGUST, team=None, impacts=())["total"] == 1

    def test_zero_and_missing_are_not_asked_for(self, db: Session) -> None:
        zero = closed_request(db, "1" * 32)
        closed_request(db, "2" * 32)  # u_memory never set: NULL
        zero.u_memory = Decimal("0")
        db.flush()

        result = request_items.resource(db, AUGUST, kind="memory", team=None, impacts=())

        assert result["requests"] == []
        assert result["measured_count"] == 0
        assert result["population_count"] == 2

    @pytest.mark.parametrize(
        ("raw", "urgent"),
        [
            ("true", True),
            ("TRUE", True),
            ("1", True),
            ("false", False),
            ("0", False),
            ("maybe", None),
            ("", None),
            (None, None),
        ],
    )
    def test_the_variable_text_is_normalised_and_never_read_by_truthiness(
        self, db: Session, raw: str | None, urgent: bool | None
    ) -> None:
        row = request_item(db, "1" * 32)
        row.urgent_production_issue_raw = raw
        db.flush()

        def count(*impacts: str) -> int:
            return request_items.board(db, AUGUST, team=None, impacts=impacts)["total"]

        assert count("urgent") == (1 if urgent is True else 0)
        # Normal is "not Urgent": false and unknown alike, so an unreadable answer is not lost.
        assert count("normal") == (0 if urgent is True else 1)

    def test_an_explicit_false_in_the_variable_wins_over_an_older_form_reading(
        self, db: Session
    ) -> None:
        row = request_item(db, "1" * 32)
        row.urgent_production_issue_raw = "false"
        variables(db, row, urgent_production_issue=True)

        assert request_items.board(db, AUGUST, team=None, impacts=("urgent",))["total"] == 0

    def test_a_variable_that_was_not_returned_falls_back_to_the_form_reading(
        self, db: Session
    ) -> None:
        row = request_item(db, "1" * 32)
        variables(db, row, urgent_production_issue=True)

        assert request_items.board(db, AUGUST, team=None, impacts=("urgent",))["total"] == 1

    def test_only_the_top_five_projects_are_drawn(self, db: Session) -> None:
        for index in range(7):
            row = closed_request(db, f"{index}" * 32)
            variables(db, row, project=f"P{index}", cpu_gb=Decimal(index + 1))

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert [p["project"] for p in result["projects"]] == ["P6", "P5", "P4", "P3", "P2"]

    def test_a_resource_panel_follows_the_impact_filter(self, db: Session) -> None:
        urgent = closed_request(db, "1" * 32)
        normal = closed_request(db, "2" * 32)
        variables(db, urgent, urgent_production_issue=True, cpu_gb=Decimal("8"))
        variables(db, normal, urgent_production_issue=False, cpu_gb=Decimal("64"))

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=("urgent",))

        assert keys(result["requests"], "sys_id") == ["1" * 32]
        assert result["population_count"] == 1

    def test_ties_rank_deterministically(self, db: Session) -> None:
        for sys_id in ("c" * 32, "a" * 32, "b" * 32):
            row = closed_request(db, sys_id)
            variables(db, row, cpu_gb=Decimal("8"))

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert keys(result["requests"], "sys_id") == ["a" * 32, "b" * 32, "c" * 32]


class TestProblems:
    def test_the_rail_has_two_stages_read_from_the_state(self, db: Session) -> None:
        problem(db, "1" * 32, state=101)  # Open
        problem(db, "2" * 32, state=102)  # Investigating
        problem(db, "3" * 32, state=106)  # Resolved
        problem(db, "4" * 32, state=106)
        problem(db, "5" * 32, status=None)
        problem(db, "6" * 32, state=108)  # not a stage of this page

        result = problems.board(db, AUGUST, team=None)

        assert keys(result["stages"], "key") == ["investigating", "resolved"]
        assert keys(result["stages"], "label") == ["עדיין בתחקור", 'סה"כ נפתרו']
        assert keys(result["stages"], "count") == [2, 2]
        assert result["stages"][0]["share"] == pytest.approx(0.5)
        assert result["unclassified_count"] == 1
        assert result["unsupported_count"] == 1

    def test_resolution_time_is_over_the_problems_that_are_resolved(self, db: Session) -> None:
        problem(db, "1" * 32, status="resolved", resolved_at=IN_AUGUST + timedelta(hours=10))
        problem(db, "2" * 32, status="resolved", resolved_at=IN_AUGUST + timedelta(hours=20))
        problem(db, "3" * 32, status="investigating", resolved_at=IN_AUGUST + timedelta(hours=99))

        result = problems.resolution_duration(db, AUGUST, team=None)

        assert result["teams"][0]["average_seconds"] == pytest.approx(15 * 3600)
        assert result["teams"][0]["count"] == 2
        assert result["population_count"] == 2
        assert keys(result["records"], "sys_id") == ["2" * 32, "1" * 32]
        assert result["records"][0]["ended_at"] is not None

    def test_a_resolved_problem_with_no_resolution_time_is_counted_and_not_averaged(
        self, db: Session
    ) -> None:
        problem(db, "1" * 32, status="resolved", resolved_at=None)

        result = problems.resolution_duration(db, AUGUST, team=None)

        assert result["teams"] == []
        assert result["measured_count"] == 0
        assert result["population_count"] == 1

    def test_a_valid_zero_resolution_time_is_a_duration(self, db: Session) -> None:
        problem(db, "1" * 32, status="resolved", resolved_at=IN_AUGUST)

        result = problems.resolution_duration(db, AUGUST, team=None)

        assert result["measured_count"] == 1
        assert result["teams"][0]["average_seconds"] == 0

    def test_age_in_investigation_is_how_long_an_open_problem_has_been_open(
        self, db: Session
    ) -> None:
        now = datetime.now(UTC)
        window = TimeRange(start=now - timedelta(days=10), end=now + timedelta(days=1), timezone=TZ)
        problem(db, "1" * 32, status="investigating", opened_at=now - timedelta(hours=48))
        problem(db, "2" * 32, status="investigating", opened_at=now - timedelta(hours=24))
        problem(
            db,
            "3" * 32,
            status="resolved",
            opened_at=now - timedelta(hours=100),
            resolved_at=now - timedelta(hours=1),
        )

        result = problems.investigation_age(db, window, team=None)

        assert result["teams"][0]["count"] == 2
        assert result["teams"][0]["average_seconds"] == pytest.approx(36 * 3600, rel=0.01)
        assert keys(result["records"], "sys_id") == ["1" * 32, "2" * 32]
        assert result["records"][0]["ended_at"] is None

    def test_a_team_narrows_every_problem_panel(self, db: Session) -> None:
        problem(db, "1" * 32, status="investigating", team=TEAM_A)
        problem(db, "2" * 32, status="resolved", team=TEAM_B, resolved_at=IN_AUGUST)

        assert problems.board(db, AUGUST, team=TEAM_B)["total"] == 1
        assert problems.resolution_duration(db, AUGUST, team=TEAM_A)["population_count"] == 0


class TestProblemNature:
    def test_each_team_is_split_by_the_nature_a_model_chose(self, db: Session) -> None:
        for sys_id, team, label in (
            ("1" * 32, TEAM_A, "resources"),
            ("2" * 32, TEAM_A, "resources"),
            ("3" * 32, TEAM_A, "infrastructure"),
            ("4" * 32, TEAM_B, "security"),
        ):
            nature_of(db, problem(db, sys_id, team=team), label)

        result = problems.nature(db, AUGUST, team=None)

        by_team = {t["team_id"]: t for t in result["teams"]}
        assert by_team[TEAM_A]["total"] == 3
        assert [(n["key"], n["count"]) for n in by_team[TEAM_A]["natures"]] == [
            ("resources", 2),
            ("infrastructure", 1),
        ]
        assert keys(result["natures"], "key") == ["resources", "infrastructure", "security"]
        assert result["classified_count"] == 4

    def test_the_natures_come_in_the_vocabularys_order_with_their_hebrew_labels(
        self, db: Session
    ) -> None:
        for sys_id, label in (("1" * 32, "software"), ("2" * 32, "configuration")):
            nature_of(db, problem(db, sys_id), label)

        result = problems.nature(db, AUGUST, team=None)

        assert keys(result["natures"], "key") == ["configuration", "software"]
        assert keys(result["natures"], "label") == ["שגיאת תצורה", "תקלת תוכנה"]

    def test_a_problem_nobody_classified_is_not_filed_under_other(self, db: Session) -> None:
        nature_of(db, problem(db, "1" * 32), "infrastructure")
        problem(db, "2" * 32)
        nature_of(db, problem(db, "3" * 32), None, status="insufficient_evidence")
        nature_of(db, problem(db, "4" * 32), None, status="low_confidence")

        result = problems.nature(db, AUGUST, team=None)

        assert result["classified_count"] == 1
        assert result["unclassified_count"] == 3
        assert "other" not in keys(result["natures"], "key")

    def test_the_nature_covers_resolved_and_investigated_problems_alike(self, db: Session) -> None:
        nature_of(db, problem(db, "1" * 32, status="investigating"), "infrastructure")
        nature_of(db, problem(db, "2" * 32, status="resolved"), "infrastructure")

        assert problems.nature(db, AUGUST, team=None)["classified_count"] == 2

    def test_a_verdict_about_another_table_does_not_count_as_a_problem_nature(
        self, db: Session
    ) -> None:
        row = problem(db, "1" * 32)
        db.add(
            RecordClassification(
                source_table="incident",
                source_sys_id=row.sys_id,
                task="problem_nature",
                label="infrastructure",
                status="accepted",
                input_fingerprint="f" * 64,
                classifier_version="pn-1",
                source_updated_at=NEVER_AN_AXIS,
                classified_at=NEVER_AN_AXIS,
            )
        )
        db.flush()

        assert problems.nature(db, AUGUST, team=None)["classified_count"] == 0


class TestVocabularyIsClosedInTheDatabase:
    def test_a_label_outside_the_vocabulary_is_refused(self, db: Session) -> None:
        row = problem(db, "1" * 32)

        with pytest.raises(Exception, match="label_in_vocabulary"):
            nature_of(db, row, "something-the-model-invented")

    def test_a_label_is_stored_only_for_an_accepted_attempt(self, db: Session) -> None:
        row = problem(db, "1" * 32)

        with pytest.raises(Exception, match="label_iff_accepted"):
            nature_of(db, row, "infrastructure", status="low_confidence")


class TestTheEndpoints:
    @pytest.fixture
    def client(self, db: Session) -> Iterator[TestClient]:
        app = create_app()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as test_client:
            yield test_client
        app.dependency_overrides.clear()

    RANGE = {
        "from": "2026-08-01T00:00:00+03:00",
        "to": "2026-09-01T00:00:00+03:00",
        "timezone": TZ,
    }

    @pytest.mark.parametrize(
        "path",
        [
            "/api/analytics/incidents/board",
            "/api/analytics/incidents/first-response",
            "/api/analytics/incidents/handling-duration",
            "/api/analytics/incidents/false-urgent",
            "/api/analytics/incidents/false-urgent/records",
            "/api/analytics/requests/board",
            "/api/analytics/requests/resources/object_storage",
            "/api/analytics/requests/resources/block_storage",
            "/api/analytics/requests/resources/memory",
            "/api/analytics/requests/resources/cpu",
            "/api/analytics/problems/board",
            "/api/analytics/problems/resolution-duration",
            "/api/analytics/problems/investigation-duration",
            "/api/analytics/problems/nature",
        ],
    )
    def test_every_panel_answers_an_empty_database(self, client: TestClient, path: str) -> None:
        response = client.get(path, params=self.RANGE)

        assert response.status_code == 200, response.text
        assert response.json()["applied_range"]["timezone"] == TZ

    @pytest.mark.parametrize(
        ("path", "status"),
        [
            ("/api/analytics/incidents/status-records", "new"),
            ("/api/analytics/requests/status-records", "open"),
            ("/api/analytics/problems/status-records", "resolved"),
        ],
    )
    def test_the_records_behind_a_status_answer_an_empty_database(
        self, client: TestClient, path: str, status: str
    ) -> None:
        response = client.get(path, params={**self.RANGE, "status": status})

        assert response.status_code == 200, response.text
        assert response.json()["total"] == 0
        assert response.json()["records"] == []

    @pytest.mark.parametrize(
        "path",
        [
            "/api/analytics/incidents/status-records",
            "/api/analytics/requests/status-records",
            "/api/analytics/problems/status-records",
        ],
    )
    def test_a_status_the_page_does_not_draw_is_a_rejected_request(
        self, client: TestClient, path: str
    ) -> None:
        assert client.get(path, params={**self.RANGE, "status": "weird"}).status_code == 422

    def test_the_older_problem_records_route_still_answers(self, client: TestClient) -> None:
        """The redesign's own route must not shadow `/analytics/problems/records`."""
        response = client.get("/api/analytics/problems/records", params=self.RANGE)

        assert response.status_code == 200, response.text

    def test_a_problem_panel_is_not_answered_as_a_record_id(self, client: TestClient) -> None:
        """The older problem routes end in `/{sys_id}`; the new paths must win over it."""
        response = client.get("/api/analytics/problems/board", params=self.RANGE)

        assert response.status_code == 200
        assert "stages" in response.json()

    def test_the_impact_selection_is_echoed_and_filters(
        self, client: TestClient, db: Session
    ) -> None:
        ticket(db, "1" * 32, impact=1)
        ticket(db, "2" * 32, impact=3)

        response = client.get(
            "/api/analytics/incidents/board", params={**self.RANGE, "impact": ["High", "normal"]}
        )

        body = response.json()
        assert body["impacts"] == ["high", "normal"]
        assert body["total"] == 1

    def test_tickets_offer_four_levels_and_nothing_else(self, client: TestClient) -> None:
        path = "/api/analytics/incidents/board"

        for level in ("low", "normal", "high", "urgent"):
            assert client.get(path, params={**self.RANGE, "impact": level}).status_code == 200
        assert client.get(path, params={**self.RANGE, "impact": "critical"}).status_code == 422

    def test_requests_offer_normal_and_urgent_only(self, client: TestClient) -> None:
        path = "/api/analytics/requests/board"

        assert client.get(path, params={**self.RANGE, "impact": "high"}).status_code == 422
        assert client.get(path, params={**self.RANGE, "impact": "low"}).status_code == 422
        assert client.get(path, params={**self.RANGE, "impact": "urgent"}).status_code == 200
        assert client.get(path, params={**self.RANGE, "impact": "normal"}).status_code == 200

    def test_an_unknown_resource_is_rejected(self, client: TestClient) -> None:
        response = client.get("/api/analytics/requests/resources/gpu", params=self.RANGE)

        assert response.status_code == 422

    def test_the_team_is_named_from_the_group_mirror(self, client: TestClient, db: Session) -> None:
        db.add(SysUserGroup(sys_id=TEAM_A, sys_updated_on=NEVER_AN_AXIS, name="Network"))
        ticket(db, "1" * 32, team=TEAM_A, status="closed", closed_at=IN_AUGUST + timedelta(hours=2))
        db.flush()

        response = client.get("/api/analytics/incidents/handling-duration", params=self.RANGE)

        assert response.json()["teams"][0]["team_name"] == "Network"
        assert response.json()["teams"][0]["mapping_status"] == "mapped"

    def test_two_unresolved_groups_stay_two_teams(self, client: TestClient, db: Session) -> None:
        ticket(db, "1" * 32, team=TEAM_A, status="closed", closed_at=IN_AUGUST + timedelta(hours=1))
        ticket(db, "2" * 32, team=TEAM_B, status="closed", closed_at=IN_AUGUST + timedelta(hours=2))

        body = client.get("/api/analytics/incidents/handling-duration", params=self.RANGE).json()

        assert sorted(keys(body["teams"], "team_id")) == [TEAM_A, TEAM_B]
        assert {team["mapping_status"] for team in body["teams"]} == {"unmapped"}


# ---------------------------------------------------------------------------------------------
# The records behind a status, the requester kinds, and the False Urgent card
# ---------------------------------------------------------------------------------------------

SUPPORT = "c" * 32
OTHER_PARENT = "d" * 32
TEAM_SUPPORT_CHILD = "e" * 32
TEAM_CUSTOMER_CHILD = "f" * 32
TEAM_TOP_LEVEL = "9" * 32


def groups(db: Session) -> None:
    """The support group and one team under it; another group and one team under it; and a
    top-level team under nothing."""
    for sys_id, name, parent in (
        (SUPPORT, "Compute-Switch-CTS", None),
        (OTHER_PARENT, "Database", None),
        (TEAM_SUPPORT_CHILD, "Storage", SUPPORT),
        (TEAM_CUSTOMER_CHILD, "NY DB", OTHER_PARENT),
        (TEAM_TOP_LEVEL, "Network", None),
    ):
        db.add(SysUserGroup(sys_id=sys_id, sys_updated_on=NEVER_AN_AXIS, name=name, parent=parent))
    db.flush()


class TestRecordsBehindAStatus:
    """A page of the rows behind a number on the rail: the same population, the same total."""

    def test_the_total_is_the_number_on_the_shape_that_was_clicked(self, db: Session) -> None:
        for index in range(12):
            ticket(db, f"{index:032d}", status="in_progress")
        ticket(db, "a" * 32, status="new")
        ticket(db, "b" * 32, status="in_progress", opened_at=BEFORE)

        board = tickets.board(db, AUGUST, team=None, impacts=())
        counted = {stage["key"]: stage["count"] for stage in board["stages"]}
        page = tickets.records(db, AUGUST, status="in_progress", team=None, impacts=())

        assert page["total"] == counted["in_progress"] == 12
        assert len(page["records"]) == 10
        assert page["status_label"] == "בטיפול"

    def test_pages_do_not_overlap_and_the_last_one_is_short(self, db: Session) -> None:
        for index in range(12):
            ticket(db, f"{index:032d}", status="in_progress")

        first = tickets.records(db, AUGUST, status="in_progress", team=None, impacts=())
        second = tickets.records(
            db, AUGUST, status="in_progress", team=None, impacts=(), offset=10, limit=10
        )

        assert len(second["records"]) == 2
        assert not set(keys(first["records"], "sys_id")) & set(keys(second["records"], "sys_id"))

    def test_it_follows_the_team_and_the_impact_the_rail_follows(self, db: Session) -> None:
        ticket(db, "1" * 32, status="new", impact=1, team=TEAM_A)
        ticket(db, "2" * 32, status="new", impact=3, team=TEAM_A)
        ticket(db, "3" * 32, status="new", impact=1, team=TEAM_B)

        page = tickets.records(db, AUGUST, status="new", team=TEAM_A, impacts=("high",))

        assert keys(page["records"], "sys_id") == ["1" * 32]
        assert (
            page["total"]
            == tickets.board(db, AUGUST, team=TEAM_A, impacts=("high",))["stages"][0]["count"]
        )

    def test_a_record_carries_what_the_dialog_shows(self, db: Session) -> None:
        db.add(SysUserGroup(sys_id=TEAM_A, sys_updated_on=NEVER_AN_AXIS, name="Network"))
        ticket(db, "1" * 32, status="new", impact=1)

        record = tickets.records(db, AUGUST, status="new", team=None, impacts=())["records"][0]

        assert record["number"] == "INC" + "1" * 7
        assert record["team_name"] == "Network"
        assert record["impact_label"] == "High"
        assert record["date"] is not None

    def test_a_status_the_page_does_not_draw_is_refused_not_empty(self, db: Session) -> None:
        with pytest.raises(ValueError):
            tickets.records(db, AUGUST, status="resolved", team=None, impacts=())
        with pytest.raises(ValueError):
            problems.records(db, AUGUST, status="new", team=None)

    def test_requests_and_problems_have_theirs(self, db: Session) -> None:
        row = request_item(db, "1" * 32, status="open")
        variables(db, row, urgent_production_issue=True)
        problem(db, "2" * 32, status="resolved")

        requests = request_items.records(db, AUGUST, status="open", team=None, impacts=("urgent",))
        found = problems.records(db, AUGUST, status="resolved", team=None)

        assert requests["total"] == 1
        assert requests["records"][0]["impact_label"] == "Urgent"
        assert found["total"] == 1
        assert found["records"][0]["impact_label"] is None

    def test_the_activities_strip_has_a_page_per_status(self, db: Session) -> None:
        from app.models.servicenow import ChangeRequest
        from app.services.analytics import change_dashboard

        for index in range(11):
            db.add(
                ChangeRequest(
                    sys_id=f"{index:032d}",
                    number=f"CHG{index:07d}",
                    short_description=f"change {index}",
                    sys_updated_on=NEVER_AN_AXIS,
                    u_state=-1,
                    start_date=IN_AUGUST,
                    assignment_group="Network",
                )
            )
        db.add(
            ChangeRequest(
                sys_id="f" * 32,
                number="CHG9999999",
                short_description="elsewhere",
                sys_updated_on=NEVER_AN_AXIS,
                u_state=-2,
                start_date=IN_AUGUST,
                assignment_group="Network",
            )
        )
        db.flush()

        counts = {
            item.u_state: item.count for item in change_dashboard.lifecycle_counts(db, AUGUST)
        }
        page = change_dashboard.lifecycle_records(db, AUGUST, None, u_state=-1)
        second = change_dashboard.lifecycle_records(db, AUGUST, None, u_state=-1, offset=10)

        assert page["total"] == counts[-1] == 11
        assert len(page["records"]) == 10 and len(second["records"]) == 1
        assert page["records"][0]["team_name"] == "Network"
        with pytest.raises(ValueError):
            change_dashboard.lifecycle_records(db, AUGUST, None, u_state=4)


class TestRequesterKind:
    """Supporters are the teams under the support group; customers are every other team."""

    def populate(self, db: Session, status: str = "open") -> None:
        """Five requests; each carries the parent of its group as its own read returned it
        (``assignment_group.parent``) - no group table is consulted."""
        for sys_id, team, parent in (
            ("1" * 32, TEAM_SUPPORT_CHILD, "Compute-Switch-CTS"),  # under the support group
            ("2" * 32, TEAM_CUSTOMER_CHILD, "Database"),  # under another group
            ("3" * 32, TEAM_TOP_LEVEL, None),  # a group with no parent
            ("4" * 32, None, None),  # no group at all
            ("5" * 32, "7" * 32, _UNSET),  # a group whose parent the read did not carry yet
        ):
            row = request_item(db, sys_id, team=team, status=status, parent=parent)
            variables(db, row, memory_gb=Decimal("8"), project="P")

    def total(self, db: Session, kind: str) -> int:
        return request_items.board(db, AUGUST, team=None, impacts=(), requester=kind)["total"]

    def test_supporters_are_the_teams_directly_under_the_support_group(self, db: Session) -> None:
        self.populate(db)

        page = request_items.records(
            db, AUGUST, status="open", team=None, impacts=(), requester="supporters"
        )

        assert keys(page["records"], "sys_id") == ["1" * 32]

    def test_customers_are_every_other_team_including_a_top_level_one(self, db: Session) -> None:
        self.populate(db)

        page = request_items.records(
            db, AUGUST, status="open", team=None, impacts=(), requester="customers"
        )

        assert sorted(keys(page["records"], "sys_id")) == ["2" * 32, "3" * 32]

    def test_no_team_or_a_parent_not_read_yet_is_in_all_and_in_neither_kind(
        self, db: Session
    ) -> None:
        self.populate(db)

        assert self.total(db, "all") == 5
        assert self.total(db, "supporters") == 1
        assert self.total(db, "customers") == 2

    def test_the_group_table_is_not_asked(self, db: Session) -> None:
        """The kinds come from the requests alone (2026-11-07): groups whose rows say otherwise,
        or no group rows at all, change nothing."""
        self.populate(db)
        groups(db)
        db.query(SysUserGroup).update({SysUserGroup.parent: None})
        db.flush()

        assert self.total(db, "supporters") == 1
        assert self.total(db, "customers") == 2

    def test_the_two_kinds_never_overlap(self, db: Session) -> None:
        self.populate(db)

        supporters = request_items.records(
            db, AUGUST, status="open", team=None, impacts=(), requester="supporters"
        )
        customers = request_items.records(
            db, AUGUST, status="open", team=None, impacts=(), requester="customers"
        )

        assert not set(keys(supporters["records"], "sys_id")) & set(
            keys(customers["records"], "sys_id")
        )

    def test_it_narrows_the_resource_panels_like_the_rail(self, db: Session) -> None:
        self.populate(db, status="closed")

        panel = request_items.resource(
            db, AUGUST, kind="memory", team=None, impacts=(), requester="supporters"
        )

        assert panel["population_count"] == 1
        assert [(p["project"], p["total"], p["request_count"]) for p in panel["projects"]] == [
            ("P", 8.0, 1)
        ]

    def test_the_support_group_is_the_configured_name(self, db: Session, configure: object) -> None:
        self.populate(db)
        configure(SUPPORT_PARENT_GROUP_NAME="Database")  # type: ignore[operator]

        assert self.total(db, "supporters") == 1  # the team under "Database"
        assert self.total(db, "customers") == 2  # the support child and the top-level one

    def test_an_unknown_kind_is_a_rejected_request(self, db: Session) -> None:
        app = create_app()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as client:
            response = client.get(
                "/api/analytics/requests/board",
                params={**TestTheEndpoints.RANGE, "requester": "partners"},
            )
        app.dependency_overrides.clear()

        assert response.status_code == 422

    def test_cpu_is_in_gb(self, db: Session) -> None:
        row = closed_request(db, "1" * 32)
        variables(db, row, cpu_gb=Decimal("64"), project="P")

        panel = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert panel["unit"] == "GB"
        assert panel["projects"][0]["total"] == 64.0


SLA_X = "5" * 32
SLA_OTHER = "6" * 32


def sla_world(db: Session) -> None:
    db.add(
        SlaDefinition(
            sys_id=SLA_X, name="Priority Critical - Iron Swords", checked_at=NEVER_AN_AXIS
        )
    )
    db.add(SlaDefinition(sys_id=SLA_OTHER, name="Priority 1 response", checked_at=NEVER_AN_AXIS))
    db.flush()


def carries(db: Session, sys_id: str, *slas: str, read: bool = True) -> None:
    for index, sla in enumerate(slas):
        db.add(
            IncidentSla(
                task_sla_sys_id=f"t{sys_id[-19:]}{index:012d}",
                incident_sys_id=sys_id,
                sla_sys_id=sla,
                checked_at=NEVER_AN_AXIS,
            )
        )
    if read:
        db.add(
            IncidentSlaCheck(
                incident_sys_id=sys_id, source_updated_at=NEVER_AN_AXIS, checked_at=NEVER_AN_AXIS
            )
        )
    db.flush()


class TestFalseUrgent:
    @pytest.fixture(autouse=True)
    def configured(self, configure: object, sla_sources_on: None) -> None:
        configure(  # type: ignore[operator]
            FALSE_URGENT_SLA_NAME="Priority Critical - Iron Swords",
            INCIDENT_IMPACT_URGENT_VALUE="4",
        )

    def summary(self, db: Session, **kw: object) -> dict:
        return false_urgent.summary(db, AUGUST, team=kw.pop("team", None), impacts=())  # type: ignore[arg-type]

    def test_a_ticket_with_the_sla_and_a_non_urgent_impact_is_counted(self, db: Session) -> None:
        sla_world(db)
        ticket(db, "1" * 32, impact=2)
        carries(db, "1" * 32, SLA_X)

        result = self.summary(db)

        assert result["status"] == "available"
        assert result["total"] == 1
        assert result["teams"][0]["count"] == 1

    def test_an_urgent_ticket_or_one_without_the_sla_is_not(self, db: Session) -> None:
        sla_world(db)
        ticket(db, "1" * 32, impact=4)
        carries(db, "1" * 32, SLA_X)
        ticket(db, "2" * 32, impact=2)
        carries(db, "2" * 32, SLA_OTHER)
        ticket(db, "3" * 32, impact=2)
        carries(db, "3" * 32)  # read, and carries none

        assert self.summary(db)["total"] == 0

    def test_a_ticket_with_no_impact_is_not_urgent_and_is_counted(self, db: Session) -> None:
        sla_world(db)
        ticket(db, "1" * 32, impact=None)
        carries(db, "1" * 32, SLA_X)

        assert self.summary(db)["total"] == 1

    def test_the_only_time_bound_is_the_range_start_included_end_excluded(
        self, db: Session
    ) -> None:
        sla_world(db)
        ticket(db, "1" * 32, created_on=AUGUST.start - timedelta(seconds=1))
        ticket(db, "2" * 32, created_on=AUGUST.start)
        ticket(db, "3" * 32, created_on=AUGUST.end - timedelta(seconds=1))
        ticket(db, "4" * 32, created_on=AUGUST.end)
        for sys_id in ("1" * 32, "2" * 32, "3" * 32, "4" * 32):
            carries(db, sys_id, SLA_X)

        assert self.summary(db)["total"] == 2

    def test_several_matching_slas_count_the_ticket_once(self, db: Session) -> None:
        sla_world(db)
        ticket(db, "1" * 32)
        carries(db, "1" * 32, SLA_X, SLA_X, SLA_X)

        result = self.summary(db)

        assert result["total"] == 1
        assert result["teams"][0]["count"] == 1

    def test_the_state_of_the_ticket_does_not_narrow_it(self, db: Session) -> None:
        sla_world(db)
        for sys_id, status in (("1" * 32, "new"), ("2" * 32, "closed"), ("3" * 32, None)):
            ticket(db, sys_id, status=status)
            carries(db, sys_id, SLA_X)

        assert self.summary(db)["total"] == 3

    def test_teams_with_one_name_stay_apart_and_no_team_is_its_own_bar(self, db: Session) -> None:
        sla_world(db)
        db.add(SysUserGroup(sys_id=TEAM_A, sys_updated_on=NEVER_AN_AXIS, name="Network"))
        db.add(SysUserGroup(sys_id=TEAM_B, sys_updated_on=NEVER_AN_AXIS, name="Network"))
        for sys_id, team in (("1" * 32, TEAM_A), ("2" * 32, TEAM_B), ("3" * 32, None)):
            ticket(db, sys_id, team=team)
            carries(db, sys_id, SLA_X)

        teams = self.summary(db)["teams"]

        assert sorted(keys(teams, "team_id"), key=str) == sorted([TEAM_A, TEAM_B, None], key=str)
        assert {team["count"] for team in teams} == {1}

    def test_the_list_behind_the_chart_is_the_same_set(self, db: Session) -> None:
        sla_world(db)
        for index in range(13):
            ticket(db, f"{index:032d}", team=TEAM_A)
            carries(db, f"{index:032d}", SLA_X)
        ticket(db, "e" * 32, team=TEAM_B)
        carries(db, "e" * 32, SLA_X)

        result = self.summary(db)
        everything = false_urgent.records(db, AUGUST, team=None, impacts=(), group=None)
        one_bar = false_urgent.records(db, AUGUST, team=None, impacts=(), group=TEAM_A)

        assert result["total"] == everything["total"] == 14
        assert (
            one_bar["total"] == [t for t in result["teams"] if t["team_id"] == TEAM_A][0]["count"]
        )
        assert len(one_bar["records"]) == 10

    def test_the_no_team_bar_has_a_list_too(self, db: Session) -> None:
        sla_world(db)
        ticket(db, "1" * 32, team=None)
        carries(db, "1" * 32, SLA_X)

        page = false_urgent.records(db, AUGUST, team=None, impacts=(), group=false_urgent.NO_GROUP)

        assert page["total"] == 1

    def test_the_range_applies_to_the_creation_time(self, db: Session) -> None:
        sla_world(db)
        ticket(db, "1" * 32, opened_at=IN_AUGUST, created_on=BEFORE + timedelta(days=60))
        carries(db, "1" * 32, SLA_X)

        # Opened in August but created in September (outside the range): not in it.
        assert self.summary(db)["total"] == 0

    def test_some_tickets_not_yet_read_makes_the_figure_partial_and_says_how_many(
        self, db: Session
    ) -> None:
        sla_world(db)
        ticket(db, "1" * 32)
        carries(db, "1" * 32, SLA_X)
        ticket(db, "2" * 32)  # never looked at

        result = self.summary(db)

        assert result["status"] == "partial"
        assert (result["checked_count"], result["population_count"]) == (1, 2)
        assert result["total"] == 1

    def test_zero_is_shown_only_when_every_ticket_was_read(self, db: Session) -> None:
        sla_world(db)
        ticket(db, "1" * 32)
        carries(db, "1" * 32)

        result = self.summary(db)

        assert result["status"] == "available"
        assert result["total"] == 0

    @pytest.mark.parametrize(
        ("setup", "reason"),
        [
            ("no_definitions", "sla_data_not_read"),
            ("wrong_name", "sla_definition_not_found"),
            ("two_with_the_name", "sla_definition_ambiguous"),
        ],
    )
    def test_it_says_why_it_cannot_be_computed(self, db: Session, setup: str, reason: str) -> None:
        if setup == "wrong_name":
            db.add(SlaDefinition(sys_id=SLA_OTHER, name="Priority 2", checked_at=NEVER_AN_AXIS))
        if setup == "two_with_the_name":
            for sys_id in (SLA_X, SLA_OTHER):
                db.add(
                    SlaDefinition(
                        sys_id=sys_id,
                        name="Priority Critical - Iron Swords",
                        checked_at=NEVER_AN_AXIS,
                    )
                )
        db.flush()
        ticket(db, "1" * 32)

        result = self.summary(db)

        assert result["status"] == "unavailable"
        assert result["reason"] == reason
        assert result["total"] == 0

    def test_it_needs_no_date_configured_and_counts_from_the_start_of_time(
        self, db: Session
    ) -> None:
        """The definition has no date condition: a ticket as old as the range allows is counted."""
        sla_world(db)
        ticket(db, "1" * 32, created_on=AUGUST.start)
        carries(db, "1" * 32, SLA_X)

        result = self.summary(db)

        assert result["status"] == "available"
        assert result["total"] == 1
        assert "created_after" not in result

    def test_the_pages_impact_selection_narrows_it_like_every_other_card(self, db: Session) -> None:
        sla_world(db)
        ticket(db, "1" * 32, impact=1)
        ticket(db, "2" * 32, impact=3)
        for sys_id in ("1" * 32, "2" * 32):
            carries(db, sys_id, SLA_X)

        result = false_urgent.summary(db, AUGUST, team=None, impacts=("high",))

        assert result["total"] == 1


class TestFalseUrgentDiagnosis:
    """Why the card has no figure: each cause is its own, and none is guessed."""

    @pytest.fixture(autouse=True)
    def configured(self, configure: object, sla_sources_on: None) -> None:
        configure(FALSE_URGENT_SLA_NAME="Priority Critical - Iron Swords")  # type: ignore[operator]

    def summary(self, db: Session) -> dict:
        return false_urgent.summary(db, AUGUST, team=None, impacts=())

    def definitions(self, db: Session, *names: str) -> None:
        for index, name in enumerate(names):
            db.add(SlaDefinition(sys_id=f"{index + 1:032d}", name=name, checked_at=NEVER_AN_AXIS))
        db.flush()

    def step(
        self, db: Session, status: str, reason: str | None, *, name: str = "sla_matches"
    ) -> None:
        db.add(RecordFactStep(step=name, status=status, reason=reason, finished_at=NEVER_AN_AXIS))
        db.flush()

    def test_a_definition_that_is_there_is_found_by_its_exact_name(self, db: Session) -> None:
        self.definitions(db, "Priority 1 response", "Priority Critical - Iron Swords")

        result = self.summary(db)

        assert result["status"] == "available"
        assert result["definition_count"] == 1

    def test_an_empty_search_is_not_found_and_lists_what_resembles_it_without_choosing(
        self, db: Session
    ) -> None:
        self.definitions(
            db,
            "Priority 1 response",
            "Priority Critical - Iron Swords (old)",
            "priority critical - iron swords",
        )

        result = self.summary(db)

        assert result["status"] == "unavailable"
        assert result["reason"] == "sla_definition_not_found"
        names = {item["name"] for item in result["similar_definitions"]}
        # Case and a suffix make a different name; both are *shown*, neither is taken.
        assert {"Priority Critical - Iron Swords (old)", "priority critical - iron swords"} <= names
        assert result["total"] == 0

    def test_nothing_resembling_it_lists_nothing(self, db: Session) -> None:
        self.definitions(db, "Network group resolution")

        result = self.summary(db)

        assert result["reason"] == "sla_definition_not_found"
        assert result["similar_definitions"] == []

    def test_two_with_the_name_are_ambiguous_and_say_so(self, db: Session) -> None:
        self.definitions(db, "Priority Critical - Iron Swords", "Priority Critical - Iron Swords")

        result = self.summary(db)

        assert result["reason"] == "sla_definition_ambiguous"
        assert result["definition_count"] == 2

    def test_the_exact_id_settles_what_a_name_cannot(self, db: Session, configure: object) -> None:
        self.definitions(db, "Priority Critical - Iron Swords", "Priority Critical - Iron Swords")
        configure(FALSE_URGENT_SLA_SYS_ID=f"{2:032d}")  # type: ignore[operator]

        result = self.summary(db)

        assert result["status"] == "available"
        assert result["definition_count"] == 1
        assert result["sla_sys_id"] == f"{2:032d}"

    def test_the_count_follows_the_id_and_not_the_other_definition_of_the_name(
        self, db: Session, configure: object
    ) -> None:
        self.definitions(db, "Priority Critical - Iron Swords", "Priority Critical - Iron Swords")
        configure(FALSE_URGENT_SLA_SYS_ID=f"{2:032d}")  # type: ignore[operator]
        for sys_id, sla in (("a" * 32, f"{1:032d}"), ("b" * 32, f"{2:032d}")):
            ticket(db, sys_id)
            carries(db, sys_id, sla)

        result = self.summary(db)

        assert result["total"] == 1

    def test_an_id_that_is_not_in_the_instance_is_not_found_not_replaced_by_the_name(
        self, db: Session, configure: object
    ) -> None:
        self.definitions(db, "Priority Critical - Iron Swords")
        configure(FALSE_URGENT_SLA_SYS_ID="f" * 32)  # type: ignore[operator]

        result = self.summary(db)

        assert result["status"] == "unavailable"
        assert result["reason"] == "sla_definition_not_found"

    def test_nothing_read_yet_is_said_as_that(self, db: Session) -> None:
        result = self.summary(db)

        assert result["reason"] == "sla_data_not_read"

    @pytest.mark.parametrize(
        ("failure", "reason"),
        [
            ("servicenow_unavailable", "sla_read_failed"),
            ("servicenow_forbidden", "sla_read_forbidden"),
        ],
    )
    def test_a_read_that_failed_is_said_as_a_failure_not_as_not_found(
        self, db: Session, failure: str, reason: str
    ) -> None:
        self.definitions(db, "Priority 1 response")
        self.step(db, "failed", failure)

        result = self.summary(db)

        assert result["status"] == "unavailable"
        assert result["reason"] == reason

    @pytest.mark.parametrize(
        ("failure", "reason"),
        [
            ("servicenow_unavailable", "sla_read_failed"),
            ("servicenow_forbidden", "sla_read_forbidden"),
            ("feed_blocked_capacity", "sla_read_failed"),
            ("feed_failed", "sla_read_failed"),
        ],
    )
    def test_the_hourly_feed_that_reads_the_tables_explains_an_unread_card(
        self, db: Session, failure: str, reason: str
    ) -> None:
        """The SLA step reads nothing now; the feeds step is what fails to read the tables."""
        self.definitions(db, "Priority 1 response")
        self.step(db, "failed", failure, name="feeds")
        self.step(db, "ok", None)

        assert self.summary(db)["reason"] == reason

    def test_a_failure_before_anything_was_read_is_still_a_failure(self, db: Session) -> None:
        self.step(db, "failed", "servicenow_forbidden")

        assert self.summary(db)["reason"] == "sla_read_forbidden"

    def test_a_clean_last_read_does_not_hide_a_genuine_not_found(self, db: Session) -> None:
        self.definitions(db, "Priority 1 response")
        self.step(db, "ok", None)

        assert self.summary(db)["reason"] == "sla_definition_not_found"

    def test_a_failed_read_does_not_stop_a_figure_from_a_definition_already_held(
        self, db: Session
    ) -> None:
        self.definitions(db, "Priority Critical - Iron Swords")
        self.step(db, "failed", "servicenow_unavailable")
        ticket(db, "1" * 32)
        carries(db, "1" * 32, f"{1:032d}")

        result = self.summary(db)

        assert result["status"] == "available"
        assert result["total"] == 1


def session_service(db: Session, sys_id: str, name: str) -> None:
    from app.models.servicenow import CmdbCiService

    db.add(CmdbCiService(sys_id=sys_id, name=name, sys_updated_on=NEVER_AN_AXIS))
    db.flush()


class TestTheTicketsFirstResponseIsTheInstanceOwnTime:
    """``u_first_response_at - opened_at``, valid and non-negative pairs only."""

    def test_twenty_minutes_is_twenty_minutes(self, db: Session) -> None:
        row = ticket(db, "1" * 32)
        row.u_first_response_at = IN_AUGUST + timedelta(minutes=20)
        db.flush()

        result = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert result["teams"][0]["average_seconds"] == pytest.approx(20 * 60)

    def test_a_response_at_the_very_second_of_opening_is_a_zero_that_counts(
        self, db: Session
    ) -> None:
        zero = ticket(db, "1" * 32)
        slow = ticket(db, "2" * 32)
        zero.u_first_response_at = IN_AUGUST
        slow.u_first_response_at = IN_AUGUST + timedelta(minutes=40)
        db.flush()

        result = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert result["teams"][0]["count"] == 2
        assert result["teams"][0]["average_seconds"] == pytest.approx(20 * 60)

    def test_missing_and_negative_are_excluded_and_never_zero(self, db: Session) -> None:
        ticket(db, "1" * 32)  # no response time
        early = ticket(db, "2" * 32)
        early.u_first_response_at = IN_AUGUST - timedelta(minutes=1)
        db.flush()

        result = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert result["teams"] == []
        assert result["measured_count"] == 0
        assert result["population_count"] == 2

    def test_the_average_is_per_assignment_group_identity(self, db: Session) -> None:
        for sys_id, team, minutes in (
            ("1" * 32, TEAM_A, 10),
            ("2" * 32, TEAM_A, 30),
            ("3" * 32, TEAM_B, 60),
        ):
            row = ticket(db, sys_id, team=team)
            row.u_first_response_at = IN_AUGUST + timedelta(minutes=minutes)
        db.flush()

        result = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert {(t["team_id"], round(t["average_seconds"])) for t in result["teams"]} == {
            (TEAM_A, 20 * 60),
            (TEAM_B, 60 * 60),
        }


class TestTheTicketsCarryTheirServiceAndProject:
    def test_status_records_name_the_service_and_the_project(self, db: Session) -> None:
        row = ticket(db, "1" * 32, status="new")
        row.business_service = "s" * 32
        row.u_project = "p" * 32
        row.u_project_name = "Atlas"
        session_service(db, "s" * 32, "PostgreSQL")

        page = tickets.records(db, AUGUST, status="new", team=None, impacts=())

        record = page["records"][0]
        assert (record["service"], record["project"], record["project_id"]) == (
            "PostgreSQL",
            "Atlas",
            "p" * 32,
        )

    def test_a_service_the_mirror_does_not_hold_has_no_name_and_is_not_invented(
        self, db: Session
    ) -> None:
        row = ticket(db, "1" * 32, status="new")
        row.business_service = "z" * 32
        db.flush()

        record = tickets.records(db, AUGUST, status="new", team=None, impacts=())["records"][0]

        assert record["service"] is None


class TestTheRecordsBehindABar:
    """A bar and the list behind it are one predicate: the totals are equal."""

    def test_a_tickets_first_response_bar_opens_exactly_its_own_tickets(self, db: Session) -> None:
        for sys_id, team, minutes in (
            ("1" * 32, TEAM_A, 10),
            ("2" * 32, TEAM_A, 30),
            ("3" * 32, TEAM_B, 60),
        ):
            row = ticket(db, sys_id, team=team)
            row.u_first_response_at = IN_AUGUST + timedelta(minutes=minutes)
        ticket(db, "4" * 32, team=TEAM_A)  # unanswered: in no bar
        db.flush()

        bars = tickets.first_response(db, AUGUST, team=None, impacts=())["teams"]
        for bar in bars:
            page = tickets.bar_records(
                db,
                AUGUST,
                panel="first_response",
                group=bar["team_id"],
                team=None,
                impacts=(),
            )
            assert page["total"] == bar["count"]
            assert {r["team_id"] for r in page["records"]} == {bar["team_id"]}
        a_page = tickets.bar_records(
            db, AUGUST, panel="first_response", group=TEAM_A, team=None, impacts=()
        )
        assert keys(a_page["records"], "sys_id") == ["2" * 32, "1" * 32]  # longest first
        assert a_page["records"][0]["duration_seconds"] == pytest.approx(30 * 60)

    def test_a_handling_bar_opens_closed_tickets_only(self, db: Session) -> None:
        ticket(db, "1" * 32, status="closed", closed_at=IN_AUGUST + timedelta(hours=2))
        ticket(db, "2" * 32, status="in_progress")

        page = tickets.bar_records(
            db, AUGUST, panel="handling", group=TEAM_A, team=None, impacts=()
        )

        assert keys(page["records"], "sys_id") == ["1" * 32]

    def test_a_bar_follows_the_pages_impact_filter(self, db: Session) -> None:
        ticket(db, "1" * 32, impact=3, status="closed", closed_at=IN_AUGUST)
        ticket(db, "2" * 32, impact=1, status="closed", closed_at=IN_AUGUST)

        page = tickets.bar_records(
            db, AUGUST, panel="handling", group=None, team=None, impacts=("high",)
        )

        assert keys(page["records"], "sys_id") == ["2" * 32]

    def test_an_unknown_panel_is_rejected(self, db: Session) -> None:
        with pytest.raises(ValueError):
            tickets.bar_records(db, AUGUST, panel="mystery", group=None, team=None, impacts=())

    def test_a_projects_bar_opens_the_requests_that_asked_for_the_resource(
        self, db: Session
    ) -> None:
        for sys_id, project, cpu in (
            ("1" * 32, "Atlas", "8"),
            ("2" * 32, "Atlas", "16"),
            ("3" * 32, "Nova", "4"),
        ):
            row = closed_request(db, sys_id)
            row.u_project = f"proj-{project}"
            row.u_project_name = project
            row.u_cpu = Decimal(cpu)
        closed_request(db, "4" * 32)  # asked for no CPU: in no bar
        db.flush()

        bars = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())["projects"]
        for bar in bars:
            page = request_items.bar_records(
                db,
                AUGUST,
                kind="cpu",
                project=bar["project_id"],
                team=None,
                impacts=(),
            )
            assert page["total"] == bar["request_count"]
        atlas = request_items.bar_records(
            db, AUGUST, kind="cpu", project="proj-Atlas", team=None, impacts=()
        )
        assert [r["quantity"] for r in atlas["records"]] == [16.0, 8.0]
        assert atlas["records"][0]["unit"] == "GB"

    def test_the_requests_with_no_project_are_the_none_bar(self, db: Session) -> None:
        row = closed_request(db, "1" * 32)
        row.u_block = Decimal("5")
        db.flush()

        page = request_items.bar_records(
            db, AUGUST, kind="block_storage", project="none", team=None, impacts=()
        )

        assert page["total"] == 1

    def test_a_problems_nature_segment_opens_that_nature_for_that_team(self, db: Session) -> None:
        for sys_id, team, label in (
            ("1" * 32, TEAM_A, "infrastructure"),
            ("2" * 32, TEAM_A, "infrastructure"),
            ("3" * 32, TEAM_A, "resources"),
            ("4" * 32, TEAM_B, "infrastructure"),
        ):
            nature_of(db, problem(db, sys_id, team=team), label)
        problem(db, "5" * 32, team=TEAM_A)  # unclassified: in no segment

        page = problems.bar_records(
            db,
            AUGUST,
            panel="nature",
            group=TEAM_A,
            nature_key="infrastructure",
            team=None,
        )

        assert page["total"] == 2
        assert {r["team_id"] for r in page["records"]} == {TEAM_A}
        whole = problems.bar_records(
            db, AUGUST, panel="nature", group=TEAM_A, nature_key=None, team=None
        )
        assert whole["total"] == 3

    def test_a_problems_resolution_bar_matches_its_count(self, db: Session) -> None:
        problem(
            db,
            "1" * 32,
            status="resolved",
            resolved_at=IN_AUGUST + timedelta(hours=3),
        )
        problem(db, "2" * 32, status="resolved")  # resolved with no time: no duration

        bar = problems.resolution_duration(db, AUGUST, team=None)["teams"][0]
        page = problems.bar_records(
            db, AUGUST, panel="resolution", group=TEAM_A, nature_key=None, team=None
        )

        assert page["total"] == bar["count"] == 1

    def test_an_activities_bar_matches_its_contributing_count(self, db: Session) -> None:
        from app.models.servicenow import ChangeRequest
        from app.services.analytics import change_dashboard

        for index, delay in enumerate((timedelta(hours=1), timedelta(hours=3), None)):
            db.add(
                ChangeRequest(
                    sys_id=f"{index + 1:032d}",
                    number=f"CHG{index:07d}",
                    short_description=f"change {index}",
                    sys_updated_on=NEVER_AN_AXIS,
                    u_state=3,
                    db_actual_end_date=IN_AUGUST,
                    db_delay_duration=delay,
                    assignment_group="Network",
                )
            )
        db.flush()

        bar = change_dashboard.average_delay_by_team(db, AUGUST)[0]
        page = change_dashboard.bar_records(db, AUGUST, None, measure="delay", group="Network")

        assert page["total"] == bar.contributing == 2
        assert [r["quantity"] for r in page["records"]] == [3 * 3600.0, 3600.0]
        every = change_dashboard.bar_records(db, AUGUST, None, measure="nature", group="Network")
        assert every["total"] == 3


class TestOneRecordInFull:
    @pytest.fixture
    def client(self, db: Session) -> Iterator[TestClient]:
        app = create_app()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as test_client:
            yield test_client
        app.dependency_overrides.clear()

    def test_a_ticket_in_full(self, db: Session, client: TestClient) -> None:
        row = ticket(db, "1" * 32, status="in_progress", impact=1)
        row.description = "The full text"
        row.business_service = "s" * 32
        row.u_project = "p" * 32
        row.u_project_name = "Atlas"
        row.u_first_response_at = IN_AUGUST + timedelta(minutes=20)
        session_service(db, "s" * 32, "PostgreSQL")

        body = client.get("/api/analytics/incidents/record/" + "1" * 32).json()

        assert body["kind"] == "incident"
        assert body["description"] == "The full text"
        assert (body["service"], body["project"]) == ("PostgreSQL", "Atlas")
        assert body["first_response_minutes"] == pytest.approx(20)
        assert body["status_label"] == "בטיפול"

    def test_a_request_in_full_keeps_unknown_apart_from_false(
        self, db: Session, client: TestClient
    ) -> None:
        unknown = request_item(db, "1" * 32)
        no = request_item(db, "2" * 32)
        no.urgent_production_issue_raw = "false"
        unknown.u_cpu = Decimal("0")
        unknown.u_block = Decimal("150")
        db.flush()

        first = client.get("/api/analytics/requests/record/" + "1" * 32).json()
        second = client.get("/api/analytics/requests/record/" + "2" * 32).json()

        assert first["urgent"] is None
        assert second["urgent"] is False
        by_key = {r["key"]: r for r in first["resources"]}
        # Zero is zero, a resource nobody asked for is absent, and neither is the other.
        assert by_key["cpu"]["value"] == 0.0
        assert by_key["memory"]["value"] is None
        assert by_key["block_storage"]["value"] == 150.0

    def test_a_resolved_problem_without_a_closing_time_has_none_made_up(
        self, db: Session, client: TestClient
    ) -> None:
        problem(db, "1" * 32, status="resolved", resolved_at=IN_AUGUST + timedelta(hours=1))

        body = client.get("/api/analytics/problems/record/" + "1" * 32).json()

        assert body["resolved_at"] is not None
        assert body["closed_at"] is None

    @pytest.mark.parametrize("page", ["incidents", "requests", "problems"])
    def test_an_unknown_record_is_not_found(self, client: TestClient, page: str) -> None:
        assert client.get(f"/api/analytics/{page}/record/{'9' * 32}").status_code == 404


class TestTheTransitionFallback:
    """An old record's new column is NULL until the sync reads it: the card must not be empty.

    The journal's result stands in only when it can be counted - it carries the evidence it rests
    on, the rule it was made under and the coverage the read had. A stored result without them
    (written before they were kept) is a candidate, not a first answer, and is said to be one.
    """

    def legacy_response(
        self, db: Session, row: Incident, minutes: int, *, verified: bool = True
    ) -> None:
        db.add(
            IncidentFirstResponse(
                incident_sys_id=row.sys_id,
                first_response_at=IN_AUGUST + timedelta(minutes=minutes),
                checked_at=NEVER_AN_AXIS,
                **(first_response_evidence.verified_columns() if verified else {}),
            )
        )
        db.flush()

    def test_the_journal_time_stands_in_while_the_instances_own_is_null(self, db: Session) -> None:
        old = ticket(db, "1" * 32)
        self.legacy_response(db, old, 45)

        result = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert result["teams"][0]["average_seconds"] == pytest.approx(45 * 60)

    def test_a_stored_result_without_its_evidence_is_not_counted_and_is_said(
        self, db: Session
    ) -> None:
        old = ticket(db, "1" * 32)
        self.legacy_response(db, old, 45, verified=False)

        result = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert result["teams"] == [] and result["measured_count"] == 0
        assert result["basis"]["unverified_journal"] == 1
        assert result["basis"]["journal_urgent"] == 0 and result["basis"]["not_measured"] == 1

    def test_a_result_made_under_another_rule_is_not_counted_either(self, db: Session) -> None:
        old = ticket(db, "1" * 32)
        self.legacy_response(db, old, 45)
        db.execute(
            update(IncidentFirstResponse)
            .where(IncidentFirstResponse.incident_sys_id == old.sys_id)
            .values(rule_version="first-response-urgent-v0")
        )

        result = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert result["measured_count"] == 0
        assert result["basis"]["unverified_journal"] == 1

    def test_a_partly_covered_result_is_not_counted_either(self, db: Session) -> None:
        old = ticket(db, "1" * 32)
        self.legacy_response(db, old, 45)
        db.execute(update(IncidentFirstResponse).values(coverage="partial"))

        assert tickets.first_response(db, AUGUST, team=None, impacts=())["measured_count"] == 0

    def test_the_instances_own_time_always_wins(self, db: Session) -> None:
        row = ticket(db, "1" * 32)
        self.legacy_response(db, row, 45)
        row.u_first_response_at = IN_AUGUST + timedelta(minutes=20)
        db.flush()

        result = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert result["teams"][0]["average_seconds"] == pytest.approx(20 * 60)
        assert result["measured_count"] == 1

    def test_a_bar_and_its_list_agree_under_the_fallback(self, db: Session) -> None:
        self.legacy_response(db, ticket(db, "1" * 32), 10)
        own = ticket(db, "2" * 32)
        own.u_first_response_at = IN_AUGUST + timedelta(minutes=30)
        db.flush()

        bar = tickets.first_response(db, AUGUST, team=None, impacts=())["teams"][0]
        page = tickets.bar_records(
            db, AUGUST, panel="first_response", group=TEAM_A, team=None, impacts=()
        )

        assert page["total"] == bar["count"] == 2

    def test_the_form_quantity_stands_in_and_an_explicit_zero_wins(self, db: Session) -> None:
        old = closed_request(db, "1" * 32)
        zero = closed_request(db, "2" * 32)
        variables(db, old, cpu_gb=Decimal("16"))
        variables(db, zero, cpu_gb=Decimal("16"))
        zero.u_cpu = Decimal("0")
        db.flush()

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        # The old request shows its form's 16; the one the sync has read says zero: not asked for.
        assert [r["quantity"] for r in result["requests"]] == [16.0]

    def test_an_old_request_is_grouped_by_its_forms_project_until_its_own_identity_arrives(
        self, db: Session
    ) -> None:
        for sys_id in ("1" * 32, "2" * 32):
            row = closed_request(db, sys_id)
            db.add(
                RequestItemVariables(
                    request_item_sys_id=row.sys_id,
                    variables={},
                    project="Atlas",
                    cpu_gb=Decimal("4"),
                    source_updated_at=NEVER_AN_AXIS,
                    checked_at=NEVER_AN_AXIS,
                )
            )
        db.flush()

        bars = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())["projects"]
        page = request_items.bar_records(
            db, AUGUST, kind="cpu", project=bars[0]["project_id"], team=None, impacts=()
        )

        assert [(b["project"], b["total"]) for b in bars] == [("Atlas", 8.0)]
        # Marked, so a name can never be mistaken for a real project identity.
        assert bars[0]["project_id"] == "form:Atlas"
        assert page["total"] == 2


class TestARequestIsUrgentOrNormal:
    """Everything that is not Urgent is Normal - shown as such, not as having no impact."""

    def test_an_unanswered_request_is_normal_in_every_list(self, db: Session) -> None:
        # No form read, no variable: one open (the rail's list) and one closed (the panels).
        for row in (request_item(db, "1" * 32), closed_request(db, "2" * 32)):
            row.u_cpu = Decimal("4")
        db.flush()

        status = request_items.records(db, AUGUST, status="open", team=None, impacts=())
        bar = request_items.bar_records(db, AUGUST, kind="cpu", project=None, team=None, impacts=())
        panel = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert status["records"][0]["impact"] == "normal"
        assert status["records"][0]["impact_label"] == "Normal"
        assert bar["records"][0]["impact_label"] == "Normal"
        assert panel["requests"][0]["impact"] == "normal"

    def test_the_urgent_answer_is_still_urgent_and_unknown_is_still_unknown_in_the_dialog(
        self, db: Session
    ) -> None:
        urgent = request_item(db, "1" * 32)
        urgent.urgent_production_issue_raw = "true"
        unknown = request_item(db, "2" * 32)
        db.flush()

        from app.services.dashboards import details

        assert details.request_item(db, urgent.sys_id)["impact_label"] == "Urgent"
        record = details.request_item(db, unknown.sys_id)
        assert record["impact_label"] == "Normal"
        assert record["urgent"] is None

    def test_the_stage_names_are_plural(self, db: Session) -> None:
        request_item(db, "1" * 32, status="open")

        labels = keys(request_items.board(db, AUGUST, team=None, impacts=())["stages"], "label")

        assert labels[0] == "נפתחו" and labels[-1] == "נסגרו"


class TestTheFirstResponseTableColoursItsRows:
    def test_each_ticket_is_read_against_its_own_slas_time(self, db: Session) -> None:
        # Urgent: 15 min yellow, 30 min red. (Impact 1 is High on a standard instance.)
        quick = ticket(db, "1" * 32, impact=1)
        slow = ticket(db, "2" * 32, impact=1)
        quick.u_first_response_at = IN_AUGUST + timedelta(minutes=30)
        slow.u_first_response_at = IN_AUGUST + timedelta(hours=5)
        db.flush()

        records = tickets.first_response(db, AUGUST, team=None, impacts=())["records"]

        states = {record["sys_id"]: record["sla_state"] for record in records}
        # High: yellow after an hour, red after three.
        assert states == {quick.sys_id: "ok", slow.sys_id: "late"}

    def test_the_handling_table_is_not_coloured(self, db: Session) -> None:
        ticket(db, "1" * 32, status="closed", closed_at=IN_AUGUST + timedelta(hours=2))

        records = tickets.handling_duration(db, AUGUST, team=None, impacts=())["records"]

        assert records[0]["sla_state"] is None


class TestAProblemShowsItsNature:
    def test_the_dialog_carries_the_models_choice_and_nothing_before_it(self, db: Session) -> None:
        from app.services.dashboards import details

        classified = problem(db, "1" * 32)
        nature_of(db, classified, "infrastructure")
        unclassified = problem(db, "2" * 32)

        assert details.problem(db, classified.sys_id)["nature_label"] == "כשל תשתית"
        assert details.problem(db, unclassified.sys_id)["nature_label"] is None


class TestTheDialogNamesItsFields:
    def test_every_kind_says_the_servicenow_name_of_the_fields_it_draws(self, db: Session) -> None:
        from app.services.dashboards import details

        item = request_item(db, "1" * 32)
        prob = problem(db, "2" * 32)
        tick = ticket(db, "3" * 32)
        db.flush()

        request = details.request_item(db, item.sys_id)["names"]
        problem_names = details.problem(db, prob.sys_id)["names"]
        incident = details.incident(db, tick.sys_id)["names"]

        assert request["short_description"] == "cat_item.name"
        assert request["team"] == "assignment_group"
        assert request["status"] == "state"
        assert request["urgent"] == "variables.is_an_urgent_production_issue"
        assert request["impact"] == request["urgent"]
        assert request["cpu"].startswith("variables.")
        assert problem_names["resolved_at"] == "work_end"
        assert problem_names["opened_at"] == "work_start"
        assert incident["impact"] == "impact"

    def test_a_registry_field_carries_its_source_name(self, db: Session) -> None:
        from app.services.dashboards import details

        row = ticket(db, "1" * 32)
        db.flush()

        fields = details.incident(db, row.sys_id)["fields"]

        assert fields, "the ticket has registry fields with content"
        assert all("source" in item for item in fields)
        assert any(item["source"] for item in fields)


class TestARequestsServiceAndClosingTime:
    """Every Requests table has a service column, and a closed request has a closing time."""

    SERVICE = "6" * 32

    def named_service(self, db: Session) -> None:
        from app.models.servicenow import CmdbCiService

        db.add(
            CmdbCiService(
                sys_id=self.SERVICE,
                name="API Gateway",
                sys_updated_on=NEVER_AN_AXIS,
                sys_created_on=NEVER_AN_AXIS,
            )
        )

    def test_the_lists_the_resource_table_and_the_dialog_say_the_service(self, db: Session) -> None:
        from app.services.dashboards import details

        self.named_service(db)
        # One request still open (the rail's list) and one closed (the panels and the dialog).
        waiting = request_item(db, "2" * 32, status="open")
        waiting.business_service = self.SERVICE
        row = closed_request(db, "1" * 32)
        row.business_service = self.SERVICE
        row.closed_at = IN_AUGUST + timedelta(days=2)
        variables(db, row, cpu_gb=Decimal("8"))
        db.flush()

        stage = request_items.records(db, AUGUST, status="open", team=None, impacts=())
        bar = request_items.bar_records(db, AUGUST, kind="cpu", project=None, team=None, impacts=())
        table = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())
        dialog = details.request_item(db, row.sys_id)

        assert stage["records"][0]["service"] == "API Gateway"
        assert bar["records"][0]["service"] == "API Gateway"
        assert table["requests"][0]["service"] == "API Gateway"
        assert dialog["service"] == "API Gateway"
        assert dialog["closed_at"] == (IN_AUGUST + timedelta(days=2)).isoformat()
        assert dialog["names"]["service"] == "business_service"
        assert dialog["names"]["closed_at"] == "closed_at"

    def test_a_request_with_no_service_has_none_and_no_made_up_closing_time(
        self, db: Session
    ) -> None:
        from app.services.dashboards import details

        row = request_item(db, "1" * 32, status="open")

        stage = request_items.records(db, AUGUST, status="open", team=None, impacts=())

        assert stage["records"][0]["service"] is None
        assert details.request_item(db, row.sys_id)["closed_at"] is None


class TestTheListsCarryWhatTheirColumnsSay:
    """The columns the owner named for three lists (2026-10-20) need their data from the server."""

    def test_a_false_urgent_ticket_carries_its_service_project_and_stage(self, db: Session) -> None:
        sla_world(db)
        row = ticket(db, "1" * 32, environment="1", state=2)
        row.u_project = "p" * 32
        row.u_project_name = "Polaris"
        carries(db, "1" * 32, SLA_X)

        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
            page = false_urgent.records(db, AUGUST, team=None, impacts=(), group=None)

        record = page["records"][0]
        assert record["project"] == "Polaris" and record["project_id"] == "p" * 32
        assert record["state_key"] == "in_progress" and record["state_label"] == "בטיפול"
        assert "service" in record

    def test_a_problem_in_the_nature_list_carries_its_stage(self, db: Session) -> None:
        open_one = problem(db, "1" * 32, state=101)
        nature_of(db, open_one, "infrastructure")
        done = problem(db, "2" * 32, state=106, resolved_at=IN_AUGUST + timedelta(hours=5))
        nature_of(db, done, "infrastructure")

        page = problems.bar_records(
            db, AUGUST, panel="nature", group=None, nature_key=None, team=None
        )

        stages = {record["sys_id"]: record["state_key"] for record in page["records"]}
        assert stages == {"1" * 32: "investigating", "2" * 32: "resolved"}
        assert {record["state_label"] for record in page["records"]} == {"בתחקור", "נפתר"}

    def test_a_state_with_no_stage_is_said_in_the_ladders_words(self, db: Session) -> None:
        odd = problem(db, "1" * 32, state=103)  # the demonstration's Root Cause Analysis
        nature_of(db, odd, "infrastructure")
        stuck = problem(db, "2" * 32, state=108)
        nature_of(db, stuck, "infrastructure")

        page = problems.bar_records(
            db, AUGUST, panel="nature", group=None, nature_key=None, team=None
        )

        by_id = {record["sys_id"]: record for record in page["records"]}
        assert by_id["2" * 32]["state_key"] is None
        assert by_id["2" * 32]["state_label"] == "108"


class TestTheFirstResponseTableIsOrderedByColour:
    """Which tickets make the table: red first, yellow, then green, the longest within a colour.

    (How the chosen ones are laid out is the SLA column's, and is pinned further down.)
    """

    def test_a_table_that_cannot_hold_them_all_keeps_the_reddest(self, db: Session) -> None:
        green_long = ticket(db, "1" * 32, impact=3)
        green_long.u_first_response_at = IN_AUGUST + timedelta(hours=20)
        red_short = ticket(db, "2" * 32, impact=1)
        red_short.u_first_response_at = IN_AUGUST + timedelta(hours=4)
        red_long = ticket(db, "3" * 32, impact=1)
        red_long.u_first_response_at = IN_AUGUST + timedelta(hours=9)
        yellow = ticket(db, "4" * 32, impact=1)
        yellow.u_first_response_at = IN_AUGUST + timedelta(hours=2)
        db.flush()

        records = tickets.first_response(db, AUGUST, team=None, impacts=(), limit=3)["records"]

        # The green one waited longer than two of them and is the one left out.
        assert sorted(keys(records, "sys_id")) == ["2" * 32, "3" * 32, "4" * 32]

    def test_a_short_urgent_wait_that_is_red_comes_before_a_long_low_wait_that_is_green(
        self, db: Session
    ) -> None:
        green_long = ticket(db, "1" * 32, impact=3)  # Low: yellow after 24 h, red after 48 h
        green_long.u_first_response_at = IN_AUGUST + timedelta(hours=20)
        red_short = ticket(db, "2" * 32, impact=1)  # High: red after 3 h
        red_short.u_first_response_at = IN_AUGUST + timedelta(hours=4)
        red_long = ticket(db, "3" * 32, impact=1)
        red_long.u_first_response_at = IN_AUGUST + timedelta(hours=9)
        yellow = ticket(db, "4" * 32, impact=1)
        yellow.u_first_response_at = IN_AUGUST + timedelta(hours=2)
        db.flush()

        records = tickets.first_response(db, AUGUST, team=None, impacts=())["records"]

        assert [record["sys_id"] for record in records] == [
            "3" * 32,  # red, the longest
            "2" * 32,  # red
            "4" * 32,  # yellow
            "1" * 32,  # green, though it waited longest of all but the red
        ]
        assert [record["sla_state"] for record in records] == ["late", "late", "warn", "ok"]


class TestTheTablesUnderTheChartsAreLaidOutBySlaThenTime:
    """The owner's rule (2026-11-20): the SLA column first - Urgent, High, Normal, Low - then the
    time (or the quantity) within each level. Which records the table holds is not changed."""

    def test_the_handling_table(self, db: Session) -> None:
        for sys_id, impact, hours in (
            ("1" * 32, 3, 30),  # Low, the longest of all
            ("2" * 32, 4, 1),  # Urgent, the shortest
            ("3" * 32, 2, 5),  # Normal
            ("4" * 32, 1, 2),  # High
            ("5" * 32, 1, 8),  # High, longer
        ):
            ticket(
                db,
                sys_id,
                impact=impact,
                status="closed",
                closed_at=IN_AUGUST + timedelta(hours=hours),
            )

        records = tickets.handling_duration(db, AUGUST, team=None, impacts=())["records"]

        assert keys(records, "impact_label") == ["Urgent", "High", "High", "Normal", "Low"]
        assert keys(records, "sys_id") == ["2" * 32, "5" * 32, "4" * 32, "3" * 32, "1" * 32]

    def test_the_first_response_table(self, db: Session) -> None:
        for sys_id, impact, minutes in (
            ("1" * 32, 3, 60 * 60),  # Low, waited longest of all, still green
            ("2" * 32, 4, 10),  # Urgent, ten minutes
            ("3" * 32, 2, 60 * 5),  # Normal
            ("4" * 32, 1, 60 * 9),  # High, red
            ("5" * 32, 1, 60 * 4),  # High, red, shorter
        ):
            row = ticket(db, sys_id, impact=impact)
            row.u_first_response_at = IN_AUGUST + timedelta(minutes=minutes)
        db.flush()

        records = tickets.first_response(db, AUGUST, team=None, impacts=())["records"]

        assert keys(records, "impact_label") == ["Urgent", "High", "High", "Normal", "Low"]
        assert keys(records, "sys_id") == ["2" * 32, "4" * 32, "5" * 32, "3" * 32, "1" * 32]

    def test_a_ticket_with_no_impact_is_last(self, db: Session) -> None:
        ticket(
            db, "1" * 32, impact=None, status="closed", closed_at=IN_AUGUST + timedelta(hours=50)
        )
        ticket(db, "2" * 32, impact=3, status="closed", closed_at=IN_AUGUST + timedelta(hours=1))

        records = tickets.handling_duration(db, AUGUST, team=None, impacts=())["records"]

        assert keys(records, "sys_id") == ["2" * 32, "1" * 32]

    def test_the_requests_tables(self, db: Session) -> None:
        for sys_id, quantity, urgent in (
            ("1" * 32, "64", False),  # Normal, the biggest
            ("2" * 32, "8", True),  # Urgent, small
            ("3" * 32, "16", True),  # Urgent, bigger
            ("4" * 32, "32", False),  # Normal
        ):
            row = closed_request(db, sys_id)
            variables(db, row, cpu_gb=Decimal(quantity), urgent_production_issue=urgent)

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert keys(result["requests"], "impact_label") == ["Urgent", "Urgent", "Normal", "Normal"]
        assert keys(result["requests"], "sys_id") == ["3" * 32, "2" * 32, "1" * 32, "4" * 32]


class TestTheTablesHoldTen:
    def test_a_table_lists_ten_records_when_there_are_ten(self, db: Session) -> None:
        for index in range(12):
            row = ticket(db, f"{index + 1:032d}", status="closed", closed_at=IN_AUGUST)
            row.closed_at = IN_AUGUST + timedelta(hours=index + 1)
        db.flush()

        result = tickets.handling_duration(db, AUGUST, team=None, impacts=())

        assert len(result["records"]) == 10


class TestUrgentIsImpactFourInTheCompany:
    """Raw 4 is Urgent in the company's profile - with no setting to configure."""

    @pytest.fixture(autouse=True)
    def in_the_company(self, company: None) -> None:
        return None

    def test_impact_four_is_urgent_and_one_is_high(self, db: Session) -> None:
        ticket(db, "1" * 32, impact=4)
        ticket(db, "2" * 32, impact=1)

        assert tickets.board(db, AUGUST, team=None, impacts=("urgent",))["total"] == 1
        assert tickets.board(db, AUGUST, team=None, impacts=("high",))["total"] == 1
        record = tickets.records(
            db, AUGUST, status="in_progress", team=None, impacts=("urgent",), limit=10
        )["records"][0]
        assert (record["impact"], record["impact_label"]) == ("urgent", "Urgent")

    def test_priority_one_and_urgency_one_are_not_urgent(self, db: Session) -> None:
        row = ticket(db, "1" * 32, impact=3)
        row.priority = 1
        row.urgency = 1
        db.flush()

        assert tickets.board(db, AUGUST, team=None, impacts=("urgent",))["total"] == 0
        assert tickets.board(db, AUGUST, team=None, impacts=("low",))["total"] == 1

    def test_the_four_levels_are_the_companys(self, db: Session) -> None:
        for index, value in enumerate((3, 2, 1, 4)):
            ticket(db, f"{index + 1}" * 32, impact=value)

        counts = {
            level: tickets.board(db, AUGUST, team=None, impacts=(level,))["total"]
            for level in ("low", "normal", "high", "urgent")
        }

        assert counts == {"low": 1, "normal": 1, "high": 1, "urgent": 1}

    def test_the_number_is_not_the_severity(self) -> None:
        from app.services.dashboards import vocabulary

        ranks = {value: vocabulary.ticket_impact_rank(value) for value in (1, 2, 3, 4)}

        assert ranks == {4: 1, 1: 2, 2: 3, 3: 4}
        assert sorted(ranks, key=lambda value: ranks[value]) == [4, 1, 2, 3]

    def test_a_value_the_profile_does_not_list_has_no_impact(self, db: Session) -> None:
        ticket(db, "1" * 32, impact=9)

        assert tickets.board(db, AUGUST, team=None, impacts=("urgent",))["total"] == 0
        assert tickets.board(db, AUGUST, team=None, impacts=())["total"] == 1

    def test_the_development_profile_finds_the_urgent_ticket_too(self, db: Session) -> None:
        # The demonstration's Impact list has Urgent | 4 (2026-10-19). It was declared absent, and
        # an
        # Urgent ticket there was found by nothing: not the filter, not the first-response cohort.
        ticket(db, "1" * 32, impact=4)
        ticket(db, "2" * 32, impact=2)

        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
            assert tickets.board(db, AUGUST, team=None, impacts=("urgent",))["total"] == 1
            assert tickets.board(db, AUGUST, team=None, impacts=("normal",))["total"] == 1


class TestFalseUrgentIsAnAndOnTheEnvironment:
    """``existing_false_urgent AND environment != Production`` - and unknown is not true."""

    @pytest.fixture(autouse=True)
    def configured(self, configure: object, sla_sources_on: None) -> None:
        configure(FALSE_URGENT_SLA_NAME="Priority Critical - Iron Swords")  # type: ignore[operator]

    def summary(self, db: Session) -> dict:
        return false_urgent.summary(db, AUGUST, team=None, impacts=())

    def carrying(self, db: Session, seed: str, **kw: object) -> None:
        ticket(db, seed * 32, **kw)  # type: ignore[arg-type]
        carries(db, seed * 32, SLA_X)

    @pytest.mark.parametrize(
        ("code", "expected"),
        [
            ("1", "true"),
            ("4", "true"),
            ("3", "true"),
            ("2", "false"),
            (None, "unknown"),
            ("", "unknown"),
            ("9", "unknown"),
            (2, "false"),
        ],
    )
    def test_the_truth_table_for_a_base_that_holds(
        self, db: Session, code: object, expected: str
    ) -> None:
        assert false_urgent.verdict(True, code) == expected

    @pytest.mark.parametrize("code", ["1", "2", "3", "4", None, "9"])
    def test_a_base_that_does_not_hold_is_false_whatever_the_environment(
        self, db: Session, code: str | None
    ) -> None:
        assert false_urgent.verdict(False, code) == "false"

    @pytest.mark.parametrize("code", ["1", "2", "3", "4", None, "9"])
    def test_a_base_that_is_not_known_is_unknown_whatever_the_environment(
        self, db: Session, code: str | None
    ) -> None:
        assert false_urgent.verdict(None, code) == "unknown"

    @pytest.mark.parametrize(
        ("code", "counted", "production", "unknown"),
        [
            ("1", 1, 0, 0),
            ("4", 1, 0, 0),
            ("3", 1, 0, 0),
            ("2", 0, 1, 0),
            (None, 0, 0, 1),
            ("9", 0, 0, 1),
        ],
    )
    def test_the_card_agrees_with_the_truth_table(
        self, db: Session, code: str | None, counted: int, production: int, unknown: int
    ) -> None:
        sla_world(db)
        self.carrying(db, "1", impact=2, environment=code)

        result = self.summary(db)

        assert result["total"] == counted
        assert result["production_excluded_count"] == production
        assert result["environment_unknown_count"] == unknown

    def test_non_production_alone_is_not_enough_it_is_an_and_not_an_or(self, db: Session) -> None:
        sla_world(db)
        ticket(db, "1" * 32, impact=2, environment="1")  # no SLA: the base does not hold
        carries(db, "1" * 32)  # read, and carries none
        ticket(db, "2" * 32, impact=2, environment="1")
        carries(db, "2" * 32, SLA_OTHER)  # carries another SLA

        assert self.summary(db)["total"] == 0

    def test_an_urgent_ticket_is_not_a_false_urgent_whatever_its_environment(
        self, db: Session
    ) -> None:
        sla_world(db)
        self.carrying(db, "1", impact=4, environment="1")

        assert self.summary(db)["total"] == 0

    def test_production_is_excluded_but_explained(self, db: Session) -> None:
        sla_world(db)
        self.carrying(db, "1", environment="1")
        self.carrying(db, "2", environment="2")

        result = self.summary(db)

        assert result["total"] == 1
        assert result["production_excluded_count"] == 1

    def test_unknown_environments_make_the_figure_partial_and_say_so(self, db: Session) -> None:
        sla_world(db)
        self.carrying(db, "1", environment="1")
        self.carrying(db, "2", environment=None)

        result = self.summary(db)

        assert result["status"] == "partial"
        assert result["reason"] == "environment_unknown"
        assert result["total"] == 1 and result["environment_unknown_count"] == 1
        assert (result["checked_count"], result["population_count"]) == (2, 2)

    def test_a_known_environment_everywhere_leaves_the_figure_available(self, db: Session) -> None:
        sla_world(db)
        self.carrying(db, "1", environment="4")

        result = self.summary(db)

        assert result["status"] == "available" and result["reason"] is None

    def test_the_list_behind_the_card_is_the_same_set_and_states_the_environment(
        self, db: Session
    ) -> None:
        sla_world(db)
        self.carrying(db, "1", environment="1")
        self.carrying(db, "2", environment="3")
        self.carrying(db, "3", environment="2")
        self.carrying(db, "4", environment=None)

        result = self.summary(db)
        page = false_urgent.records(db, AUGUST, team=None, impacts=(), group=None)

        assert result["total"] == page["total"] == 2
        assert {record["environment"] for record in page["records"]} == {
            "non_production",
            "unknown",
        }
        assert {record["environment_label"] for record in page["records"]} == {
            "Non production",
            "I don't know / Not relevant",
        }

    def test_the_card_states_its_own_rule(self, db: Session) -> None:
        sla_world(db)

        rule = self.summary(db)["rule"]

        assert "and" in rule and "not_production" in rule["and"]
        assert "unknown" in rule["unknown_when"] or "empty" in rule["unknown_when"]

    def test_the_codes_are_the_profiles_not_a_standard_ones(self) -> None:
        assert false_urgent.known_environment_codes() == ("1", "4", "2", "3")
        assert false_urgent.non_production_codes() == ("1", "4", "3")

    def test_the_demonstration_counts_a_ticket_with_no_environment(self, db: Session) -> None:
        """Its tickets carry no environment (observed 2026-10-19), so under the company's rule the
        card could never show one. There the base alone makes a false urgent, a known
        non-production environment too, and the card says how many carry none."""
        sla_world(db)
        self.carrying(db, "1", environment="1")
        self.carrying(db, "2", environment=None)
        self.carrying(db, "3", environment="2")  # Production is never counted

        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
            result = self.summary(db)

        assert result["total"] == 2
        assert result["environment_unknown_count"] == 1 and result["unknown_counted"] is True
        assert result["production_excluded_count"] == 1
        assert result["status"] == "available"

    def test_the_company_keeps_the_unknown_apart(self, db: Session) -> None:
        sla_world(db)
        self.carrying(db, "1", environment="1")
        self.carrying(db, "2", environment=None)

        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
            result = self.summary(db)

        assert result["total"] == 1
        assert result["environment_unknown_count"] == 1 and result["unknown_counted"] is False
        assert result["status"] == "partial"

    def test_the_setting_overrides_the_profile(self, db: Session, configure: object) -> None:
        configure(FALSE_URGENT_UNKNOWN_ENVIRONMENT="apart")  # type: ignore[operator]
        sla_world(db)
        self.carrying(db, "2", environment=None)

        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
            result = self.summary(db)

        assert result["total"] == 0 and result["unknown_counted"] is False

    def test_each_ticket_behind_a_bar_says_its_state(self, db: Session) -> None:
        sla_world(db)
        self.carrying(db, "1", environment="1")

        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
            page = false_urgent.records(db, AUGUST, team=None, impacts=(), group=None)

        # The ticket is In Progress (the helper's default); the list says so in the ladder's words.
        assert page["records"][0]["state_label"] == "בטיפול"

    def test_a_ticket_on_hold_or_canceled_is_in_no_bar_and_no_list(self, db: Session) -> None:
        sla_world(db)
        self.carrying(db, "1", environment="1", state=3)  # On Hold
        self.carrying(db, "2", environment="1", state=8)  # Canceled
        self.carrying(db, "3", environment="1")

        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
            result = self.summary(db)
            page = false_urgent.records(db, AUGUST, team=None, impacts=(), group=None)

        assert result["total"] == 1 and page["total"] == 1

    def test_the_records_behind_the_bars_follow_the_same_rule(self, db: Session) -> None:
        sla_world(db)
        self.carrying(db, "2", environment=None)

        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
            page = false_urgent.records(db, AUGUST, team=None, impacts=(), group=None)
        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
            company = false_urgent.records(db, AUGUST, team=None, impacts=(), group=None)

        assert page["total"] == 1 and company["total"] == 0


class TestTheCardSaysWhenItsSourceIsOff:
    """The owner cancelled pulling ``task_sla``; the card depends on it and says so."""

    @pytest.fixture(autouse=True)
    def configured(self, configure: object, company: None) -> None:
        configure(FALSE_URGENT_SLA_NAME="Priority Critical - Iron Swords")  # type: ignore[operator]

    def test_nothing_held_and_the_source_off_is_that_reason(self, db: Session) -> None:
        result = false_urgent.summary(db, AUGUST, team=None, impacts=())

        assert result["status"] == "unavailable"
        assert result["reason"] == "sla_source_off"

    def test_nothing_held_and_the_source_on_is_not_read_yet(
        self, db: Session, sla_sources_on: None
    ) -> None:
        result = false_urgent.summary(db, AUGUST, team=None, impacts=())

        assert result["reason"] == "sla_data_not_read"

    def test_an_earlier_pull_still_answers_but_the_figure_is_partial_for_new_tickets(
        self, db: Session
    ) -> None:
        sla_world(db)
        ticket(db, "1" * 32, environment="1")
        carries(db, "1" * 32, SLA_X)
        ticket(db, "2" * 32, environment="1")  # created after the pull stopped: never looked at

        result = false_urgent.summary(db, AUGUST, team=None, impacts=())

        assert result["status"] == "partial"
        assert result["reason"] == "sla_source_off"
        assert result["total"] == 1


class TestRequestsInClosedIncompleteAndOnHoldAreNotShown:
    """States 4 and 5 are read and stored, and shown nowhere - and a request can come back."""

    @staticmethod
    def shown(db: Session) -> int:
        return request_items.board(db, AUGUST, team=None, impacts=())["total"]

    @staticmethod
    def population(db: Session) -> int:
        board = request_items.board(db, AUGUST, team=None, impacts=())
        return board["total"] + board["unclassified_count"] + board["unsupported_count"]

    def test_the_board_counts_only_visible_states(self, db: Session) -> None:
        for index, state in enumerate((1, 2, 3, 4, 5, 6, None)):
            request_item(db, f"{index + 1}" * 32, state=state)

        assert self.shown(db) == 4  # 1, 2, 3 and 6; the empty one is unclassified, not shown

    @pytest.mark.parametrize("state", [4, 5])
    def test_a_hidden_request_is_in_no_stage_list(self, db: Session, state: int) -> None:
        request_item(db, "1" * 32, state=state, status="open")
        request_item(db, "2" * 32, state=1, status="open")

        page = request_items.records(
            db, AUGUST, status="open", team=None, impacts=(), requester="all", limit=10
        )

        assert [record["sys_id"] for record in page["records"]] == ["2" * 32]
        assert page["total"] == 1

    @pytest.mark.parametrize("state", [4, 5])
    def test_a_hidden_request_cannot_be_opened_even_by_a_link(
        self, db: Session, state: int
    ) -> None:
        from app.services.dashboards import details

        request_item(db, "1" * 32, state=state)
        request_item(db, "2" * 32, state=2)

        assert details.request_item(db, "1" * 32) is None
        assert details.request_item(db, "2" * 32) is not None

    def test_a_request_that_goes_on_hold_and_comes_back_is_hidden_then_shown(
        self, db: Session
    ) -> None:
        """Two to five to two: the mirror learned each state, so the view follows it."""
        row = request_item(db, "1" * 32, state=2)
        assert self.shown(db) == 1

        row.state = 5
        db.flush()
        assert self.shown(db) == 0

        row.state = 2
        db.flush()
        assert self.shown(db) == 1

    def test_closed_complete_is_shown_and_closed_incomplete_is_not(self, db: Session) -> None:
        request_item(db, "1" * 32, state=3, status="closed")
        request_item(db, "2" * 32, state=4, status="closed")

        page = request_items.records(
            db, AUGUST, status="closed", team=None, impacts=(), requester="all", limit=10
        )

        assert [record["sys_id"] for record in page["records"]] == ["1" * 32]

    def test_tickets_hide_on_hold_and_canceled_and_problems_hide_nothing(self, db: Session) -> None:
        """3 and 8 are hidden on a ticket; 5 and 9 are only unknown to its ladder."""
        ticket(db, "a" * 32, state=3)
        ticket(db, "b" * 32, state=8)
        ticket(db, "d" * 32, state=2)
        ticket(db, "e" * 32, state=5)
        problem(db, "c" * 32, state=108)

        tickets_board = tickets.board(db, AUGUST, team=None, impacts=())
        problems_board = problems.board(db, AUGUST, team=None)

        assert tickets_board["total"] == 1 and tickets_board["unsupported_count"] == 1
        assert problems_board["unsupported_count"] == 1

    def test_the_hidden_states_come_from_the_registry_not_from_the_code(self, db: Session) -> None:
        base = registry.get_registry()
        shown_all = dataclasses.replace(base.source("request_item"), exclude_states=())
        request_item(db, "1" * 32, state=5)

        with registry.use_registry(request_item=shown_all):
            assert self.population(db) == 1
        assert self.population(db) == 0


class TestTheFirstResponseSaysWhereItCameFrom:
    """The instance's own time is the authority; the journal is read once, for Urgent only."""

    @pytest.fixture(autouse=True)
    def in_the_company(self, company: None) -> None:
        return None

    @staticmethod
    def basis(db: Session) -> dict:
        return tickets.first_response(db, AUGUST, team=None, impacts=())["basis"]

    @staticmethod
    def answer(db: Session, sys_id: str, at: datetime | None, *, verified: bool = True) -> None:
        db.add(
            IncidentFirstResponse(
                incident_sys_id=sys_id,
                first_response_at=at,
                checked_at=NEVER_AN_AXIS,
                cohort="urgent_incidents",
                **(first_response_evidence.verified_columns() if verified else {}),
            )
        )
        db.flush()

    def test_each_ticket_is_in_exactly_one_place(self, db: Session) -> None:
        recorded = ticket(db, "1" * 32, impact=2)
        recorded.u_first_response_at = IN_AUGUST + timedelta(minutes=20)
        urgent_found = ticket(db, "2" * 32, impact=4)
        self.answer(db, urgent_found.sys_id, IN_AUGUST + timedelta(minutes=5))
        urgent_waiting = ticket(db, "3" * 32, impact=4)
        self.answer(db, urgent_waiting.sys_id, None)
        ticket(db, "4" * 32, impact=2)  # not urgent, no recorded answer: not measured
        broken = ticket(db, "5" * 32, impact=2)
        broken.u_first_response_at = IN_AUGUST - timedelta(minutes=5)
        db.flush()

        basis = self.basis(db)

        assert basis["instance_recorded"] == 1
        assert basis["journal_urgent"] == 1
        assert basis["awaiting_urgent"] == 1
        assert basis["not_measured"] == 1
        assert basis["negative_interval"] == 1
        assert (
            sum(
                basis[key]
                for key in (
                    "instance_recorded",
                    "journal_urgent",
                    "awaiting_urgent",
                    "not_measured",
                    "negative_interval",
                )
            )
            == tickets.first_response(db, AUGUST, team=None, impacts=())["population_count"]
        )

    def test_a_journal_result_that_cannot_be_counted_is_said_apart_inside_not_measured(
        self, db: Session
    ) -> None:
        legacy = ticket(db, "6" * 32, impact=4)
        self.answer(db, legacy.sys_id, IN_AUGUST + timedelta(minutes=5), verified=False)
        counted = ticket(db, "7" * 32, impact=4)
        self.answer(db, counted.sys_id, IN_AUGUST + timedelta(minutes=8))

        basis = self.basis(db)

        assert basis["journal_urgent"] == 1
        assert basis["unverified_journal"] == 1
        assert basis["not_measured"] == 1  # the unverified one is in it, not on top of it

    def test_the_instance_time_wins_over_the_journal(self, db: Session) -> None:
        row = ticket(db, "1" * 32, impact=4)
        row.u_first_response_at = IN_AUGUST + timedelta(minutes=30)
        self.answer(db, row.sys_id, IN_AUGUST + timedelta(minutes=5))
        db.flush()

        panel = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert panel["basis"]["instance_recorded"] == 1 and panel["basis"]["journal_urgent"] == 0
        assert panel["records"][0]["duration_seconds"] == 30 * 60

    def test_a_ticket_still_waiting_is_in_no_average_and_is_not_zero(self, db: Session) -> None:
        waiting = ticket(db, "1" * 32, impact=4)
        self.answer(db, waiting.sys_id, None)

        panel = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert panel["teams"] == [] and panel["records"] == []
        assert panel["measured_count"] == 0 and panel["population_count"] == 1

    def test_a_ticket_that_is_not_urgent_is_never_read_from_the_journal(self, db: Session) -> None:
        """No row of ``incident_first_responses`` exists for it, so nothing can stand in."""
        ticket(db, "1" * 32, impact=2)

        basis = self.basis(db)

        assert basis["journal_urgent"] == 0 and basis["not_measured"] == 1

    def test_the_basis_names_the_journal_cohort_and_the_rule_where_the_journal_is_read(
        self, db: Session
    ) -> None:
        """The journal is the demonstration's read (the owner, 2026-11-19); its profile says so."""
        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
            basis = self.basis(db)

        assert basis["journal_cohort"] == "urgent_incidents"
        assert basis["rule_version"] == "first-response-urgent-v1"

    def test_the_company_has_no_journal_read_to_name(self, db: Session) -> None:
        basis = self.basis(db)

        assert basis["journal_cohort"] is None and basis["rule_version"] is None

    def test_the_basis_follows_the_pages_own_filters(self, db: Session) -> None:
        urgent = ticket(db, "1" * 32, impact=4)
        urgent.u_first_response_at = IN_AUGUST + timedelta(minutes=5)
        high = ticket(db, "2" * 32, impact=1)
        high.u_first_response_at = IN_AUGUST + timedelta(minutes=9)
        db.flush()

        panel = tickets.first_response(db, AUGUST, team=None, impacts=("urgent",))

        assert panel["basis"]["instance_recorded"] == 1
        assert panel["population_count"] == 1

    def test_the_endpoint_carries_it(self, db: Session) -> None:
        app = create_app()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as client:
            response = client.get(
                "/api/analytics/incidents/first-response", params=TestTheEndpoints.RANGE
            )
        app.dependency_overrides.clear()

        assert response.status_code == 200
        assert set(response.json()["basis"]) >= {
            "instance_recorded",
            "sla_recorded",
            "journal_urgent",
            "awaiting_urgent",
            "not_measured",
        }

    def test_the_handling_panel_has_no_such_basis(self, db: Session) -> None:
        app = create_app()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as client:
            response = client.get(
                "/api/analytics/incidents/handling-duration", params=TestTheEndpoints.RANGE
            )
        app.dependency_overrides.clear()

        assert response.json()["basis"] is None


class TestTheFirstResponseFromTheSla:
    """The company's source: the end of the ticket's first SLA cycle, for every priority.

    The instance's own time wins, the SLA stands in for it, and the journal (the demonstration's
    read) only after both. A cycle that began long after the ticket opened is a later cycle - the
    first was never read - and the ticket is not measured rather than answered by a guess.
    """

    @pytest.fixture(autouse=True)
    def in_the_company(self, company: None) -> None:
        return None

    @staticmethod
    def basis(db: Session) -> dict:
        return tickets.first_response(db, AUGUST, team=None, impacts=())["basis"]

    @staticmethod
    def sla(
        db: Session, sys_id: str, *, started: int, ended: int, opened: datetime = IN_AUGUST
    ) -> None:
        """The first cycle began ``started`` minutes after ``opened`` and ended ``ended`` after."""
        db.add(
            IncidentSlaResponse(
                incident_sys_id=sys_id,
                cycle_started_at=opened + timedelta(minutes=started),
                first_response_at=opened + timedelta(minutes=ended),
                sla_updated_on=opened + timedelta(minutes=ended),
            )
        )
        db.flush()

    def test_the_end_of_the_first_cycle_is_the_first_response_of_a_ticket_of_any_priority(
        self, db: Session
    ) -> None:
        for number, impact in enumerate((1, 2, 3, 4), start=1):
            row = ticket(db, str(number) * 32, impact=impact)
            self.sla(db, row.sys_id, started=0, ended=10 * number)

        panel = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert panel["measured_count"] == 4 and panel["population_count"] == 4
        assert panel["basis"]["sla_recorded"] == 4 and panel["basis"]["not_measured"] == 0
        assert sorted(item["duration_seconds"] for item in panel["records"]) == [
            600,
            1200,
            1800,
            2400,
        ]

    def test_the_instance_time_wins_over_the_sla(self, db: Session) -> None:
        row = ticket(db, "1" * 32)
        row.u_first_response_at = IN_AUGUST + timedelta(minutes=30)
        self.sla(db, row.sys_id, started=0, ended=5)

        panel = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert panel["basis"]["instance_recorded"] == 1 and panel["basis"]["sla_recorded"] == 0
        assert panel["records"][0]["duration_seconds"] == 30 * 60

    def test_the_sla_wins_over_the_journal(self, db: Session) -> None:
        row = ticket(db, "1" * 32, impact=4)
        self.sla(db, row.sys_id, started=0, ended=5)
        db.add(
            IncidentFirstResponse(
                incident_sys_id=row.sys_id,
                first_response_at=IN_AUGUST + timedelta(minutes=45),
                checked_at=NEVER_AN_AXIS,
                cohort="urgent_incidents",
                **first_response_evidence.verified_columns(),
            )
        )
        db.flush()

        panel = tickets.first_response(db, AUGUST, team=None, impacts=())

        basis = panel["basis"]
        assert basis["sla_recorded"] == 1 and basis["journal_urgent"] == 0
        # Neither "awaiting" nor "unverified": the SLA answered it.
        assert basis["awaiting_urgent"] == 0 and basis["unverified_journal"] == 0
        assert panel["records"][0]["duration_seconds"] == 5 * 60

    def test_a_cycle_that_began_within_a_day_of_the_opening_is_the_first(self, db: Session) -> None:
        on_the_line = ticket(db, "1" * 32)
        self.sla(db, on_the_line.sys_id, started=24 * 60, ended=24 * 60 + 7)

        basis = self.basis(db)

        assert basis["sla_recorded"] == 1

    def test_a_cycle_that_began_later_is_a_later_one_and_the_ticket_is_not_measured(
        self, db: Session
    ) -> None:
        """A ticket opened before the first sync's window and woken since: the first cycle was
        never read, and the one that was is not the first answer."""
        woken = ticket(db, "1" * 32)
        self.sla(db, woken.sys_id, started=24 * 60 + 1, ended=24 * 60 + 9)

        panel = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert panel["basis"]["sla_recorded"] == 0 and panel["basis"]["not_measured"] == 1
        assert panel["teams"] == [] and panel["measured_count"] == 0

    def test_an_answer_that_ends_before_the_ticket_opened_is_a_fault_not_a_measurement(
        self, db: Session
    ) -> None:
        broken = ticket(db, "1" * 32)
        self.sla(db, broken.sys_id, started=-60, ended=-30)

        basis = self.basis(db)

        assert basis["negative_interval"] == 1 and basis["sla_recorded"] == 0
        assert basis["not_measured"] == 0

    def test_a_ticket_with_no_opening_has_no_sla_answer_to_trust(self, db: Session) -> None:
        row = ticket(db, "1" * 32, opened_at=IN_AUGUST)
        self.sla(db, row.sys_id, started=0, ended=5)
        db.execute(update(Incident).where(Incident.sys_id == row.sys_id).values(opened_at=None))

        panel = tickets.first_response(db, AUGUST, team=None, impacts=())

        # Out of the August population altogether (no opening, no month): nothing to mismeasure.
        assert panel["population_count"] == 0

    def test_every_ticket_is_in_exactly_one_place_with_the_sla_part(self, db: Session) -> None:
        recorded = ticket(db, "1" * 32)
        recorded.u_first_response_at = IN_AUGUST + timedelta(minutes=20)
        by_sla = ticket(db, "2" * 32, impact=1)
        self.sla(db, by_sla.sys_id, started=0, ended=12)
        ticket(db, "3" * 32)  # no answer anywhere: not measured
        late = ticket(db, "4" * 32)
        self.sla(db, late.sys_id, started=3 * 24 * 60, ended=3 * 24 * 60 + 5)  # a later cycle
        broken = ticket(db, "5" * 32)
        broken.u_first_response_at = IN_AUGUST - timedelta(minutes=5)
        db.flush()

        panel = tickets.first_response(db, AUGUST, team=None, impacts=())

        basis = panel["basis"]
        assert (
            basis["instance_recorded"],
            basis["sla_recorded"],
            basis["not_measured"],
            basis["negative_interval"],
        ) == (1, 1, 2, 1)
        assert (
            sum(
                basis[key]
                for key in (
                    "instance_recorded",
                    "sla_recorded",
                    "journal_urgent",
                    "awaiting_urgent",
                    "not_measured",
                    "negative_interval",
                )
            )
            == panel["population_count"]
        )

    def test_the_stored_facts_call_a_ticket_with_an_sla_answer_known(self, db: Session) -> None:
        by_sla = ticket(db, "1" * 32)
        self.sla(db, by_sla.sys_id, started=0, ended=12)
        ticket(db, "2" * 32)

        history = tickets.first_response(db, AUGUST, team=None, impacts=())["basis"]["history"]

        assert history["known_first_response"] == 1 and history["unknown_history"] == 1

    def test_the_record_dialog_shows_the_sla_answer_and_its_state(self, db: Session) -> None:
        from app.services.dashboards import details

        row = ticket(db, "1" * 32, impact=4)
        self.sla(db, row.sys_id, started=0, ended=45)  # an Urgent answer after 45 minutes: late

        found = details.incident(db, row.sys_id)

        assert found is not None
        assert found["first_response_minutes"] == 45
        assert found["first_response_state"] == "late"
        assert found["first_response_history"] == "known_first_response"


class TestWhatTheStoredFactsCanSayAboutAFirstAnswer:
    """Four statements that are not interchangeable (spec 17.6, 22.2).

    "Nobody answered" and "it is not known whether anybody answered" are different, and so are "the
    first answer" and "the earliest answer that happened to be seen". A ticket is never called
    unanswered unless its whole journal was read under the current rule.
    """

    @pytest.fixture(autouse=True)
    def in_the_company(self, company: None) -> None:
        return None

    @staticmethod
    def history(db: Session) -> dict[str, int]:
        return tickets.first_response(db, AUGUST, team=None, impacts=())["basis"]["history"]

    @staticmethod
    def stored(
        db: Session,
        sys_id: str,
        at: datetime | None,
        *,
        verified: bool,
        coverage: str | None = None,
    ) -> None:
        columns = first_response_evidence.verified_columns() if verified else {}
        if coverage is not None:
            columns = {**columns, "coverage": coverage}
        db.add(
            IncidentFirstResponse(
                incident_sys_id=sys_id,
                first_response_at=at,
                checked_at=NEVER_AN_AXIS,
                cohort="urgent_incidents",
                **columns,
            )
        )
        db.flush()

    def test_each_kind_of_ticket_makes_exactly_its_own_statement(self, db: Session) -> None:
        recorded = ticket(db, "1" * 32, impact=2)
        recorded.u_first_response_at = IN_AUGUST + timedelta(minutes=20)
        found = ticket(db, "2" * 32, impact=4)
        self.stored(db, found.sys_id, IN_AUGUST + timedelta(minutes=5), verified=True)
        waiting = ticket(db, "3" * 32, impact=4)
        self.stored(db, waiting.sys_id, None, verified=True)
        partial = ticket(db, "4" * 32, impact=4)
        self.stored(db, partial.sys_id, IN_AUGUST + timedelta(minutes=9), verified=False)
        legacy = ticket(db, "5" * 32, impact=4)
        self.stored(db, legacy.sys_id, None, verified=False)
        ticket(db, "6" * 32, impact=2)  # the journal was never read for it

        assert self.history(db) == {
            "known_first_response": 2,
            "no_response_with_complete_coverage": 1,
            "earliest_observed_only": 1,
            "unknown_history": 2,
        }

    def test_the_statements_add_up_to_the_population(self, db: Session) -> None:
        for index in range(1, 6):
            ticket(db, f"{index}" * 32, impact=4)
        self.stored(db, "1" * 32, None, verified=True)
        self.stored(db, "2" * 32, IN_AUGUST + timedelta(minutes=1), verified=False)

        panel = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert sum(panel["basis"]["history"].values()) == panel["population_count"] == 5

    def test_a_result_that_cannot_be_vouched_for_is_not_called_unanswered(
        self, db: Session
    ) -> None:
        legacy = ticket(db, "1" * 32, impact=4)
        self.stored(db, legacy.sys_id, None, verified=False)

        basis = tickets.first_response(db, AUGUST, team=None, impacts=())["basis"]

        assert basis["awaiting_urgent"] == 0
        assert basis["unverified_journal"] == 1
        assert basis["history"]["unknown_history"] == 1
        assert basis["history"]["no_response_with_complete_coverage"] == 0

    def test_a_partial_read_with_a_time_is_the_earliest_seen_not_the_first(
        self, db: Session
    ) -> None:
        seen = ticket(db, "1" * 32, impact=4)
        self.stored(
            db, seen.sys_id, IN_AUGUST + timedelta(minutes=9), verified=True, coverage="partial"
        )

        panel = tickets.first_response(db, AUGUST, team=None, impacts=())

        assert panel["basis"]["history"]["earliest_observed_only"] == 1
        # It is in no average: the time may not be the first.
        assert panel["measured_count"] == 0 and panel["basis"]["journal_urgent"] == 0


class TestThePagesSearch:
    """The search bar every page wears: the page's whole list, found by the words typed."""

    def test_no_words_lists_every_record_newest_first_whatever_the_range(self, db: Session) -> None:
        ticket(db, "1" * 32, opened_at=BEFORE)
        ticket(db, "2" * 32, opened_at=IN_AUGUST)

        page = tickets.search(db, "")

        assert keys(page["records"], "sys_id") == ["2" * 32, "1" * 32]
        assert page["total"] == 2

    def test_a_state_the_registry_hides_is_not_listed(self, db: Session) -> None:
        ticket(db, "1" * 32, status="new")
        ticket(db, "2" * 32, state=3)  # On Hold: read and stored, never shown

        assert keys(tickets.search(db, "")["records"], "sys_id") == ["1" * 32]

    def test_a_row_says_its_status_in_the_pages_words(self, db: Session) -> None:
        ticket(db, "1" * 32, status="in_progress")
        problem(db, "2" * 32, state=101)
        request_item(db, "3" * 32, status="closed")

        assert tickets.search(db, "")["records"][0]["state_label"] == "בטיפול"
        assert tickets.search(db, "")["records"][0]["state_key"] == "in_progress"
        assert problems.search(db, "")["records"][0]["state_label"] == "בתחקור"
        assert request_items.search(db, "")["records"][0]["state_key"] == "closed"

    def test_a_number_a_title_a_team_a_service_or_a_status_finds_it(self, db: Session) -> None:
        db.add(SysUserGroup(sys_id=TEAM_A, sys_updated_on=NEVER_AN_AXIS, name="Network"))
        session_service(db, "5" * 32, "Backup")
        wanted = ticket(db, "1" * 32, status="new")
        wanted.business_service = "5" * 32
        ticket(db, "2" * 32, status="closed", team=TEAM_B)

        assert keys(tickets.search(db, "INC1111111")["records"], "sys_id") == ["1" * 32]
        assert keys(tickets.search(db, "ticket 2222")["records"], "sys_id") == ["2" * 32]
        assert keys(tickets.search(db, "netw")["records"], "sys_id") == ["1" * 32]
        assert keys(tickets.search(db, "BACKUP")["records"], "sys_id") == ["1" * 32]
        assert keys(tickets.search(db, "חדש")["records"], "sys_id") == ["1" * 32]
        assert keys(tickets.search(db, "נסגר")["records"], "sys_id") == ["2" * 32]

    def test_the_slas_word_finds_a_ticket_and_a_request(self, db: Session) -> None:
        ticket(db, "1" * 32, impact=1)
        ticket(db, "2" * 32, impact=3)
        request_item(db, "3" * 32)

        assert keys(tickets.search(db, "HIGH")["records"], "sys_id") == ["1" * 32]
        assert keys(tickets.search(db, "low")["records"], "sys_id") == ["2" * 32]
        assert keys(request_items.search(db, "normal")["records"], "sys_id") == ["3" * 32]
        assert request_items.search(db, "urgent")["total"] == 0

    def test_every_word_must_be_found_somewhere_in_the_record(self, db: Session) -> None:
        db.add(SysUserGroup(sys_id=TEAM_A, sys_updated_on=NEVER_AN_AXIS, name="Network"))
        ticket(db, "1" * 32, status="new")
        ticket(db, "2" * 32, status="closed")

        assert keys(tickets.search(db, "network חדש")["records"], "sys_id") == ["1" * 32]
        assert tickets.search(db, "network inexistent")["total"] == 0

    def test_a_percent_or_underscore_typed_is_a_character_not_a_wildcard(self, db: Session) -> None:
        ticket(db, "1" * 32).short_description = "disk 50% full"
        ticket(db, "2" * 32).short_description = "disk 500 full"

        assert keys(tickets.search(db, "50%")["records"], "sys_id") == ["1" * 32]
        assert tickets.search(db, "_")["total"] == 0

    def test_the_page_is_ten_rows_and_the_total_is_the_whole_match(self, db: Session) -> None:
        for index in range(12):
            ticket(db, f"{index:032d}")

        first = tickets.search(db, "")
        second = tickets.search(db, "", offset=10)

        assert (first["total"], len(first["records"])) == (12, 10)
        assert len(second["records"]) == 2

    def test_requests_are_found_by_the_catalogue_items_name_and_carry_their_urgency(
        self, db: Session
    ) -> None:
        row = request_item(db, "1" * 32)
        row.short_description = "Block storage"
        request_item(db, "2" * 32)

        page = request_items.search(db, "block")

        assert keys(page["records"], "sys_id") == ["1" * 32]
        assert "impact" in page["records"][0]

    def test_problems_are_found_by_number_title_and_stage(self, db: Session) -> None:
        problem(db, "1" * 32, status="investigating")
        problem(db, "2" * 32, state=106, resolved_at=IN_AUGUST + timedelta(hours=5))

        assert keys(problems.search(db, "PRB2222222")["records"], "sys_id") == ["2" * 32]
        assert keys(problems.search(db, "נפתר")["records"], "sys_id") == ["2" * 32]
        assert problems.search(db, "")["total"] == 2

    @pytest.mark.parametrize("page", ["incidents", "requests", "problems", "changes"])
    def test_every_page_answers_an_empty_database(self, db: Session, page: str) -> None:
        app = create_app()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as client:
            response = client.get(f"/api/analytics/{page}/search-records", params={"q": "x"})
        app.dependency_overrides.clear()

        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["query"], body["total"], body["records"]) == ("x", 0, [])

    def test_the_activities_page_lists_activities_by_planned_start(self, db: Session) -> None:
        app = create_app()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as client:
            body = client.get("/api/analytics/changes/search-records").json()
        app.dependency_overrides.clear()

        assert body["date_kind"] == "planned_start"


class TestEveryListOfRecordsSaysTheStatus:
    """The owner's rule (2026-11-20): a dialog that lists records always has the status column.

    The column is drawn by the page; what it draws comes from the server, so every list the server
    builds carries the status of each record in words - the rail's stages, a chart's bars, the
    lifecycle strip - and not only the lists that named the column before.
    """

    def test_the_stage_lists_of_tickets_requests_and_problems(self, db: Session) -> None:
        ticket(db, "1" * 32, status="in_progress")
        request_item(db, "2" * 32, status="open")
        problem(db, "3" * 32, status="investigating")

        found = [
            tickets.records(db, AUGUST, status="in_progress", team=None, impacts=()),
            request_items.records(db, AUGUST, status="open", team=None, impacts=()),
            problems.records(db, AUGUST, status="investigating", team=None),
        ]

        for page in found:
            assert page["total"] == 1
            record = page["records"][0]
            assert record["state_label"]
            assert record["state_key"]

    def test_the_stage_label_is_the_one_the_rail_draws(self, db: Session) -> None:
        ticket(db, "1" * 32, status="in_progress")

        board = tickets.board(db, AUGUST, team=None, impacts=())
        drawn = next(stage["label"] for stage in board["stages"] if stage["key"] == "in_progress")
        record = tickets.records(db, AUGUST, status="in_progress", team=None, impacts=())[
            "records"
        ][0]

        assert record["state_label"] == drawn

    def test_the_bar_lists_of_tickets_and_requests(self, db: Session) -> None:
        ticket(db, "1" * 32, status="closed", closed_at=IN_AUGUST + timedelta(hours=2))
        row = closed_request(db, "2" * 32)
        variables(db, row, cpu_gb=Decimal("8"), project="Atlas")

        handling = tickets.bar_records(
            db, AUGUST, panel="handling", group=TEAM_A, team=None, impacts=()
        )
        resource = request_items.bar_records(
            db, AUGUST, kind="cpu", project=None, team=None, impacts=()
        )

        for page in (handling, resource):
            assert page["total"] == 1
            assert page["records"][0]["state_label"]

    def test_a_state_the_page_does_not_draw_is_shown_as_its_number_not_left_blank(
        self, db: Session
    ) -> None:
        ticket(db, "1" * 32, state=99)

        page = tickets.search(db, query=None, offset=0, limit=10)

        assert page["records"][0]["state_label"] == "99"

    def test_the_lifecycle_list_of_activities(self, db: Session) -> None:
        from app.models.servicenow import CHANGE_U_STATE_LABELS, ChangeRequest
        from app.services.analytics import change_dashboard

        db.add(
            ChangeRequest(
                sys_id="e" * 32,
                number="CHG0000001",
                short_description="in progress",
                sys_updated_on=NEVER_AN_AXIS,
                u_state=-1,
                start_date=IN_AUGUST,
                end_date=IN_AUGUST + timedelta(hours=2),
                assignment_group="Network",
            )
        )
        db.flush()

        record = change_dashboard.lifecycle_records(db, AUGUST, None, u_state=-1)["records"][0]

        assert record["state_value"] == -1
        assert record["state_label"] == CHANGE_U_STATE_LABELS[-1]
        # And the planned start and end, which every list of activities shows (2026-11-20).
        assert record["planned_start"] == IN_AUGUST.isoformat()
        assert record["planned_end"] == (IN_AUGUST + timedelta(hours=2)).isoformat()
