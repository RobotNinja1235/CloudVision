"""What the knowledge-source popup says, and why each answer is the true one.

Three sources whose freshness means three different things, and the failure
mode is the same in all three: a status that looks reassuring because nobody
checked what it was derived from.

The cases that matter are the awkward ones. An export imported after a newer
one. A synchronisation that failed *after* the last success. A dashboard nobody
has connected. Each is a way for a card to claim currency it does not have, and
each is here.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.common import SOURCE_SERVICENOW, SOURCE_WHATSAPP
from app.models.sync import SourceImport, SyncRun
from app.models.whatsapp import WhatsAppMessage, WhatsAppMessageOccurrence
from app.services.sync import knowledge_sources as ks
from app.services.whatsapp.source_key import encode

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 8, 15, 30, tzinfo=UTC)


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)
    yield maker
    with maker() as session:
        session.execute(text("DELETE FROM whatsapp_message_occurrences"))
        session.execute(text("DELETE FROM whatsapp_messages"))
        session.execute(text("DELETE FROM source_imports"))
        session.execute(text("DELETE FROM sync_runs"))
        session.execute(text("DELETE FROM dci_observations"))
        session.commit()


@pytest.fixture(autouse=True)
def _empty(factory: sessionmaker[Session]) -> None:
    """Start from nothing, so every status is one this test established."""
    with factory() as session:
        session.execute(text("DELETE FROM whatsapp_message_occurrences"))
        session.execute(text("DELETE FROM whatsapp_messages"))
        session.execute(text("DELETE FROM source_imports"))
        session.execute(text("DELETE FROM sync_runs"))
        session.execute(text("DELETE FROM dci_observations"))
        session.commit()


def whatsapp_export(
    session: Session,
    *,
    identifier: str,
    status: str,
    finished_at: datetime | None,
    newest_message: datetime | None,
) -> SourceImport:
    """One WhatsApp export, and the messages it carried."""
    record = SourceImport(
        source_name=SOURCE_WHATSAPP,
        source_identifier=identifier,
        status=status,
        finished_at=finished_at,
        file_name=identifier,
    )
    session.add(record)
    session.flush()
    if newest_message is not None:
        # Two messages, so "newest" is a real maximum rather than the only row.
        for offset, stamp in enumerate((newest_message - timedelta(hours=2), newest_message)):
            message = WhatsAppMessage(
                source_key=encode(stamp, offset),
                sender_raw="דנה",
                message_text="שלום",
            )
            session.add(message)
            session.flush()
            session.add(
                WhatsAppMessageOccurrence(
                    whatsapp_message_id=message.id,
                    source_import_id=record.id,
                    source_message_index=offset,
                )
            )
    session.flush()
    return record


def sync_run(
    session: Session,
    *,
    source_name: str = SOURCE_SERVICENOW,
    run_type: str = "incremental_sync",
    status: str,
    finished_at: datetime | None,
) -> None:
    session.add(
        SyncRun(
            source_name=source_name,
            run_type=run_type,
            status=status,
            finished_at=finished_at,
        )
    )
    session.flush()


class TestWhatsApp:
    def test_a_successful_import_reports_both_dates(self, factory: sessionmaker[Session]) -> None:
        """The two dates answer different questions, and the popup shows both."""
        contained_through = datetime(2026, 9, 8, 14, 46, tzinfo=UTC)
        with factory() as session:
            whatsapp_export(
                session,
                identifier="chat-2026-09-08.txt",
                status="succeeded",
                finished_at=NOW,
                newest_message=contained_through,
            )
            session.commit()
            status = ks.whatsapp_status(session)

        assert status.status == ks.STATUS_READY
        assert status.export_contains_through == contained_through
        assert status.imported_at == NOW

    def test_a_stale_export_imported_recently_is_reported_as_stale(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The whole reason there are two dates.

        An export taken on Monday and imported on Friday is four days behind,
        however fresh the import is. Showing only `imported_at` would present
        it as current.
        """
        taken = datetime(2026, 9, 1, 9, 0, tzinfo=UTC)
        with factory() as session:
            whatsapp_export(
                session,
                identifier="old-export.txt",
                status="succeeded",
                finished_at=NOW,
                newest_message=taken,
            )
            session.commit()
            status = ks.whatsapp_status(session)

        assert status.export_contains_through == taken
        assert status.imported_at == NOW
        assert status.export_contains_through < status.imported_at  # type: ignore[operator]

    def test_never_imported_is_an_honest_empty(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            status = ks.whatsapp_status(session)

        assert status.status == ks.STATUS_EMPTY
        assert status.export_contains_through is None
        assert status.imported_at is None

    def test_a_failed_import_is_not_a_source_of_truth(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            whatsapp_export(
                session,
                identifier="broken.txt",
                status="failed",
                finished_at=NOW,
                newest_message=datetime(2026, 9, 8, 14, 0, tzinfo=UTC),
            )
            session.commit()
            status = ks.whatsapp_status(session)

        assert status.status == ks.STATUS_EMPTY

    def test_a_running_import_is_not_yet_a_source_of_truth(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            whatsapp_export(
                session,
                identifier="in-flight.txt",
                status="running",
                finished_at=None,
                newest_message=None,
            )
            session.commit()
            status = ks.whatsapp_status(session)

        assert status.status == ks.STATUS_EMPTY

    def test_the_latest_import_is_by_finish_time_not_by_id(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Exports can be loaded out of order to backfill a gap.

        The row written last is not always the newest data, and taking the
        highest id would report the backfill's older contents as current.
        """
        newest_content = datetime(2026, 9, 8, 14, 0, tzinfo=UTC)
        with factory() as session:
            whatsapp_export(
                session,
                identifier="current.txt",
                status="succeeded",
                finished_at=NOW,
                newest_message=newest_content,
            )
            # Written afterwards, finished earlier: a backfill of an old gap.
            whatsapp_export(
                session,
                identifier="backfill.txt",
                status="succeeded",
                finished_at=NOW - timedelta(days=5),
                newest_message=datetime(2026, 8, 20, 9, 0, tzinfo=UTC),
            )
            session.commit()
            status = ks.whatsapp_status(session)

        assert status.imported_at == NOW
        assert status.export_contains_through == newest_content

    def test_the_reported_reach_is_that_export_alone(self, factory: sessionmaker[Session]) -> None:
        """`export_contains_through` describes the file, not the whole table."""
        with factory() as session:
            whatsapp_export(
                session,
                identifier="older.txt",
                status="succeeded",
                finished_at=NOW - timedelta(days=1),
                newest_message=datetime(2026, 9, 7, 23, 0, tzinfo=UTC),
            )
            whatsapp_export(
                session,
                identifier="newer.txt",
                status="succeeded",
                finished_at=NOW,
                newest_message=datetime(2026, 9, 8, 8, 0, tzinfo=UTC),
            )
            session.commit()
            status = ks.whatsapp_status(session)

        assert status.export_contains_through == datetime(2026, 9, 8, 8, 0, tzinfo=UTC)

    def test_an_empty_export_reports_no_reach_rather_than_guessing(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            whatsapp_export(
                session,
                identifier="empty.txt",
                status="succeeded",
                finished_at=NOW,
                newest_message=None,
            )
            session.commit()
            status = ks.whatsapp_status(session)

        assert status.status == ks.STATUS_READY
        assert status.export_contains_through is None
        assert status.imported_at == NOW


class TestServiceNow:
    def test_the_latest_successful_run_is_reported(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            sync_run(session, status="succeeded", finished_at=NOW - timedelta(hours=2))
            sync_run(session, status="succeeded", finished_at=NOW)
            session.commit()
            status = ks.servicenow_status(session, configured=True)

        assert status.status == ks.STATUS_READY
        assert status.last_successful_sync_at == NOW

    def test_a_failure_afterwards_does_not_become_the_latest_success(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The inversion this filter exists to prevent.

        A run that failed refreshed nothing. Reporting its finish time as the
        last successful synchronisation would describe the mirror as newer
        than it is, at exactly the moment somebody is checking why it looks
        wrong.
        """
        last_good = NOW - timedelta(hours=6)
        with factory() as session:
            sync_run(session, status="succeeded", finished_at=last_good)
            sync_run(session, status="failed", finished_at=NOW)
            session.commit()
            status = ks.servicenow_status(session, configured=True)

        assert status.last_successful_sync_at == last_good

    def test_a_partial_run_is_not_a_success(self, factory: sessionmaker[Session]) -> None:
        """Half a synchronisation is not a synchronisation."""
        last_good = NOW - timedelta(hours=6)
        with factory() as session:
            sync_run(session, status="succeeded", finished_at=last_good)
            sync_run(session, status="partial", finished_at=NOW)
            session.commit()
            status = ks.servicenow_status(session, configured=True)

        assert status.last_successful_sync_at == last_good

    def test_a_run_still_going_is_not_a_success(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            sync_run(session, status="running", finished_at=None)
            session.commit()
            status = ks.servicenow_status(session, configured=True)

        assert status.status == ks.STATUS_EMPTY

    def test_configured_but_never_synchronised_is_empty(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            status = ks.servicenow_status(session, configured=True)

        assert status.status == ks.STATUS_EMPTY
        assert status.last_successful_sync_at is None

    def test_an_unconfigured_deployment_says_so(self, factory: sessionmaker[Session]) -> None:
        """Different from "never synchronised", and an operator acts differently."""
        with factory() as session:
            sync_run(session, status="succeeded", finished_at=NOW)
            session.commit()
            status = ks.servicenow_status(session, configured=False)

        assert status.status == ks.STATUS_NOT_CONFIGURED
        assert status.last_successful_sync_at is None

    def test_another_source_does_not_count_as_a_servicenow_sync(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            sync_run(
                session,
                source_name=SOURCE_WHATSAPP,
                run_type="whatsapp_import",
                status="succeeded",
                finished_at=NOW,
            )
            session.commit()
            status = ks.servicenow_status(session, configured=True)

        assert status.status == ks.STATUS_EMPTY


class TestGrafanaDci:
    def test_it_reports_not_connected(self, factory: sessionmaker[Session]) -> None:
        """The truth today: nothing writes DCI observations.

        The reference design shows this card as live. It is not, and a green
        card that says otherwise is the one kind of error an operator cannot
        detect from the screen.
        """
        with factory() as session:
            status = ks.grafana_dci_status(session)

        assert status.status == ks.STATUS_NOT_CONNECTED
        assert status.last_successful_sync_at is None

    def test_a_servicenow_sync_does_not_make_dci_look_connected(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Two sources, two answers. A working mirror says nothing about DCI."""
        with factory() as session:
            sync_run(session, status="succeeded", finished_at=NOW)
            session.commit()
            status = ks.grafana_dci_status(session)

        assert status.status == ks.STATUS_NOT_CONNECTED

    def test_a_real_ingestion_would_be_reported_without_editing_this_code(
        self, factory: sessionmaker[Session]
    ) -> None:
        """ "Not connected" is a finding, not a constant.

        Written this way so the day something ingests DCI, the card tells the
        truth on its own. A hardcoded string would have gone stale silently -
        and the version that goes stale in the *reassuring* direction is the
        one nobody reports.
        """
        with factory() as session:
            sync_run(
                session,
                source_name="grafana",
                run_type=ks.RUN_TYPE_GRAFANA,
                status="succeeded",
                finished_at=NOW,
            )
            session.commit()
            status = ks.grafana_dci_status(session)

        assert status.status == ks.STATUS_READY
        assert status.last_successful_sync_at == NOW


class TestTheWholeReport:
    def test_it_answers_for_all_three_sources(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            whatsapp_export(
                session,
                identifier="export.txt",
                status="succeeded",
                finished_at=NOW,
                newest_message=datetime(2026, 9, 8, 14, 46, tzinfo=UTC),
            )
            sync_run(session, status="succeeded", finished_at=NOW)
            session.commit()
            report = ks.build_status(session, servicenow_configured=True)

        assert report.whatsapp.status == ks.STATUS_READY
        assert report.servicenow.status == ks.STATUS_READY
        assert report.grafana_dci.status == ks.STATUS_NOT_CONNECTED

    def test_an_empty_deployment_reports_honestly_rather_than_failing(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            report = ks.build_status(session, servicenow_configured=False)

        assert report.whatsapp.status == ks.STATUS_EMPTY
        assert report.servicenow.status == ks.STATUS_NOT_CONFIGURED
        assert report.grafana_dci.status == ks.STATUS_NOT_CONNECTED
