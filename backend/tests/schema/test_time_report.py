"""The clocks of the two systems, judged from the answers the hourly rounds already kept.

Real PostgreSQL and the real gate: a request leaves through an in-memory instance, its answer is
kept as ``servicenow_last_requests`` keeps it, and :mod:`app.jobs.servicenow_time_report` reads it
back.
Pinned:

* an instance that shows Israel time and reads the text of a window as UTC is reported as agreeing;
* an instance whose screen shows another zone is reported as disagreeing - not corrected, not
  hidden;
* a window read in another zone (a row older than the window it was asked for) is reported;
* an answer without rows says nothing, and the report says "no evidence yet" (exit code 2);
* nothing here asks the instance anything: the report works on what is stored.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.jobs import cloudvision_doctor, servicenow_time_report
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.sync import servicenow_queries
from app.services.sync.dispatch_gate import MODE_ENFORCE, SlotDispatchGate
from app.services.sync.slots import SlotBudget

pytestmark = pytest.mark.integration

HOST = "clock.service-now.test"
NOW = datetime(2026, 11, 2, 11, 6, 11, tzinfo=UTC)
# The hourly window of the round that starts at NOW: the last closed second, minus the overlap.
QUERY = (
    "sys_updated_on>=2026-11-02 10:05:09^sys_updated_on<=2026-11-02 11:06:11"
    "^ORDERBYsys_updated_on^ORDERBYsys_id"
)


def shown(sys_id: str, utc_text: str, israel_text: str) -> dict[str, Any]:
    return {
        "sys_id": {"value": sys_id, "display_value": sys_id},
        "sys_updated_on": {"value": utc_text, "display_value": israel_text},
    }


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM servicenow_last_requests"))
            connection.execute(text("DELETE FROM servicenow_dispatches"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(
                text("DELETE FROM sync_state WHERE source_name = 'servicenow_schedule'")
            )

    empty()
    yield sessionmaker(schema_engine, expire_on_commit=False)
    empty()


def a_round(
    factory: sessionmaker[Session],
    table: str,
    rows: list[dict[str, Any]],
    query: str = QUERY,
) -> None:
    """One hourly request for ``table``, answered with ``rows`` and kept as the gate keeps it."""

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": rows}, headers={"X-Total-Count": str(len(rows))})

    config = ServiceNowConfig(
        base_url=f"https://{HOST}", username="reader", password="secret", max_retries=0
    )
    client = ServiceNowClient(config, transport=httpx.MockTransport(handle))
    budget = SlotBudget(factory, interval_seconds=3600, source_instance=HOST, clock=lambda: NOW)
    budget.claim(table)  # the schedule reserves the table's request in the slot before it leaves
    gate = SlotDispatchGate(factory, budget, mode=MODE_ENFORCE, clock=lambda: NOW)
    with access.synchronization("scheduled", gate=gate), access.purpose(access.PURPOSE_DELTA_SCAN):
        client.get_records(table, query=query, limit=2000, display_value="all")


def summary_of(factory: sessionmaker[Session], **zones: str):
    from app.services.servicenow import time_evidence

    with factory() as session:
        answers = servicenow_queries.kept_answers(session, instance=HOST)
    return time_evidence.summarise(
        answers,
        account_zone=zones.get("account_zone", "Asia/Jerusalem"),
        literal_zone=zones.get("literal_zone", "UTC"),
    )


class TestTheKeptAnswersAreTheEvidence:
    def test_an_instance_on_israel_time_reading_utc_text_agrees(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(
            factory,
            "incident",
            [
                shown("a" * 32, "2026-11-02 11:00:03", "2026-11-02 13:00:03"),
                shown("b" * 32, "2026-11-02 10:30:00", "2026-11-02 12:30:00"),
            ],
        )

        summary = summary_of(factory)

        assert summary.tables == ["incident"]
        assert summary.display.agrees is True and summary.display.checked == 2
        assert summary.literal_as_configured is True and summary.rows_inside == 2

    def test_a_screen_on_another_zone_is_reported_not_corrected(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(
            factory, "incident", [shown("a" * 32, "2026-11-02 11:00:03", "2026-11-02 04:00:03")]
        )

        summary = summary_of(factory)

        assert summary.display.agrees is False
        assert summary.display.examples[0].expected == "2026-11-02 13:00:03"
        assert summary.as_dict()["display"]["offsets"] == ["-07:00"]

    def test_a_window_read_in_another_zone_is_reported(
        self, factory: sessionmaker[Session]
    ) -> None:
        # Asked for 10:05:09 .. 11:06:11 as UTC text; the rows are two hours older than that.
        a_round(
            factory, "incident", [shown("a" * 32, "2026-11-02 08:30:00", "2026-11-02 10:30:00")]
        )

        summary = summary_of(factory)

        assert summary.literal_as_configured is False
        assert summary.rows_outside == 1
        assert "incident.sys_updated_on" in summary.outside_examples[0]

    def test_an_answer_without_rows_says_nothing(self, factory: sessionmaker[Session]) -> None:
        a_round(factory, "incident", [])

        summary = summary_of(factory)

        assert summary.tables == []
        assert summary.display.agrees is None and summary.literal_as_configured is None

    def test_the_stored_address_is_what_the_window_check_reads(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(
            factory, "incident", [shown("a" * 32, "2026-11-02 11:00:03", "2026-11-02 13:00:03")]
        )

        with factory() as session:
            ((table, url, _answer),) = servicenow_queries.kept_answers(session, instance=HOST)

        assert table == "incident"
        assert "sys_updated_on>=2026-11-02 10:05:09^sys_updated_on<=2026-11-02 11:06:11" in url


#: A window of 125 minutes, the width of a read that waited one round for its parent.
LONG_QUERY = (
    "sys_updated_on>=2026-11-02 09:01:09^sys_updated_on<=2026-11-02 11:06:11"
    "^ORDERBYsys_updated_on^ORDERBYsys_id"
)
#: ... and one of five hours: a wait too, the rule has no longest age.
VERY_LONG_QUERY = (
    "sys_updated_on>=2026-11-02 06:01:09^sys_updated_on<=2026-11-02 11:06:11"
    "^ORDERBYsys_updated_on^ORDERBYsys_id"
)
#: The first read after a first sync begun five minutes before it: from the hand-over less the
#: overlap (60 s here) to the round, eleven minutes in all.
AFTER_FIRST_SYNC_QUERY = (
    "sys_updated_on>=2026-11-02 10:55:09^sys_updated_on<=2026-11-02 11:06:11"
    "^ORDERBYsys_updated_on^ORDERBYsys_id"
)
#: ... and one of a week: the window of a table the owner asked to be read once a week.
WEEK_QUERY = (
    "sys_updated_on>=2026-10-26 10:05:09^sys_updated_on<=2026-11-02 11:06:11"
    "^ORDERBYsys_updated_on^ORDERBYsys_id"
)


def _settings(**overrides: Any) -> Settings:
    return Settings(  # type: ignore[arg-type]
        database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
        frontend_origin="http://localhost:5173",
        # The windows of these tests are the hour and one minute: the overlap of 60 s they use.
        **{"servicenow_sync_overlap_seconds": 60, **overrides},
    )


class TestAReadThatWaitedIsNotAMissedRound:
    """2026-11-07: the doctor and the time report tell a related table that waited for its parent on
    purpose (it asks the whole gap) from a round that was missed (the same width, no reason)."""

    @pytest.fixture(autouse=True)
    def the_database_of_this_test(
        self, monkeypatch: pytest.MonkeyPatch, factory: sessionmaker[Session]
    ) -> None:
        monkeypatch.setattr(servicenow_time_report, "configured_instance", lambda _s: HOST)
        monkeypatch.setattr(cloudvision_doctor, "configured_instance", lambda _s: HOST)

    @pytest.fixture(autouse=True)
    def no_general_sync_of_this_host(self, factory: sessionmaker[Session]) -> Iterator[None]:
        def wipe() -> None:
            with factory() as session:
                session.execute(
                    text("DELETE FROM servicenow_general_syncs WHERE source_instance = :i"),
                    {"i": HOST},
                )
                session.commit()

        wipe()
        yield
        wipe()

    def a_first_sync_handed_over_at(self, factory: sessionmaker[Session], moment: datetime) -> None:
        with factory() as session:
            session.execute(
                text(
                    "INSERT INTO servicenow_general_syncs "
                    "(source_instance, status, months, window_from, anchor_at, handover_at) "
                    "VALUES (:i, 'succeeded', 12, :f, :a, :h)"
                ),
                {"i": HOST, "f": moment - timedelta(days=365), "a": moment, "h": moment},
            )
            session.commit()

    def check(self, factory: sessionmaker[Session], **overrides: Any) -> Any:
        with factory() as session:
            return cloudvision_doctor._window_check(_settings(**overrides), session)

    def test_the_first_read_after_the_first_sync_is_shorter_on_purpose(
        self, factory: sessionmaker[Session]
    ) -> None:
        """2026-11-19: the doctor warned "windows are not the hour" five minutes after the first
        sync of the demonstration. The hourly sync takes over from the hand-over, so its first read
        asks from there (less the overlap): shorter by design, not a second round in the hour."""
        self.a_first_sync_handed_over_at(factory, datetime(2026, 11, 2, 11, 0, 0, tzinfo=UTC))
        a_round(factory, "incident", [], AFTER_FIRST_SYNC_QUERY)

        found = self.check(factory)

        assert found.status == "ok"
        assert "1 are the first read after the first sync" in found.detail
        assert "incident" in found.detail and "0 reads ask for the last" in found.detail

    def test_a_short_window_that_begins_after_the_hand_over_is_still_a_warning(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.a_first_sync_handed_over_at(factory, datetime(2026, 11, 2, 10, 0, 0, tzinfo=UTC))
        a_round(factory, "incident", [], AFTER_FIRST_SYNC_QUERY)

        found = self.check(factory)

        assert found.status == "warn"
        assert "incident asked for 11.0333 min (shorter)" in found.detail

    def test_without_a_first_sync_a_short_window_is_a_warning(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(factory, "incident", [], AFTER_FIRST_SYNC_QUERY)

        assert self.check(factory).status == "warn"

    def test_a_related_table_that_waited_is_said_to_have_waited(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(factory, "incident", [])
        a_round(factory, "u_risk_management", [], LONG_QUERY)

        found = self.check(factory)

        assert found.status == "ok"
        assert "1 reads ask for the last 61 min" in found.detail
        assert "1 waited for their parent on purpose" in found.detail
        assert "u_risk_management" in found.detail

    def test_the_same_width_on_a_table_that_never_waits_is_still_a_missed_round(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(factory, "incident", [], LONG_QUERY)

        found = self.check(factory)

        assert found.status == "warn"
        assert "incident asked for 125.033 min (longer)" in found.detail

    def test_the_sla_read_hangs_on_the_ticket_but_is_not_skipped_by_the_rule(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(factory, "task_sla", [], LONG_QUERY)

        assert self.check(factory).status == "warn"

    def test_the_companys_first_answer_read_waits_for_its_tickets(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The same long window is a wait, not a missed round, where the SLA read follows the quiet
        rule (the company, with the four definitions named): a ticket that did not move cannot have
        completed an SLA row."""
        from app.core.config import Settings
        from app.services.servicenow import registry
        from app.services.sync import sla_response

        named = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            first_response_sla_sys_ids=",".join(f"{number:032x}" for number in (1, 2, 3, 4)),
        )
        monkeypatch.setattr(sla_response, "get_settings", lambda: named)
        a_round(factory, "task_sla", [], LONG_QUERY)

        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
            found = self.check(factory)

        assert found.status == "ok"
        assert "task_sla" in found.detail and "waited" in found.detail

    def test_no_width_makes_a_wait_a_missed_round(self, factory: sessionmaker[Session]) -> None:
        """The owner's rule has no longest age: five hours is as much a wait as two."""
        a_round(factory, "u_risk_management", [], VERY_LONG_QUERY)

        found = self.check(factory)

        assert found.status == "ok"
        assert "u_risk_management" in found.detail and "waited" in found.detail

    def test_a_table_read_on_its_own_period_is_not_judged_against_the_hour(
        self, factory: sessionmaker[Session]
    ) -> None:
        """``kb_category`` is read once a week (owner, 2026-11-09): its window is a week, and a week
        is not a missed hourly round - the doctor said so every week until it was left out."""
        a_round(factory, "incident", [])
        a_round(factory, "kb_category", [], WEEK_QUERY)

        found = self.check(factory)

        assert found.status == "ok"
        assert "1 reads ask for the last 61 min" in found.detail
        assert "read on their own period, not judged against the hour: kb_category" in found.detail
        with factory() as session:
            queries = servicenow_queries.read(session, instance=HOST, now=NOW)
        report = servicenow_time_report._windows(_settings(), queries)
        assert {row["table"] for row in report["requests"]} == {"incident"}

    def test_a_table_of_the_hourly_rhythm_with_a_week_is_still_a_missed_round(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(factory, "incident", [], WEEK_QUERY)

        found = self.check(factory)

        assert found.status == "warn"
        assert "incident asked for" in found.detail and "(longer)" in found.detail

    def test_with_the_rule_off_a_longer_window_is_a_missed_round_again(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(factory, "u_risk_management", [], LONG_QUERY)

        found = self.check(factory, dependent_quiet_enabled=False)

        assert found.status == "warn"

    def test_the_table_report_gives_the_word_and_leaves_the_derived_table_out(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(factory, "u_risk_management", [], LONG_QUERY)
        a_round(factory, "incident", [], LONG_QUERY)
        with factory() as session:
            queries = servicenow_queries.read(session, instance=HOST, now=NOW)

        report = servicenow_time_report._windows(_settings(), queries)

        verdicts = {row["table"]: row["verdict"] for row in report["requests"]}
        assert verdicts == {"u_risk_management": "waited", "incident": "longer"}


class TestTheReportAndTheDoctor:
    @pytest.fixture(autouse=True)
    def the_database_of_this_test(
        self, monkeypatch: pytest.MonkeyPatch, factory: sessionmaker[Session]
    ) -> None:
        monkeypatch.setattr(servicenow_time_report, "get_session_factory", lambda: factory)
        monkeypatch.setattr(servicenow_time_report, "configured_instance", lambda _settings: HOST)
        monkeypatch.setattr(cloudvision_doctor, "configured_instance", lambda _settings: HOST)

    def test_agreeing_answers_give_exit_code_zero_and_a_readable_verdict(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        a_round(
            factory, "incident", [shown("a" * 32, "2026-11-02 11:00:03", "2026-11-02 13:00:03")]
        )

        code = servicenow_time_report.main([])

        output = capsys.readouterr().out
        assert code == servicenow_time_report.EXIT_OK
        assert "Verdict: agrees" in output
        assert "ServiceNow shows the same hour as this application: yes" in output
        assert "all equal to Asia/Jerusalem" in output

    def test_a_disagreeing_answer_gives_exit_code_one(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        a_round(
            factory, "incident", [shown("a" * 32, "2026-11-02 11:00:03", "2026-11-02 04:00:03")]
        )

        code = servicenow_time_report.main([])

        assert code == servicenow_time_report.EXIT_DISAGREES
        assert "Verdict: disagrees" in capsys.readouterr().out

    def test_no_kept_answer_with_rows_gives_exit_code_two(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        a_round(factory, "incident", [])

        code = servicenow_time_report.main([])

        assert code == servicenow_time_report.EXIT_NO_EVIDENCE
        assert "no evidence yet" in capsys.readouterr().out

    def test_a_database_without_the_table_of_kept_answers_still_gets_its_clocks(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        def missing(*_args: object, **_kwargs: object) -> None:
            raise ProgrammingError("SELECT ...", {}, Exception("relation does not exist"))

        monkeypatch.setattr(servicenow_queries, "kept_answers", missing)

        code = servicenow_time_report.main([])

        output = capsys.readouterr().out
        assert code == servicenow_time_report.EXIT_NO_EVIDENCE
        assert "this machine" in output and "database     :" in output
        assert "migrations 0054 and 0055 are not applied here" in output
        assert "Verdict: no evidence yet" in output

    def test_the_json_form_carries_the_same_statement(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        import json

        a_round(
            factory, "incident", [shown("a" * 32, "2026-11-02 11:00:03", "2026-11-02 13:00:03")]
        )

        servicenow_time_report.main(["--json"])

        report = json.loads(capsys.readouterr().out)
        assert report["verdict"] == "agrees"
        assert report["zones"]["instance_shows_the_viewers_hour"] is True
        assert report["evidence"]["literal"]["as_configured"] is True
        assert abs(report["database_minus_machine_seconds"]) < 5

    @staticmethod
    def with_overlap(monkeypatch: pytest.MonkeyPatch, seconds: int) -> None:
        """The overlap the scheduler was started with (a setting read when the process starts)."""
        from app.core.config import get_settings

        monkeypatch.setenv("SERVICENOW_SYNC_OVERLAP_SECONDS", str(seconds))
        get_settings.cache_clear()

    def test_the_report_says_what_window_each_table_asked_for(
        self,
        factory: sessionmaker[Session],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        import json

        from app.core.config import get_settings

        a_round(
            factory, "incident", [shown("a" * 32, "2026-11-02 11:00:03", "2026-11-02 13:00:03")]
        )
        journal = "name=incident^element=comments^element_idIN" + "a" * 32 + "^ORDERBYsys_id"
        a_round(factory, "sys_journal_field", [], query=journal)
        self.with_overlap(monkeypatch, 60)
        try:
            servicenow_time_report.main(["--json"])
        finally:
            monkeypatch.undo()
            get_settings.cache_clear()

        windows = json.loads(capsys.readouterr().out)["windows"]
        by_table = {item["table"]: item for item in windows["requests"]}
        assert windows["expected_minutes"] == 61.0
        incident = by_table["incident"]
        assert incident["from_utc"].startswith("2026-11-02 10:05:09")
        assert incident["to_utc"].startswith("2026-11-02 11:06:11")
        # The same window on the clock of the people who read this application (Israel, UTC+2).
        assert incident["from_viewer"].startswith("2026-11-02T12:05:09+02:00")
        assert incident["minutes"] == 61.0 and incident["verdict"] == "hour_and_overlap"
        # A read of tickets by their ids names no window: said so, not guessed.
        assert by_table["sys_journal_field"]["verdict"] == "none"
        assert by_table["sys_journal_field"]["minutes"] is None

    def test_a_window_that_is_not_the_hour_and_the_overlap_is_named_in_the_readable_report(
        self,
        factory: sessionmaker[Session],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        from app.core.config import get_settings

        a_round(
            factory, "incident", [shown("a" * 32, "2026-11-02 11:00:03", "2026-11-02 13:00:03")]
        )
        self.with_overlap(monkeypatch, 300)  # the owner's rule: 65 minutes. The query asked for 61.
        try:
            servicenow_time_report.main([])
        finally:
            monkeypatch.undo()
            get_settings.cache_clear()

        output = capsys.readouterr().out
        assert "= 65 min" in output
        assert "incident [delta_scan]: 10:05:09 -> 11:06:11 UTC" in output
        assert "(12:05:09 -> 13:06:11 Asia/Jerusalem) = 61 min: SHORTER" in output

    def test_the_doctor_checks_the_window_each_read_asks_for(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.core.config import get_settings

        a_round(
            factory, "incident", [shown("a" * 32, "2026-11-02 11:00:03", "2026-11-02 13:00:03")]
        )
        name = "what window each read asks for"
        try:
            self.with_overlap(monkeypatch, 60)
            with factory() as session:
                as_asked = {
                    c.name: c for c in cloudvision_doctor.time_checks(get_settings(), session)
                }
            self.with_overlap(monkeypatch, 300)
            with factory() as session:
                restart = {
                    c.name: c for c in cloudvision_doctor.time_checks(get_settings(), session)
                }
        finally:
            monkeypatch.undo()
            get_settings.cache_clear()

        assert as_asked[name].status == "ok" and "61" in as_asked[name].detail
        # The setting was changed but the scheduler still asks the old window: the doctor says so.
        assert restart[name].status == "warn"
        assert "restarted" in restart[name].detail and "65" in restart[name].detail

    def test_the_doctor_says_the_same_in_its_own_words(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(
            factory, "incident", [shown("a" * 32, "2026-11-02 11:00:03", "2026-11-02 13:00:03")]
        )
        from app.core.config import get_settings

        with factory() as session:
            checks = cloudvision_doctor.time_checks(get_settings(), session)

        by_name = {check.name: check for check in checks}
        assert by_name["how the instance shows an instant"].status == "ok"
        assert by_name["how the instance reads query text"].status == "ok"

    def test_the_doctor_fails_a_window_the_instance_read_in_another_zone(
        self, factory: sessionmaker[Session]
    ) -> None:
        a_round(
            factory, "incident", [shown("a" * 32, "2026-11-02 08:30:00", "2026-11-02 10:30:00")]
        )
        from app.core.config import get_settings

        with factory() as session:
            checks = cloudvision_doctor.time_checks(get_settings(), session)

        assert {check.name: check.status for check in checks}[
            "how the instance reads query text"
        ] == "fail"

    def test_the_doctor_says_when_the_two_systems_show_two_hours(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.core.config import get_settings

        monkeypatch.setenv("SERVICENOW_TIMEZONE", "Asia/Tokyo")
        get_settings.cache_clear()
        try:
            checks = cloudvision_doctor.zone_checks(get_settings())
        finally:
            monkeypatch.undo()
            get_settings.cache_clear()

        one_hour = next(check for check in checks if check.name == "one hour in both systems")
        assert one_hour.status == "warn" and "Asia/Tokyo" in one_hour.detail

    def test_the_doctor_is_content_when_both_show_the_same_zone(self) -> None:
        from app.core.config import get_settings

        checks = cloudvision_doctor.zone_checks(get_settings())

        one_hour = next(check for check in checks if check.name == "one hour in both systems")
        assert one_hour.status == "ok"


def test_the_clock_of_the_database_is_the_clock_of_this_machine(
    factory: sessionmaker[Session],
) -> None:
    with factory() as session:
        database = session.execute(text("SELECT now()")).scalar_one()

    assert abs(database - datetime.now(UTC)) < timedelta(seconds=5)
