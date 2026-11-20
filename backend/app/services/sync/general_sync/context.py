"""What every loader of one run needs: the client, the database, the window, and the clock."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.services.servicenow.client import ServiceNowClient
from app.services.sync.general_sync.store import GeneralSyncStore, RunState


@dataclass
class GeneralContext:
    client: ServiceNowClient
    session_factory: sessionmaker[Session]
    settings: Settings
    store: GeneralSyncStore
    run: RunState
    #: Where the hourly sync's positions are placed: the newest closed second of the anchor.
    handover_at: datetime
    clock: Callable[[], datetime]
    sleep: Callable[[float], None] = time.sleep
    page_limit: int = 1000
    pause_seconds: float = 0.0
    max_pages: int = 5000
    #: The audit run (``sync_runs``) of each table being loaded in this pass, by table.
    audit_runs: dict[str, int] = field(default_factory=dict)

    def audit_run_id(self, table: str) -> int | None:
        return self.audit_runs.get(table)
