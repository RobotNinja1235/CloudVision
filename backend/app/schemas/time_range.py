"""The one time-range contract every dashboard endpoint will reuse.

Phase 12 owns the shape; Phases 13 onward consume it. Defining it once is the
point: if each dashboard parsed its own query parameters, "last week" would
mean something slightly different on each page and every one of them would
look correct in isolation.

Three rules this module enforces rather than documents.

**Half-open, always.** ``from <= t < to``. The frontend normalises to it, this
validates it, and :meth:`TimeRange.applies_to` builds the SQL with it. A record
on a boundary belongs to exactly one window, so adjacent ranges tile instead of
double-counting.

**Timezone-aware only.** A naive timestamp is not a moment in time; it is a
moment in some timezone nobody wrote down. Accepting one would mean guessing,
and the guess would be the server's zone - which is the one zone that has
nothing to do with the question.

**The zone travels with the range.** The boundaries were computed in a
particular IANA zone, and recording which one is what lets a reader tell what
"yesterday" meant without reconstructing it.

Nothing here needs a migration: it is a query contract, not stored state.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, Query
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator


class TimeRange(BaseModel):
    """A validated, timezone-aware, half-open window."""

    start: datetime = Field(description="Inclusive lower bound")
    end: datetime = Field(description="Exclusive upper bound")
    timezone: str = Field(description="IANA zone the boundaries were computed in")

    @field_validator("start", "end")
    @classmethod
    def _must_be_aware(cls, value: datetime) -> datetime:
        """Reject a naive timestamp rather than assume a zone for it.

        There is no correct default here. Assuming UTC silently shifts every
        boundary for a user in Jerusalem by two or three hours; assuming the
        server's zone makes the same query mean different things on different
        machines.
        """
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamps must carry a timezone offset")
        return value

    @field_validator("timezone")
    @classmethod
    def _must_be_known_zone(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("a timezone is required")
        try:
            ZoneInfo(cleaned)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone: {cleaned!r}") from exc
        return cleaned

    @model_validator(mode="after")
    def _must_be_ordered(self) -> TimeRange:
        """An empty or reversed window is a mistake, not a query.

        Equality is rejected too: under half-open semantics ``from == to``
        selects nothing at all, and a dashboard rendering an empty chart is a
        worse outcome than an error naming the reason.
        """
        if self.start >= self.end:
            raise ValueError("'from' must be strictly before 'to'")
        return self

    @property
    def start_utc(self) -> datetime:
        """The lower bound in UTC, for comparison against stored timestamps."""
        return self.start.astimezone(UTC)

    @property
    def end_utc(self) -> datetime:
        """The upper bound in UTC. Still exclusive."""
        return self.end.astimezone(UTC)

    def applies_to(self, column: Any) -> list[Any]:
        """The SQL predicates for this window over one timestamp column.

        Returned as a list so a caller composes them into its own query. The
        half-open bracket lives here rather than at each call site, which is
        what keeps one dashboard from writing ``<=`` and quietly counting a
        boundary record twice.
        """
        return [column >= self.start_utc, column < self.end_utc]

    def as_dict(self) -> dict[str, str]:
        return {
            "from": self.start.isoformat(),
            "to": self.end.isoformat(),
            "timezone": self.timezone,
        }


def time_range_query(
    start: Annotated[
        datetime,
        Query(alias="from", description="Inclusive ISO-8601 lower bound, with an offset"),
    ],
    end: Annotated[
        datetime,
        Query(alias="to", description="Exclusive ISO-8601 upper bound, with an offset"),
    ],
    timezone: Annotated[str, Query(description="IANA zone the boundaries were computed in")],
) -> TimeRange:
    """FastAPI dependency yielding a validated range.

    Future dashboard endpoints take ``TimeRangeDep`` and receive something
    already checked, rather than three loose query parameters each of them
    re-interprets.

    The model's own errors are re-raised as request-validation errors. Built
    directly, a ``ValidationError`` here is an exception inside a handler
    rather than a rejected request, and the caller gets a 500 for what is
    plainly a bad query - a reversed range would look like a server fault.
    Re-raising puts it on FastAPI's normal 422 path, with the same body shape
    as every other invalid parameter in the API.

    ``include_input=False`` is not optional here. ``errors()`` echoes the
    rejected value verbatim by default, which is a repository-wide rule the
    Phase 01 gateway work established - and it applies just as well to a query
    parameter: reflecting arbitrary caller input back in an error body is a
    habit worth not having. The messages alone say what was wrong.
    """
    try:
        return TimeRange(start=start, end=end, timezone=timezone)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors(include_input=False)) from exc


TimeRangeDep = Annotated[TimeRange, Depends(time_range_query)]


class OpenWindow(BaseModel):
    """A window either end of which may be missing: since, until, both or neither.

    The optional counterpart of :class:`TimeRange`, for a filter a reader may
    leave open - each of the Big Project's two sections takes one. It keeps every
    rule that makes the shared contract trustworthy: an end that is given is a
    timezone-aware instant, the bracket is half-open (``start <= t < end``), and
    a window with both ends must be ordered. It drops only the rule that both
    ends exist, because "since the first of September" is a question with no
    upper bound, and inventing one would answer a different question.

    There is no ``timezone`` field. The zone only ever mattered for turning a
    calendar day into an instant, which the caller has already done; two instants
    with offsets are the whole of what a query needs.
    """

    start: datetime | None = Field(default=None, description="Inclusive lower bound, when given")
    end: datetime | None = Field(default=None, description="Exclusive upper bound, when given")

    @field_validator("start", "end")
    @classmethod
    def _must_be_aware(cls, value: datetime | None) -> datetime | None:
        """Reject a naive timestamp for the reason :class:`TimeRange` does."""
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamps must carry a timezone offset")
        return value

    @model_validator(mode="after")
    def _must_be_ordered(self) -> OpenWindow:
        """An empty or reversed window is a mistake, not a query."""
        if self.start is not None and self.end is not None and self.start >= self.end:
            raise ValueError("'from' must be strictly before 'to'")
        return self

    @property
    def active(self) -> bool:
        """Whether either end is given - that is, whether this narrows anything."""
        return self.start is not None or self.end is not None

    @property
    def start_utc(self) -> datetime | None:
        """The lower bound in UTC, for comparison against stored timestamps."""
        return self.start.astimezone(UTC) if self.start is not None else None

    @property
    def end_utc(self) -> datetime | None:
        """The upper bound in UTC. Still exclusive."""
        return self.end.astimezone(UTC) if self.end is not None else None

    def applies_to(self, column: Any) -> list[Any]:
        """The SQL predicates for the ends that are given, over one column.

        Empty when neither is, so a caller composes the result into its own
        query without a branch. The half-open bracket lives here, as it does on
        :class:`TimeRange`.
        """
        predicates: list[Any] = []
        if self.start_utc is not None:
            predicates.append(column >= self.start_utc)
        if self.end_utc is not None:
            predicates.append(column < self.end_utc)
        return predicates


def open_window_query(
    start: Annotated[
        datetime | None,
        Query(alias="from", description="Inclusive ISO-8601 lower bound, with an offset"),
    ] = None,
    end: Annotated[
        datetime | None,
        Query(alias="to", description="Exclusive ISO-8601 upper bound, with an offset"),
    ] = None,
) -> OpenWindow:
    """FastAPI dependency yielding a validated, possibly open-ended window.

    Absent parameters are an open window, which is the ordinary "no date filter".
    Errors take the same path as :func:`time_range_query`'s - re-raised as
    request-validation errors, with the rejected value left out of the body - so
    a reversed window is a 422 and not a 500.
    """
    try:
        return OpenWindow(start=start, end=end)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors(include_input=False)) from exc


OpenWindowDep = Annotated[OpenWindow, Depends(open_window_query)]

__all__ = [
    "OpenWindow",
    "OpenWindowDep",
    "TimeRange",
    "TimeRangeDep",
    "open_window_query",
    "time_range_query",
]
