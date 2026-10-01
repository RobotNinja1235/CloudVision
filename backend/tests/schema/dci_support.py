"""Shared set-up for the PostgreSQL DCI tests."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.dci.ingest import DciIngestionService, IngestionOutcome
from app.services.dci.source import SourceInventory
from tests.services.dci.builders import inventory, make_config


def clear(db: Session) -> None:
    db.execute(text("DELETE FROM dci_observations"))
    db.execute(text("DELETE FROM dci_links"))
    db.execute(text("DELETE FROM dci_sites"))
    db.execute(text("DELETE FROM sync_state WHERE source_name = 'grafana'"))
    db.execute(text("DELETE FROM sync_runs WHERE source_name = 'grafana'"))
    db.flush()


def service(
    db: Session,
    read: Callable[[], SourceInventory],
    *,
    lock_free: bool = True,
    clock: Callable[[], datetime] | None = None,
    **config: Any,
) -> DciIngestionService:
    kwargs: dict[str, Any] = {}
    if clock is not None:
        kwargs["clock"] = clock
    return DciIngestionService(
        config=make_config(**config),
        read=read,
        sessions=lambda: nullcontext(db),
        lock=lambda: nullcontext(lock_free),
        **kwargs,
    )


def publish_rows(
    db: Session, rows: list[dict[str, Any]], queried_at: datetime, **kwargs: Any
) -> IngestionOutcome:
    snapshot = inventory(rows, queried_at=queried_at, **kwargs)
    return service(db, lambda: snapshot, clock=lambda: queried_at).run(trigger="test")
