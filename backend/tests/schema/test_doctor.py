"""The doctor: a read-only status of an installation that never prints a secret (S-series)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.core.config import get_settings
from app.jobs import cloudvision_doctor as doctor

pytestmark = pytest.mark.integration

SENTINEL = "never-print-this-sentinel"


def run(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, **env: str
) -> tuple[int, list[dict[str, str]], str]:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    code = doctor.main(["--json"])
    out = capsys.readouterr().out
    return code, json.loads(out), out


def named(checks: list[dict[str, str]], name: str) -> dict[str, str]:
    return next(item for item in checks if item["name"] == name)


class TestTheDoctor:
    def test_it_reports_the_migration_head_and_the_database(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, checks, _ = run(capsys, monkeypatch)

        assert named(checks, "migrations")["status"] == "ok"
        assert named(checks, "pgvector")["status"] == "ok"
        assert named(checks, "connection")["status"] == "ok"

    def test_a_missing_instance_is_a_failure_and_the_exit_code_says_so(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("SERVICENOW_URL", raising=False)

        code, checks, _ = run(capsys, monkeypatch)

        assert named(checks, "ServiceNow instance")["status"] == "fail"
        assert code == 1

    def test_no_secret_is_printed(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, checks, out = run(
            capsys,
            monkeypatch,
            SERVICENOW_URL="https://dev285329.service-now.com",
            SERVICENOW_USERNAME="reader",
            SERVICENOW_PASSWORD=SENTINEL,
        )

        assert SENTINEL not in out
        assert named(checks, "ServiceNow credentials")["status"] == "ok"
        assert named(checks, "ServiceNow instance")["detail"] == "dev285329.service-now.com"

    def test_a_required_handoff_that_is_not_declared_fails(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, checks, _ = run(
            capsys,
            monkeypatch,
            SERVICENOW_URL="https://dev285329.service-now.com",
            SERVICENOW_HANDOFF_REQUIRED="true",
        )

        assert named(checks, "handoff")["status"] == "fail"

    def test_the_zones_are_listed_with_what_each_one_is(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, checks, _ = run(capsys, monkeypatch)

        detail = named(checks, "zones")["detail"]
        assert "canonical=UTC" in detail and "query literal=UTC" in detail


class TestTheFirstSync:
    """The system's first sync (the general sync): the doctor says where it stands (2026-11-10)."""

    HOST = "dev285329.service-now.com"
    URL = f"https://{HOST}"

    @pytest.fixture(autouse=True)
    def clean(self, schema_engine) -> Iterator[None]:  # type: ignore[no-untyped-def]
        def wipe() -> None:
            with schema_engine.begin() as connection:
                connection.execute(text("DELETE FROM servicenow_general_syncs"))
                connection.execute(
                    text(
                        "DELETE FROM sync_state WHERE source_name = 'servicenow' AND source_table "
                        "IN ('incident', 'problem', 'sc_req_item', 'change_request')"
                    )
                )

        wipe()
        yield
        wipe()

    def seed(self, schema_engine, status: str, *, tables: dict[str, str] | None = None) -> None:  # type: ignore[no-untyped-def]
        anchor = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)
        with schema_engine.begin() as connection:
            run_id = connection.execute(
                text(
                    "INSERT INTO servicenow_general_syncs "
                    "(source_instance, status, months, window_from, anchor_at, handover_at) "
                    "VALUES (:i, :s, 12, :f, :a, :h) RETURNING id"
                ),
                {
                    "i": self.HOST,
                    "s": status,
                    "f": anchor - timedelta(days=365),
                    "a": anchor,
                    "h": anchor - timedelta(seconds=2),
                },
            ).scalar_one()
            for table, state in (tables or {}).items():
                connection.execute(
                    text(
                        "INSERT INTO servicenow_general_sync_tables "
                        "(run_id, source_table, family, status, date_field) "
                        "VALUES (:r, :t, 'mirror', :s, 'sys_created_on')"
                    ),
                    {"r": run_id, "t": table, "s": state},
                )

    def test_a_database_whose_first_sync_has_not_begun_is_warned_and_told_how(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, checks, _ = run(capsys, monkeypatch, SERVICENOW_URL=self.URL)

        found = named(checks, "general sync")
        assert found["status"] == "warn"
        assert "the hourly rounds wait" in found["detail"]
        assert "servicenow_general_sync --dry-run" in found["detail"]

    def test_a_database_loaded_another_way_is_not_pushed_to_run_it(
        self,
        schema_engine,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
    ) -> None:
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO sync_state (source_name, source_table, last_successful_watermark) "
                    "VALUES ('servicenow', 'incident', now())"
                )
            )

        _, checks, _ = run(capsys, monkeypatch, SERVICENOW_URL=self.URL)

        assert named(checks, "general sync")["status"] == "info"

    def test_a_pass_that_succeeded_says_where_the_hourly_sync_continues_from(
        self,
        schema_engine,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
    ) -> None:
        self.seed(schema_engine, "succeeded", tables={"incident": "handed_over"})

        _, checks, _ = run(capsys, monkeypatch, SERVICENOW_URL=self.URL)

        found = named(checks, "general sync")
        assert found["status"] == "ok"
        assert "2025-11-10 12:00 .. 2026-11-10 12:00 UTC" in found["detail"]
        assert "the hourly sync continues from 2026-11-10 11:59 UTC" in found["detail"]

    def test_a_table_the_pass_handed_over_is_a_first_load_that_is_done(
        self,
        schema_engine,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
    ) -> None:
        """The first-load group used to ask for ``servicenow_bootstrap --plan`` of every table of a
        database the general sync had loaded: advice for the way the owner replaced."""
        self.seed(schema_engine, "succeeded", tables={"incident": "handed_over"})
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE servicenow_general_sync_tables SET rows_written = 17000, "
                    "handed_over_at = :at WHERE source_table = 'incident'"
                ),
                {"at": datetime(2026, 11, 10, 11, 59, tzinfo=UTC)},
            )

        _, checks, _ = run(capsys, monkeypatch, SERVICENOW_URL=self.URL)

        found = named(checks, "incident")
        assert found["status"] == "ok"
        assert "loaded by the general sync, 17000 written" in found["detail"]
        assert "the hourly sync continues from 2026-11-10 11:59 UTC" in found["detail"]

    def test_a_table_with_no_first_load_is_pointed_at_the_general_sync_first(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, checks, _ = run(capsys, monkeypatch, SERVICENOW_URL=self.URL)

        found = named(checks, "problem")
        assert found["status"] == "warn"
        assert "servicenow_general_sync --dry-run" in found["detail"]
        assert found["detail"].index("servicenow_general_sync") < found["detail"].index(
            "servicenow_bootstrap"
        )

    def test_a_pass_that_did_not_finish_fails_names_the_tables_and_says_how_to_go_on(
        self,
        schema_engine,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
    ) -> None:
        self.seed(schema_engine, "partial", tables={"incident": "handed_over", "problem": "failed"})

        _, checks, _ = run(capsys, monkeypatch, SERVICENOW_URL=self.URL)

        assert named(checks, "general sync")["status"] == "fail"
        assert "goes on where it stopped" in named(checks, "general sync")["detail"]
        assert named(checks, "tables not loaded")["detail"] == "problem"

    def test_rows_that_could_not_be_converted_are_warned_by_table(
        self,
        schema_engine,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
    ) -> None:
        self.seed(schema_engine, "succeeded", tables={"incident": "handed_over"})
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE servicenow_general_sync_tables SET rows_failed = 3 "
                    "WHERE source_table = 'incident'"
                )
            )

        _, checks, _ = run(capsys, monkeypatch, SERVICENOW_URL=self.URL)

        found = named(checks, "rows not loaded")
        assert found["status"] == "warn"
        assert found["detail"] == "incident 3"

    def test_without_an_instance_there_is_nothing_to_say(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("SERVICENOW_URL", raising=False)

        _, checks, _ = run(capsys, monkeypatch)

        assert all(item["name"] != "general sync" for item in checks)


class TestTheFirstAnswerFromTheSlas:
    """The company's first answer, read from the ticket's SLA: what the doctor says (2026-11-19)."""

    IDS = ",".join(f"{number:032x}" for number in (0xA1, 0xB2, 0xC3, 0xD4))

    @pytest.fixture(autouse=True)
    def clean(self, schema_engine) -> Iterator[None]:  # type: ignore[no-untyped-def]
        def wipe() -> None:
            with schema_engine.begin() as connection:
                connection.execute(text("DELETE FROM servicenow_general_syncs"))
                connection.execute(text("DELETE FROM incident_sla_responses"))
                connection.execute(
                    text(
                        "DELETE FROM sync_runs "
                        "WHERE run_type = 'feed_sync' AND source_table = 'task_sla'"
                    )
                )

        wipe()
        yield
        wipe()

    @staticmethod
    def company() -> object:
        from app.services.servicenow import registry

        return registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY))

    def test_without_the_ids_it_says_nothing_is_read_and_how_to_fix_it(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("FIRST_RESPONSE_SLA_SYS_IDS", raising=False)

        with self.company():  # type: ignore[attr-defined]
            _, checks, _ = run(capsys, monkeypatch)

        found = named(checks, "SLA definitions")
        assert found["group"] == "first response" and found["status"] == "warn"
        assert "FIRST_RESPONSE_SLA_SYS_IDS" in found["detail"] and "not read" in found["detail"]

    def test_the_demonstration_without_the_ids_uses_the_journal_and_says_so(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """2026-11-19: the demonstration may read the SLAs too, but until its ids are named it
        reads the journal, as it always did: that is information, not a warning."""
        from app.services.servicenow import registry

        monkeypatch.delenv("FIRST_RESPONSE_SLA_SYS_IDS", raising=False)

        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
            _, checks, _ = run(capsys, monkeypatch)

        found = named(checks, "SLA definitions")
        assert found["group"] == "first response" and found["status"] == "info"
        assert "journal" in found["detail"]

    def test_with_the_ids_it_counts_them_the_answers_and_the_last_read(
        self,
        schema_engine,  # type: ignore[no-untyped-def]
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.services.sync import audit

        moment = datetime(2026, 11, 17, 14, 15, 32, tzinfo=UTC)
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO incident_sla_responses VALUES (:a, :s, :e, :e), (:b, :s, :e, :e)"
                ),
                {"a": "1" * 32, "b": "2" * 32, "s": moment - timedelta(minutes=10), "e": moment},
            )
        from sqlalchemy.orm import Session

        with Session(schema_engine) as session, session.begin():
            run = audit.start_run(
                session,
                run_type="feed_sync",
                source_table="task_sla",
                watermark_from=None,
                watermark_to=None,
                metadata={},
            )
            run.extra = {
                "rows": 33,
                "incidents": 7,
                "later_cycle": 24,
                "multi_definition_cycles": 2,
            }
            audit.finish_run(run, "succeeded")

        with self.company():  # type: ignore[attr-defined]
            _, checks, _ = run_doctor(capsys, monkeypatch, self.IDS)

        assert named(checks, "SLA definitions")["detail"] == "4 named"
        assert named(checks, "answers kept")["detail"].startswith(
            "2 tickets, newest answer 2026-11-17"
        )
        last = named(checks, "last read")
        assert last["status"] == "ok"
        assert "rows=33" in last["detail"] and "multi_definition_cycles=2" in last["detail"]

    def test_with_the_ids_and_no_read_yet_it_says_so(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with self.company():  # type: ignore[attr-defined]
            _, checks, _ = run_doctor(capsys, monkeypatch, self.IDS)

        assert named(checks, "last read")["detail"] == "none yet"

    @staticmethod
    def first_sync(schema_engine, rows_received: int) -> None:  # type: ignore[no-untyped-def]
        """A first sync that handed ``task_sla`` over after reading ``rows_received`` rows."""
        anchor = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)
        with schema_engine.begin() as connection:
            run_id = connection.execute(
                text(
                    "INSERT INTO servicenow_general_syncs "
                    "(source_instance, status, months, window_from, anchor_at, handover_at) "
                    "VALUES ('dev285329.service-now.com', 'succeeded', 12, :f, :a, :h) "
                    "RETURNING id"
                ),
                {"f": anchor - timedelta(days=365), "a": anchor, "h": anchor},
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO servicenow_general_sync_tables "
                    "(run_id, source_table, family, status, date_field, rows_received) "
                    "VALUES (:r, 'task_sla', 'feed', 'handed_over', 'sys_created_on', :n)"
                ),
                {"r": run_id, "n": rows_received},
            )

    def test_a_first_sync_that_read_no_row_is_not_a_quiet_success(
        self,
        schema_engine,  # type: ignore[no-untyped-def]
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self.first_sync(schema_engine, 0)

        with self.company():  # type: ignore[attr-defined]
            _, checks, _ = run_doctor(capsys, monkeypatch, self.IDS)

        found = named(checks, "first sync")
        assert found["group"] == "first response" and found["status"] == "warn"
        assert "'completed'" in found["detail"] and "sys_ids" in found["detail"]

    def test_a_first_sync_that_read_rows_is_not_warned_about(
        self,
        schema_engine,  # type: ignore[no-untyped-def]
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self.first_sync(schema_engine, 67280)

        with self.company():  # type: ignore[attr-defined]
            _, checks, _ = run_doctor(capsys, monkeypatch, self.IDS)

        assert all(item["name"] != "first sync" for item in checks)

    def test_the_demonstration_with_the_ids_named_reads_the_slas_and_the_doctor_says_so(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """2026-11-19: the demonstration has the same four definitions and reads them once their
        ids are written, as the company does: its doctor reports the first response group."""
        monkeypatch.setenv("FIRST_RESPONSE_SLA_SYS_IDS", self.IDS)

        _, checks, _ = run(capsys, monkeypatch)

        found = named(checks, "SLA definitions")
        assert found["group"] == "first response" and found["status"] == "ok"
        assert found["detail"] == "4 named"


def run_doctor(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, ids: str
) -> tuple[int, list[dict[str, str]], str]:
    return run(capsys, monkeypatch, FIRST_RESPONSE_SLA_SYS_IDS=ids)
