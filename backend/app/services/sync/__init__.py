"""Synchronisation support: run audit and watermark handoff.

Phase 04 uses these for the one-time historical import. Phase 05's recurring
orchestrator will build on the same primitives - no scheduler exists yet.
"""

from app.services.sync.audit import (
    INITIAL_IMPORT_IDENTIFIER,
    STATUS_FAILED,
    STATUS_PARTIAL,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    find_successful_initial_import,
    mark_run_failed,
    mark_run_partial,
    mark_run_succeeded,
    start_run,
    update_run_counts,
    upsert_initial_import_marker,
)
from app.services.sync.watermark import (
    get_watermark,
    resolve_handoff_watermark,
    set_watermark,
)

__all__ = [
    "INITIAL_IMPORT_IDENTIFIER",
    "STATUS_FAILED",
    "STATUS_PARTIAL",
    "STATUS_RUNNING",
    "STATUS_SUCCEEDED",
    "find_successful_initial_import",
    "get_watermark",
    "mark_run_failed",
    "mark_run_partial",
    "mark_run_succeeded",
    "resolve_handoff_watermark",
    "set_watermark",
    "start_run",
    "update_run_counts",
    "upsert_initial_import_marker",
]
