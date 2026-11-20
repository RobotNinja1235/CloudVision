"""The record-facts steps that used to read ServiceNow, now reading what the plans hold.

They are built with **no client at all**, so they cannot ask the instance for anything - the only
way a table is read is the round's one request per table (``test_servicenow_feeds``,
``test_request_variables_plan``, ``test_first_response_plan``). What is asserted here is what they
conclude from the plans' tables, and that they refuse to conclude when a plan cannot speak for a
record:

* a plan with no baseline is not read, and the step says so instead of writing from nothing;
* a source the registry switches off is reported as off, never as a quiet success;
* the request-variables step reads no plan at all (2026-11-07): the variables are asked for by name
  in the request's own read and kept under ``sc_req_item.attributes``: that is what it decides from.
"""

from __future__ import annotations

import contextlib
import dataclasses
import inspect
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.models.record_facts import (
    IncidentSla,
    IncidentSlaCheck,
    RequestItemVariables,
    SlaDefinition,
)
from app.models.servicenow_feed import ServiceNowFeedRow
from app.services.record_facts.forms import FormMapping, load_mapping
from app.services.record_facts.request_variables import RequestVariablesService
from app.services.record_facts.results import STEP_DISABLED, STEP_OK
from app.services.record_facts.sla import SETTLE_AFTER_OPENING, SlaMatchesService
from app.services.servicenow import registry
from app.services.servicenow.registry import FieldDef
from app.services.sync import feeds, watermark
from app.services.sync.cursor import SyncCursor
from tests.schema.test_record_facts import request_item, ticket

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 13, 12, 0, tzinfo=UTC)
OPENED = NOW - timedelta(days=5)
BASELINE = NOW - timedelta(days=30)

MTOM = "sc_item_option_mtom"


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text(
                    "TRUNCATE incident, problem, sc_req_item, incident_first_responses, "
                    "request_item_variables, request_variables, sla_definitions, "
                    "record_fact_steps RESTART IDENTITY CASCADE"
                )
            )
            connection.execute(text("DELETE FROM servicenow_feed_rows"))
            connection.execute(text("DELETE FROM servicenow_feed_baselines"))
            connection.execute(text("DELETE FROM sync_state WHERE source_name = 'servicenow_feed'"))

    empty()
    try:
        yield
    finally:
        empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


@pytest.fixture
def db(factory: sessionmaker[Session]) -> Iterator[Session]:
    with factory() as session:
        yield session


def cover(
    factory: sessionmaker[Session],
    *tables: str,
    baseline: datetime = BASELINE,
    read_through: datetime = NOW,
) -> None:
    """Give each plan a baseline and say how far it has read."""
    for table in tables:
        feeds.bootstrap(factory, table, since=baseline)
        with factory() as session, session.begin():
            for logical in feeds.PLAN_CURSOR_TABLES.get(table, (table,)):
                watermark.set_cursor(
                    session,
                    source_table=logical,
                    cursor=SyncCursor(updated_at=read_through, sys_id=None),
                    source_name=feeds.FEED_SOURCE,
                )


def feed_row(
    factory: sessionmaker[Session],
    table: str,
    sys_id: str,
    *,
    updated: datetime,
    **payload: Any,
) -> None:
    with factory() as session, session.begin():
        session.add(
            ServiceNowFeedRow(
                source_table=table,
                sys_id=sys_id,
                sys_created_on=updated,
                sys_updated_on=updated,
                payload=payload,
            )
        )


@contextlib.contextmanager
def sla_sources_on() -> Iterator[None]:
    """The registry with the two SLA sources switched on (they are off: the pull was cancelled)."""
    live = registry.get_registry()
    changes = {
        name: dataclasses.replace(live.source(name), enabled=True)
        for name in ("task_sla", "contract_sla")
    }
    with registry.use_registry(**changes):
        yield


@pytest.fixture
def definition_id_given(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """``FALSE_URGENT_SLA_SYS_ID`` set for one test; the cached settings are put back after it."""
    sys_id = "d" * 32
    monkeypatch.setenv("FALSE_URGENT_SLA_SYS_ID", sys_id)
    get_settings.cache_clear()
    yield sys_id
    monkeypatch.undo()
    get_settings.cache_clear()


class TestSlaMatches:
    DEFINITION = "d" * 32

    @pytest.fixture(autouse=True)
    def _sources_on(self) -> Iterator[None]:
        with sla_sources_on():
            yield

    def service(self, factory: sessionmaker[Session], **kw: Any) -> SlaMatchesService:
        now = kw.pop("now", NOW)
        return SlaMatchesService(factory, lookback_days=400, clock=lambda: now)

    def task_sla(
        self,
        factory: sessionmaker[Session],
        key: str,
        ticket_id: str,
        *,
        definition: str | None = None,
        when: datetime = OPENED + timedelta(minutes=1),
    ) -> None:
        feed_row(
            factory,
            "task_sla",
            key * 32,
            updated=when,
            task=ticket_id,
            sla=definition or self.DEFINITION,
        )

    def definition(self, factory: sessionmaker[Session], name: str = "Priority Critical - Iron Swords") -> None:
        feed_row(factory, "contract_sla", self.DEFINITION, updated=BASELINE, name=name)

    def test_the_slas_a_ticket_carries_and_the_definitions_names_are_stored(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        ticket(db, "a" * 32)
        cover(factory, "task_sla", "contract_sla")
        self.definition(factory)
        self.task_sla(factory, "1", "a" * 32)

        self.service(factory).run()

        db.expire_all()
        assert db.scalar(select(SlaDefinition.name)) == "Priority Critical - Iron Swords"
        [sla] = db.scalars(select(IncidentSla)).all()
        assert (sla.incident_sys_id, sla.sla_sys_id) == ("a" * 32, self.DEFINITION)

    def test_a_ticket_that_carries_none_is_still_marked_as_looked_at(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        ticket(db, "a" * 32)
        cover(factory, "task_sla", "contract_sla")

        self.service(factory).run()

        db.expire_all()
        assert db.scalars(select(IncidentSla)).all() == []
        assert db.scalar(select(IncidentSlaCheck.incident_sys_id)) == "a" * 32

    def test_an_sla_attached_after_the_ticket_was_looked_at_is_found_though_it_did_not_move(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        """The engine inserts a task_sla row and leaves the ticket's own time where it was."""
        ticket(db, "a" * 32)
        cover(factory, "task_sla", "contract_sla")
        service = self.service(factory)
        service.run()
        self.task_sla(factory, "1", "a" * 32, when=NOW - timedelta(hours=1))

        service.run()

        db.expire_all()
        [sla] = db.scalars(select(IncidentSla)).all()
        assert sla.incident_sys_id == "a" * 32

    def test_an_sla_that_arrives_before_its_ticket_is_matched_when_the_ticket_arrives(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        cover(factory, "task_sla", "contract_sla")
        self.task_sla(factory, "1", "a" * 32)
        service = self.service(factory)
        service.run()
        assert db.scalars(select(IncidentSla)).all() == []

        ticket(db, "a" * 32)
        service.run()

        db.expire_all()
        assert len(db.scalars(select(IncidentSla)).all()) == 1

    def test_a_definition_created_after_the_last_run_is_found_on_the_next(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        cover(factory, "task_sla", "contract_sla")
        service = self.service(factory)
        service.run()
        self.definition(factory, "Priority Critical - Iron Swords")

        service.run()

        db.expire_all()
        assert db.scalar(select(SlaDefinition.name)) == "Priority Critical - Iron Swords"

    def test_a_ticket_opened_before_the_baseline_is_not_called_looked_at(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        """The feed never saw what was attached to it, so 'looked at' would be unchecked."""
        ticket(db, "a" * 32)
        cover(factory, "task_sla", "contract_sla", baseline=OPENED + timedelta(days=1))

        self.service(factory).run()

        db.expire_all()
        assert db.scalars(select(IncidentSlaCheck)).all() == []

    def test_a_ticket_is_not_looked_at_until_the_engine_has_had_time_to_attach_its_slas(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        ticket(db, "a" * 32, opened_at=NOW - timedelta(minutes=10))
        cover(factory, "task_sla", "contract_sla", read_through=NOW)

        self.service(factory).run()

        db.expire_all()
        assert db.scalars(select(IncidentSlaCheck)).all() == []
        assert timedelta(hours=1) == SETTLE_AFTER_OPENING

    def test_a_replayed_run_changes_nothing(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        ticket(db, "a" * 32)
        cover(factory, "task_sla", "contract_sla")
        self.definition(factory)
        self.task_sla(factory, "1", "a" * 32)
        service = self.service(factory)
        service.run()
        service.run()

        db.expire_all()
        assert len(db.scalars(select(IncidentSla)).all()) == 1
        assert len(db.scalars(select(SlaDefinition)).all()) == 1
        assert len(db.scalars(select(IncidentSlaCheck)).all()) == 1

    def test_an_sla_the_source_stops_mentioning_is_not_removed(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        ticket(db, "a" * 32)
        cover(factory, "task_sla", "contract_sla")
        self.task_sla(factory, "1", "a" * 32)
        service = self.service(factory)
        service.run()
        with factory() as session, session.begin():
            session.execute(text("DELETE FROM servicenow_feed_rows WHERE source_table='task_sla'"))

        service.run()

        db.expire_all()
        assert len(db.scalars(select(IncidentSla)).all()) == 1

    def test_without_a_baseline_the_step_is_disabled(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        ticket(db, "a" * 32)
        cover(factory, "contract_sla")

        result = self.service(factory).run()

        assert result.status == STEP_DISABLED
        assert result.detail["missing"] == ["task_sla"]
        db.expire_all()
        assert db.scalars(select(IncidentSlaCheck)).all() == []

    def test_it_is_built_without_a_client_and_cannot_ask_servicenow(self) -> None:
        assert "client" not in inspect.signature(SlaMatchesService).parameters

    def test_a_missing_definitions_feed_is_reported_when_the_id_is_not_given(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        ticket(db, "a" * 32)
        cover(factory, "task_sla")

        result = self.service(factory).run()

        assert result.status == STEP_DISABLED
        assert result.detail["missing"] == ["contract_sla"]

    def test_a_given_definition_id_needs_no_definitions_feed(
        self, db: Session, factory: sessionmaker[Session], definition_id_given: str
    ) -> None:
        """The id and the name are the settings, so ``contract_sla`` is neither read nor needed."""
        ticket(db, "a" * 32)
        cover(factory, "task_sla")
        self.task_sla(factory, "1", "a" * 32, definition=definition_id_given)

        result = self.service(factory).run()

        assert result.status != STEP_DISABLED
        db.expire_all()
        definition = db.scalars(select(SlaDefinition)).one()
        assert (definition.sys_id, definition.name) == (definition_id_given, "Priority Critical - Iron Swords")
        [sla] = db.scalars(select(IncidentSla)).all()
        assert (sla.incident_sys_id, sla.sla_sys_id) == ("a" * 32, definition_id_given)
        assert db.scalar(select(IncidentSlaCheck.incident_sys_id)) == "a" * 32

    def test_the_second_definition_is_named_too_when_its_id_is_given(
        self,
        db: Session,
        factory: sessionmaker[Session],
        definition_id_given: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An incident opened as anything but Urgent carries ``Resolved Incident`` (2026-11-10)."""
        resolved = "e" * 32
        monkeypatch.setenv("RESOLVED_INCIDENT_SLA_SYS_ID", resolved)
        get_settings.cache_clear()
        ticket(db, "a" * 32)
        ticket(db, "b" * 32)
        cover(factory, "task_sla")
        self.task_sla(factory, "1", "a" * 32, definition=definition_id_given)
        self.task_sla(factory, "2", "b" * 32, definition=resolved)

        result = self.service(factory).run()

        assert result.status != STEP_DISABLED
        assert result.detail["definitions"] == 2
        db.expire_all()
        named = {d.sys_id: d.name for d in db.scalars(select(SlaDefinition)).all()}
        assert named == {
            definition_id_given: "Priority Critical - Iron Swords",
            resolved: "Resolved Incident",
        }
        carried = {s.incident_sys_id: s.sla_sys_id for s in db.scalars(select(IncidentSla)).all()}
        assert carried == {"a" * 32: definition_id_given, "b" * 32: resolved}

    def test_a_given_id_still_needs_the_task_sla_feed(
        self, db: Session, factory: sessionmaker[Session], definition_id_given: str
    ) -> None:
        ticket(db, "a" * 32)

        result = self.service(factory).run()

        assert result.status == STEP_DISABLED
        assert result.detail["missing"] == ["task_sla"]


class TestSlaSourcesAreOff:
    """The owner cancelled pulling ``task_sla`` for the company: its registry keeps it off and the
    step says so. (The demonstration reads it since 2026-10-19 - the False Urgent card needs it.)"""

    def test_the_step_reports_the_source_as_off_and_writes_nothing(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        ticket(db, "a" * 32)
        cover(factory, "task_sla", "contract_sla")

        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
            result = SlaMatchesService(factory, lookback_days=400, clock=lambda: NOW).run()

        assert result.status == STEP_DISABLED and result.reason == "source_disabled"
        assert result.detail["disabled_sources"] == ["task_sla", "contract_sla"]
        db.expire_all()
        assert db.scalars(select(IncidentSlaCheck)).all() == []
        assert db.scalars(select(IncidentSla)).all() == []

    def test_one_source_off_is_enough(self, factory: sessionmaker[Session]) -> None:
        live = registry.load_registry(profile=registry.PROFILE_COMPANY)
        task_on = dataclasses.replace(live.source("task_sla"), enabled=True)

        with registry.use_registry(live, task_sla=task_on):
            result = SlaMatchesService(factory, lookback_days=400, clock=lambda: NOW).run()

        assert result.reason == "source_disabled"
        assert result.detail["disabled_sources"] == ["contract_sla"]


def registry_asking_for(*names: str) -> Any:
    """The live registry with the request read asking for exactly these variables BY NAME.

    The shipped registry asks for the four budget answers; a test of the step's own rules (the
    urgent checkbox, a secret-looking name, a form with nothing it reads) names its variables.
    """
    live = registry.get_registry()
    request_item_source = live.source("request_item")
    kept = tuple(item for item in request_item_source.fields if item.key not in VARIABLE_KEYS)
    declared = tuple(
        FieldDef(
            key=name.lower(),
            type="string",
            store_kind="attributes",
            store_name=name.lower(),
            label_he=name,
            source=f"variables.{name}",
        )
        for name in names
    )
    changed = dataclasses.replace(request_item_source, fields=(*kept, *declared))
    return registry.use_registry(request_item=changed)


#: The attribute keys of the four budget answers the shipped registry declares.
VARIABLE_KEYS = frozenset(
    {"requested_cpu", "requested_ram", "requested_block_storage", "requested_object_storage"}
)


class TestRequestVariables:
    """The request's variables, asked for by name in its own read and kept under ``attributes``."""

    MAPPING = FormMapping()
    SHIPPED = load_mapping()
    URGENT = "is_an_urgent_production_issue"

    def service(
        self, factory: sessionmaker[Session], mapping: FormMapping | None = None, **kw: Any
    ) -> RequestVariablesService:
        now = kw.pop("now", NOW)
        return RequestVariablesService(
            factory, mapping=mapping or self.MAPPING, lookback_days=400, clock=lambda: now
        )

    def attributes(
        self,
        factory: sessionmaker[Session],
        request: str,
        *,
        moved: datetime | None = None,
        **answers: Any,
    ) -> None:
        """Merge answers into the request's attributes, as the mirror does key by key.

        ``moved`` also moves the request's own clock: a changed variable moves it on the instance.
        """
        with factory() as session, session.begin():
            session.execute(
                text(
                    "UPDATE sc_req_item SET attributes = attributes || CAST(:answers AS jsonb) "
                    "WHERE sys_id = :id"
                ),
                {"answers": json.dumps(answers), "id": request},
            )
            if moved is not None:
                session.execute(
                    text("UPDATE sc_req_item SET sys_updated_on = :t WHERE sys_id = :id"),
                    {"t": moved, "id": request},
                )

    def drop(self, factory: sessionmaker[Session], request: str, key: str) -> None:
        with factory() as session, session.begin():
            session.execute(
                text("UPDATE sc_req_item SET attributes = attributes - :key WHERE sys_id = :id"),
                {"key": key, "id": request},
            )

    def stored(self, db: Session) -> dict[str, RequestItemVariables]:
        db.expire_all()
        return {r.request_item_sys_id: r for r in db.scalars(select(RequestItemVariables))}

    # -- the budget answers --------------------------------------------------

    def test_the_budget_answers_become_the_resource_facts_in_their_units(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)
        self.attributes(
            factory,
            "a" * 32,
            requested_cpu="110",
            requested_ram="526",
            requested_block_storage="20",
            requested_object_storage="1070",
        )

        result = self.service(factory, self.SHIPPED).run()

        row = self.stored(db)["a" * 32]
        assert result.status == STEP_OK and result.written == 1
        # 526 GiB = 564.788 GB; 20 GiB = 0.021 TB; 1070 GiB = 1.149 TB; a CPU count is a count.
        assert row.cpu_gb == Decimal("110")
        assert row.memory_gb == Decimal("564.788")
        assert row.block_storage_tb == Decimal("0.021")
        assert row.object_storage_tb == Decimal("1.149")
        assert row.resources_source == "variables"
        assert row.variables == {
            "requested_cpu": "110",
            "requested_ram": "526",
            "requested_block_storage": "20",
            "requested_object_storage": "1070",
        }
        assert row.projection_names == sorted(VARIABLE_KEYS)

    def test_zero_is_an_answer_and_not_an_empty_form(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)
        self.attributes(factory, "a" * 32, requested_cpu="0.0", requested_ram="0")

        self.service(factory, self.SHIPPED).run()

        row = self.stored(db)["a" * 32]
        assert row.cpu_gb == Decimal("0") and row.memory_gb == Decimal("0")
        assert row.resources_source == "variables"

    def test_a_variable_beats_the_description_block(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32, description="משאבים מבוקשים:\nCPU: 8 GB\nMemory: 32 GB")
        self.attributes(factory, "a" * 32, requested_cpu="3")

        self.service(factory, self.SHIPPED).run()

        row = self.stored(db)["a" * 32]
        assert row.cpu_gb == Decimal("3")
        # The description still supplies what no variable said.
        assert row.memory_gb == Decimal("32")
        assert row.resources_source == "variables"

    def test_a_cleared_answer_removes_the_variable_and_the_fact(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)
        self.attributes(factory, "a" * 32, requested_cpu="110")
        self.service(factory, self.SHIPPED, now=NOW - timedelta(hours=1)).run()
        assert self.stored(db)["a" * 32].cpu_gb == Decimal("110")

        # Cleared on the instance: the key is carried empty, and the request moved.
        self.attributes(factory, "a" * 32, requested_cpu=None, moved=NOW + timedelta(minutes=5))
        self.service(factory, self.SHIPPED, now=NOW + timedelta(minutes=10)).run()

        row = self.stored(db)["a" * 32]
        assert row.cpu_gb is None and row.variables == {}
        assert row.projection_names == ["requested_cpu"]

    def test_a_blank_answer_is_a_cleared_one(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)
        self.attributes(factory, "a" * 32, requested_cpu="   ")

        self.service(factory, self.SHIPPED).run()

        row = self.stored(db)["a" * 32]
        assert row.cpu_gb is None and row.variables == {}

    def test_what_a_request_does_not_carry_is_left_alone(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        """A fact from an earlier source is not attribute-owned: a missing key does not erase it."""
        request_item(db, "a" * 32)
        with factory() as session, session.begin():
            session.add(
                RequestItemVariables(
                    request_item_sys_id="a" * 32,
                    cpu_gb=Decimal("5"),
                    resources_source="variables",
                    variables={"requested_cpu": "5"},
                    projection_names=[],
                    source_updated_at=NOW - timedelta(hours=1),
                    checked_at=OPENED,
                )
            )

        self.service(factory, self.SHIPPED).run()

        row = self.stored(db)["a" * 32]
        assert row.cpu_gb == Decimal("5") and row.variables == {"requested_cpu": "5"}
        assert row.projection_names == []

    # -- when a request is decided again -----------------------------------------

    def test_an_unchanged_request_costs_no_recomputation(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)
        self.attributes(factory, "a" * 32, requested_cpu="110")
        service = self.service(factory, self.SHIPPED)
        service.run()

        second = service.run()

        assert second.considered == 0

    def test_a_request_that_moved_is_decided_again_and_keeps_what_it_stored(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)
        self.attributes(factory, "a" * 32, requested_cpu="110")
        self.service(factory, self.SHIPPED).run()
        self.attributes(factory, "a" * 32, requested_ram="64", moved=NOW + timedelta(minutes=5))

        later = self.service(factory, self.SHIPPED, now=NOW + timedelta(minutes=10)).run()

        row = self.stored(db)["a" * 32]
        assert later.considered == 1
        assert row.cpu_gb == Decimal("110") and row.memory_gb == Decimal("68.719")

    def test_a_name_that_appears_after_a_reread_is_decided_again_without_the_request_moving(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        """An operator's re-read after the registry gained a field: the attributes gain keys, the
        request's own clock stays - the set of names is what tells."""
        request_item(db, "a" * 32)
        service = self.service(factory, self.SHIPPED)
        service.run()
        assert self.stored(db)["a" * 32].cpu_gb is None

        self.attributes(factory, "a" * 32, requested_cpu="8")
        second = service.run()

        assert second.considered == 1
        assert self.stored(db)["a" * 32].cpu_gb == Decimal("8")

    def test_a_name_the_attributes_no_longer_carry_says_nothing_and_the_fact_stays(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        """An attribute is never removed from a request (a cleared answer is carried as empty),
        so a missing key is not an erased answer: the fact stays and costs no recomputation."""
        request_item(db, "a" * 32)
        self.attributes(factory, "a" * 32, requested_cpu="110")
        service = self.service(factory, self.SHIPPED)
        service.run()

        self.drop(factory, "a" * 32, "requested_cpu")
        second = service.run()

        row = self.stored(db)["a" * 32]
        assert second.considered == 0
        assert row.cpu_gb == Decimal("110") and row.variables == {"requested_cpu": "110"}
        assert row.projection_names == ["requested_cpu"]

    def test_a_row_decided_by_the_old_projection_is_not_wiped_before_the_attributes_are_read(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        """The switch from the variables plan, in any order: the step runs first, finds the
        request's attributes still empty, and leaves what the projection decided; the re-read that
        fills the attributes with the same four names then costs no recomputation."""
        request_item(db, "a" * 32)
        old_names = sorted(VARIABLE_KEYS)
        with factory() as session, session.begin():
            session.add(
                RequestItemVariables(
                    request_item_sys_id="a" * 32,
                    cpu_gb=Decimal("110"),
                    resources_source="variables",
                    variables={"requested_cpu": "110"},
                    projection_names=old_names,
                    source_updated_at=NOW,
                    checked_at=OPENED,
                )
            )
        service = self.service(factory, self.SHIPPED)

        first = service.run()
        assert first.considered == 0
        assert self.stored(db)["a" * 32].cpu_gb == Decimal("110")

        self.attributes(
            factory,
            "a" * 32,
            requested_cpu="110",
            requested_ram="0",
            requested_block_storage="0",
            requested_object_storage="0",
        )
        second = service.run()

        assert second.considered == 0
        assert self.stored(db)["a" * 32].cpu_gb == Decimal("110")

    def test_a_request_without_a_row_is_decided_even_with_nothing_asked_of_its_form(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)

        result = self.service(factory, self.SHIPPED).run()

        row = self.stored(db)["a" * 32]
        assert result.considered == 1
        assert row.urgent_production_issue is None and row.variables == {}
        assert row.cpu_gb is None and row.resources_source is None

    def test_a_request_older_than_the_lookback_is_not_considered(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32, opened_at=NOW - timedelta(days=500))
        self.attributes(factory, "a" * 32, requested_cpu="110")

        result = self.service(factory, self.SHIPPED).run()

        assert result.considered == 0 and self.stored(db) == {}

    # -- what is kept ---------------------------------------------------------------

    def test_resources_come_from_the_explicit_description_block(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(
            db,
            "a" * 32,
            description="משאבים מבוקשים:\nObject Storage: 10 TB\nMemory: 32 GB\nCPU: 8 GB",
        )

        self.service(factory).run()

        row = self.stored(db)["a" * 32]
        assert row.object_storage_tb == Decimal("10")
        assert row.memory_gb == Decimal("32")
        assert row.cpu_gb == Decimal("8")
        assert row.resources_source == "description"

    def test_other_attributes_of_the_request_are_not_a_form_answer(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        """The requester, the catalogue name: attributes, but not variables by name."""
        request_item(db, "a" * 32)
        self.attributes(
            factory,
            "a" * 32,
            requester_name="Dana",
            requester_phone="0521111111",
            catalog_item_name="Increase Your Budget",
            requested_cpu="110",
        )

        self.service(factory, self.SHIPPED).run()

        row = self.stored(db)["a" * 32]
        assert row.variables == {"requested_cpu": "110"}
        assert row.projection_names == ["requested_cpu"]

    def test_only_the_variables_a_fact_is_read_from_are_kept(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)
        self.attributes(factory, "a" * 32, requested_cpu="110", home_address="secret street")

        with registry_asking_for("requested_cpu", "home_address"):
            self.service(factory, self.SHIPPED).run()

        row = self.stored(db)["a" * 32]
        assert row.variables == {"requested_cpu": "110"}
        # ...though the step knows the form carried both.
        assert row.projection_names == ["home_address", "requested_cpu"]

    # -- the urgent checkbox, when a registry attribute carries it ------------------------

    def test_the_urgent_variable_is_read_when_the_request_read_asks_for_it(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)
        self.attributes(factory, "a" * 32, is_an_urgent_production_issue="true")

        with registry_asking_for(self.URGENT):
            result = self.service(factory).run()

        row = self.stored(db)["a" * 32]
        assert result.status == STEP_OK
        assert row.urgent_production_issue is True
        assert row.variables == {"is_an_urgent_production_issue": "true"}

    def test_an_unchecked_box_is_normal_and_a_yes_word_is_not_a_checkbox(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)
        request_item(db, "b" * 32)
        self.attributes(factory, "a" * 32, is_an_urgent_production_issue="false")
        self.attributes(factory, "b" * 32, is_an_urgent_production_issue="yes")

        with registry_asking_for(self.URGENT):
            self.service(factory).run()

        rows = self.stored(db)
        assert rows["a" * 32].urgent_production_issue is False
        assert rows["b" * 32].urgent_production_issue is None

    def test_a_request_with_no_stored_answer_is_not_read_as_unchecked(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)

        with registry_asking_for(self.URGENT):
            self.service(factory).run()

        assert self.stored(db)["a" * 32].urgent_production_issue is None

    def test_the_name_is_matched_without_regard_to_case(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)
        self.attributes(factory, "a" * 32, is_an_urgent_production_issue="true")

        with registry_asking_for("Is_An_Urgent_Production_Issue"):
            self.service(factory).run()

        assert self.stored(db)["a" * 32].urgent_production_issue is True

    # -- when the step cannot say anything ---------------------------------------------

    def test_a_registry_that_asks_for_no_variable_by_name_disables_the_step_and_says_why(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        request_item(db, "a" * 32)

        with registry_asking_for():
            result = self.service(factory).run()

        assert result.status == STEP_DISABLED and result.reason == "no_variable_fields"
        assert self.stored(db) == {}

    def test_the_step_no_longer_depends_on_the_variables_plan_being_on(
        self, db: Session, factory: sessionmaker[Session]
    ) -> None:
        """The plan is off in the shipped registry; the step reads the request's own attributes."""
        assert not registry.get_registry().source("request_variables").enabled
        request_item(db, "a" * 32)
        self.attributes(factory, "a" * 32, requested_cpu="110")

        result = self.service(factory, self.SHIPPED).run()

        assert result.status == STEP_OK and self.stored(db)["a" * 32].cpu_gb == Decimal("110")

    def test_it_reads_the_requests_attributes_and_not_the_projection(self) -> None:
        import app.services.record_facts.request_variables as module

        source = inspect.getsource(module)
        assert "r.attributes" in source
        assert "FROM request_variables" not in source
        assert "servicenow_feed_rows" not in source

    def test_it_is_built_without_a_client_and_cannot_ask_servicenow(self) -> None:
        assert "client" not in inspect.signature(RequestVariablesService).parameters

    def test_the_shipped_mapping_names_exist_in_the_registry_request_read(self) -> None:
        """The two files say the same four names: a rename in one without the other is caught."""
        for profile in (registry.PROFILE_COMPANY, registry.PROFILE_PDI):
            item = registry.load_registry(profile=profile).source("request_item")
            asked = set(item.variable_attributes().values())
            named = {name for names in self.SHIPPED.resources.values() for name in names}

            assert named <= asked, (profile, sorted(named - asked))
