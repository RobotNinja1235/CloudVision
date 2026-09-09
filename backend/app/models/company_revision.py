"""The authoritative revision of a company-knowledge search document.

One row per deterministic document identity, holding a counter that advances
whenever any persisted input to that document's searchable text changes.

**Why a counter and not a timestamp.** A service-profile document is assembled
from five tables - the mirrored service, its knowledge profile, the customer
systems that consume it, the customers behind those systems, and the dependency
edges in both directions - and a change to any of them changes what the
document says while ``cmdb_ci_service.sys_updated_on`` stands perfectly still.
Two refresh workers therefore compare *equal* on the ServiceNow timestamp, and
the one that finishes last wins, which means the slowest worker decides what the
index says. Worse, some of those changes are *deletions* - a system stops using
a service, a customer is removed - and after a delete there is no surviving row
whose timestamp could have moved at all.

**Why persisted.** The revision is the source side of "is indexing owed", and
that question has to be answerable after a process dies between an authoritative
commit and its index hook. A number held in memory answers it only for a process
that is still running, which is exactly the case that does not need answering.

**Why per-document and not global.** Comparisons are always between two
representations of *one* identity, so a per-row counter is all the ordering that
is needed, and it is the form PostgreSQL makes atomic for free: the conflicting
``UPDATE ... SET revision = revision + 1`` serialises on the row lock, so two
concurrent writers produce two distinct, increasing values without coordination.

The identity is the document's, not a table's. ``cloud_service_profile`` is not
a table anywhere - it is what CloudVision calls the document assembled around
one service - and filing the revision under the document identity is what lets
the publication rule compare like with like.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin


class CompanySearchRevision(Base, TimestampMixin):
    """How many times this company document's authoritative inputs have changed."""

    __tablename__ = "company_search_revisions"
    __table_args__ = (
        CheckConstraint("revision >= 1", name="ck_company_search_revisions_positive"),
        Index("ix_company_search_revisions_updated", "updated_at"),
    )

    #: The logical table of the document identity: `cloud_service_profile`,
    #: `customer_profile`, `customer_system_profile`. Half of the primary key,
    #: because a customer id and a system id are both small integers and
    #: nothing else would keep them apart.
    source_table: Mapped[str] = mapped_column(String(64), primary_key=True)
    #: The document's identity within that logical table - a `sys_id` for a
    #: service profile, a stringified row id for a customer or a system.
    source_identity: Mapped[str] = mapped_column(String(64), primary_key=True)
    #: Starts at 1 rather than 0 so that "no row" and "never changed" are the
    #: same statement, and an indexed document carrying no revision at all
    #: compares as older than anything this table knows about.
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)


__all__ = ["CompanySearchRevision"]
