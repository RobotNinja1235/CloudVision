"""Making a saved edit searchable, without letting the index own the save.

The ordering here is the whole contract, and it is easy to get backwards:

    the operator's transaction commits
        -> the affected documents are rebuilt and embedded
        -> that succeeds, or it fails on its own

Never the other way round. If indexing ran inside the write transaction, an
embedding backend that was slow would hold a database transaction open across a
network call, and one that was *down* would roll back a knowledge profile
somebody had just spent twenty minutes writing. Losing that work to a service
the operator has never heard of is not an acceptable failure mode, so the save
is final before anything here runs.

Which means everything below is best-effort by construction. A failure is
logged and swallowed: the authoritative row is already committed, the active
generation is untouched and still answering, and the work is still owed. The
next refresh pass finds it, because that pass asks the database what is missing
rather than replaying anything this process remembers - so a failure here, a
process killed mid-call, and a machine that was rebooted are the same
situation, and all three resolve the same way.

The generation is never rebuilt. An edit touches a handful of documents, they
are the only ones re-embedded, and unchanged ones cost a hash comparison.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.session import get_engine, get_session_factory
from app.services.search.factory import build_embedding_backend
from app.services.search.service import SearchIndexService

logger = get_logger(__name__)

COMPONENT = "company_knowledge"


def _service(settings: Settings) -> SearchIndexService | None:
    """The index service, or None when this deployment has no backend.

    No embedding backend is an ordinary state - CloudVision's dashboards and
    synchronisation never need a vector - so it is not an error and must not
    turn a successful save into a failed request.
    """
    backend = build_embedding_backend(settings)
    if backend is None:
        return None
    return SearchIndexService(get_session_factory(), backend, engine=get_engine())


def refresh_after_write(
    settings: Settings,
    *,
    service_ids: Sequence[str] = (),
    customer_ids: Sequence[int] = (),
    system_ids: Sequence[int] = (),
    deleted: bool = False,
) -> None:
    """Re-index what an edit changed. Call only after the commit.

    ``deleted`` additionally runs the retirement pass, because a delete leaves
    no document to rebuild - only one that should stop answering. Retirement
    takes the exclusive writer barrier, so it is asked for explicitly rather
    than run after every save.

    Every failure is caught. There is exactly one thing this function must
    never do, and that is make a committed edit look like it failed.
    """
    if not any((service_ids, customer_ids, system_ids, deleted)):
        return

    try:
        service = _service(settings)
        if service is None:
            return
        counters = service.refresh_company_knowledge(
            service_ids=list(service_ids),
            customer_ids=list(customer_ids),
            system_ids=list(system_ids),
        )
        retired = service.retire_company_knowledge() if deleted else 0
    except Exception:  # noqa: BLE001 - a save must not fail because indexing did
        # No exception detail and no identities: this line is written on a path
        # that has already succeeded from the operator's point of view, and the
        # remedy is the same whatever went wrong - the next pass picks it up.
        logger.warning(
            "company_knowledge_index_refresh_failed",
            extra={"component": COMPONENT, "retryable": True},
        )
        return

    logger.info(
        "company_knowledge_index_refreshed",
        extra={
            "component": COMPONENT,
            "indexed": counters.indexed,
            "replaced": counters.replaced,
            "skipped_unchanged": counters.skipped_unchanged,
            "retired": retired,
        },
    )


__all__ = ["refresh_after_write"]
