"""The Tickets, Requests and Problems dashboards, against real PostgreSQL.

These pin what a chart cannot show: which records a figure rests on, what happens to a record
that cannot be measured, and that the derived facts a panel draws (a model's choice, a first
response, a form's variable) never leak into a population they do not describe.

Every failure mode here still draws a believable page - an average that counted a missing
duration as zero, a rail that quietly dropped the records with no status, a status read from the
wrong field - so the assertions are about meaning, not shape.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.main import create_app
from app.models.record_facts import (
    IncidentFirstResponse,
    RecordClassification,
    RequestItemVariables,
)
from app.models.servicenow import Incident, Problem, RequestItem, SysUserGroup
from app.schemas.time_range import TimeRange
from app.services.dashboards import problems, request_items, tickets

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
                    "record_classifications, incident_first_responses, request_item_variables "
                    "RESTART IDENTITY CASCADE"
                )
            )

    empty()
    try:
        yield
    finally:
        empty()


def ticket(
    db: Session,
    sys_id: str,
    *,
    opened_at: datetime | None = IN_AUGUST,
    closed_at: datetime | None = None,
    status: str | None = "in_progress",
    impact: int | None = 2,
    team: str | None = TEAM_A,
    state: int | None = 1,
) -> Incident:
    row = Incident(
        sys_id=sys_id,
        number=f"INC{sys_id[:7]}",
        short_description=f"ticket {sys_id[:4]}",
        sys_updated_on=NEVER_AN_AXIS,
        state=state,
        active=True,
        impact=impact,
        assignment_group=team,
        opened_at=opened_at,
        closed_at=closed_at,
        u_new_status=status,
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
    state: int | None = 101,
) -> Problem:
    row = Problem(
        sys_id=sys_id,
        number=f"PRB{sys_id[:7]}",
        short_description=f"problem {sys_id[:4]}",
        sys_updated_on=NEVER_AN_AXIS,
        state=state,
        active=True,
        assignment_group=team,
        opened_at=opened_at,
        resolved_at=resolved_at,
        u_new_status=status,
    )
    db.add(row)
    db.flush()
    return row


def request_item(
    db: Session,
    sys_id: str,
    *,
    opened_at: datetime | None = IN_AUGUST,
    status: str | None = "open",
    team: str | None = TEAM_A,
) -> RequestItem:
    row = RequestItem(
        sys_id=sys_id,
        number=f"RITM{sys_id[:7]}",
        short_description=f"request {sys_id[:4]}",
        sys_updated_on=NEVER_AN_AXIS,
        state=1,
        active=True,
        priority=4,
        assignment_group=team,
        opened_at=opened_at,
        u_new_status=status,
    )
    db.add(row)
    db.flush()
    return row


def variables(db: Session, row: RequestItem, **columns: object) -> RequestItemVariables:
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
    def test_a_ticket_is_in_the_stage_its_new_status_says(self, db: Session) -> None:
        ticket(db, "1" * 32, status="new")
        ticket(db, "2" * 32, status="awaiting_caller")
        ticket(db, "3" * 32, status="in_progress")
        ticket(db, "4" * 32, status="in_progress")
        ticket(db, "5" * 32, status="closed")

        result = tickets.board(db, AUGUST, team=None, impacts=())

        counts = {stage["key"]: stage["count"] for stage in result["stages"]}
        assert counts == {"new": 1, "awaiting_caller": 1, "in_progress": 2, "closed": 1}
        assert result["total"] == 5
        assert result["unclassified_count"] == 0
        assert result["unsupported_count"] == 0

    def test_the_native_state_is_never_read(self, db: Session) -> None:
        """The native `state` on every row says Resolved/Closed; the new status says otherwise."""
        ticket(db, "1" * 32, status="new", state=7)
        ticket(db, "2" * 32, status="in_progress", state=6)
        ticket(db, "3" * 32, status="closed", state=1)

        result = tickets.board(db, AUGUST, team=None, impacts=())

        counts = {stage["key"]: stage["count"] for stage in result["stages"]}
        assert counts == {"new": 1, "awaiting_caller": 0, "in_progress": 1, "closed": 1}

    def test_the_stages_come_in_the_order_the_rail_draws_them_with_their_words(
        self, db: Session
    ) -> None:
        result = tickets.board(db, AUGUST, team=None, impacts=())

        assert keys(result["stages"], "key") == ["new", "awaiting_caller", "in_progress", "closed"]
        assert keys(result["stages"], "label") == ["חדש", "ממתין לפונה", "בטיפול", "נסגר"]

    def test_a_ticket_with_no_status_is_counted_apart_and_not_dropped(self, db: Session) -> None:
        ticket(db, "1" * 32, status="new")
        ticket(db, "2" * 32, status=None)
        ticket(db, "3" * 32, status="")
        ticket(db, "4" * 32, status="   ")

        result = tickets.board(db, AUGUST, team=None, impacts=())

        assert result["total"] == 1
        assert result["unclassified_count"] == 3

    def test_a_status_the_page_does_not_know_is_unsupported_and_not_guessed(
        self, db: Session
    ) -> None:
        ticket(db, "1" * 32, status="new")
        ticket(db, "2" * 32, status="on_hold")
        ticket(db, "3" * 32, status="Closed")

        result = tickets.board(db, AUGUST, team=None, impacts=())

        assert result["total"] == 1
        assert result["unsupported_count"] == 2

    def test_every_ticket_is_in_exactly_one_place(self, db: Session) -> None:
        for index, status in enumerate(["new", "closed", None, "weird", "in_progress", "new"]):
            ticket(db, f"{index}" * 32, status=status)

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

        assert tickets.board(db, AUGUST, team=None, impacts=("low", "normal", "high"))["total"] == 2
        assert tickets.board(db, AUGUST, team=None, impacts=())["total"] == 2
        # Narrower than everything, a ticket with no usable impact has none to match.
        assert tickets.board(db, AUGUST, team=None, impacts=("high",))["total"] == 0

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

    def test_the_table_is_the_longest_first_and_carries_the_impact(self, db: Session) -> None:
        ticket(db, "1" * 32, impact=1, status="closed", closed_at=IN_AUGUST + timedelta(hours=1))
        ticket(db, "2" * 32, impact=3, status="closed", closed_at=IN_AUGUST + timedelta(hours=9))
        ticket(db, "3" * 32, impact=2, status="closed", closed_at=IN_AUGUST + timedelta(hours=5))

        result = tickets.handling_duration(db, AUGUST, team=None, impacts=(), limit=2)

        assert keys(result["records"], "sys_id") == ["2" * 32, "3" * 32]
        assert keys(result["records"], "impact_label") == ["Low", "Normal"]
        assert result["records"][0]["duration_seconds"] == pytest.approx(9 * 3600)
        assert result["records"][0]["ended_at"] is not None

    def test_first_response_is_read_from_the_derived_row(self, db: Session) -> None:
        answered = ticket(db, "1" * 32, team=TEAM_A)
        waiting = ticket(db, "2" * 32, team=TEAM_A)
        ticket(db, "3" * 32, team=TEAM_A)
        db.add_all(
            [
                IncidentFirstResponse(
                    incident_sys_id=answered.sys_id,
                    first_response_at=IN_AUGUST + timedelta(minutes=30),
                    responder="agent",
                    checked_at=NEVER_AN_AXIS,
                ),
                # Looked at, and nobody has answered: a fact, and no duration.
                IncidentFirstResponse(
                    incident_sys_id=waiting.sys_id,
                    first_response_at=None,
                    checked_at=NEVER_AN_AXIS,
                ),
            ]
        )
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
        db.add(
            IncidentFirstResponse(
                incident_sys_id=early.sys_id,
                first_response_at=IN_AUGUST - timedelta(minutes=5),
                checked_at=NEVER_AN_AXIS,
            )
        )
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
        assert keys(result["stages"], "label") == ["נפתחה", "ממתין לפונה", "בטיפול", "נסגרה"]
        assert keys(result["stages"], "count") == [1, 1, 1, 2]

    def test_a_request_with_no_status_is_unclassified_and_the_native_state_is_ignored(
        self, db: Session
    ) -> None:
        request_item(db, "1" * 32, status=None)  # native state is 1 = Open on this row
        request_item(db, "2" * 32, status="mystery")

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
        assert total("normal") == 1
        # Both selected is no restriction, so the two unanswered requests are in it.
        assert total("urgent", "normal") == 4
        assert total() == 4

    def test_priority_and_urgency_never_make_a_request_urgent(self, db: Session) -> None:
        row = request_item(db, "1" * 32)
        row.priority = 1
        row.urgency = 1
        db.flush()

        assert request_items.board(db, AUGUST, team=None, impacts=("urgent",))["total"] == 0

    def test_projects_are_summed_and_the_biggest_come_first(self, db: Session) -> None:
        one = request_item(db, "1" * 32)
        two = request_item(db, "2" * 32)
        three = request_item(db, "3" * 32)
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

    def test_a_request_that_did_not_ask_for_the_resource_is_in_neither_view(
        self, db: Session
    ) -> None:
        asked = request_item(db, "1" * 32)
        other = request_item(db, "2" * 32)
        no_form = request_item(db, "3" * 32)
        zero = request_item(db, "4" * 32)
        request_item(db, "5" * 32)
        variables(db, asked, memory_gb=Decimal("512"))
        variables(db, other, cpu_vcpu=Decimal("64"))
        variables(db, no_form)
        variables(db, zero, memory_gb=Decimal("0"))
        del no_form

        result = request_items.resource(db, AUGUST, kind="memory", team=None, impacts=())

        assert keys(result["requests"], "sys_id") == ["1" * 32]
        assert result["unit"] == "GB"
        assert result["measured_count"] == 1
        assert result["population_count"] == 5

    def test_each_request_is_named_by_its_status(self, db: Session) -> None:
        row = request_item(db, "1" * 32, status="in_progress")
        variables(db, row, cpu_vcpu=Decimal("8"))

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert result["unit"] == "vCPU"
        assert result["requests"][0]["status_label"] == "בטיפול"
        assert result["requests"][0]["status_value"] == "in_progress"

    def test_a_request_with_a_status_the_page_does_not_know_still_appears_unlabelled(
        self, db: Session
    ) -> None:
        row = request_item(db, "1" * 32, status="mystery")
        variables(db, row, cpu_vcpu=Decimal("8"))

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert result["requests"][0]["status_label"] is None
        assert result["requests"][0]["status_value"] == "mystery"

    def test_a_request_with_no_project_is_one_bucket_of_its_own(self, db: Session) -> None:
        row = request_item(db, "1" * 32)
        variables(db, row, block_storage_tb=Decimal("3"), planned_date=date(2026, 9, 1))

        result = request_items.resource(db, AUGUST, kind="block_storage", team=None, impacts=())

        assert result["projects"][0]["project"] is None
        assert result["requests"][0]["planned_date"] == date(2026, 9, 1)

    def test_only_the_top_five_projects_are_drawn(self, db: Session) -> None:
        for index in range(7):
            row = request_item(db, f"{index}" * 32)
            variables(db, row, project=f"P{index}", cpu_vcpu=Decimal(index + 1))

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert [p["project"] for p in result["projects"]] == ["P6", "P5", "P4", "P3", "P2"]

    def test_a_resource_panel_follows_the_impact_filter(self, db: Session) -> None:
        urgent = request_item(db, "1" * 32)
        normal = request_item(db, "2" * 32)
        variables(db, urgent, urgent_production_issue=True, cpu_vcpu=Decimal("8"))
        variables(db, normal, urgent_production_issue=False, cpu_vcpu=Decimal("64"))

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=("urgent",))

        assert keys(result["requests"], "sys_id") == ["1" * 32]
        assert result["population_count"] == 1

    def test_ties_rank_deterministically(self, db: Session) -> None:
        for sys_id in ("c" * 32, "a" * 32, "b" * 32):
            row = request_item(db, sys_id)
            variables(db, row, cpu_vcpu=Decimal("8"))

        result = request_items.resource(db, AUGUST, kind="cpu", team=None, impacts=())

        assert keys(result["requests"], "sys_id") == ["a" * 32, "b" * 32, "c" * 32]


class TestProblems:
    def test_the_rail_has_two_stages_read_from_the_new_status(self, db: Session) -> None:
        problem(db, "1" * 32, status="investigating", state=106)
        problem(db, "2" * 32, status="investigating")
        problem(db, "3" * 32, status="resolved", state=101)
        problem(db, "4" * 32, status="resolved")
        problem(db, "5" * 32, status=None)
        problem(db, "6" * 32, status="mystery")

        result = problems.board(db, AUGUST, team=None)

        assert keys(result["stages"], "key") == ["investigating", "resolved"]
        assert keys(result["stages"], "label") == ["בתחקור", "נפתר"]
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
            ("1" * 32, TEAM_A, "network"),
            ("2" * 32, TEAM_A, "network"),
            ("3" * 32, TEAM_A, "storage"),
            ("4" * 32, TEAM_B, "database"),
        ):
            nature_of(db, problem(db, sys_id, team=team), label)

        result = problems.nature(db, AUGUST, team=None)

        by_team = {t["team_id"]: t for t in result["teams"]}
        assert by_team[TEAM_A]["total"] == 3
        assert [(n["key"], n["count"]) for n in by_team[TEAM_A]["natures"]] == [
            ("network", 2),
            ("storage", 1),
        ]
        assert keys(result["natures"], "key") == ["network", "storage", "database"]
        assert result["classified_count"] == 4

    def test_the_natures_come_in_the_vocabularys_order_with_their_hebrew_labels(
        self, db: Session
    ) -> None:
        for sys_id, label in (("1" * 32, "application"), ("2" * 32, "availability")):
            nature_of(db, problem(db, sys_id), label)

        result = problems.nature(db, AUGUST, team=None)

        assert keys(result["natures"], "key") == ["availability", "application"]
        assert keys(result["natures"], "label") == ["זמינות שירות", "תקלות יישום"]

    def test_a_problem_nobody_classified_is_not_filed_under_other(self, db: Session) -> None:
        nature_of(db, problem(db, "1" * 32), "network")
        problem(db, "2" * 32)
        nature_of(db, problem(db, "3" * 32), None, status="insufficient_evidence")
        nature_of(db, problem(db, "4" * 32), None, status="low_confidence")

        result = problems.nature(db, AUGUST, team=None)

        assert result["classified_count"] == 1
        assert result["unclassified_count"] == 3
        assert "other" not in keys(result["natures"], "key")

    def test_the_nature_covers_resolved_and_investigated_problems_alike(self, db: Session) -> None:
        nature_of(db, problem(db, "1" * 32, status="investigating"), "network")
        nature_of(db, problem(db, "2" * 32, status="resolved"), "network")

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
                label="network",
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
            nature_of(db, row, "network", status="low_confidence")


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

    def test_tickets_offer_no_urgent_level_because_the_instance_has_none(
        self, client: TestClient
    ) -> None:
        response = client.get(
            "/api/analytics/incidents/board", params={**self.RANGE, "impact": "urgent"}
        )

        assert response.status_code == 422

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
