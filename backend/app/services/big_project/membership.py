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

**Cancelled Changes are left out.** An activity that was planned and then called
off is neither something the project is doing nor something it did, and the owner
asked for the page not to show one (2026-10-01). This was the opposite rule until
then - the page was a history, and a called-off Change was part of it - so the
reversal is recorded here, where the rule lives. It is a rule of *membership*:
`_qualified`, `count_activities` and `activity_sys_ids` all apply it, so the list,
the teams and services the filters offer, the totals and the message-to-activity
link describe one population. A message whose only referenced Change was
cancelled reads as "no linked activity" instead of naming a row the list does not
show. `u_state = 4` is the cancelled state (`CHANGE_U_STATE_CANCELED`); a Change
with no state at all is not cancelled and stays.

**An activity is placed in a date range by its planned start** - the rule the
Activities dashboard's lifecycle strip uses (`lifecycle_counts`), so the same
range selects the same activities on both pages. A Change with no planned start
cannot be placed and is left out of any range, and `count_undated_activities`
says how many.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, case, func, or_, select
from sqlalchemy.orm import Session

from app.models.servicenow import CHANGE_U_STATE_CANCELED, ChangeRequest
from app.schemas.time_range import OpenWindow
from app.services.analytics.change_dashboard import LIFECYCLE_SEQUENCE
from app.services.big_project.terms import (
    escape_for_ilike,
    matching_terms,
    sql_contains_any,
)
from app.services.changeforge.change_type import effective_change_type, effective_change_type_of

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

#: The columns a header of the activity table can sort by, in the API's own words.
#: One key per visible column. `state` sorts by the order the lifecycle runs in -
#: the strip on the Activities dashboard (`LIFECYCLE_SEQUENCE`) - rather than by
#: the Hebrew label, whose alphabetical order says nothing about progress, or by
#: the stored number, which puts "awaiting execution" before "awaiting approval".
#: `nature` (מהות) sorts by the category the table shows (the same rule that
#: produces the label), not the raw column. It is the ChangeForge classification -
#: not ServiceNow's activity type (`u_type`), which the page does not show.
SORT_KEYS: tuple[str, ...] = (
    "number",
    "name",
    "team",
    "service",
    "planned_start",
    "planned_end",
    "state",
    "nature",
)


def _sort_expression(key: str) -> ColumnElement[Any]:
    """What one sort key orders by.

    Text is compared lower-cased, so "data" and "Data" are one team and the order
    does not depend on how a name happened to be typed. The dates and the state
    are compared as stored.
    """
    expressions: dict[str, ColumnElement[Any]] = {
        "number": func.lower(ChangeRequest.number),
        "name": func.lower(ChangeRequest.short_description),
        "team": func.lower(ChangeRequest.assignment_group),
        "service": func.lower(ChangeRequest.business_service),
        "planned_start": ChangeRequest.start_date,
        "planned_end": ChangeRequest.end_date,
        "state": case(
            *[
                (ChangeRequest.u_state == state, rank)
                for rank, state in enumerate(LIFECYCLE_SEQUENCE)
            ],
            # A state the lifecycle has no place for, or none at all, has no rank
            # and so sorts last in either direction.
            else_=None,
        ),
        "nature": effective_change_type(ChangeRequest.db_change_type),
    }
    return expressions[key]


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


def matches_any(terms: tuple[str, ...]) -> ColumnElement[bool]:
    """The membership predicate for one term set, over the declared fields.

    The rule itself lives in `terms.sql_contains_any`, which is also what the
    WhatsApp message list matches with - one implementation of "this column
    contains this phrase", so the two mirrors cannot drift onto two spellings
    of it. This function's remaining job is naming *which* columns membership
    is allowed to look at, which is a Change-specific decision and is exactly
    what `CHANGE_TERM_FIELDS` documents.
    """
    return sql_contains_any([_column(field) for field in CHANGE_TERM_FIELDS], terms)


def _not_cancelled() -> ColumnElement[bool]:
    """Every Change but a called-off one. A Change with no state is not cancelled."""
    return or_(
        ChangeRequest.u_state.is_(None),
        ChangeRequest.u_state != CHANGE_U_STATE_CANCELED,
    )


def _qualified(terms: tuple[str, ...]) -> Select[Any]:
    """Every qualifying Change, ordered deterministically.

    `DISTINCT` is unnecessary here and is deliberately absent: the predicate is
    a disjunction over columns of one row, so a row matching three fields is
    selected once by construction. The uniqueness the contract requires is a
    property of the query shape - one row per `sys_id` - rather than something
    bolted on afterwards, and `test_membership.py` asserts it directly against
    PostgreSQL with a Change that matches on both fields and several aliases.

    A cancelled Change does not qualify - see the module note.

    Ordering is newest planned start first, then `sys_id`. The tie-break is not
    decoration: `start_date` is nullable and duplicated across activities
    planned for the same window, and without an identity tie-break two pages of
    the same list can legitimately contain the same row twice and omit another.
    """
    return (
        select(ChangeRequest)
        .where(matches_any(terms), _not_cancelled())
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
        select(ChangeRequest.sys_id).where(matches_any(terms), _not_cancelled()).subquery()
    )
    return int(session.execute(statement).scalar_one())


def _filtered(
    terms: tuple[str, ...],
    *,
    search: str | None,
    team: str | None,
    service: str | None,
) -> Select[Any]:
    """The qualified Changes, narrowed by every filter except the date window.

    The window is applied separately because the page needs the population
    *without* it too: how many of these have no planned date at all is the
    number that says what a date filter silently left out.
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
    return statement


def _planned_within(statement: Select[Any], window: OpenWindow | None) -> Select[Any]:
    """Keep the Changes whose planned start falls inside a date window.

    The rule the Activities dashboard's lifecycle strip applies
    (`change_dashboard.lifecycle_counts`): the activity is placed by the date it
    is planned to *start*, on the shared half-open bracket - `from <= start < to`.
    Using the same rule is the point of putting the same range control on both
    pages: the owner asked for "the same logic as the Activities page", and one
    range must select the same activities on either.

    A Change planned across a boundary therefore belongs to the window it starts
    in and not to the next one (an earlier version of this page used overlap).
    A Change with no planned start has no place on a calendar and is left out of
    any window - the comparison is false for NULL - and
    `count_undated_activities` says how many.
    """
    if window is None or not window.active:
        return statement
    return statement.where(*window.applies_to(ChangeRequest.start_date))


def _ordered(statement: Select[Any], sort: str | None, descending: bool) -> Select[Any]:
    """Apply a column sort, or leave the default order when none was asked for.

    The default is newest planned start first (`_qualified`). A requested sort
    replaces it, with NULLs last in *both* directions - a blank is not the
    largest or the smallest value, it is the absence of one - and the identity
    tie-break kept, so two pages of the same sorted list never repeat a row.
    """
    if sort is None:
        return statement
    if sort not in SORT_KEYS:
        raise ValueError(f"unknown sort key: {sort!r}")
    expression = _sort_expression(sort)
    direction = expression.desc() if descending else expression.asc()
    return statement.order_by(None).order_by(direction.nullslast(), ChangeRequest.sys_id.asc())


def list_activities(
    session: Session,
    terms: tuple[str, ...],
    *,
    search: str | None = None,
    team: str | None = None,
    service: str | None = None,
    window: OpenWindow | None = None,
    sort: str | None = None,
    descending: bool = True,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[ProjectActivity], int]:
    """One page of qualifying Changes, and the size of the filtered population.

    The filters narrow *inside* the qualified set - they never widen it. A free
    text search that matched outside the project would turn this into a second
    Change dashboard, which is exactly what Phase 17 is not. The same holds for
    the date window, which is read against the Change's planned start.

    `sort` names one of `SORT_KEYS` and `descending` its direction; without a
    `sort` the order is newest planned start first.

    Filtering, sorting and paging all happen in SQL. The browser receives a
    bounded page and a total; it never receives the mirror to sort for itself.
    """
    statement = _planned_within(_filtered(terms, search=search, team=team, service=service), window)

    total = int(
        session.execute(
            select(func.count()).select_from(statement.order_by(None).subquery())
        ).scalar_one()
    )
    bounded = min(max(limit, 1), MAX_PAGE_SIZE)
    ordered = _ordered(statement, sort, descending)
    rows = session.execute(ordered.limit(bounded).offset(max(offset, 0))).scalars().all()
    return [_activity(row, terms) for row in rows], total


def count_undated_activities(
    session: Session,
    terms: tuple[str, ...],
    *,
    search: str | None = None,
    team: str | None = None,
    service: str | None = None,
) -> int:
    """How many of the filtered Changes have no planned start.

    What a date filter cannot place, and so silently drops: a Change with no
    planned start is neither inside a window nor outside it. The page says how
    many there are whenever a window is active, because a reader looking at
    "no activity in September" should be able to tell that from "no *dated*
    activity in September, and four that have no date".
    """
    statement = _filtered(terms, search=search, team=team, service=service).where(
        ChangeRequest.start_date.is_(None)
    )
    return int(
        session.execute(
            select(func.count()).select_from(statement.order_by(None).subquery())
        ).scalar_one()
    )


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
    """Every qualifying Change identity, for the message-to-activity link.

    The same population the list shows - a cancelled Change is not in it - so a
    message is never linked to an activity the list on the same page leaves out.
    """
    return set(
        session.execute(select(ChangeRequest.sys_id).where(matches_any(terms), _not_cancelled()))
        .scalars()
        .all()
    )


__all__ = [
    "CHANGE_TERM_FIELDS",
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "SORT_KEYS",
    "UNASSIGNED_SERVICE_LABEL",
    "UNASSIGNED_TEAM_LABEL",
    "ProjectActivity",
    "activity_sys_ids",
    "count_activities",
    "count_undated_activities",
    "list_activities",
    "list_dimensions",
    "matches_any",
]
