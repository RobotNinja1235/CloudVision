"""The small pieces every dashboard's queries are made of.

Counting, averaging and ranking happen in PostgreSQL and nowhere else; what lives here is the
shape of the statements, so the three pages cannot each write their own slightly different
version of "average duration by team".
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.models.servicenow import CmdbCiService, SysUserGroup
from app.services.analytics.common import (
    TeamMapping,
    like_pattern,
    resolve_team,
    search_words,
    team_resolution,
)
from app.services.dashboards.vocabulary import Stage, stage_clause, stage_key, stage_of
from app.services.servicenow import vocabulary as servicenow_vocabulary

#: Upper bound on a records table, whatever a caller asks for. These are lists that give an
#: aggregate a path back to its rows, not an export.
MAX_RECORDS = 50
DEFAULT_RECORDS = 10


def bounded(limit: int) -> int:
    return max(1, min(limit, MAX_RECORDS))


def non_negative_seconds(end: Any, start: Any) -> Any:
    """The seconds from ``start`` to ``end``, or NULL when that is not a duration.

    A duration needs both ends and an end that is not before the start. **Zero is a duration**:
    a record closed in the second it was opened is a fast record, and dropping it would bias
    every average upward. An inverted pair is a fault in the source data - it stays in the
    population and contributes nothing, never a negative, which is arithmetic nonsense drawn as a
    bar. ``AVG`` skips NULL.
    """
    return case((end >= start, func.extract("epoch", end - start)), else_=None)


def team_fields(group: str | None, resolution: dict[str, TeamMapping]) -> dict[str, Any]:
    """A team's identity and name, resolved after aggregation like everywhere else."""
    mapping = resolve_team(group, resolution)
    return {"team_id": group, "team_name": mapping.name, "mapping_status": mapping.status}


def service_names(session: Session, ids: Any) -> dict[str, str | None]:
    """The display name of each business service by its ``sys_id``, in one read.

    The services of the rows on a page - never a read per row. A service the mirror does not hold
    maps to nothing, and the caller shows its identity rather than inventing a name.
    """
    wanted = sorted({value for value in ids if value})
    if not wanted:
        return {}
    rows = session.execute(
        select(CmdbCiService.sys_id, CmdbCiService.name).where(CmdbCiService.sys_id.in_(wanted))
    ).all()
    return {row.sys_id: row.name for row in rows}


def stage_counts(
    session: Session,
    *,
    source: Any,
    status: Any,
    ladder: str,
    where: list[Any],
    stages: tuple[Stage, ...],
) -> dict[str, Any]:
    """The population by stage, with what sits in none of them kept apart.

    One grouped read of the stored ``state`` (``status``); folding states into stages by the page's
    ``ladder`` is done on the handful of buckets that come back, not on rows. A record with no
    state is **unclassified** and one with a state the page's ladder gives no stage is
    **unsupported** - both counted, neither dropped, so the rail and the population always
    reconcile. (A state the registry hides is not in ``where`` at all: it is not shown.)

    ``share`` is a stage's fraction of the *classified* records - the ones in a stage - so the
    shares on the rail add up to one. The two counts that sit outside are reported next to it
    rather than quietly folded into the denominator.
    """
    rows = session.execute(
        select(status, func.count().label("count"))
        .select_from(source)
        .where(*where)
        .group_by(status)
    ).all()

    counts: dict[str, int] = {stage.key: 0 for stage in stages}
    unclassified = 0
    unsupported = 0
    for value, count in rows:
        if value is None or str(value).strip() == "":
            unclassified += int(count)
            continue
        stage = stage_of(stages, stage_key(ladder, value))
        if stage is None:
            unsupported += int(count)
        else:
            counts[stage.key] += int(count)

    total = sum(counts.values())
    return {
        "stages": [
            {
                "key": stage.key,
                "label": stage.heading,
                "count": counts[stage.key],
                "share": counts[stage.key] / total if total else None,
            }
            for stage in stages
        ],
        "total": total,
        "unclassified_count": unclassified,
        "unsupported_count": unsupported,
    }


def status_page(
    session: Session,
    *,
    source: Any,
    where: list[Any],
    status_column: Any,
    ladder: str,
    stages: tuple[Stage, ...],
    status_key: str,
    columns: list[Any],
    order_by: list[Any],
    to_record: Callable[[Any, dict[str, TeamMapping]], dict[str, Any]],
    offset: int,
    limit: int,
    prepare: Callable[[list[Any]], None] | None = None,
) -> dict[str, Any]:
    """One page of the records that sit in one stage of a rail - the rows behind its number.

    The same population as the rail (``where`` is the page's own scope), narrowed to the stage's
    stored value, so the total here is exactly the count on the shape that was clicked. The page
    is a window of ``limit`` rows from ``offset``; ``total`` is the whole stage, which is what the
    pager needs to say "page 2 of 5".

    An unknown stage is a ``ValueError`` (the route answers 422): a stage the page does not draw
    has no number to reconcile with, and quietly returning nothing would read as an empty stage.
    """
    stage = stage_of(stages, status_key)
    if stage is None:
        raise ValueError(f"unknown status {status_key!r}")
    page = records_page(
        session,
        source=source,
        where=[*where, stage_clause(status_column, ladder, stage.key)],
        columns=columns,
        order_by=order_by,
        to_record=to_record,
        offset=offset,
        limit=limit,
        prepare=prepare,
    )
    return {"status_key": stage.key, "status_label": stage.heading, **page}


#: The group value that stands for "records with no assignment group" in a bar's query.
NO_GROUP = "none"


def group_clause(column: Any, group: str | None) -> list[Any]:
    """Narrow to one assignment group by identity, to the ungrouped (``none``), or not at all."""
    if not group:
        return []
    if group == NO_GROUP:
        return [column.is_(None)]
    return [column == group]


def records_page(
    session: Session,
    *,
    source: Any,
    where: list[Any],
    columns: list[Any],
    order_by: list[Any],
    to_record: Callable[[Any, dict[str, TeamMapping]], dict[str, Any]],
    offset: int,
    limit: int,
    prepare: Callable[[list[Any]], None] | None = None,
) -> dict[str, Any]:
    """One window of the rows a ``where`` selects, with the whole count the pager needs.

    ``total`` is computed from the very same ``where`` as the rows, so a bar and the list behind
    it cannot disagree about how many there are.
    """
    total = int(
        session.execute(select(func.count()).select_from(source).where(*where)).scalar_one()
    )
    rows = session.execute(
        select(*columns)
        .select_from(source)
        .where(*where)
        .order_by(*order_by)
        .offset(max(0, offset))
        .limit(bounded(limit))
    ).all()
    resolution = team_resolution(session)
    if prepare is not None:
        # One read for whatever the rows share (the names of their services), never one per row.
        prepare(list(rows))
    return {
        "total": total,
        "offset": max(0, offset),
        "limit": bounded(limit),
        "records": [to_record(row, resolution) for row in rows],
    }


def search_clauses(
    words: list[str],
    *,
    text_columns: list[Any],
    service_column: Any | None,
    group_column: Any,
    state_column: Any,
    ladder: str,
    stages: tuple[Stage, ...],
    extra: Callable[[str], list[Any]] | None = None,
) -> list[Any]:
    """One predicate per word typed: the record has that word somewhere a reader would look.

    The number, the title and the project (``text_columns``); the *name* of its business service
    or of its assignment group, which the record stores as an identity; or the words of the stage
    it is in - and, through ``extra``, whatever else the page's table shows (the SLA). Case does
    not matter, and a ``%`` or ``_`` typed is a character, not a wildcard.
    """
    clauses: list[Any] = []
    for word in words:
        pattern = like_pattern(word)
        options: list[Any] = [column.ilike(pattern, escape="\\") for column in text_columns]
        if service_column is not None:
            options.append(
                service_column.in_(
                    select(CmdbCiService.sys_id).where(
                        CmdbCiService.name.ilike(pattern, escape="\\")
                    )
                )
            )
        options.append(
            group_column.in_(
                select(SysUserGroup.sys_id).where(SysUserGroup.name.ilike(pattern, escape="\\"))
            )
        )
        options.extend(
            stage_clause(state_column, ladder, stage.key)
            for stage in stages
            if word.casefold() in stage.label.casefold()
        )
        if extra is not None:
            options.extend(extra(word))
        clauses.append(or_(*options))
    return clauses


def state_fields(
    *, stages: tuple[Stage, ...], ladder: str, table: str, state: object
) -> dict[str, Any]:
    """A record's status as a list shows it: its stage, or - when the ladder gives none - its words.

    A state the instance does not list is shown as its number, never guessed.
    """
    stage = stage_of(stages, stage_key(ladder, state))
    if stage is not None:
        return {"state_key": stage.key, "state_label": stage.label}
    label = servicenow_vocabulary.state_label(table, state)
    return {
        "state_key": None,
        "state_label": label or (None if state is None else str(state)),
    }


def team_averages(
    session: Session, *, source: Any, group: Any, measured: Any, where: list[Any]
) -> list[dict[str, Any]]:
    """The average of a measurement per assignment group, longest first.

    Only records that yielded a measurement contribute, and ``count`` says how many did: an
    average over two records is not drawn as if it were an average over forty.
    """
    rows = session.execute(
        select(group, func.avg(measured).label("average"), func.count(measured).label("count"))
        .select_from(source)
        .where(*where, measured.isnot(None))
        .group_by(group)
        .order_by(func.avg(measured).desc(), group)
    ).all()
    resolution = team_resolution(session)
    return [
        {
            **team_fields(row[0], resolution),
            "average_seconds": float(row.average),
            "count": int(row.count),
        }
        for row in rows
    ]


def measured_count(session: Session, *, source: Any, measured: Any, where: list[Any]) -> int:
    return int(
        session.execute(
            select(func.count(measured)).select_from(source).where(*where, measured.isnot(None))
        ).scalar_one()
    )


def population_count(session: Session, *, source: Any, where: list[Any]) -> int:
    return int(session.execute(select(func.count()).select_from(source).where(*where)).scalar_one())


__all__ = [
    "DEFAULT_RECORDS",
    "MAX_RECORDS",
    "bounded",
    "like_pattern",
    "measured_count",
    "non_negative_seconds",
    "population_count",
    "search_clauses",
    "search_words",
    "stage_counts",
    "state_fields",
    "status_page",
    "team_averages",
    "team_fields",
]
