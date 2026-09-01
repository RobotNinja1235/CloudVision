"""``u_duration`` - the verified planned-duration source - and its decoding.

Phase 02 discovery resolved ``planned_duration -> u_duration``: a custom
``glide_duration`` column defined directly on ``change_request``, verified
against both ``sys_dictionary`` and a live sample. That single verified fact is
what makes a real planned-duration authority possible.

The encoding is the trap. A ``glide_duration`` looks like a timestamp but is an
offset from ``1970-01-01 00:00:00``::

    u_duration = 1970-01-02 10:20:00   ->   INTERVAL '1 day 10:20:00'
    u_duration = 1970-01-23 10:30:00   ->   INTERVAL '22 days 10:30:00'

The base is a fixed epoch **marker**, not a local instant. Shifting it into a
timezone before subtracting would corrupt every duration by the offset - which
is why :data:`~app.services.servicenow.conversion.SERVICENOW_DURATION_EPOCH` is
naive by design, and why nothing here re-localises it.

``calendar_duration`` is never an input to this decode. It is a different
ServiceNow field, inherited from the parent ``task`` table, kept separately by
discovery as ``source_duration``, and removed from the CloudVision Change model
by this amendment. It was never renamed into ``u_duration``; the two were never
one field.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.services.servicenow.conversion import parse_servicenow_duration

#: The logical field name discovery resolves to the instance's ``u_duration``.
PLANNED_DURATION_LOGICAL_FIELD = "planned_duration"

#: The verified internal column name on ``change_request``.
U_DURATION_COLUMN = "u_duration"


class DurationDecodeError(ValueError):
    """A ``u_duration`` value could not be decoded into an elapsed duration."""


def decode_u_duration(value: Any) -> timedelta | None:
    """Decode a raw ``u_duration`` into an elapsed duration.

    Accepts what the field actually arrives as at each layer: the ServiceNow
    wire form (``"1970-01-23 10:30:00"``), an already-decoded ``timedelta``
    from the mirror column, or None. The shared conversion layer does the wire
    decoding, so the 1970 base is defined in exactly one place in the codebase.

    Raises :class:`DurationDecodeError` for a value that is neither - a
    malformed source fact is worth a loud, attributable failure rather than a
    silent NULL that looks like "this Change has no planned duration".
    """
    if value is None:
        return None
    if isinstance(value, timedelta):
        return value
    try:
        return parse_servicenow_duration(value)
    except ValueError as exc:
        raise DurationDecodeError(str(exc)) from exc


def planned_duration_from_source(value: Any) -> timedelta | None:
    """``db_duration`` for a mirrored ``u_duration``, or None.

    The one place the source fact becomes the CloudVision-owned authority, and
    the one place the validity rule is applied: a non-positive duration yields
    NULL rather than a divisor. ServiceNow is expected to reject a zero
    duration; a mirror that depends on the source being well-behaved is a
    mirror that divides by zero the first time it is not.

    A malformed value yields NULL rather than raising. By the time this runs
    the source row is already being written, and refusing the whole page over
    one unparseable duration would stall the watermark for every other record
    on it. The decode failure is the caller's to log.
    """
    try:
        decoded = decode_u_duration(value)
    except DurationDecodeError:
        return None
    if decoded is None or decoded <= timedelta(0):
        return None
    return decoded


__all__ = [
    "PLANNED_DURATION_LOGICAL_FIELD",
    "U_DURATION_COLUMN",
    "DurationDecodeError",
    "decode_u_duration",
    "planned_duration_from_source",
]
