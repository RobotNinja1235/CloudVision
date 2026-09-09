"""What a Change row looks like after it has travelled the real path.

Every assertion here goes through ``ServiceNowSyncService`` or the analytics
API rather than through a helper, because the two findings this file exists for
were both cases where the helper was right and the production caller was not:
the incremental path converted display-value pages as though they were raw, and
the search filter read a Change's lifecycle from a key Change no longer has.

A unit test of either helper passed throughout.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import CHANGE_TABLE, ChangeRequest
from app.services.servicenow.exceptions import ServiceNowError
from tests.schema.test_incremental_sync import (  # reuse the accepted harness
    PagedInstance,
    make_service,
    seed_watermark,
)

pytestmark = pytest.mark.integration

#: A long, entirely plausible team name. 43 characters - the column used to be
#: VARCHAR(32), so this is the value that would have failed to synchronise.
LONG_TEAM = "Enterprise Application Integration Services"
LONG_SERVICE = "PeopleSoft Enterprise Services - Payroll Tier"

SYS_ID = "e1" + "0" * 30
GROUP_SYS_ID = "b" * 32
SERVICE_SYS_ID = "c" * 32


def display(value: str, label: str | None = None) -> dict[str, str]:
    """One field as ``sysparm_display_value=all`` returns it."""
    return {"value": value, "display_value": label if label is not None else value}


def change_page_record(
    *,
    sys_id: str = SYS_ID,
    updated: str = "2026-06-05 09:00:00",
    u_state: str = "-1",
    u_type: str = "1",
    team: str = LONG_TEAM,
    service: str = LONG_SERVICE,
) -> dict[str, Any]:
    """A Change page row in the shape the instance actually returns."""
    return {
        "sys_id": display(sys_id),
        "number": display("CHG0099001"),
        "sys_created_on": display("2026-06-01 08:00:00"),
        "sys_updated_on": display(updated),
        "u_state": display(u_state, "בביצוע"),
        "u_type": display(u_type, "פעילות מתפרצת"),
        "short_description": display("Patch the payments cluster"),
        "description": display("Rolling restart across three nodes."),
        "start_date": display("2026-06-05 09:00:00"),
        "end_date": display("2026-06-05 17:00:00"),
        "u_duration": display("1970-01-01 08:00:00"),
        "assignment_group": display(GROUP_SYS_ID, team),
        "business_service": display(SERVICE_SYS_ID, service),
    }


@pytest.fixture
def sync_schema(discovery: dict[str, Any]) -> Any:
    """The resolved mapping, from the committed discovery fixture."""
    from app.services.servicenow.models import ServiceNowDiscoveryResult
    from app.services.servicenow.source_schema import resolve_schema

    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM change_state_history"))
            connection.execute(text("DELETE FROM source_records"))
            connection.execute(text("DELETE FROM sync_state"))
            connection.execute(text("DELETE FROM change_request"))
            connection.execute(text("DELETE FROM sync_runs"))

    wipe()
    yield
    wipe()


#: Before every record in this file, and inside the cycle's upper bound. The
#: shared default sits in August, which is after the June timestamps these
#: fixtures use - harmless while the instance double served pages by offset,
#: and an empty result once it started honouring the query.
BEFORE_THE_RECORDS = datetime(2026, 6, 1, tzinfo=UTC)


def sync_one(
    session_factory: sessionmaker[Session], sync_schema: Any, record: dict[str, Any]
) -> Any:
    """One incremental cycle over a single Change page.

    The cursor is seeded first: an unseeded table has no position to read from,
    and the cycle would fail for that reason rather than for anything under
    test.
    """
    from app.services.servicenow.models import LogicalDataset

    seed_watermark(session_factory, CHANGE_TABLE, moment=BEFORE_THE_RECORDS)
    return make_service(
        PagedInstance({CHANGE_TABLE: [[record]]}), session_factory, sync_schema
    ).sync_all(datasets=[LogicalDataset.CHANGES])


def stored(session_factory: sessionmaker[Session]) -> ChangeRequest | None:
    with session_factory() as session:
        return session.execute(select(ChangeRequest)).scalars().first()


class TestTheIncrementalPathStoresDisplayNames:
    """CV-CF-SN-001.

    The page was already requested with display values; the conversion in
    ``_process_page`` did not know that, so it kept the raw side and stored a
    sys_id. Nothing raised - a sys_id is a perfectly good string - and the team
    dimension on every Change dashboard filled with 32-character identities.
    """

    def test_the_team_is_stored_as_its_name(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        sync_one(session_factory, sync_schema, change_page_record())

        row = stored(session_factory)
        assert row is not None
        assert row.assignment_group == LONG_TEAM
        assert row.assignment_group != GROUP_SYS_ID

    def test_the_service_is_stored_as_its_name(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        sync_one(session_factory, sync_schema, change_page_record())

        row = stored(session_factory)
        assert row is not None
        assert row.business_service == LONG_SERVICE
        assert row.business_service != SERVICE_SYS_ID

    def test_no_change_column_holds_a_bare_sys_id_except_the_identity(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The property, rather than two named columns.

        A future reference field added to Change would be caught here without
        anybody remembering to extend this file.
        """
        sync_one(session_factory, sync_schema, change_page_record())

        row = stored(session_factory)
        assert row is not None
        identities = {
            column.name: getattr(row, column.name)
            for column in ChangeRequest.__table__.columns
            if column.name != "sys_id"
            and isinstance(getattr(row, column.name), str)
            and len(getattr(row, column.name)) == 32
            and getattr(row, column.name).isalnum()
        }
        assert identities == {}, f"these columns hold what looks like a sys_id: {identities}"

    def test_the_lifecycle_and_type_stay_raw_numbers(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The other half of the same decision.

        Both fields also arrive with a Hebrew label. Taking it would replace
        the comparison authority with a string, and every lifecycle branch
        would quietly stop matching.
        """
        sync_one(session_factory, sync_schema, change_page_record())

        row = stored(session_factory)
        assert row is not None
        assert row.u_state == -1
        assert row.u_type == 1

    def test_the_duration_decodes_to_an_interval(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        sync_one(session_factory, sync_schema, change_page_record())

        row = stored(session_factory)
        assert row is not None
        assert row.u_duration == timedelta(hours=8)


class TestLongDisplayNamesSurvive:
    """CV-CF-SN-003, as the write that used to fail."""

    def test_a_forty_three_character_team_name_persists_intact(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        assert len(LONG_TEAM) > 32

        sync_one(session_factory, sync_schema, change_page_record())

        row = stored(session_factory)
        assert row is not None
        assert row.assignment_group == LONG_TEAM, "the value was truncated or rejected"

    def test_a_long_service_name_persists_intact(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        assert len(LONG_SERVICE) > 32

        sync_one(session_factory, sync_schema, change_page_record())

        row = stored(session_factory)
        assert row is not None
        assert row.business_service == LONG_SERVICE

    def test_an_update_to_a_longer_name_also_persists(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """Insert and update take different code paths in the upsert."""
        sync_one(session_factory, sync_schema, change_page_record(team="Network"))
        longer = "Network Operations and Perimeter Security Group"
        sync_one(
            session_factory,
            sync_schema,
            change_page_record(updated="2026-06-06 09:00:00", team=longer),
        )

        row = stored(session_factory)
        assert row is not None
        assert row.assignment_group == longer


class TestOnlyAcceptedLifecycleValuesEnterTheMirror:
    """CV-CF-SN-004, through the sync rather than the validator."""

    @pytest.mark.parametrize("value", ["-5", "-3", "-2", "-1", "3", "4"])
    def test_each_accepted_value_synchronises(
        self, session_factory: sessionmaker[Session], sync_schema: Any, value: str
    ) -> None:
        outcome = sync_one(session_factory, sync_schema, change_page_record(u_state=value))

        assert outcome.tables[0].status == "succeeded"
        row = stored(session_factory)
        assert row is not None
        assert row.u_state == int(value)

    @pytest.mark.parametrize("value", ["0", "-4", "999"])
    def test_a_value_outside_the_enumeration_fails_the_table(
        self, session_factory: sessionmaker[Session], sync_schema: Any, value: str
    ) -> None:
        """`0` and `-4` are ServiceNow's Review and Assess.

        They are exactly what an instance would send if something were reading
        the built-in ladder, and an integer column takes them without complaint.
        """
        outcome = sync_one(session_factory, sync_schema, change_page_record(u_state=value))

        assert outcome.tables[0].status == "failed"
        assert stored(session_factory) is None, "an impossible lifecycle value was persisted"

    def test_a_failed_row_leaves_no_state_history(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The transition recorder never sees a row the conversion rejected."""
        sync_one(session_factory, sync_schema, change_page_record(u_state="0"))

        with session_factory() as session:
            recorded = session.execute(
                text("SELECT count(*) FROM change_state_history")
            ).scalar_one()
        assert recorded == 0

    def test_a_rejected_table_does_not_advance_its_watermark(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """So the window is re-read rather than skipped.

        Advancing past a page that was never imported would turn one bad value
        into permanently missing records.
        """
        sync_one(session_factory, sync_schema, change_page_record(u_state="0"))

        with session_factory() as session:
            watermark = session.execute(
                text("SELECT last_successful_watermark FROM sync_state WHERE source_table = :t"),
                {"t": CHANGE_TABLE},
            ).scalar_one_or_none()
        assert watermark == BEFORE_THE_RECORDS, "a failed table must not advance its cursor"

    def test_a_null_lifecycle_is_kept_rather_than_substituted(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The column is nullable by design and the analytics are written for
        it - the canceled filter uses IS DISTINCT FROM precisely so an unknown
        state is not dropped from every chart. A substitute integer would be a
        lifecycle position nobody chose."""
        record = change_page_record()
        record["u_state"] = display("", "")

        outcome = sync_one(session_factory, sync_schema, record)

        assert outcome.tables[0].status == "succeeded"
        row = stored(session_factory)
        assert row is not None
        assert row.u_state is None

    @pytest.mark.parametrize("value", ["0", "1", "2"])
    def test_each_accepted_activity_type_synchronises(
        self, session_factory: sessionmaker[Session], sync_schema: Any, value: str
    ) -> None:
        sync_one(session_factory, sync_schema, change_page_record(u_type=value))

        row = stored(session_factory)
        assert row is not None
        assert row.u_type == int(value)

    def test_an_activity_type_outside_the_enumeration_fails(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        outcome = sync_one(session_factory, sync_schema, change_page_record(u_type="7"))

        assert outcome.tables[0].status == "failed"
        assert stored(session_factory) is None


class TestOtherMirrorsKeepTheirIdentities:
    """The realignment is Change-only, and this is what says so."""

    def test_an_incident_still_stores_the_referenced_sys_id(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        from app.models.servicenow import INCIDENT_TABLE, Incident
        from app.services.servicenow.models import LogicalDataset
        from tests.schema.test_incremental_sync import incident_record

        record = incident_record("1", updated="2026-06-05 09:00:00", number="INC0001")
        record["assignment_group"] = {"link": "https://x.invalid", "value": GROUP_SYS_ID}

        seed_watermark(session_factory, INCIDENT_TABLE, moment=BEFORE_THE_RECORDS)
        try:
            make_service(
                PagedInstance({INCIDENT_TABLE: [[record]]}), session_factory, sync_schema
            ).sync_all(datasets=[LogicalDataset.INCIDENTS])
        except ServiceNowError:  # pragma: no cover - the harness may not map it
            pytest.skip("incident is not mapped in this discovery fixture")

        with session_factory() as session:
            row = session.execute(select(Incident)).scalars().first()
        assert row is not None
        assert row.assignment_group == GROUP_SYS_ID, "an incident must keep the identity"


class TestTheChangeDashboardAnswers:
    """Every endpoint the Phase 13 page calls, against the current schema."""

    RANGE = {
        "from": "2026-06-01T00:00:00+03:00",
        "to": "2026-07-01T00:00:00+03:00",
        "timezone": "Asia/Jerusalem",
    }

    @pytest.fixture
    def seeded(self, schema_engine: Engine) -> Iterator[None]:
        with Session(schema_engine) as session:
            session.add(
                ChangeRequest(
                    sys_id="d1" + "0" * 30,
                    number="CHG0088001",
                    short_description="Upgrade the load balancer",
                    sys_created_on=datetime(2026, 6, 1, tzinfo=UTC),
                    sys_updated_on=datetime(2026, 6, 10, tzinfo=UTC),
                    u_state=3,
                    u_type=1,
                    assignment_group=LONG_TEAM,
                    business_service=LONG_SERVICE,
                    start_date=datetime(2026, 6, 10, 9, tzinfo=UTC),
                    end_date=datetime(2026, 6, 10, 17, tzinfo=UTC),
                    u_duration=timedelta(hours=8),
                    db_duration=timedelta(hours=8),
                    db_actual_start_date=datetime(2026, 6, 10, 9, tzinfo=UTC),
                    db_actual_end_date=datetime(2026, 6, 10, 18, tzinfo=UTC),
                    db_actual_duration=timedelta(hours=9),
                    db_delay_duration=timedelta(hours=1),
                    db_change_type="שדרוג",
                )
            )
            # A canceled Change, which every metric must exclude.
            session.add(
                ChangeRequest(
                    sys_id="d2" + "0" * 30,
                    number="CHG0088002",
                    short_description="Abandoned migration",
                    sys_created_on=datetime(2026, 6, 1, tzinfo=UTC),
                    sys_updated_on=datetime(2026, 6, 11, tzinfo=UTC),
                    u_state=4,
                    assignment_group=LONG_TEAM,
                    start_date=datetime(2026, 6, 11, 9, tzinfo=UTC),
                    db_actual_end_date=datetime(2026, 6, 11, 18, tzinfo=UTC),
                    db_delay_duration=timedelta(hours=99),
                )
            )
            # An unknown-state Change, which NULL-safe filtering must keep.
            session.add(
                ChangeRequest(
                    sys_id="d3" + "0" * 30,
                    number="CHG0088003",
                    short_description="State not yet reported",
                    sys_created_on=datetime(2026, 6, 1, tzinfo=UTC),
                    sys_updated_on=datetime(2026, 6, 12, tzinfo=UTC),
                    u_state=None,
                    assignment_group=LONG_TEAM,
                    start_date=datetime(2026, 6, 12, 9, tzinfo=UTC),
                )
            )
            session.commit()
        yield
        with Session(schema_engine) as session:
            session.execute(text("DELETE FROM change_request"))
            session.commit()

    @pytest.fixture
    def client(self, schema_engine: Engine) -> Iterator[Any]:
        from fastapi.testclient import TestClient

        from app.db.session import get_db
        from app.main import app

        factory = sessionmaker(bind=schema_engine, expire_on_commit=False)

        def override() -> Iterator[Session]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = override
        with TestClient(app) as test_client:
            yield test_client
        app.dependency_overrides.pop(get_db, None)

    @pytest.mark.parametrize(
        "path",
        [
            "/api/analytics/changes/summary",
            "/api/analytics/changes/volume",
            "/api/analytics/changes/trend",
            "/api/analytics/changes/by-team",
            "/api/analytics/changes/by-type",
            "/api/analytics/changes/longest-delayed",
        ],
    )
    def test_every_dashboard_endpoint_answers(self, client: Any, seeded: None, path: str) -> None:
        """A 200 here is the difference between the page's empty state and its
        error card. Against the old schema these raise UndefinedColumn."""
        response = client.get(path, params=self.RANGE)

        assert response.status_code == 200, response.text

    def test_the_team_axis_shows_a_name_not_an_identity(self, client: Any, seeded: None) -> None:
        body = client.get("/api/analytics/changes/by-team", params=self.RANGE).text

        assert LONG_TEAM in body
        assert GROUP_SYS_ID not in body

    def test_the_canceled_change_is_excluded(self, client: Any, seeded: None) -> None:
        """Its 99-hour delay would dominate the average if it leaked in."""
        body = client.get("/api/analytics/changes/summary", params=self.RANGE).json()

        assert body["delay"]["average"] is not None
        assert body["delay"]["average"] < 99 * 3600

    def test_the_delay_is_reported_in_numeric_seconds(self, client: Any, seeded: None) -> None:
        """A chart needs a number, not a serialized interval."""
        body = client.get("/api/analytics/changes/summary", params=self.RANGE).json()

        assert body["delay"]["average"] == pytest.approx(3600, rel=0.01)

    def test_the_unknown_state_change_is_not_silently_dropped(
        self, client: Any, seeded: None
    ) -> None:
        """NULL u_state is not canceled, and `!=` would have excluded it."""
        body = client.get("/api/analytics/changes/volume", params=self.RANGE).json()

        # Three seeded changes in range: one closed, one canceled, one whose
        # state the instance has not reported. The canceled one is excluded by
        # contract; the unknown-state one must not be, and `!=` rather than
        # IS DISTINCT FROM would have dropped it.
        assert body["total"] == 2, "the NULL-state change was excluded from the volume"
