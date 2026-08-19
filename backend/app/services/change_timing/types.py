"""Typed inputs and outputs of the timing projection.

Kept free of SQLAlchemy so the formulas can be exercised as plain values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

#: Reason codes attached to a result when the source data is self-inconsistent
#: or out of representable range. These are logged as stable identifiers - never
#: alongside a description, implementation plan or other free text.
REASON_ACTUAL_END_BEFORE_START = "actual_end_before_actual_start"
REASON_PLANNED_END_NOT_AFTER_START = "planned_end_not_after_planned_start"
REASON_PERCENT_OUT_OF_RANGE = "percent_exceeds_column_precision"


@dataclass(frozen=True)
class ObservedTransition:
    """One row of ``change_state_history``, reduced to what timing needs.

    ``source_sys_updated_on`` is the business time of the transition.
    ``row_id`` exists only as a deterministic tie-breaker when two
    transitions share a source timestamp.
    """

    new_state: int
    source_sys_updated_on: datetime
    row_id: int = 0


@dataclass(frozen=True)
class ChangeTimingInput:
    """Everything the projection is allowed to look at for one change.

    Deliberately narrow. ``calendar_duration``, ``work_start``, ``work_end``
    and the current ``state`` are not here, because none of them may
    influence a Phase 06 result - and a field that is not passed in cannot be
    used by accident.
    """

    change_sys_id: str
    planned_start: datetime | None
    planned_end: datetime | None
    transitions: tuple[ObservedTransition, ...] = ()


@dataclass(frozen=True)
class ChangeTimingResult:
    """The six derived values, always produced as one coherent set.

    Every field is written together. Refreshing one percentage while leaving
    the other from an older projection is exactly the inconsistency this
    shape prevents.
    """

    date_start_actual: datetime | None = None
    date_end_actual: datetime | None = None
    duration_actual: timedelta | None = None
    unused_percent: Decimal | None = None
    exceeded_percent: Decimal | None = None
    duration_delay: timedelta | None = None
    #: Stable reason codes; never free text from the source record.
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def as_columns(self) -> dict[str, object]:
        """Map to the ``*_db`` column names, for comparison and update."""
        return {
            "date_start_actual_db": self.date_start_actual,
            "date_end_actual_db": self.date_end_actual,
            "duration_actual_db": self.duration_actual,
            "unused_percent_actual_db": self.unused_percent,
            "exceeded_percent_actual_db": self.exceeded_percent,
            "duration_delay_db": self.duration_delay,
        }


#: The derived columns this phase owns. `change_type_db` is deliberately
#: absent: it belongs to Phase 07 and must survive a timing projection.
TIMING_COLUMNS: tuple[str, ...] = (
    "date_start_actual_db",
    "date_end_actual_db",
    "duration_actual_db",
    "unused_percent_actual_db",
    "exceeded_percent_actual_db",
    "duration_delay_db",
)


__all__ = [
    "REASON_ACTUAL_END_BEFORE_START",
    "REASON_PERCENT_OUT_OF_RANGE",
    "REASON_PLANNED_END_NOT_AFTER_START",
    "TIMING_COLUMNS",
    "ChangeTimingInput",
    "ChangeTimingResult",
    "ObservedTransition",
]
