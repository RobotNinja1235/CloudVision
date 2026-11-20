"""What the registry adds to the mirror's one read per table, and how it is stored.

``config/servicenow_schema.toml`` says which extra fields the incident, problem and request reads
carry. They ride on the request each table already gets - no request of their own - and land in
typed columns (what is filtered and grouped on) or in the table's JSONB ``attributes`` (what the
dialog shows), merged key by key:

* a key the response **did not carry** leaves the stored value alone;
* a key it carried **empty** clears it;
* ``0`` and ``false`` are values;
* a phone number stays text (the leading zero and the ``+`` are part of it);
* a field the owner turned off (``fetch = false``) is not asked for and what was stored is not
  overwritten.

Real PostgreSQL; the mirror cycle runs against a mock instance counted at the transport.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.servicenow import registry
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from tests.schema.test_incremental_sync import (
    OWNER_DATASETS,
    OWNER_TABLES,
    PagedInstance,
    change_record,
    make_service,
    owner_incident,
    owner_problem,
    owner_request_item,
    owner_row,
    owner_world,
    pair_value,
    seed_watermark,
    sys_id,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def sync_schema(discovery: dict[str, Any]) -> Any:
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    """The sync commits, so state is cleaned around each test."""

    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM change_state_history"))
            connection.execute(text("DELETE FROM source_records"))
            connection.execute(text("DELETE FROM sync_state"))
            connection.execute(text("DELETE FROM source_imports"))
            for table in ("change_request", "incident", "problem", "sc_req_item"):
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list
            connection.execute(text("DELETE FROM sync_runs"))

    wipe()
    yield
    wipe()


LATER = pair_value("2026-08-19 12:04:00", "2026-08-19 12:04:00")


def company() -> Any:
    return registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY))


def cycle(
    instance: PagedInstance,
    session_factory: sessionmaker[Session],
    sync_schema: Any,
    *,
    datasets: list[LogicalDataset] | None = None,
) -> None:
    seed_watermark(session_factory, *OWNER_TABLES)
    make_service(instance, session_factory, sync_schema).sync_all(
        datasets=datasets or OWNER_DATASETS
    )


def asked(instance: PagedInstance, table: str) -> set[str]:
    [request] = [r for r in instance.requests if r.url.path.endswith(f"/{table}")]
    return set(request.url.params["sysparm_fields"].split(","))


def incident_with(**fields: Any) -> dict[str, Any]:
    return owner_incident(**fields)


class TestTheExtraFieldsRideOnTheReadTheTableAlreadyGets:
    def test_the_incident_read_carries_the_dot_walked_caller_and_the_dialog_fields(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = PagedInstance(owner_world())

        cycle(instance, session_factory, sync_schema)

        fields = asked(instance, "incident")
        assert {"caller_id.name", "caller_id.mobile_phone", "caller_id.user_name"} <= fields
        assert {"u_how_does_it_affect_your_business", "u_service_provider"} <= fields
        assert {"u_shared_group", "category", "u_environment"} <= fields
        # Still one read per table: nothing was added as a request of its own.
        assert sorted(r.url.path.rsplit("/", 1)[-1] for r in instance.requests) == sorted(
            OWNER_TABLES
        )

    def test_the_catalogue_name_and_the_requester_are_dot_walked_in_the_request_read(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = PagedInstance(owner_world())

        cycle(instance, session_factory, sync_schema)

        fields = asked(instance, "sc_req_item")
        assert "cat_item.name" in fields
        assert {
            "u_requested_for",
            "u_requested_for.name",
            "u_requested_for.mobile_phone",
            "variables.cluster",
            "variables.u_project",
            "variables.requested_cpu",
            "variables.requested_ram",
            "variables.requested_block_storage",
            "variables.requested_object_storage",
        } <= fields
        # The person is the request's own column, and nothing else's (the owner, 2026-11-07):
        # neither the standard column nor a variable of that name.
        assert not {"requested_for.name", "requested_for.mobile_phone", "requested_for"} & fields
        assert not any(name.startswith("variables.requested_for") for name in fields)
        # The project is a variable now, not a column.
        assert "u_project" not in fields

    def test_the_company_asks_for_the_same_variables_and_never_the_old_columns(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = PagedInstance(owner_world())

        with company():
            cycle(instance, session_factory, sync_schema)

        fields = asked(instance, "sc_req_item")
        assert {
            "u_requested_for.name",
            "u_requested_for.mobile_phone",
            "variables.cluster",
            "variables.u_project",
        } <= fields
        assert not any(name.startswith("variables.requested_for") for name in fields)
        assert not {"requested_for.name", "requested_for.mobile_phone"} & fields

    def test_assigned_to_and_stage_are_not_asked_of_a_request(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = PagedInstance(owner_world())

        cycle(instance, session_factory, sync_schema)

        fields = asked(instance, "sc_req_item")
        assert "assigned_to" not in fields and "stage" not in fields
        # The incident keeps its assignee: only the request dropped it.
        assert "assigned_to" in asked(instance, "incident")

    def test_the_body_fields_nobody_has_named_are_not_guessed(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = PagedInstance(owner_world())

        with company():
            cycle(instance, session_factory, sync_schema)

        fields = asked(instance, "incident")
        # Unresolved bindings: no invented name reaches the instance.
        assert not any("what_happened" in name or "how_can_we_help" in name for name in fields)

    def test_the_company_problem_read_asks_for_internal_info_and_its_siblings(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = PagedInstance(owner_world())

        with company():
            cycle(instance, session_factory, sync_schema)

        fields = asked(instance, "problem")
        assert {"u_internal_info", "cmdb_ci", "u_affected_services", "u_impact"} <= fields
        assert {"u_reason_incident", "u_reason_incidents", "work_start", "work_end"} <= fields
        # Two different fields: the choice and its details text.
        assert "u_reason_incident" in fields and "u_reason_incidents" in fields

    def test_watch_lists_and_the_chatbot_log_are_never_asked(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = PagedInstance(owner_world())

        with company():
            cycle(instance, session_factory, sync_schema)

        for table in ("incident", "problem", "sc_req_item"):
            fields = asked(instance, table)
            assert not {"watch_list", "u_subscribed_groups", "u_subscribed_users"} & fields
            assert "u_chatbot_conversation_log" not in fields

    def test_display_values_are_asked_so_a_reference_keeps_its_label(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = PagedInstance(owner_world())

        cycle(instance, session_factory, sync_schema)

        for request in instance.requests:
            assert request.url.params.get("sysparm_display_value") == "all"


class TestAttributesAreStoredByKey:
    def test_the_caller_is_stored_as_text_with_the_phones_zero_and_plus(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = incident_with(
            **{
                "caller_id.name": pair_value("Beth Caller", "Beth Caller"),
                "caller_id.mobile_phone": pair_value("0501234567", "0501234567"),
                "caller_id.user_name": pair_value("Beth.Caller", "Beth.Caller"),
            }
        )

        cycle(PagedInstance(owner_world(incident=record)), session_factory, sync_schema)

        attributes = owner_row(db, "incident", "attributes").attributes
        assert attributes["caller_name"] == "Beth Caller"
        assert attributes["caller_phone"] == "0501234567"
        assert attributes["caller_user_name"] == "Beth.Caller"

    def test_a_plus_prefixed_phone_stays_text(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = incident_with(**{"caller_id.mobile_phone": pair_value("+972501234567", "x")})

        cycle(PagedInstance(owner_world(incident=record)), session_factory, sync_schema)

        assert owner_row(db, "incident", "attributes").attributes["caller_phone"] == (
            "+972501234567"
        )

    def test_a_key_the_response_did_not_carry_leaves_the_stored_value_alone(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        first = incident_with(**{"caller_id.mobile_phone": pair_value("0501234567", "0501234567")})
        cycle(PagedInstance(owner_world(incident=first)), session_factory, sync_schema)
        later = incident_with(sys_updated_on=LATER, **{"caller_id.mobile_phone": None})

        cycle(PagedInstance(owner_world(incident=later)), session_factory, sync_schema)

        assert owner_row(db, "incident", "attributes").attributes["caller_phone"] == "0501234567"

    def test_a_key_it_carried_empty_clears_the_value(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        first = incident_with(**{"caller_id.mobile_phone": pair_value("0501234567", "0501234567")})
        cycle(PagedInstance(owner_world(incident=first)), session_factory, sync_schema)
        later = incident_with(
            sys_updated_on=LATER, **{"caller_id.mobile_phone": pair_value("", "")}
        )

        cycle(PagedInstance(owner_world(incident=later)), session_factory, sync_schema)

        attributes = owner_row(db, "incident", "attributes").attributes
        assert attributes["caller_phone"] is None

    def test_another_key_is_not_disturbed_by_a_partial_response(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        first = incident_with(
            **{
                "caller_id.name": pair_value("Beth Caller", "Beth Caller"),
                "caller_id.mobile_phone": pair_value("0501234567", "x"),
            }
        )
        cycle(PagedInstance(owner_world(incident=first)), session_factory, sync_schema)
        later = incident_with(
            sys_updated_on=LATER,
            **{"caller_id.name": None, "caller_id.mobile_phone": pair_value("0529999999", "x")},
        )

        cycle(PagedInstance(owner_world(incident=later)), session_factory, sync_schema)

        attributes = owner_row(db, "incident", "attributes").attributes
        assert attributes == {
            **attributes,
            "caller_name": "Beth Caller",
            "caller_phone": "0529999999",
        }

    def test_a_row_with_nothing_for_the_registry_has_an_empty_object_not_null(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        cycle(PagedInstance(owner_world()), session_factory, sync_schema)

        for table in ("incident", "problem", "sc_req_item"):
            assert owner_row(db, table, "attributes").attributes is not None

    def test_a_multi_valued_field_keeps_its_values_and_its_label(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = incident_with(
            u_service_provider=pair_value("openshift,openstack", "Openshift,Openstack")
        )

        cycle(PagedInstance(owner_world(incident=record)), session_factory, sync_schema)

        provider = owner_row(db, "incident", "attributes").attributes["service_provider"]
        assert provider == {"values": ["openshift", "openstack"], "label": "Openshift,Openstack"}

    def test_a_reference_keeps_the_label_the_instance_sent(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = incident_with(u_shared_group=pair_value("g" * 32, "Platform Team"))

        cycle(PagedInstance(owner_world(incident=record)), session_factory, sync_schema)

        group = owner_row(db, "incident", "attributes").attributes["shared_group"]
        assert group == {"value": "g" * 32, "label": "Platform Team"}

    def test_the_catalogue_item_name_is_kept_without_a_catalogue_lookup(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = owner_request_item(**{"cat_item.name": pair_value("Increase CPU", "Increase CPU")})

        cycle(PagedInstance(owner_world(request_item=record)), session_factory, sync_schema)

        assert owner_row(db, "sc_req_item", "attributes").attributes["catalog_item_name"] == (
            "Increase CPU"
        )

    def test_the_requester_name_and_phone_come_from_the_dot_walk(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = owner_request_item(
            **{
                "u_requested_for.name": pair_value("Dana Requester", "Dana Requester"),
                "u_requested_for.mobile_phone": pair_value("0521111111", "0521111111"),
            }
        )

        cycle(PagedInstance(owner_world(request_item=record)), session_factory, sync_schema)

        attributes = owner_row(db, "sc_req_item", "attributes").attributes
        assert attributes["requester_name"] == "Dana Requester"
        assert attributes["requester_phone"] == "0521111111"

    def test_the_company_requester_is_read_from_the_same_column(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = owner_request_item(
            **{
                "u_requested_for.name": pair_value("Dana Requester", "Dana Requester"),
                "u_requested_for.mobile_phone": pair_value("0521111111", "0521111111"),
            }
        )

        with company():
            cycle(PagedInstance(owner_world(request_item=record)), session_factory, sync_schema)

        attributes = owner_row(db, "sc_req_item", "attributes").attributes
        assert attributes["requester_name"] == "Dana Requester"
        assert attributes["requester_phone"] == "0521111111"

    def test_the_budget_variables_are_kept_as_the_text_they_arrived_as(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Read by name in the request's own read (2026-11-07); a decimal's zero is text."""
        record = owner_request_item(
            **{
                "variables.requested_cpu": pair_value("110", "110"),
                "variables.requested_ram": pair_value("0.0", "0.0"),
                "variables.requested_block_storage": pair_value("20", "20"),
            }
        )

        cycle(PagedInstance(owner_world(request_item=record)), session_factory, sync_schema)

        attributes = owner_row(db, "sc_req_item", "attributes").attributes
        assert attributes["requested_cpu"] == "110"
        assert attributes["requested_ram"] == "0.0"
        assert attributes["requested_block_storage"] == "20"
        # Not carried by this response: nothing is said about it.
        assert "requested_object_storage" not in attributes

    def test_a_budget_variable_returned_empty_clears_it_and_one_not_returned_is_left_alone(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        first = owner_request_item(
            **{
                "variables.requested_cpu": pair_value("110", "110"),
                "variables.requested_ram": pair_value("64", "64"),
            }
        )
        cycle(PagedInstance(owner_world(request_item=first)), session_factory, sync_schema)
        later = owner_request_item(
            sys_updated_on=LATER,
            **{"variables.requested_cpu": pair_value("", "")},
        )

        cycle(PagedInstance(owner_world(request_item=later)), session_factory, sync_schema)

        attributes = owner_row(db, "sc_req_item", "attributes").attributes
        assert attributes["requested_cpu"] is None
        assert attributes["requested_ram"] == "64"

    def test_the_parent_of_the_requests_group_comes_with_the_request(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """2026-11-07: the support group's children are told from every other team by the parent the
        request's own read returns (``assignment_group.parent``) - no group table is asked."""
        record = owner_request_item(**{"assignment_group.parent": pair_value("s" * 32, "CTS")})

        cycle(PagedInstance(owner_world(request_item=record)), session_factory, sync_schema)

        parent = owner_row(db, "sc_req_item", "attributes").attributes["group_parent"]
        assert parent == {"value": "s" * 32, "label": "CTS"}

    def test_a_group_whose_parent_is_returned_empty_is_stored_as_none(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        first = owner_request_item(**{"assignment_group.parent": pair_value("s" * 32, "CTS")})
        cycle(PagedInstance(owner_world(request_item=first)), session_factory, sync_schema)
        later = owner_request_item(
            sys_updated_on=LATER, **{"assignment_group.parent": pair_value("", "")}
        )

        cycle(PagedInstance(owner_world(request_item=later)), session_factory, sync_schema)

        # Read, and the group has none: the key is there, holding null (a customer's team) -
        # which is not the same as a request whose read never carried the field.
        attributes = owner_row(db, "sc_req_item", "attributes").attributes
        assert "group_parent" in attributes and attributes["group_parent"] is None

    def test_a_response_that_did_not_carry_the_parent_leaves_the_stored_one_alone(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        first = owner_request_item(**{"assignment_group.parent": pair_value("s" * 32, "CTS")})
        cycle(PagedInstance(owner_world(request_item=first)), session_factory, sync_schema)
        silent = owner_request_item(sys_updated_on=LATER)

        cycle(PagedInstance(owner_world(request_item=silent)), session_factory, sync_schema)

        kept = owner_row(db, "sc_req_item", "attributes").attributes["group_parent"]
        assert kept == {"value": "s" * 32, "label": "CTS"}

    def test_the_project_variable_keeps_its_identity_and_its_name(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = owner_request_item(**{"variables.u_project": pair_value("p" * 32, "Atlas")})

        cycle(PagedInstance(owner_world(request_item=record)), session_factory, sync_schema)

        stored = owner_row(db, "sc_req_item", "u_project, u_project_name")
        assert (stored.u_project, stored.u_project_name) == ("p" * 32, "Atlas")

    def test_the_cluster_is_kept_by_its_display_text(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        # A choice variable: the stored value is its key, the screen says its label.
        record = owner_request_item(
            **{"variables.cluster": pair_value("k8s_prod", "Kubernetes Prod")}
        )

        cycle(PagedInstance(owner_world(request_item=record)), session_factory, sync_schema)

        assert owner_row(db, "sc_req_item", "cluster").cluster == "Kubernetes Prod"


class TestProblemFields:
    def test_a_false_answer_is_stored_as_false_not_as_missing(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = owner_problem(
            u_monitor=pair_value("false", "false"),
            u_allow_show_report=pair_value("0", "false"),
            u_problem_happened_in_the_past=pair_value("true", "true"),
            u_past_problem_date=pair_value("2026-03-02", "02/03/2026"),
        )

        with company():
            cycle(PagedInstance(owner_world(problem=record)), session_factory, sync_schema)

        attributes = owner_row(db, "problem", "attributes").attributes
        assert attributes["monitored"] is False
        assert attributes["allow_show_report"] is False
        assert attributes["happened_in_the_past"] is True
        assert attributes["past_problem_date"] == "2026-03-02"

    def test_a_date_and_a_time_in_a_date_field_is_kept_as_text_and_does_not_stop_the_table(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """The development PDI keeps ``2026-09-02 00:47:50`` where the registry declares a date.

        That one value failed the whole problem read every hour from 17 October. Now the field is
        kept as the text it arrived as, flagged, the rest of the record is stored, the run
        succeeds - and a later read with a proper date takes the flag away.
        """
        record = owner_problem(
            u_monitor=pair_value("false", "false"),
            u_problem_happened_in_the_past=pair_value("true", "true"),
            u_past_problem_date=pair_value("2026-09-02 00:47:50", "02/09/2026 00:47:50"),
        )

        with company():
            cycle(PagedInstance(owner_world(problem=record)), session_factory, sync_schema)

        attributes = owner_row(db, "problem", "attributes").attributes
        assert attributes["past_problem_date"] == {
            "value": "2026-09-02 00:47:50",
            "quality": "unreadable",
        }
        assert attributes["monitored"] is False
        assert attributes["happened_in_the_past"] is True
        runs = (
            db.execute(text("SELECT status FROM sync_runs WHERE source_table = 'problem'"))
            .scalars()
            .all()
        )
        assert runs == ["succeeded"]

        later = owner_problem(
            sys_updated_on=LATER,
            u_problem_happened_in_the_past=pair_value("true", "true"),
            u_past_problem_date=pair_value("2026-09-02", "02/09/2026"),
        )
        with company():
            cycle(PagedInstance(owner_world(problem=later)), session_factory, sync_schema)

        db.expire_all()
        assert (
            owner_row(db, "problem", "attributes").attributes["past_problem_date"] == "2026-09-02"
        )

    def test_the_impact_list_is_the_problem_impact_and_not_the_incident_one(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = owner_problem(u_impact=pair_value("1,3", "איטיות,השבתה מלאה"))

        with company():
            cycle(PagedInstance(owner_world(problem=record)), session_factory, sync_schema)

        assert owner_row(db, "problem", "attributes").attributes["impact_list"] == {
            "values": ["1", "3"],
            "label": "איטיות,השבתה מלאה",
        }
        assert owner_row(db, "incident", "impact").impact is not None  # the incident's own

    def test_the_reason_choice_and_its_details_text_are_two_fields(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = owner_problem(
            u_reason_incident=pair_value("3", "תקלה תשתיתית"),
            u_reason_incidents=pair_value("disk failure", "disk failure"),
        )

        with company():
            cycle(PagedInstance(owner_world(problem=record)), session_factory, sync_schema)

        row = owner_row(db, "problem", "u_reason_incident, attributes")
        assert row.u_reason_incident == "3"
        assert row.attributes["reason_details"] == "disk failure"

    def test_the_internal_info_and_the_real_start_and_end_are_typed_columns(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = owner_problem(
            u_internal_info=pair_value("<p>root cause pending</p>", "root cause pending"),
            work_start=pair_value("2026-03-02 08:00:00", "2026-03-02 11:00:00"),
            work_end=pair_value("2026-03-02 09:30:00", "2026-03-02 12:30:00"),
        )

        with company():
            cycle(PagedInstance(owner_world(problem=record)), session_factory, sync_schema)

        row = owner_row(db, "problem", "u_internal_info, work_start, work_end")
        assert row.u_internal_info == "<p>root cause pending</p>"
        assert row.work_start.isoformat() == "2026-03-02T08:00:00+00:00"
        assert row.work_end.isoformat() == "2026-03-02T09:30:00+00:00"

    def test_an_open_problem_has_no_end_and_none_is_made_up(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = owner_problem(
            work_start=pair_value("2026-03-02 08:00:00", "x"), work_end=pair_value("", "")
        )

        with company():
            cycle(PagedInstance(owner_world(problem=record)), session_factory, sync_schema)

        assert owner_row(db, "problem", "work_end").work_end is None


class TestOptionalColumnsTheInstanceMayLack:
    def test_a_company_column_the_response_does_not_carry_leaves_the_stored_value(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        first = incident_with(
            category=pair_value("question", "Question"), u_environment=pair_value("2", "Production")
        )
        cycle(PagedInstance(owner_world(incident=first)), session_factory, sync_schema)
        later = incident_with(sys_updated_on=LATER, category=None, u_environment=None)

        cycle(PagedInstance(owner_world(incident=later)), session_factory, sync_schema)

        row = owner_row(db, "incident", "category, u_environment")
        assert (row.category, row.u_environment) == ("question", "2")

    def test_a_column_returned_empty_clears_it(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        first = incident_with(u_environment=pair_value("2", "Production"))
        cycle(PagedInstance(owner_world(incident=first)), session_factory, sync_schema)
        later = incident_with(sys_updated_on=LATER, u_environment=pair_value("", ""))

        cycle(PagedInstance(owner_world(incident=later)), session_factory, sync_schema)

        assert owner_row(db, "incident", "u_environment").u_environment is None

    def test_the_category_keeps_its_spaces_and_slashes(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        record = incident_with(
            category=pair_value("usage/configuration issue", "Usage/Configuration Issue")
        )

        cycle(PagedInstance(owner_world(incident=record)), session_factory, sync_schema)

        assert owner_row(db, "incident", "category").category == "usage/configuration issue"

    def test_the_environment_is_the_raw_code_text(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        moments = ("2026-08-19 12:01:00", "2026-08-19 12:02:00")
        choices = (("2", "Production"), ("3", "I don't know / Not relevant"))
        for moment, (code, label) in zip(moments, choices, strict=True):
            record = incident_with(
                sys_updated_on=pair_value(moment, moment),
                u_environment=pair_value(code, label),
            )

            cycle(PagedInstance(owner_world(incident=record)), session_factory, sync_schema)

            assert owner_row(db, "incident", "u_environment").u_environment == code


class TestAFieldTheOwnerTurnedOff:
    def test_a_stored_assignee_on_a_request_is_not_overwritten(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """``assigned_to`` is not asked of a request any more; nothing is dropped, and the column
        is neither cleared nor filled by a later read."""
        record = owner_request_item(assigned_to=pair_value("a" * 32, "Old Assignee"))
        cycle(PagedInstance(owner_world(request_item=record)), session_factory, sync_schema)
        with session_factory() as session, session.begin():
            session.execute(text("UPDATE sc_req_item SET assigned_to = :a"), {"a": "z" * 32})
        later = owner_request_item(
            sys_updated_on=LATER, assigned_to=pair_value("b" * 32, "New Assignee")
        )

        cycle(PagedInstance(owner_world(request_item=later)), session_factory, sync_schema)

        assert owner_row(db, "sc_req_item", "assigned_to").assigned_to == "z" * 32


class TestTheActivityRecordsAddedFieldsRideTheChangeRead:
    """The three added form fields (the owner, 2026-11-04).

    ``u_operational_impact_selectbox``, ``u_affected_sites`` and ``u_merhav``. The Change mirror's
    thirteen typed columns are an exhaustive contract, so the three are registry ``attributes`` of
    ``change_request`` - asked for in the one read the table already gets (a glide list arrives as
    its raw values and its display text together, so the datacenter table is never imported) and
    merged key by key like every other registry field.
    """

    SITES = f"{sys_id('b')},{sys_id('c')}"

    @staticmethod
    def record(updated: str, **fields: Any) -> dict[str, Any]:
        record = change_record("a", updated=updated, number="CHG0030061")
        record.update(fields)
        return record

    def cycle(
        self, record: dict[str, Any], session_factory: sessionmaker[Session], sync_schema: Any
    ) -> PagedInstance:
        instance = PagedInstance({"change_request": [[record]]})
        seed_watermark(session_factory, "change_request")
        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )
        return instance

    def full(self, updated: str = "2026-08-19 12:01:00") -> dict[str, Any]:
        return self.record(
            updated,
            u_operational_impact_selectbox=pair_value("9,12", "השבתה מלאה, סיכון להשפעה"),
            u_affected_sites=pair_value(self.SITES, "Region Eyal, Region Dafna"),
            u_merhav=pair_value("1", "נוק האוט הממשלתי"),
        )

    def test_one_get_carries_them_and_they_are_stored_as_attributes(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        instance = self.cycle(self.full(), session_factory, sync_schema)

        # Still one read of the table - no request of its own, none for the datacenter table.
        assert [r.url.path.rsplit("/", 1)[-1] for r in instance.requests] == ["change_request"]
        assert instance.methods == {"GET"}
        assert {"u_operational_impact_selectbox", "u_affected_sites", "u_merhav"} <= asked(
            instance, "change_request"
        )
        assert owner_row(db, "change_request", "attributes").attributes == {
            "operational_impact": {"values": ["9", "12"], "label": "השבתה מלאה, סיכון להשפעה"},
            "affected_sites": {
                "values": [sys_id("b"), sys_id("c")],
                "label": "Region Eyal, Region Dafna",
            },
            "merhav": {"value": "1", "label": "נוק האוט הממשלתי"},
        }

    def test_the_typed_columns_are_untouched(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        self.cycle(self.full(), session_factory, sync_schema)

        row = owner_row(db, "change_request", "number, u_state, assignment_group")
        assert (row.number, row.u_state) == ("CHG0030061", -1)

    def test_a_later_read_that_does_not_carry_them_leaves_them_alone(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        self.cycle(self.full(), session_factory, sync_schema)

        # An instance without the fields (or an account that cannot read them) says nothing.
        self.cycle(
            self.record("2026-08-19 12:04:00", short_description="renamed"),
            session_factory,
            sync_schema,
        )

        row = owner_row(db, "change_request", "short_description, attributes")
        assert row.short_description == "renamed"
        assert row.attributes["merhav"] == {"value": "1", "label": "נוק האוט הממשלתי"}
        assert row.attributes["operational_impact"]["values"] == ["9", "12"]

    def test_a_field_returned_empty_clears_only_itself(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        self.cycle(self.full(), session_factory, sync_schema)

        self.cycle(
            self.record("2026-08-19 12:04:00", u_merhav=pair_value("", "")),
            session_factory,
            sync_schema,
        )

        attributes = owner_row(db, "change_request", "attributes").attributes
        assert attributes["merhav"] is None
        assert attributes["operational_impact"]["values"] == ["9", "12"]
        assert attributes["affected_sites"]["label"] == "Region Eyal, Region Dafna"
