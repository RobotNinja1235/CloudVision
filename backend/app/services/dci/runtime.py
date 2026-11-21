"""Wiring the ingestion service to the real database, lock and Grafana client."""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.config import Settings, get_settings
from app.db.session import get_engine, get_session_factory
from app.models.dci import GRAFANA_PHASE_SYNC
from app.services.dci.captures import GrafanaCaptureStore
from app.services.dci.config import DciConfigurationError, DciSourceConfig, GrafanaAccess
from app.services.dci.grafana import GrafanaClient
from app.services.dci.ingest import COMPONENT, DCI_SYNC_LOCK_KEY, DciIngestionService
from app.services.dci.inspection import GrafanaInspector
from app.services.dci.source import SourceInventory, read_inventory
from app.services.sync.locking import advisory_lock


def build_ingestion_service(config: DciSourceConfig) -> DciIngestionService:
    settings = get_settings()
    factory = get_session_factory()

    def read_once() -> SourceInventory:
        # What the sync asks Grafana, and what Grafana answers, is kept as it goes (the window
        # beside the sources shows it); a request that cannot be kept is logged and the read goes
        # on.
        store = GrafanaCaptureStore(
            factory,
            host=config.host,
            phase=GRAFANA_PHASE_SYNC,
            token=config.token,
            keep_bytes=settings.grafana_last_answer_bytes,
        )
        started = datetime.now(UTC)
        try:
            # One client per run: nothing is held open between polls, and a token
            # rotated in the environment is picked up by the next process start.
            with GrafanaClient(config, recorder=store) as client:
                return read_inventory(client, config)
        finally:
            # What this read did not ask again (a panel no longer configured) is not the last
            # request of anything.
            store.prune(older_than=started)

    return DciIngestionService(
        config=config,
        read=read_once,
        sessions=factory,
        # Non-blocking and session-scoped: a second scheduler or a manual run
        # learns immediately that a run is in progress, and a killed process
        # cannot hold it.
        lock=lambda: advisory_lock(get_engine(), DCI_SYNC_LOCK_KEY, component=COMPONENT),
    )


def build_inspector(settings: Settings) -> GrafanaInspector | None:
    """The inspection the scheduler owes now and then, or None where Grafana has no address."""
    try:
        access = GrafanaAccess.from_settings(settings)
    except DciConfigurationError:
        return None
    return GrafanaInspector(
        access,
        dashboard_uid=settings.grafana_dci_dashboard_uid,
        sessions=get_session_factory(),
        keep_bytes=settings.grafana_last_answer_bytes,
        max_panels=settings.grafana_inspection_max_panels,
        interval_hours=settings.grafana_inspection_interval_hours,
    )


__all__ = ["build_ingestion_service", "build_inspector"]
