"""The person a record's dialog shows, now that ``sys_user`` is not read (the owner, 2026-11-06).

The incident's request asks ``caller_id.name`` and ``caller_id.mobile_phone`` itself, a request's
asks ``variables.requested_for.name`` and ``.mobile_phone``: the person travels with the record. So
with the people plan off - the registry's default - that snapshot IS the contact: it is not
"pending" (nobody is going to read the person), it says it is the record's own copy and when the
record was last updated, and an old row of the user table, kept from when the plan ran, is not
looked at.

The contract of the plan itself, while it is on, is ``test_record_contacts.py``.
"""

# ruff: noqa: F811 - the fixtures of test_record_contacts are used by importing them

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow_plans import PHONE_KNOWN, USER_RESOLVED, ServiceNowUser
from app.services.dashboards import contacts
from app.services.servicenow.registry import get_registry
from tests.schema.test_record_contacts import (  # noqa: F401 - fixtures
    CALLER,
    CHECKED,
    _clean,
    client,
    dialog,
    factory,
    only,
)
from tests.schema.test_record_dialog import MOMENT, incident, problem, request, save

pytestmark = pytest.mark.integration


def stale_user_row(factory: sessionmaker[Session]) -> None:
    """What the plan left behind while it ran: a row that is not kept any more."""
    save(
        factory,
        ServiceNowUser(
            sys_id=CALLER,
            name="Beth Levi (old row)",
            mobile_phone="0529999999",
            phone_state=PHONE_KNOWN,
            resolution=USER_RESOLVED,
            source_updated_at=MOMENT,
            checked_through=CHECKED,
        ),
    )


class TestThePlanIsOffByDefault:
    def test_the_registry_does_not_read_sys_user(self) -> None:
        assert get_registry().source("sys_user").enabled is False
        assert contacts.people_are_read() is False


class TestATicketsCaller:
    def test_the_snapshot_is_the_contact_and_nothing_says_pending(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, caller_id=CALLER)  # snapshot: Beth Caller / 0501234567

        shown = only(dialog(client, "incidents", identity))

        assert shown["role"] == "caller" and shown["state"] == contacts.RESOLVED
        assert (shown["name"], shown["phone"]) == ("Beth Caller", "0501234567")
        # Said to be the record's own copy, true as of the record's last update.
        assert shown["name_source"] == shown["phone_source"] == contacts.SOURCE_SNAPSHOT
        assert shown["as_of"] == MOMENT.isoformat()

    def test_an_old_row_of_the_user_table_is_not_looked_at(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, caller_id=CALLER)
        stale_user_row(factory)

        shown = only(dialog(client, "incidents", identity))

        assert (shown["name"], shown["phone"]) == ("Beth Caller", "0501234567")
        assert shown["phone_source"] == contacts.SOURCE_SNAPSHOT

    def test_a_phone_the_record_carries_empty_is_unavailable_not_an_older_number(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(
            factory,
            caller_id=CALLER,
            attributes={"caller_name": "Beth Caller", "caller_phone": ""},
        )

        shown = only(dialog(client, "incidents", identity))

        assert shown["state"] == contacts.PHONE_UNAVAILABLE
        assert shown["name"] == "Beth Caller" and shown["phone"] is None

    def test_a_caller_the_read_brought_nothing_of_is_a_person_with_no_details(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, caller_id=CALLER, attributes={})

        shown = only(dialog(client, "incidents", identity))

        assert shown["state"] == contacts.PHONE_UNAVAILABLE
        assert shown["name"] is None and shown["phone"] is None and shown["as_of"] is None

    def test_a_record_that_names_nobody_still_says_so(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, attributes={})

        shown = only(dialog(client, "incidents", identity))

        assert shown["state"] == contacts.NO_CONTACT


class TestARequestsRequester:
    def test_the_requesters_snapshot_is_the_contact(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = request(
            factory,
            attributes={
                "requester_id": {"value": CALLER, "label": "Dana"},
                "requester_name": "Dana Cohen",
                "requester_phone": "0527777777",
            },
        )

        shown = only(dialog(client, "requests", identity))

        assert shown["role"] == "requester" and shown["state"] == contacts.RESOLVED
        assert (shown["name"], shown["phone"]) == ("Dana Cohen", "0527777777")
        assert shown["phone_source"] == contacts.SOURCE_SNAPSHOT

    def test_a_name_with_no_phone_is_shown_with_the_phone_unavailable(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = request(factory)  # attributes: requester_name = Dana, nothing else

        shown = only(dialog(client, "requests", identity))

        assert shown["state"] == contacts.PHONE_UNAVAILABLE
        assert shown["name"] == "Dana" and shown["phone"] is None


class TestAProblem:
    def test_a_problem_names_nobody_and_says_so(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = problem(factory)

        shown = only(dialog(client, "problems", identity))

        assert shown["state"] == contacts.NO_CONTACT


class TestTheUnit:
    def test_the_contact_is_built_from_the_snapshot_alone(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            built = contacts.contact(
                session,
                role="caller",
                user_id=CALLER,
                snapshot_name="  Spaced  ",
                snapshot_phone=" 0501234567 ",
                snapshot_as_of=MOMENT - timedelta(hours=1),
            )

        assert (built.name, built.phone) == ("Spaced", "0501234567")
        assert built.as_of == (MOMENT - timedelta(hours=1)).isoformat()

    def test_a_caller_may_ask_for_the_plans_contract_explicitly(
        self, factory: sessionmaker[Session]
    ) -> None:
        stale_user_row(factory)
        with factory() as session:
            built: Any = contacts.contact(
                session,
                role="caller",
                user_id=CALLER,
                snapshot_name="Beth Caller",
                snapshot_phone="0501234567",
                people_read=True,
            )

        assert built.name == "Beth Levi (old row)" and built.name_source == contacts.SOURCE_USER
