"""The effective category is one rule, and the two shapes cannot drift apart.

Two shapes are genuinely needed - a SQL expression for query construction and a
Python function for a builder holding an ORM row - and two shapes are two
chances to disagree. Before the Phase 15.1 remediation there were three: the
dashboard and the assistant coalesced a NULL, the document builder wrote its own
`or DEFAULT`, and none of them checked that the stored value was a category at
all.

Worth stating because it shapes these tests: the mirror carries a `CHECK`
constraint limiting `db_change_type` to NULL or one of the seven, so **NULL is
the only unusable value a stored row can hold**. The empty string, the padded
value and the retired ASCII key cannot be inserted. They are still covered -
the same expression is aimed at a literal, and the Python shape is called
directly - because the builder is also handed plain objects that never passed
through that column, and because a rule that is total is one nobody has to
reason about twice.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, String, bindparam, select, text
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
from app.services.changeforge.change_type import (
    USABLE_CHANGE_TYPES,
    effective_change_type,
    effective_change_type_of,
)
from app.services.search.sources import load_servicenow_documents

pytestmark = pytest.mark.integration

#: Recorded on a rejected attempt. Not exported as a module constant.
INVALID_LABEL = "invalid_label"

END = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
RANGE = TimeRange(
    start=datetime(2026, 6, 1, tzinfo=UTC),
    end=datetime(2026, 7, 1, tzinfo=UTC),
    timezone="Asia/Jerusalem",
)

ACCEPTED = "a" * 32
DEFAULTED = "b" * 32
NEVER_CLASSIFIED = "c" * 32
REJECTED = "d" * 32

#: What each seeded Change is stored as. Every value here is one the schema
#: permits, which is the point of the split below.
STORED: dict[str, str | None] = {
    ACCEPTED: "שדרוג",
    DEFAULTED: DEFAULT_CHANGE_TYPE,
    NEVER_CLASSIFIED: None,
    REJECTED: DEFAULT_CHANGE_TYPE,
}

#: What each should be shown as.
EXPECTED: dict[str, str] = {
    ACCEPTED: "שדרוג",
    DEFAULTED: DEFAULT_CHANGE_TYPE,
    NEVER_CLASSIFIED: DEFAULT_CHANGE_TYPE,
    REJECTED: DEFAULT_CHANGE_TYPE,
}

#: Values the column cannot hold, and what the rule makes of them.
UNSTORABLE: tuple[tuple[str | None, str], ...] = (
    (None, DEFAULT_CHANGE_TYPE),
    ("", DEFAULT_CHANGE_TYPE),
    ("   ", DEFAULT_CHANGE_TYPE),
    # The retired pre-ChangeForge ASCII key: a real value once, and not a
    # category the current taxonomy contains.
    ("migration", DEFAULT_CHANGE_TYPE),
    ("Maintenance", DEFAULT_CHANGE_TYPE),
    ("nonsense", DEFAULT_CHANGE_TYPE),
    ("  מיגרציה  ", "מיגרציה"),
    ("שדרוג", "שדרוג"),
)


def change(sys_id: str, stored: str | None) -> ChangeRequest:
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
        db_change_type=stored,
    )


def classification(sys_id: str, *, status: str, value: str, current: bool) -> ChangeClassification:
    return ChangeClassification(
        change_sys_id=sys_id,
        classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
        classification_value=value,
        status=status,
        is_current=current,
        extra={},
    )


@pytest.fixture
def seeded(schema_engine: Engine) -> Iterator[Session]:
    """One Change per provenance state the finding names."""
    with Session(schema_engine) as session:
        session.execute(text("DELETE FROM change_classifications"))
        session.execute(text("DELETE FROM change_request"))
        session.add_all([change(sys_id, stored) for sys_id, stored in STORED.items()])
        session.flush()
        session.add_all(
            [
                classification(
                    ACCEPTED, status=CLASSIFICATION_STATUS_ACCEPTED, value="שדרוג", current=True
                ),
                classification(
                    DEFAULTED,
                    status=CLASSIFICATION_STATUS_PENDING_DEFAULT,
                    value=DEFAULT_CHANGE_TYPE,
                    current=True,
                ),
                # A rejected attempt is kept and never current.
                classification(
                    REJECTED, status=INVALID_LABEL, value=DEFAULT_CHANGE_TYPE, current=False
                ),
                # NEVER_CLASSIFIED gets no row at all, on purpose.
            ]
        )
        session.commit()
        yield session
        session.execute(text("DELETE FROM change_classifications"))
        session.execute(text("DELETE FROM change_request"))
        session.commit()


class TestTheTwoShapesAgree:
    @pytest.mark.parametrize(("stored", "expected"), UNSTORABLE)
    def test_python_answers_the_rule(self, stored: str | None, expected: str) -> None:
        assert effective_change_type_of(stored) == expected

    @pytest.mark.parametrize(("stored", "expected"), UNSTORABLE)
    def test_sql_answers_the_same(self, seeded: Session, stored: str | None, expected: str) -> None:
        """The same expression, aimed at a literal.

        Most of these cannot be inserted - the column's `CHECK` refuses them -
        so this is the only way to run PostgreSQL's half of the rule over them.
        """
        probe = bindparam("probe", value=stored, type_=String())

        value = seeded.execute(select(effective_change_type(probe))).scalar_one()

        assert value == expected

    def test_every_stored_row_resolves_to_a_real_category(self, seeded: Session) -> None:
        """There is no eighth bucket, and no `לא סווג`."""
        values = set(seeded.execute(select(effective_change_type())).scalars().all())

        assert values <= USABLE_CHANGE_TYPES


class TestEveryConsumerAgrees:
    def test_the_dashboard_counts_the_effective_category(self, seeded: Session) -> None:
        _labels, teams = change_dashboard.types_by_team(seeded, RANGE)
        counts = {label: count for label, count in teams[0]["counts"].items() if count}

        tally: dict[str, int] = {}
        for value in EXPECTED.values():
            tally[value] = tally.get(value, 0) + 1

        assert counts == tally
        assert change_dashboard.UNCLASSIFIED_LABEL not in teams[0]["counts"]

    @pytest.mark.parametrize("category", sorted(set(EXPECTED.values())))
    def test_the_structured_filter_selects_the_same_population(
        self, seeded: Session, category: str
    ) -> None:
        statement = eligible_identities(
            "change_request",
            filters=PlanFilters(change_types=(category,)),
            time_range=None,
        )

        selected = set(seeded.execute(statement).scalars().all())

        assert selected == {k for k, v in EXPECTED.items() if v == category}

    def test_the_search_document_carries_the_same_value(self, seeded: Session) -> None:
        documents = load_servicenow_documents(seeded, "change_request", list(EXPECTED))

        assert len(documents) == len(EXPECTED)
        for document in documents:
            expected = EXPECTED[document.source_identity]
            assert document.metadata["change_type"] == expected
            assert f"Change type: {expected}" in document.text


class TestProvenanceIsNotRewritten:
    def test_the_provenance_states_stay_distinguishable(self, seeded: Session) -> None:
        """Three records read `תחזוקה`; only one of them is a claim.

        This is what makes a shared effective value safe to show - the
        difference is recorded, it is just recorded somewhere else.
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

        assert statuses[ACCEPTED] == CLASSIFICATION_STATUS_ACCEPTED
        assert statuses[DEFAULTED] == CLASSIFICATION_STATUS_PENDING_DEFAULT
        assert statuses[NEVER_CLASSIFIED] is None
        # A rejected attempt never becomes current, so this reads as unclaimed.
        assert statuses[REJECTED] is None

    def test_a_rejected_attempt_is_kept(self, seeded: Session) -> None:
        rows = seeded.execute(
            text(
                "SELECT status, is_current FROM change_classifications "
                "WHERE change_sys_id = :sys_id"
            ),
            {"sys_id": REJECTED},
        ).all()

        assert rows == [(INVALID_LABEL, False)]

    def test_the_stored_column_is_untouched(self, seeded: Session) -> None:
        """The fallback is a presentation rule, not a migration."""
        stored = dict(
            seeded.execute(select(ChangeRequest.sys_id, ChangeRequest.db_change_type)).all()
        )

        assert stored == STORED
