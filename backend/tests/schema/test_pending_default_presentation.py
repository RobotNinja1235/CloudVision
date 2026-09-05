"""A `pending_default` must never read as something a model decided.

The ChangeForge cutover writes `תחזוקה` into `db_change_type` the moment a
Change becomes eligible, and records a current classification row with status
`pending_default` beside it. That default is load-bearing: a NULL column cannot
express "eligible but not yet classified", and the distinction is what stops a
bootstrap-only Change being swept into reclassification.

What it is not is an answer. Every read-side surface used to take the column at
face value, so a corpus nobody had classified rendered as a dashboard of one
enormous maintenance bar, embedded the sentence "Change type: תחזוקה" into
every Change document, and let the assistant retrieve and cite that as
CloudVision's conclusion about work no model had looked at.

The fix is deliberately narrow, and these tests pin both halves of it: the
placeholder is suppressed, and a value with no provenance at all is left
exactly as it was. Absence of a trail is not a statement that no model ran.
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
    ChangeClassification,
)
from app.models.servicenow import ChangeRequest
from app.schemas.time_range import TimeRange
from app.services.analytics import change_dashboard
from app.services.assistant.plans import PlanFilters
from app.services.assistant.structured_queries import eligible_identities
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
NO_PROVENANCE = "3" * 32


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
    """Three Changes carrying the same column value for three different reasons."""
    with Session(schema_engine) as session:
        session.execute(text("DELETE FROM change_classifications"))
        session.execute(text("DELETE FROM change_request"))
        session.add_all(
            [
                # The placeholder: eligible, never classified.
                change(DEFAULTED, change_type="תחזוקה"),
                # A real model conclusion.
                change(CLASSIFIED, change_type="מיגרציה"),
                # A value with no classification row at all. Not something the
                # runtime produces, and the case that proves the rule is about
                # provenance rather than about the absence of it.
                change(NO_PROVENANCE, change_type="שדרוג"),
            ]
        )
        session.flush()
        session.add_all(
            [
                classification(
                    DEFAULTED, status=CLASSIFICATION_STATUS_PENDING_DEFAULT, value="תחזוקה"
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
    def test_a_pending_default_is_counted_as_unclassified(self, seeded: Session) -> None:
        labels, teams = change_dashboard.types_by_team(seeded, RANGE)

        counts = teams[0]["counts"]
        assert counts[change_dashboard.UNCLASSIFIED_LABEL] == 1
        # And not as the category the column happens to hold.
        assert counts.get("תחזוקה", 0) == 0

    def test_a_real_classification_is_counted_as_itself(self, seeded: Session) -> None:
        _labels, teams = change_dashboard.types_by_team(seeded, RANGE)

        assert teams[0]["counts"]["מיגרציה"] == 1

    def test_a_type_without_provenance_is_left_alone(self, seeded: Session) -> None:
        """Absence of a trail is not a statement that no model ran.

        Suppressing this too would quietly hide classifications made before
        the provenance table existed.
        """
        _labels, teams = change_dashboard.types_by_team(seeded, RANGE)

        assert teams[0]["counts"]["שדרוג"] == 1

    def test_the_unclassified_bucket_is_last(self, seeded: Session) -> None:
        labels, _teams = change_dashboard.types_by_team(seeded, RANGE)

        assert labels[-1] == change_dashboard.UNCLASSIFIED_LABEL


class TestTheAssistantsStructuredHalf:
    def test_a_pending_default_does_not_match_its_own_value(self, seeded: Session) -> None:
        """ "How many maintenance changes" must not return the backlog."""
        statement = eligible_identities(
            "change_request", filters=PlanFilters(change_types=("תחזוקה",)), time_range=None
        )

        assert DEFAULTED not in set(seeded.execute(statement).scalars().all())

    def test_a_real_classification_matches(self, seeded: Session) -> None:
        statement = eligible_identities(
            "change_request", filters=PlanFilters(change_types=("מיגרציה",)), time_range=None
        )

        assert set(seeded.execute(statement).scalars().all()) == {CLASSIFIED}


class TestTheSearchDocument:
    def test_a_pending_default_is_not_embedded_as_a_conclusion(self, seeded: Session) -> None:
        """It would otherwise become retrievable evidence and a citation."""
        (document,) = load_servicenow_documents(seeded, "change_request", [DEFAULTED])

        assert "Change type" not in document.text
        assert document.metadata["change_type"] is None

    def test_a_real_classification_stays_in_the_text(self, seeded: Session) -> None:
        """A reader searching "migrations" is searching for that conclusion."""
        (document,) = load_servicenow_documents(seeded, "change_request", [CLASSIFIED])

        assert "Change type: מיגרציה" in document.text
        assert document.metadata["change_type"] == "מיגרציה"

    def test_a_type_without_provenance_stays_in_the_text(self, seeded: Session) -> None:
        (document,) = load_servicenow_documents(seeded, "change_request", [NO_PROVENANCE])

        assert "Change type: שדרוג" in document.text

    def test_the_suppressed_document_still_carries_the_rest(self, seeded: Session) -> None:
        """Only the classification is withheld, not the record."""
        (document,) = load_servicenow_documents(seeded, "change_request", [DEFAULTED])

        assert "Patch the payment database" in document.text
        assert document.source_reference == f"CHG{DEFAULTED[:7]}"
