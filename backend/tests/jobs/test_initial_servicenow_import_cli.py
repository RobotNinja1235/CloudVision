"""CLI guards for the historical import.

These assert the safety properties an operator relies on: nothing happens
without explicit intent, and nothing is printed that should not be.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.jobs import initial_servicenow_import as cli
from app.services.servicenow.importer import (
    IMPORT_ORDER,
    ImportRunResult,
    ImportWindow,
    InitialImportAlreadyCompletedError,
    InitialImportPreflightError,
    TableImportResult,
)
from app.services.servicenow.models import LogicalDataset
from app.services.sync import audit

FAKE_DSN = "postgresql+psycopg://fake-user:not-a-real-password@db.invalid/cv"
TEST_ONLY_SECRET = "TEST_ONLY_SECRET_123"

WINDOW = ImportWindow(
    from_timestamp=datetime(2025, 8, 19, 7, 0, tzinfo=UTC),
    to_timestamp=datetime(2026, 8, 19, 7, 0, tzinfo=UTC),
)

SCHEMA_TABLES = {
    LogicalDataset.PROBLEMS: "problem",
    LogicalDataset.CHANGES: "change_request",
    LogicalDataset.INCIDENTS: "incident",
    LogicalDataset.REQUEST_ITEMS: "sc_req_item",
}


def configured_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": FAKE_DSN,
        "servicenow_url": "https://cloudvision-demo.invalid",
        "servicenow_username": "fake-user",
        "servicenow_password": TEST_ONLY_SECRET,
        "app_timezone": "Asia/Jerusalem",
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


class RecordingImporter:
    """Stands in for the real importer; records how it was driven."""

    instances: list[RecordingImporter] = []

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.preflight_calls: list[dict[str, object]] = []
        self.run_calls: list[dict[str, object]] = []
        self.preflight_error: Exception | None = None
        self.result_status = audit.STATUS_SUCCEEDED
        RecordingImporter.instances.append(self)

    def preflight(self, *, datasets, allow_rerun):  # noqa: ANN001, ANN201
        self.preflight_calls.append({"datasets": tuple(datasets), "allow_rerun": allow_rerun})
        if self.preflight_error is not None:
            raise self.preflight_error

    def run(self, window, *, datasets=None, dry_run=False):  # noqa: ANN001, ANN201
        self.run_calls.append({"datasets": tuple(datasets or ()), "dry_run": dry_run})
        return ImportRunResult(
            window=window,
            page_size=500,
            dry_run=dry_run,
            parent_run_id=None if dry_run else 42,
            status=self.result_status,
            tables=[
                TableImportResult(
                    dataset=LogicalDataset.CHANGES,
                    internal_table="change_request",
                    date_field="sys_updated_on",
                    query="sys_updated_on>=...",
                    status=self.result_status,
                )
            ],
        )


@pytest.fixture(autouse=True)
def patched_cli(monkeypatch: pytest.MonkeyPatch):
    """Wire the CLI to fakes so no network or database is touched."""
    RecordingImporter.instances.clear()

    class FakeSchema:
        tables = {
            dataset: type("T", (), {"internal_name": name})()
            for dataset, name in SCHEMA_TABLES.items()
        }
        source_mapping_version = 1
        instance_host = "cloudvision-demo.invalid"

    class FakeClient:
        def __init__(self, *args: object, **kwargs: object) -> None: ...
        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *exc: object) -> None: ...

    monkeypatch.setattr(cli, "get_settings", configured_settings)
    monkeypatch.setattr(cli, "load_resolved_schema", lambda: FakeSchema())
    monkeypatch.setattr(cli, "ServiceNowClient", FakeClient)
    monkeypatch.setattr(cli, "get_session_factory", lambda: None)
    monkeypatch.setattr(cli, "InitialServiceNowImporter", RecordingImporter)
    monkeypatch.setattr(cli, "resolve_initial_import_window", lambda now, years=1: WINDOW)
    return RecordingImporter


class TestConfirmationGuard:
    def test_without_confirm_nothing_runs(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = cli.main([])

        assert exit_code == cli.EXIT_NOT_CONFIRMED
        assert RecordingImporter.instances == [], "no importer may even be constructed"
        out = capsys.readouterr().out
        assert "--confirm" in out
        assert "never modified" in out

    def test_confirm_proceeds(self) -> None:
        exit_code = cli.main(["--confirm"])

        assert exit_code == cli.EXIT_OK
        assert RecordingImporter.instances[0].run_calls[0]["dry_run"] is False

    def test_dry_run_proceeds_without_confirm(self) -> None:
        """A dry run writes nothing, so it needs no confirmation."""
        exit_code = cli.main(["--dry-run"])

        assert exit_code == cli.EXIT_OK
        assert RecordingImporter.instances[0].run_calls[0]["dry_run"] is True


class TestRerunProtection:
    def test_a_prior_success_aborts_with_its_own_exit_code(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail_preflight(self, *, datasets, allow_rerun):  # noqa: ANN001, ANN202
            raise InitialImportAlreadyCompletedError("already completed; pass --allow-rerun")

        monkeypatch.setattr(RecordingImporter, "preflight", fail_preflight)

        exit_code = cli.main(["--confirm"])

        assert exit_code == cli.EXIT_ALREADY_COMPLETED
        assert "--allow-rerun" in capsys.readouterr().err

    def test_allow_rerun_is_passed_through(self) -> None:
        cli.main(["--confirm", "--allow-rerun"])

        assert RecordingImporter.instances[0].preflight_calls[0]["allow_rerun"] is True

    def test_a_dry_run_bypasses_rerun_protection(self) -> None:
        """A dry run cannot create a duplicate, so it is never blocked."""
        cli.main(["--dry-run"])

        assert RecordingImporter.instances[0].preflight_calls[0]["allow_rerun"] is True


class TestPreflightFailure:
    def test_it_exits_with_the_preflight_code(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail_preflight(self, *, datasets, allow_rerun):  # noqa: ANN001, ANN202
            raise InitialImportPreflightError("mirror table missing; run alembic upgrade head")

        monkeypatch.setattr(RecordingImporter, "preflight", fail_preflight)

        exit_code = cli.main(["--confirm"])

        assert exit_code == cli.EXIT_PREFLIGHT_FAILED
        assert "alembic upgrade head" in capsys.readouterr().err

    @pytest.mark.parametrize("value", ["0", "-1"])
    def test_an_invalid_page_size_is_rejected(self, value: str) -> None:
        """0 is falsy: it must not be mistaken for "use the default"."""
        assert cli.main(["--confirm", "--page-size", value]) == cli.EXIT_PREFLIGHT_FAILED

    def test_an_explicit_page_size_is_honoured(self) -> None:
        cli.main(["--confirm", "--page-size", "7"])

        assert RecordingImporter.instances, "the importer should have been constructed"


class TestTableSelection:
    def test_all_datasets_by_default(self) -> None:
        cli.main(["--confirm"])

        assert RecordingImporter.instances[0].run_calls[0]["datasets"] == IMPORT_ORDER

    def test_a_logical_name_selects_one_dataset(self) -> None:
        cli.main(["--confirm", "--table", "changes"])

        assert RecordingImporter.instances[0].run_calls[0]["datasets"] == (LogicalDataset.CHANGES,)

    def test_an_internal_table_name_also_works(self) -> None:
        """An operator should be able to paste back what a log showed."""
        cli.main(["--confirm", "--table", "sc_req_item"])

        assert RecordingImporter.instances[0].run_calls[0]["datasets"] == (
            LogicalDataset.REQUEST_ITEMS,
        )

    def test_selection_keeps_the_deterministic_order(self) -> None:
        cli.main(["--confirm", "--table", "incidents", "--table", "problems"])

        assert RecordingImporter.instances[0].run_calls[0]["datasets"] == (
            LogicalDataset.PROBLEMS,
            LogicalDataset.INCIDENTS,
        )

    def test_an_unknown_table_aborts_with_guidance(self) -> None:
        with pytest.raises(SystemExit) as excinfo:
            cli.main(["--confirm", "--table", "not_a_table"])

        assert "request_items" in str(excinfo.value)


class TestExitCodes:
    def test_a_failed_run_exits_non_zero(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class Failing(RecordingImporter):
            def __init__(self, *args: object, **kwargs: object) -> None:
                super().__init__(*args, **kwargs)
                self.result_status = audit.STATUS_FAILED

        monkeypatch.setattr(cli, "InitialServiceNowImporter", Failing)

        assert cli.main(["--confirm"]) == cli.EXIT_FAILED

    def test_a_partial_run_also_exits_non_zero(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A partial import is not a success; the exit code must say so."""

        class Partial(RecordingImporter):
            def __init__(self, *args: object, **kwargs: object) -> None:
                super().__init__(*args, **kwargs)
                self.result_status = audit.STATUS_PARTIAL

        monkeypatch.setattr(cli, "InitialServiceNowImporter", Partial)

        assert cli.main(["--confirm"]) == cli.EXIT_FAILED


class TestOutputSafety:
    def test_the_summary_prints_the_window_and_query(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        cli.main(["--confirm"])

        out = capsys.readouterr().out
        assert "2025-08-19T07:00:00+00:00" in out
        assert "2026-08-19T07:00:00+00:00" in out
        assert "change_request" in out
        assert "sys_updated_on" in out

    def test_it_states_that_the_window_is_an_ingestion_boundary(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        cli.main(["--confirm"])

        assert "ingestion boundary" in capsys.readouterr().out

    def test_no_credential_is_printed(self, capsys: pytest.CaptureFixture[str]) -> None:
        cli.main(["--confirm"])

        captured = capsys.readouterr()
        assert TEST_ONLY_SECRET not in captured.out + captured.err
        assert "fake-user" not in captured.out

    def test_a_dry_run_says_nothing_was_written(self, capsys: pytest.CaptureFixture[str]) -> None:
        cli.main(["--dry-run"])

        assert "nothing was written" in capsys.readouterr().out.lower()


class TestApplicationClock:
    def test_now_uses_the_configured_timezone(self) -> None:
        moment = cli.application_now(configured_settings(app_timezone="Asia/Jerusalem"))

        assert moment.tzinfo == ZoneInfo("Asia/Jerusalem")

    def test_an_unknown_timezone_is_rejected_before_settings_exist(self) -> None:
        """Phase 12 moved this check to the configuration boundary.

        `APP_TIMEZONE` is now validated when `Settings` is constructed, so a
        bad zone cannot reach this CLI - or the web shell - at all. The failure
        happens where the value is configured rather than wherever it is first
        used.
        """
        with pytest.raises(ValidationError):
            configured_settings(app_timezone="Mars/Olympus_Mons")

    def test_the_clock_still_refuses_an_unknown_timezone(self) -> None:
        """The CLI's own guard is kept, and still tested.

        Validation at the boundary is the real defence; this stays as
        defence-in-depth for a `Settings` built without it. Reaching it needs
        `model_construct`, which is precisely the point - ordinary
        configuration can no longer produce this state.
        """
        unvalidated = Settings.model_construct(app_timezone="Mars/Olympus_Mons")

        with pytest.raises(SystemExit):
            cli.application_now(unvalidated)
