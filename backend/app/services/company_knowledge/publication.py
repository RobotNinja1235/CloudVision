"""What every authoritative company-knowledge write owes the rest of the system.

Two obligations, both discharged *inside* the write's own transaction, and both
worthless if discharged anywhere else.

**Enrol in the source-publication barrier.** The Phase 10 generation cutover
takes that barrier exclusively across its final catch-up, proof and activation.
A company write that does not take it shared can commit in exactly that window:
after the proof that decided what the new generation contains, before the
activation that makes it answer. Its post-commit refresh then queues behind the
cutover's own writer barrier, and the generation goes live missing a fact that
was committed before it did.

Taking the barrier shared removes the window rather than narrowing it. The lock
is transaction-scoped, so "held" means precisely "this commit has not landed
yet", and there is no release call to forget: either the write commits before
the cutover starts and the final proof sees it, or it waits and lands afterwards
as work owed to the generation that is now active. There is no third case.

This is the same lock ServiceNow's mirror pages and the WhatsApp projection take
- deliberately the same one. A second barrier would be a lock the cutover does
not know about, which is the same bug wearing a different name.

**Advance the affected documents' revisions.** In the same transaction, so a
process that dies immediately after the commit leaves a database that already
knows indexing is owed. A revision bump in a post-commit hook would re-open the
gap the barrier just closed, one layer down.

Nothing here embeds anything or touches the index. Both obligations are cheap
row work; the derived refresh still runs after the commit, where a slow model
cannot hold an authoritative transaction open and a dead one cannot roll it back.
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy.orm import Session

from app.services.search import company_revision
from app.services.search.company_revision import CompanyKey
from app.services.search.knowledge_builders import (
    CUSTOMER_SYSTEM_TABLE,
    CUSTOMER_TABLE,
    SERVICE_PROFILE_TABLE,
)
from app.services.search.knowledge_refresh import resolve_company_closure
from app.services.source_publication import join_source_publication


def enrol(session: Session) -> None:
    """Join the source-publication barrier for this transaction.

    Call before the first write. The commit releases it; nothing else does.
    """
    join_source_publication(session)


def closure(
    session: Session,
    *,
    service_ids: Iterable[str] = (),
    customer_ids: Iterable[int] = (),
    system_ids: Iterable[int] = (),
) -> set[CompanyKey]:
    """The document identities an edit to these rows can change.

    Called *before* a mutation as well as after it, because the two answers
    differ and both matter: a system moving between customers changes the
    document of the customer it left, and after the move that customer is no
    longer reachable from the system.
    """
    return resolve_company_closure(
        session, service_ids=service_ids, customer_ids=customer_ids, system_ids=system_ids
    )


def record(
    session: Session, keys: Iterable[CompanyKey], *, retired: Iterable[CompanyKey] = ()
) -> None:
    """Advance what changed; forget what no longer exists.

    ``retired`` names identities the write deleted. They are dropped rather than
    bumped - a deleted customer has no document, and leaving a counter behind
    would hand its history to whatever row next takes that id.

    Retirement itself is not signalled here. The reverse reconciliation pass
    works from the identities the loaders can still produce, so a crash between
    the delete and this call still retires the document correctly; it only
    leaves one orphan counter row behind.
    """
    gone = set(retired)
    company_revision.bump(session, set(keys) - gone)
    company_revision.drop(session, gone)


def customer_key(customer_id: int) -> CompanyKey:
    return (CUSTOMER_TABLE, str(customer_id))


def system_key(system_id: int) -> CompanyKey:
    return (CUSTOMER_SYSTEM_TABLE, str(system_id))


def service_key(service_id: str) -> CompanyKey:
    return (SERVICE_PROFILE_TABLE, service_id)


__all__ = [
    "closure",
    "customer_key",
    "enrol",
    "record",
    "service_key",
    "system_key",
]
