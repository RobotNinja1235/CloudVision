"""Convert raw ServiceNow Table API values into PostgreSQL values.

Every rule here was established empirically against the instance, not
assumed. With ``sysparm_display_value=false`` the API returns:

======================  ==========================================
Kind                    Raw form
======================  ==========================================
``glide_date_time``     ``"2015-07-06 18:59:27"`` - naive, **UTC**
``glide_date``          ``"2026-06-13"`` - a calendar date
``glide_duration``      ``"1970-01-08 06:55:44"`` - an **elapsed
                        duration**, not a timestamp
``integer``             ``"3"`` - a string
``boolean``             ``"true"`` / ``"false"`` - a string
``reference`` (set)     ``{"link": "...", "value": "<sys_id>"}``
``reference`` (unset)   ``""`` - an empty string, not a dict
unset anything          ``""``
======================  ==========================================

The ``glide_duration`` encoding is the trap. It *looks* like a timestamp but
is an offset from ``1970-01-01 00:00:00``, so ``"1970-01-08 06:55:44"`` means
7 days 6 hours 55 minutes 44 seconds - not a date in 1970. Storing it as a
timestamp would make every duration aggregate wrong.

Two rules follow from that:

* An empty string means "unset" and becomes ``None``. ServiceNow does not
  distinguish empty from null for these columns.
* Booleans are mapped explicitly. ``bool("false")`` is ``True`` in Python,
  so truthiness must never be used here.

Conversion failures raise. A record that cannot be converted is a signal that
the source changed, and importing "most of" a record silently would corrupt
the mirror.

**Display values.** Some fields are worth more as text than as identity.
``assignment_group`` and ``business_service`` on Change are read by dashboards,
grouped on, put on chart axes and handed to the assistant, and a 32-character
``sys_id`` is useless in every one of those places. Those rows are therefore
fetched with ``sysparm_display_value=all``, which returns every field as
``{"value": ..., "display_value": ...}``, and :func:`flatten_display_all` picks
one side per field: the display side only for fields a dataset explicitly
declares, and the raw side for everything else.

The default is raw on purpose. ``u_state`` and ``u_type`` carry a numeric value
and a Hebrew label, and storing ``"בביצוע"`` where ``-1`` belongs would replace
the comparison authority with a presentation string - silently, because both
are non-empty. One declared list, applied in one place, is what keeps that from
being a per-field judgement call.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from app.models.servicenow import (
    CHANGE_TABLE,
    CHANGE_U_STATE_VALUES,
    CHANGE_U_TYPE_VALUES,
)
from app.services.servicenow import registry
from app.services.servicenow.datasets import (
    ATTRIBUTES_COLUMN,
    DISPLAY_COMPANIONS,
    REQUESTED_AS,
    display_value_fields,
    requested_as,
)

#: ServiceNow serialises glide_date_time as a naive string in UTC.
SERVICENOW_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"
SERVICENOW_DATE_FORMAT = "%Y-%m-%d"

#: A glide_duration is an offset from this instant, not a real date.
SERVICENOW_DURATION_EPOCH = datetime(1970, 1, 1)  # noqa: DTZ001 - no timezone by design

#: Explicit mapping. Never Python truthiness.
_BOOLEAN_VALUES: dict[str, bool] = {
    "true": True,
    "false": False,
    "1": True,
    "0": False,
}


class ServiceNowRecordConversionError(ValueError):
    """A raw value could not be converted to its PostgreSQL type.

    The message names the table and field but never includes the record
    payload, which can carry customer-identifying description text.
    """

    def __init__(self, table: str, field: str, reason: str) -> None:
        self.table = table
        self.field = field
        super().__init__(f"{table}.{field}: {reason}")


def is_unset(value: Any) -> bool:
    """ServiceNow represents an unset value as an empty string."""
    return value is None or value == ""


def parse_servicenow_datetime(value: Any) -> datetime | None:
    """Parse a glide_date_time into a timezone-aware UTC datetime.

    The raw form is naive but is UTC - verified against the instance, where
    the raw value read ``2035-10-05 12:30:56`` while the display value for
    the same record read ``2035-10-05 05:30:56`` (UTC-7). The local machine
    timezone is never consulted.
    """
    if is_unset(value):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        naive = datetime.strptime(str(value), SERVICENOW_DATETIME_FORMAT)
    except ValueError as exc:
        raise ValueError(f"not a ServiceNow datetime: {value!r}") from exc
    return naive.replace(tzinfo=UTC)


def format_servicenow_timestamp(moment: datetime) -> str:
    """Render a timestamp the way ServiceNow compares it.

    The counterpart of :func:`parse_servicenow_datetime`, and here beside it:
    they are the two directions of one wire contract, they share
    ``SERVICENOW_DATETIME_FORMAT``, and the reason both are UTC is the same
    reason. It used to live in the importer, which meant anything needing to
    render a query boundary had to import the module that orchestrates whole
    imports - and that module imports back into `app.services.sync`.

    Verified against the instance: ``sysparm_query`` compares a
    ``glide_date_time`` against the stored **UTC** value, not against the
    session-timezone display value. A record whose raw value was
    ``2035-10-05 12:30:56`` matched ``>=2035-10-05 12:30:55`` and did not
    match ``>=2035-10-05 12:30:57``. So the boundary is converted to UTC
    before formatting.
    """
    if moment.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    # The one place that decides what zone a query literal is written in (UTC unless a deployment
    # has proved otherwise): see :mod:`app.services.servicenow.timebase`.
    from app.services.servicenow import timebase

    return timebase.render_literal(moment)


def parse_servicenow_date(value: Any) -> date | None:
    """Parse a glide_date into a real calendar date.

    A date-only value carries no instant and therefore no timezone. Attaching
    one would invent information and shift the date for anyone reading it in
    another zone.
    """
    if is_unset(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value), SERVICENOW_DATE_FORMAT).date()
    except ValueError as exc:
        raise ValueError(f"not a ServiceNow date: {value!r}") from exc


def parse_servicenow_boolean(value: Any) -> bool | None:
    """Map an explicit raw boolean. Anything unrecognised raises."""
    if is_unset(value):
        return None
    if isinstance(value, bool):
        return value
    key = str(value).strip().lower()
    if key not in _BOOLEAN_VALUES:
        raise ValueError(f"not a ServiceNow boolean: {value!r}")
    return _BOOLEAN_VALUES[key]


def parse_servicenow_integer(value: Any) -> int | None:
    if is_unset(value):
        return None
    if isinstance(value, bool):
        raise ValueError(f"boolean where an integer was expected: {value!r}")
    try:
        return int(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"not an integer: {value!r}") from exc


def parse_servicenow_decimal(value: Any) -> Decimal | None:
    if is_unset(value):
        return None
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"not a decimal: {value!r}") from exc


def extract_reference_raw_value(value: Any) -> str | None:
    """Return the referenced ``sys_id``.

    A set reference arrives as ``{"link": ..., "value": ...}``; the link is an
    API URL, not an identity, and is discarded. An unset reference arrives as
    an empty string.
    """
    if is_unset(value):
        return None
    if isinstance(value, dict):
        inner = value.get("value")
        return None if is_unset(inner) else str(inner)
    return str(value)


def parse_servicenow_text(value: Any) -> str | None:
    if is_unset(value):
        return None
    if isinstance(value, dict):
        # A journal or reference-shaped payload where text was expected.
        inner = value.get("value")
        return None if is_unset(inner) else str(inner)
    return str(value)


def parse_servicenow_duration(value: Any) -> timedelta | None:
    """Decode a glide_duration into a real elapsed duration.

    ServiceNow encodes a duration as a datetime offset from
    :data:`SERVICENOW_DURATION_EPOCH`, so ``"1970-01-08 06:55:44"`` is
    7 days 6 hours 55 minutes 44 seconds. The value is decoded here, at the
    boundary, and stored as a PostgreSQL ``INTERVAL`` - which is what makes
    ``SUM``, ``AVG`` and comparisons correct downstream.

    Precision is preserved to the second. It is never converted to float
    hours or days: that is a presentation concern, computed at query time.
    """
    if is_unset(value):
        return None
    if isinstance(value, timedelta):
        return value
    try:
        moment = datetime.strptime(str(value), SERVICENOW_DATETIME_FORMAT)
    except ValueError as exc:
        raise ValueError(
            f"not a ServiceNow duration: {value!r} "
            f"(expected an offset from {SERVICENOW_DURATION_EPOCH:%Y-%m-%d %H:%M:%S})"
        ) from exc
    elapsed = moment - SERVICENOW_DURATION_EPOCH
    if elapsed < timedelta(0):
        raise ValueError(f"negative ServiceNow duration: {value!r}")
    return elapsed


#: ServiceNow internal type -> converter. Mirrors app.db.source_types, which
#: maps the same types to PostgreSQL column types.
CONVERTERS: dict[str, Any] = {
    "GUID": parse_servicenow_text,
    "reference": extract_reference_raw_value,
    "glide_date_time": parse_servicenow_datetime,
    "glide_date": parse_servicenow_date,
    "integer": parse_servicenow_integer,
    "decimal": parse_servicenow_decimal,
    "float": parse_servicenow_decimal,
    "boolean": parse_servicenow_boolean,
    "string": parse_servicenow_text,
    "html": parse_servicenow_text,
    "journal_input": parse_servicenow_text,
    "translated_text": parse_servicenow_text,
    "glide_duration": parse_servicenow_duration,
}


def convert_value(table: str, field: str, servicenow_type: str, value: Any) -> Any:
    """Convert one raw value, raising a typed error on failure."""
    converter = CONVERTERS.get(servicenow_type)
    if converter is None:
        raise ServiceNowRecordConversionError(
            table, field, f"no converter for ServiceNow type {servicenow_type!r}"
        )
    try:
        return converter(value)
    except ServiceNowRecordConversionError:
        raise
    except (ValueError, TypeError, InvalidOperation) as exc:
        # The reason is derived from the exception, which by construction
        # quotes only the offending value - never the whole record.
        raise ServiceNowRecordConversionError(table, field, str(exc)) from exc


def is_display_all_payload(value: Any) -> bool:
    """Whether one field arrived in ``sysparm_display_value=all`` form.

    That form is a two-key mapping. A reference in raw mode is also a mapping,
    but carries ``link`` rather than ``display_value``, so the presence of the
    display key is what distinguishes them - not the mere fact of being a dict.
    """
    return isinstance(value, dict) and "display_value" in value and "value" in value


def flatten_display_all(
    record: dict[str, Any], display_fields: frozenset[str] | set[str] = frozenset()
) -> dict[str, Any]:
    """Pick one side of each field of a ``display_value=all`` response.

    ``display_fields`` names the fields whose *display* text is the value
    CloudVision keeps. Everything else keeps its raw value, which is the
    authority for comparison, arithmetic and lifecycle.

    A record that is not in display-all form passes through unchanged, so a
    caller fetching in raw mode is unaffected and the two modes can coexist
    while only one dataset needs the richer one.
    """
    flattened: dict[str, Any] = {}
    for field, value in record.items():
        if not is_display_all_payload(value):
            flattened[field] = value
            continue
        if field in display_fields:
            display = value.get("display_value")
            # An unset reference has an empty display value *and* an empty
            # raw value; falling back to the raw one would put a sys_id in a
            # label column the first time a display value is merely blank.
            flattened[field] = None if is_unset(display) else display
            continue
        flattened[field] = value.get("value")
    return flattened


#: ``(table, field)`` -> the values that field is allowed to hold.
#:
#: Only Change, and only its two custom enumerations. The mirror's other
#: columns are free text, timestamps or identities, and the general position of
#: this layer is that the source decides - CloudVision converts, it does not
#: police. These two are the exception because they are *closed* enumerations
#: that CloudVision reasons over: the lifecycle engine branches on ``u_state``,
#: analytics exclude on it, and a value outside the six is not a state anybody
#: can act on. Storing it would produce a Change that is excluded from nothing,
#: counted in nothing, and visible only as a number no dashboard has a label
#: for.
ENUMERATED_SOURCE_VALUES: dict[tuple[str, str], frozenset[int]] = {
    (CHANGE_TABLE, "u_state"): CHANGE_U_STATE_VALUES,
    (CHANGE_TABLE, "u_type"): CHANGE_U_TYPE_VALUES,
}


def check_enumerated_value(table: str, field: str, value: Any) -> Any:
    """Reject a value outside a closed source enumeration.

    ``None`` passes. The columns are nullable by design and the analytics are
    written for it - the canceled filter uses ``IS DISTINCT FROM`` precisely so
    a Change whose state is unknown is not silently dropped from every chart.
    "The instance did not tell us" is a state CloudVision represents; a
    substitute integer would not be.

    Anything else outside the enumeration raises, which fails this table for
    this cycle and leaves its watermark untouched, so the window is re-read
    rather than skipped. That is the existing table-failure contract, and it is
    the right one here: an unexpected lifecycle value means the instance's
    definition moved, and importing the rest of the page as though it had not
    would leave a mirror nobody can reason about.
    """
    allowed = ENUMERATED_SOURCE_VALUES.get((table, field))
    if allowed is None or value is None or value in allowed:
        return value
    raise ServiceNowRecordConversionError(
        table,
        field,
        f"{value!r} is not an accepted value (expected one of {sorted(allowed)})",
    )


def convert_record(
    table: str,
    record: dict[str, Any],
    column_types: dict[str, str],
) -> dict[str, Any]:
    """Convert one raw record into a row keyed by mirror column name.

    Fields present in the response but absent from ``column_types`` are
    ignored: the mirror schema is authoritative and is never widened at
    import time.

    Which fields keep their display text is read from the table, not passed in.
    It *was* a keyword argument, and the incremental sync path did not pass it:
    Change rows were fetched with display values and then converted as though
    they had not been, so ``assignment_group`` stored a sys_id. Nothing raised -
    a sys_id is a perfectly good string. Deriving it here means the question is
    answered once, in the place that already knows the table.
    """
    companions = _companion_values(table, record)
    variables = _variable_values(table, record)
    attributes = _registry_attributes(table, record)
    record = flatten_display_all(record, display_value_fields(table))
    sources = requested_as(table)
    row: dict[str, Any] = {}
    for column, servicenow_type in column_types.items():
        if column in companions:
            row[column] = companions[column]
            continue
        if column in variables:
            row[column] = variables[column]
            continue
        source = sources.get(column, column)
        if source not in record:
            continue
        converted = convert_value(table, column, servicenow_type, record[source])
        row[column] = check_enumerated_value(table, column, converted)
    if attributes is not None:
        row[ATTRIBUTES_COLUMN] = attributes
    return row


def _registry_attributes(table: str, record: dict[str, Any]) -> dict[str, Any] | None:
    """The registry's open-ended fields of this response, or None for a table it does not govern.

    Taken from the record *as the response sent it* - before the display side is dropped - because
    a reference or a choice keeps its label next to its value. Only keys the response carried are
    present, so a field the instance did not return leaves the stored value alone.
    """
    source = registry.mirror_source(table)
    if source is None:
        return None
    try:
        return registry.extract_attributes(source, record)
    except (ValueError, TypeError, InvalidOperation) as exc:
        raise ServiceNowRecordConversionError(table, "attributes", str(exc)) from exc


def _companion_values(table: str, record: dict[str, Any]) -> dict[str, str | None]:
    """The display text of each reference that keeps its identity in another column.

    Read from the ``display_value`` side of the very field the response already carries. A
    reference with an identity and a blank display text yields ``None`` - the text is *missing* -
    and a reference with neither yields ``None`` as well; the identity column tells the two apart.
    Present only for a field the response returned: a field that did not come back says nothing
    about what was stored before.

    The field is looked for under the name the read ASKED for it by: a request's project is the
    catalogue variable ``variables.u_project`` (the registry's source of the ``u_project``
    column), so its companion is read from that key, not from a key of the column's own name.
    """
    found: dict[str, str | None] = {}
    asked_as = requested_as(table)
    for field, companion in DISPLAY_COMPANIONS.get(table, {}).items():
        asked = asked_as.get(field, field)
        if asked not in record:
            continue
        payload = record[asked]
        if is_display_all_payload(payload):
            display = payload.get("display_value")
            found[companion] = None if is_unset(display) else str(display)
        else:
            found[companion] = None
    return found


def _variable_values(table: str, record: dict[str, Any]) -> dict[str, str | None]:
    """The text of the dotted variables a read asked for, wherever the response put them.

    ``variables.<name>`` may come back as a flat key of that name or inside a ``variables``
    object, bare or in the two-sided display form. Whichever it is, the *raw* side is kept as
    text, so ``false`` stays ``"false"`` and is never mistaken for an answer that did not arrive;
    the column is absent from the result - and so untouched - when the response held none.
    """
    found: dict[str, str | None] = {}
    for column, requested in REQUESTED_AS.get(table, {}).items():
        name = requested.split(".", 1)[1] if "." in requested else requested
        if requested in record:
            payload: Any = record[requested]
        elif isinstance(record.get("variables"), dict) and name in record["variables"]:
            payload = record["variables"][name]
        else:
            continue
        if is_display_all_payload(payload):
            payload = payload.get("value")
        found[column] = None if is_unset(payload) else str(payload)
    return found


__all__ = [
    "CONVERTERS",
    "SERVICENOW_DATETIME_FORMAT",
    "SERVICENOW_DATE_FORMAT",
    "SERVICENOW_DURATION_EPOCH",
    "ServiceNowRecordConversionError",
    "convert_record",
    "convert_value",
    "ENUMERATED_SOURCE_VALUES",
    "check_enumerated_value",
    "extract_reference_raw_value",
    "flatten_display_all",
    "is_display_all_payload",
    "is_unset",
    "parse_servicenow_boolean",
    "parse_servicenow_date",
    "parse_servicenow_datetime",
    "parse_servicenow_decimal",
    "parse_servicenow_duration",
    "parse_servicenow_integer",
    "parse_servicenow_text",
]
