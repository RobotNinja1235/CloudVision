"""The budget questions of "Increase Your Budget": what is asked, and what the answers become.

The owner's contract (2026-10-19): four catalogue questions whose text starts "Additional Amount
of" (CPU (Limits), RAM (GiB), Block Storage (GiB), Object Storage (GiB)) are the source of a
request's resources - not the old ``sc_req_item`` columns, and not every variable of every request.

* the plan's one query is narrowed to those questions on **both** ``^NQ`` branches, and to the
  profile's catalogue item when one is bound; an unrelated question is never selected;
* a bare number is read in the unit its question states (GiB), exactly - a GiB is not a GB - while
  an answer that carries a unit keeps it;
* ``0`` and ``0.0`` are answers (a request that asked for none), not an empty form.

Real PostgreSQL for the plan; the unit arithmetic needs none.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.record_facts.forms import FormMapping, load_mapping, read_form
from app.services.servicenow.registry import get_registry
from tests.schema.plan_instance import PlanInstance
from tests.schema.test_request_variables_plan import MTOM, answer, baseline, service, stored

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("variables_plan_on")]

MAPPING = load_mapping()


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM request_variables"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(text("DELETE FROM servicenow_feed_baselines"))
            connection.execute(
                text(
                    "DELETE FROM sync_state "
                    "WHERE source_name IN ('servicenow_feed', 'servicenow_schedule')"
                )
            )
            connection.execute(text("DELETE FROM sync_runs WHERE run_type = 'variables_sync'"))

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


def facts(**variables: str) -> dict[str, Decimal]:
    return read_form(variables, title=None, description=None, mapping=MAPPING).resources


class TestTheDeploymentMapsTheFourQuestions:
    def test_the_four_names_and_their_units_are_the_shipped_mapping(self) -> None:
        assert MAPPING.resources["cpu"] == ("requested_cpu",)
        assert MAPPING.resources["memory"] == ("requested_ram",)
        assert MAPPING.resources["block_storage"] == ("requested_block_storage",)
        assert MAPPING.resources["object_storage"] == ("requested_object_storage",)
        assert MAPPING.units == {
            "memory": "GiB",
            "block_storage": "GiB",
            "object_storage": "GiB",
        }


class TestUnits:
    def test_a_bare_number_is_in_the_unit_the_question_states(self) -> None:
        found = facts(
            requested_ram="526",
            requested_block_storage="20",
            requested_object_storage="1070",
            requested_cpu="110",
        )

        # 526 GiB = 564.788 GB; 20 GiB = 0.021 TB; 1070 GiB = 1.149 TB; a CPU count is a count.
        assert found["memory"] == Decimal("564.788")
        assert found["block_storage"] == Decimal("0.021")
        assert found["object_storage"] == Decimal("1.149")
        assert found["cpu"] == Decimal("110")

    def test_a_gib_is_not_a_gb(self) -> None:
        gib = facts(requested_ram="100")["memory"]
        gb = facts(requested_ram="100 GB")["memory"]

        assert gib == Decimal("107.374") and gb == Decimal("100")

    def test_an_answer_with_its_own_unit_keeps_it(self) -> None:
        found = facts(requested_object_storage="2 TB", requested_ram="512 MB")

        assert found["object_storage"] == Decimal("2") and found["memory"] == Decimal("0.512")

    def test_an_unknown_unit_is_a_refusal_not_a_guess(self) -> None:
        assert facts(requested_ram="5 bananas") == {}

    def test_a_mapping_with_no_unit_keeps_the_old_reading(self) -> None:
        bare = FormMapping(resources={"memory": ("requested_ram",)})

        found = read_form(
            {"requested_ram": "526"}, title=None, description=None, mapping=bare
        ).resources

        assert found["memory"] == Decimal("526")


class TestZeroIsAnAnswer:
    @pytest.mark.parametrize("raw", ["0", "0.0", "0.00"])
    def test_zero_is_stored_as_zero(self, raw: str) -> None:
        found = facts(requested_cpu=raw, requested_ram=raw)

        assert found["cpu"] == Decimal("0") and found["memory"] == Decimal("0")

    def test_no_answer_is_no_fact(self) -> None:
        assert facts() == {}


class TestTheQueryIsNarrowedToTheBudgetQuestions:
    def one_round(self, factory: sessionmaker[Session], rows: list[dict[str, Any]]) -> PlanInstance:
        baseline(factory)
        instance = PlanInstance({MTOM: rows})
        service(instance, factory).run_round()
        return instance

    def test_the_prefix_condition_is_on_both_branches(self, factory: sessionmaker[Session]) -> None:
        instance = self.one_round(factory, [answer("a")])

        branches = instance.queries_for(MTOM)[0].split("^NQ")

        assert len(branches) == 3
        for branch in branches:
            assert (
                "sc_item_option.item_option_new.question_textSTARTSWITHAdditional Amount of"
                in branch.split("^")
            )

    def test_an_unrelated_question_is_not_selected_or_stored(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget = answer("a", name="requested_ram", value="526")
        other = answer("b", name="business_reason", value="because", question="Why do you ask?")

        instance = self.one_round(factory, [budget, other])

        assert instance.requests_for(MTOM) == 1
        names = {row.variable_name for row in stored(factory).values()}
        assert names == {"requested_ram"}

    def test_the_profiles_catalogue_item_narrows_it_when_bound(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        registry = get_registry()
        monkeypatch.setitem(registry.bindings, "budget_catalog_item", "c" * 32)  # type: ignore[index]
        baseline(factory)
        instance = PlanInstance({MTOM: []})

        service(instance, factory).run_round()

        for branch in instance.queries_for(MTOM)[0].split("^NQ"):
            assert f"request_item.cat_item={'c' * 32}" in branch.split("^")

    def test_an_unbound_profile_adds_no_item_condition(
        self, factory: sessionmaker[Session]
    ) -> None:
        instance = self.one_round(factory, [])

        assert "request_item.cat_item=" not in instance.queries_for(MTOM)[0]


class TestTheRequestReadNoLongerAsksForTheOldColumns:
    """The sc_req_item read carries no budget column; the person comes from one bound field."""

    OLD = {"u_cpu", "u_memory", "u_object", "u_block"}

    @staticmethod
    def asked(profile: str) -> list[str]:
        from app.services.servicenow import registry
        from app.services.servicenow.datasets import requested_fields
        from app.services.servicenow.importer import get_importable_source_columns

        with registry.use_registry(registry.load_registry(profile=profile)):
            return requested_fields(
                "sc_req_item", list(get_importable_source_columns("sc_req_item"))
            )

    @pytest.mark.parametrize("profile", ["pdi_demo", "company"])
    def test_none_of_the_four_old_columns_is_requested(self, profile: str) -> None:
        asked = self.asked(profile)

        assert not self.OLD & set(asked)
        assert len(asked) == len(set(asked)), "a field name is requested twice"

    @pytest.mark.parametrize("profile", ["pdi_demo", "company"])
    def test_both_profiles_ask_for_the_u_requested_for_column_and_never_the_variable(
        self, profile: str
    ) -> None:
        """The owner, 2026-11-07 (undoing the variable of 2026-11-03): the person is the request's
        own column `u_requested_for`, with its name and phone dot-walked; neither the table's
        standard `requested_for` nor a `requested_for` variable is asked for."""
        asked = self.asked(profile)

        assert {
            "u_requested_for",
            "u_requested_for.name",
            "u_requested_for.mobile_phone",
        } <= set(asked)
        assert not {"requested_for", "requested_for.name", "requested_for.mobile_phone"} & set(
            asked
        )
        assert not any(name.startswith("variables.requested_for") for name in asked)

    @pytest.mark.parametrize("profile", ["pdi_demo", "company"])
    def test_the_budget_answers_and_the_project_are_variables_asked_for_by_name(
        self, profile: str
    ) -> None:
        """The owner, 2026-11-07: ``variables.requested_cpu`` / ``requested_ram`` /
        ``requested_block_storage`` / ``requested_object_storage`` and ``variables.u_project``
        ride the one request of ``sc_req_item``; the project is no longer asked for as a column."""
        asked = self.asked(profile)

        assert {
            "variables.requested_cpu",
            "variables.requested_ram",
            "variables.requested_block_storage",
            "variables.requested_object_storage",
            "variables.u_project",
        } <= set(asked)
        assert "u_project" not in asked

    @pytest.mark.parametrize("profile", ["pdi_demo", "company"])
    def test_the_cluster_variable_is_asked_for_in_the_same_read(self, profile: str) -> None:
        assert "variables.cluster" in self.asked(profile)

    @pytest.mark.parametrize("profile", ["pdi_demo", "company"])
    def test_the_parent_of_the_assignment_group_is_walked_in_the_same_read(
        self, profile: str
    ) -> None:
        """2026-11-07: supporters and customers are told apart by the parent of the request's own
        group, so the group table is not read to find it."""
        asked = self.asked(profile)

        assert "assignment_group.parent" in asked
        assert len(asked) == len(set(asked)), "a field name is requested twice"
