"""Wiring the ingestion service to the real database, lock and Grafana client."""

from __future__ import annotations

from app.db.session import get_engine, get_session_factory
from app.services.dci.config import DciSourceConfig
from app.services.dci.grafana import GrafanaClient
from app.services.dci.ingest import COMPONENT, DCI_SYNC_LOCK_KEY, DciIngestionService
from app.services.dci.source import SourceInventory, read_inventory
from app.services.sync.locking import advisory_lock


def build_ingestion_service(config: DciSourceConfig) -> DciIngestionService:
    def read_once() -> SourceInventory:
        # One client per run: nothing is held open between polls, and a token
        # rotated in the environment is picked up by the next process start.
        with GrafanaClient(config) as client:
            return read_inventory(client, config)

    factory = get_session_factory()
    return DciIngestionService(
        config=config,
        read=read_once,
        sessions=factory,
        # Non-blocking and session-scoped: a second scheduler or a manual run
        # learns immediately that a run is in progress, and a killed process
        # cannot hold it.
        lock=lambda: advisory_lock(get_engine(), DCI_SYNC_LOCK_KEY, component=COMPONENT),
    )


__all__ = ["build_ingestion_service"]
