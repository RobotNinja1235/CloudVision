"""How the hourly sync is put together: one cadence, one reader per table, no deletion sweep.

Nothing here starts a scheduler or contacts anything. It checks the *wiring* the owner asked for:

* every ServiceNow reader runs on the one interval setting, and the default is an hour;
* the record-facts job reads ServiceNow in exactly one step - the round, first - and its other
  steps are built without a client;
* the round is built from the registry: one plan per table, only the sources that are on, and the
  one hourly budget is shared by the mirror and the round;
* the nightly deletion sweep is off unless an operator turns it on;
* the strict single-request mode and its page limit come from settings, on by default.
"""

from __future__ import annotations

import contextlib
import inspect
from datetime import timedelta

import httpx
import pytest

from app.core.config import Settings
from app.jobs import cloudvision_scheduler as scheduler_job
from app.jobs.domains.activity_children_job import ActivityChildrenReconcileJob
from app.jobs.domains.base import (
    DOMAIN_ACTIVITY_CHILDREN,
    DOMAIN_ACTIVITY_CHILDREN_RECONCILE,
    DOMAIN_RECORD_FACTS,
    DOMAIN_SERVICENOW,
    DisabledDomainJob,
)
from app.jobs.domains.record_facts_job import RecordFactsDomainJob
from app.services.servicenow import registry
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.sync.source_round import build_round_service, build_slot_budget, enabled_plans

DATABASE = "postgresql+psycopg://u:p@127.0.0.1:5432/db"


def configured(**overrides: object) -> Settings:
    return Settings(
        database_url=DATABASE,
        servicenow_url="https://cloudvision-demo.invalid",
        servicenow_username="u",
        servicenow_password="p",
        **overrides,  # type: ignore[arg-type]
    )


class TestOneCadence:
    def test_the_default_is_an_hour_and_the_freshness_limits_follow_it(self) -> None:
        settings = Settings(database_url=DATABASE)

        assert settings.servicenow_sync_interval_minutes == 60
        # An hour-old table is fresh, not delayed; a missed round is delayed, two are stale.
        assert settings.servicenow_sync_delayed_after_minutes > 60
        assert settings.servicenow_sync_stale_after_minutes >= 2 * 60
        assert settings.activity_children_stale_after_minutes > 60

    def test_every_servicenow_reader_follows_the_one_setting(self) -> None:
        settings = Settings(database_url=DATABASE, servicenow_sync_interval_minutes=45)

        assert {
            scheduler_job.interval_minutes(settings, domain)
            for domain in (DOMAIN_SERVICENOW, DOMAIN_ACTIVITY_CHILDREN, DOMAIN_RECORD_FACTS)
        } == {45}

    def test_the_interval_comes_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SERVICENOW_SYNC_INTERVAL_MINUTES", "120")

        assert Settings(database_url=DATABASE).servicenow_sync_interval_minutes == 120

    def test_the_dependent_jobs_start_a_head_start_behind_the_mirror_not_a_second_cycle(
        self,
    ) -> None:
        """The offsets are seconds: the children and the feeds see what the mirror just wrote,
        inside the same hourly turn, and never form a schedule of their own."""
        for domain in (DOMAIN_ACTIVITY_CHILDREN, DOMAIN_RECORD_FACTS):
            assert scheduler_job.start_offset(domain).total_seconds() < 600


class TestStrictSingleRequestSettings:
    def test_it_is_on_by_default_with_a_page_limit(self) -> None:
        settings = Settings(database_url=DATABASE)

        assert settings.servicenow_sync_strict_single_request is True
        # What an answer is held against: the instance's own default page. No request names it.
        assert settings.servicenow_sync_strict_page_limit == 10000

    def test_a_non_positive_limit_is_refused_at_start_up(self) -> None:
        with pytest.raises(ValueError, match="at least 1"):
            Settings(database_url=DATABASE, servicenow_sync_strict_page_limit=0)

    def test_the_mirror_service_is_built_strict_from_the_settings(self) -> None:
        with contextlib.ExitStack() as stack:
            job, _host = scheduler_job.build_servicenow_job(
                stack, configured(), search_service=None
            )

        service = job._service  # type: ignore[attr-defined]
        assert service._strict is True
        assert service._page_size == 10000

    def test_the_mirror_shares_the_hourly_budget_with_the_round(self) -> None:
        with contextlib.ExitStack() as stack:
            job, _host = scheduler_job.build_servicenow_job(
                stack, configured(), search_service=None
            )

        budget = job._service._slot_budget  # type: ignore[attr-defined]
        assert budget is not None
        assert budget.interval == timedelta(minutes=60)
        round_budget = build_slot_budget(None, configured())  # type: ignore[arg-type]
        assert round_budget.interval == budget.interval


class TestTheRecordFactsJobReadsServiceNowOnceAndFirst:
    def build(self, **overrides: object) -> RecordFactsDomainJob:
        with contextlib.ExitStack() as stack:
            job = scheduler_job.build_record_facts_job(stack, configured(**overrides))
        assert isinstance(job, RecordFactsDomainJob)
        return job

    def test_the_round_step_is_first(self) -> None:
        names = [name for name, _ in self.build()._steps]

        assert names[0] == "feeds"
        assert names[1:3] == ["sla_matches", "request_variables"]
        # The first response is a plan inside the round, not a step that asks on its own.
        assert "first_response" not in names

    def test_the_steps_after_it_hold_no_client(self) -> None:
        job = self.build()
        local = {name: run for name, run in job._steps if name != "feeds"}

        for name in ("sla_matches", "request_variables"):
            service = local[name].__self__  # type: ignore[attr-defined]
            assert not hasattr(service, "_client"), name
            assert "client" not in inspect.signature(type(service)).parameters

    def test_without_servicenow_every_one_of_them_is_disabled_not_a_quiet_success(self) -> None:
        with contextlib.ExitStack() as stack:
            job = scheduler_job.build_record_facts_job(
                stack, Settings(database_url=DATABASE, servicenow_url=None)
            )

        if isinstance(job, RecordFactsDomainJob):
            disabled = {step.step for step in job._disabled}
            assert {"feeds", "request_variables", "sla_matches"} <= disabled
        else:
            assert isinstance(job, DisabledDomainJob)


class TestTheRoundIsBuiltFromTheRegistry:
    def client(self) -> ServiceNowClient:
        config = ServiceNowConfig(
            base_url="https://cloudvision-demo.invalid", username="u", password="p"
        )
        return ServiceNowClient(
            config,
            transport=httpx.MockTransport(lambda request: httpx.Response(500)),
            sleep=lambda _s: None,
        )

    def build(self) -> object:
        return build_round_service(self.client(), None, configured())  # type: ignore[arg-type]

    def test_one_plan_per_table_and_only_the_sources_that_are_on(self) -> None:
        tables = self.build().tables  # type: ignore[attr-defined]

        # The demonstration also reads the SLA tables (the False Urgent card needs them). Nobody
        # reads sys_user since 2026-11-06: a person's name and phone travel with the record. Nobody
        # reads sc_item_option_mtom since 2026-11-07: the variables are asked for by name in the
        # request's own read.
        assert tables == ("sys_journal_field", "task_sla", "contract_sla", "kb_category")
        assert len(tables) == len(set(tables))

    def test_the_definitions_table_is_not_built_when_the_slas_id_is_given(self) -> None:
        """One request an hour less: the name and the id of the wanted definition are settings."""
        service = build_round_service(
            self.client(),
            None,  # type: ignore[arg-type]
            configured(false_urgent_sla_sys_id="9" * 32),
        )

        tables = service.tables  # type: ignore[attr-defined]
        assert "task_sla" in tables and "contract_sla" not in tables

    def test_the_cancelled_sla_pull_is_not_built_for_the_company(self) -> None:
        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
            tables = self.build().tables  # type: ignore[attr-defined]

        assert "task_sla" not in tables and "contract_sla" not in tables

    def test_the_company_reads_the_first_answer_from_task_sla_once_the_definitions_are_named(
        self,
    ) -> None:
        """The four Priority definitions' ids make the request narrow enough to send; without them
        nothing is built (it would ask for every SLA of the instance). The journal is the
        demonstration's read."""
        ids = ",".join(f"{number:032x}" for number in (1, 2, 3, 4))
        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
            named = build_round_service(
                self.client(),
                None,  # type: ignore[arg-type]
                configured(first_response_sla_sys_ids=ids),
            )
            unnamed = self.build()

        tables = named.tables  # type: ignore[attr-defined]
        assert "task_sla" in tables and "task_sla" not in unnamed.tables  # type: ignore[attr-defined]
        assert "sys_journal_field" not in tables
        assert "contract_sla" not in tables
        assert len(tables) == len(set(tables))
        plans = {plan.table: type(plan).__name__ for plan in named._plans}  # type: ignore[attr-defined]
        assert plans["task_sla"] == "SlaResponsePlan"

    def test_the_demonstration_keeps_its_staged_sla_feed_and_the_journal_until_the_ids_are_named(
        self,
    ) -> None:
        service = self.build()

        plans = {plan.table: type(plan).__name__ for plan in service._plans}  # type: ignore[attr-defined]
        assert plans["task_sla"] == "FeedPlan"
        assert tuple(plans) == ("sys_journal_field", "task_sla", "contract_sla", "kb_category")

    def test_the_demonstration_reads_the_first_answers_and_keeps_its_card_once_the_ids_are_named(
        self,
    ) -> None:
        """2026-11-19: the demonstration instance has the same four Priority definitions. Named in
        its .env, the first answers come from ``task_sla`` and the journal is not read; the card's
        own staged feed of the same table is not built beside it (one owner per table) - the one
        read serves both (``sla_response.combined``) - and the definitions table stays while the
        card's definition is known by its name only."""
        ids = ",".join(f"{number:032x}" for number in (1, 2, 3, 4))

        service = build_round_service(
            self.client(),
            None,  # type: ignore[arg-type]
            configured(first_response_sla_sys_ids=ids),
        )

        plans = {plan.table: type(plan).__name__ for plan in service._plans}  # type: ignore[attr-defined]
        assert plans["task_sla"] == "SlaResponsePlan"
        assert "sys_journal_field" not in service.tables  # type: ignore[attr-defined]
        assert "contract_sla" in service.tables  # type: ignore[attr-defined]
        assert service.tables.count("task_sla") == 1  # type: ignore[attr-defined]
        # The card's definition given by its id: the definitions table is not read at all.
        known = build_round_service(
            self.client(),
            None,  # type: ignore[arg-type]
            configured(first_response_sla_sys_ids=ids, false_urgent_sla_sys_id="9" * 32),
        )
        assert "contract_sla" not in known.tables  # type: ignore[attr-defined]

    def test_a_table_is_never_read_twice_when_both_sla_sources_are_on(self) -> None:
        """One owner per table: the first answer's read takes ``task_sla`` and the staged feed of
        the same table is left out, not asked beside it."""
        import dataclasses

        ids = ",".join(f"{number:032x}" for number in (1, 2, 3, 4))
        company = registry.load_registry(profile=registry.PROFILE_COMPANY)
        both = dataclasses.replace(company.source("task_sla"), enabled=True)
        with registry.use_registry(company, task_sla=both):
            service = build_round_service(
                self.client(),
                None,  # type: ignore[arg-type]
                configured(first_response_sla_sys_ids=ids),
            )

        tables = service.tables  # type: ignore[attr-defined]
        assert tables.count("task_sla") == 1
        assert type(service._plans[0]).__name__ == "SlaResponsePlan"  # type: ignore[attr-defined]

    def test_switching_a_source_on_in_the_registry_builds_it(self) -> None:
        import dataclasses

        live = registry.get_registry()
        changes = {
            name: dataclasses.replace(live.source(name), enabled=True)
            for name in ("task_sla", "contract_sla")
        }

        with registry.use_registry(**changes):
            tables = self.build().tables  # type: ignore[attr-defined]

        assert tables == ("sys_journal_field", "task_sla", "contract_sla", "kb_category")

    def test_the_people_plan_is_built_only_when_the_registry_switches_it_on(self) -> None:
        import dataclasses

        on = dataclasses.replace(registry.get_registry().source("sys_user"), enabled=True)

        assert "UserContactsPlan" not in [type(plan).__name__ for plan in enabled_plans()]
        with registry.use_registry(sys_user=on):
            assert "UserContactsPlan" in [type(plan).__name__ for plan in enabled_plans()]
            assert "sys_user" in self.build().tables  # type: ignore[attr-defined]

    def test_the_variables_plan_is_built_only_when_the_registry_switches_it_on(self) -> None:
        import dataclasses

        on = dataclasses.replace(registry.get_registry().source("request_variables"), enabled=True)

        assert "RequestVariablesPlan" not in [type(plan).__name__ for plan in enabled_plans()]
        with registry.use_registry(request_variables=on):
            assert "RequestVariablesPlan" in [type(plan).__name__ for plan in enabled_plans()]
            assert "sc_item_option_mtom" in self.build().tables  # type: ignore[attr-defined]

    def test_the_plans_the_registry_has_on_follow_the_registry(self) -> None:
        import dataclasses

        live = registry.get_registry()
        off = dataclasses.replace(live.source("first_response"), enabled=False)

        with registry.use_registry(first_response=off):
            names = [type(plan).__name__ for plan in enabled_plans()]

        assert names == []

    def test_the_limit_and_the_overlap_come_from_the_settings(self) -> None:
        service = build_round_service(
            self.client(),
            None,  # type: ignore[arg-type]
            configured(
                servicenow_sync_strict_page_limit=777,
                servicenow_sync_overlap_seconds=123,
            ),
        )

        assert service._limit == 777  # type: ignore[attr-defined]
        assert service._overlap == timedelta(seconds=123)  # type: ignore[attr-defined]


class TestNoDeletionSweep:
    def build(self, **overrides: object) -> list[object]:
        with contextlib.ExitStack() as stack:
            return list(scheduler_job.build_activity_children_jobs(stack, configured(**overrides)))

    def test_the_nightly_inventory_is_off_by_default(self) -> None:
        jobs = self.build()

        reconcile = next(
            job
            for job in jobs
            if getattr(job, "domain", None) == DOMAIN_ACTIVITY_CHILDREN_RECONCILE
        )
        assert isinstance(reconcile, DisabledDomainJob)
        assert reconcile.enabled is False

    def test_an_operator_can_turn_it_on(self) -> None:
        jobs = self.build(activity_children_nightly_reconcile_enabled=True)

        assert any(isinstance(job, ActivityChildrenReconcileJob) for job in jobs)

    def test_the_cycle_that_fills_the_children_still_runs(self) -> None:
        jobs = self.build()

        cycle = next(
            job for job in jobs if getattr(job, "domain", None) == DOMAIN_ACTIVITY_CHILDREN
        )
        assert cycle.enabled is True  # type: ignore[attr-defined]
