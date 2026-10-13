"""Search the coordination page's activities - every field of every one, from PostgreSQL.

The board shows a window of dates. This looks at **all** activities the board could show,
whatever their date, in everything the copy holds about them:

* the Change itself - its number, title, description (as text, not markup), team, service,
  the *labels* of its status and type (what is on screen, not the integer behind it), and its
  classification;
* its **related tables** - every value of every row of the six sections, as the record shows
  them (the display value where the source gave one);
* its **files** - their names.

**Nothing here reaches ServiceNow.** It is one more read of the copy the synchronisation
keeps (see ``ACTIVITY_RECORD_SYNC.md``): a search a person types is never a reason to ask the
source, and the HTTP layer would refuse it if it tried.

**How a query matches.** The text is split on whitespace into terms; an activity matches when
*every* term is found somewhere in it - possibly in different fields ("firewall data" finds
an activity titled "Firewall Rules" whose team is "Data"). A term matches as a substring,
ignoring case, wherever it falls in a word. Nothing is stemmed or fuzzed: what is found is
what is written. The user's characters are data: ``%``, ``_`` and ``\\`` match themselves.

The activities are the ones the board does not leave out (the cancellation rule is the same
configured one), so a search never opens something the calendar would not show.

**What comes back** is bounded: the first :data:`MAX_RESULTS` by the order the meeting wants -
what is coming, nearest first, then what has passed, most recent first - the exact count of
matches, and for each hit *where* it matched: the field or section, and the words around the
match. Those are worked out from the rows of the hits only, never from everything.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import (
    DateTime,
    and_,
    bindparam,
    case,
    exists,
    func,
    literal,
    or_,
    select,
    text,
)
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.activity_children import (
    KEY_FORM,
    ActivityAttachmentFile,
    ActivityChildRow,
)
from app.models.servicenow import CHANGE_U_STATE_LABELS, CHANGE_U_TYPE_LABELS, ChangeRequest
from app.services.activity_children.mapping import SectionMapping
from app.services.activity_coordination import related, schedule
from app.services.activity_coordination.record import GENERAL_FILES_LABEL
from app.services.activity_coordination.values import plain_text

#: The shortest query that is searched. One character matches nearly everything and says nothing.
MIN_QUERY_LENGTH = 2
#: The longest query accepted, and the most terms it may have.
MAX_QUERY_LENGTH = 120
MAX_TERMS = 6
#: How many hits one answer carries; the count says how many there were.
MAX_RESULTS = 100
#: How many places a hit says it matched in, and how many characters of context each shows.
MAX_MATCHES_PER_HIT = 4
SNIPPET_RADIUS = 48
#: The most related rows read to explain the hits (bounded, whatever the volume).
MAX_EXPLAINED_ROWS = 4000

#: What the record calls the Change's own fields when the stored mapping does not say.
_FALLBACK_LABELS: dict[str, str] = {
    "number": "מספר",
    "short_description": "כותרת",
    "description": "תיאור",
    "assignment_group": "צוות",
    "business_service": "שירות",
    "u_state": "סטטוס פעילות",
    "u_type": "סוג פעילות",
    "db_change_type": "סיווג",
}
_TAGS = re.compile(r"<[^>]*>")


@dataclass(frozen=True)
class Match:
    """One place a hit matched: the field or section, and the words around it."""

    field: str
    label: str
    snippet: str


@dataclass(frozen=True)
class Hit:
    sys_id: str
    number: str | None
    title: str | None
    team: str | None
    planned_start: datetime | None
    planned_end: datetime | None
    u_state: int | None
    u_type: int | None
    matches: list[Match] = field(default_factory=list)


@dataclass(frozen=True)
class SearchResult:
    query: str
    terms: list[str]
    total: int
    hits: list[Hit]


class QueryError(ValueError):
    """A query that cannot be searched (too short or too long)."""


def parse_query(raw: str) -> list[str]:
    """The terms of a query; raises :class:`QueryError` when there is nothing to look for."""
    # Control characters (a NUL byte cannot even be sent to PostgreSQL) are not text anyone
    # searches for; whitespace of every kind separates words.
    printable = "".join(ch for ch in raw if ch.isprintable() or ch.isspace())
    collapsed = " ".join(printable.split())
    if len(collapsed) < MIN_QUERY_LENGTH:
        raise QueryError(f"the query must have at least {MIN_QUERY_LENGTH} characters")
    if len(collapsed) > MAX_QUERY_LENGTH:
        raise QueryError(f"the query may have at most {MAX_QUERY_LENGTH} characters")
    seen: dict[str, str] = {}
    for term in collapsed.split(" "):
        seen.setdefault(term.casefold(), term)
    terms = list(seen.values())
    if len(terms) > MAX_TERMS:
        raise QueryError(f"the query may have at most {MAX_TERMS} words")
    return terms


def _pattern(term: str) -> str:
    """``term`` as a LIKE pattern that matches it literally, anywhere."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _states_named(labels: Mapping[int, str], term: str) -> list[int]:
    needle = term.casefold()
    return sorted(code for code, label in labels.items() if needle in label.casefold())


def _description_text() -> ColumnElement[str]:
    """The description with its markup removed, as the record shows it."""
    return func.regexp_replace(func.coalesce(ChangeRequest.description, ""), "<[^>]*>", " ", "g")


def _term_in_activity(index: int, term: str, instance: str) -> ColumnElement[bool]:
    """Whether ``term`` is anywhere in the activity: its own fields, its tables, its files."""
    pattern = _pattern(term)
    own: list[ColumnElement[bool]] = [
        ChangeRequest.number.ilike(pattern, escape="\\"),
        ChangeRequest.short_description.ilike(pattern, escape="\\"),
        _description_text().ilike(pattern, escape="\\"),
        ChangeRequest.assignment_group.ilike(pattern, escape="\\"),
        ChangeRequest.business_service.ilike(pattern, escape="\\"),
        ChangeRequest.db_change_type.ilike(pattern, escape="\\"),
    ]
    if states := _states_named(CHANGE_U_STATE_LABELS, term):
        own.append(ChangeRequest.u_state.in_(states))
    if types := _states_named(CHANGE_U_TYPE_LABELS, term):
        own.append(ChangeRequest.u_type.in_(types))

    name = f"term{index}"
    related_rows = text(
        "EXISTS (SELECT 1 FROM activity_child_rows AS r, jsonb_each(r.values) AS e "
        "WHERE r.activity_sys_id = change_request.sys_id AND r.missing_at IS NULL "
        f"AND (e.value->>'display_value' ILIKE :{name} ESCAPE '\\' "
        f"OR e.value->>'value' ILIKE :{name} ESCAPE '\\'))"
    ).bindparams(bindparam(name, pattern))
    files = exists().where(
        ActivityAttachmentFile.activity_sys_id == ChangeRequest.sys_id,
        ActivityAttachmentFile.source_instance == instance,
        ActivityAttachmentFile.missing_at.is_(None),
        ActivityAttachmentFile.file_name.ilike(pattern, escape="\\"),
    )
    return or_(*own, related_rows, files)


def _order(now: datetime) -> list[ColumnElement[object]]:
    """What is coming first, nearest first; then what has passed, most recent first."""
    start = ChangeRequest.start_date
    coming = start >= literal(now, type_=DateTime(timezone=True))
    epoch = func.extract("epoch", start)
    return [
        case((start.is_(None), 2), (coming, 0), else_=1),
        case((coming, epoch), else_=-epoch).nulls_last(),
        ChangeRequest.sys_id,
    ]


def _snippet(text_value: str, terms: list[str]) -> str | None:
    """The words around the first term found in ``text_value``, or None when none is."""
    flat = " ".join(text_value.split())
    lowered = flat.casefold()
    best: tuple[int, int] | None = None
    for term in terms:
        position = lowered.find(term.casefold())
        if position >= 0 and (best is None or position < best[0]):
            best = (position, len(term))
    if best is None:
        return None
    position, length = best
    begin = max(0, position - SNIPPET_RADIUS)
    end = min(len(flat), position + length + SNIPPET_RADIUS)
    return ("…" if begin > 0 else "") + flat[begin:end] + ("…" if end < len(flat) else "")


def _label(name: str, form: SectionMapping | None) -> str:
    if form is not None:
        for column in form.columns:
            if column.name == name and column.label:
                return column.label
    return _FALLBACK_LABELS.get(name, name)


def _own_matches(row: ChangeRequest, terms: list[str], form: SectionMapping | None) -> list[Match]:
    description = plain_text(row.description) if row.description else ""
    fields: list[tuple[str, str]] = [
        ("number", row.number or ""),
        ("short_description", row.short_description or ""),
        ("description", description),
        ("assignment_group", row.assignment_group or ""),
        ("business_service", row.business_service or ""),
        ("u_state", CHANGE_U_STATE_LABELS.get(row.u_state, "") if row.u_state is not None else ""),
        ("u_type", CHANGE_U_TYPE_LABELS.get(row.u_type, "") if row.u_type is not None else ""),
        ("db_change_type", row.db_change_type or ""),
    ]
    found: list[Match] = []
    for name, value in fields:
        if value and (snippet := _snippet(value, terms)) is not None:
            found.append(Match(name, _label(name, form), snippet))
    return found


def search_activities(
    session: Session,
    query: str,
    *,
    excluded_states: Collection[int],
    mappings: Mapping[str, SectionMapping],
    instance: str,
    now: datetime | None = None,
    limit: int = MAX_RESULTS,
) -> SearchResult:
    """Every activity the board could show that contains every term of ``query``."""
    terms = parse_query(query)
    when = now or datetime.now(UTC)
    wanted = and_(
        schedule.not_excluded(excluded_states),
        *(_term_in_activity(i, term, instance) for i, term in enumerate(terms)),
    )

    total = session.execute(
        select(func.count()).select_from(ChangeRequest).where(wanted)
    ).scalar_one()
    rows = list(
        session.execute(select(ChangeRequest).where(wanted).order_by(*_order(when)).limit(limit))
        .scalars()
        .all()
    )
    ids = [row.sys_id for row in rows]
    form = mappings.get(KEY_FORM)

    # Where each hit matched, from the rows of the hits only.
    related_matches: dict[str, list[Match]] = {i: [] for i in ids}
    file_matches: dict[str, list[Match]] = {i: [] for i in ids}
    if ids:
        seen: set[tuple[str, str, str]] = set()
        child_rows = session.execute(
            select(
                ActivityChildRow.activity_sys_id,
                ActivityChildRow.section_key,
                ActivityChildRow.values,
            )
            .where(ActivityChildRow.activity_sys_id.in_(ids), ActivityChildRow.missing_at.is_(None))
            .order_by(ActivityChildRow.activity_sys_id, ActivityChildRow.section_key)
            .limit(MAX_EXPLAINED_ROWS)
        ).all()
        for activity, section_key, values in child_rows:
            spec = related.SECTIONS_BY_KEY.get(section_key)
            columns = mappings[section_key].column_map() if section_key in mappings else {}
            for column, cell in (values or {}).items():
                if not isinstance(cell, dict):
                    continue
                shown = cell.get("display_value") or cell.get("value")
                if not isinstance(shown, str) or not shown:
                    continue
                snippet = _snippet(shown, terms)
                if snippet is None:
                    continue
                key = (activity, section_key, column)
                if key in seen:
                    continue
                seen.add(key)
                meta = columns.get(column)
                section = spec.label if spec is not None else section_key
                field_label = meta.label if meta is not None and meta.label else column
                related_matches[activity].append(
                    Match(f"{section_key}.{column}", f"{section} · {field_label}", snippet)
                )
        for activity, name in session.execute(
            select(ActivityAttachmentFile.activity_sys_id, ActivityAttachmentFile.file_name)
            .where(
                ActivityAttachmentFile.activity_sys_id.in_(ids),
                ActivityAttachmentFile.source_instance == instance,
                ActivityAttachmentFile.missing_at.is_(None),
            )
            .order_by(ActivityAttachmentFile.activity_sys_id, ActivityAttachmentFile.file_name)
        ).all():
            if name and _snippet(name, terms) is not None:
                file_matches[activity].append(Match("file", GENERAL_FILES_LABEL, name))

    hits: list[Hit] = []
    for row in rows:
        matches = [
            *_own_matches(row, terms, form),
            *related_matches[row.sys_id],
            *file_matches[row.sys_id],
        ]
        hits.append(
            Hit(
                sys_id=row.sys_id,
                number=row.number,
                title=row.short_description,
                team=(row.assignment_group or "").strip() or None,
                planned_start=row.start_date,
                planned_end=row.end_date,
                u_state=row.u_state,
                u_type=row.u_type,
                matches=matches[:MAX_MATCHES_PER_HIT],
            )
        )
    return SearchResult(query=" ".join(terms), terms=terms, total=int(total), hits=hits)


__all__ = [
    "MAX_QUERY_LENGTH",
    "MAX_RESULTS",
    "MAX_TERMS",
    "MIN_QUERY_LENGTH",
    "Hit",
    "Match",
    "QueryError",
    "SearchResult",
    "parse_query",
    "search_activities",
]
