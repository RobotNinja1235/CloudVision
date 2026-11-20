"""The registry: one file says what is read from ServiceNow and how a record is shown.

``config/servicenow_schema.toml`` is the single place a field, a choice list, a binding or a
visibility rule is declared. This module reads it, validates it, and answers the questions the rest
of CloudVision asks - which extra fields does this table's request carry, what does value ``4`` of
the incident impact mean, is this binding resolved in the live profile, should this field be shown
for this record - so that no module keeps a second copy.

**A profile is a declaration, not an inference.** ``company`` and ``pdi_demo`` are what the owner's
instance and the development PDI are known to be; which one is live follows ``DEPLOYMENT_PROFILE``
(or an explicit ``SERVICENOW_SCHEMA_PROFILE``), and is never guessed from what an instance answers.
Everything read under ``pdi_demo`` is demo data.

**A binding that is empty is unresolved, and stays that way.** A field with no technical name in
the evidence (the incident body, whose label the screenshots show and whose field they do not) is
catalogued with ``resolved = False``: it is never requested, never shown and never filled from a
neighbour. That is the difference between "not known yet" and a wrong answer that looks complete.

**Nothing is evaluated.** A ``show_when`` is data (``equals``, ``in``, ``is_empty``, ``all``,
``any``, ``not``), checked against a record's values by :func:`evaluate`; the file is never
executed, and a failure to load it is an error - never a request for every field.

**What the registry does not own.** Interval, strict single-request mode and page limit are
settings (one cadence for the whole system); the registry holds *what* is read, not *when*.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import logging
import re
import tomllib
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.paths import REPO_ROOT

logger = logging.getLogger(__name__)

REGISTRY_PATH = REPO_ROOT / "config" / "servicenow_schema.toml"

PROFILE_COMPANY = "company"
PROFILE_PDI = "pdi_demo"

SCHEMA_VERSION = 1

FIELD_TYPES = frozenset(
    {
        "string",
        "text",
        "html",
        "integer",
        "decimal",
        "boolean",
        "glide_date_time",
        "glide_date",
        "reference",
        "choice",
        "list",
    }
)

#: The ServiceNow internal type each registry type is converted as when it is stored in a typed
#: mirror column. A choice is stored as its raw text; the label is display.
SERVICENOW_TYPE: dict[str, str] = {
    "string": "string",
    "text": "string",
    "html": "html",
    "integer": "integer",
    "decimal": "decimal",
    "boolean": "boolean",
    "glide_date_time": "glide_date_time",
    "glide_date": "glide_date",
    "reference": "reference",
    "choice": "string",
    "list": "string",
}

EVIDENCE = frozenset(
    {
        "USER_CONFIRMED",
        "PHOTO_OBSERVED",
        "REPO_VERIFIED",
        "DEV_VERIFIED",
        "COMPANY_UNVERIFIED",
        "UNKNOWN",
    }
)

MANAGED_BY = frozenset({"registry", "plan", "code"})

#: Keys a field may carry; anything else is a typo, and a typo that is silently ignored is a field
#: that silently does nothing.
_FIELD_KEYS = frozenset(
    {
        "key",
        "source",
        "binding",
        "reference_path",
        "type",
        "store",
        "choices",
        "fetch",
        "show",
        "ai_expose",
        "order",
        "group",
        "show_when",
        "evidence",
        "note",
        "label_he",
        "masked",
        "profiles",
        "optional",
    }
)

#: A request-form variable asked for by name: ``variables.<name>`` and nothing deeper.
_VARIABLE_SOURCE = re.compile(r"^variables\.([A-Za-z0-9_]+)$")

_CONDITION_FIELD_OPS = ("equals", "not_equals", "in", "not_in", "is_empty", "is_not_empty")
_CONDITION_LOGIC = ("all", "any", "not")

_CREDENTIAL_WORDS = ("password", "token", "username", "secret")


class RegistryError(ValueError):
    """The registry file is not valid. Raised at load, never swallowed into a wide request."""


# --- conditions ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Condition:
    """One node of a ``show_when``: a field test, or ``all`` / ``any`` / ``not`` over children."""

    op: str
    field: str | None = None
    value: Any = None
    children: tuple[Condition, ...] = ()

    def fields(self) -> set[str]:
        found = {self.field} if self.field else set()
        for child in self.children:
            found |= child.fields()
        return found


def parse_condition(raw: Any, *, where: str = "show_when") -> Condition:
    """Build a condition from its TOML form, refusing anything that is not one of the few forms."""
    if not isinstance(raw, Mapping):
        raise RegistryError(f"{where}: a condition is a table, got {type(raw).__name__}")
    keys = set(raw)
    logic = keys & set(_CONDITION_LOGIC)
    if logic:
        if len(logic) != 1 or len(keys) != 1:
            raise RegistryError(f"{where}: {sorted(keys)} - use exactly one of all/any/not")
        op = next(iter(logic))
        body = raw[op]
        if op == "not":
            return Condition(op="not", children=(parse_condition(body, where=f"{where}.not"),))
        if not isinstance(body, list) or not body:
            raise RegistryError(f"{where}.{op}: expected a non-empty list of conditions")
        return Condition(
            op=op,
            children=tuple(
                parse_condition(item, where=f"{where}.{op}[{index}]")
                for index, item in enumerate(body)
            ),
        )
    name = raw.get("field")
    if not isinstance(name, str) or not name:
        raise RegistryError(f"{where}: a field condition needs `field`")
    tests = [key for key in _CONDITION_FIELD_OPS if key in raw]
    unknown = keys - {"field", *_CONDITION_FIELD_OPS}
    if len(tests) != 1 or unknown:
        raise RegistryError(
            f"{where}: field {name!r} needs exactly one of {list(_CONDITION_FIELD_OPS)}"
            + (f" (unknown keys {sorted(unknown)})" if unknown else "")
        )
    op = tests[0]
    value = raw[op]
    if op in ("in", "not_in") and not isinstance(value, list):
        raise RegistryError(f"{where}: `{op}` takes a list")
    if op in ("is_empty", "is_not_empty") and value is not True:
        raise RegistryError(f"{where}: write `{op} = true`")
    return Condition(op=op, field=name, value=value)


def is_blank(value: Any) -> bool:
    """Whether a value is empty for *display*: absent, or text with nothing in it.

    ``0``, ``False`` and ``"0"`` are answers and are never blank. An empty list or mapping is blank;
    a mapping that carries a ``value`` or a ``label`` is judged by those.
    """
    if value is None:
        return True
    if isinstance(value, bool | int | float | Decimal):
        return False
    if isinstance(value, str):
        return not _strip_markup(value).strip()
    if isinstance(value, list | tuple | set | frozenset):
        return all(is_blank(item) for item in value) if value else True
    if isinstance(value, Mapping):
        if not value:
            return True
        parts = [value.get(name) for name in ("value", "label", "values") if name in value]
        return all(is_blank(part) for part in parts) if parts else False
    return False


_TAGS = re.compile(r"<[^>]*>")
_ENTITIES = re.compile(r"&(?:nbsp|#160|#xa0);", re.IGNORECASE)


def _strip_markup(text: str) -> str:
    """Text with tags and non-breaking spaces removed - what a person would see of it."""
    return _ENTITIES.sub(" ", _TAGS.sub("", text)).replace(" ", " ")


def comparable(value: Any) -> Any:
    """A value reduced to what a condition compares: the raw side of a choice or reference."""
    if isinstance(value, Mapping):
        if "value" in value:
            return comparable(value["value"])
        if "values" in value:
            return [comparable(item) for item in value["values"]]
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float | Decimal):
        return str(value)
    return value


def _same(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if left is None or right is None:
        return left is right
    return str(left) == str(right)


def evaluate(condition: Condition | None, values: Mapping[str, Any]) -> bool:
    """Check a condition against a record's values (keyed by semantic key). ``None`` is true."""
    if condition is None:
        return True
    op = condition.op
    if op == "all":
        return all(evaluate(child, values) for child in condition.children)
    if op == "any":
        return any(evaluate(child, values) for child in condition.children)
    if op == "not":
        return not evaluate(condition.children[0], values)
    value = values.get(condition.field or "")
    if op == "is_empty":
        return is_blank(value)
    if op == "is_not_empty":
        return not is_blank(value)
    current = comparable(value)
    items = current if isinstance(current, list) else [current]
    if op == "equals":
        return any(_same(item, condition.value) for item in items)
    if op == "not_equals":
        return not any(_same(item, condition.value) for item in items)
    wanted = list(condition.value or [])
    if op == "in":
        return any(_same(item, target) for item in items for target in wanted)
    if op == "not_in":
        return not any(_same(item, target) for item in items for target in wanted)
    raise RegistryError(f"unknown condition op {op!r}")  # pragma: no cover - parse refuses it


# --- choices ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ChoiceValue:
    value: str
    label: str
    label_he: str | None = None
    key: str | None = None
    rank: int | None = None

    def text(self, *, hebrew: bool = False) -> str:
        return (self.label_he or self.label) if hebrew else self.label


@dataclass(frozen=True)
class ChoiceSet:
    """A choice list for the live profile. Empty when this profile declares none."""

    name: str
    values: Mapping[str, ChoiceValue]
    declared: bool = True

    def get(self, value: Any) -> ChoiceValue | None:
        if value is None:
            return None
        return self.values.get(str(value).strip())

    def label(self, value: Any, *, hebrew: bool = False) -> str | None:
        found = self.get(value)
        return found.text(hebrew=hebrew) if found else None

    def key(self, value: Any) -> str | None:
        found = self.get(value)
        return found.key if found else None

    def rank(self, value: Any) -> int | None:
        found = self.get(value)
        return found.rank if found else None

    def values_for_key(self, key: str) -> list[str]:
        """Every stored value whose ``key`` is this one (a label two values share)."""
        return [item.value for item in self.values.values() if item.key == key]

    def labels(self, *, hebrew: bool = False) -> dict[str, str]:
        return {value: item.text(hebrew=hebrew) for value, item in self.values.items()}


# --- fields and sources -------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldDef:
    key: str
    type: str
    store_kind: str  # "column" | "attributes"
    store_name: str  # the column, or the attribute key
    label_he: str
    #: The physical field or dot-walked path asked for in the live profile; None = unresolved.
    source: str | None
    binding: str | None = None
    choices: str | None = None
    fetch: bool = True
    show: bool = False
    ai_expose: bool = False
    order: int = 1000
    group: str = "other"
    show_when: Condition | None = None
    evidence: str = "UNKNOWN"
    note: str = ""
    masked: bool = False
    profiles: tuple[str, ...] = ()
    #: A typed column the instance may not have (a company field absent from the PDI): a response
    #: that does not carry it leaves the stored value alone.
    optional: bool = False

    @property
    def resolved(self) -> bool:
        return self.source is not None

    @property
    def requested(self) -> bool:
        """Whether the read asks ServiceNow for this field."""
        return self.fetch and self.resolved

    @property
    def is_attribute(self) -> bool:
        return self.store_kind == "attributes"

    @property
    def is_dot_path(self) -> bool:
        return bool(self.source and "." in self.source)


@dataclass(frozen=True)
class SourceDef:
    key: str
    table: str
    dataset: str
    managed_by: str
    enabled: bool
    request_budget: int
    cursor_field: str
    required_fields: tuple[str, ...]
    fields: tuple[FieldDef, ...]
    excluded: Mapping[str, str]
    exclude_states: tuple[str, ...]
    extra: Mapping[str, Any] = field(default_factory=dict)

    def field(self, key: str) -> FieldDef:
        for item in self.fields:
            if item.key == key:
                return item
        raise KeyError(f"{self.key}: no field {key!r}")

    def has_field(self, key: str) -> bool:
        return any(item.key == key for item in self.fields)

    # -- what the request carries ----------------------------------------------------------------

    def attribute_fields(self) -> tuple[FieldDef, ...]:
        """The fields kept under ``attributes`` that the read asks for."""
        return tuple(item for item in self.fields if item.is_attribute and item.requested)

    def extra_request_fields(self) -> list[str]:
        """Names to add to the table's ``sysparm_fields``: the registry's own, deduplicated."""
        seen: dict[str, None] = {}
        for item in self.attribute_fields():
            assert item.source is not None
            seen.setdefault(item.source, None)
        return list(seen)

    def variable_attributes(self) -> dict[str, str]:
        """Attribute key -> lower-cased catalogue-variable name, for the attribute fields the read
        asks for as ``variables.<name>`` (a variable by name; a deeper path is not a variable).

        These are the answers of a request's form that ride the request's own read, instead of a
        read of the variable tables of their own. The record-facts step turns them into facts.
        """
        found: dict[str, str] = {}
        for item in self.attribute_fields():
            match = _VARIABLE_SOURCE.match(item.source or "")
            if match:
                found[item.store_name] = match.group(1).lower()
        return found

    def column_fields(self) -> tuple[FieldDef, ...]:
        return tuple(
            item for item in self.fields if item.store_kind == "column" and item.store_name
        )

    def excluded_columns(self) -> frozenset[str]:
        """Mirror columns that are no longer asked for (``fetch = false`` on a column field)."""
        return frozenset(
            item.store_name for item in self.column_fields() if not item.fetch and item.resolved
        )

    def column_types(self) -> dict[str, str]:
        """Typed mirror column -> ServiceNow internal type, for the registry's declared columns."""
        return {
            item.store_name: SERVICENOW_TYPE[item.type]
            for item in self.column_fields()
            if item.fetch
        }

    def optional_columns(self) -> frozenset[str]:
        """Typed columns an instance may lack: left alone when a response does not carry them."""
        return frozenset(item.store_name for item in self.column_fields() if item.optional)

    def needs_display_values(self) -> bool:
        """Whether a field this read asks for is a reference, choice or list - kept with its label,
        which only the two-sided ``sysparm_display_value=all`` form carries."""
        return any(item.type in ("reference", "choice", "list") for item in self.attribute_fields())

    def choice_names(self) -> frozenset[str]:
        return frozenset(item.choices for item in self.fields if item.choices)

    def shown_fields(self) -> tuple[FieldDef, ...]:
        return tuple(
            sorted(
                (item for item in self.fields if item.show and item.resolved and item.fetch),
                key=lambda item: (item.order, item.key),
            )
        )

    def unresolved_fields(self) -> tuple[FieldDef, ...]:
        return tuple(item for item in self.fields if not item.resolved)

    def hidden_state_values(self) -> frozenset[str]:
        return frozenset(self.exclude_states)

    def plan(self, name: str, default: Any = None) -> Any:
        return self.extra.get(name, default)


@dataclass(frozen=True)
class Registry:
    schema_version: int
    profile: str
    trust: str
    description: str
    bindings: Mapping[str, str]
    choices: Mapping[str, ChoiceSet]
    sources: Mapping[str, SourceDef]
    path: Path | None = None

    def source(self, key: str) -> SourceDef:
        try:
            return self.sources[key]
        except KeyError:
            raise KeyError(f"the registry has no source {key!r}") from None

    def source_for_table(self, table: str) -> SourceDef | None:
        """The source whose registry fields shape this mirror's one read, or None.

        A registry-managed table, or a code-managed one that adds `attributes` fields to its
        fixed contract (``change_request``). A code-managed table with no such fields has none.
        """
        for item in self.sources.values():
            if item.table != table:
                continue
            if item.managed_by == "registry" or (item.managed_by == "code" and item.fields):
                return item
        return None

    def choice_set(self, name: str) -> ChoiceSet:
        try:
            return self.choices[name]
        except KeyError:
            raise KeyError(f"the registry has no choice set {name!r}") from None

    def binding(self, name: str) -> str | None:
        value = self.bindings.get(name, "")
        return value or None

    def is_demo(self) -> bool:
        return self.trust == "demo_only"


# --- loading ------------------------------------------------------------------------------------


def _profile_name(settings: Any) -> str:
    explicit = (getattr(settings, "servicenow_schema_profile", None) or "").strip()
    if explicit:
        return explicit
    deployment = str(getattr(settings, "deployment_profile", "development")).lower()
    return PROFILE_COMPANY if deployment.endswith("company") else PROFILE_PDI


def _reject_credentials(raw: Mapping[str, Any], where: Path) -> None:
    """Refuse a credential-like *key*: this file holds schema mapping only.

    Values are not judged - the masked-name patterns are words like ``password`` on purpose.
    """
    for key in _walk_keys(raw):
        lowered = key.lower()
        if any(word in lowered for word in _CREDENTIAL_WORDS):
            raise RegistryError(
                f"{where.name} has a credential-like key ({key!r}); this file holds schema "
                "mapping only"
            )


def _walk_keys(node: Any) -> Iterable[str]:
    if isinstance(node, Mapping):
        for key, value in node.items():
            yield str(key)
            yield from _walk_keys(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_keys(item)


def _resolve_choices(raw_choices: Mapping[str, Any], profile: str) -> dict[str, ChoiceSet]:
    resolved: dict[str, ChoiceSet] = {}
    for name, by_profile in raw_choices.items():
        if not isinstance(by_profile, Mapping):
            raise RegistryError(f"choices.{name}: expected tables per profile")
        chosen = by_profile.get(profile)
        declared = chosen is not None
        if chosen is None:
            chosen = by_profile.get("default")
            declared = chosen is not None
        values: dict[str, ChoiceValue] = {}
        for value, entry in (chosen or {}).items():
            if not isinstance(entry, Mapping) or "label" not in entry:
                raise RegistryError(f"choices.{name}.{value}: expected {{ label = ... }}")
            rank = entry.get("rank")
            if rank is not None and not isinstance(rank, int):
                raise RegistryError(f"choices.{name}.{value}: rank must be an integer")
            values[str(value)] = ChoiceValue(
                value=str(value),
                label=str(entry["label"]),
                label_he=str(entry["label_he"]) if entry.get("label_he") else None,
                key=str(entry["key"]) if entry.get("key") else None,
                rank=rank,
            )
        resolved[name] = ChoiceSet(name=name, values=values, declared=declared)
    return resolved


def _resolve_field(
    raw: Mapping[str, Any], *, source_key: str, bindings: Mapping[str, str], profile: str
) -> FieldDef:
    where = f"sources.{source_key}.fields[{raw.get('key', '?')}]"
    unknown = set(raw) - _FIELD_KEYS
    if unknown:
        raise RegistryError(f"{where}: unknown key(s) {sorted(unknown)}")
    for needed in ("key", "type", "store"):
        if needed not in raw:
            raise RegistryError(f"{where}: missing `{needed}`")
    key = str(raw["key"])
    ftype = str(raw["type"])
    if ftype not in FIELD_TYPES:
        raise RegistryError(f"{where}: type {ftype!r} is not one of {sorted(FIELD_TYPES)}")
    evidence = str(raw.get("evidence", "UNKNOWN"))
    if evidence not in EVIDENCE:
        raise RegistryError(f"{where}: evidence {evidence!r} is not one of {sorted(EVIDENCE)}")
    if ("source" in raw) == ("binding" in raw):
        raise RegistryError(f"{where}: give exactly one of `source` and `binding`")

    binding = str(raw["binding"]) if "binding" in raw else None
    source: str | None
    if binding is not None:
        if binding not in bindings:
            raise RegistryError(f"{where}: binding {binding!r} is not declared in the profile")
        base = bindings[binding].strip()
        path = str(raw["reference_path"]).strip() if raw.get("reference_path") else ""
        source = (f"{base}.{path}" if path else base) if base else None
    else:
        source = str(raw["source"]).strip() or None
        if raw.get("reference_path"):
            raise RegistryError(f"{where}: `reference_path` goes with `binding`")

    store = str(raw["store"])
    if store == "attributes":
        store_kind, store_name = "attributes", key
    elif store.startswith("column:") and len(store) > len("column:"):
        store_kind, store_name = "column", store.split(":", 1)[1]
        if store_name == "@binding":
            if binding is None:
                raise RegistryError(f"{where}: `column:@binding` needs a `binding`")
            if source and "." in source:
                raise RegistryError(f"{where}: `column:@binding` needs a plain column name")
            # The column is whatever the binding names in this profile; none when unresolved.
            store_name = source or ""
    else:
        raise RegistryError(f"{where}: store must be `attributes` or `column:<name>`")

    show_when = None
    if "show_when" in raw:
        show_when = parse_condition(raw["show_when"], where=f"{where}.show_when")
    order = raw.get("order", 1000)
    if not isinstance(order, int):
        raise RegistryError(f"{where}: order must be an integer")
    profiles = tuple(str(item) for item in raw.get("profiles", ()))
    return FieldDef(
        key=key,
        type=ftype,
        store_kind=store_kind,
        store_name=store_name,
        label_he=str(raw.get("label_he", key)),
        source=source if (not profiles or profile in profiles) else None,
        binding=binding,
        choices=str(raw["choices"]) if raw.get("choices") else None,
        fetch=bool(raw.get("fetch", True)),
        show=bool(raw.get("show", False)),
        ai_expose=bool(raw.get("ai_expose", False)),
        order=order,
        group=str(raw.get("group", "other")),
        show_when=show_when,
        evidence=evidence,
        note=str(raw.get("note", "")),
        masked=bool(raw.get("masked", False)),
        profiles=profiles,
        optional=bool(raw.get("optional", False)),
    )


_SOURCE_BASE_KEYS = frozenset(
    {
        "table",
        "dataset",
        "managed_by",
        "enabled",
        "enabled_profiles",
        "request_budget",
        "cursor_field",
        "required_fields",
        "fields",
        "excluded",
        "visibility",
    }
)


def _resolve_source(
    key: str, raw: Mapping[str, Any], *, bindings: Mapping[str, str], profile: str
) -> SourceDef:
    where = f"sources.{key}"
    for needed in ("table", "dataset", "managed_by"):
        if needed not in raw:
            raise RegistryError(f"{where}: missing `{needed}`")
    managed_by = str(raw["managed_by"])
    if managed_by not in MANAGED_BY:
        raise RegistryError(
            f"{where}: managed_by {managed_by!r} is not one of {sorted(MANAGED_BY)}"
        )
    budget = raw.get("request_budget", 1)
    if not isinstance(budget, int) or budget < 0:
        raise RegistryError(f"{where}: request_budget must be a non-negative integer")
    raw_fields = raw.get("fields", [])
    if managed_by == "registry" or (managed_by == "code" and raw_fields):
        if not isinstance(raw_fields, list) or not all(isinstance(i, Mapping) for i in raw_fields):
            raise RegistryError(f"{where}: `fields` is a list of [[...fields]] tables")
        fields = tuple(
            _resolve_field(item, source_key=key, bindings=bindings, profile=profile)
            for item in raw_fields
        )
        if managed_by == "code":
            # A code-managed source (the Change mirror, whose typed columns are an exhaustive
            # contract) may still carry the owner's added form fields - as `attributes` only.
            # A typed column is the code's to declare.
            typed = [item.key for item in fields if item.store_kind != "attributes"]
            if typed:
                raise RegistryError(
                    f"{where}: a code-managed source may add only `attributes` fields; "
                    f"{typed} would be typed columns, which belong to the code"
                )
    else:
        fields = ()
    keys = [item.key for item in fields]
    if len(keys) != len(set(keys)):
        duplicates = sorted({item for item in keys if keys.count(item) > 1})
        raise RegistryError(f"{where}: duplicate field key(s) {duplicates}")
    for item in fields:
        if item.show_when is not None:
            missing = sorted(item.show_when.fields() - set(keys))
            if missing:
                raise RegistryError(
                    f"{where}.{item.key}: show_when refers to unknown field(s) {missing}"
                )
    visibility = raw.get("visibility") or {}
    states = tuple(str(value) for value in visibility.get("exclude_states", ()))
    required = tuple(str(value) for value in raw.get("required_fields", ()))
    cursor = str(raw.get("cursor_field", "sys_updated_on"))
    if managed_by == "registry" and cursor not in {item.source for item in fields} | set(required):
        # The cursor field must be something the request really carries.
        required = tuple(dict.fromkeys((*required, cursor)))
    excluded = {str(name): str(reason) for name, reason in (raw.get("excluded") or {}).items()}
    extra = {name: value for name, value in raw.items() if name not in _SOURCE_BASE_KEYS}
    return SourceDef(
        key=key,
        table=str(raw["table"]),
        dataset=str(raw["dataset"]),
        managed_by=managed_by,
        # ``enabled_profiles`` switches a source on for those profiles only, whatever ``enabled``
        # says for the others (a read the demonstration makes and the company has not approved).
        enabled=bool(raw.get("enabled", True))
        or profile in [str(name) for name in raw.get("enabled_profiles", ())],
        request_budget=budget,
        cursor_field=cursor,
        required_fields=required,
        fields=fields,
        excluded=excluded,
        exclude_states=states,
        extra=extra,
    )


def load_registry(path: Path | None = None, profile: str | None = None) -> Registry:
    """Read, validate and resolve the registry for one profile."""
    target = path or REGISTRY_PATH
    if not target.exists():
        raise RegistryError(f"no ServiceNow schema registry at {target}")
    with target.open("rb") as handle:
        try:
            raw = tomllib.load(handle)
        except tomllib.TOMLDecodeError as exc:
            raise RegistryError(f"{target.name} is not valid TOML: {exc}") from exc
    _reject_credentials(raw, target)
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise RegistryError(
            f"{target.name}: schema_version {raw.get('schema_version')!r}, this build reads "
            f"{SCHEMA_VERSION}"
        )
    chosen = profile or _profile_name(get_settings())
    profiles = raw.get("profiles") or {}
    if chosen not in profiles:
        raise RegistryError(f"profile {chosen!r} is not declared (known: {sorted(profiles)})")
    declared = profiles[chosen]
    bindings = {str(name): str(value) for name, value in (declared.get("bindings") or {}).items()}
    # Every profile must declare the same bindings, so a field can never be bound in one
    # environment and silently absent from the other's file.
    all_bindings = {name for item in profiles.values() for name in (item.get("bindings") or {})}
    missing = sorted(all_bindings - set(bindings))
    if missing:
        raise RegistryError(f"profile {chosen!r} does not declare binding(s) {missing}")

    choices = _resolve_choices(raw.get("choices") or {}, chosen)
    sources = {
        str(key): _resolve_source(str(key), body, bindings=bindings, profile=chosen)
        for key, body in (raw.get("sources") or {}).items()
    }
    problems: list[str] = []
    for source in sources.values():
        for item in source.fields:
            if item.choices and item.choices not in choices:
                problems.append(f"{source.key}.{item.key}: unknown choice set {item.choices!r}")
    if problems:
        raise RegistryError("; ".join(problems))
    return Registry(
        schema_version=int(raw["schema_version"]),
        profile=chosen,
        trust=str(declared.get("trust", "demo_only")),
        description=str(declared.get("description", "")),
        bindings=bindings,
        choices=choices,
        sources=sources,
        path=target,
    )


@functools.lru_cache(maxsize=8)
def _cached(path: str, profile: str) -> Registry:
    return load_registry(Path(path), profile)


_override: Registry | None = None


def get_registry() -> Registry:
    """The registry for the live profile, loaded once per (file, profile)."""
    if _override is not None:
        return _override
    return _cached(str(REGISTRY_PATH), _profile_name(get_settings()))


def clear_cache() -> None:
    _cached.cache_clear()


@contextlib.contextmanager
def use_registry(registry: Registry | None = None, **changes: Any) -> Iterator[Registry]:
    """Make ``registry`` (or the live one with ``changes`` applied) the answer for a block.

    ``changes`` replaces whole sources: ``use_registry(request_variables=replace(source, ...))``.
    For tests and for a deliberate comparison; nothing in the application calls it.
    """
    global _override
    base = registry or get_registry()
    if changes:
        sources = dict(base.sources)
        sources.update(changes)
        base = dataclasses.replace(base, sources=sources)
    previous = _override
    _override = base
    try:
        yield base
    finally:
        _override = previous


# --- what the mirror read asks of the registry ---------------------------------------------------


def mirror_source(table: str) -> SourceDef | None:
    """The registry source that governs a mirror table's read, or None for a code-managed one
    that adds no fields of its own (see :meth:`Registry.source_for_table`)."""
    return get_registry().source_for_table(table)


def sources_of_table(table: str) -> list[SourceDef]:
    """Every registry source that reads ``table``, whoever manages it."""
    return [item for item in get_registry().sources.values() if item.table == table]


def table_enabled(table: str) -> bool:
    """Whether the hourly read asks the instance for ``table``.

    True for a table no source names (nothing says it is off) and for one with an enabled source;
    False only when every source that names it is switched off (``enabled = false``, the owner's
    cancellation of a read - ``sys_user_group`` since 2026-11-07).
    """
    found = sources_of_table(table)
    return not found or any(item.enabled for item in found)


def refresh_every_hours(table: str) -> float | None:
    """How seldom the scheduled cycle reads ``table``, in hours; None for the hourly rhythm.

    A table the owner asked to be read less often than every round (the service catalogue, weekly)
    says so in the registry (``refresh_every_hours``). It is the same delta read from the stored
    position, only left out of the rounds in between; an operator's own run ignores it.
    """
    for item in sources_of_table(table):
        value = item.plan("refresh_every_hours")
        if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
            return float(value)
    return None


def derived_from(table: str) -> tuple[str, ...]:
    """The tables whose records give ``table`` its content, when it is not read from the instance.

    ``sys_user_group`` since 2026-11-07: its names come with the records of the incident, problem
    and request tables (``assignment_group_ref``), so the registry names those tables. Empty for a
    table that is read (or that is simply off).
    """
    if table_enabled(table):
        return ()
    for item in sources_of_table(table):
        value = item.plan("derived_from")
        if isinstance(value, list | tuple):
            return tuple(str(name) for name in value)
    return ()


def column_types_of(table: str) -> dict[str, str]:
    source = mirror_source(table)
    return source.column_types() if source else {}


def extra_request_fields(table: str) -> list[str]:
    source = mirror_source(table)
    return source.extra_request_fields() if source else []


def excluded_columns(table: str) -> frozenset[str]:
    source = mirror_source(table)
    return source.excluded_columns() if source else frozenset()


def optional_columns(table: str) -> frozenset[str]:
    source = mirror_source(table)
    return source.optional_columns() if source else frozenset()


def needs_display_values(table: str) -> bool:
    source = mirror_source(table)
    return source.needs_display_values() if source else False


# --- attribute extraction -----------------------------------------------------------------------

_TRUE = {"true", "1"}
_FALSE = {"false", "0"}


def _raw_and_display(payload: Any) -> tuple[Any, Any]:
    """The raw and the display side of one response field, whatever shape it arrived in."""
    if isinstance(payload, Mapping) and "value" in payload:
        return payload.get("value"), payload.get("display_value")
    return payload, None


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text.strip() else None


#: The flag on an attribute whose value the instance sent in a shape its declared type cannot read
#: (a date and a time in a date field, words in an integer). The value stays the text it arrived
#: as - it is never guessed, never turned into ``0`` - and the flag travels with it.
QUALITY_UNREADABLE = "unreadable"

#: (table, key) pairs already named in the log, so a thousand such rows say it once.
_REPORTED_UNREADABLE: set[tuple[str, str]] = set()


def unreadable_attribute(payload: Any) -> dict[str, Any]:
    """What is stored when a response field cannot be read as its declared type."""
    raw, _display = _raw_and_display(payload)
    return {"value": _text(raw), "quality": QUALITY_UNREADABLE}


def is_unreadable(stored: Any) -> bool:
    """Whether a stored attribute is a value kept as text because its type could not read it."""
    return isinstance(stored, Mapping) and stored.get("quality") == QUALITY_UNREADABLE


def normalise_attribute(item: FieldDef, payload: Any) -> Any:
    """One response field as the JSON value stored under ``attributes`` (``None`` = empty).

    The raw side is the authority and the display side rides next to it for choices and references,
    so the instance's own label survives without becoming the value. ``0`` and ``false`` stay.
    """
    raw, display = _raw_and_display(payload)
    kind = item.type
    if kind in ("string", "text", "html"):
        return _text(raw)
    if kind == "integer":
        text = _text(raw)
        return int(str(text).strip()) if text is not None else None
    if kind == "decimal":
        text = _text(raw)
        return str(Decimal(str(text).strip())) if text is not None else None
    if kind == "boolean":
        text = _text(raw)
        if text is None:
            return None
        lowered = text.strip().lower()
        if lowered in _TRUE:
            return True
        if lowered in _FALSE:
            return False
        return None
    if kind == "glide_date_time":
        from app.services.servicenow.conversion import parse_servicenow_datetime

        moment = parse_servicenow_datetime(raw)
        return moment.isoformat() if moment else None
    if kind == "glide_date":
        from app.services.servicenow.conversion import parse_servicenow_date

        day = parse_servicenow_date(raw)
        return day.isoformat() if day else None
    if kind in ("reference", "choice"):
        value = _text(raw)
        label = _text(display)
        if value is None and label is None:
            return None
        return {"value": value, "label": label if label != value else None}
    if kind == "list":
        value_text = _text(raw)
        if value_text is None and _text(display) is None:
            return None
        values = [part.strip() for part in (value_text or "").split(",") if part.strip()]
        return {"values": values, "label": _text(display)}
    raise RegistryError(f"cannot store type {kind!r}")  # pragma: no cover - the loader refuses it


def extract_attributes(source: SourceDef, record: Mapping[str, Any]) -> dict[str, Any]:
    """The ``attributes`` update of one response record: only keys the response carried.

    A field the instance did not return (it has no such field, or the account cannot read it) is
    absent from the result and so leaves the stored value alone; one it returned empty is present
    as ``None`` and clears it.

    **One odd value never stops a table.** A registry attribute is optional by nature: when the
    instance sends one in a shape its declared type cannot read (the development PDI keeps a
    date-and-time where the photographed company field is a date), that field alone is kept as the
    text it arrived as, flagged :data:`QUALITY_UNREADABLE`, and the rest of the record - and of the
    table - goes on. Before this, one such value failed the whole ``problem`` read every hour for
    two days and left its watermark where it was. Only the table, the field and the declared type
    are logged, once: never the value, which can carry customer text. A required clock or identity
    is not an attribute and is not handled here.
    """
    found: dict[str, Any] = {}
    for item in source.attribute_fields():
        assert item.source is not None
        if item.source not in record:
            continue
        try:
            found[item.store_name] = normalise_attribute(item, record[item.source])
        except (ValueError, TypeError, ArithmeticError):
            found[item.store_name] = unreadable_attribute(record[item.source])
            mark = (source.table, item.key)
            if mark not in _REPORTED_UNREADABLE:
                _REPORTED_UNREADABLE.add(mark)
                logger.warning(
                    "registry attribute %s.%s could not be read as %s; kept as text and flagged",
                    source.table,
                    item.key,
                    item.type,
                )
    return found


# --- effective ladders ------------------------------------------------------------------------


def state_labels(source_key: str, *, hebrew: bool) -> dict[int, str]:
    """``state`` value -> label for a source, from its ``state`` field's choice set."""
    registry = get_registry()
    item = registry.source(source_key).field("state")
    if not item.choices:
        return {}
    labels = registry.choice_set(item.choices).labels(hebrew=hebrew)
    return {int(value): text for value, text in labels.items() if str(value).lstrip("-").isdigit()}


def _json_scalar(value: Any) -> Any:  # pragma: no cover - small helper for exporters
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


__all__ = [
    "EVIDENCE",
    "FIELD_TYPES",
    "PROFILE_COMPANY",
    "PROFILE_PDI",
    "QUALITY_UNREADABLE",
    "REGISTRY_PATH",
    "SCHEMA_VERSION",
    "SERVICENOW_TYPE",
    "ChoiceSet",
    "ChoiceValue",
    "Condition",
    "FieldDef",
    "Registry",
    "RegistryError",
    "SourceDef",
    "clear_cache",
    "comparable",
    "derived_from",
    "evaluate",
    "extract_attributes",
    "get_registry",
    "is_blank",
    "is_unreadable",
    "load_registry",
    "normalise_attribute",
    "parse_condition",
    "refresh_every_hours",
    "sources_of_table",
    "state_labels",
    "table_enabled",
    "unreadable_attribute",
    "use_registry",
]
