"""The ChangeForge calculation engine. Pure functions, no database, no clock.

Every derived Change value is a deterministic projection of the mirrored
source row and the persisted derived row. Run twice on the same inputs it
returns the same values, which is what lets the incremental sync and a repair
run be interchangeable.

Three rules are load-bearing here and easy to get wrong:

* **The planned-duration authority is ``db_duration``**, decoded from the
  verified ``u_duration`` source field. It is not ``end_date - start_date``,
  which was the pre-amendment definition, and it is not ``calendar_duration``,
  which is a different ServiceNow field. ``end_date`` is authoritative for
  delay, and for nothing else.
* **NULL and zero mean different things.** NULL is "cannot be calculated from
  what is known"; zero is "calculated, and the deviation is zero". Collapsing
  them drags every later average toward zero.
* **Two decimals is an output rule, not a storage width.** The percentage
  columns keep their wide magnitude, because an exceeded percentage is
  genuinely uncapped - a fifteen-minute window that ran two days is 19 100 %.
  Rounding to two places happens once, at the serialization boundary, so the
  API and the UI cannot disagree about the same number.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

#: Persistence precision, matching the NUMERIC(12, 3) scale of the percentage
#: columns. Storage keeps three decimals; output shows two.
PERCENT_QUANTUM = Decimal("0.001")

#: The canonical output precision. Applied once, in serialization.
PERCENT_OUTPUT_QUANTUM = Decimal("0.01")

#: One documented rounding mode everywhere, so two call sites cannot disagree
#: about the last decimal place.
PERCENT_ROUNDING = ROUND_HALF_UP

#: Largest value the percentage columns can hold: NUMERIC(12, 3). A ratio
#: beyond this needs a planned window of well under a second against a
#: multi-month actual - self-inconsistent data rather than a real metric.
PERCENT_MAX = Decimal("999999999.999")

ZERO_PERCENT = Decimal("0.000")
ZERO_INTERVAL = timedelta(0)

_SECONDS_PER_DAY = Decimal(86_400)
_MICROSECONDS = Decimal(1_000_000)


def decimal_seconds(value: timedelta) -> Decimal:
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


def planned_duration(db_duration: timedelta | None) -> timedelta | None:
    """The planned duration usable as a divisor, or None.

    A non-positive planned duration is None rather than zero: it would be a
    divide-by-zero or a negative divisor, and substituting one second to keep
    the arithmetic alive would fabricate a percentage. ServiceNow is expected
    to reject a zero duration; CloudVision does not rely on that.
    """
    if db_duration is None or db_duration <= ZERO_INTERVAL:
        return None
    return db_duration


def actual_duration(start: datetime | None, end: datetime | None) -> timedelta | None:
    """``db_actual_end_date - db_actual_start_date``, or None.

    A negative result is None, not a clamp to zero. It means the derived start
    and end disagree - usually a ``start_date`` override landing after an
    observed close - and reporting a zero-length activity would hide that.
    """
    if start is None or end is None:
        return None
    value = end - start
    if value < ZERO_INTERVAL:
        return None
    return value


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(PERCENT_QUANTUM, rounding=PERCENT_ROUNDING)


def unused_percent(*, db_duration: timedelta | None, actual: timedelta | None) -> Decimal | None:
    """Share of the planned window that was **not** used.

    Note the direction, because the inverted reading is a correct number
    attached to the opposite claim: 20 % unused describes an activity that
    used 80 % of its window.

    Overrunning the plan is 0.00, not a negative unused share - there is no
    such thing as negative unused time, and the overrun is reported by
    :func:`exceeded_percent` instead.
    """
    plan = planned_duration(db_duration)
    if plan is None or actual is None:
        return None
    if actual > plan:
        return ZERO_PERCENT
    plan_seconds = decimal_seconds(plan)
    actual_seconds = decimal_seconds(actual)
    return _clamp(_quantize((plan_seconds - actual_seconds) / plan_seconds * Decimal(100)))


def exceeded_percent(*, db_duration: timedelta | None, actual: timedelta | None) -> Decimal | None:
    """Percent by which the actual duration exceeded the planned duration.

    Deliberately uncapped. Finishing in three times the planned window is
    200 % exceeded, and clipping that to 100 would make every serious overrun
    look identical.

    Equality produces 0.00, which is why the comparison is ``>`` on the plan
    rather than ``>=`` on the actual: exactly on plan exceeded nothing.
    """
    plan = planned_duration(db_duration)
    if plan is None or actual is None:
        return None
    if plan > actual:
        return ZERO_PERCENT
    plan_seconds = decimal_seconds(plan)
    actual_seconds = decimal_seconds(actual)
    return _clamp(_quantize((actual_seconds - plan_seconds) / plan_seconds * Decimal(100)))


def _clamp(value: Decimal) -> Decimal | None:
    """Drop a percentage the column cannot hold, rather than truncating it.

    Never clamped to 100 and never silently narrowed: the value is dropped and
    the row keeps NULL, so a pathological row cannot fail a whole page and
    stall the watermark, and cannot quietly report a wrong magnitude either.
    """
    if value > PERCENT_MAX:
        return None
    return value


def delay_duration(*, end_date: datetime | None, actual_end: datetime | None) -> timedelta | None:
    """How much later than planned the activity actually finished.

    Independent of the duration percentages. An activity that starts early and
    runs long can exceed its planned duration and still finish on time, so
    exceeded-percent and delay legitimately disagree.

    Finishing early or on time is zero delay, not negative: "how late" has a
    floor. ``end_date`` is ServiceNow's own recalculated planned end, and is
    the authority for this one metric.
    """
    if end_date is None or actual_end is None:
        return None
    if actual_end <= end_date:
        return ZERO_INTERVAL
    return actual_end - end_date


def canonical_percent(value: Decimal | None) -> Decimal | None:
    """Round a stored percentage to the canonical two decimal places.

    The single rounding site. Storage keeps three decimals and a wide
    magnitude; every API response and every UI value passes through here, so
    there is exactly one answer to "what is this percentage" rather than one
    per layer.
    """
    if value is None:
        return None
    return value.quantize(PERCENT_OUTPUT_QUANTUM, rounding=PERCENT_ROUNDING)


__all__ = [
    "PERCENT_MAX",
    "PERCENT_OUTPUT_QUANTUM",
    "PERCENT_QUANTUM",
    "PERCENT_ROUNDING",
    "ZERO_INTERVAL",
    "ZERO_PERCENT",
    "actual_duration",
    "canonical_percent",
    "decimal_seconds",
    "delay_duration",
    "exceeded_percent",
    "planned_duration",
    "unused_percent",
]
