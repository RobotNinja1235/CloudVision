"""The activity record's added form fields, as a person reads them.

Three Change fields were added to the record beyond the ten the owner first named (the owner,
2026-11-04). They are not typed columns of the Change mirror - its thirteen are an exhaustive
contract - but registry ``attributes`` (``config/servicenow_schema.toml``, source
``change_request``), asked for in the one read the table already gets and kept in
``change_request.attributes``:

``u_operational_impact_selectbox``
    A glide list whose values are the choices of the field itself. Shown by the instance's own
    display text; when no text arrives, by the registry's choice labels; never as bare numbers.
``u_affected_sites``
    A glide list of ``cmdb_ci_datacenter`` references. The table is never imported: the names
    arrive with the activity. A site is written without the word *Region* - "Region Eyal" is
    "Eyal".
``u_merhav``
    The area of the activity, a choice or a text; the display text as it arrives.

A list is written with a comma and a space between its members, whatever the instance sends.

What a stored attribute looks like is the registry's (``normalise_attribute``): a list is
``{"values": [...], "label": "A, B"}`` and a choice ``{"value": ..., "label": ...}``. The same two
functions turn a stored attribute and a live response into the same ``(value, display)``, so the
copy and the source cannot read a field two ways.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from app.services.servicenow import registry

IMPACT_FIELD = "u_operational_impact_selectbox"
SITES_FIELD = "u_affected_sites"
MERHAV_FIELD = "u_merhav"

#: The added fields, in the order they follow the ten: ServiceNow name -> registry key (the key
#: under ``change_request.attributes``).
EXTRA_FIELDS: dict[str, str] = {
    IMPACT_FIELD: "operational_impact",
    SITES_FIELD: "affected_sites",
    MERHAV_FIELD: "merhav",
}

#: What the record calls each one when the instance's own label is not at hand: the owner's names.
FALLBACK_LABELS: dict[str, str] = {
    IMPACT_FIELD: "השפעה ייחודית",
    SITES_FIELD: "אתרים מושפעים",
    MERHAV_FIELD: "מרחב",
}

#: The registry choice set whose labels stand in for an impact the instance sent without text.
IMPACT_CHOICES = "change_operational_impact"

#: Between the members of a list.
LIST_SEPARATOR = ", "

_REGION = re.compile(r"(?i)\bregion\b")
_SYS_ID = re.compile(r"^[0-9a-f]{32}$")


def site_name(name: str) -> str:
    """A datacenter's name as the record writes it: the word *Region* is never part of it.

    "Region Eyal" is "Eyal"; "Regional Hub" is untouched (only the whole word goes); what is left is
    trimmed and its inner spacing made single.
    """
    return " ".join(_REGION.sub(" ", name).split())


def _members(label: str | None) -> list[str]:
    """The members of a list's display text: split at the commas, each trimmed, none empty."""
    if not label:
        return []
    return [part.strip() for part in label.split(",") if part.strip()]


def _stored_list(stored: Any) -> tuple[list[str], str | None]:
    """The raw values and the display text of a stored list attribute."""
    if not isinstance(stored, Mapping):
        return [], None
    values = [str(item).strip() for item in stored.get("values") or [] if str(item).strip()]
    label = str(stored.get("label") or "").strip() or None
    return values, label


def impact_labels(values: list[str], label: str | None) -> list[str]:
    """The impacts a person reads: the instance's own text, else the registry's, else the value.

    The instance's text wins whenever it names every value. When it is missing, is only the raw
    numbers again, or does not split into as many members as there are values, the registry's choice
    labels are used - and a value no label is known for stays as it is, never invented.
    """
    members = _members(label)
    if members and (not values or len(members) == len(values)) and members != values:
        return members
    labels = registry.get_registry().choice_set(IMPACT_CHOICES).labels()
    return [labels.get(value, value) for value in values] if values else members


def site_names(label: str | None) -> list[str]:
    """The sites a person reads: each name without *Region*, and never a bare identity."""
    names = [site_name(member) for member in _members(label) if not _SYS_ID.match(member)]
    return [name for name in names if name]


def stored_value(name: str, stored: Any) -> tuple[str | None, str | None]:
    """One added field's ``(value, display)``, from what the registry stored for it (or normalised).

    ``value`` is the machine form (a list's raw values joined with a bare comma, a choice's value);
    ``display`` is what a person reads. Both are ``None`` for a field with nothing in it.
    """
    if stored is None:
        return None, None
    if name in (IMPACT_FIELD, SITES_FIELD):
        values, label = _stored_list(stored)
        shown = impact_labels(values, label) if name == IMPACT_FIELD else site_names(label)
        return (",".join(values) or None), (LIST_SEPARATOR.join(shown) or None)
    if not isinstance(stored, Mapping):
        return None, None
    value = str(stored.get("value") or "").strip() or None
    label = str(stored.get("label") or "").strip() or None
    return value, label or value


def live_value(name: str, raw: object) -> tuple[str | None, str | None]:
    """One added field's ``(value, display)`` from a ``sysparm_display_value=all`` response field.

    Normalised exactly as the synchronisation normalises it for storage, so reading the source
    directly and reading the copy give the same answer.
    """
    key = EXTRA_FIELDS.get(name)
    source = registry.get_registry().source("change_request")
    if key is None or not source.has_field(key):
        return None, None
    return stored_value(name, registry.normalise_attribute(source.field(key), raw))


__all__ = [
    "EXTRA_FIELDS",
    "FALLBACK_LABELS",
    "IMPACT_CHOICES",
    "IMPACT_FIELD",
    "LIST_SEPARATOR",
    "MERHAV_FIELD",
    "SITES_FIELD",
    "impact_labels",
    "live_value",
    "site_name",
    "site_names",
    "stored_value",
]
