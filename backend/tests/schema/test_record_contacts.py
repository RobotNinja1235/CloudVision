"""The person a record's dialog shows: a name and a phone, and exactly how far to believe them.

Real PostgreSQL and the real routes. What is asserted is the owner's spec (chapter 16):

* the person's **own row** (kept by the narrow ``sys_user`` plan) is the authority; the snapshot
  that travelled with the record stands in only while the person has not been read, was not found,
  or the source did not return their phone at all - and is marked as a snapshot;
* a phone **cleared** at the source is not replaced by an older one;
* a record that names nobody says so (``no_contact``) - the first user of a table never fills it;
* two people with one name stay two people, told apart by identity;
* the dialog is read from the database and reaches nothing else.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.main import create_app
from app.models.record_facts import IncidentFirstResponse
from app.models.servicenow_plans import (
    PHONE_EMPTY,
    PHONE_KNOWN,
    PHONE_UNKNOWN,
    USER_NOT_FOUND,
    USER_RESOLVED,
    ServiceNowUser,
)
from app.services.dashboards import contacts
from app.services.record_facts import first_response_evidence
from app.services.servicenow.registry import get_registry, use_registry
from tests.schema.test_record_dialog import MOMENT, incident, problem, request, save

pytestmark = pytest.mark.integration

CHECKED = MOMENT + timedelta(hours=1)
CALLER = "c" * 32
OTHER = "d" * 32


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(text("DELETE FROM servicenow_users"))
            connection.execute(
                text(
                    "TRUNCATE incident, problem, sc_req_item, request_variables, "
                    "incident_first_responses, record_classifications RESTART IDENTITY CASCADE"
                )
            )

    empty()
    yield
    empty()


@pytest.fixture(autouse=True)
def _the_people_plan_is_on() -> Iterator[None]:
    """The registry has switched the people plan off (2026-11-06); what is pinned here is the
    contract of a dialog that reads the plan's result, so it is switched on for these tests."""
    source = dataclasses.replace(get_registry().source("sys_user"), enabled=True)
    with use_registry(sys_user=source):
        yield


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


@pytest.fixture
def client(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    session = factory()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    session.close()


def user(
    factory: sessionmaker[Session],
    sys_id: str = CALLER,
    *,
    name: str | None = "Beth Levi",
    phone: str | None = "0529999999",
    phone_state: str = PHONE_KNOWN,
    resolution: str = USER_RESOLVED,
) -> None:
    save(
        factory,
        ServiceNowUser(
            sys_id=sys_id,
            name=name,
            mobile_phone=phone,
            phone_state=phone_state,
            resolution=resolution,
            source_updated_at=MOMENT,
            checked_through=CHECKED,
        ),
    )


def dialog(client: TestClient, kind: str, identity: str) -> dict[str, Any]:
    response = client.get(f"/api/analytics/{kind}/record/{identity}")
    assert response.status_code == 200
    return response.json()


def only(body: dict[str, Any]) -> dict[str, Any]:
    assert len(body["contacts"]) == 1
    return body["contacts"][0]


class TestATicketsCaller:
    def test_the_persons_own_row_wins_over_the_snapshot(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, caller_id=CALLER)  # snapshot: Beth Caller / 0501234567
        user(factory)

        shown = only(dialog(client, "incidents", identity))

        assert shown["role"] == "caller" and shown["state"] == contacts.RESOLVED
        assert (shown["name"], shown["phone"]) == ("Beth Levi", "0529999999")
        assert (shown["name_source"], shown["phone_source"]) == ("user", "user")
        assert shown["as_of"] == CHECKED.isoformat()

    def test_a_phone_cleared_at_the_source_is_not_replaced_by_the_snapshot(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, caller_id=CALLER)
        user(factory, phone=None, phone_state=PHONE_EMPTY)

        shown = only(dialog(client, "incidents", identity))

        assert shown["state"] == contacts.PHONE_UNAVAILABLE
        assert shown["phone"] is None and shown["name"] == "Beth Levi"

    def test_a_phone_the_source_never_returned_falls_back_to_the_marked_snapshot(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, caller_id=CALLER)
        user(factory, phone=None, phone_state=PHONE_UNKNOWN)

        shown = only(dialog(client, "incidents", identity))

        assert shown["phone"] == "0501234567" and shown["phone_source"] == "snapshot"
        assert shown["name_source"] == "user"

    def test_a_person_not_read_yet_shows_the_snapshot_and_says_pending(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, caller_id=CALLER)

        shown = only(dialog(client, "incidents", identity))

        assert shown["state"] == contacts.PENDING
        assert (shown["name"], shown["phone"]) == ("Beth Caller", "0501234567")
        assert shown["name_source"] == shown["phone_source"] == "snapshot"
        assert shown["as_of"] == MOMENT.isoformat()

    def test_a_person_the_instance_did_not_return_is_not_found(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, caller_id=CALLER)
        user(factory, name=None, phone=None, resolution=USER_NOT_FOUND, phone_state=PHONE_UNKNOWN)

        shown = only(dialog(client, "incidents", identity))

        assert shown["state"] == contacts.NOT_FOUND and shown["name"] == "Beth Caller"

    def test_a_record_that_names_nobody_says_so_and_borrows_nobody(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        user(factory, OTHER, name="First User In The Table")
        identity = incident(factory, attributes={})

        shown = only(dialog(client, "incidents", identity))

        assert shown["state"] == contacts.NO_CONTACT
        assert shown["name"] is None and shown["phone"] is None

    def test_two_people_with_one_name_are_told_apart_by_identity(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        user(factory, CALLER, name="Dana Levi", phone="0501111111")
        user(factory, OTHER, name="Dana Levi", phone="0522222222")
        first = incident(factory, "a", caller_id=CALLER)
        second = incident(factory, "b", caller_id=OTHER)

        one = only(dialog(client, "incidents", first))
        two = only(dialog(client, "incidents", second))

        assert (one["phone"], two["phone"]) == ("0501111111", "0522222222")


class TestARequestsRequester:
    def test_the_identity_comes_from_the_registry_attribute(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = request(
            factory,
            attributes={
                "requester_id": {"value": CALLER, "label": "Dana"},
                "requester_name": "Dana",
            },
        )
        user(factory, name="Dana Cohen", phone="0527777777")

        shown = only(dialog(client, "requests", identity))

        assert shown["role"] == "requester" and shown["state"] == contacts.RESOLVED
        assert (shown["name"], shown["phone"]) == ("Dana Cohen", "0527777777")

    def test_the_pdis_own_column_is_read_too(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = request(factory, requested_for=CALLER)
        user(factory, name="Dana Cohen", phone="0527777777")

        shown = only(dialog(client, "requests", identity))

        assert shown["name"] == "Dana Cohen"

    def test_a_request_with_a_name_but_no_identity_shows_the_snapshot_name(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = request(factory)  # attributes: requester_name = Dana, no identity

        shown = only(dialog(client, "requests", identity))

        assert shown["state"] == contacts.PENDING and shown["name"] == "Dana"
        assert shown["phone"] is None


class TestAProblem:
    def test_a_problem_names_nobody_and_says_so(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        user(factory, OTHER, name="First User In The Table")
        identity = problem(factory)

        shown = only(dialog(client, "problems", identity))

        assert shown["state"] == contacts.NO_CONTACT and shown["name"] is None


class TestTheUnit:
    def test_the_contact_is_built_without_any_network(self, factory: sessionmaker[Session]) -> None:
        user(factory, name="  Spaced  ", phone="  0501234567 ")

        with factory() as session:
            found = contacts.contact(
                session,
                role="caller",
                user_id=CALLER,
                snapshot_as_of=datetime(2026, 1, 1, tzinfo=UTC),
            )

        assert (found.name, found.phone) == ("Spaced", "0501234567")


class TestTheFirstAnswerHistory:
    """The incident dialog says which of four statements the stored facts can make."""

    def stored(
        self, factory: sessionmaker[Session], identity: str, at: datetime | None, *, verified: bool
    ) -> None:
        save(
            factory,
            IncidentFirstResponse(
                incident_sys_id=identity,
                first_response_at=at,
                checked_at=CHECKED,
                cohort="urgent_incidents",
                **(first_response_evidence.verified_columns() if verified else {}),
            ),
        )

    def test_a_journal_that_was_never_read_is_unknown_not_unanswered(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory)

        assert dialog(client, "incidents", identity)["first_response_history"] == "unknown_history"

    def test_a_whole_journal_with_nobody_in_it_is_unanswered(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory)
        self.stored(factory, identity, None, verified=True)

        body = dialog(client, "incidents", identity)

        assert body["first_response_history"] == "no_response_with_complete_coverage"
        assert body["first_response_at"] is None

    def test_an_answer_the_read_can_vouch_for_is_the_first(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory)
        self.stored(factory, identity, MOMENT + timedelta(minutes=7), verified=True)

        body = dialog(client, "incidents", identity)

        assert body["first_response_history"] == "known_first_response"
        assert body["first_response_at"] is not None

    def test_an_answer_that_cannot_be_vouched_for_is_only_the_earliest_seen(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory)
        self.stored(factory, identity, MOMENT + timedelta(minutes=7), verified=False)

        body = dialog(client, "incidents", identity)

        assert body["first_response_history"] == "earliest_observed_only"
        assert body["first_response_at"] is None
