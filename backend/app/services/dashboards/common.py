"""The small pieces every dashboard's queries are made of.

Counting, averaging and ranking happen in PostgreSQL and nowhere else; what lives here is the
shape of the statements, so the three pages cannot each write their own slightly different
version of "average duration by team".
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.services.analytics.common import TeamMapping, resolve_team, team_resolution
from app.services.dashboards.vocabulary import Stage, stage_of

#: Upper bound on a records table, whatever a caller asks for. These are lists that give an
#: aggregate a path back to its rows, not an export.
MAX_RECORDS = 50
DEFAULT_RECORDS = 5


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


def stage_counts(
    session: Session,
    *,
    source: Any,
    status: Any,
    where: list[Any],
    stages: tuple[Stage, ...],
) -> dict[str, Any]:
    """The population by stage, with what sits in none of them kept apart.

    One grouped read of the stored status; folding values into stages is done on the handful of
    buckets that come back, not on rows. A record with no status is **unclassified** and one with
    a value the page does not know is **unsupported** - both counted, neither dropped, so the
    rail and the population always reconcile.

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
        cleaned = value.strip() if isinstance(value, str) else None
        if not cleaned:
            unclassified += int(count)
            continue
        stage = stage_of(stages, value)
        if stage is None:
            unsupported += int(count)
        else:
            counts[stage.key] += int(count)

    total = sum(counts.values())
    return {
        "stages": [
            {
                "key": stage.key,
                "label": stage.label,
                "count": counts[stage.key],
                "share": counts[stage.key] / total if total else None,
            }
            for stage in stages
        ],
        "total": total,
        "unclassified_count": unclassified,
        "unsupported_count": unsupported,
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
    "measured_count",
    "non_negative_seconds",
    "population_count",
    "stage_counts",
    "team_averages",
    "team_fields",
]
