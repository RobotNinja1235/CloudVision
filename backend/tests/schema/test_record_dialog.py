"""The dialog a table row opens: only the fields that have content, from the registry.

Real PostgreSQL and the real routes (``/api/analytics/{incidents,requests,problems}/record/{id}``).
What is asserted is what the owner asked for in the dialog:

* each record shows **its own** fields - not the union of every kind of ticket or catalogue item -
  and no box for an empty one; ``0`` and ``false`` are shown;
* a ticket in the *question* category does not show the other categories' fields;
* a request lists its own form answers, in the form's order, from the one projection the hourly
  plan keeps; an answer that was cleared is gone, a secret is never listed, a technical payload is
  not shown, and two variables with one name are two lines;
* a request in a state the registry hides cannot be opened, not even by a link;
* the profile decides the vocabulary: Urgent is 4 in the company, a problem's text is its
  ``u_internal_info``, and 101 / 102 are one word;
* nothing here reaches ServiceNow - the dialog is read from the mirror.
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
from app.models.record_facts import RecordClassification
from app.models.servicenow import Incident, Problem, RequestItem, SysUserGroup
from app.models.servicenow_plans import RequestVariable
from app.services.servicenow import registry

pytestmark = pytest.mark.integration

MOMENT = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text(
                    "TRUNCATE incident, problem, sc_req_item, request_variables, "
                    "incident_first_responses, record_classifications RESTART IDENTITY CASCADE"
                )
            )
            connection.execute(text("DELETE FROM sys_user_group"))

    empty()
    yield
    empty()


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


@pytest.fixture
def company() -> Iterator[None]:
    with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
        yield


def software_group(factory: sessionmaker[Session]) -> str:
    """The assignment group "Software", mirrored the way a ticket's group is: identity and name."""
    identity = "9" * 32
    with factory() as session, session.begin():
        if session.get(SysUserGroup, identity) is None:
            session.add(SysUserGroup(sys_id=identity, name="Software", sys_updated_on=MOMENT))
    return identity


def save(factory: sessionmaker[Session], row: object) -> None:
    with factory() as session, session.begin():
        session.add(row)


def incident(factory: sessionmaker[Session], seed: str = "a", **fields: Any) -> str:
    values: dict[str, Any] = {
        "sys_id": seed * 32,
        "number": f"INC{seed * 6}",
        "short_description": "Cluster is slow",
        "sys_updated_on": MOMENT,
        "opened_at": MOMENT,
        "impact": 4,
        "state": 2,
        "category": "bug",
        "u_environment": "2",
        "attributes": {
            "caller_name": "Beth Caller",
            "caller_phone": "0501234567",
            "business_impact": "customers cannot log in",
            "service_provider": {"values": ["openshift"], "label": "Openshift"},
        },
        **fields,
    }
    save(factory, Incident(**values))
    return seed * 32


def request(factory: sessionmaker[Session], seed: str = "r", **fields: Any) -> str:
    values: dict[str, Any] = {
        "sys_id": seed * 32,
        "number": f"RITM{seed * 6}",
        "short_description": "Increase CPU",
        "sys_updated_on": MOMENT,
        "opened_at": MOMENT,
        "state": 2,
        "attributes": {"catalog_item_name": "Compute increase", "requester_name": "Dana"},
        **fields,
    }
    save(factory, RequestItem(**values))
    return seed * 32


def variable(
    factory: sessionmaker[Session],
    request_id: str,
    key: str,
    name: str,
    value: str | None,
    **fields: Any,
) -> None:
    values: dict[str, Any] = {
        "ownership_sys_id": key * 32,
        "request_sys_id": request_id,
        "variable_name": name,
        "value_kind": "text",
        "value_text": value,
        "is_empty": value in (None, ""),
        "masked": False,
        "ownership_updated_on": MOMENT,
        "option_updated_on": MOMENT,
        **fields,
    }
    save(factory, RequestVariable(**values))


def problem(factory: sessionmaker[Session], seed: str = "p", **fields: Any) -> str:
    values: dict[str, Any] = {
        "sys_id": seed * 32,
        "number": f"PRB{seed * 6}",
        "short_description": "Link flaps",
        "sys_updated_on": MOMENT,
        "opened_at": MOMENT,
        "state": 101,
        "u_internal_info": "INTERNAL account of the fault",
        "description": "STANDARD description",
        **fields,
    }
    save(factory, Problem(**values))
    return seed * 32


def fields_of(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["key"]: item for item in body["fields"]}


class TestATicket:
    def test_it_shows_its_fields_by_the_registry(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = incident(factory)

        response = client.get(f"/api/analytics/incidents/record/{identity}")

        assert response.status_code == 200
        shown = fields_of(response.json())
        assert shown["impact"]["value"]["text"] == "Urgent"
        assert shown["environment"]["value"]["text"] == "Production"
        assert shown["state"]["value"]["text"] == "בטיפול"
        assert shown["category"]["value"]["text"] == "Bug"
        assert shown["caller_phone"]["value"]["text"] == "0501234567"
        assert shown["business_impact"]["value"]["text"] == "customers cannot log in"
        assert shown["service_provider"]["value"]["items"] == ["Openshift"]

    def test_a_question_does_not_carry_the_other_categories_fields(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = incident(factory, category="question")

        shown = fields_of(client.get(f"/api/analytics/incidents/record/{identity}").json())

        assert "business_impact" not in shown and "service_provider" not in shown
        assert shown["category"]["value"]["text"] == "Question"

    def test_a_field_with_nothing_in_it_is_not_a_box(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = incident(factory, attributes={"caller_name": "Beth"})

        shown = fields_of(client.get(f"/api/analytics/incidents/record/{identity}").json())

        for key in ("caller_phone", "business_impact", "service_provider", "shared_group"):
            assert key not in shown

    def test_the_body_is_the_description_with_the_business_impact_two_lines_under_it(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = incident(
            factory,
            description="האתר איטי",
            attributes={"business_impact": "לקוחות לא מצליחים לשלם"},
        )

        body = client.get(f"/api/analytics/incidents/record/{identity}").json()

        assert body["description"] == "האתר איטי\n\nלקוחות לא מצליחים לשלם"
        assert body["names"]["description"] == "description + u_how_does_it_affect_your_business"
        assert body["unbound"] == []

    def test_every_text_of_the_body_is_two_lines_under_the_one_before(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = incident(
            factory,
            description="האתר איטי",
            attributes={
                "business_impact": "לקוחות לא מצליחים לשלם",
                "affected_resource": "db-01",
                "custom_variable_2": "אזור A",
                "custom_variable_3": "גרסה 4",
            },
        )

        body = client.get(f"/api/analytics/incidents/record/{identity}").json()

        assert body["description"] == (
            "האתר איטי\n\nלקוחות לא מצליחים לשלם\n\ndb-01\n\nאזור A\n\nגרסה 4"
        )
        assert body["names"]["description"] == (
            "description + u_how_does_it_affect_your_business + u_affected_resource"
            " + u_custom_variable_2 + u_custom_variable_3"
        )
        # They are joined to the body, never drawn as fields of their own.
        assert not {"affected_resource", "custom_variable_2", "custom_variable_3"} & set(
            fields_of(body)
        )

    def test_an_empty_text_leaves_no_gap_and_no_name(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = incident(
            factory,
            description="האתר איטי",
            attributes={
                "business_impact": "",
                "affected_resource": "db-01",
                "custom_variable_2": None,
                "custom_variable_3": "גרסה 4",
            },
        )

        body = client.get(f"/api/analytics/incidents/record/{identity}").json()

        assert body["description"] == "האתר איטי\n\ndb-01\n\nגרסה 4"
        assert body["names"]["description"] == (
            "description + u_affected_resource + u_custom_variable_3"
        )

    def test_the_teams_are_the_assignment_group_and_the_shared_groups_each_once(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = incident(
            factory,
            assignment_group=software_group(factory),
            attributes={"shared_group": {"value": "x" * 32, "label": "Software, Data"}},
        )

        body = client.get(f"/api/analytics/incidents/record/{identity}").json()

        assert body["team_names"] == ["Software", "Data"]
        assert body["names"]["team"] == "assignment_group + u_shared_group"

    def test_a_shared_group_may_arrive_as_a_list_a_reference_or_a_string(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        for seed, raw, expected in (
            (
                "b",
                ["Data", {"value": "y" * 32, "label": "Network"}],
                ["Software", "Data", "Network"],
            ),
            ("c", {"values": ["1", "2"], "labels": ["Data", "software"]}, ["Software", "Data"]),
            ("d", "Data", ["Software", "Data"]),
            ("e", {"value": "z" * 32, "label": ""}, ["Software"]),
            ("f", None, ["Software"]),
        ):
            attributes = {} if raw is None else {"shared_group": raw}
            identity = incident(
                factory,
                seed=seed,
                assignment_group=software_group(factory),
                attributes=attributes,
            )

            body = client.get(f"/api/analytics/incidents/record/{identity}").json()

            assert body["team_names"] == expected, (seed, raw)

    def test_with_no_business_impact_the_body_is_the_description_alone(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = incident(
            factory, description="האתר איטי", attributes={"caller_name": "Beth Caller"}
        )

        body = client.get(f"/api/analytics/incidents/record/{identity}").json()

        assert body["description"] == "האתר איטי"
        assert body["names"]["description"] == "description"

    def test_with_no_description_the_business_impact_is_the_body(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = incident(
            factory, description=None, attributes={"business_impact": "לקוחות לא מצליחים לשלם"}
        )

        body = client.get(f"/api/analytics/incidents/record/{identity}").json()

        assert body["description"] == "לקוחות לא מצליחים לשלם"

    def test_urgent_is_four_in_the_company_and_in_the_demonstration(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory)

        development = client.get(f"/api/analytics/incidents/record/{identity}").json()
        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
            company_view = client.get(f"/api/analytics/incidents/record/{identity}").json()

        for view in (development, company_view):
            assert view["impact"] == "urgent" and view["impact_label"] == "Urgent"

    def test_a_dialog_for_a_ticket_that_is_not_there_is_a_404(self, client: TestClient) -> None:
        assert client.get(f"/api/analytics/incidents/record/{'9' * 32}").status_code == 404


class TestARequest:
    @pytest.fixture
    def company(self) -> Iterator[None]:
        """The company's registry with the variables plan switched on: the shipped one has it off
        since 2026-11-07, and what is pinned here is what the dialog lists when the plan runs."""
        live = registry.load_registry(profile=registry.PROFILE_COMPANY)
        plan = dataclasses.replace(live.source("request_variables"), enabled=True)
        with registry.use_registry(live, request_variables=plan):
            yield

    def test_it_shows_its_own_variables_in_the_forms_order(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = request(factory)
        variable(factory, identity, "1", "ram", "16", variable_order=200, variable_label="Memory")
        variable(factory, identity, "2", "cpu", "8", variable_order=100, variable_label="CPU")

        body = client.get(f"/api/analytics/requests/record/{identity}").json()

        assert [(item["name"], item["label"]) for item in body["variables"]] == [
            ("cpu", "CPU"),
            ("ram", "Memory"),
        ]

    def test_two_requests_of_different_items_show_different_variables(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        first, second = request(factory, "a"), request(factory, "b")
        variable(factory, first, "1", "cpu", "8")
        variable(factory, second, "2", "bucket_name", "logs")

        names = {
            seed: [
                item["name"]
                for item in client.get(f"/api/analytics/requests/record/{identity}").json()[
                    "variables"
                ]
            ]
            for seed, identity in (("a", first), ("b", second))
        }

        assert names == {"a": ["cpu"], "b": ["bucket_name"]}

    def test_zero_and_false_are_listed_and_empty_answers_are_not(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = request(factory)
        variable(factory, identity, "1", "object_storage", "0", variable_order=1)
        variable(
            factory, identity, "2", "new_project", "false", value_kind="boolean", variable_order=2
        )
        variable(factory, identity, "3", "comments", "", variable_order=3)
        variable(factory, identity, "4", "reason", "   ", variable_order=4, is_empty=True)

        views = client.get(f"/api/analytics/requests/record/{identity}").json()["variables"]

        assert [(item["name"], item["value"]["text"]) for item in views] == [
            ("object_storage", "0"),
            ("new_project", "לא"),
        ]

    def test_an_answer_that_was_cleared_is_gone(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = request(factory)
        variable(factory, identity, "1", "cpu", "8")
        assert (
            len(client.get(f"/api/analytics/requests/record/{identity}").json()["variables"]) == 1
        )

        with factory() as session, session.begin():
            session.execute(text("UPDATE request_variables SET value_text = NULL, is_empty = true"))

        assert client.get(f"/api/analytics/requests/record/{identity}").json()["variables"] == []

    def test_a_secret_and_a_technical_payload_are_never_listed(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = request(factory)
        variable(factory, identity, "1", "admin_password", None, masked=True, is_empty=False)
        variable(factory, identity, "2", "d_metadata", '{"huge": "json"}')
        variable(factory, identity, "3", "cpu", "8")

        names = [
            item["name"]
            for item in client.get(f"/api/analytics/requests/record/{identity}").json()["variables"]
        ]

        assert names == ["cpu"]

    def test_two_variables_with_one_name_are_two_lines(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = request(factory)
        variable(factory, identity, "1", "disk", "10")
        variable(factory, identity, "2", "disk", "20")

        views = client.get(f"/api/analytics/requests/record/{identity}").json()["variables"]

        assert sorted(item["value"]["text"] for item in views) == ["10", "20"]

    def test_another_requests_variables_are_not_shown_here(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        mine, other = request(factory, "a"), request(factory, "b")
        variable(factory, other, "1", "cpu", "8")

        assert client.get(f"/api/analytics/requests/record/{mine}").json()["variables"] == []

    def test_its_fixed_part_is_the_request_itself(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = request(factory)

        body = client.get(f"/api/analytics/requests/record/{identity}").json()
        shown = fields_of(body)

        assert body["short_description"] == "Compute increase"
        assert body["names"]["short_description"] == "cat_item.name"
        assert "short_description" not in shown
        assert shown["catalog_item_name"]["value"]["text"] == "Compute increase"
        assert shown["requester_name"]["value"]["text"] == "Dana"
        assert shown["state"]["value"]["text"] == "בטיפול"
        assert "assigned_to" not in shown and "stage" not in shown

    @pytest.mark.parametrize("state", [4, 5])
    def test_a_request_in_a_hidden_state_cannot_be_opened(
        self, client: TestClient, factory: sessionmaker[Session], company: None, state: int
    ) -> None:
        identity = request(factory, state=state)

        assert client.get(f"/api/analytics/requests/record/{identity}").status_code == 404

    def test_it_comes_back_when_the_state_does(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = request(factory, state=5)
        assert client.get(f"/api/analytics/requests/record/{identity}").status_code == 404

        with factory() as session, session.begin():
            session.execute(text("UPDATE sc_req_item SET state = 2"))

        assert client.get(f"/api/analytics/requests/record/{identity}").status_code == 200


class TestAProblem:
    def test_its_text_is_the_internal_info_and_its_state_is_investigation(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        one, two = problem(factory, "a", state=101), problem(factory, "b", state=102)

        first = client.get(f"/api/analytics/problems/record/{one}").json()
        second = client.get(f"/api/analytics/problems/record/{two}").json()

        assert first["description"] == second["description"] == "INTERNAL account of the fault"
        assert fields_of(first)["state"]["value"]["text"] == "בתחקור"
        assert fields_of(second)["state"]["value"]["text"] == "בתחקור"
        assert fields_of(first)["state"]["value"]["raw"] == 101
        assert fields_of(second)["state"]["value"]["raw"] == 102

    def test_a_no_answer_is_shown_as_no_and_not_hidden(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = problem(
            factory,
            attributes={
                "monitored": False,
                "happened_in_the_past": False,
                "past_problem_date": "2026-03-02",
            },
        )

        shown = fields_of(client.get(f"/api/analytics/problems/record/{identity}").json())

        assert shown["monitored"]["value"]["text"] == "לא"
        assert shown["happened_in_the_past"]["value"]["text"] == "לא"
        assert "past_problem_date" not in shown

    def test_the_reason_and_the_impact_of_the_fault_are_said_in_words(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = problem(
            factory,
            u_reason_incident="3",
            attributes={
                "reason_details": "disk failure on node 7",
                "impact_list": {"values": ["1", "3"], "label": "x"},
                "service": {"value": "s" * 32, "label": "Object Storage"},
            },
        )

        shown = fields_of(client.get(f"/api/analytics/problems/record/{identity}").json())

        assert shown["reason"]["value"]["text"] == "תקלה תשתיתית"
        assert shown["reason_details"]["value"]["text"] == "disk failure on node 7"
        assert shown["impact_list"]["value"]["items"] == ["איטיות", "השבתה מלאה"]
        assert shown["service"]["value"]["text"] == "Object Storage"

    def test_the_real_start_and_end_are_times(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = problem(factory, work_start=MOMENT, work_end=MOMENT + timedelta(minutes=90))

        shown = fields_of(client.get(f"/api/analytics/problems/record/{identity}").json())

        assert shown["work_start"]["value"]["kind"] == "datetime"
        assert shown["work_end"]["value"]["text"] == (MOMENT + timedelta(minutes=90)).isoformat()

    # --- the description is the form's texts one under the other (the owner, 2026-10-27) ----------

    def test_the_description_is_the_texts_of_the_form_two_lines_apart(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = problem(
            factory,
            attributes={
                "operational_significance": "selected requests are delayed",
                "reason_details": "validation missed the second region",
            },
        )

        body = client.get(f"/api/analytics/problems/record/{identity}").json()

        # In the company the text of a problem is `u_internal_info`: it is the last of the three,
        # and the standard description is not part of it.
        assert body["description"] == (
            "selected requests are delayed\n\n"
            "validation missed the second region\n\n"
            "INTERNAL account of the fault"
        )
        assert body["names"]["description"] == (
            "u_details_of_operational_significance + u_reason_incidents + u_internal_info"
        )

    def test_in_the_development_instance_the_standard_description_comes_first(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = problem(
            factory,
            attributes={
                "operational_significance": "selected requests are delayed",
                "reason_details": "validation missed the second region",
            },
        )

        body = client.get(f"/api/analytics/problems/record/{identity}").json()

        assert body["description"] == (
            "STANDARD description\n\n"
            "selected requests are delayed\n\n"
            "validation missed the second region\n\n"
            "INTERNAL account of the fault"
        )
        assert body["names"]["description"] == (
            "description + u_details_of_operational_significance + u_reason_incidents"
            " + u_internal_info"
        )

    def test_an_empty_text_leaves_no_gap_and_no_name_in_a_problem_either(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = problem(
            factory,
            u_internal_info="   ",
            attributes={"operational_significance": "", "reason_details": "only this one"},
        )

        body = client.get(f"/api/analytics/problems/record/{identity}").json()

        assert body["description"] == "only this one"
        assert body["names"]["description"] == "u_reason_incidents"

    def test_a_problem_with_none_of_the_texts_has_no_description(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = problem(factory, u_internal_info=None, attributes={})

        assert (
            client.get(f"/api/analytics/problems/record/{identity}").json()["description"] is None
        )

    def test_a_text_the_registry_no_longer_fetches_is_no_longer_in_it(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        import dataclasses

        live = registry.get_registry().source("problem")
        identity = problem(factory, attributes={"reason_details": "gone from the form"})
        kept = tuple(
            dataclasses.replace(item, fetch=False, show=False)
            if item.key == "reason_details"
            else item
            for item in live.fields
        )

        with registry.use_registry(problem=dataclasses.replace(live, fields=kept)):
            body = client.get(f"/api/analytics/problems/record/{identity}").json()

        assert body["description"] == "INTERNAL account of the fault"
        assert body["names"]["description"] == "u_internal_info"

    # --- the service is the form's own (cmdb_ci) ------------------------------------------------

    def test_the_service_is_the_forms_cmdb_ci(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        identity = problem(
            factory, attributes={"service": {"value": "s" * 32, "label": "Operational Monitoring"}}
        )

        body = client.get(f"/api/analytics/problems/record/{identity}").json()

        assert body["service"] == "Operational Monitoring"
        assert body["names"]["service"] == "cmdb_ci"

    def test_the_column_an_older_mapping_filled_is_only_what_is_left(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        from app.models.servicenow import CmdbCiService

        with factory() as session, session.begin():
            session.add(
                CmdbCiService(
                    sys_id="c" * 32,
                    name="API Gateway",
                    sys_updated_on=MOMENT,
                    sys_created_on=MOMENT,
                )
            )
        try:
            old = problem(factory, "a", business_service="c" * 32)
            both = problem(
                factory,
                "b",
                business_service="c" * 32,
                attributes={"service": {"value": "d" * 32, "label": "Operational Monitoring"}},
            )
            nothing = problem(factory, "e")

            services = {
                seed: client.get(f"/api/analytics/problems/record/{identity}").json()["service"]
                for seed, identity in (("old", old), ("both", both), ("nothing", nothing))
            }
        finally:
            with factory() as session, session.begin():
                session.execute(
                    text("DELETE FROM cmdb_ci_service WHERE sys_id = :id"), {"id": "c" * 32}
                )

        # The form's service wins; the column answers only where the form has none; a reference
        # that arrived without a name is not shown as its identity.
        assert services == {
            "old": "API Gateway",
            "both": "Operational Monitoring",
            "nothing": None,
        }


def classify(
    factory: sessionmaker[Session], identity: str, label: str | None = "resources"
) -> None:
    """The model's accepted nature of a problem, as the nature job stores it."""
    save(
        factory,
        RecordClassification(
            source_table="problem",
            source_sys_id=identity,
            task="problem_nature",
            label=label,
            status="accepted" if label else "model_unavailable",
            input_fingerprint="f" * 64,
            classifier_version="pn-1",
            model_name="test-model",
            source_updated_at=MOMENT,
            classified_at=MOMENT,
        ),
    )


SERVICE_A = {"value": "a" * 32, "label": "Object Storage"}
SERVICE_B = {"value": "b" * 32, "label": "Block Storage"}


def fault(
    factory: sessionmaker[Session],
    seed: str,
    *,
    days_before: float = 0,
    service: dict[str, str] | str | None = SERVICE_A,
    nature: str | None = "resources",
    **fields: Any,
) -> str:
    """A problem that began `days_before` days before the subject (MOMENT), with its nature."""
    values: dict[str, Any] = {
        "number": f"PRB{seed * 6}",
        "short_description": f"fault {seed}",
        "opened_at": MOMENT - timedelta(days=days_before),
        "attributes": {} if service is None else {"service": service},
        **fields,
    }
    identity = problem(factory, seed, **values)
    if nature is not None:
        classify(factory, identity, nature)
    return identity


class TestTheSimilarProblems:
    """Were there problems like this one lately: the same service, the same nature, two months."""

    def read(self, client: TestClient, identity: str) -> dict[str, Any]:
        return client.get(f"/api/analytics/problems/record/{identity}").json()["similar"]

    def test_the_same_service_and_nature_in_the_two_months_before_it_began_are_found(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        subject = fault(factory, "a")
        older = fault(factory, "b", days_before=40)
        newer = fault(factory, "c", days_before=3, state=107)

        similar = self.read(client, subject)

        assert similar["state"] == "found" and similar["total"] == 2
        # The newest first, each with what a reader needs to recognise it.
        assert [item["sys_id"] for item in similar["items"]] == [newer, older]
        assert similar["items"][0]["number"] == "PRB" + "c" * 6
        assert similar["items"][0]["short_description"] == "fault c"
        assert similar["items"][0]["status_key"] == "resolved"
        assert similar["items"][1]["status_key"] == "investigating"
        assert similar["items"][0]["started_at"] == (MOMENT - timedelta(days=3)).isoformat()
        assert similar["window_end"] == MOMENT.isoformat()

    def test_another_service_another_nature_too_old_too_late_and_itself_are_not(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        subject = fault(factory, "a")
        fault(factory, "b", days_before=5, service=SERVICE_B)  # another service
        fault(factory, "c", days_before=5, nature="infrastructure")  # another nature
        fault(factory, "d", days_before=75)  # older than two months
        fault(factory, "e", days_before=-5)  # later than the subject: never a precedent
        fault(factory, "f", days_before=5, nature=None)  # not classified yet: no nature to compare

        similar = self.read(client, subject)

        assert similar["state"] == "none" and similar["total"] == 0 and similar["items"] == []
        assert similar["window_start"] is not None and similar["window_end"] is not None

    def test_the_fault_start_is_what_a_problem_began_at_and_the_opening_only_where_it_has_none(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        subject = fault(factory, "a", work_start=MOMENT)
        # Opened long after, but its fault began two days before the subject: that is when it began.
        began_before = fault(factory, "b", days_before=-30, work_start=MOMENT - timedelta(days=2))
        # Opened a day before, but its fault began a day after the subject: not a precedent.
        began_after = fault(factory, "c", days_before=1, work_start=MOMENT + timedelta(days=1))

        found = [item["sys_id"] for item in self.read(client, subject)["items"]]

        assert began_before in found and began_after not in found

    def test_a_reference_may_be_a_bare_identity_and_a_column_may_stand_in(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        subject = fault(factory, "a")
        bare = fault(factory, "b", days_before=2, service="a" * 32)
        by_column = fault(factory, "c", days_before=3, service=None, business_service="a" * 32)

        found = {item["sys_id"] for item in self.read(client, subject)["items"]}

        assert found == {bare, by_column}

    def test_it_says_why_it_cannot_be_answered_instead_of_saying_no(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        no_nature = fault(factory, "a", nature=None)
        no_service = fault(factory, "b", service=None)
        no_start = fault(factory, "c", opened_at=None)

        reasons = {
            seed: self.read(client, identity)
            for seed, identity in (
                ("nature", no_nature),
                ("service", no_service),
                ("start", no_start),
            )
        }

        assert {seed: (item["state"], item["reason"]) for seed, item in reasons.items()} == {
            "nature": ("unknown", "no_nature"),
            "service": ("unknown", "no_service"),
            "start": ("unknown", "no_start"),
        }
        assert all(item["total"] == 0 and item["items"] == [] for item in reasons.values())

    def test_the_count_is_exact_and_the_list_is_bounded(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        subject = fault(factory, "a")
        for index, seed in enumerate("bcdefghijklmnopqrstuvwxyz01"):
            fault(factory, seed, days_before=1 + index / 100)

        similar = self.read(client, subject)

        assert similar["total"] == 27
        assert len(similar["items"]) == 25

    def test_a_ticket_and_a_request_have_none(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        ticket = client.get(f"/api/analytics/incidents/record/{incident(factory)}").json()
        asked = client.get(f"/api/analytics/requests/record/{request(factory)}").json()

        assert ticket["similar"] is None and asked["similar"] is None


class TestThePersonsFieldsNameTheirSource:
    """The caller and the phone say where they come from when the names are asked for."""

    def test_a_ticket_names_its_callers_path(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        body = client.get(f"/api/analytics/incidents/record/{incident(factory)}").json()

        assert body["names"]["contact_name"] == "caller_id.name"
        assert body["names"]["contact_phone"] == "caller_id.mobile_phone"

    def test_a_request_names_its_u_requested_for_column_in_every_profile(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = request(factory)

        development = client.get(f"/api/analytics/requests/record/{identity}").json()["names"]
        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
            company_names = client.get(f"/api/analytics/requests/record/{identity}").json()["names"]

        for names in (development, company_names):
            assert names["contact_name"] == "u_requested_for.name"
            assert names["contact_phone"] == "u_requested_for.mobile_phone"

    def test_a_request_with_the_variables_plan_off_shows_no_old_answers_and_no_note(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        """The projection is old data once the variables are asked for by name: it is not listed as
        the form's answers, and the dialog is not told that reading the variables is off."""
        identity = request(factory)
        variable(factory, identity, "1", "bucket_name", "logs")

        body = client.get(f"/api/analytics/requests/record/{identity}").json()

        assert body["variables"] == [] and body["variables_coverage"] is None

    def test_a_problem_names_nobody(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        names = client.get(f"/api/analytics/problems/record/{problem(factory)}").json()["names"]

        assert "contact_name" not in names and "contact_phone" not in names


class TestAddingAndRemovingAFieldIsTheRegistrys:
    def test_a_field_added_to_the_registry_appears_without_code(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        import dataclasses

        live = registry.get_registry().source("incident")
        extra = registry.FieldDef(
            key="vip",
            type="boolean",
            store_kind="attributes",
            store_name="vip",
            label_he="לקוח VIP",
            source="u_vip",
            show=True,
            order=500,
            group="people",
        )
        identity = incident(factory, attributes={"vip": True})

        before = fields_of(client.get(f"/api/analytics/incidents/record/{identity}").json())
        with registry.use_registry(
            incident=dataclasses.replace(live, fields=(*live.fields, extra))
        ):
            after = fields_of(client.get(f"/api/analytics/incidents/record/{identity}").json())

        assert "vip" not in before
        assert after["vip"]["label"] == "לקוח VIP" and after["vip"]["value"]["text"] == "כן"

    def test_a_field_removed_from_the_registry_disappears_though_its_value_is_stored(
        self, client: TestClient, factory: sessionmaker[Session], company: None
    ) -> None:
        import dataclasses

        live = registry.get_registry().source("incident")
        identity = incident(factory)
        kept = tuple(
            dataclasses.replace(item, fetch=False, show=False)
            if item.key == "caller_phone"
            else item
            for item in live.fields
        )

        before = fields_of(client.get(f"/api/analytics/incidents/record/{identity}").json())
        with registry.use_registry(incident=dataclasses.replace(live, fields=kept)):
            after = fields_of(client.get(f"/api/analytics/incidents/record/{identity}").json())

        assert "caller_phone" in before and "caller_phone" not in after
        with factory() as session:
            stored = session.execute(text("SELECT attributes FROM incident")).scalar_one()
        assert stored["caller_phone"] == "0501234567"  # nothing was dropped, only no longer shown


class TestADevelopmentInstanceDoesNotFakeTheCompany:
    def test_a_company_only_field_is_simply_absent(
        self, client: TestClient, factory: sessionmaker[Session]
    ) -> None:
        identity = incident(factory, u_environment=None, category=None, attributes={})

        body = client.get(f"/api/analytics/incidents/record/{identity}").json()

        shown = fields_of(body)
        assert "environment" not in shown and "category" not in shown
        assert body["number"] and body["short_description"]
