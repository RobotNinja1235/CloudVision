"""Which Changes belong to the Big Project, against real PostgreSQL.

Executed rather than inspected. The rules that matter here - one row per
Change however many fields and aliases match, a wildcard character staying
literal, a cancelled activity surviving - are properties of the SQL the query
builder emits, and a test that read the statement as a string would pass for a
query PostgreSQL rejects.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.servicenow import ChangeRequest
from app.services.big_project import membership
from app.services.search.builders import build_change_document

pytestmark = pytest.mark.integration

TERMS = ("Big Project",)

#: Lifecycle values, named rather than repeated as bare integers.
U_STATE_OPEN = -5
U_STATE_CLOSED = 3
U_STATE_CANCELED = 4


def change(
    seed: str,
    *,
    short: str | None = "routine work",
    description: str | None = None,
    team: str | None = "Data",
    service: str | None = "PostgreSQL",
    u_state: int = U_STATE_CLOSED,
    start: datetime | None = None,
) -> ChangeRequest:
    return ChangeRequest(
        sys_id=seed * 32,
        number=f"CHG{seed * 7}",
        short_description=short,
        description=description,
        sys_created_on=datetime(2026, 6, 1, tzinfo=UTC),
        sys_updated_on=datetime(2026, 6, 2, tzinfo=UTC),
        u_state=u_state,
        u_type=0,
        assignment_group=team,
        business_service=service,
        start_date=start if start is not None else datetime(2026, 6, 10, 9, tzinfo=UTC),
        end_date=datetime(2026, 6, 10, 17, tzinfo=UTC),
        u_duration=timedelta(hours=8),
        db_duration=timedelta(hours=8),
    )


def populate(db: Session, rows: list[ChangeRequest]) -> None:
    db.execute(text("DELETE FROM change_request"))
    db.add_all(rows)
    db.flush()


class TestWhichFieldsQualifyAChange:
    def test_a_term_in_the_short_description_qualifies(self, db: Session) -> None:
        populate(db, [change("1", short="Big Project migration wave 1")])

        activities, total = membership.list_activities(db, TERMS)

        assert total == 1
        assert activities[0].number == "CHG1111111"

    def test_a_term_in_the_description_qualifies(self, db: Session) -> None:
        populate(db, [change("2", short="wave 2", description="Part of the Big Project")])

        _, total = membership.list_activities(db, TERMS)

        assert total == 1

    def test_a_change_mentioning_nothing_does_not_qualify(self, db: Session) -> None:
        populate(db, [change("3", short="Certificate renewal", description="Routine")])

        activities, total = membership.list_activities(db, TERMS)

        assert (activities, total) == ([], 0)

    def test_the_declared_fields_are_the_ones_phase_10_puts_in_the_document(
        self, db: Session
    ) -> None:
        """The anti-drift guard between Phase 17's SQL and Phase 10's document.

        Two hand-written lists would agree on the day they were written. This
        asserts the agreement instead: whatever `CHANGE_TERM_FIELDS` names must
        actually be embedded by the accepted Change document builder, so a
        field added to one and not the other fails here.
        """
        row = change("4", short="SENTINEL-SHORT", description="SENTINEL-DESCRIPTION")
        document = build_change_document(row)

        for field in membership.CHANGE_TERM_FIELDS:
            value = getattr(row, field)
            assert value in document.text, f"{field} is not in the Phase 10 Change document"

        # And the derived conclusion is deliberately *not* a membership field:
        # a reclassification must not move records in and out of the project.
        assert "db_change_type" not in membership.CHANGE_TERM_FIELDS


class TestOneChangeIsOneActivity:
    def test_matching_both_fields_returns_one_row(self, db: Session) -> None:
        populate(
            db,
            [change("5", short="Big Project wave", description="Big Project again")],
        )

        activities, total = membership.list_activities(db, TERMS)

        assert total == 1
        assert len(activities) == 1

    def test_matching_several_aliases_returns_one_row(self, db: Session) -> None:
        aliases = ("Big Project", "Project Atlas", "מיזם הענן")
        populate(
            db,
            [
                change(
                    "6",
                    short="Big Project and Project Atlas",
                    description="הפעילות שייכת ל מיזם הענן",
                )
            ],
        )

        activities, total = membership.list_activities(db, aliases)

        assert total == 1
        assert len(activities) == 1
        # All three are reported as the reason, because all three are true.
        assert set(activities[0].matched_terms) == set(aliases)

    def test_the_count_and_the_page_agree(self, db: Session) -> None:
        populate(
            db,
            [change(str(index), short="Big Project work") for index in range(1, 6)],
        )

        activities, total = membership.list_activities(db, TERMS)

        assert total == membership.count_activities(db, TERMS) == 5
        assert len({activity.sys_id for activity in activities}) == 5


class TestCancellationIsHistory:
    def test_a_cancelled_qualifying_change_remains_listed(self, db: Session) -> None:
        """The Change dashboard's completed-only rule is deliberately not copied.

        That rule exists because a cancelled activity has no execution quality
        to measure. This page is a history, and an activity that was planned
        under the project and then called off is part of what happened.
        """
        populate(db, [change("7", short="Big Project rollout", u_state=U_STATE_CANCELED)])

        activities, total = membership.list_activities(db, TERMS)

        assert total == 1
        assert activities[0].u_state == U_STATE_CANCELED

    def test_every_lifecycle_state_is_represented(self, db: Session) -> None:
        populate(
            db,
            [
                change("8", short="Big Project a", u_state=U_STATE_OPEN),
                change("9", short="Big Project b", u_state=U_STATE_CLOSED),
                change("a", short="Big Project c", u_state=U_STATE_CANCELED),
            ],
        )

        activities, total = membership.list_activities(db, TERMS)

        assert total == 3
        assert {activity.u_state for activity in activities} == {
            U_STATE_OPEN,
            U_STATE_CLOSED,
            U_STATE_CANCELED,
        }


class TestWildcardsInAConfiguredTerm:
    def test_a_percent_in_a_term_matches_a_literal_percent(self, db: Session) -> None:
        """The failure this prevents is silent and looks like success.

        Unescaped, `%` inside an `ILIKE` pattern matches everything - the page
        would report the entire change mirror as the Big Project, with no
        error anywhere.
        """
        populate(
            db,
            [
                change("b", short="100% uptime programme"),
                change("c", short="Unrelated certificate work"),
            ],
        )

        activities, total = membership.list_activities(db, ("100% uptime",))

        assert total == 1
        assert activities[0].short_description == "100% uptime programme"

    def test_an_underscore_in_a_term_is_not_a_single_character_wildcard(self, db: Session) -> None:
        populate(
            db,
            [
                change("d", short="project_atlas rollout"),
                change("e", short="projectXatlas rollout"),
            ],
        )

        activities, total = membership.list_activities(db, ("project_atlas",))

        assert total == 1
        assert activities[0].short_description == "project_atlas rollout"

    def test_an_empty_term_set_is_refused_rather_than_matching_everything(
        self, db: Session
    ) -> None:
        populate(db, [change("f", short="Big Project work")])

        with pytest.raises(ValueError):
            membership.matches_any(())


class TestOrderingAndPaging:
    def _five(self) -> list[ChangeRequest]:
        return [
            change(
                str(index),
                short=f"Big Project item {index}",
                start=datetime(2026, 6, index, 9, tzinfo=UTC),
            )
            for index in range(1, 6)
        ]

    def test_newest_planned_start_first(self, db: Session) -> None:
        populate(db, self._five())

        activities, _ = membership.list_activities(db, TERMS)

        starts = [activity.planned_start for activity in activities]
        assert starts == sorted(starts, reverse=True)

    def test_paging_covers_the_population_exactly_once(self, db: Session) -> None:
        populate(db, self._five())

        first, total = membership.list_activities(db, TERMS, limit=2, offset=0)
        second, _ = membership.list_activities(db, TERMS, limit=2, offset=2)
        third, _ = membership.list_activities(db, TERMS, limit=2, offset=4)

        seen = [a.sys_id for a in first + second + third]
        assert total == 5
        assert len(seen) == len(set(seen)) == 5

    def test_the_order_is_stable_between_identical_requests(self, db: Session) -> None:
        # Identical planned starts, so only the identity tie-break can make
        # the order deterministic.
        populate(
            db,
            [change(str(index), short="Big Project same window") for index in range(1, 5)],
        )

        first, _ = membership.list_activities(db, TERMS)
        second, _ = membership.list_activities(db, TERMS)

        assert [a.sys_id for a in first] == [a.sys_id for a in second]

    def test_the_page_size_is_capped_even_when_more_is_requested(self, db: Session) -> None:
        # `sys_id` is VARCHAR(32) and is built by repeating one character, so
        # the seed has to stay a single character for this many rows.
        rows = []
        for index in range(membership.MAX_PAGE_SIZE + 5):
            row = change("1", short="Big Project bulk")
            row.sys_id = f"{index:032d}"
            row.number = f"CHG{index:07d}"
            rows.append(row)
        populate(db, rows)

        activities, total = membership.list_activities(
            db, TERMS, limit=membership.MAX_PAGE_SIZE + 50
        )

        assert total == membership.MAX_PAGE_SIZE + 5
        assert len(activities) == membership.MAX_PAGE_SIZE


class TestFiltersNarrowRatherThanWiden:
    def _mixed(self) -> list[ChangeRequest]:
        return [
            change("1", short="Big Project storage", team="Data", service="PostgreSQL"),
            change("2", short="Big Project network", team="Network", service="DNS"),
            change("3", short="Unrelated work", team="Data", service="PostgreSQL"),
        ]

    def test_a_team_filter_stays_inside_the_project(self, db: Session) -> None:
        populate(db, self._mixed())

        activities, total = membership.list_activities(db, TERMS, team="Data")

        assert total == 1
        assert activities[0].short_description == "Big Project storage"

    def test_a_service_filter_stays_inside_the_project(self, db: Session) -> None:
        populate(db, self._mixed())

        _, total = membership.list_activities(db, TERMS, service="DNS")

        assert total == 1

    def test_free_text_cannot_reach_outside_the_qualified_population(self, db: Session) -> None:
        populate(db, self._mixed())

        # "Unrelated" exists in the mirror and is not in the project.
        _, total = membership.list_activities(db, TERMS, search="Unrelated")

        assert total == 0

    def test_free_text_narrows_within_the_project(self, db: Session) -> None:
        populate(db, self._mixed())

        activities, total = membership.list_activities(db, TERMS, search="network")

        assert total == 1
        assert activities[0].short_description == "Big Project network"

    def test_the_filter_dimensions_offer_only_what_the_project_contains(self, db: Session) -> None:
        populate(db, self._mixed())

        teams, services = membership.list_dimensions(db, TERMS)

        # "Data" appears on an unrelated Change too, but is offered because a
        # project activity carries it. Nothing outside the project is offered.
        assert teams == ["Data", "Network"]
        assert services == ["DNS", "PostgreSQL"]


class TestLabels:
    def test_a_missing_team_is_reported_rather_than_invented(self, db: Session) -> None:
        populate(db, [change("1", short="Big Project work", team=None, service=None)])

        activities, _ = membership.list_activities(db, TERMS)

        assert activities[0].team == membership.UNASSIGNED_TEAM_LABEL
        assert activities[0].service == membership.UNASSIGNED_SERVICE_LABEL

    def test_whitespace_counts_as_absent(self, db: Session) -> None:
        populate(db, [change("2", short="Big Project work", team="   ", service="  ")])

        activities, _ = membership.list_activities(db, TERMS)

        assert activities[0].team == membership.UNASSIGNED_TEAM_LABEL
        assert activities[0].service == membership.UNASSIGNED_SERVICE_LABEL

    def test_a_stored_display_value_is_shown_as_stored(self, db: Session) -> None:
        populate(db, [change("3", short="Big Project work", team="Software", service="Kafka")])

        activities, _ = membership.list_activities(db, TERMS)

        assert (activities[0].team, activities[0].service) == ("Software", "Kafka")


class TestDevelopmentIsNotWritten:
    def test_listing_activities_writes_nothing(self, db: Session) -> None:
        populate(db, [change("1", short="Big Project work")])
        db.flush()

        before = db.execute(text("SELECT count(*) FROM change_request")).scalar_one()
        membership.list_activities(db, TERMS)
        membership.count_activities(db, TERMS)
        membership.list_dimensions(db, TERMS)
        after = db.execute(text("SELECT count(*) FROM change_request")).scalar_one()

        assert before == after
        assert not db.new and not db.dirty and not db.deleted
