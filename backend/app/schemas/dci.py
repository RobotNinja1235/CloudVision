"""DCI API response models (Phase 19).

Built from the read service's dataclasses (``from_attributes``), so the domain
shape is defined once. Enumerations are closed ``Literal``s: a consumer never
has to parse a label to learn a state.

Measurements are typed ``None``. The configured Grafana source reports no
capacity, throughput, utilisation or latency, and the contract says so in its
type rather than in a comment - a zero here would be a claim.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

LineState = Literal["UP", "DOWN", "UNKNOWN"]
Family = Literal["DATA", "OOB"]
FamilyState = Literal["UP", "DOWN", "PARTIAL", "AT_RISK", "UNKNOWN", "ABSENT"]
PairState = Literal["HEALTHY", "PARTIAL", "AT_RISK", "CRITICAL", "UNKNOWN"]
PairReason = Literal[
    "data_family_down",
    "oob_family_down",
    "all_families_down",
    "data_family_last_line",
    "oob_family_last_line",
    "all_families_last_line",
    "family_unresolved",
    "family_partial",
    "all_lines_up",
]
UnknownReason = Literal["no_observation", "stale", "reported_unknown", "missing_from_inventory"]
OutageEnd = Literal["recovered", "evidence_lost", "down_at_range_end"]


class _Model(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LastAttemptModel(_Model):
    run_id: int
    status: Literal["running", "succeeded", "failed", "partial"]
    started_at: datetime
    finished_at: datetime | None
    error_kind: str | None


class SourceStatusModel(_Model):
    name: str
    configured: bool
    published_at: datetime | None
    published_run_id: int | None
    age_seconds: float | None
    freshness_threshold_seconds: int
    is_stale: bool
    last_attempt: LastAttemptModel | None
    expected_site_count: int
    site_count: int


class SiteModel(_Model):
    key: str
    display_name: str


class FamilySummaryModel(_Model):
    state: FamilyState
    line_count: int
    up: int
    down: int
    unknown: int


class DownLineModel(_Model):
    """A line that is down now, and since when.

    ``since`` is the first observation of the line's *current* run of DOWN
    reports - after any number of earlier flaps, which are deliberately not
    kept here. ``since_confirmed`` says whether an earlier observation showed the
    line up: when it did, the fall happened between the two; when it did not,
    ``since`` is only the first time anyone saw the line, and the page says so.
    """

    key: str
    display_name: str
    family: Family
    since: datetime
    since_confirmed: bool


class PairSummaryModel(_Model):
    id: str
    site_a: str
    site_b: str
    state: PairState
    reason: PairReason
    line_count: int
    data_count: int
    oob_count: int
    families: dict[Family, FamilySummaryModel]
    #: The lines that are down now, DATA first, each by name. Empty when none is.
    down_lines: list[DownLineModel]
    newest_observed_at: datetime | None
    oldest_observed_at: datetime | None
    is_stale: bool
    throughput: None = None
    latency: None = None


class TopologyResponse(_Model):
    as_of: datetime
    source: SourceStatusModel
    sites: list[SiteModel]
    pairs: list[PairSummaryModel]
    available_metrics: list[str]


class LastChangeModel(_Model):
    from_state: LineState
    to_state: LineState
    not_before: datetime
    at: datetime


class LineDetailModel(_Model):
    key: str
    display_name: str
    family: Family
    state: LineState
    reported_state: LineState | None
    unknown_reason: UnknownReason | None
    observed_at: datetime | None
    age_seconds: float | None
    is_stale: bool
    last_change: LastChangeModel | None
    capacity: None = None
    throughput: None = None
    utilization: None = None
    latency: None = None


class PairDetailResponse(_Model):
    as_of: datetime
    source: SourceStatusModel
    pair: PairSummaryModel
    lines: list[LineDetailModel]


class HistoryRangeModel(_Model):
    start: datetime
    end: datetime
    timezone: str


class BucketModel(_Model):
    start: datetime
    end: datetime
    observations: int
    up: int
    down: int
    unknown: int
    lines_observed: int
    lines_down: int
    #: Counted from every observation, independently of the outage list below -
    #: complete even when that list is truncated.
    outage_starts: int


class OutageModel(_Model):
    link_key: str
    line: str
    family: Family
    pair_id: str
    started_at: datetime | None
    start_not_before: datetime | None
    start_confirmed: bool
    started_before_range: bool
    last_down_observed_at: datetime
    recovered_at: datetime | None
    recovery_not_before: datetime | None
    recovery_confirmed: bool
    end: OutageEnd
    evidence_gaps: int
    duration_seconds_at_least: float | None
    duration_seconds_at_most: float | None


class HistoryResponse(_Model):
    range: HistoryRangeModel
    #: The size of each point in `series`: five minutes up to three hours, a
    #: quarter of an hour up to twelve, an hour up to three days, then a day.
    bucket: Literal["five_minutes", "fifteen_minutes", "hour", "day"]
    pair_id: str | None
    series: list[BucketModel]
    outages: list[OutageModel]
    #: The outage list is incomplete: more outages than the response carries,
    #: or more history than one request reads. The bucket counts are not.
    outages_truncated: bool
    available_metrics: list[str]
    unavailable_metrics: list[str]


__all__ = [
    "BucketModel",
    "HistoryResponse",
    "LineDetailModel",
    "OutageModel",
    "PairDetailResponse",
    "PairSummaryModel",
    "SourceStatusModel",
    "TopologyResponse",
]
