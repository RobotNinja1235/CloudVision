"""The window a request asked for, read back from its own address.

The owner's rule (2026-11-03): every table is read for what changed on ServiceNow's clock in the
last hour and 5 minutes - the hour between two rounds plus the overlap. The address of a kept
request says what it asked for, so the rule can be checked from what is stored, with no request to
the instance. Pinned here, with no database:

* the window is the table's own clock - ``sys_updated_on``, and ``sys_created_on`` for the journal,
  which has no other - both ends or none; a dotted field is another table's column and is not it,
  and a union is the widest of its branches;
* the hour and the overlap are told from a shorter window (a second round in the hour), from a
  longer one (a round was missed and the next caught up) and from no window at all (a cohort read);
* a request that bounds only its own identity - the files list, a journal read of tickets never
  read - says so by having no window, not by a guess.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from app.services.servicenow import time_evidence
from app.services.sync import servicenow_queries

BASE = "https://clock.service-now.test/api/now/table/incident"


def address(query: str) -> str:
    return f"{BASE}?sysparm_query={quote(query)}&sysparm_limit=2000"


def at(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


class TestWindowOf:
    def test_the_two_ends_of_the_tables_own_sys_updated_on(self) -> None:
        query = (
            "sys_updated_on>=2026-11-03 01:05:09^sys_updated_on<=2026-11-03 02:06:11"
            "^ORDERBYsys_updated_on^ORDERBYsys_id"
        )

        assert time_evidence.window_of(query) == (
            at("2026-11-03 01:05:09"),
            at("2026-11-03 02:06:11"),
        )

    def test_a_request_with_no_time_condition_has_no_window(self) -> None:
        assert time_evidence.window_of("name=incident^element=comments^ORDERBYsys_id") == (
            None,
            None,
        )

    def test_one_end_is_not_a_window(self) -> None:
        assert time_evidence.window_of("sys_updated_on>=2026-11-03 01:05:09") == (None, None)

    def test_another_tables_column_is_not_this_tables_window(self) -> None:
        query = (
            "request_item.sys_created_on>=2026-01-01 00:00:00"
            "^sc_item_option.sys_updated_on>=2026-11-03 01:07:41"
            "^sc_item_option.sys_updated_on<=2026-11-03 02:08:41"
        )

        assert time_evidence.window_of(query) == (None, None)

    def test_a_union_is_the_widest_of_its_branches(self) -> None:
        first = "sys_updated_on>=2026-11-03 00:00:00^sys_updated_on<=2026-11-03 02:00:00"
        third = "sys_updated_on>=2026-11-03 01:00:00^sys_updated_on<=2026-11-03 03:00:00"
        query = f"element_idINaa^{first}^NQelement_idINbb^NQelement_idINcc^{third}"

        assert time_evidence.window_of(query) == (
            at("2026-11-03 00:00:00"),
            at("2026-11-03 03:00:00"),
        )

    def test_the_journal_is_windowed_on_the_only_clock_it_has(self) -> None:
        """``sys_journal_field`` has no ``sys_updated_on`` (its entries are written once), so its
        window is on ``sys_created_on`` - and a table's own clock is told by its name."""
        query = (
            "name=incident^element=comments"
            "^sys_created_on>=2026-11-07 12:00:00^sys_created_on<=2026-11-07 13:05:00"
            "^ORDERBYsys_created_on^ORDERBYsys_id"
        )

        assert time_evidence.clock_of("sys_journal_field") == "sys_created_on"
        assert time_evidence.clock_of("incident") == "sys_updated_on"
        assert time_evidence.window_of(query) == (None, None)  # not on the usual clock
        assert time_evidence.window_of(query, time_evidence.clock_of("sys_journal_field")) == (
            at("2026-11-07 12:00:00"),
            at("2026-11-07 13:05:00"),
        )


class TestJudgeWindow:
    HOUR_AND_FIVE = {"interval_minutes": 60.0, "overlap_seconds": 300.0}

    @pytest.mark.parametrize(
        ("minutes", "verdict"),
        [
            (65.0, time_evidence.WINDOW_AS_RULED),
            (65.03, time_evidence.WINDOW_AS_RULED),  # a round starts a few seconds after its slot
            (62.0, time_evidence.WINDOW_AS_RULED),  # inside the tolerance
            (68.0, time_evidence.WINDOW_AS_RULED),
            (61.03, time_evidence.WINDOW_SHORTER),  # the hour and 1 minute: the old overlap of 60
            (30.0, time_evidence.WINDOW_SHORTER),
            (68.5, time_evidence.WINDOW_LONGER),
            (125.0, time_evidence.WINDOW_LONGER),  # a round was missed
            (None, time_evidence.WINDOW_NONE),
        ],
    )
    def test_the_verdict_by_the_width_of_the_window(
        self, minutes: float | None, verdict: str
    ) -> None:
        assert time_evidence.judge_window(minutes, **self.HOUR_AND_FIVE) == verdict

    def test_the_expected_width_follows_the_overlap_that_is_configured(self) -> None:
        # The owner's .env used to say 60: the hour and 1 minute was then the rule.
        assert (
            time_evidence.judge_window(61.03, interval_minutes=60.0, overlap_seconds=60.0)
            == time_evidence.WINDOW_AS_RULED
        )
        assert (
            time_evidence.judge_window(64.0, interval_minutes=60.0, overlap_seconds=60.0)
            == time_evidence.WINDOW_AS_RULED
        )
        # The hour and 5 minutes is long for an overlap of one minute: the setting was changed and
        # the scheduler, which reads it at start, was not restarted - or the other way round.
        assert (
            time_evidence.judge_window(65.0, interval_minutes=60.0, overlap_seconds=60.0)
            == time_evidence.WINDOW_LONGER
        )


class TestAWindowThatWaitedOnPurpose:
    """2026-11-07: a related table that waited for its parent asks the whole gap - that is the rule,
    not a missed round - so the verdict says so, up to the longest wait the rule allows."""

    HOUR_AND_FIVE = {"interval_minutes": 60.0, "overlap_seconds": 300.0}

    @pytest.mark.parametrize(
        ("minutes", "bound", "verdict"),
        [
            (125.0, 175.0, time_evidence.WINDOW_WAITED),
            (175.0, 175.0, time_evidence.WINDOW_WAITED),
            (177.0, 175.0, time_evidence.WINDOW_WAITED),  # inside the tolerance of the bound
            (200.0, 175.0, time_evidence.WINDOW_LONGER),  # past a bound: a missed round
            (125.0, None, time_evidence.WINDOW_LONGER),  # a read that never waits
            (65.0, 175.0, time_evidence.WINDOW_AS_RULED),  # waiting does not change an hour
            (30.0, 175.0, time_evidence.WINDOW_SHORTER),
            (None, 175.0, time_evidence.WINDOW_NONE),
        ],
    )
    def test_the_verdict(self, minutes: float | None, bound: float | None, verdict: str) -> None:
        assert (
            time_evidence.judge_window(minutes, waited_up_to_minutes=bound, **self.HOUR_AND_FIVE)
            == verdict
        )


class TestADeliberateWaitHasNoBound:
    """The owner's rule has no longest age: a read that hangs on a quiet parent waits as long as the
    parent is quiet, so whatever the width of the window it then asks, it is a wait and not a
    missed round - but only for the reads the rule covers."""

    @staticmethod
    def settings(**overrides: object) -> SimpleNamespace:
        values: dict[str, object] = {"dependent_quiet_enabled": True}
        return SimpleNamespace(**{**values, **overrides})

    @staticmethod
    def table(
        name: str, link: str | None, role: str = "dependent"
    ) -> servicenow_queries.TableQuery:
        return servicenow_queries.TableQuery(table=name, link=link, role=role)

    @pytest.mark.parametrize("link", ["related_rows", "files", "journal", "sla_answers"])
    def test_what_hangs_on_a_parent_the_rule_covers_may_wait_for_ever(self, link: str) -> None:
        bound = servicenow_queries.waiting_bound_minutes(self.settings(), self.table("x", link))

        assert bound == math.inf
        # So a window of two weeks is a wait, not a missed round.
        assert (
            time_evidence.judge_window(
                14 * 24 * 60.0,
                interval_minutes=60.0,
                overlap_seconds=300.0,
                waited_up_to_minutes=bound,
            )
            == time_evidence.WINDOW_WAITED
        )

    @pytest.mark.parametrize("link", ["sla", "sla_definitions", "variables", None])
    def test_a_read_the_rule_does_not_skip_never_waits(self, link: str | None) -> None:
        assert (
            servicenow_queries.waiting_bound_minutes(self.settings(), self.table("x", link)) is None
        )

    def test_an_independent_table_never_waits(self) -> None:
        assert (
            servicenow_queries.waiting_bound_minutes(
                self.settings(), self.table("incident", None, role="parent")
            )
            is None
        )

    def test_task_sla_hangs_on_the_tickets_in_two_ways(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The staged feed (the demonstration's, until it names the four definitions) is asked every
        round, and so is the demonstration's combined read once they are named (a new SLA row does
        not move its ticket, and the card needs it); the company's read of the first answers
        waits for its tickets, as the journal does."""
        from app.core.config import Settings
        from app.services.servicenow import registry
        from app.services.sync import sla_response

        ids = ",".join(f"{number:032x}" for number in (1, 2, 3, 4))
        named = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            first_response_sla_sys_ids=ids,
        )
        unnamed = Settings(database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db")
        monkeypatch.setattr(sla_response, "get_settings", lambda: named)
        company = registry.load_registry(profile=registry.PROFILE_COMPANY)

        monkeypatch.setattr(sla_response, "get_settings", lambda: unnamed)
        assert servicenow_queries.dependency_of("task_sla") == ("incident", "sla")
        monkeypatch.setattr(sla_response, "get_settings", lambda: named)
        assert servicenow_queries.dependency_of("task_sla") == ("incident", "sla")
        with registry.use_registry(company):
            assert servicenow_queries.dependency_of("task_sla") == ("incident", "sla_answers")
            monkeypatch.setattr(sla_response, "get_settings", lambda: unnamed)
            assert servicenow_queries.dependency_of("task_sla") == ("incident", "sla")

    def test_with_the_rule_off_nothing_waits(self) -> None:
        assert (
            servicenow_queries.waiting_bound_minutes(
                self.settings(dependent_quiet_enabled=False), self.table("x", "related_rows")
            )
            is None
        )


class TestRequestWindows:
    def test_each_kept_request_becomes_its_window(self) -> None:
        asked = time_evidence.request_windows(
            [
                (
                    "incident",
                    "delta_scan",
                    at("2026-11-03 02:06:12"),
                    address(
                        "sys_updated_on>=2026-11-03 01:05:09^sys_updated_on<=2026-11-03 02:06:11"
                    ),
                    9,
                ),
                (
                    "sys_attachment",
                    "files_window_list",
                    at("2026-11-03 02:07:43"),
                    address("table_sys_idINaa,bb^table_nameINchange_request"),
                    0,
                ),
                ("task_sla", "feed_sync", None, None, None),
                (
                    "sys_journal_field",
                    "feed_sync",
                    at("2026-11-07 13:08:41"),
                    address(
                        "name=incident^element=comments"
                        "^sys_created_on>=2026-11-07 12:03:42^sys_created_on<=2026-11-07 13:08:41"
                    ),
                    3,
                ),
            ]
        )

        incident, files, never, journal = asked
        assert incident.minutes == pytest.approx(61.03, abs=0.01) and incident.rows == 9
        assert files.low is None and files.high is None and files.minutes is None
        assert never.minutes is None
        # The journal's window is read on its own clock: the hour and the overlap, like the others.
        assert journal.minutes == pytest.approx(65.0, abs=0.05) and journal.rows == 3
