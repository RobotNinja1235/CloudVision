"""Metadata constraints applied *inside* the retrieval statement.

Phase 11 asks questions with constraints attached - one service, one team, one
month, one change number - and where those constraints are expressible they
must narrow the candidate set **before** the vector ranking picks its top-k.
Ranking first and filtering the rows afterwards is not the same operation and
is not a smaller version of it: if the ten nearest chunks all belong to other
records, a post-filter returns nothing while the evidence the user asked about
sits at rank twelve, indexed, current, and unreachable.

So every predicate here goes into the same ``WHERE`` as the join, ahead of the
``ORDER BY ... LIMIT``:

    active compatible generation
        -> metadata eligibility
        -> pgvector similarity ranking
        -> LIMIT k

A typed object rather than a growing parameter list, because the retrieval
signature is a contract several callers share and "one more keyword argument"
is how that contract stops being readable.

**Only what is really indexed.** Every field below maps to a column of
``search_documents`` or a key a Phase 10 builder actually writes into document
metadata. Nothing here is aspirational: a filter for a key the documents do not
carry would silently match nothing, which is worse than not offering it.

Notably absent as *named* filters, and deliberately: **team, service and
customer.** The mirror holds them - ``assignment_group``, ``business_service``,
``company`` - but as ServiceNow reference sys_ids that Phase 10 does not put in
the searchable document. Inventing metadata keys for them, or joining the mirror
into retrieval, would both be Phase 10 decisions.

They are still enforceable, through ``eligible_identities``. A caller resolves
the constraint authoritatively in SQL and hands over the **query** that selects
the eligible source identities - not its results. The predicate becomes a
subquery inside the retrieval statement, so the eligible population is
established before ranking, by the database, in one statement.

That distinction matters at scale as well as for correctness: a constraint
matching forty thousand records is forty thousand rows PostgreSQL never sends
anywhere, rather than a Python list spliced into an ``IN`` clause.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import Integer, Select, cast, func

from app.models.search import SearchDocument

#: Metadata keys this module reads, and the builders that write them. Kept
#: explicit so a reader can check the claim without going hunting.
#: The lifecycle key. Two of them, because Change was realigned onto the
#: instance's custom `u_state` while Incident, Problem and Request Item keep
#: ServiceNow's built-in `state`. A document carries exactly one, so the filter
#: coalesces rather than branching per source table - one predicate, and a
#: mixed-source query still filters all four in the same statement.
STATE_KEY = "state"
CHANGE_STATE_KEY = "u_state"
CHANGE_TYPE_KEY = "change_type"
OPENED_AT_KEY = "opened_at"


def _metadata(key: str) -> Any:
    return SearchDocument.__table__.c["metadata"][key].astext


@dataclass(frozen=True)
class SearchFilters:
    """Which indexed records a query is allowed to rank.

    Empty means unconstrained, and an unconstrained instance produces no
    predicates at all - so passing one is exactly equivalent to passing none.
    That equivalence is what makes this safe to thread through existing
    callers.
    """

    #: ``servicenow`` or ``whatsapp``.
    source_kinds: tuple[str, ...] = ()
    #: Mirror table names: ``change_request``, ``incident``, ``problem``,
    #: ``sc_req_item``, or the WhatsApp projection.
    source_tables: tuple[str, ...] = ()
    #: ``sys_id`` for ServiceNow, conversation key for WhatsApp. The exact
    #: handle, for when the question named a specific record.
    source_identities: tuple[str, ...] = ()
    #: Display references - a change number such as ``CHG0012345``.
    record_numbers: tuple[str, ...] = ()
    #: ServiceNow state codes, as stored.
    states: tuple[int, ...] = ()
    #: Phase 07 accepted classification keys, ``change_request`` only.
    change_types: tuple[str, ...] = ()
    #: Bounds on the indexed source version - ``sys_updated_on``.
    updated_from: datetime | None = None
    updated_to: datetime | None = None
    #: Bounds on ``opened_at``, where the builder records one. A different time
    #: axis from the one above, and questions mean different things by them.
    opened_from: datetime | None = None
    opened_to: datetime | None = None
    #: A ``SELECT`` of source identities this query may rank, kept as a query
    #: rather than a list so the eligible set is decided inside PostgreSQL.
    #:
    #: This is how a constraint the index cannot express - a team, a service, a
    #: customer - still narrows retrieval *before* the ranking. The structured
    #: layer answers "which records qualify?" authoritatively, and hands the
    #: question over rather than the answer.
    #:
    #: Excluded from comparison: two equivalent selects are not equal objects,
    #: and a dataclass has no business asserting they are.
    eligible_identities: Select[tuple[str]] | None = field(default=None, compare=False)

    @property
    def is_empty(self) -> bool:
        return not self.predicates()

    def predicates(self) -> list[Any]:
        """The constraints, as expressions for the retrieval statement.

        Returned as a list rather than one combined clause so the caller
        decides where they land - and the only correct answer is "beside the
        join, before the limit".
        """
        clauses: list[Any] = []
        if self.source_kinds:
            clauses.append(SearchDocument.source_kind.in_(list(self.source_kinds)))
        if self.source_tables:
            clauses.append(SearchDocument.source_table.in_(list(self.source_tables)))
        if self.source_identities:
            clauses.append(SearchDocument.source_identity.in_(list(self.source_identities)))
        if self.record_numbers:
            clauses.append(SearchDocument.source_reference.in_(list(self.record_numbers)))
        if self.states:
            lifecycle = func.coalesce(_metadata(CHANGE_STATE_KEY), _metadata(STATE_KEY))
            clauses.append(cast(lifecycle, Integer).in_(list(self.states)))
        if self.change_types:
            clauses.append(_metadata(CHANGE_TYPE_KEY).in_(list(self.change_types)))
        if self.updated_from is not None:
            clauses.append(SearchDocument.source_version >= self.updated_from)
        if self.updated_to is not None:
            clauses.append(SearchDocument.source_version <= self.updated_to)
        if self.opened_from is not None:
            clauses.append(_metadata(OPENED_AT_KEY) >= self.opened_from.isoformat())
        if self.opened_to is not None:
            clauses.append(_metadata(OPENED_AT_KEY) <= self.opened_to.isoformat())
        if self.eligible_identities is not None:
            # A subquery, not a materialised list. It is still an ordinary
            # predicate in the same WHERE as the rest, so it constrains the
            # candidate set before the ordering and the limit.
            clauses.append(SearchDocument.source_identity.in_(self.eligible_identities))
        return clauses

    def merged_with(
        self,
        *,
        source_kinds: tuple[str, ...] | None,
        source_tables: tuple[str, ...] | None,
    ) -> SearchFilters:
        """Fold the two long-standing keyword arguments into this object.

        ``retrieval.search`` accepted ``source_kinds`` and ``source_tables``
        before filters existed and still does. Rather than have two competing
        sources of truth inside the query builder, they are merged here once.
        """
        if not source_kinds and not source_tables:
            return self
        return SearchFilters(
            source_kinds=tuple(source_kinds or ()) or self.source_kinds,
            source_tables=tuple(source_tables or ()) or self.source_tables,
            source_identities=self.source_identities,
            record_numbers=self.record_numbers,
            states=self.states,
            change_types=self.change_types,
            updated_from=self.updated_from,
            updated_to=self.updated_to,
            opened_from=self.opened_from,
            opened_to=self.opened_to,
            eligible_identities=self.eligible_identities,
        )


#: The constraint set that constrains nothing.
NO_FILTERS = SearchFilters()


__all__ = ["NO_FILTERS", "SearchFilters"]
