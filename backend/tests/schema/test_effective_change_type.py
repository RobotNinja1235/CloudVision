"""Every Change has a category, and the same one everywhere.

Phase 15.1 settled a question that had been answered two different ways. A
Change nothing has classified carries `תחזוקה` in `db_change_type` - the
ChangeForge cutover writes it the moment the record becomes eligible - and the
product now treats that as the *effective* category rather than as a
placeholder to hide. An operator asking which activities are maintenance wants
a usable number for every team; a bucket meaning "we do not know" is not one
they can act on.

The previous rule suppressed it and showed `לא סווג`. That was defensible on
its own terms and wrong for the product, and it had a cost these tests are
really about: three surfaces each decided independently what to show, so a
question answered by the dashboard, by the assistant's structured half and by
the search corpus could return three different populations for the same words.

So the point here is not only the fallback value. It is that
``effective_change_type()`` is the *single* expression all three read, and that
provenance survives underneath it: a defaulted `תחזוקה` is still distinguishable
from one a model chose, in ``change_classifications``, where that question
belongs.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.change_analysis import (
    CLASSIFICATION_STATUS_ACCEPTED,
    CLASSIFICATION_STATUS_PENDING_DEFAULT,
    CLASSIFICATION_TYPE_CHANGE_TYPE,
    DEFAULT_CHANGE_TYPE,
    ChangeClassification,
)
from app.models.servicenow import ChangeRequest
from app.schemas.time_range import TimeRange
from app.services.analytics import change_dashboard
from app.services.assistant.plans import PlanFilters
from app.services.assistant.structured_queries import eligible_identities
from app.services.changeforge.classification import has_pending_default_classification
from app.services.search.sources import load_servicenow_documents

pytestmark = pytest.mark.integration

END = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
RANGE = TimeRange(
    start=datetime(2026, 6, 1, tzinfo=UTC),
    end=datetime(2026, 7, 1, tzinfo=UTC),
    timezone="Asia/Jerusalem",
)

DEFAULTED = "1" * 32
CLASSIFIED = "2" * 32
NEVER_TOUCHED = "3" * 32


def change(sys_id: str, *, change_type: str | None) -> ChangeRequest:
    return ChangeRequest(
        sys_id=sys_id,
        number=f"CHG{sys_id[:7]}",
        short_description="Patch the payment database",
        description="Apply the vendor update.",
        sys_created_on=datetime(2026, 6, 1, tzinfo=UTC),
        sys_updated_on=END,
        u_state=3,
        u_type=0,
        assignment_group="Software",
        start_date=datetime(2026, 6, 10, 9, tzinfo=UTC),
        end_date=datetime(2026, 6, 10, 17, tzinfo=UTC),
        u_duration=timedelta(hours=8),
        db_duration=timedelta(hours=8),
        db_actual_start_date=datetime(2026, 6, 10, 9, tzinfo=UTC),
        db_actual_end_date=END,
        db_actual_duration=timedelta(hours=9),
        db_change_type=change_type,
    )


def classification(sys_id: str, *, status: str, value: str) -> ChangeClassification:
    return ChangeClassification(
        change_sys_id=sys_id,
        classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
        classification_value=value,
        status=status,
        is_current=True,
        extra={},
    )


@pytest.fixture
def seeded(schema_engine: Engine) -> Iterator[Session]:
    """The three ways a Change arrives at a category."""
    with Session(schema_engine) as session:
        session.execute(text("DELETE FROM change_classifications"))
        session.execute(text("DELETE FROM change_request"))
        session.add_all(
            [
                # Eligible, never classified: the column already holds the
                # default, and a `pending_default` row records why.
                change(DEFAULTED, change_type=DEFAULT_CHANGE_TYPE),
                # A model's conclusion.
                change(CLASSIFIED, change_type="מיגרציה"),
                # Nothing at all - no value, no provenance.
                change(NEVER_TOUCHED, change_type=None),
            ]
        )
        session.flush()
        session.add_all(
            [
                classification(
                    DEFAULTED,
                    status=CLASSIFICATION_STATUS_PENDING_DEFAULT,
                    value=DEFAULT_CHANGE_TYPE,
                ),
                classification(CLASSIFIED, status=CLASSIFICATION_STATUS_ACCEPTED, value="מיגרציה"),
            ]
        )
        session.commit()
        yield session
        session.execute(text("DELETE FROM change_classifications"))
        session.execute(text("DELETE FROM change_request"))
        session.commit()


class TestTheDashboard:
    def test_an_unclassified_activity_counts_as_the_default(self, seeded: Session) -> None:
        _labels, teams = change_dashboard.types_by_team(seeded, RANGE)

        # Two of the three: the placeholder and the one with no value at all.
        assert teams[0]["counts"][DEFAULT_CHANGE_TYPE] == 2

    def test_a_real_classification_counts_as_itself(self, seeded: Session) -> None:
        _labels, teams = change_dashboard.types_by_team(seeded, RANGE)

        assert teams[0]["counts"]["מיגרציה"] == 1

    def test_there_is_no_unclassified_bucket(self, seeded: Session) -> None:
        """The label the product no longer shows anywhere."""
        labels, teams = change_dashboard.types_by_team(seeded, RANGE)

        assert change_dashboard.UNCLASSIFIED_LABEL not in labels
        assert change_dashboard.UNCLASSIFIED_LABEL not in teams[0]["counts"]

    def test_every_activity_lands_in_a_category(self, seeded: Session) -> None:
        _labels, teams = change_dashboard.types_by_team(seeded, RANGE)

        assert teams[0]["total"] == 3
        assert sum(teams[0]["counts"].values()) == 3


class TestTheAssistantsStructuredHalf:
    def test_the_default_matches_a_maintenance_filter(self, seeded: Session) -> None:
        """The same population the chart counts.

        The two used to disagree: the chart showed a placeholder as
        unclassified while a filter for `תחזוקה` matched it, so a count and a
        breakdown of the same word returned different sets.
        """
        statement = eligible_identities(
            "change_request",
            filters=PlanFilters(change_types=(DEFAULT_CHANGE_TYPE,)),
            time_range=None,
        )

        assert set(seeded.execute(statement).scalars().all()) == {DEFAULTED, NEVER_TOUCHED}

    def test_a_real_classification_matches_its_own_category(self, seeded: Session) -> None:
        statement = eligible_identities(
            "change_request", filters=PlanFilters(change_types=("מיגרציה",)), time_range=None
        )

        assert set(seeded.execute(statement).scalars().all()) == {CLASSIFIED}


class TestTheSearchDocument:
    def test_the_default_is_in_the_document(self, seeded: Session) -> None:
        """The corpus agrees with the chart and the filter.

        A document that omitted the line would make a semantic question about
        maintenance retrieve a different set than a count of it returned.
        """
        (document,) = load_servicenow_documents(seeded, "change_request", [DEFAULTED])

        assert f"Change type: {DEFAULT_CHANGE_TYPE}" in document.text
        assert document.metadata["change_type"] == DEFAULT_CHANGE_TYPE

    def test_a_change_with_no_value_still_gets_one(self, seeded: Session) -> None:
        (document,) = load_servicenow_documents(seeded, "change_request", [NEVER_TOUCHED])

        assert document.metadata["change_type"] == DEFAULT_CHANGE_TYPE

    def test_a_real_classification_is_in_the_document(self, seeded: Session) -> None:
        (document,) = load_servicenow_documents(seeded, "change_request", [CLASSIFIED])

        assert "Change type: מיגרציה" in document.text
        assert document.metadata["change_type"] == "מיגרציה"


class TestProvenanceSurvives:
    """The effective value is shared; how it was reached is not lost."""

    def test_a_defaulted_category_is_still_distinguishable(self, seeded: Session) -> None:
        marked = set(
            seeded.execute(
                seeded.query(ChangeRequest.sys_id)
                .filter(has_pending_default_classification())
                .statement
            ).scalars()
        )

        assert marked == {DEFAULTED}

    def test_the_two_maintenance_changes_read_the_same_but_are_not(self, seeded: Session) -> None:
        """`DEFAULTED` and `NEVER_TOUCHED` both show `תחזוקה`.

        One has a placeholder row saying so and the other has no row at all,
        and the classification table still tells them apart - which is what
        makes the shared effective value safe to show.
        """
        statuses = dict(
            seeded.execute(
                text(
                    "SELECT c.sys_id, k.status FROM change_request c "
                    "LEFT JOIN change_classifications k "
                    "ON k.change_sys_id = c.sys_id AND k.is_current"
                )
            ).all()
        )

        assert statuses[DEFAULTED] == CLASSIFICATION_STATUS_PENDING_DEFAULT
        assert statuses[NEVER_TOUCHED] is None
        assert statuses[CLASSIFIED] == CLASSIFICATION_STATUS_ACCEPTED
