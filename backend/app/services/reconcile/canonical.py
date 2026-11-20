"""Canonical forms and deep comparison of values (reconcile, versioned).

``CANON_VERSION`` names these rules; a report states it, and a change to any rule is a new version.
The rules never discard meaning:

* ``NULL``, a missing JSON key, ``''``, ``false`` and ``0`` are five different things;
* a number is compared as an exact decimal and never against a string (``"110"`` is not ``110``
  unless the column is numeric on both sides);
* an instant is compared as an instant in UTC - the zone it is displayed in is not part of it;
* an interval is compared by its length, never as a time of day;
* text is compared exactly: no strip, no case folding, no truncation (a phone number keeps its
  leading zero and its prefix);
* bytes are compared by length and SHA-256;
* a list is compared in order, a mapping by key (order of keys is not information);
* ``bool`` and ``int`` are different types.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

CANON_VERSION = "canon-1"

KIND_VALUE = "value"
KIND_TYPE = "type"
KIND_MISSING_OLD = "key_only_in_new"
KIND_MISSING_NEW = "key_only_in_old"
KIND_LENGTH = "array_length"


@dataclass(frozen=True)
class Difference:
    path: str
    kind: str
    old: Any
    new: Any


def canonical(value: Any) -> Any:
    """A JSON-safe, comparison-ready form of one database or JSON value."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, Decimal):
        # Exact numeric equality: 110, 110.0 and 110.000 are one number.
        text = format(value.normalize(), "f")
        return {"$num": "0" if text in ("-0", "") else text}
    if isinstance(value, float):
        return {"$num": format(Decimal(repr(value)).normalize(), "f")}
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return {"$naive_datetime": value.isoformat(timespec="microseconds")}
        return {"$instant": value.astimezone(UTC).isoformat(timespec="microseconds")}
    if isinstance(value, timedelta):
        return {
            "$interval_us": (value.days * 86400 + value.seconds) * 1_000_000 + value.microseconds
        }
    if isinstance(value, bytes | bytearray | memoryview):
        raw = bytes(value)
        return {"$bytes": {"len": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}}
    if isinstance(value, dict):
        return {str(key): canonical(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [canonical(item) for item in value]
    if hasattr(value, "isoformat"):  # date
        return {"$date": value.isoformat()}
    return {"$repr": repr(value)}


def _type_name(value: Any) -> str:
    if isinstance(value, dict):
        return "object" if not any(key.startswith("$") for key in value) else next(iter(value))
    if isinstance(value, list):
        return "array"
    if value is None:
        return "null"
    return type(value).__name__


def diff(old: Any, new: Any, path: str = "") -> list[Difference]:
    """Every difference between two canonical values, with its path. Never stops at the first."""
    if (
        isinstance(old, dict)
        and isinstance(new, dict)
        and _type_name(old) == _type_name(new) == "object"
    ):
        found: list[Difference] = []
        for key in sorted(set(old) | set(new)):
            here = f"{path}.{key}" if path else key
            if key not in new:
                found.append(Difference(here, KIND_MISSING_NEW, old[key], None))
            elif key not in old:
                found.append(Difference(here, KIND_MISSING_OLD, None, new[key]))
            else:
                found += diff(old[key], new[key], here)
        return found
    if isinstance(old, list) and isinstance(new, list):
        found = []
        if len(old) != len(new):
            found.append(Difference(path or "$", KIND_LENGTH, len(old), len(new)))
        for index, (left, right) in enumerate(zip(old, new, strict=False)):
            found += diff(left, right, f"{path}[{index}]")
        return found
    if _type_name(old) != _type_name(new):
        return [Difference(path or "$", KIND_TYPE, old, new)]
    if old != new:
        return [Difference(path or "$", KIND_VALUE, old, new)]
    return []


def fingerprint(values: list[Any]) -> str:
    """A stable digest of canonical values (for input integrity, never for deciding equality)."""
    import json

    payload = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
