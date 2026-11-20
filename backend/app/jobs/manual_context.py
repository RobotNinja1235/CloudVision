"""The one door a manual command goes through to read ServiceNow.

A command-line tool may ask the instance for things the schedule never does: discover its schema,
compare a window, import a year, catch a long gap up page after page. That is allowed - it is an
operator's deliberate act - but it is never *silent*. Every manual command enters its context here,
and says one of two things:

``budgeted``
    The command is a sync (``servicenow_sync --once``, ``servicenow_feed --once``,
    ``refresh_record_facts``). It runs on the same hourly budget as the schedule: it claims a
    table's one request in the slot before it asks, so running it twice, or right after the
    scheduler, asks the instance nothing the second time. The transport enforces that
    (:mod:`app.services.sync.dispatch_gate`); there is no "force" that sends a second GET.

``unbudgeted``
    The command is a tool (discovery, comparison, the historical import, the cutover, the children's
    catch-up) or a sync the operator has explicitly released from the budget (``--unbudgeted``). Its
    requests are not refused; each is written down in ``servicenow_dispatches`` as unbudgeted, with
    the context and the purpose, and the command logs once, at warning level, that it is running
    outside the hourly budget. The traffic report counts them apart from the schedule's.

A command that does not come through here has no gate; ``tests/servicenow/test_request_boundary.py``
keeps the list of modules that may open a context, so a new one has to be looked at.
"""

from __future__ import annotations

import contextlib

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import get_session_factory
from app.services.servicenow import access
from app.services.sync.dispatch_gate import gate_for

logger = get_logger(__name__)


def manual_context(
    command: str, *, unbudgeted: bool, explores: bool = False
) -> contextlib.AbstractContextManager[access.SyncContext]:
    """The manual execution of ``command``: on the hourly budget, or explicitly outside it.

    ``explores`` marks a read-only look at an instance (discovery, a comparison) that is allowed to
    be an instance this database does not belong to; everything else is held to the database's.
    """
    if unbudgeted:
        logger.warning(
            "servicenow_manual_unbudgeted",
            extra={
                "component": "servicenow_manual",
                "command": command,
                "detail": "this command reads ServiceNow outside the hourly budget; "
                "every request is recorded as unbudgeted",
            },
        )
    gate = gate_for(
        get_settings(),
        get_session_factory(),
        access.CONTEXT_MANUAL,
        unbudgeted=unbudgeted,
        explores=explores,
    )
    return access.synchronization(access.CONTEXT_MANUAL, gate=gate)


__all__ = ["manual_context"]
