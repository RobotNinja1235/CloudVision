"""The timing formulas. Pure functions, no database, no clock.

Everything is a deterministic projection of two inputs: the ordered
transition history CloudVision actually observed, and the mirrored planned
window. Run twice on the same inputs it returns the same values, which is
what makes the incremental sync and the rebuild command interchangeable.

Two rules are load-bearing and easy to get wrong:

* **Nothing is inferred from the current state.** A record that is Closed
  right now, with no observed transition, has no actual end. Its close
  happened before CloudVision was watching, and using ``sys_updated_on``
  would put a confident, wrong timestamp on most of the historical import.
* **NULL and zero mean different things.** NULL is "cannot be calculated
  from what is known"; zero is "calculated, and the deviation is zero".
  Collapsing them would drag every later average toward zero.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.services.change_timing.semantics import ChangeStateSemantics
from app.services.change_timing.types import (
    ANOMALY_REASONS,
    PROJECTION_COMPUTABLE,
    PROJECTION_INVALID,
    PROJECTION_NOT_COMPUTABLE,
    REASON_ACTUAL_END_BEFORE_START,
    REASON_AWAITING_CLOSE,
    REASON_NO_ACTUAL_START,
    REASON_NO_OBSERVED_HISTORY,
    REASON_PERCENT_OUT_OF_RANGE,
    REASON_PLANNED_END_NOT_AFTER_START,
    ChangeTimingInput,
    ChangeTimingResult,
    ObservedTransition,
)

#: Persistence precision. Matches the NUMERIC scale of the percentage columns.
PERCENT_QUANTUM = Decimal("0.001")

#: One documented rounding mode everywhere, so the sync path and the rebuild
#: command cannot disagree about the third decimal place.
PERCENT_ROUNDING = ROUND_HALF_UP

#: Largest value the percentage columns can hold: NUMERIC(12, 3).
#: A ratio beyond this needs a planned window of well under a second against
#: a multi-month actual - self-inconsistent data rather than a real metric.
PERCENT_MAX = Decimal("999999999.999")

_SECONDS_PER_DAY = Decimal(86_400)
_MICROSECONDS = Decimal(1_000_000)


def timedelta_decimal_seconds(value: timedelta) -> Decimal:
    """Exact decimal seconds for a timedelta.

    ``total_seconds()`` returns a binary float, so routing a duration through
    it makes the third decimal place of a percentage depend on floating-point
    representation. The components are integers; this keeps the arithmetic
    exact.
    """
    return (
        Decimal(value.days) * _SECONDS_PER_DAY
        + Decimal(value.seconds)
        + Decimal(value.microseconds) / _MICROSECONDS
    )


def planned_duration(start: object | None, end: object | None) -> timedelta | None:
    """``end_date - start_date``, or None when it cannot be a divisor.

    Never ``calendar_duration``. That is a ServiceNow source fact whose
    business semantics discovery did not establish; CloudVision's planned
    duration is defined by the planned dates alone.

    A non-positive result is None rather than zero: it would be a
    divide-by-zero or a negative divisor, and substituting one second to keep
    the arithmetic alive would fabricate a percentage.
    """
    if start is None or end is None:
        return None
    value = end - start  # type: ignore[operator]
    if value <= timedelta(0):
        return None
    return value


def actual_duration(start: object | None, end: object | None) -> timedelta | None:
    """``date_end_actual_db - date_start_actual_db``, or None.

    A negative result is None, not a clamp to zero. It means the derived
    start and end disagree - usually the planned-start fallback landing after
    an observed close - and reporting a zero-length activity would hide that.
    """
    if start is None or end is None:
        return None
    value = end - start  # type: ignore[operator]
    if value < timedelta(0):
        return None
    return value


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(PERCENT_QUANTUM, rounding=PERCENT_ROUNDING)


def percentage_difference(
    *, planned: timedelta, actual: timedelta
) -> tuple[Decimal, Decimal] | None:
    """Return ``(unused, exceeded)`` percentages, or None if not computable.

    Exactly one of the two can be non-zero. They are not capped: finishing in
    three times the planned window is 200% exceeded, and clipping that to 100
    would make every serious overrun look identical.
    """
    planned_seconds = timedelta_decimal_seconds(planned)
    if planned_seconds <= 0:
        return None

    actual_seconds = timedelta_decimal_seconds(actual)
    if actual_seconds < planned_seconds:
        unused = (planned_seconds - actual_seconds) / planned_seconds * Decimal(100)
        return _quantize(unused), Decimal("0.000")
    if actual_seconds > planned_seconds:
        exceeded = (actual_seconds - planned_seconds) / planned_seconds * Decimal(100)
        return Decimal("0.000"), _quantize(exceeded)
    return Decimal("0.000"), Decimal("0.000")


def delay(actual_end: object | None, planned_end: object | None) -> timedelta | None:
    """How much later than planned the change actually finished.

    Independent of the duration percentages. A change that starts early and
    runs long can exceed its planned duration and still finish on time, so
    ``exceeded_percent`` and ``duration_delay`` legitimately disagree.

    Finishing early is zero delay, not negative: "how late" has a floor.
    """
    if actual_end is None or planned_end is None:
        return None
    value = actual_end - planned_end  # type: ignore[operator]
    if value <= timedelta(0):
        return timedelta(0)
    return value


def order_transitions(
    transitions: Sequence[ObservedTransition],
) -> tuple[ObservedTransition, ...]:
    """Chronological order, by source time then row id.

    The source timestamp is the business time. ``observed_at`` is when
    CloudVision happened to notice, which after an outage can order two
    transitions backwards. The row id is only a tie-breaker, so two
    transitions sharing a source second still replay deterministically.
    """
    return tuple(sorted(transitions, key=lambda t: (t.source_sys_updated_on, t.row_id)))


def classify_projection(
    *,
    has_history: bool,
    actual_start: object | None,
    actual_end: object | None,
    warnings: Sequence[str],
) -> tuple[str, str | None]:
    """Classify what the projection managed to establish.

    A separate dimension from whether the database changed. "Unchanged"
    answers "did anything move"; this answers "could the timing be derived at
    all" - and a historical change whose correct answer is NULL, already
    stored as NULL, is both at once.

    The window is examined before anomalies. With no observed history nothing
    was established, so there is no derived value to be self-contradictory
    about; an inverted *plan* on such a row is a source data-quality
    observation, still recorded in ``warnings``, not a failed projection.

    Order of the checks reflects what an operator should do next:

    ``no_observed_history``
        CloudVision never saw this change move. Expected for the historical
        import, and only a future transition resolves it.
    ``no_actual_start``
        A close was observed but no start could be established - no Implement
        transition and no ``start_date`` to fall back on. Missing source data.
    ``awaiting_close``
        Running, or reopened. Resolves itself when the change closes.
    ``invalid``
        A window exists but the values contradict each other or exceed the
        column. Worth looking at.
    """
    if not has_history:
        return PROJECTION_NOT_COMPUTABLE, REASON_NO_OBSERVED_HISTORY
    if actual_start is None and actual_end is None:
        # Transitions exist, but none of them was Implement or Closed.
        return PROJECTION_NOT_COMPUTABLE, REASON_NO_OBSERVED_HISTORY
    if actual_start is None:
        return PROJECTION_NOT_COMPUTABLE, REASON_NO_ACTUAL_START
    if actual_end is None:
        return PROJECTION_NOT_COMPUTABLE, REASON_AWAITING_CLOSE

    anomalies = [reason for reason in warnings if reason in ANOMALY_REASONS]
    if anomalies:
        return PROJECTION_INVALID, anomalies[0]
    return PROJECTION_COMPUTABLE, None


def derive_change_timing(
    change: ChangeTimingInput,
    semantics: ChangeStateSemantics,
) -> ChangeTimingResult:
    """Project one change's observed history onto the six derived values."""
    actual_start = None
    actual_end = None
    warnings: list[str] = []

    for transition in order_transitions(change.transitions):
        if semantics.is_implement(transition.new_state):
            if actual_start is None:
                actual_start = transition.source_sys_updated_on
            # A reopen clears the previous close. The original start is kept
            # deliberately: the project defines actual start as when work
            # first began, not when it last resumed.
            actual_end = None
        elif semantics.is_closed(transition.new_state):
            actual_end = transition.source_sys_updated_on
            if actual_start is None:
                # The only permitted fallback. Not work_start, not
                # sys_created_on, not the close timestamp itself - each of
                # those would be a different, unstated claim about when work
                # began.
                actual_start = change.planned_start
        # Every other state, Canceled included, carries no timing rule.

    duration = actual_duration(actual_start, actual_end)
    if duration is None and actual_start is not None and actual_end is not None:
        warnings.append(REASON_ACTUAL_END_BEFORE_START)

    plan = planned_duration(change.planned_start, change.planned_end)
    if plan is None and change.planned_start is not None and change.planned_end is not None:
        warnings.append(REASON_PLANNED_END_NOT_AFTER_START)

    unused: Decimal | None = None
    exceeded: Decimal | None = None
    if plan is not None and duration is not None:
        percentages = percentage_difference(planned=plan, actual=duration)
        if percentages is not None:
            unused, exceeded = percentages
            if unused > PERCENT_MAX or exceeded > PERCENT_MAX:
                # Never truncated to fit, and never clamped to 100. The value
                # is dropped and the reason recorded, so a pathological row
                # cannot fail the whole page and stall the watermark.
                warnings.append(REASON_PERCENT_OUT_OF_RANGE)
                unused = exceeded = None

    status, status_reason = classify_projection(
        has_history=bool(change.transitions),
        actual_start=actual_start,
        actual_end=actual_end,
        warnings=warnings,
    )

    return ChangeTimingResult(
        date_start_actual=actual_start,
        date_end_actual=actual_end,
        duration_actual=duration,
        unused_percent=unused,
        exceeded_percent=exceeded,
        duration_delay=delay(actual_end, change.planned_end),
        warnings=tuple(warnings),
        status=status,
        status_reason=status_reason,
    )


def percent_fits(value: Decimal) -> bool:
    """Whether a quantized percentage is storable. Used by tests and guards."""
    try:
        return Decimal(0) <= value <= PERCENT_MAX
    except InvalidOperation:  # pragma: no cover - defensive
        return False


__all__ = [
    "PERCENT_MAX",
    "PERCENT_QUANTUM",
    "PERCENT_ROUNDING",
    "actual_duration",
    "classify_projection",
    "delay",
    "derive_change_timing",
    "order_transitions",
    "percent_fits",
    "percentage_difference",
    "planned_duration",
    "timedelta_decimal_seconds",
]
