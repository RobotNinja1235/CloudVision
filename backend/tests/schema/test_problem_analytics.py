"""Problem analytics, against real PostgreSQL.

A Problem is an internal fault or outage. It is not a customer ticket, and the
first thing these pin is that the two populations never touch.

The rest pin decisions that become invisible once a chart renders: which
timestamp decided membership, which field decides open from closed when the
source contradicts itself, what happens to a resolution that precedes its
opening, and - the one this phase exists to guarantee - that no quantity of
WhatsApp traffic can move a problem count.

Every one of those failure modes produces a *plausible* dashboard. A count
inflated by three correlated messages still draws a bar. A duration measured
from `sys_updated_on` still averages. A state remapped onto its nearest
neighbour still renders a tidy distribution. So the assertions are about
meaning, not shape.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import count as count_up

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.correlation import MessageRecordLink
from app.models.organization import Team
from app.models.servicenow import CmdbCiService, Incident, Problem, SysUserGroup
from app.models.sync import SourceRecord
from app.models.whatsapp import WhatsAppMessage
from app.schemas.time_range import TimeRange
from app.services.analytics import problem_activity
from app.services.whatsapp.source_key import encode

pytestmark = pytest.mark.integration

#: Within-second ordinals, so every fixture message gets a distinct
#: `source_key` even when several are placed at the same instant.
_ordinals = count_up()

TZ = "Asia/Jerusalem"
TEAM_A = "a" * 32
TEAM_B = "b" * 32
SERVICE_A = "c" * 32
SERVICE_B = "d" * 32

AUGUST = (datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))

#: Far from every range boundary these tests use, so a figure that mistakenly
#: read it would be visibly wrong rather than accidentally right.
NEVER_AN_AXIS = datetime(2026, 12, 31, tzinfo=UTC)

TRUNCATED = (
    "message_record_links",
    "whatsapp_messages",
    "source_records",
    "problem",
    "incident",
    "cmdb_ci_service",
    "sys_user_group",
    "teams",
)


def window(start: datetime, end: datetime, timezone: str = TZ) -> TimeRange:
    return TimeRange(start=start, end=end, timezone=timezone)


def august() -> TimeRange:
    return window(*AUGUST)


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    """Empty the tables these tests write, around every test."""

    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text(f"TRUNCATE {', '.join(TRUNCATED)} RESTART IDENTITY CASCADE")  # noqa: S608
            )

    empty()
    try:
        yield
    finally:
        empty()


def add_problem(
    db: Session,
    sys_id: str,
    *,
    opened_at: datetime | None = datetime(2026, 8, 10, tzinfo=UTC),
    resolved_at: datetime | None = None,
    state: int | None = 101,
    active: bool | None = True,
    team: str | None = TEAM_A,
    service: str | None = SERVICE_A,
    number: str | None = None,
    title: str = "outage",
    created_on: datetime | None = None,
) -> Problem:
    row = Problem(
        sys_id=sys_id,
        number=number or f"PRB{sys_id[:7]}",
        short_description=title,
        sys_updated_on=NEVER_AN_AXIS,
        sys_created_on=created_on,
        state=state,
        active=active,
        assignment_group=team,
        business_service=service,
        opened_at=opened_at,
        resolved_at=resolved_at,
    )
    db.add(row)
    db.flush()
    return row


def add_service(db: Session, sys_id: str, name: str) -> None:
    db.add(CmdbCiService(sys_id=sys_id, name=name, sys_updated_on=NEVER_AN_AXIS))
    db.flush()


def add_team(db: Session, key: str, name: str, group: str | None, *, active: bool = True) -> None:
    team = Team(team_key=key, display_name=name, servicenow_group_sys_id=group)
    team.active = active
    db.add(team)
    db.flush()


def add_source_group(db: Session, sys_id: str, name: str | None) -> None:
    """One row in the authoritative ServiceNow assignment-group mirror."""
    db.add(SysUserGroup(sys_id=sys_id, name=name, sys_updated_on=NEVER_AN_AXIS))
    db.flush()


def link_message(db: Session, problem: Problem, text_: str, *, status: str = "confirmed") -> int:
    """Correlate one new WhatsApp message with one problem, the real way.

    Through `source_records`, which is what `message_record_links` points at.
    A test that invented a direct problem-to-message table would prove nothing
    about the join the dashboard actually performs.
    """
    record = db.execute(
        text(
            "SELECT id FROM source_records WHERE source_name = 'servicenow' "
            "AND source_table = 'problem' AND source_record_id = :sys_id"
        ),
        {"sys_id": problem.sys_id},
    ).scalar_one_or_none()
    if record is None:
        row = SourceRecord(
            source_name="servicenow",
            source_table="problem",
            source_record_id=problem.sys_id,
            source_record_number=problem.number,
        )
        db.add(row)
        db.flush()
        record = row.id

    message = WhatsAppMessage(
        # One key per row: the ordinal is what keeps two messages in the same
        # second distinct, which is what the old `fp-{text}-{record}` did.
        source_key=encode(datetime(2026, 8, 10, 9, 0, tzinfo=UTC), next(_ordinals)),
        sender_raw="דנה",
        message_text=text_,
    )
    db.add(message)
    db.flush()
    db.add(
        MessageRecordLink(
            whatsapp_message_id=message.id,
            source_record_id=record,
            correlation_status=status,
        )
    )
    db.flush()
    return message.id


class TestTheSelectedPopulation:
    """One axis, and it is `opened_at`."""

    def test_membership_follows_opened_at_not_created_on(self, db: Session) -> None:
        add_problem(
            db,
            "1" * 32,
            opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            created_on=datetime(2026, 3, 1, tzinfo=UTC),
        )
        add_problem(
            db,
            "2" * 32,
            opened_at=datetime(2026, 3, 10, tzinfo=UTC),
            created_on=datetime(2026, 8, 5, tzinfo=UTC),
        )

        assert problem_activity.summary(db, august())["opened_count"] == 1

    def test_membership_ignores_the_sync_watermark(self, db: Session) -> None:
        """`sys_updated_on` moves whenever anything moves. It is not an axis."""
        add_problem(db, "1" * 32, opened_at=datetime(2026, 3, 10, tzinfo=UTC))

        assert problem_activity.summary(db, august())["opened_count"] == 0

    def test_the_boundary_is_half_open(self, db: Session) -> None:
        """The first instant belongs to the window; the last does not.

        Adjacent windows have to tile: a problem on the boundary must be
        counted once across the two months, not twice and not never.
        """
        add_problem(db, "1" * 32, opened_at=datetime(2026, 8, 1, tzinfo=UTC))
        add_problem(db, "2" * 32, opened_at=datetime(2026, 9, 1, tzinfo=UTC))

        august_count = problem_activity.summary(db, august())["opened_count"]
        september = window(datetime(2026, 9, 1, tzinfo=UTC), datetime(2026, 10, 1, tzinfo=UTC))
        assert august_count == 1
        assert problem_activity.summary(db, september)["opened_count"] == 1

    def test_a_problem_with_no_opening_is_in_no_window(self, db: Session) -> None:
        """Not counted, and not quietly given a date it does not have."""
        add_problem(db, "1" * 32, opened_at=None)

        assert problem_activity.summary(db, august())["opened_count"] == 0
        assert problem_activity.opened_by_state(db, august())[1] == 0

    def test_every_panel_counts_the_same_set(self, db: Session) -> None:
        """The property that lets two numbers on the page be compared."""
        add_problem(db, "1" * 32, opened_at=datetime(2026, 8, 10, tzinfo=UTC))
        add_problem(db, "2" * 32, opened_at=datetime(2026, 8, 20, tzinfo=UTC))
        add_problem(db, "3" * 32, opened_at=datetime(2026, 3, 20, tzinfo=UTC))

        opened = problem_activity.summary(db, august())["opened_count"]
        assert opened == 2
        assert problem_activity.opened_by_state(db, august())[1] == opened
        assert problem_activity.opened_by_team(db, august())[1] == opened
        assert problem_activity.opened_by_service(db, august())[1] == opened
        assert problem_activity.opened_trend(db, august())["opened_total"] == opened
        assert problem_activity.records(db, august())["total"] == opened

    def test_incidents_are_not_problems(self, db: Session) -> None:
        """The domain boundary, asserted rather than assumed.

        `incident` is a customer's ticket and `problem` is an internal fault.
        They are separate tables with separate state vocabularies, and a
        dashboard that counted both would answer a question nobody asked.
        """
        db.add(
            Incident(
                sys_id="9" * 32,
                number="INC0001",
                short_description="customer ticket",
                sys_updated_on=NEVER_AN_AXIS,
                state=2,
                active=True,
                opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            )
        )
        db.flush()

        assert problem_activity.summary(db, august())["opened_count"] == 0


class TestOpenAgainstClosed:
    """`active` decides; `state` describes; a disagreement is reported."""

    def test_the_split_reconciles_with_the_population(self, db: Session) -> None:
        add_problem(db, "1" * 32, active=True)
        add_problem(db, "2" * 32, active=False, state=107)
        add_problem(db, "3" * 32, active=None)

        data = problem_activity.summary(db, august())
        assert data["opened_count"] == 3
        assert data["still_open_count"] == 1
        assert data["closed_count"] == 1
        assert data["unknown_active_count"] == 1
        assert (
            data["still_open_count"] + data["closed_count"] + data["unknown_active_count"]
            == data["opened_count"]
        )

    def test_an_unknown_active_flag_is_neither_open_nor_closed(self, db: Session) -> None:
        """Counted separately rather than assigned to whichever looks better."""
        add_problem(db, "1" * 32, active=None)

        data = problem_activity.summary(db, august())
        assert (data["still_open_count"], data["closed_count"]) == (0, 0)
        assert data["unknown_active_count"] == 1

    def test_an_open_row_in_a_finished_state_is_counted_as_a_disagreement(
        self, db: Session
    ) -> None:
        """The real DEVELOPMENT case: `active` true, `state` Resolved.

        The row stays open, because `active` is the documented authority - and
        the contradiction is surfaced rather than smoothed away.
        """
        add_problem(db, "1" * 32, active=True, state=106)

        data = problem_activity.summary(db, august())
        assert data["still_open_count"] == 1
        assert data["state_disagreement_count"] == 1

    def test_a_closed_row_in_an_unfinished_state_is_counted_too(self, db: Session) -> None:
        """The other direction, which also occurs in DEVELOPMENT."""
        add_problem(db, "1" * 32, active=False, state=103)

        data = problem_activity.summary(db, august())
        assert data["closed_count"] == 1
        assert data["state_disagreement_count"] == 1

    def test_agreeing_rows_are_not_counted_as_disagreements(self, db: Session) -> None:
        add_problem(db, "1" * 32, active=True, state=101)
        add_problem(db, "2" * 32, active=False, state=107)
        # A NULL state cannot contradict anything; it says nothing to contradict.
        add_problem(db, "3" * 32, active=False, state=None)

        assert problem_activity.summary(db, august())["state_disagreement_count"] == 0


class TestStateLabels:
    """The instance's own choices, and honest silence beyond them."""

    def test_each_verified_state_gets_its_label_and_display_value(self) -> None:
        assert problem_activity.state_label(101) == ("חדש", "New")
        assert problem_activity.state_label(103) == ("ניתוח שורש", "Root Cause Analysis")
        assert problem_activity.state_label(107) == ("סגור", "Closed")

    def test_an_unknown_state_keeps_its_raw_value(self) -> None:
        """Shown as a number, never remapped onto a neighbour.

        A state the instance adds later must not be silently reported as
        something CloudVision does understand.
        """
        label, display = problem_activity.state_label(199)
        assert label == "מצב 199"
        assert display is None

    def test_a_missing_state_says_so(self) -> None:
        label, display = problem_activity.state_label(None)
        assert label == "מצב לא ידוע"
        assert display is None

    def test_an_unknown_state_still_counts(self, db: Session) -> None:
        """A chart that dropped it would under-report with no visible symptom."""
        add_problem(db, "1" * 32, state=199)

        states, total = problem_activity.opened_by_state(db, august())
        assert total == 1
        assert [(bucket["state"], bucket["label"]) for bucket in states] == [(199, "מצב 199")]

    def test_states_are_ordered_numerically_with_null_last(self, db: Session) -> None:
        add_problem(db, "1" * 32, state=107)
        add_problem(db, "2" * 32, state=None)
        add_problem(db, "3" * 32, state=101)

        states, _ = problem_activity.opened_by_state(db, august())
        assert [bucket["state"] for bucket in states] == [101, 107, None]
        assert [bucket["sort_order"] for bucket in states] == [0, 1, 2]


class TestResolutionDuration:
    """Measured from the two real endpoints, or not measured at all."""

    def test_the_average_uses_opened_and_resolved(self, db: Session) -> None:
        add_problem(
            db,
            "1" * 32,
            opened_at=datetime(2026, 8, 10, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 10, 2, tzinfo=UTC),
        )
        add_problem(
            db,
            "2" * 32,
            opened_at=datetime(2026, 8, 11, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 11, 4, tzinfo=UTC),
        )

        duration = problem_activity.summary(db, august())["resolution_duration"]
        assert duration.average_seconds == timedelta(hours=3).total_seconds()
        assert (duration.qualifying, duration.contributing) == (2, 2)

    def test_an_unresolved_problem_is_absent_rather_than_zero(self, db: Session) -> None:
        """A missing measurement is not a measurement of zero."""
        add_problem(db, "1" * 32, resolved_at=None)

        duration = problem_activity.summary(db, august())["resolution_duration"]
        assert duration.average_seconds is None
        assert (duration.qualifying, duration.contributing) == (0, 0)

    def test_a_resolution_before_its_opening_contributes_nothing(self, db: Session) -> None:
        """Invalid source data, excluded from the average and never negated.

        The problem stays in the population - it is a real outage - and the two
        counts differ, which is what makes the exclusion visible.
        """
        add_problem(
            db,
            "1" * 32,
            opened_at=datetime(2026, 8, 10, 5, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 10, 1, tzinfo=UTC),
        )
        add_problem(
            db,
            "2" * 32,
            opened_at=datetime(2026, 8, 11, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 11, 4, tzinfo=UTC),
        )

        data = problem_activity.summary(db, august())
        duration = data["resolution_duration"]
        assert data["opened_count"] == 2
        assert duration.average_seconds == timedelta(hours=4).total_seconds()
        assert (duration.qualifying, duration.contributing) == (2, 1)
        # The inverted pair is the one excluded, and only it.
        assert problem_activity.longest_resolution(db, august())["excluded_count"] == 1

    def test_an_instant_resolution_is_a_measured_zero(self, db: Session) -> None:
        """Equal timestamps are a duration of zero, not a missing measurement.

        The source says this problem was opened and resolved in the same
        second. Discarding it would drop a real row out of the ranking and
        bias the average upward by removing its smallest member.
        """
        moment = datetime(2026, 8, 10, tzinfo=UTC)
        add_problem(db, "1" * 32, opened_at=moment, resolved_at=moment)

        duration = problem_activity.summary(db, august())["resolution_duration"]
        assert duration.average_seconds == 0.0
        assert (duration.qualifying, duration.contributing) == (1, 1)

    def test_the_contract_example_averages_zero_with_two_hours(self, db: Session) -> None:
        """The worked example from the Phase 16.1 contract, asserted exactly.

        Durations of 0, 7200 and one inverted pair: two contribute, the invalid
        one does not, and the average is their mean rather than the mean of
        whichever ones survived a filter.
        """
        moment = datetime(2026, 8, 10, tzinfo=UTC)
        add_problem(db, "1" * 32, opened_at=moment, resolved_at=moment)
        add_problem(db, "2" * 32, opened_at=moment, resolved_at=moment + timedelta(hours=2))
        add_problem(db, "3" * 32, opened_at=moment, resolved_at=moment - timedelta(seconds=1))

        duration = problem_activity.summary(db, august())["resolution_duration"]
        assert duration.contributing == 2
        assert duration.average_seconds == 3600.0
        assert duration.qualifying == 3

    def test_a_zero_duration_is_ranked_rather_than_excluded(self, db: Session) -> None:
        """It is the fastest resolution, not an absent one."""
        moment = datetime(2026, 8, 10, tzinfo=UTC)
        add_problem(db, "1" * 32, opened_at=moment, resolved_at=moment)
        add_problem(db, "2" * 32, opened_at=moment, resolved_at=moment + timedelta(hours=2))

        data = problem_activity.longest_resolution(db, august())
        assert [record["resolution_seconds"] for record in data["problems"]] == [7200.0, 0.0]
        assert data["excluded_count"] == 0

    def test_a_zero_duration_reaches_the_detail_as_zero(self, db: Session) -> None:
        moment = datetime(2026, 8, 10, tzinfo=UTC)
        add_problem(db, "1" * 32, opened_at=moment, resolved_at=moment)

        detail = problem_activity.detail(db, "1" * 32)
        assert detail is not None
        assert detail["resolution_seconds"] == 0.0

    def test_an_unmeasurable_problem_is_still_absent_rather_than_zero(self, db: Session) -> None:
        """The other half of the rule: unavailable must not become zero."""
        add_problem(db, "1" * 32, resolved_at=None)

        detail = problem_activity.detail(db, "1" * 32)
        assert detail is not None
        assert detail["resolution_seconds"] is None

    def test_the_ranking_never_substitutes_the_watermark(self, db: Session) -> None:
        """`sys_updated_on` is set far in the future on every fixture row.

        A ranking that fell back to it would return this problem with an
        enormous duration instead of excluding it.
        """
        add_problem(db, "1" * 32, resolved_at=None)

        data = problem_activity.longest_resolution(db, august())
        assert data["problems"] == []
        assert data["excluded_count"] == 1

    def test_the_ranking_is_longest_first_and_deterministic(self, db: Session) -> None:
        opened = datetime(2026, 8, 10, tzinfo=UTC)
        add_problem(db, "1" * 32, opened_at=opened, resolved_at=opened + timedelta(hours=1))
        add_problem(db, "2" * 32, opened_at=opened, resolved_at=opened + timedelta(hours=9))
        add_problem(db, "3" * 32, opened_at=opened, resolved_at=opened + timedelta(hours=5))

        data = problem_activity.longest_resolution(db, august())
        assert [record["number"] for record in data["problems"]] == [
            "PRB2222222",
            "PRB3333333",
            "PRB1111111",
        ]
        assert data["problems"][0]["resolution_seconds"] == timedelta(hours=9).total_seconds()

    def test_the_ranking_stays_inside_the_selected_population(self, db: Session) -> None:
        """Opened in the window, not merely resolved in it."""
        add_problem(
            db,
            "1" * 32,
            opened_at=datetime(2026, 3, 1, tzinfo=UTC),
            resolved_at=datetime(2026, 8, 15, tzinfo=UTC),
        )

        assert problem_activity.longest_resolution(db, august())["problems"] == []


class TestOpenAge:
    """One instant for the whole ranking."""

    def test_age_is_measured_from_one_capture(self, db: Session) -> None:
        """Every row's age comes from the same reading of the clock.

        Rows opened at the same moment must therefore report the same age. Read
        per row, they would differ by however long the query took - a small
        difference, and a wrong one that grows with the size of the list.
        """
        opened = datetime.now(UTC) - timedelta(days=3)
        for seed in "123":
            add_problem(db, seed * 32, opened_at=opened, active=True)

        data = problem_activity.longest_open(db)
        ages = {record["age_seconds"] for record in data["problems"]}
        assert len(ages) == 1

    def test_only_open_problems_are_ranked(self, db: Session) -> None:
        add_problem(db, "1" * 32, opened_at=datetime(2024, 1, 1, tzinfo=UTC), active=False)
        add_problem(db, "2" * 32, opened_at=datetime(2025, 1, 1, tzinfo=UTC), active=True)

        data = problem_activity.longest_open(db)
        assert [record["number"] for record in data["problems"]] == ["PRB2222222"]

    def test_the_snapshot_ignores_any_range(self, db: Session) -> None:
        """It takes none. A problem from 2024 is still open now.

        This is the property the two-section split exists to protect: a
        snapshot that quietly followed the date filter would be
        indistinguishable from a range metric.
        """
        add_problem(db, "1" * 32, opened_at=datetime(2024, 2, 6, tzinfo=UTC), active=True)

        assert problem_activity.summary(db, august())["opened_count"] == 0
        assert len(problem_activity.longest_open(db)["problems"]) == 1

    def test_a_future_opening_is_excluded_and_counted(self, db: Session) -> None:
        """Clamping a negative age to zero would present a fault as a new outage."""
        add_problem(db, "1" * 32, opened_at=datetime.now(UTC) + timedelta(days=2), active=True)

        data = problem_activity.longest_open(db)
        assert data["problems"] == []
        assert data["invalid_future_opened_at_count"] == 1

    def test_a_missing_opening_is_excluded_and_counted(self, db: Session) -> None:
        add_problem(db, "1" * 32, opened_at=None, active=True)

        data = problem_activity.longest_open(db)
        assert data["problems"] == []
        assert data["missing_opened_at_count"] == 1

    def test_the_ranking_is_stable_between_identical_requests(self, db: Session) -> None:
        opened = datetime(2025, 5, 5, tzinfo=UTC)
        for seed in "12345":
            add_problem(db, seed * 32, opened_at=opened, active=True)

        first = [r["sys_id"] for r in problem_activity.longest_open(db, limit=3)["problems"]]
        second = [r["sys_id"] for r in problem_activity.longest_open(db, limit=3)["problems"]]
        assert first == second

    def test_the_limit_is_bounded(self, db: Session) -> None:
        """A list, not an export.

        Populated past the cap on purpose. An earlier version inserted six rows
        and asserted the result was at most fifty, which passes just as happily
        with no cap at all - the assertion could not tell a bounded list from
        an unbounded one because the data never reached the bound.
        """
        wanted = problem_activity.MAX_RECORD_LIMIT + 15
        for index in range(wanted):
            add_problem(
                db,
                f"{index:032x}",
                opened_at=datetime(2025, 1, 1, tzinfo=UTC) + timedelta(minutes=index),
            )

        data = problem_activity.longest_open(db, limit=10_000)
        assert len(data["problems"]) == problem_activity.MAX_RECORD_LIMIT
        # And the cap is the service's, not the caller's: asking for more than
        # the maximum returns the maximum rather than the request.
        assert wanted > problem_activity.MAX_RECORD_LIMIT

    def test_the_record_list_is_bounded_too(self, db: Session) -> None:
        wanted = problem_activity.MAX_RECORD_LIMIT + 15
        for index in range(wanted):
            add_problem(db, f"{index:032x}")

        data = problem_activity.records(db, august(), limit=10_000)
        assert len(data["problems"]) == problem_activity.MAX_RECORD_LIMIT
        # The total still describes the whole population behind the cap.
        assert data["total"] == wanted


class TestTeamResolution:
    """Grouped by identity, named afterwards, never invented."""

    def test_a_mapped_group_gets_its_display_name(self, db: Session) -> None:
        add_team(db, "storage", "צוות אחסון", TEAM_A)
        add_problem(db, "1" * 32, team=TEAM_A)

        teams, _ = problem_activity.opened_by_team(db, august())
        assert teams[0]["team_name"] == "צוות אחסון"
        assert teams[0]["mapping_status"] == "mapped"

    def test_an_unmapped_group_keeps_its_identity_and_gains_no_name(self, db: Session) -> None:
        """The DEVELOPMENT case: real owners CloudVision cannot yet name.

        Dropping them would under-report exactly the teams that own the most
        faults; naming them from a sys_id would be an invention.
        """
        add_problem(db, "1" * 32, team=TEAM_B)

        teams, total = problem_activity.opened_by_team(db, august())
        assert total == 1
        assert teams[0]["team_id"] == TEAM_B
        assert teams[0]["team_name"] is None
        assert teams[0]["mapping_status"] == "unmapped"

    def test_two_teams_claiming_one_group_is_ambiguous_and_unnamed(self, db: Session) -> None:
        add_team(db, "one", "צוות א", TEAM_A)
        add_team(db, "two", "צוות ב", TEAM_A)
        add_problem(db, "1" * 32, team=TEAM_A)

        teams, total = problem_activity.opened_by_team(db, august())
        assert total == 1, "a duplicate mapping must not multiply the count"
        assert teams[0]["mapping_status"] == "ambiguous"
        assert teams[0]["team_name"] is None

    def test_an_unassigned_problem_is_not_a_mapping_failure(self, db: Session) -> None:
        add_problem(db, "1" * 32, team=None)

        teams, _ = problem_activity.opened_by_team(db, august())
        assert teams[0]["mapping_status"] == "none"
        assert teams[0]["team_id"] is None

    def test_a_duplicate_mapping_cannot_duplicate_a_ranked_row(self, db: Session) -> None:
        add_team(db, "one", "צוות א", TEAM_A)
        add_team(db, "two", "צוות ב", TEAM_A)
        add_problem(db, "1" * 32, team=TEAM_A, opened_at=datetime(2025, 1, 1, tzinfo=UTC))

        data = problem_activity.longest_open(db)
        assert len(data["problems"]) == 1
        assert data["problems"][0]["mapping_status"] == "ambiguous"

    def test_ranking_is_by_count_descending(self, db: Session) -> None:
        add_problem(db, "1" * 32, team=TEAM_A)
        add_problem(db, "2" * 32, team=TEAM_B)
        add_problem(db, "3" * 32, team=TEAM_B)

        teams, _ = problem_activity.opened_by_team(db, august())
        assert [bucket["count"] for bucket in teams] == [2, 1]
        assert teams[0]["team_id"] == TEAM_B


class TestAuthoritativeGroupNames:
    """Phase 17.1: a group ServiceNow can name is no longer "unmapped".

    Every assertion here fails against the pre-17.1 resolver, which read
    ``teams`` alone. With ``teams`` empty - the live state - that resolver
    called *every* owning group unmapped, so eight distinct teams on this page
    rendered as the same sentence with different identities appended.
    """

    def test_a_group_in_the_source_mirror_is_named_without_any_local_team(
        self, db: Session
    ) -> None:
        add_source_group(db, TEAM_A, "Network")
        add_problem(db, "1" * 32, team=TEAM_A)

        teams, _ = problem_activity.opened_by_team(db, august())
        assert teams[0]["team_name"] == "Network"
        assert teams[0]["mapping_status"] == "mapped"

    def test_a_local_team_still_outranks_the_source_name(self, db: Session) -> None:
        """A curated local decision is a decision; the mirror is the fallback."""
        add_team(db, "storage", "צוות אחסון", TEAM_A)
        add_source_group(db, TEAM_A, "Storage")
        add_problem(db, "1" * 32, team=TEAM_A)

        teams, _ = problem_activity.opened_by_team(db, august())
        assert teams[0]["team_name"] == "צוות אחסון"

    def test_a_local_conflict_is_not_silently_resolved_by_the_source(self, db: Session) -> None:
        """Ambiguity is a local data problem, and the symptom must survive.

        Falling through to ServiceNow's name here would produce a confident,
        correct-looking label and remove the only sign that two local rows
        disagree - so the conflict would never get fixed.
        """
        add_team(db, "one", "צוות א", TEAM_A)
        add_team(db, "two", "צוות ב", TEAM_A)
        add_source_group(db, TEAM_A, "Network")
        add_problem(db, "1" * 32, team=TEAM_A)

        teams, _ = problem_activity.opened_by_team(db, august())
        assert teams[0]["mapping_status"] == "ambiguous"
        assert teams[0]["team_name"] is None

    def test_a_group_absent_from_both_sources_stays_unmapped(self, db: Session) -> None:
        add_source_group(db, TEAM_A, "Network")
        add_problem(db, "1" * 32, team=TEAM_B)

        teams, _ = problem_activity.opened_by_team(db, august())
        assert teams[0]["team_id"] == TEAM_B
        assert teams[0]["team_name"] is None
        assert teams[0]["mapping_status"] == "unmapped"

    def test_a_blank_source_name_is_not_a_name(self, db: Session) -> None:
        """An empty label renders as a rendering bug; unresolved is the truth."""
        add_source_group(db, TEAM_A, "   ")
        add_problem(db, "1" * 32, team=TEAM_A)

        teams, _ = problem_activity.opened_by_team(db, august())
        assert teams[0]["team_name"] is None
        assert teams[0]["mapping_status"] == "unmapped"

    def test_naming_a_group_does_not_change_any_count(self, db: Session) -> None:
        """Label resolution is presentation; the aggregate is decided before it."""
        add_problem(db, "1" * 32, team=TEAM_A)
        add_problem(db, "2" * 32, team=TEAM_A)
        before, before_total = problem_activity.opened_by_team(db, august())

        add_source_group(db, TEAM_A, "Network")
        after, after_total = problem_activity.opened_by_team(db, august())

        assert before_total == after_total == 2
        assert [b["count"] for b in before] == [b["count"] for b in after] == [2]
        assert before[0]["team_id"] == after[0]["team_id"] == TEAM_A

    def test_two_unresolved_groups_remain_two_distinct_buckets(self, db: Session) -> None:
        """The property that made the old labels survivable, kept intact."""
        add_problem(db, "1" * 32, team=TEAM_A)
        add_problem(db, "2" * 32, team=TEAM_B)

        teams, _ = problem_activity.opened_by_team(db, august())
        assert {bucket["team_id"] for bucket in teams} == {TEAM_A, TEAM_B}
        assert all(bucket["mapping_status"] == "unmapped" for bucket in teams)

    def test_null_is_still_not_unresolved(self, db: Session) -> None:
        add_source_group(db, TEAM_A, "Network")
        add_problem(db, "1" * 32, team=None)

        teams, _ = problem_activity.opened_by_team(db, august())
        assert teams[0]["mapping_status"] == "none"
        assert teams[0]["team_id"] is None

    def test_resolution_is_batched_rather_than_one_query_per_group(self, db: Session) -> None:
        """No N+1: the cost of naming must not scale with the number of teams.

        Counted rather than asserted structurally, because "it looks batched"
        is exactly what a per-row lookup inside a comprehension also looks like.
        """
        from sqlalchemy import event

        for index in range(12):
            group = f"{index:x}" + "e" * 31
            add_source_group(db, group, f"Team {index}")
            add_problem(db, f"{index:x}" + "1" * 31, team=group)
        db.commit()

        statements: list[str] = []

        def record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
            statements.append(statement)

        bind = db.get_bind()
        event.listen(bind, "before_cursor_execute", record)
        try:
            teams, _ = problem_activity.opened_by_team(db, august())
        finally:
            event.remove(bind, "before_cursor_execute", record)

        assert len(teams) == 12
        assert all(bucket["mapping_status"] == "mapped" for bucket in teams)
        group_reads = [s for s in statements if "sys_user_group" in s]
        assert len(group_reads) == 1, (
            f"expected one batched group read, got {len(group_reads)}: {group_reads}"
        )


class TestServiceResolution:
    """Names come from the catalogue, which CloudVision reads and never writes."""

    def test_a_known_service_is_named_from_cmdb_ci_service(self, db: Session) -> None:
        add_service(db, SERVICE_A, "PostgreSQL")
        add_problem(db, "1" * 32, service=SERVICE_A)

        services, _ = problem_activity.opened_by_service(db, august())
        assert services[0]["service_name"] == "PostgreSQL"
        assert services[0]["mapping_status"] == "mapped"

    def test_a_service_the_catalogue_lacks_keeps_its_identity(self, db: Session) -> None:
        add_problem(db, "1" * 32, service=SERVICE_B)

        services, total = problem_activity.opened_by_service(db, august())
        assert total == 1
        assert services[0]["service_id"] == SERVICE_B
        assert services[0]["service_name"] is None
        assert services[0]["mapping_status"] == "unmapped"

    def test_a_problem_naming_no_service_is_its_own_bucket(self, db: Session) -> None:
        add_problem(db, "1" * 32, service=None)

        services, _ = problem_activity.opened_by_service(db, august())
        assert services[0]["service_id"] is None
        assert services[0]["mapping_status"] == "none"

    def test_the_catalogue_join_cannot_change_a_count(self, db: Session) -> None:
        add_service(db, SERVICE_A, "OpenShift")
        add_problem(db, "1" * 32, service=SERVICE_A)
        add_problem(db, "2" * 32, service=SERVICE_A)

        services, total = problem_activity.opened_by_service(db, august())
        assert total == 2
        assert services[0]["count"] == 2


class TestTrend:
    """Bucketed by the shared rule, with the quiet periods visible."""

    def test_a_short_range_buckets_daily(self, db: Session) -> None:
        add_problem(db, "1" * 32, opened_at=datetime(2026, 8, 10, 9, tzinfo=UTC))

        data = problem_activity.opened_trend(db, august())
        assert data["bucket"] == "day"
        assert data["opened_total"] == 1

    def test_a_long_range_buckets_more_coarsely(self, db: Session) -> None:
        year = window(datetime(2026, 1, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
        add_problem(db, "1" * 32, opened_at=datetime(2026, 8, 10, tzinfo=UTC))

        assert problem_activity.opened_trend(db, year)["bucket"] == "month"

    def test_an_empty_bucket_is_a_zero_rather_than_a_gap(self, db: Session) -> None:
        """A quiet day is a real answer; a missing point is a chart that lies.

        The window is aligned to local midnights, which is the shape the
        frontend's presets produce, so "August" is exactly its 31 days rather
        than 31 days and the three-hour tail of a UTC-aligned boundary.
        """
        local_august = window(
            datetime(2026, 7, 31, 21, tzinfo=UTC), datetime(2026, 8, 31, 21, tzinfo=UTC)
        )
        add_problem(db, "1" * 32, opened_at=datetime(2026, 8, 10, 9, tzinfo=UTC))

        points = problem_activity.opened_trend(db, local_august)["points"]
        assert len(points) == 31
        assert sum(point["opened"] for point in points) == 1
        assert any(point["opened"] == 0 for point in points)

    def test_buckets_are_computed_in_the_requested_zone(self, db: Session) -> None:
        """22:30 UTC on 9 August is already the 10th in Jerusalem.

        Bucketing in UTC would put several hours of every local evening into the
        wrong day, and the bars would disagree with the filter that made them.
        """
        add_problem(db, "1" * 32, opened_at=datetime(2026, 8, 9, 22, 30, tzinfo=UTC))

        points = problem_activity.opened_trend(db, august())["points"]
        landed = [point["bucket_start"] for point in points if point["opened"]]
        assert landed == ["2026-08-10T00:00:00+03:00"]


class TestDrillDown:
    """Every chart value has a list of records behind it."""

    def test_a_state_filter_returns_that_bar(self, db: Session) -> None:
        add_problem(db, "1" * 32, state=101)
        add_problem(db, "2" * 32, state=107, active=False)

        data = problem_activity.records(db, august(), state=problem_activity.only(107))
        assert data["total"] == 1
        assert [record["number"] for record in data["problems"]] == ["PRB2222222"]

    def test_a_team_filter_matches_the_team_bar(self, db: Session) -> None:
        add_problem(db, "1" * 32, team=TEAM_A)
        add_problem(db, "2" * 32, team=TEAM_B)

        teams, _ = problem_activity.opened_by_team(db, august())
        bar = next(bucket for bucket in teams if bucket["team_id"] == TEAM_A)
        assert (
            problem_activity.records(db, august(), team=problem_activity.only(TEAM_A))["total"]
            == bar["count"]
        )

    def test_a_service_filter_matches_the_service_bar(self, db: Session) -> None:
        add_problem(db, "1" * 32, service=SERVICE_A)
        add_problem(db, "2" * 32, service=SERVICE_A)
        add_problem(db, "3" * 32, service=SERVICE_B)

        services, _ = problem_activity.opened_by_service(db, august())
        bar = next(bucket for bucket in services if bucket["service_id"] == SERVICE_A)
        assert (
            problem_activity.records(db, august(), service=problem_activity.only(SERVICE_A))[
                "total"
            ]
            == bar["count"]
        )

    def test_the_drill_down_obeys_the_range(self, db: Session) -> None:
        add_problem(db, "1" * 32, opened_at=datetime(2026, 3, 1, tzinfo=UTC), state=101)

        assert (
            problem_activity.records(db, august(), state=problem_activity.only(101))["total"] == 0
        )

    def test_the_total_survives_the_cap(self, db: Session) -> None:
        """The cap is visible rather than misleading."""
        for seed in "123456":
            add_problem(db, seed * 32)

        data = problem_activity.records(db, august(), limit=2)
        assert len(data["problems"]) == 2
        assert data["total"] == 6


class TestWhatsAppEnrichment:
    """Evidence under a problem, and never a second problem."""

    def test_three_messages_leave_every_count_at_one(self, db: Session) -> None:
        """The whole anti-double-counting guarantee, stated as one test."""
        problem = add_problem(db, "1" * 32)
        for text_ in ("ראשונה", "שנייה", "שלישית"):
            link_message(db, problem, text_)

        assert problem_activity.summary(db, august())["opened_count"] == 1
        assert problem_activity.opened_by_state(db, august())[1] == 1
        assert problem_activity.opened_by_team(db, august())[1] == 1
        assert problem_activity.opened_by_service(db, august())[1] == 1
        assert problem_activity.opened_trend(db, august())["opened_total"] == 1
        assert problem_activity.records(db, august())["total"] == 1
        assert len(problem_activity.records(db, august())["problems"]) == 1

    def test_the_detail_carries_every_message_once(self, db: Session) -> None:
        problem = add_problem(db, "1" * 32)
        for text_ in ("ראשונה", "שנייה", "שלישית"):
            link_message(db, problem, text_)

        detail = problem_activity.detail(db, problem.sys_id)
        assert detail is not None
        assert [message["text"] for message in detail["messages"]] == [
            "ראשונה",
            "שנייה",
            "שלישית",
        ]

    def test_messages_belong_to_their_own_problem(self, db: Session) -> None:
        first = add_problem(db, "1" * 32)
        second = add_problem(db, "2" * 32)
        link_message(db, first, "של הראשונה")
        link_message(db, second, "של השנייה")

        assert [m["text"] for m in problem_activity.correlated_messages(db, first.sys_id)] == [
            "של הראשונה"
        ]
        assert [m["text"] for m in problem_activity.correlated_messages(db, second.sys_id)] == [
            "של השנייה"
        ]

    def test_a_rejected_link_is_not_shown_as_context(self, db: Session) -> None:
        """A reviewer's "these are unrelated" must not appear as a "yes"."""
        problem = add_problem(db, "1" * 32)
        link_message(db, problem, "מאושרת", status="confirmed")
        link_message(db, problem, "נדחתה", status="rejected")

        texts = [m["text"] for m in problem_activity.correlated_messages(db, problem.sys_id)]
        assert texts == ["מאושרת"]

    def test_a_problem_with_no_messages_is_still_a_problem(self, db: Session) -> None:
        """The DEVELOPMENT case: nothing is correlated yet, and the page works."""
        add_problem(db, "1" * 32)

        detail = problem_activity.detail(db, "1" * 32)
        assert detail is not None
        assert detail["messages"] == []
        assert problem_activity.summary(db, august())["opened_count"] == 1

    def test_a_message_cannot_create_a_problem(self, db: Session) -> None:
        """A message correlated to nothing that exists adds no row anywhere."""
        message = WhatsAppMessage(
            source_key=encode(datetime(2026, 8, 10, tzinfo=UTC), next(_ordinals)),
            sender_raw="דנה",
            message_text="יש תקלה",
        )
        db.add(message)
        db.flush()

        assert problem_activity.summary(db, august())["opened_count"] == 0
        assert problem_activity.records(db, august())["total"] == 0


class TestDetail:
    """One record, with what an operator needs to understand it."""

    def test_the_record_carries_its_source_fields(self, db: Session) -> None:
        add_service(db, SERVICE_A, "Kafka")
        add_team(db, "data", "צוות דאטה", TEAM_A)
        add_problem(
            db,
            "1" * 32,
            title="Consumer Lag",
            state=103,
            active=True,
            opened_at=datetime(2026, 8, 10, tzinfo=UTC),
        )

        detail = problem_activity.detail(db, "1" * 32)
        assert detail is not None
        assert detail["short_description"] == "Consumer Lag"
        assert detail["state"] == 103
        assert detail["state_label"] == "ניתוח שורש"
        assert detail["state_display_value"] == "Root Cause Analysis"
        assert detail["active"] is True
        assert detail["team_name"] == "צוות דאטה"
        assert detail["service_name"] == "Kafka"

    def test_both_state_and_active_are_returned_raw(self, db: Session) -> None:
        """Where they disagree the reader sees both, not a reconciliation."""
        add_problem(db, "1" * 32, state=106, active=True)

        detail = problem_activity.detail(db, "1" * 32)
        assert detail is not None
        assert (detail["state"], detail["active"]) == (106, True)

    def test_an_unmirrored_problem_is_absent_rather_than_empty(self, db: Session) -> None:
        """None, so the caller answers 404 instead of a record of nulls."""
        assert problem_activity.detail(db, "f" * 32) is None


class TestNullBucketParity:
    """CV-16-001: a NULL bar and the list behind it must agree.

    The defect this closes was invisible in every individual number. The chart
    grouped NULL into its own bucket and reported it truthfully; the drill-down
    expressed "no team" by omitting the team filter, which asks for everything.
    Both looked right, and together they said 7 and 33.

    The population below is the one the contract specifies: every combination
    of set and unset across the three nullable dimensions.
    """

    def populate(self, db: Session) -> None:
        add_service(db, SERVICE_A, "PostgreSQL")
        add_problem(db, "a" * 32, team=None, service=None, state=None)
        add_problem(db, "b" * 32, team=TEAM_A, service=SERVICE_A, state=101)
        add_problem(db, "c" * 32, team=TEAM_A, service=None, state=101)
        add_problem(db, "d" * 32, team=None, service=SERVICE_A, state=102)

    def test_the_null_team_bar_and_its_list_agree(self, db: Session) -> None:
        self.populate(db)

        teams, _ = problem_activity.opened_by_team(db, august())
        bar = next(bucket for bucket in teams if bucket["team_id"] is None)
        drilled = problem_activity.records(db, august(), team=problem_activity.NULL_BUCKET)

        assert bar["count"] == 2
        assert drilled["total"] == bar["count"]

    def test_the_null_service_bar_and_its_list_agree(self, db: Session) -> None:
        self.populate(db)

        services, _ = problem_activity.opened_by_service(db, august())
        bar = next(bucket for bucket in services if bucket["service_id"] is None)
        drilled = problem_activity.records(db, august(), service=problem_activity.NULL_BUCKET)

        assert bar["count"] == 2
        assert drilled["total"] == bar["count"]

    def test_the_null_state_bar_and_its_list_agree(self, db: Session) -> None:
        self.populate(db)

        states, _ = problem_activity.opened_by_state(db, august())
        bar = next(bucket for bucket in states if bucket["state"] is None)
        drilled = problem_activity.records(db, august(), state=problem_activity.NULL_BUCKET)

        assert bar["count"] == 1
        assert drilled["total"] == bar["count"]

    def test_the_non_null_bars_still_agree(self, db: Session) -> None:
        self.populate(db)

        teams, _ = problem_activity.opened_by_team(db, august())
        services, _ = problem_activity.opened_by_service(db, august())
        states, _ = problem_activity.opened_by_state(db, august())

        team_bar = next(bucket for bucket in teams if bucket["team_id"] == TEAM_A)
        service_bar = next(bucket for bucket in services if bucket["service_id"] == SERVICE_A)
        state_bar = next(bucket for bucket in states if bucket["state"] == 101)

        assert (
            problem_activity.records(db, august(), team=problem_activity.only(TEAM_A))["total"]
            == team_bar["count"]
            == 2
        )
        assert (
            problem_activity.records(db, august(), service=problem_activity.only(SERVICE_A))[
                "total"
            ]
            == service_bar["count"]
            == 2
        )
        assert (
            problem_activity.records(db, august(), state=problem_activity.only(101))["total"]
            == state_bar["count"]
            == 2
        )

    def test_no_filter_returns_the_whole_population(self, db: Session) -> None:
        """The third state, and the one the NULL bucket used to collapse into."""
        self.populate(db)

        assert problem_activity.records(db, august())["total"] == 4

    def test_the_three_states_are_three_different_answers(self, db: Session) -> None:
        """Stated as one assertion, because the bug was that two of them were equal."""
        self.populate(db)

        unfiltered = problem_activity.records(db, august())["total"]
        null_bucket = problem_activity.records(db, august(), team=problem_activity.NULL_BUCKET)[
            "total"
        ]
        one_value = problem_activity.records(db, august(), team=problem_activity.only(TEAM_A))[
            "total"
        ]

        assert (unfiltered, null_bucket, one_value) == (4, 2, 2)
        assert null_bucket != unfiltered, "the NULL bucket collapsed into no-filter again"

    def test_a_null_bucket_is_not_an_equality_against_null(self, db: Session) -> None:
        """`= NULL` is never true in SQL, so it would return an empty list.

        An empty list reads as a quiet period rather than as a broken filter,
        which is why this is asserted rather than assumed.
        """
        self.populate(db)

        drilled = problem_activity.records(db, august(), team=problem_activity.NULL_BUCKET)
        assert drilled["problems"], "the NULL bucket returned no rows at all"
        assert all(record["team_id"] is None for record in drilled["problems"])

    def test_dimensions_combine(self, db: Session) -> None:
        """A null team and a named service is a different question from either."""
        self.populate(db)

        both = problem_activity.records(
            db,
            august(),
            team=problem_activity.NULL_BUCKET,
            service=problem_activity.only(SERVICE_A),
        )
        assert both["total"] == 1
