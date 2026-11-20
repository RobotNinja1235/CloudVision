"""The registry of what is read from ServiceNow: loading, validating, resolving.

``config/servicenow_schema.toml`` is the one place a field, a choice list, a binding or a visibility
rule is declared. These tests pin what that file must keep saying (the company's choices, the
unresolved incident body, the sources that are off) and what the loader must refuse (a typo, a
credential, a binding nobody declared) - because a registry that quietly ignored a mistake is a
field that quietly does nothing.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.models.servicenow import ChangeRequest, Incident, Problem, RequestItem
from app.services.servicenow import registry as r
from app.services.servicenow import vocabulary
from app.services.servicenow.datasets import (
    CHANGE_SOURCE_CONTRACT,
    SERVICE_FIELDS,
    USER_GROUP_FIELDS,
)

COMPANY = r.load_registry(profile=r.PROFILE_COMPANY)
PDI = r.load_registry(profile=r.PROFILE_PDI)

MINIMAL = """
schema_version = 1
[profiles.company]
trust = "company_unverified"
[profiles.company.bindings]
who = "u_who"
[profiles.pdi_demo]
trust = "demo_only"
[profiles.pdi_demo.bindings]
who = ""
[choices.colour.default]
"1" = { label = "Red", key = "red" }
[sources.thing]
table = "thing"
dataset = "things"
managed_by = "registry"
[[sources.thing.fields]]
key = "name"
source = "name"
type = "string"
store = "attributes"
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "schema.toml"
    path.write_text(text, encoding="utf-8")
    return path


def broken(tmp_path: Path, replace: str, by: str, profile: str = "company") -> str:
    assert replace in MINIMAL, replace
    with pytest.raises(r.RegistryError) as raised:
        r.load_registry(write(tmp_path, MINIMAL.replace(replace, by)), profile)
    return str(raised.value)


class TestTheFileThatShips:
    def test_it_loads_in_both_profiles(self) -> None:
        assert COMPANY.profile == "company" and COMPANY.trust == "company_unverified"
        assert PDI.profile == "pdi_demo" and PDI.is_demo()

    def test_the_profile_follows_the_deployment_profile(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.core.config import get_settings

        monkeypatch.setenv("DEPLOYMENT_PROFILE", "development")
        monkeypatch.delenv("SERVICENOW_SCHEMA_PROFILE", raising=False)
        get_settings.cache_clear()
        r.clear_cache()
        try:
            assert r.get_registry().profile == "pdi_demo"
            monkeypatch.setenv("SERVICENOW_SCHEMA_PROFILE", "company")
            get_settings.cache_clear()
            r.clear_cache()
            assert r.get_registry().profile == "company"
        finally:
            monkeypatch.delenv("SERVICENOW_SCHEMA_PROFILE", raising=False)
            get_settings.cache_clear()
            r.clear_cache()

    def test_every_profile_declares_the_same_bindings(self) -> None:
        assert set(COMPANY.bindings) == set(PDI.bindings)

    def test_the_company_impact_makes_four_urgent_and_ranks_by_severity_not_number(self) -> None:
        impact = COMPANY.choice_set("incident_impact")

        assert impact.key("4") == "urgent"
        assert [impact.label(value) for value in ("1", "2", "3", "4")] == [
            "High",
            "Normal",
            "Low",
            "Urgent",
        ]
        # The number is not an order: Urgent (4) is the most severe, High (1) the second.
        assert impact.rank("4") < impact.rank("1") < impact.rank("2") < impact.rank("3")

    def test_the_development_instance_defines_urgent_four_like_the_company(self) -> None:
        # PHOTO_OBSERVED 2026-10-19: the demonstration's Impact list has Urgent | 4. It used to be
        # declared absent, so an Urgent ticket was not Urgent and no card could find it.
        assert PDI.choice_set("incident_impact").values_for_key("urgent") == ["4"]

    def test_production_is_environment_2_and_3_is_not_production(self) -> None:
        environment = COMPANY.choice_set("incident_environment")

        assert environment.values_for_key("production") == ["2"]
        assert environment.key("3") == "unknown"
        assert environment.label("3") == "I don't know / Not relevant"

    def test_company_problem_states_101_and_102_are_both_in_investigation(self) -> None:
        states = COMPANY.choice_set("problem_state")

        assert states.label("101", hebrew=True) == states.label("102", hebrew=True) == "בתחקור"
        assert sorted(states.values_for_key("investigating")) == ["101", "102"]
        assert states.label("107", hebrew=True) == "סגור"
        # The raw state is what is stored: the two stay told apart.
        assert states.label("101") == "Open" and states.label("102") == "Investigating"

    def test_the_request_states_are_the_six_the_owner_listed(self) -> None:
        states = COMPANY.choice_set("request_state")

        assert {v: states.label(v) for v in states.values} == {
            "1": "Open",
            "2": "Work in Progress",
            "3": "Closed Complete",
            "4": "Closed Incomplete",
            "5": "On Hold",
            "6": "Awaiting Caller",
        }

    def test_requests_in_closed_incomplete_and_on_hold_are_hidden(self) -> None:
        assert COMPANY.source("request_item").hidden_state_values() == frozenset({"4", "5"})

    def test_a_category_keeps_its_spaces_and_slashes(self) -> None:
        category = COMPANY.choice_set("incident_category")

        assert category.label("usage/configuration issue") == "Usage/Configuration Issue"
        assert category.label("customer issue") == "Customer (account/user) Issue"
        assert "usage_configuration_issue" not in category.values

    def test_the_requester_is_the_requests_own_u_requested_for_column_everywhere(self) -> None:
        """The owner, 2026-11-07 (undoing the variable of 2026-11-03): the person is the column
        `u_requested_for` of `sc_req_item` (its name and its phone are dot-walked from it), and
        neither the standard `requested_for` column nor a `requested_for` variable."""
        for profile in (COMPANY, PDI):
            item = profile.source("request_item")

            assert profile.binding("request_requester") == "u_requested_for"
            assert item.field("requester_id").source == "u_requested_for"
            assert item.field("requester_name").source == "u_requested_for.name"
            assert item.field("requester_phone").source == "u_requested_for.mobile_phone"
            sources = {f.source for f in item.fields if f.source}
            assert "requested_for" not in sources
            assert not any((s or "").startswith("variables.requested_for") for s in sources)

    def test_the_project_of_a_request_is_its_variable_and_not_a_column(self) -> None:
        """The owner, 2026-11-07: `u_project` (a reference) is a catalogue variable, asked for as
        `variables.u_project` and kept in the same typed mirror column; an item without it returns
        nothing and the stored project is left alone."""
        for profile in (COMPANY, PDI):
            project = profile.source("request_item").field("u_project")

            assert project.source == "variables.u_project"
            assert project.type == "reference"
            assert project.store_kind == "column" and project.store_name == "u_project"
            assert project.optional
        # An incident's project stays a column of the incident: only requests have a form.
        assert COMPANY.source("incident").field("u_project").source == "u_project"

    def test_the_budget_answers_are_variables_read_by_name_in_the_requests_own_read(self) -> None:
        """The owner, 2026-11-07: the four budget variables ride the one `sc_req_item` request as
        `variables.<name>` (a variable change moves the request's `sys_updated_on`), so the second
        request to `sc_item_option_mtom` is off."""
        for profile in (COMPANY, PDI):
            item = profile.source("request_item")

            assert item.variable_attributes() == {
                "requested_cpu": "requested_cpu",
                "requested_ram": "requested_ram",
                "requested_block_storage": "requested_block_storage",
                "requested_object_storage": "requested_object_storage",
            }
            assert {
                "variables.requested_cpu",
                "variables.requested_ram",
                "variables.requested_block_storage",
                "variables.requested_object_storage",
            } <= set(item.extra_request_fields())
            for key in item.variable_attributes():
                assert item.field(key).store_kind == "attributes" and not item.field(key).show
            assert not profile.source("request_variables").enabled
            assert profile.source("request_variables").plan("reason_disabled")

    def test_only_a_variable_by_name_is_a_variable_attribute(self) -> None:
        """`variables.requested_for.name` is a path through a person, not a variable by name."""
        item = COMPANY.source("request_item")
        deeper = dataclasses.replace(
            item.field("requester_name"),
            key="deeper",
            source="variables.requested_for.name",
            store_name="deeper",
        )
        shallow = dataclasses.replace(
            item.field("requester_name"),
            key="shallow",
            source="variables.Shallow_Name",
            store_name="shallow",
        )
        changed = dataclasses.replace(item, fields=(*item.fields, deeper, shallow))

        assert changed.variable_attributes()["shallow"] == "shallow_name"
        assert "deeper" not in changed.variable_attributes()

    def test_the_request_has_a_cluster_from_its_variable(self) -> None:
        for profile in (COMPANY, PDI):
            cluster = profile.source("request_item").field("cluster")

            assert cluster.source == "variables.cluster"
            assert cluster.store_kind == "column" and cluster.store_name == "cluster"
            assert cluster.show and cluster.ai_expose
            # A catalogue item with no such variable returns nothing: the stored value stays.
            assert cluster.optional

    def test_the_problem_text_is_u_internal_info_in_the_company_and_description_elsewhere(
        self,
    ) -> None:
        assert (
            COMPANY.source("problem").field("problem_description").store_name == "u_internal_info"
        )
        assert PDI.source("problem").field("problem_description").store_name == "description"

    def test_the_incident_body_is_description_and_the_business_impact_nothing_is_unresolved(
        self,
    ) -> None:
        """ "What happened?" is `description`, and the second text is the business impact
        (the owner, 2026-10-22): two fields that exist, so no body field is left unbound."""
        incident = COMPANY.source("incident")

        assert incident.unresolved_fields() == ()
        keys = {item.key for item in incident.fields}
        assert not keys & {"body_what_happened", "body_how_can_we_help"}
        assert incident.field("business_impact").source == "u_how_does_it_affect_your_business"
        assert "description" in {item.source for item in incident.fields}

    def test_the_demonstration_reads_the_sla_tables_and_the_company_does_not(self) -> None:
        # The False Urgent card needs task_sla (owner, 2026-10-19). Only the demonstration reads it
        # until the company decides and the integration user's access to the table is confirmed.
        assert PDI.source("task_sla").enabled and PDI.source("contract_sla").enabled
        assert not COMPANY.source("task_sla").enabled
        assert not COMPANY.source("contract_sla").enabled

    def test_the_pdi_has_an_urgent_impact_like_the_company(self) -> None:
        urgent = [
            v
            for v, item in PDI.choice_set("incident_impact").values.items()
            if item.key == "urgent"
        ]
        assert urgent == ["4"]
        assert PDI.choice_set("incident_impact").rank("4") == 1

    def test_the_sla_sources_are_off(self) -> None:
        assert not COMPANY.source("task_sla").enabled
        assert not COMPANY.source("contract_sla").enabled
        assert "cancelled" in COMPANY.source("task_sla").plan("reason_disabled")

    def test_the_company_reads_the_first_answer_from_the_slas_the_demonstration_does_once_named(
        self,
    ) -> None:
        """The owner, 2026-11-19: the journal cannot tell a person from a bot or the customer, and
        it was read for Urgent tickets only; the company's Priority SLAs answer for every ticket.
        The demonstration has the same four definitions and uses them once their ids are named
        (it keeps the journal until then: the read is built only with ids)."""
        assert COMPANY.source("sla_response").enabled
        assert PDI.source("sla_response").enabled
        assert PDI.source("first_response").enabled
        assert not COMPANY.source("first_response").enabled
        # The same table as the staged SLA read, read for another purpose and never both at once.
        assert (
            COMPANY.source("sla_response").table == COMPANY.source("task_sla").table == "task_sla"
        )
        assert not COMPANY.source("task_sla").enabled

    def test_the_first_answer_read_is_a_window_by_the_instances_own_clock(self) -> None:
        source = COMPANY.source("sla_response")

        assert source.managed_by == "plan"
        assert source.cursor_field == "sys_updated_on"
        assert source.request_budget == 1

    def test_assigned_to_is_not_asked_for_on_requests(self) -> None:
        item = COMPANY.source("request_item")

        # The four retired budget columns are not asked for either: the answers come from the
        # request's variables.
        assert item.excluded_columns() == frozenset(
            {"assigned_to", "opened_by", "u_cpu", "u_memory", "u_object", "u_block"}
        )
        assert "assigned_to" in item.excluded or item.field("assigned_to").fetch is False
        assert "stage" in item.excluded

    def test_the_incident_read_carries_the_dot_walked_paths_in_the_one_request(self) -> None:
        extras = COMPANY.source("incident").extra_request_fields()

        assert {"caller_id.name", "caller_id.mobile_phone", "caller_id.user_name"} <= set(extras)
        assert "u_how_does_it_affect_your_business" in extras
        assert "u_service_provider" in extras

    def test_watch_lists_and_the_chatbot_log_are_catalogued_as_not_read(self) -> None:
        excluded = COMPANY.source("incident").excluded

        assert {"watch_list", "u_subscribed_groups", "u_subscribed_users"} <= set(excluded)
        assert "u_chatbot_conversation_log" in excluded
        assert not {"watch_list", "u_chatbot_conversation_log"} & set(
            COMPANY.source("incident").extra_request_fields()
        )

    def test_the_request_variables_plan_asks_one_table_with_dot_walks(self) -> None:
        source = COMPANY.source("request_variables")

        assert source.table == "sc_item_option_mtom"
        assert source.request_budget == 1
        assert "sc_item_option.value" in source.plan("request_fields")
        assert "sc_item_option.item_option_new.name" in source.plan("request_fields")
        assert source.plan("capability") == "company_unverified"
        assert source.plan("exclude_names") == ["d_metadata"]
        assert source.plan("logical_cursors") == {
            "ownership": "sys_updated_on",
            "option": "sc_item_option.sys_updated_on",
            "definition": "sc_item_option.item_option_new.sys_updated_on",
        }

    def test_every_source_has_a_budget_of_one_request(self) -> None:
        assert {s.request_budget for s in COMPANY.sources.values()} == {1}


class TestTheCodeManagedSourcesAgreeWithTheCode:
    """The registry catalogues what is fixed in code; it cannot drift from it."""

    def test_the_change_contract_is_the_thirteen_fields(self) -> None:
        declared = set(COMPANY.source("change_request").plan("physical_fields"))

        assert declared == set(CHANGE_SOURCE_CONTRACT)

    def test_the_change_mirror_adds_the_owners_three_fields_as_attributes_only(self) -> None:
        for profile in (COMPANY, PDI):
            source = profile.source("change_request")

            assert source.managed_by == "code"
            assert {item.store_name for item in source.attribute_fields()} == {
                "operational_impact",
                "affected_sites",
                "merhav",
            }
            # The thirteen typed columns stay the code's: the registry adds no typed column to it.
            assert source.column_fields() == ()
            assert {item.source for item in source.attribute_fields()} == {
                "u_operational_impact_selectbox",
                "u_affected_sites",
                "u_merhav",
            }

    def test_the_read_of_the_change_table_is_governed_by_those_fields(self) -> None:
        assert COMPANY.source_for_table("change_request") is COMPANY.source("change_request")
        # A code-managed table that adds nothing is still the code's alone.
        assert COMPANY.source_for_table("cmdb_ci_service") is None
        assert COMPANY.source_for_table("sys_user_group") is None

    def test_the_impact_is_a_list_of_the_fields_own_choices_and_the_sites_a_list_of_names(
        self,
    ) -> None:
        source = COMPANY.source("change_request")

        impact = source.field("operational_impact")
        sites = source.field("affected_sites")
        assert (impact.type, impact.choices) == ("list", "change_operational_impact")
        assert (sites.type, sites.choices) == ("list", None)
        assert COMPANY.choice_set("change_operational_impact").label("999") == "אין השפעה"
        assert source.needs_display_values()

    def test_a_code_managed_source_may_not_add_a_typed_column(self, tmp_path: Path) -> None:
        text = (
            MINIMAL
            + """
[sources.fixed]
table = "fixed"
dataset = "fixeds"
managed_by = "code"
[[sources.fixed.fields]]
key = "extra"
source = "u_extra"
type = "string"
store = "column:u_extra"
"""
        )

        with pytest.raises(r.RegistryError) as raised:
            r.load_registry(write(tmp_path, text), "company")

        assert "typed column" in str(raised.value) or "attributes" in str(raised.value)

    def test_a_code_managed_source_may_add_an_attribute(self, tmp_path: Path) -> None:
        text = (
            MINIMAL
            + """
[sources.fixed]
table = "fixed"
dataset = "fixeds"
managed_by = "code"
[[sources.fixed.fields]]
key = "extra"
source = "u_extra"
type = "string"
store = "attributes"
"""
        )

        loaded = r.load_registry(write(tmp_path, text), "company")

        assert loaded.source_for_table("fixed") is loaded.source("fixed")
        assert [item.source for item in loaded.source("fixed").attribute_fields()] == ["u_extra"]

    def test_the_service_catalogue_fields(self) -> None:
        declared = set(COMPANY.source("cmdb_ci_service").plan("physical_fields"))
        code = {candidate for spec in SERVICE_FIELDS for candidate in spec.candidates[:1]}

        assert declared == code

    def test_the_user_group_fields(self) -> None:
        declared = set(COMPANY.source("sys_user_group").plan("physical_fields"))
        code = {candidate for spec in USER_GROUP_FIELDS for candidate in spec.candidates[:1]}

        assert declared == code

    def test_the_six_activity_tables_are_the_ones_the_children_job_reads(self) -> None:
        declared = set(COMPANY.source("activity_children").plan("tables"))

        assert declared == {
            "u_perform_change",
            "u_risk_management",
            "u_roll_back",
            "u_total_roll_back",
            "u_list_activity_promotions",
            "u_preliminary_actions_preparations",
        }


class TestTheRegistryAgreesWithTheModels:
    @pytest.mark.parametrize(
        ("source", "model"),
        [("incident", Incident), ("problem", Problem), ("request_item", RequestItem)],
    )
    def test_every_typed_column_the_registry_names_exists(self, source: str, model: Any) -> None:
        columns = set(model.__table__.columns.keys())
        for profile in (COMPANY, PDI):
            for item in profile.source(source).column_fields():
                assert item.store_name in columns, (source, item.key, item.store_name)

    @pytest.mark.parametrize("model", [Incident, Problem, RequestItem, ChangeRequest])
    def test_the_attributes_column_exists(self, model: Any) -> None:
        assert "attributes" in model.__table__.columns

    def test_no_attribute_key_shadows_a_typed_column(self) -> None:
        for source, model in (
            ("incident", Incident),
            ("problem", Problem),
            ("request_item", RequestItem),
            ("change_request", ChangeRequest),
        ):
            columns = set(model.__table__.columns.keys())
            keys = {item.store_name for item in COMPANY.source(source).attribute_fields()}
            assert not keys & columns, (source, keys & columns)

    def test_the_registry_types_the_new_company_columns(self) -> None:
        assert COMPANY.source("incident").column_types()["u_environment"] == "string"
        assert COMPANY.source("problem").column_types()["work_start"] == "glide_date_time"
        assert COMPANY.source("problem").column_types()["u_internal_info"] == "string"

    def test_the_optional_columns_are_the_company_only_ones(self) -> None:
        assert COMPANY.source("incident").optional_columns() == {"category", "u_environment"}
        assert COMPANY.source("problem").optional_columns() == {
            "u_internal_info",
            "work_start",
            "work_end",
            "u_reason_incident",
        }


class TestWhatTheLoaderRefuses:
    def test_a_minimal_file_loads(self, tmp_path: Path) -> None:
        loaded = r.load_registry(write(tmp_path, MINIMAL), "company")

        assert loaded.source("thing").field("name").store_kind == "attributes"

    def test_an_unknown_profile(self, tmp_path: Path) -> None:
        with pytest.raises(r.RegistryError, match="not declared"):
            r.load_registry(write(tmp_path, MINIMAL), "staging")

    def test_a_credential_like_key(self, tmp_path: Path) -> None:
        message = broken(tmp_path, "[sources.thing]", "[sources.thing]\npassword_hint = 1")

        assert "credential-like key" in message

    def test_a_typo_in_a_field_key_is_not_ignored(self, tmp_path: Path) -> None:
        assert "unknown key" in broken(tmp_path, 'type = "string"', 'type = "string"\nshwo = true')

    def test_an_unknown_field_type(self, tmp_path: Path) -> None:
        assert "is not one of" in broken(tmp_path, 'type = "string"', 'type = "varchar"')

    def test_a_field_needs_a_source_or_a_binding_not_both_or_neither(self, tmp_path: Path) -> None:
        assert "exactly one" in broken(tmp_path, 'source = "name"', "")
        assert "exactly one" in broken(tmp_path, 'source = "name"', 'source = "n"\nbinding = "who"')

    def test_a_binding_nobody_declared(self, tmp_path: Path) -> None:
        assert "not declared" in broken(tmp_path, 'source = "name"', 'binding = "ghost"')

    def test_a_profile_that_misses_a_binding_the_other_has(self, tmp_path: Path) -> None:
        text = MINIMAL.replace('who = ""', "")

        with pytest.raises(r.RegistryError, match="does not declare binding"):
            r.load_registry(write(tmp_path, text), "pdi_demo")

    def test_a_store_that_is_neither_attributes_nor_a_column(self, tmp_path: Path) -> None:
        assert "store must be" in broken(tmp_path, 'store = "attributes"', 'store = "elsewhere"')

    def test_duplicate_keys(self, tmp_path: Path) -> None:
        extra = (
            '[[sources.thing.fields]]\nkey = "name"\nsource = "n"\ntype = "string"\n'
            'store = "attributes"\n'
        )

        with pytest.raises(r.RegistryError, match="duplicate field key"):
            r.load_registry(write(tmp_path, MINIMAL + extra), "company")

    def test_a_show_when_that_names_a_field_that_does_not_exist(self, tmp_path: Path) -> None:
        message = broken(
            tmp_path,
            'store = "attributes"',
            'store = "attributes"\nshow_when = { field = "nope", equals = 1 }',
        )

        assert "unknown field" in message

    def test_a_condition_with_two_tests_or_a_stray_key(self, tmp_path: Path) -> None:
        for condition in (
            '{ field = "name", equals = 1, not_equals = 2 }',
            '{ field = "name", equals = 1, colour = "red" }',
            "{ equals = 1 }",
            "{ all = [] }",
            '{ any = [{ field = "name", equals = 1 }], not = { field = "name", equals = 2 } }',
        ):
            message = broken(
                tmp_path, 'store = "attributes"', f'store = "attributes"\nshow_when = {condition}'
            )
            assert "show_when" in message

    def test_an_unknown_choice_set(self, tmp_path: Path) -> None:
        assert "unknown choice set" in broken(
            tmp_path, 'store = "attributes"', 'store = "attributes"\nchoices = "ghost"'
        )

    def test_a_wrong_schema_version(self, tmp_path: Path) -> None:
        with pytest.raises(r.RegistryError, match="schema_version"):
            r.load_registry(
                write(tmp_path, MINIMAL.replace("schema_version = 1", "schema_version = 9")),
                "company",
            )

    def test_a_file_that_is_not_toml(self, tmp_path: Path) -> None:
        with pytest.raises(r.RegistryError, match="not valid TOML"):
            r.load_registry(write(tmp_path, "this is = = not toml"), "company")

    def test_a_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(r.RegistryError, match="no ServiceNow schema registry"):
            r.load_registry(tmp_path / "absent.toml", "company")

    def test_an_unresolved_binding_is_catalogued_not_an_error(self, tmp_path: Path) -> None:
        text = MINIMAL.replace('source = "name"', 'binding = "who"')

        loaded = r.load_registry(write(tmp_path, text), "pdi_demo")

        assert not loaded.source("thing").field("name").resolved
        assert loaded.source("thing").extra_request_fields() == []

    def test_a_binding_with_a_reference_path_builds_a_dot_walk(self, tmp_path: Path) -> None:
        text = MINIMAL.replace('source = "name"', 'binding = "who"\nreference_path = "name"')

        loaded = r.load_registry(write(tmp_path, text), "company")

        assert loaded.source("thing").extra_request_fields() == ["u_who.name"]


class TestConditions:
    def condition(self, **raw: Any) -> r.Condition:
        return r.parse_condition(raw)

    def test_equals_compares_the_raw_side_of_a_choice(self) -> None:
        condition = self.condition(field="category", equals="question")

        assert r.evaluate(condition, {"category": "question"})
        assert r.evaluate(condition, {"category": {"value": "question", "label": "Question"}})
        assert not r.evaluate(condition, {"category": "bug"})
        assert not r.evaluate(condition, {})

    def test_not_is_the_complement_and_an_absent_field_is_not_equal(self) -> None:
        condition = r.parse_condition({"not": {"field": "category", "equals": "question"}})

        assert r.evaluate(condition, {"category": "bug"})
        assert r.evaluate(condition, {})
        assert not r.evaluate(condition, {"category": "question"})

    def test_in_matches_any_of_a_list_value(self) -> None:
        condition = self.condition(field="provider", **{"in": ["openshift", "openstack"]})

        assert r.evaluate(condition, {"provider": {"values": ["compute_platform", "openshift"]}})
        assert not r.evaluate(condition, {"provider": {"values": ["compute_platform"]}})

    def test_a_boolean_condition_does_not_confuse_false_with_empty(self) -> None:
        condition = self.condition(field="past", equals=True)

        assert r.evaluate(condition, {"past": True})
        assert not r.evaluate(condition, {"past": False})
        assert not r.evaluate(condition, {"past": None})

    def test_all_and_any(self) -> None:
        both = r.parse_condition(
            {"all": [{"field": "a", "equals": "1"}, {"field": "b", "equals": "2"}]}
        )
        either = r.parse_condition(
            {"any": [{"field": "a", "equals": "1"}, {"field": "b", "equals": "2"}]}
        )

        assert r.evaluate(both, {"a": 1, "b": 2}) and not r.evaluate(both, {"a": 1})
        assert r.evaluate(either, {"b": "2"}) and not r.evaluate(either, {})

    def test_none_is_always_true(self) -> None:
        assert r.evaluate(None, {})

    def test_the_condition_is_data_and_nothing_is_evaluated(self) -> None:
        with pytest.raises(r.RegistryError):
            r.parse_condition({"field": "x", "equals": "__import__('os')", "eval": "1+1"})
        # A string that looks like code is only ever compared as text.
        condition = self.condition(field="x", equals="__import__('os')")
        assert not r.evaluate(condition, {"x": "something else"})


class TestWhatIsEmpty:
    @pytest.mark.parametrize(
        "value", [None, "", "   ", "\n\t", "<p></p>", "<br/>", "&nbsp;", "<p>&nbsp;</p>", [], {}]
    )
    def test_these_are_empty(self, value: Any) -> None:
        assert r.is_blank(value)

    @pytest.mark.parametrize(
        "value",
        [0, False, "0", "false", "no", 0.0, Decimal("0"), "<p>x</p>", ["0"], {"value": "0"}, " 0 "],
    )
    def test_these_are_answers_and_are_not_empty(self, value: Any) -> None:
        assert not r.is_blank(value)

    def test_a_choice_or_reference_is_judged_by_its_value_and_label(self) -> None:
        assert r.is_blank({"value": None, "label": None})
        assert not r.is_blank({"value": None, "label": "Atlas"})
        assert not r.is_blank({"values": ["3"], "label": None})


class TestAttributesAreTakenFromTheResponse:
    def field(self, kind: str, **extra: Any) -> r.FieldDef:
        return r.FieldDef(
            key="x",
            type=kind,
            store_kind="attributes",
            store_name="x",
            label_he="x",
            source="x",
            **extra,
        )

    def test_text_empty_is_none_and_whitespace_is_none(self) -> None:
        assert r.normalise_attribute(self.field("string"), "") is None
        assert r.normalise_attribute(self.field("text"), "  ") is None
        assert (
            r.normalise_attribute(self.field("string"), {"value": "ab", "display_value": "ab"})
            == "ab"
        )

    def test_a_phone_stays_a_string_with_its_zero_and_plus(self) -> None:
        assert r.normalise_attribute(self.field("string"), "0501234567") == "0501234567"
        assert r.normalise_attribute(self.field("string"), "+972501234567") == "+972501234567"

    def test_zero_and_false_are_values(self) -> None:
        assert r.normalise_attribute(self.field("integer"), "0") == 0
        assert r.normalise_attribute(self.field("boolean"), "false") is False
        assert (
            r.normalise_attribute(self.field("boolean"), {"value": "0", "display_value": "false"})
            is False
        )
        assert r.normalise_attribute(self.field("boolean"), "true") is True
        assert r.normalise_attribute(self.field("boolean"), "") is None

    def test_a_decimal_keeps_its_precision_as_text(self) -> None:
        assert r.normalise_attribute(self.field("decimal"), "10.50") == "10.50"

    def test_times_are_utc_iso(self) -> None:
        assert (
            r.normalise_attribute(self.field("glide_date_time"), "2026-10-08 19:47:20")
            == "2026-10-08T19:47:20+00:00"
        )
        assert r.normalise_attribute(self.field("glide_date"), "2026-10-08") == "2026-10-08"
        assert r.normalise_attribute(self.field("glide_date_time"), "") is None

    def test_a_choice_keeps_the_raw_value_and_the_instances_label(self) -> None:
        got = r.normalise_attribute(
            self.field("choice"), {"value": "3", "display_value": "תקלה תשתיתית"}
        )

        assert got == {"value": "3", "label": "תקלה תשתיתית"}

    def test_a_reference_keeps_the_identity_and_its_display_text(self) -> None:
        got = r.normalise_attribute(
            self.field("reference"), {"value": "a" * 32, "display_value": "Network", "link": "x"}
        )

        assert got == {"value": "a" * 32, "label": "Network"}
        assert (
            r.normalise_attribute(self.field("reference"), {"value": "", "display_value": ""})
            is None
        )

    def test_a_list_splits_on_commas_and_keeps_the_label(self) -> None:
        got = r.normalise_attribute(
            self.field("list"), {"value": "1, 3", "display_value": "איטיות,השבתה מלאה"}
        )

        assert got == {"values": ["1", "3"], "label": "איטיות,השבתה מלאה"}

    def test_a_field_the_response_did_not_carry_is_absent_and_one_it_carried_empty_clears(
        self,
    ) -> None:
        source = COMPANY.source("incident")

        found = r.extract_attributes(
            source,
            {
                "caller_id.name": {"value": "Beth", "display_value": "Beth"},
                "caller_id.mobile_phone": "",
            },
        )

        assert found == {"caller_name": "Beth", "caller_phone": None}
        assert "service_provider" not in found

    def test_an_unreadable_value_is_an_error_not_a_guess(self) -> None:
        with pytest.raises(ValueError):
            r.normalise_attribute(self.field("integer"), "many")

    def test_one_value_its_type_cannot_read_is_flagged_and_the_rest_of_the_record_is_read(
        self,
    ) -> None:
        """The development PDI keeps a date and a time where the registry declares a date.

        That used to fail the whole problem read every hour. Now only the field is set aside.
        """
        found = r.extract_attributes(
            COMPANY.source("problem"),
            {
                "u_problem_happened_in_the_past": "true",
                "u_past_problem_date": {
                    "value": "2026-09-02 00:47:50",
                    "display_value": "02/09/2026 00:47:50",
                },
                "u_reason_incidents": "disk failure",
            },
        )

        assert found["past_problem_date"] == {
            "value": "2026-09-02 00:47:50",
            "quality": "unreadable",
        }
        assert r.is_unreadable(found["past_problem_date"])
        assert found["happened_in_the_past"] is True
        assert found["reason_details"] == "disk failure"

    def test_the_same_field_read_properly_carries_no_flag(self) -> None:
        found = r.extract_attributes(
            COMPANY.source("problem"), {"u_past_problem_date": "2026-09-02"}
        )

        assert found["past_problem_date"] == "2026-09-02"
        assert not r.is_unreadable(found["past_problem_date"])

    def test_an_unreadable_number_is_kept_as_its_text_and_never_becomes_zero(self) -> None:
        stored = r.unreadable_attribute("many")

        assert stored == {"value": "many", "quality": "unreadable"}
        assert stored["value"] != 0

    def test_the_log_names_the_table_and_field_once_and_never_the_value(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        r._REPORTED_UNREADABLE.clear()
        record = {"u_past_problem_date": "2026-09-02 00:47:50 customer-text"}

        with caplog.at_level("WARNING", logger=r.logger.name):
            r.extract_attributes(COMPANY.source("problem"), record)
            r.extract_attributes(COMPANY.source("problem"), record)

        lines = [line for line in caplog.messages if "could not be read" in line]
        assert lines == [
            "registry attribute problem.past_problem_date could not be read as glide_date; "
            "kept as text and flagged"
        ]
        assert "customer-text" not in caplog.text


class TestEffectiveLadders:
    def test_the_vocabulary_reads_the_live_profile(self) -> None:
        with r.use_registry(COMPANY):
            assert vocabulary.urgent_impact_values() == (4,)
            assert vocabulary.incident_impact_values() == {
                1: "high",
                2: "normal",
                3: "low",
                4: "urgent",
            }
            assert vocabulary.problem_investigating_states() == (101, 102)
            assert vocabulary.hidden_request_states() == (4, 5)
            assert vocabulary.environment_key("2") == "production"
            assert vocabulary.environment_key("") is None
            assert vocabulary.environment_key("9") is None
            assert vocabulary.production_environment_values() == ("2",)

    def test_the_development_profile_has_urgent_four_without_any_operator_setting(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.core.config import get_settings

        with r.use_registry(PDI):
            monkeypatch.delenv("INCIDENT_IMPACT_URGENT_VALUE", raising=False)
            get_settings.cache_clear()
            try:
                assert vocabulary.urgent_impact_values() == (4,)
            finally:
                get_settings.cache_clear()

    def test_the_override_only_fills_a_gap_and_never_replaces_the_profile(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.core.config import get_settings

        monkeypatch.setenv("INCIDENT_IMPACT_URGENT_VALUE", "1")
        get_settings.cache_clear()
        try:
            with r.use_registry(COMPANY):
                assert vocabulary.incident_impact_values()[1] == "high"
        finally:
            monkeypatch.delenv("INCIDENT_IMPACT_URGENT_VALUE", raising=False)
            get_settings.cache_clear()

    def test_severity_rank_is_not_the_number(self) -> None:
        with r.use_registry(COMPANY):
            assert vocabulary.incident_impact_rank(4) == 1
            assert vocabulary.incident_impact_rank(3) == 4
            assert vocabulary.incident_impact_rank(None) is None
            assert vocabulary.incident_impact_rank(99) is None

    def test_state_ladders_are_integers_with_labels(self) -> None:
        with r.use_registry(COMPANY):
            assert vocabulary.problem_state_labels(hebrew=True) == {
                101: "בתחקור",
                102: "בתחקור",
                106: "נפתר",
                107: "סגור",
            }
            assert vocabulary.request_state_labels(hebrew=False)[5] == "On Hold"
            assert vocabulary.incident_state_labels(hebrew=False)[6] == "Resolved"
