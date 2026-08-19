"""CloudVision-derived timing metrics for change activities.

Six columns on ``change_request`` are CloudVision's own conclusions about
when a change really ran and how that compared with its plan::

    date_start_actual_db  date_end_actual_db  duration_actual_db
    unused_percent_actual_db  exceeded_percent_actual_db  duration_delay_db

Everything here is deterministic. The actual timestamps come from observed
state transitions in ``change_state_history``; the plan comes from the
mirrored ``start_date`` / ``end_date``. No AI, no clock, no source duration
column takes part in any formula.

The package is split so the formulas can be tested without a database:

``calculator``
    Pure functions. Given a plan and an ordered transition history, produce
    a result. No I/O.
``semantics``
    Which raw state code means Implement / Closed / Canceled, resolved from
    the verified discovery artifact rather than hard-coded through the code.
``repository``
    Batched reads and writes. One query per batch, never per change.
``service``
    Joins the three for the incremental sync and the rebuild command, so
    both paths compute identically.
"""

from app.services.change_timing.calculator import derive_change_timing
from app.services.change_timing.exceptions import (
    ChangeStateSemanticsError,
    ChangeTimingError,
)
from app.services.change_timing.semantics import (
    ChangeStateSemantics,
    resolve_change_state_semantics,
)
from app.services.change_timing.service import ChangeTimingService, ProjectionOutcome
from app.services.change_timing.types import (
    ChangeTimingInput,
    ChangeTimingResult,
    ObservedTransition,
)

__all__ = [
    "ChangeStateSemantics",
    "ChangeStateSemanticsError",
    "ChangeTimingError",
    "ChangeTimingInput",
    "ChangeTimingResult",
    "ChangeTimingService",
    "ObservedTransition",
    "ProjectionOutcome",
    "derive_change_timing",
    "resolve_change_state_semantics",
]
