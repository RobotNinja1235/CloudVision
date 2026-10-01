"""What the DCI API answers, computed from CloudVision's own tables.

Nothing here calls Grafana. The browser gets the accepted projection that the
ingestion run published, evaluated against *this* server's clock, so freshness
is decided in one place and a Phase 20 page left open for an hour turns grey on
its next refresh without knowing why.

**Current and historical are separate questions.** `topology` and `pair_detail`
describe the lines as they are now. `history` describes a range. Selecting a
chart range never turns the topology into a past snapshot.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, func, select, text
from sqlalchemy.orm import Session, aliased

from app.models.dci import DciLink, DciObservation, DciSite
from app.models.sync import SyncRun, SyncState
from app.schemas.time_range import TimeRange
from app.services.dci import contract, health, identity
from app.services.dci.ingest import RUN_TYPE
from app.services.dci.outages import Event, Outage, Sample, derive_outages

#: The longest range the history endpoint serves, and where it switches from
#: hourly to daily buckets - both in local calendar days (`within_local_days`).
#: Both keep a response bounded whatever is stored.
MAX_HISTORY_DAYS = 93
HOURLY_UP_TO = timedelta(days=3)

#: Below an hour the buckets get finer, because an hourly bucket over "the last
#: hour" is one or two bars and says nothing. The source is read every five
#: minutes, so five minutes is the finest bucket that can hold an observation; up
#: to three hours is at most 36 of them. Up to twelve hours the buckets are a
#: quarter of an hour - at most 48 - and beyond that hours, as before. These are
#: elapsed time, not calendar days: they are about how many bars fit, not about
#: which midnight a range crosses.
FIVE_MINUTES_UP_TO = timedelta(hours=3)
QUARTER_HOURS_UP_TO = timedelta(hours=12)
_MINUTE_BUCKET_SECONDS = {"five_minutes": 300, "fifteen_minutes": 900}
MAX_OUTAGES = 500
MAX_EVENTS = 50_000


class PairNotFound(LookupError):
    pass


class HistoryRangeTooLong(ValueError):
    pass


# --- shapes ------------------------------------------------------------------


@dataclass(frozen=True)
class LastAttempt:
    run_id: int
    status: str
    started_at: datetime
    finished_at: datetime | None
    error_kind: str | None


@dataclass(frozen=True)
class SourceStatus:
    name: str
    configured: bool
    #: When the accepted projection was read from the source.
    published_at: datetime | None
    published_run_id: int | None
    age_seconds: float | None
    freshness_threshold_seconds: int
    is_stale: bool
    last_attempt: LastAttempt | None
    expected_site_count: int
    site_count: int


@dataclass(frozen=True)
class Site:
    key: str
    display_name: str


@dataclass(frozen=True)
class FamilySummary:
    state: str
    line_count: int
    up: int
    down: int
    unknown: int


@dataclass(frozen=True)
class DownLine:
    """A line that is down now and the start of its current run of DOWN reports."""

    key: str
    display_name: str
    family: str
    since: datetime
    #: An earlier observation showed the line up, so the fall happened after it.
    since_confirmed: bool


@dataclass(frozen=True)
class PairSummary:
    id: str
    site_a: str
    site_b: str
    state: str
    reason: str
    line_count: int
    data_count: int
    oob_count: int
    families: dict[str, FamilySummary]
    newest_observed_at: datetime | None
    oldest_observed_at: datetime | None
    is_stale: bool
    #: The lines that are down now, DATA first. Not their history: a line that
    #: flaps is shown by when it last fell, and nothing before that is kept.
    down_lines: tuple[DownLine, ...] = ()
    #: Source-backed aggregate measurements. None of the configured source's
    #: fields is a measurement, so both are None - unavailable, never zero.
    throughput: None = None
    latency: None = None


@dataclass(frozen=True)
class LastChange:
    from_state: str
    to_state: str
    #: The change happened after this observation ...
    not_before: datetime
    #: ... and by this one.
    at: datetime


@dataclass(frozen=True)
class LineDetail:
    key: str
    display_name: str
    family: str
    state: str
    reported_state: str | None
    unknown_reason: str | None
    observed_at: datetime | None
    age_seconds: float | None
    is_stale: bool
    last_change: LastChange | None
    capacity: None = None
    throughput: None = None
    utilization: None = None
    latency: None = None


@dataclass(frozen=True)
class Topology:
    as_of: datetime
    source: SourceStatus
    sites: list[Site]
    pairs: list[PairSummary]
    available_metrics: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PairDetail:
    as_of: datetime
    source: SourceStatus
    pair: PairSummary
    lines: list[LineDetail]


@dataclass(frozen=True)
class Bucket:
    start: datetime
    end: datetime
    observations: int
    up: int
    down: int
    unknown: int
    lines_observed: int
    lines_down: int
    outage_starts: int


@dataclass(frozen=True)
class OutageRecord:
    link_key: str
    line: str
    family: str
    pair_id: str
    started_at: datetime | None
    start_not_before: datetime | None
    start_confirmed: bool
    started_before_range: bool
    last_down_observed_at: datetime
    recovered_at: datetime | None
    recovery_not_before: datetime | None
    recovery_confirmed: bool
    end: str
    evidence_gaps: int
    duration_seconds_at_least: float | None
    duration_seconds_at_most: float | None


@dataclass(frozen=True)
class History:
    range: TimeRange
    bucket: str
    pair_id: str | None
    series: list[Bucket]
    outages: list[OutageRecord]
    outages_truncated: bool
    available_metrics: list[str] = field(default_factory=list)
    unavailable_metrics: list[str] = field(default_factory=lambda: list(contract.METRIC_KEYS))


# --- source status -------------------------------------------------------------


def source_status(
    session: Session,
    *,
    now: datetime,
    freshness_seconds: int,
    expected_site_count: int,
    configured: bool,
) -> SourceStatus:
    state = session.scalars(
        select(SyncState).where(
            SyncState.source_name == contract.SOURCE_NAME,
            SyncState.source_table == contract.SOURCE_TABLE,
        )
    ).one_or_none()
    published_at = state.last_successful_watermark if state else None
    attempt = session.scalars(
        select(SyncRun)
        .where(SyncRun.source_name == contract.SOURCE_NAME, SyncRun.run_type == RUN_TYPE)
        .order_by(SyncRun.started_at.desc(), SyncRun.id.desc())
        .limit(1)
    ).one_or_none()
    site_count = session.scalar(
        select(func.count()).select_from(DciSite).where(DciSite.active.is_(True))
    )
    age = (now - published_at).total_seconds() if published_at else None
    return SourceStatus(
        name=contract.SOURCE_NAME,
        configured=configured,
        published_at=published_at,
        published_run_id=state.last_successful_run_id if state else None,
        age_seconds=age,
        freshness_threshold_seconds=freshness_seconds,
        is_stale=age is None or age > freshness_seconds,
        last_attempt=LastAttempt(
            run_id=attempt.id,
            status=attempt.status,
            started_at=attempt.started_at,
            finished_at=attempt.finished_at,
            error_kind=(attempt.extra or {}).get("error_kind"),
        )
        if attempt
        else None,
        expected_site_count=expected_site_count,
        site_count=int(site_count or 0),
    )


# --- current state -------------------------------------------------------------


@dataclass(frozen=True)
class _Line:
    id: int
    key: str
    display_name: str
    family: str
    site_a: str
    site_b: str
    line_state: health.LineState


def _current_lines(session: Session, *, now: datetime, freshness_seconds: int) -> list[_Line]:
    site_a = aliased(DciSite)
    site_b = aliased(DciSite)
    latest = (
        select(DciObservation.status, DciObservation.observed_at)
        .where(DciObservation.dci_link_id == DciLink.id)
        .order_by(DciObservation.observed_at.desc())
        .limit(1)
        .lateral()
    )
    rows = session.execute(
        select(
            DciLink.id,
            DciLink.link_key,
            DciLink.display_name,
            DciLink.link_type,
            DciLink.extra,
            site_a.site_key,
            site_b.site_key,
            latest.c.status,
            latest.c.observed_at,
        )
        .join(site_a, site_a.id == DciLink.site_a_id)
        .join(site_b, site_b.id == DciLink.site_b_id)
        .outerjoin(latest, text("true"))
        .where(DciLink.active.is_(True), site_a.active.is_(True), site_b.active.is_(True))
        .order_by(DciLink.link_key)
    ).all()
    lines: list[_Line] = []
    for link_id, key, name, link_type, extra, a, b, status, observed_at in rows:
        first, second = identity.canonical_pair(a, b)
        # `missing_runs` is written in the same transaction as the publication
        # marker, so within one snapshot it says exactly whether the latest
        # accepted inventory listed this circuit.
        listed = int((extra or {}).get("missing_runs", 0)) == 0
        lines.append(
            _Line(
                id=link_id,
                key=key,
                display_name=name or key,
                family=contract.STORED_TO_FAMILY[link_type],
                site_a=first,
                site_b=second,
                line_state=health.effective_line_state(
                    contract.STORED_TO_STATUS.get(status) if status else None,
                    observed_at,
                    now=now,
                    freshness_seconds=freshness_seconds,
                    listed=listed,
                ),
            )
        )
    return lines


_DOWN_RUNS = text(
    """
    SELECT l.id,
           lnd.last_not_down,
           (SELECT MIN(o.observed_at)
              FROM dci_observations o
             WHERE o.dci_link_id = l.id
               AND o.status = 'down'
               AND (lnd.last_not_down IS NULL OR o.observed_at > lnd.last_not_down)) AS since
      FROM dci_links l
      LEFT JOIN LATERAL (
            SELECT MAX(p.observed_at) AS last_not_down
              FROM dci_observations p
             WHERE p.dci_link_id = l.id AND p.status <> 'down'
      ) lnd ON true
     WHERE l.id IN :ids
    """
).bindparams(bindparam("ids", expanding=True))


def _down_runs(session: Session, link_ids: list[int]) -> dict[int, tuple[datetime, bool]]:
    """For each line that is down: when its current run of DOWN reports began.

    One query for however many lines are down, and cheap by construction - two
    index probes per line on ``(dci_link_id, observed_at)`` - because it asks only
    about the lines that are down *now*, which are rare. It reads the latest
    non-DOWN observation and takes the first DOWN one after it, so a line that
    flapped ten times shows only the last fall; the ten before it are history,
    and the history section is where history lives.
    """
    if not link_ids:
        return {}
    rows = session.execute(_DOWN_RUNS, {"ids": link_ids}).all()
    return {
        link_id: (since, last_not_down is not None)
        for link_id, last_not_down, since in rows
        if since is not None
    }


def _summarise(
    site_a: str,
    site_b: str,
    lines: list[_Line],
    runs: dict[int, tuple[datetime, bool]] | None = None,
) -> PairSummary:
    families: dict[str, FamilySummary] = {}
    for family in contract.FAMILIES:
        states = [line.line_state.state for line in lines if line.family == family]
        families[family] = FamilySummary(
            state=health.family_state(states),
            line_count=len(states),
            up=states.count(contract.STATUS_UP),
            down=states.count(contract.STATUS_DOWN),
            unknown=states.count(contract.STATUS_UNKNOWN),
        )
    state, reason = health.pair_state(
        families[contract.FAMILY_DATA].state, families[contract.FAMILY_OOB].state
    )
    observed = [line.line_state.observed_at for line in lines if line.line_state.observed_at]
    order = {family: index for index, family in enumerate(contract.FAMILIES)}
    down_lines = tuple(
        DownLine(
            key=line.key,
            display_name=line.display_name,
            family=line.family,
            since=runs[line.id][0],
            since_confirmed=runs[line.id][1],
        )
        for line in sorted(lines, key=lambda item: (order[item.family], item.display_name))
        if line.line_state.state == contract.STATUS_DOWN and runs and line.id in runs
    )
    return PairSummary(
        id=identity.pair_id(site_a, site_b),
        site_a=site_a,
        site_b=site_b,
        state=state,
        reason=reason,
        line_count=len(lines),
        data_count=families[contract.FAMILY_DATA].line_count,
        oob_count=families[contract.FAMILY_OOB].line_count,
        families=families,
        newest_observed_at=max(observed) if observed else None,
        oldest_observed_at=min(observed) if observed else None,
        is_stale=any(line.line_state.is_stale for line in lines),
        down_lines=down_lines,
    )


def _grouped(lines: list[_Line]) -> dict[tuple[str, str], list[_Line]]:
    grouped: dict[tuple[str, str], list[_Line]] = defaultdict(list)
    for line in lines:
        grouped[(line.site_a, line.site_b)].append(line)
    return grouped


def topology(
    session: Session,
    *,
    now: datetime,
    freshness_seconds: int,
    expected_site_count: int,
    configured: bool,
) -> Topology:
    status = source_status(
        session,
        now=now,
        freshness_seconds=freshness_seconds,
        expected_site_count=expected_site_count,
        configured=configured,
    )
    sites = [
        Site(key=site.site_key, display_name=site.display_name)
        for site in session.scalars(
            select(DciSite).where(DciSite.active.is_(True)).order_by(DciSite.site_key)
        )
    ]
    lines = _current_lines(session, now=now, freshness_seconds=freshness_seconds)
    runs = _down_runs(
        session, [line.id for line in lines if line.line_state.state == contract.STATUS_DOWN]
    )
    # A pair exists because it has at least one active circuit. There is no
    # other way for one to appear: four sites do not make six pairs.
    pairs = [_summarise(a, b, members, runs) for (a, b), members in sorted(_grouped(lines).items())]
    return Topology(as_of=now, source=status, sites=sites, pairs=pairs)


def pair_detail(
    session: Session,
    pair: str,
    *,
    now: datetime,
    freshness_seconds: int,
    expected_site_count: int,
    configured: bool,
) -> PairDetail:
    lines = _current_lines(session, now=now, freshness_seconds=freshness_seconds)
    members = [line for line in lines if identity.pair_id(line.site_a, line.site_b) == pair]
    if not members:
        raise PairNotFound(pair)
    changes = _last_changes(session, [line.id for line in members])
    status = source_status(
        session,
        now=now,
        freshness_seconds=freshness_seconds,
        expected_site_count=expected_site_count,
        configured=configured,
    )
    runs = _down_runs(
        session, [line.id for line in members if line.line_state.state == contract.STATUS_DOWN]
    )
    summary = _summarise(members[0].site_a, members[0].site_b, members, runs)
    order = {family: index for index, family in enumerate(contract.FAMILIES)}
    details = [
        LineDetail(
            key=line.key,
            display_name=line.display_name,
            family=line.family,
            state=line.line_state.state,
            reported_state=line.line_state.reported,
            unknown_reason=line.line_state.unknown_reason,
            observed_at=line.line_state.observed_at,
            age_seconds=line.line_state.age_seconds,
            is_stale=line.line_state.is_stale,
            last_change=changes.get(line.id),
        )
        for line in sorted(members, key=lambda item: (order[item.family], item.display_name))
    ]
    return PairDetail(as_of=now, source=status, pair=summary, lines=details)


_LAST_CHANGES = text(
    """
    WITH ordered AS (
        SELECT dci_link_id, observed_at, status,
               LAG(status) OVER w AS prev_status,
               LAG(observed_at) OVER w AS prev_observed_at
        FROM dci_observations
        WHERE dci_link_id IN :ids
        WINDOW w AS (PARTITION BY dci_link_id ORDER BY observed_at)
    )
    SELECT DISTINCT ON (dci_link_id)
           dci_link_id, observed_at, status, prev_status, prev_observed_at
    FROM ordered
    WHERE prev_status IS NOT NULL AND prev_status <> status
    ORDER BY dci_link_id, observed_at DESC
    """
).bindparams(bindparam("ids", expanding=True))


def _last_changes(session: Session, link_ids: list[int]) -> dict[int, LastChange]:
    rows = session.execute(_LAST_CHANGES, {"ids": link_ids}).all()
    return {
        link_id: LastChange(
            from_state=contract.STORED_TO_STATUS[prev_status],
            to_state=contract.STORED_TO_STATUS[status],
            not_before=prev_observed_at,
            at=observed_at,
        )
        for link_id, observed_at, status, prev_status, prev_observed_at in rows
    }


# --- history -------------------------------------------------------------------


@dataclass(frozen=True)
class _ScopedLink:
    id: int
    key: str
    line: str
    family: str
    pair_id: str


def _scoped_links(session: Session, pair: str | None) -> list[_ScopedLink]:
    """Every circuit - active or not - in scope. History includes lines that
    existed in the range and have since been decommissioned."""
    site_a = aliased(DciSite)
    site_b = aliased(DciSite)
    rows = session.execute(
        select(
            DciLink.id,
            DciLink.link_key,
            DciLink.display_name,
            DciLink.link_type,
            site_a.site_key,
            site_b.site_key,
        )
        .join(site_a, site_a.id == DciLink.site_a_id)
        .join(site_b, site_b.id == DciLink.site_b_id)
    ).all()
    scoped = [
        _ScopedLink(
            id=link_id,
            key=key,
            line=name or key,
            family=contract.STORED_TO_FAMILY[link_type],
            pair_id=identity.pair_id(a, b),
        )
        for link_id, key, name, link_type, a, b in rows
    ]
    if pair is None:
        return scoped
    return [link for link in scoped if link.pair_id == pair]


def _bucket_starts(time_range: TimeRange, bucket: str) -> list[datetime]:
    """Bucket boundaries covering the range, plus the one after the last.

    Hourly buckets are UTC hours - the application zone's offsets are whole
    hours, and a UTC hour never repeats across a clock change the way a local
    one does. Daily buckets are the application zone's midnights, so a day is
    23 or 25 hours across a change, as it really was.
    """
    start, end = time_range.start_utc, time_range.end_utc
    if bucket in _MINUTE_BUCKET_SECONDS:
        # Buckets of a few minutes are aligned to the epoch, so they are the same
        # instants whatever the zone and never straddle an hour.
        step = _MINUTE_BUCKET_SECONDS[bucket]
        epoch = int(start.timestamp())
        current = datetime.fromtimestamp(epoch - epoch % step, tz=UTC)
        edges = []
        while current < end:
            edges.append(current)
            current += timedelta(seconds=step)
        return [*edges, current]
    if bucket == "hour":
        current = start.replace(minute=0, second=0, microsecond=0)
        edges = []
        while current < end:
            edges.append(current)
            current += timedelta(hours=1)
        return [*edges, current]
    zone = ZoneInfo(time_range.timezone)
    day: date = start.astimezone(zone).date()
    edges = []
    while True:
        edge = datetime.combine(day, time(0), tzinfo=zone).astimezone(UTC)
        edges.append(edge)
        if edge >= end:
            return edges
        day += timedelta(days=1)


def within_local_days(time_range: TimeRange, days: int) -> bool:
    """Whether the range spans at most `days` **local calendar days**.

    Measured on the range's own wall clock, not in elapsed hours. The shared
    presets are built from local midnights, so "the last three months" can be
    93 local days that are 93 days and one hour long when they cross the autumn
    clock change - and must not be refused for that hour. Across the spring
    change the same days are an hour shorter, which was never a problem.
    """
    zone = ZoneInfo(time_range.timezone)
    start = time_range.start_utc.astimezone(zone).replace(tzinfo=None)
    end = time_range.end_utc.astimezone(zone).replace(tzinfo=None)
    return end - start <= timedelta(days=days)


def history(
    session: Session,
    time_range: TimeRange,
    *,
    pair: str | None,
    freshness_seconds: int,
) -> History:
    if not within_local_days(time_range, MAX_HISTORY_DAYS):
        raise HistoryRangeTooLong(
            f"the history range may be at most {MAX_HISTORY_DAYS} days in {time_range.timezone}"
        )
    links = _scoped_links(session, pair)
    if pair is not None and not links:
        raise PairNotFound(pair)
    span = time_range.end_utc - time_range.start_utc
    if span <= FIVE_MINUTES_UP_TO:
        bucket = "five_minutes"
    elif span <= QUARTER_HOURS_UP_TO:
        bucket = "fifteen_minutes"
    elif within_local_days(time_range, HOURLY_UP_TO.days):
        bucket = "hour"
    else:
        bucket = "day"
    edges = _bucket_starts(time_range, bucket)
    ids = [link.id for link in links]

    counted: dict[datetime, dict[str, int]] = {}
    if ids:
        params: dict[str, Any] = {
            "ids": ids,
            "lookback": time_range.start_utc - timedelta(seconds=freshness_seconds),
            "start": time_range.start_utc,
            "end": time_range.end_utc,
        }
        if bucket in _MINUTE_BUCKET_SECONDS:
            statement = _MINUTE_COUNTS
            params["step"] = _MINUTE_BUCKET_SECONDS[bucket]
        elif bucket == "hour":
            statement = _HOURLY_COUNTS
        else:
            statement = _DAILY_COUNTS
            params["zone"] = time_range.timezone
        rows = session.execute(statement, params).all()
        for start, up, down, unknown, observed, lines_down, starts in rows:
            counted[start.astimezone(UTC)] = {
                "up": up,
                "down": down,
                "unknown": unknown,
                "lines_observed": observed,
                "lines_down": lines_down,
                "outage_starts": starts,
            }

    outages, truncated = _outages(session, links, time_range, freshness_seconds=freshness_seconds)

    series = []
    for left, right in zip(edges, edges[1:], strict=False):
        values = counted.get(left, {})
        up, down, unknown = values.get("up", 0), values.get("down", 0), values.get("unknown", 0)
        series.append(
            Bucket(
                start=max(left, time_range.start_utc),
                end=min(right, time_range.end_utc),
                observations=up + down + unknown,
                up=up,
                down=down,
                unknown=unknown,
                lines_observed=values.get("lines_observed", 0),
                lines_down=values.get("lines_down", 0),
                outage_starts=values.get("outage_starts", 0),
            )
        )
    return History(
        range=time_range,
        bucket=bucket,
        pair_id=pair,
        series=series,
        outages=outages,
        outages_truncated=truncated,
    )


#: Per bucket: samples by status, lines seen, lines down, and outage starts.
#:
#: Outage starts are counted here, from every observation in range, rather than
#: from the outage objects - which are capped for the response. A chart total
#: must not shrink because the detail list was truncated.
#:
#: The definition is the walker's in `outages`, stated in SQL: an outage starts
#: at a DOWN sample whose predecessor - within one freshness threshold,
#: including the carried-in sample before the range - was not DOWN. A DOWN after
#: a DOWN, gap or not, is the same outage.
_COUNTS = """
    WITH windowed AS (
        SELECT dci_link_id, observed_at, status,
               LAG(status) OVER (PARTITION BY dci_link_id ORDER BY observed_at) AS prev_status
        FROM dci_observations
        WHERE dci_link_id IN :ids AND observed_at >= :lookback AND observed_at < :end
    )
    SELECT {bucket} AS bucket,
           count(*) FILTER (WHERE status = 'up'),
           count(*) FILTER (WHERE status = 'down'),
           count(*) FILTER (WHERE status = 'unknown'),
           count(DISTINCT dci_link_id),
           count(DISTINCT dci_link_id) FILTER (WHERE status = 'down'),
           count(*) FILTER (WHERE status = 'down' AND prev_status IS DISTINCT FROM 'down')
    FROM windowed
    WHERE observed_at >= :start
    GROUP BY 1
"""
_HOURLY_COUNTS = text(
    _COUNTS.format(bucket="date_trunc('hour', observed_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'")
).bindparams(bindparam("ids", expanding=True))
_MINUTE_COUNTS = text(
    _COUNTS.format(bucket="to_timestamp(floor(extract(epoch FROM observed_at) / :step) * :step)")
).bindparams(bindparam("ids", expanding=True))
_DAILY_COUNTS = text(
    _COUNTS.format(bucket="date_trunc('day', observed_at AT TIME ZONE :zone) AT TIME ZONE :zone")
).bindparams(bindparam("ids", expanding=True))

#: The events of each line's history inside the range: every change of status,
#: every observation after a gap, and the last observation in range. The window
#: reaches back one freshness threshold so the first in-range observation knows
#: what came immediately before it; anything older than that is a gap, which is
#: what it is.
_EVENTS = text(
    """
    WITH windowed AS (
        SELECT dci_link_id, observed_at, status,
               LAG(status) OVER w AS prev_status,
               LAG(observed_at) OVER w AS prev_observed_at
        FROM dci_observations
        WHERE dci_link_id IN :ids AND observed_at >= :lookback AND observed_at < :end
        WINDOW w AS (PARTITION BY dci_link_id ORDER BY observed_at)
    ), in_range AS (
        SELECT *,
               ROW_NUMBER() OVER (PARTITION BY dci_link_id ORDER BY observed_at DESC) AS rn_last
        FROM windowed
        WHERE observed_at >= :start
    )
    SELECT dci_link_id, observed_at, status, prev_status, prev_observed_at
    FROM in_range
    WHERE rn_last = 1
       OR prev_status IS NULL OR prev_status <> status
       OR observed_at - prev_observed_at > make_interval(secs => :gap)
    ORDER BY dci_link_id, observed_at
    LIMIT :cap
    """
).bindparams(bindparam("ids", expanding=True))

#: Each line's last sample before the range, if it is recent enough - within one
#: freshness threshold - to still describe the range's first instant.
_CARRIED_IN = text(
    """
    SELECT DISTINCT ON (dci_link_id) dci_link_id, observed_at, status
    FROM dci_observations
    WHERE dci_link_id IN :ids AND observed_at >= :lookback AND observed_at < :start
    ORDER BY dci_link_id, observed_at DESC
    """
).bindparams(bindparam("ids", expanding=True))


def _outages(
    session: Session,
    links: list[_ScopedLink],
    time_range: TimeRange,
    *,
    freshness_seconds: int,
) -> tuple[list[OutageRecord], bool]:
    """Every outage overlapping the range, and whether the list is incomplete.

    Incomplete means either more outages than `MAX_OUTAGES`, or more history
    events than `MAX_EVENTS`. In the second case the lines whose events were
    not read in full are left out entirely rather than derived from part of
    their history - a partial history produces outages that did not happen.
    The per-bucket outage counts do not depend on either cap.
    """
    if not links:
        return [], False
    ids = [link.id for link in links]
    lookback = time_range.start_utc - timedelta(seconds=freshness_seconds)
    rows = session.execute(
        _EVENTS,
        {
            "ids": ids,
            "lookback": lookback,
            "start": time_range.start_utc,
            "end": time_range.end_utc,
            "gap": freshness_seconds,
            "cap": MAX_EVENTS + 1,
        },
    ).all()
    truncated = len(rows) > MAX_EVENTS
    # Rows are ordered by line; the line being read when the cap hit - and every
    # line after it - was not read in full.
    complete_below = rows[MAX_EVENTS][0] if truncated else None
    events: dict[int, list[Event]] = defaultdict(list)
    for link_id, observed_at, status, prev_status, prev_observed_at in rows[:MAX_EVENTS]:
        events[link_id].append(
            Event(
                observed_at=observed_at,
                status=contract.STORED_TO_STATUS[status],
                prev_observed_at=prev_observed_at,
                prev_status=contract.STORED_TO_STATUS[prev_status] if prev_status else None,
            )
        )
    carried = {
        link_id: Sample(observed_at=observed_at, status=contract.STORED_TO_STATUS[status])
        for link_id, observed_at, status in session.execute(
            _CARRIED_IN, {"ids": ids, "lookback": lookback, "start": time_range.start_utc}
        ).all()
    }

    records: list[OutageRecord] = []
    for link in links:
        if complete_below is not None and link.id >= complete_below:
            continue
        if link.id not in events and link.id not in carried:
            continue
        for outage in derive_outages(
            events.get(link.id, []),
            gap_seconds=freshness_seconds,
            range_start=time_range.start_utc,
            range_end=time_range.end_utc,
            carried_in=carried.get(link.id),
        ):
            records.append(_record(link, outage))
    records.sort(key=lambda item: (item.started_at or time_range.start_utc, item.link_key))
    if len(records) > MAX_OUTAGES:
        return records[:MAX_OUTAGES], True
    return records, truncated


def _record(link: _ScopedLink, outage: Outage) -> OutageRecord:
    bounds = outage.duration_bounds_seconds
    return OutageRecord(
        link_key=link.key,
        line=link.line,
        family=link.family,
        pair_id=link.pair_id,
        started_at=outage.started_at,
        start_not_before=outage.start_not_before,
        start_confirmed=outage.start_confirmed,
        started_before_range=outage.started_before_range,
        last_down_observed_at=outage.last_down_observed_at,
        recovered_at=outage.recovered_at,
        recovery_not_before=outage.recovery_not_before,
        recovery_confirmed=outage.recovery_confirmed,
        end=outage.end,
        evidence_gaps=outage.evidence_gaps,
        duration_seconds_at_least=bounds[0] if bounds else None,
        duration_seconds_at_most=bounds[1] if bounds else None,
    )


__all__ = [
    "FIVE_MINUTES_UP_TO",
    "HOURLY_UP_TO",
    "MAX_HISTORY_DAYS",
    "QUARTER_HOURS_UP_TO",
    "Bucket",
    "FamilySummary",
    "History",
    "HistoryRangeTooLong",
    "LastAttempt",
    "LastChange",
    "LineDetail",
    "OutageRecord",
    "PairDetail",
    "PairNotFound",
    "PairSummary",
    "Site",
    "SourceStatus",
    "Topology",
    "history",
    "pair_detail",
    "source_status",
    "topology",
    "within_local_days",
]
