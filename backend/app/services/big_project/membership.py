"""Which ServiceNow Changes belong to the Big Project, and why.

One rule: a Change qualifies when a configured term appears in one of its
searchable **source** fields. Everything else here exists to keep that rule
from quietly becoming a different rule.

**The fields are declared once.** `CHANGE_TERM_FIELDS` is the authority for
what "searchable source field" means to this phase, and it is the prose half of
the Phase 10 Change document: `short_description` and `description`. It
deliberately excludes the other two things that document contains -

* `number`, which is an identifier rather than prose. Matching a project phrase
  against `CHG0030077` cannot succeed, and including it would only widen the
  query for nothing;
* the effective change type, which is CloudVision's own Phase 07 conclusion.
  A *derived* value must never decide membership: the classifier would then be
  choosing what is in the project, and a reclassification would silently move
  records in and out of a page that claims to be a source-backed history.

`test_membership.py` pins the pair against what `build_change_document`
actually embeds, so the two cannot drift apart without a test saying so.

**One Change is one activity.** Three aliases matching four fields is still one
row, and the deduplication happens in SQL before `LIMIT` - never in the page
after it, which would return short pages and a total nobody could trust.

**Cancelled Changes stay.** The completed-only Change dashboard excludes
`u_state = 4` because it measures execution quality, and a cancelled activity
has none. This is a history, and a change that was planned under the project
and then called off is part of that history. The rule is not copied across.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, func, or_, select
from sqlalchemy.orm import Session

from app.models.servicenow import ChangeRequest
from app.services.big_project.terms import (
    WHITESPACE_RUN,
    collapse_whitespace,
    escape_for_ilike,
    matching_terms,
)
from app.services.changeforge.change_type import effective_change_type_of

#: The Change source fields a configured term may match, and the only ones.
#: See the module note: prose only, never an identifier and never a derived
#: value.
CHANGE_TERM_FIELDS: tuple[str, ...] = ("short_description", "description")

#: Page size defaults, bounded so the activity list stays a list. A caller may
#: ask for more and will be given `MAX_PAGE_SIZE`; the cap lives here rather
#: than only in the route so the service cannot be called past it either.
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100

#: Shown where a Change carries no team or no service. Both columns hold the
#: reference's *display value* under ChangeForge, so there is nothing to
#: resolve and no catalogue to consult - only a blank to report truthfully.
UNASSIGNED_TEAM_LABEL = "צוות לא ממופה"
UNASSIGNED_SERVICE_LABEL = "שירות לא מזוהה"


@dataclass(frozen=True)
class ProjectActivity:
    """One qualifying Change, as the page shows it."""

    sys_id: str
    number: str | None
    short_description: str | None
    team: str
    service: str
    planned_start: datetime | None
    planned_end: datetime | None
    u_state: int | None
    change_type: str
    matched_terms: tuple[str, ...]


def _column(field: str) -> ColumnElement[Any]:
    return getattr(ChangeRequest, field)


def _collapsed(field: str) -> ColumnElement[Any]:
    """One source column with the canonical whitespace set collapsed.

    `WHITESPACE_RUN` is built from the exact same `WHITESPACE_CHARS` Python
    collapses - space, tab, newline, carriage return, NO-BREAK SPACE and
    NARROW NO-BREAK SPACE - as PostgreSQL ARE character-entry escapes rather
    than the locale-dependent `[:space:]`/`\\s` class, so a description
    carrying a NO-BREAK SPACE between the phrase's two words is recognised here
    exactly as `contains_term` recognises the identical WhatsApp message,
    regardless of the database server's `LC_CTYPE`.

    A NULL column stays NULL through `regexp_replace`, and `NULL ILIKE ...` is
    not true, so an empty field is excluded exactly as before.
    """
    return func.regexp_replace(_column(field), WHITESPACE_RUN, " ", "g")


def matches_any(terms: tuple[str, ...]) -> ColumnElement[bool]:
    """The membership predicate for one term set.

    `ILIKE` with an explicit `ESCAPE`, over each declared field. Every term is
    bound as a parameter - the pattern is built from an escaped term at
    execution time, so a phrase containing `%` matches a literal percent sign
    rather than every row in the mirror.

    Both sides have their whitespace collapsed first - the column through
    `_collapsed`, the term through `collapse_whitespace` (the same function
    `normalize_term` uses) - so `הפרויקט  הגדול`, `הפרויקט\tהגדול` and a
    description carrying a NO-BREAK SPACE between the two words all match the
    canonical phrase, and this predicate agrees with `contains_term` on the
    WhatsApp side by construction rather than by coincidence. Collapsing is the
    *only* liberty taken: the words must still appear together, in order, as
    the phrase.

    An empty term set is refused rather than defaulted. Callers get their terms
    from `resolve_terms`, which falls back to the canonical phrase and so can
    never hand this an empty tuple; the guard stays because it is cheap and
    because the failure it prevents is the bad one. `or_()` of nothing is false
    in SQLAlchemy - the safe answer by accident - but a future caller that
    inverted it, or built the disjunction differently, would silently select
    the entire change mirror as the Big Project. Refusing loudly means that bug
    surfaces as an exception rather than as a page that looks plausible.
    """
    if not terms:
        raise ValueError("no Big Project terms; resolve_terms() never returns an empty set")
    return or_(
        *(
            _collapsed(field).ilike(f"%{escape_for_ilike(collapse_whitespace(term))}%", escape="\\")
            for term in terms
            for field in CHANGE_TERM_FIELDS
        )
    )


def _qualified(terms: tuple[str, ...]) -> Select[Any]:
    """Every qualifying Change, ordered deterministically.

    `DISTINCT` is unnecessary here and is deliberately absent: the predicate is
    a disjunction over columns of one row, so a row matching three fields is
    selected once by construction. The uniqueness the contract requires is a
    property of the query shape - one row per `sys_id` - rather than something
    bolted on afterwards, and `test_membership.py` asserts it directly against
    PostgreSQL with a Change that matches on both fields and several aliases.

    Ordering is newest planned start first, then `sys_id`. The tie-break is not
    decoration: `start_date` is nullable and duplicated across activities
    planned for the same window, and without an identity tie-break two pages of
    the same list can legitimately contain the same row twice and omit another.
    """
    return (
        select(ChangeRequest)
        .where(matches_any(terms))
        .order_by(
            ChangeRequest.start_date.desc().nullslast(),
            ChangeRequest.sys_id.asc(),
        )
    )


def _label(value: str | None, fallback: str) -> str:
    """A stored display value, or the truthful blank label.

    Whitespace counts as absent: a column holding "   " tells a reader nothing
    that NULL does not.
    """
    if value is None or not value.strip():
        return fallback
    return value.strip()


def _activity(row: Any, terms: tuple[str, ...]) -> ProjectActivity:
    # Both declared fields together, in one pass. Checking them in sequence and
    # stopping at the first that matched looked equivalent and was not: a row
    # whose short description matched one alias would never have its
    # description examined, so a second alias living there went unreported and
    # the page under-explained why the row was present. The SQL predicate is a
    # disjunction over both fields, and this has to answer the same question.
    haystack = "\n".join(
        part for part in (getattr(row, field) for field in CHANGE_TERM_FIELDS) if part
    )
    matched = matching_terms(haystack, terms)
    return ProjectActivity(
        sys_id=row.sys_id,
        number=row.number,
        short_description=row.short_description,
        team=_label(row.assignment_group, UNASSIGNED_TEAM_LABEL),
        service=_label(row.business_service, UNASSIGNED_SERVICE_LABEL),
        planned_start=row.start_date,
        planned_end=row.end_date,
        u_state=row.u_state,
        change_type=effective_change_type_of(row.db_change_type),
        matched_terms=matched,
    )


def count_activities(session: Session, terms: tuple[str, ...]) -> int:
    """How many Changes qualify, over the whole population."""
    statement = select(func.count()).select_from(
        select(ChangeRequest.sys_id).where(matches_any(terms)).subquery()
    )
    return int(session.execute(statement).scalar_one())


def list_activities(
    session: Session,
    terms: tuple[str, ...],
    *,
    search: str | None = None,
    team: str | None = None,
    service: str | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[ProjectActivity], int]:
    """One page of qualifying Changes, and the size of the filtered population.

    The filters narrow *inside* the qualified set - they never widen it. A free
    text search that matched outside the project would turn this into a second
    Change dashboard, which is exactly what Phase 17 is not.

    Filtering and paging both happen in SQL. The browser receives a bounded
    page and a total; it never receives the mirror to filter for itself.
    """
    statement = _qualified(terms)
    if search and search.strip():
        needle = f"%{escape_for_ilike(search.strip())}%"
        statement = statement.where(
            or_(
                ChangeRequest.short_description.ilike(needle, escape="\\"),
                ChangeRequest.description.ilike(needle, escape="\\"),
                ChangeRequest.number.ilike(needle, escape="\\"),
            )
        )
    if team:
        statement = statement.where(ChangeRequest.assignment_group == team)
    if service:
        statement = statement.where(ChangeRequest.business_service == service)

    total = int(
        session.execute(
            select(func.count()).select_from(statement.order_by(None).subquery())
        ).scalar_one()
    )
    bounded = min(max(limit, 1), MAX_PAGE_SIZE)
    rows = session.execute(statement.limit(bounded).offset(max(offset, 0))).scalars().all()
    return [_activity(row, terms) for row in rows], total


def list_dimensions(session: Session, terms: tuple[str, ...]) -> tuple[list[str], list[str]]:
    """The team and service values the qualified population actually contains.

    So the filters offer what is there rather than the whole mirror's
    vocabulary: a team with no project activity is not a useful filter, and
    offering it produces an empty list the reader cannot explain.
    """
    qualified = _qualified(terms).order_by(None).subquery()
    teams = (
        session.execute(
            select(qualified.c.assignment_group)
            .where(qualified.c.assignment_group.isnot(None))
            .distinct()
            .order_by(qualified.c.assignment_group.asc())
        )
        .scalars()
        .all()
    )
    services = (
        session.execute(
            select(qualified.c.business_service)
            .where(qualified.c.business_service.isnot(None))
            .distinct()
            .order_by(qualified.c.business_service.asc())
        )
        .scalars()
        .all()
    )
    return [t for t in teams if t.strip()], [s for s in services if s.strip()]


def activity_sys_ids(session: Session, terms: tuple[str, ...]) -> set[str]:
    """Every qualifying Change identity, for the timeline's correlation join."""
    return set(
        session.execute(select(ChangeRequest.sys_id).where(matches_any(terms))).scalars().all()
    )


__all__ = [
    "CHANGE_TERM_FIELDS",
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "UNASSIGNED_SERVICE_LABEL",
    "UNASSIGNED_TEAM_LABEL",
    "ProjectActivity",
    "activity_sys_ids",
    "count_activities",
    "list_activities",
    "list_dimensions",
    "matches_any",
]
