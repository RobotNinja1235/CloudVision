"""Reading, advancing and attaching the authoritative company-document revision.

Three operations and one ordering discipline.

**Advance, inside the authoritative transaction.** :func:`bump` runs in the same
transaction as the write it describes, so there is no window in which the write
is durable and the revision is not. A process that dies immediately after the
commit leaves a database that already knows indexing is owed.

**Read before building, never after.** :func:`stamp` attaches revisions that
were read *before* the document text was assembled. The direction matters and
only one direction is safe.

Read-before means the recorded revision is a lower bound on the content's
freshness: if a write lands mid-build, the document may describe revision 11
while claiming 10. That publishes without regressing anything, and the next pass
records the true number with a touch.

Read-after would be the opposite - content built at 10 labelled 11 - which is
the one failure the whole mechanism exists to prevent. A later worker holding
genuine revision-11 content would then be refused as equal, and the index would
keep the older text for ever.

**Compare per identity.** The counter is per document, so it orders two
representations of one document and says nothing across documents. That is all
the ordering the publication rule ever asks for.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace

from sqlalchemy import bindparam, delete, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.company_revision import CompanySearchRevision
from app.services.search.documents import SearchableDocument
from app.services.search.knowledge_builders import SOURCE_COMPANY_KNOWLEDGE

#: Where the revision travels inside a search document's metadata.
#:
#: Metadata rather than a column of its own, for the same reason the accepted
#: classification revision lives there: the payload is already written and read
#: on every publication, the comparison stays a plain integer one in SQL, and a
#: column would be a migration for a value an existing structure carries
#: correctly.
COMPANY_REVISION_KEY = "company_revision"

#: One document identity: the logical table and the identity within it.
CompanyKey = tuple[str, str]


def bump(session: Session, keys: Iterable[CompanyKey]) -> int:
    """Advance the revision of each identity. Call inside the write's transaction.

    ``INSERT ... ON CONFLICT DO UPDATE SET revision = revision + 1``, which is
    where the monotonicity comes from: two concurrent writers to one identity
    serialise on that row's lock and leave two distinct increasing values, with
    no coordination in the application and no dependence on a clock.

    A first bump inserts revision 1, so an identity nobody has ever written
    starts at "changed once" rather than at zero. That keeps "no row" and "never
    changed" the same statement, and makes an indexed document carrying no
    revision at all compare as strictly older.
    """
    rows = sorted({(table, identity) for table, identity in keys})
    if not rows:
        return 0

    statement = insert(CompanySearchRevision).values(
        [
            {"source_table": table, "source_identity": identity, "revision": 1}
            for table, identity in rows
        ]
    )
    session.execute(
        statement.on_conflict_do_update(
            index_elements=["source_table", "source_identity"],
            set_={"revision": CompanySearchRevision.revision + 1},
        )
    )
    return len(rows)


def drop(session: Session, keys: Iterable[CompanyKey]) -> int:
    """Forget identities that no longer exist. Call inside the write's transaction.

    A deleted customer has no document and needs no revision, and leaving the
    row behind would mean a future customer reusing that id inherited a history
    that was never its own.

    Deletion itself is *not* communicated through this table. Retirement is the
    reverse-reconciliation pass's job, and it works from the set of identities
    the loaders produce rather than from anything recorded here - so a crash
    between the delete and this call leaves a document that is still retired
    correctly, just with one orphan counter row.
    """
    rows = sorted({(table, identity) for table, identity in keys})
    if not rows:
        return 0
    result = session.execute(
        delete(CompanySearchRevision).where(
            tuple_(CompanySearchRevision.source_table, CompanySearchRevision.source_identity).in_(
                rows
            )
        )
    )
    return int(result.rowcount or 0)


def current(session: Session, keys: Sequence[CompanyKey] | None = None) -> dict[CompanyKey, int]:
    """The authoritative revision of each identity. Absent means zero.

    ``None`` reads the whole table, which is what the full reconciliation pass
    wants: the company corpus is a service catalogue and a customer list, so one
    statement is cheaper than deciding which subset to ask for.
    """
    statement = select(
        CompanySearchRevision.source_table,
        CompanySearchRevision.source_identity,
        CompanySearchRevision.revision,
    )
    if keys is not None:
        rows = sorted(set(keys))
        if not rows:
            return {}
        statement = statement.where(
            tuple_(CompanySearchRevision.source_table, CompanySearchRevision.source_identity).in_(
                bindparam("wanted", value=rows, expanding=True)
            )
        )
    return {
        (table, identity): int(revision)
        for table, identity, revision in session.execute(statement).all()
    }


def stamp(
    documents: Sequence[SearchableDocument], revisions: dict[CompanyKey, int]
) -> list[SearchableDocument]:
    """Attach revisions read *before* these documents were built.

    Only company documents are stamped. Everything else keeps the metadata it
    was built with, so the ordering rule stays inert for source kinds that have
    a perfectly good version of their own.
    """
    stamped: list[SearchableDocument] = []
    for document in documents:
        if document.source_kind != SOURCE_COMPANY_KNOWLEDGE:
            stamped.append(document)
            continue
        revision = revisions.get((document.source_table, document.source_identity), 0)
        stamped.append(
            replace(document, metadata={**document.metadata, COMPANY_REVISION_KEY: revision})
        )
    return stamped


def indexed_revision(payload: object) -> int:
    """The revision a stored document was published with. Missing reads as zero."""
    if not isinstance(payload, dict):
        return 0
    value = payload.get(COMPANY_REVISION_KEY)
    return value if isinstance(value, int) else 0


__all__ = [
    "COMPANY_REVISION_KEY",
    "CompanyKey",
    "bump",
    "current",
    "drop",
    "indexed_revision",
    "stamp",
]
