"""Reading ServiceNow in batches, without ever writing to it.

The request-shaped helpers the two ServiceNow steps share. Every read goes through the one
client, which refuses anything that is not a GET and anything outside a synchronisation context;
nothing here can widen that.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from typing import Any

#: ServiceNow's own page for a Table API read. Large enough that a batch is one page.
PAGE_SIZE = 1000


def reference_value(value: Any) -> str | None:
    """The sys_id of a reference field, whichever shape the API returned it in."""
    if isinstance(value, dict):
        value = value.get("value")
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def text_value(value: Any) -> str | None:
    """A plain field's text, whichever shape the API returned it in."""
    if isinstance(value, dict):
        value = value.get("value")
    if value is None:
        return None
    return str(value)


def chunked[T](items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def in_clause(field: str, values: Iterable[str]) -> str:
    """``fieldINa,b,c``.

    The identities are sys_ids, and a value that is not purely alphanumeric is refused rather
    than pasted into an encoded query: a comma or a ``^`` in it would be a second condition.
    """
    identities = list(values)
    for identity in identities:
        if not identity.isalnum():
            raise ValueError(f"not a ServiceNow identity: {identity!r}")
    return f"{field}IN{','.join(identities)}"


__all__ = ["PAGE_SIZE", "chunked", "in_clause", "reference_value", "text_value"]
