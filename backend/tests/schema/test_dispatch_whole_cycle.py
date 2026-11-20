"""A whole busy cycle under the enforced budget: one GET per table, however it is asked.

The activity children are the code the review found a second GET in (a fill after the detection, a
second list of the files, a version check after the downloads). With the hourly budget enforced at
the transport those are no longer a matter of how the service is written: a request with no claim,
or a second request to a claimed table, does not leave. What is pinned, on a recording instance and
real PostgreSQL:

* a busy strict cycle - changed rows, a new file, bytes - sends one request per table and one per
  file, and the gate refuses nothing: the service holds its claims;
* a restarted worker, a second worker and a manual command in the same slot send nothing;
* code that reaches past the service - a stray read of a claimed table, of one nobody claimed -
  is refused before it leaves;
* the older walk (page after page, a fill) cannot run under the budget at all: every request it
  makes is refused, and none reaches the instance;
* the evidence counts what left: per instance, table and slot, never more than one table request.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow_plans import ServiceNowDispatch
from app.services.servicenow import access, dispatch
from app.services.servicenow.exceptions import ServiceNowDispatchRefused

from .activity_children_support import INSTANCE
from .attachment_world import CHANGE, EXECUTION, V2, A, put_file, wipe
from .strict_cycle_world import (
    FILES,
    SECOND,
    asked,
    budgeted,
    enforced,
    run,
    step,
    stream,
    synced,
    wipe_budget,
)

pytestmark = pytest.mark.integration

HOUR = timedelta(hours=1)


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    def wipe_all() -> None:
        wipe(schema_engine)
        wipe_budget(schema_engine)

    wipe_all()
    yield
    wipe_all()


def evidence(session_factory: sessionmaker[Session]) -> list[ServiceNowDispatch]:
    with session_factory() as session:
        return list(
            session.execute(select(ServiceNowDispatch).order_by(ServiceNowDispatch.id)).scalars()
        )


def table_requests(rows: list[ServiceNowDispatch]) -> Counter[tuple[str, str]]:
    """Admitted table requests per (table, slot): the quantity the budget limits to one."""
    return Counter(
        (r.source_table, r.slot_start.isoformat())
        for r in rows
        if r.resource == "table" and r.admitted
    )


def busy_world(session_factory: sessionmaker[Session]):  # noqa: ANN201 - the fake instance
    """A published world with a slot's worth of change waiting in the source."""
    fake = synced(session_factory)
    fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
    fake.put(EXECUTION, step(3, A, "Cut over", updated="2026-10-06 12:07:00"))
    put_file(fake, 1, A, "plan.txt", b"the plan", version=V2)
    put_file(fake, 2, A, "notes.txt", b"the notes", version=V2)
    return fake


class TestABusyStrictCycle:
    def test_one_request_per_table_and_per_file_and_nothing_refused(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = busy_world(session_factory)
        before = asked(fake)

        result = run(
            budgeted(fake, session_factory, activity_files_window_enabled=True),
            gate=enforced(session_factory),
        )

        rows = evidence(session_factory)
        assert result.status == "succeeded"
        assert [r.refusal for r in rows if not r.admitted] == []
        assert set(table_requests(rows).values()) == {1}
        assert {table for table, _ in table_requests(rows)} == {EXECUTION, FILES}
        assert {table: asked(fake)[table] - before[table] for table in (EXECUTION, FILES)} == {
            EXECUTION: 1,
            FILES: 1,
        }
        assert asked(fake)[CHANGE] == before[CHANGE]
        binaries = [r for r in rows if r.resource == "binary"]
        assert sorted(r.resource_key or "" for r in binaries) == sorted(
            [fake.store["sys_attachment"][0]["sys_id"], fake.store["sys_attachment"][1]["sys_id"]]
        )
        assert {r.source_instance for r in rows} == {INSTANCE}

    def test_every_request_says_how_it_ended(self, session_factory: sessionmaker[Session]) -> None:
        fake = busy_world(session_factory)

        run(
            budgeted(fake, session_factory, activity_files_window_enabled=True),
            gate=enforced(session_factory),
        )

        rows = evidence(session_factory)
        assert rows and all(r.finished_at is not None and r.status_code == 200 for r in rows)

    def test_a_restarted_worker_a_second_worker_and_a_manual_command_send_nothing(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = busy_world(session_factory)
        run(
            budgeted(fake, session_factory, activity_files_window_enabled=True),
            gate=enforced(session_factory),
        )
        requests = len(fake.requests)
        rows = len(evidence(session_factory))

        later = SECOND + timedelta(minutes=25)
        for _worker in range(3):
            again = run(
                budgeted(fake, session_factory, now=later, activity_files_window_enabled=True),
                gate=enforced(session_factory, later),
            )
            assert stream(again, EXECUTION).blockage == "slot_claimed"

        assert len(fake.requests) == requests
        assert len(evidence(session_factory)) == rows


class TestCodeThatReachesPastTheService:
    def test_a_stray_read_of_a_claimed_table_or_an_unclaimed_one_does_not_leave(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = busy_world(session_factory)
        run(
            budgeted(fake, session_factory, activity_files_window_enabled=True),
            gate=enforced(session_factory),
        )
        requests = len(fake.requests)

        def stray(table: str) -> str:
            with access.synchronization(access.CONTEXT_SCHEDULED, gate=enforced(session_factory)):
                try:
                    fake.client().get_records(table, fields=["sys_id"], limit=1)
                except ServiceNowDispatchRefused as refused:
                    return refused.reason
            return "sent"

        assert stray(EXECUTION) == dispatch.REFUSED_ALREADY_DISPATCHED
        assert stray(CHANGE) == dispatch.REFUSED_UNRESERVED
        assert len(fake.requests) == requests


class TestTheOlderWalkCannotRunUnderTheBudget:
    def test_every_request_it_makes_is_refused_and_none_reaches_the_instance(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = busy_world(session_factory)
        requests = len(fake.requests)

        # Not strict: no claims, page after page, and a fill - the catch-up's way of reading.
        result = run(budgeted(fake, session_factory, strict=False), gate=enforced(session_factory))

        rows = evidence(session_factory)
        assert len(fake.requests) == requests
        assert rows and not any(r.admitted for r in rows)
        assert {r.refusal for r in rows} == {dispatch.REFUSED_UNRESERVED}
        assert result.status != "succeeded"


class TestTheEvidence:
    def test_a_later_slot_is_a_new_budget_and_the_counts_follow_the_slot(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = busy_world(session_factory)
        run(
            budgeted(fake, session_factory, activity_files_window_enabled=True),
            gate=enforced(session_factory),
        )
        next_slot = SECOND + HOUR
        fake.put(EXECUTION, step(4, A, "Close", updated="2026-10-06 13:07:00"))

        run(
            budgeted(fake, session_factory, now=next_slot, activity_files_window_enabled=True),
            gate=enforced(session_factory, next_slot),
        )

        counts = table_requests(evidence(session_factory))
        assert set(counts.values()) == {1}
        assert len({slot for _, slot in counts}) == 2
