"""Reading what a request's catalogue form said.

Pure functions, no I/O: given the variables a form carried and the request's own title and
description, say whether it is an urgent production issue, which project it is for and which
resources it asks for - and *where each answer came from*, so a number nobody expects can be
traced to the line that produced it.

**Nothing here guesses.** A checkbox is checked or unchecked only when it says so in the
spelling ServiceNow stores a checkbox in; anything else is unanswered. A quantity is a number
with a unit this module can convert exactly, or it is not a quantity. A resource named twice
with two answers is ambiguous and dropped, never averaged. Unlike units are never added: every
resource is converted into its one canonical unit at the door, which is how the dashboard can sum
a project's requests at all.

The sources, in order of authority:

``variables``
    The form's own catalogue variables. ``is_an_urgent_production_issue`` - a *checkbox* -
    is the product's definition of an urgent request: checked is Urgent, unchecked is
    Normal, no answer is neither. Quantity, project and date variables are read by the names
    in :class:`FormMapping`, which a deployment extends in ``config/request_form_variables.toml``
    - the instance is the only place that knows what its catalogue items call them.
``description``
    One explicit block in the request's own text::

        משאבים מבוקשים:
        Object Storage: 10 TB
        Block Storage: 2 TB
        Memory: 32 GB
        CPU: 8 GB

    A header line and ``Label: number unit`` lines under it. Text that merely *mentions* storage
    is not read. It is deterministic, and a model is never asked to supply a quantity.
``title``
    The project only, from the phrase ``... ל<פרויקט|סביבת|שירות|מערכת|שרת> <name>`` that the
    instance's request titles use, up to a `` - `` suffix. The weakest source, so it is recorded
    as such and a variable always beats it.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from app.core.paths import REPO_ROOT

SOURCE_VARIABLES = "variables"
SOURCE_DESCRIPTION = "description"
SOURCE_TITLE = "title"

#: The resources, each with its canonical unit - the unit the stored column is in.
RESOURCES: dict[str, str] = {
    "object_storage": "TB",
    "block_storage": "TB",
    "memory": "GB",
    "cpu": "GB",
}

#: The product's definition of an urgent request: this catalogue variable, a checkbox.
URGENT_VARIABLE = "is_an_urgent_production_issue"

DEFAULT_MAPPING_PATH = REPO_ROOT / "config" / "request_form_variables.toml"

_QUANTUM = Decimal("0.001")

#: Bytes per unit. Decimal and binary prefixes are different units and stay different: a GiB is
#: not a GB, and treating them alike is a silent 7% error on every gigabyte-scale figure.
_BYTES: dict[str, int] = {
    "b": 1,
    "kb": 10**3,
    "mb": 10**6,
    "gb": 10**9,
    "tb": 10**12,
    "pb": 10**15,
    "kib": 2**10,
    "mib": 2**20,
    "gib": 2**30,
    "tib": 2**40,
    "pib": 2**50,
}
_CANONICAL_BYTES: dict[str, int] = {"TB": 10**12, "GB": 10**9}

#: Words a form uses after a CPU figure without meaning a different unit. The owner's CPU
#: numbers are gigabytes ("vCPU" was the dashboard's own word for them, not a processor count), so
#: these read the number as it stands; a byte unit (``512 MB``, ``1 TB``) is converted to GB.
_CPU_UNITS = frozenset({"vcpu", "vcpus", "cpu", "cpus", "core", "cores", "vcore", "vcores"})

_NUMBER = r"[0-9][0-9,]*(?:\.[0-9]+)?"
_QUANTITY = re.compile(rf"^\s*({_NUMBER})\s*([A-Za-z]+)?\s*$")

#: How ServiceNow stores a checkbox: the string ``true``, or ``false`` (``1`` and ``0`` are the
#: same two states in the database's own spelling). Nothing else is a checkbox's answer - not
#: ``yes``, not ``on``, not a non-empty string - so a stray value is unanswered, never true.
_CHECKED = frozenset({"true", "1"})
_UNCHECKED = frozenset({"false", "0"})

_BLOCK_HEADER = re.compile(
    r"^\s*(?:משאבים\s+מבוקשים|requested\s+resources)\s*:?\s*$", re.IGNORECASE
)
_BLOCK_LINE = re.compile(
    rf"^\s*(Object\s+Storage|Block\s+Storage|Memory|CPU|vCPU)\s*:\s*({_NUMBER})\s*([A-Za-z]+)?\s*$",
    re.IGNORECASE,
)
_BLOCK_LABELS: dict[str, str] = {
    "object storage": "object_storage",
    "block storage": "block_storage",
    "memory": "memory",
    "cpu": "cpu",
    "vcpu": "cpu",
}

_PROJECT_TITLE = re.compile(r"\sל(?:פרויקט|סביבת|שירות|מערכת|שרת)\s+(.+?)(?:\s+-\s+\S.*)?\s*$")


@dataclass(frozen=True)
class FormMapping:
    """The variable names a deployment's catalogue items use, per fact. Lower-case.

    Only the urgent variable is known to the product; the rest are empty until the instance's
    own names are written into ``config/request_form_variables.toml``. A fact with no name here
    is read from the description's explicit block or not at all.
    """

    urgent: tuple[str, ...] = (URGENT_VARIABLE,)
    project: tuple[str, ...] = ()
    planned_date: tuple[str, ...] = ()
    resources: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: The unit a resource variable's bare number is in (``"GiB"``), when the catalogue question
    #: states it ("Additional Amount of RAM (GiB)") and the answer does not repeat it. A number
    #: with a unit of its own always keeps that unit. No entry means the canonical unit.
    units: dict[str, str] = field(default_factory=dict)

    def names(self) -> frozenset[str]:
        """Every variable name some fact is read from - and so the only ones worth keeping.

        A catalogue form can carry anything its owners thought to ask, personal details
        included. What is stored is the evidence for the facts, not a copy of the form.
        """
        return frozenset(
            (
                *self.urgent,
                *self.project,
                *self.planned_date,
                *(name for names in self.resources.values() for name in names),
            )
        )


def load_mapping(path: Path | None = None) -> FormMapping:
    """The mapping the deployment configured, or the default when it configured none."""
    target = path or DEFAULT_MAPPING_PATH
    if not target.is_file():
        return FormMapping()
    data = tomllib.loads(target.read_text(encoding="utf-8"))
    names = data.get("variables", {})

    def lowered(key: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
        value = names.get(key)
        if value is None:
            return default
        items = [value] if isinstance(value, str) else list(value)
        return tuple(str(item).strip().lower() for item in items if str(item).strip())

    declared = data.get("units", {})
    return FormMapping(
        urgent=lowered("urgent_production_issue", (URGENT_VARIABLE,)),
        project=lowered("project"),
        planned_date=lowered("planned_date"),
        resources={key: lowered(key) for key in RESOURCES},
        units={
            key: str(declared[key]).strip()
            for key in RESOURCES
            if str(declared.get(key, "")).strip()
        },
    )


def parse_checkbox(raw: object) -> bool | None:
    """True (checked) or False (unchecked) when the value says so, else None.

    ``None`` is *unanswered*: no stored answer, an empty one, or one that is not a checkbox's
    spelling. An unanswered form is not a normal one - the absence of an answer is not proof the
    box was left unchecked, because a request created outside the form (a script, an import)
    carries no answers at all - so the dashboard keeps the two apart.
    """
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return None
    cleaned = str(raw).strip().lower()
    if cleaned in _CHECKED:
        return True
    if cleaned in _UNCHECKED:
        return False
    return None


def convert_quantity(
    resource: str, number: str, unit: str | None, default_unit: str | None = None
) -> Decimal | None:
    """A quantity in the resource's canonical unit, or None when it cannot be converted exactly.

    A missing unit means ``default_unit`` when the variable's question states one (the mapping's
    ``units``), otherwise the canonical one - a form that says only ``8`` for CPU or ``50`` for
    storage is read in the unit the dashboard shows - while an unrecognised unit is a refusal,
    not a guess.
    """
    try:
        value = Decimal(number.replace(",", ""))
    except InvalidOperation:
        return None
    if value < 0:
        return None

    canonical = RESOURCES[resource]
    cleaned = (unit or default_unit or "").strip().lower()
    if resource == "cpu" and (not cleaned or cleaned in _CPU_UNITS):
        return value.quantize(_QUANTUM, rounding=ROUND_HALF_UP)

    if not cleaned:
        return value.quantize(_QUANTUM, rounding=ROUND_HALF_UP)
    factor = _BYTES.get(cleaned)
    if factor is None:
        return None
    converted = value * Decimal(factor) / Decimal(_CANONICAL_BYTES[canonical])
    return converted.quantize(_QUANTUM, rounding=ROUND_HALF_UP)


def parse_quantity_text(
    resource: str, text: str | None, default_unit: str | None = None
) -> Decimal | None:
    """A variable's value - ``50``, ``50 TB``, ``1,280 GB`` - in the resource's unit."""
    if text is None:
        return None
    match = _QUANTITY.match(text)
    if match is None:
        return None
    return convert_quantity(resource, match.group(1), match.group(2), default_unit)


def parse_description_resources(description: str | None) -> dict[str, Decimal]:
    """The resources the description's explicit block asks for, in canonical units.

    Only the lines directly under a ``משאבים מבוקשים:`` header count, and the block ends at the
    first line that is not a resource line. A resource named twice is ambiguous and dropped.
    """
    if not description:
        return {}
    found: dict[str, Decimal] = {}
    seen: set[str] = set()
    ambiguous: set[str] = set()
    inside = False
    for line in description.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not inside:
            inside = bool(_BLOCK_HEADER.match(line))
            continue
        if not line.strip():
            continue
        match = _BLOCK_LINE.match(line)
        if match is None:
            break
        resource = _BLOCK_LABELS[" ".join(match.group(1).lower().split())]
        if resource in seen:
            ambiguous.add(resource)
            continue
        seen.add(resource)
        quantity = convert_quantity(resource, match.group(2), match.group(3))
        if quantity is not None:
            found[resource] = quantity
    return {key: value for key, value in found.items() if key not in ambiguous}


def parse_project_from_title(title: str | None) -> str | None:
    """The project a request's title names, or None when it follows no known phrase."""
    if not title:
        return None
    match = _PROJECT_TITLE.search(" " + " ".join(title.split()))
    if match is None:
        return None
    name = match.group(1).strip()
    return name or None


def parse_date(raw: object) -> date | None:
    """A date from ``YYYY-MM-DD`` or a ServiceNow date-time; None when it is neither."""
    if raw is None:
        return None
    text = str(raw).strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


@dataclass(frozen=True)
class FormFacts:
    urgent: bool | None = None
    project: str | None = None
    project_source: str | None = None
    resources: dict[str, Decimal] = field(default_factory=dict)
    resources_source: str | None = None
    planned_date: date | None = None


def _first(variables: dict[str, str], names: tuple[str, ...]) -> str | None:
    for name in names:
        value = variables.get(name)
        if value is not None and value.strip():
            return value.strip()
    return None


def read_form(
    variables: dict[str, str],
    *,
    title: str | None,
    description: str | None,
    mapping: FormMapping,
) -> FormFacts:
    """Everything the form says, with where each part came from.

    ``variables`` are keyed by lower-cased variable name.
    """
    urgent = parse_checkbox(_first(variables, mapping.urgent))

    project = _first(variables, mapping.project)
    project_source = SOURCE_VARIABLES if project else None
    if project is None:
        project = parse_project_from_title(title)
        project_source = SOURCE_TITLE if project else None

    from_description = parse_description_resources(description)
    resources: dict[str, Decimal] = {}
    from_variables = False
    for key in RESOURCES:
        quantity = parse_quantity_text(
            key, _first(variables, mapping.resources.get(key, ())), mapping.units.get(key)
        )
        if quantity is not None:
            resources[key] = quantity
            from_variables = True
        elif key in from_description:
            resources[key] = from_description[key]
    source = None
    if resources:
        source = SOURCE_VARIABLES if from_variables else SOURCE_DESCRIPTION

    return FormFacts(
        urgent=urgent,
        project=project,
        project_source=project_source,
        resources=resources,
        resources_source=source,
        planned_date=parse_date(_first(variables, mapping.planned_date)),
    )


__all__ = [
    "RESOURCES",
    "SOURCE_DESCRIPTION",
    "SOURCE_TITLE",
    "SOURCE_VARIABLES",
    "URGENT_VARIABLE",
    "FormFacts",
    "FormMapping",
    "convert_quantity",
    "load_mapping",
    "parse_checkbox",
    "parse_date",
    "parse_description_resources",
    "parse_project_from_title",
    "parse_quantity_text",
    "read_form",
]
