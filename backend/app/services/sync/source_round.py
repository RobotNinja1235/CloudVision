"""Building the round: which plans run, from the registry and the settings.

The registry (``config/servicenow_schema.toml``) says which sources are on. This puts the matching
plans into one :class:`~app.services.sync.feeds.FeedSyncService`, with the one slot budget the whole
system shares, so the record-facts job, the manual command and a test build the same round the same
way - and so a plan the registry switches off is not merely skipped at run time but never built.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.services.record_facts.sla import CONTRACT_SLA
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import configured_instance
from app.services.servicenow.registry import Registry, get_registry
from app.services.sync import sla_response
from app.services.sync.feeds import ALL_FEEDS, FeedSyncService, Plan, utc_now
from app.services.sync.first_response_plan import SOURCE_KEY as FIRST_RESPONSE_KEY
from app.services.sync.first_response_plan import UrgentJournalPlan
from app.services.sync.slots import SlotBudget
from app.services.sync.user_contacts_plan import SOURCE_KEY as USER_CONTACTS_KEY
from app.services.sync.user_contacts_plan import UserContactsPlan
from app.services.sync.variables_plan import SOURCE_KEY as VARIABLES_KEY
from app.services.sync.variables_plan import RequestVariablesPlan


def enabled_plans(registry: Registry | None = None, settings: Settings | None = None) -> list[Plan]:
    """The non-staged plans the registry has on, in the order they run.

    The first-response SLA read is on when the registry says so *and* the SLA definitions are named
    (``FIRST_RESPONSE_SLA_SYS_IDS``): a read with no definition named would ask for every SLA. When
    it is on the journal is not read: the first answer comes from the SLAs, as it does for the
    company.
    """
    chosen = registry or get_registry()
    plans: list[Plan] = []
    response_on = sla_response.wanted(chosen, settings)
    if chosen.source(VARIABLES_KEY).enabled:
        plans.append(RequestVariablesPlan())
    if chosen.source(FIRST_RESPONSE_KEY).enabled and not response_on:
        plans.append(UrgentJournalPlan())
    if response_on:
        plans.append(sla_response.SlaResponsePlan())
    if chosen.source(USER_CONTACTS_KEY).enabled:
        plans.append(UserContactsPlan())
    return plans


def build_slot_budget(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    clock: Callable[[], datetime] = utc_now,
) -> SlotBudget:
    """The one budget every ServiceNow reader shares: the interval is the slot.

    It belongs to the configured instance (its host): the claims it writes are that instance's
    tables', whichever consumer makes them.
    """
    return SlotBudget(
        session_factory,
        interval_seconds=settings.servicenow_sync_interval_minutes * 60,
        source_instance=configured_instance(settings),
        clock=clock,
    )


def build_round_service(
    client: ServiceNowClient,
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    engine: Engine | None = None,
    clock: Callable[[], datetime] = utc_now,
    slot_budget: SlotBudget | None = None,
    registry: Registry | None = None,
) -> FeedSyncService:
    """The round the registry describes: its plans, one request per table, under one lock."""
    chosen = registry or get_registry()
    # With the False Urgent SLA's id given its definition table is not read (see
    # :func:`app.services.record_facts.sla.required_sources`): no request for it, ever.
    definition_given = bool(settings.false_urgent_sla_sys_id)
    # One owner per table: when the first answer is read from ``task_sla`` the staged feed of the
    # same table is not built (the request ledger refuses a second request to a table in a round).
    response_on = sla_response.wanted(chosen, settings)
    combined_on = sla_response.combined(chosen, settings)
    feeds = tuple(
        spec
        for spec in ALL_FEEDS
        if chosen.source(spec.table).enabled
        and not (definition_given and spec.table == CONTRACT_SLA)
        # The definitions table serves the staged SLA feed only: with the first answers read from
        # ``task_sla`` nothing on a dashboard needs it.
        and not (response_on and not combined_on and spec.table == CONTRACT_SLA)
        and not (response_on and spec.table == sla_response.TABLE)
    )
    return FeedSyncService(
        client,
        session_factory,
        engine=engine,
        feeds=feeds,
        plans=enabled_plans(chosen, settings),
        limit=settings.servicenow_sync_strict_page_limit,
        clock_skew_seconds=settings.servicenow_sync_clock_skew_seconds,
        overlap_seconds=settings.servicenow_sync_overlap_seconds,
        keep_days=settings.record_facts_lookback_days,
        clock=clock,
        slot_budget=slot_budget,
        require_total_count=settings.servicenow_sync_require_total_count,
    )


__all__ = ["build_round_service", "build_slot_budget", "enabled_plans"]
