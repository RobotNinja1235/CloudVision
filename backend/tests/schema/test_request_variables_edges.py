"""Two edges of the request-variables plan that the owner's matrix names (V07 and V11).

* V07 - several ownerships point at one answer (``sc_item_option_mtom`` is many-to-many): when the
  answer changes on its own clock, **every** ownership that points at it is brought up to date,
  though none of the ownership rows moved.
* V11 - an answer arrives for a request the mirror does not have yet: it is kept, with the request
  it names, and nothing is invented to hold it.

Real PostgreSQL and a mock instance counted at the HTTP transport, as the plan's other tests.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from tests.schema.plan_instance import PlanInstance
from tests.schema.test_incremental_sync import sys_id
from tests.schema.test_request_variables_plan import (
    MTOM,
    NOW,
    START,
    again,
    answer,
    baseline,
    service,
    stamp,
    stored,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("variables_plan_on")]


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


class TestSeveralOwnershipsOfOneAnswer:
    def test_changing_the_shared_answer_updates_every_ownership_that_points_at_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        shared = sys_id("0shared")
        rows = []
        for index, request in enumerate(("1", "2", "3")):
            row = answer(f"s{index}", request=request, name="project", value="alpha")
            row["sc_item_option"] = shared
            rows.append(row)
        instance = PlanInstance({MTOM: rows})
        service(instance, factory).run_round()
        assert {variable.value_text for variable in stored(factory).values()} == {"alpha"}

        # The answer changes on its own clock; the three ownership rows do not move at all.
        moved = NOW + timedelta(minutes=10)
        for row in rows:
            row["sc_item_option.value"] = "beta"
            row["sc_item_option.sys_updated_on"] = stamp(moved)
        with again():
            service(instance, factory, now=NOW + timedelta(hours=1)).run_round()

        after = stored(factory)
        assert len(after) == 3
        assert {variable.value_text for variable in after.values()} == {"beta"}
        assert {variable.request_sys_id for variable in after.values()} == {
            sys_id("1"),
            sys_id("2"),
            sys_id("3"),
        }
        # One request in each round for the whole thing - not one per ownership.
        assert instance.requests_for(MTOM) == 2


class TestAnOwnershipRelinkedToAnotherAnswer:
    """The ownership row is the relationship; an answer's own clock only orders *that* answer."""

    @staticmethod
    def relinked(row: dict[str, object], *, to: str, value: str, answer_clock: datetime) -> None:
        row["sys_updated_on"] = stamp(NOW + timedelta(minutes=10))  # the ownership moved
        row["sc_item_option"] = sys_id(to)
        row["sc_item_option.value"] = value
        row["sc_item_option.sys_updated_on"] = stamp(answer_clock)
        row["sc_item_option.sys_created_on"] = stamp(answer_clock)

    def test_the_newer_ownership_wins_though_its_new_answer_is_older_than_the_old_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        row = answer(
            "a",
            name="project",
            value="old",
            updated=START + timedelta(minutes=10),
            option_updated=START + timedelta(minutes=20),
        )
        instance = PlanInstance({MTOM: [row]})
        service(instance, factory).run_round()
        assert next(iter(stored(factory).values())).value_text == "old"

        # The ownership is re-linked to another answer that was last touched a day ago.
        self.relinked(row, to="0other", value="new", answer_clock=START - timedelta(days=1))
        with again():
            outcome = service(instance, factory, now=NOW + timedelta(hours=1)).run_round()

        kept = next(iter(stored(factory).values()))
        assert (kept.option_sys_id, kept.value_text) == (sys_id("0other"), "new")
        assert outcome.tables[0].detail["updated"] == 1
        assert outcome.tables[0].detail.get("discarded", 0) == 0

    def test_an_older_ownership_never_replaces_a_newer_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        row = answer("a", name="project", value="current", updated=NOW - timedelta(minutes=1))
        instance = PlanInstance({MTOM: [row]})
        service(instance, factory).run_round()

        # A copy of the ownership that is older than the stored one (inside the overlap window,
        # so the next round reads it again).
        stale = answer("a", name="project", value="stale", updated=NOW - timedelta(minutes=3))
        instance.corpus[MTOM] = [stale]
        with again():
            outcome = service(instance, factory, now=NOW + timedelta(hours=1)).run_round()

        assert next(iter(stored(factory).values())).value_text == "current"
        assert outcome.tables[0].detail.get("discarded") == 1

    def test_the_same_answer_with_an_older_clock_does_not_replace_a_newer_value(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        row = answer(
            "a",
            name="project",
            value="newer",
            updated=START + timedelta(minutes=10),
            option_updated=START + timedelta(minutes=20),
        )
        instance = PlanInstance({MTOM: [row]})
        service(instance, factory).run_round()

        # The ownership moved, still pointing at the same answer, but this copy of the answer is
        # older than the one already stored.
        replay = dict(row)
        replay["sys_updated_on"] = stamp(NOW + timedelta(minutes=10))
        replay["sc_item_option.value"] = "older"
        replay["sc_item_option.sys_updated_on"] = stamp(START + timedelta(minutes=12))
        instance.corpus[MTOM] = [replay]
        with again():
            outcome = service(instance, factory, now=NOW + timedelta(hours=1)).run_round()

        assert next(iter(stored(factory).values())).value_text == "newer"
        assert outcome.tables[0].detail.get("discarded") == 1


class TestAnAnswerBeforeItsRequest:
    def test_it_is_kept_with_the_request_it_names_and_no_request_is_invented(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        instance = PlanInstance({MTOM: [answer("a", request="9", name="project", value="alpha")]})

        service(instance, factory).run_round()

        kept = stored(factory)
        assert len(kept) == 1
        only = next(iter(kept.values()))
        assert (only.request_sys_id, only.value_text) == (sys_id("9"), "alpha")
        with factory() as session:
            assert (
                session.execute(
                    text("SELECT count(*) FROM sc_req_item WHERE sys_id = :id"),
                    {"id": sys_id("9")},
                ).scalar_one()
                == 0
            )
