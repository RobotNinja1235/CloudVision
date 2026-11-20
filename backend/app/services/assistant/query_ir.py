"""The shape of a structured question: a closed language of predicates, with no SQL in it.

What the assistant may ask the database is a tree. A leaf is one comparison - a field, an
operator from a short list, a value - and a node joins leaves with ``all`` (AND) or ``any`` (OR).
That is the whole language. It carries no column name, no table name and no expression: a field
is a *key from the registry* (``config/servicenow_schema.toml``), and what that key means for the
live profile is decided by :mod:`app.services.assistant.query_compiler`, which validates the tree
against the registry and turns it into a parameterised ``WHERE``. A model, a planner or a tool call
that produces this tree can ask only what it can express, and what it can express is a question
about the records.

This module is the language and nothing else: it imports nothing from the database or the
registry, so a plan can carry a tree, store it with the conversation and read it back without
dragging either in.

The operators::

    equals  in  starts_with  ends_with  contains  not_contains  is_empty  is_not_empty  gt  lt

``all`` and ``any`` are the groupings. A tree is bounded (depth, leaves, the length of a value, the
size of an ``in``) so that a question can never become an expensive one.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

#: A tree no deeper than this, with no more leaves than that: a question, not a program.
MAX_DEPTH = 4
MAX_LEAVES = 24
MAX_VALUE_CHARS = 200
MAX_IN_VALUES = 50


class QueryError(ValueError):
    """The question is outside the language, or outside what this deployment can express.

    ``reason`` is written for the person who asked (Hebrew), because the answer to a question the
    system cannot express is to say so and what can be asked instead - never to answer a broader
    one.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Operator(StrEnum):
    EQUALS = "equals"
    IN = "in"
    STARTS_WITH = "starts_with"
    ENDS_WITH = "ends_with"
    CONTAINS = "contains"
    NOT_CONTAINS = "not_contains"
    IS_EMPTY = "is_empty"
    IS_NOT_EMPTY = "is_not_empty"
    GT = "gt"
    LT = "lt"


#: Operators that take no value: they ask whether the field has one.
VALUELESS = frozenset({Operator.IS_EMPTY, Operator.IS_NOT_EMPTY})

Combinator = Literal["all", "any"]
COMBINATORS: tuple[Combinator, ...] = ("all", "any")


@dataclass(frozen=True)
class Predicate:
    """One comparison: a scalar value, a tuple for ``in``, and none for ``is_(not_)empty``."""

    field: str
    operator: Operator
    value: Any = None

    def as_dict(self) -> dict[str, Any]:
        value = list(self.value) if isinstance(self.value, tuple) else self.value
        return {"field": self.field, "operator": str(self.operator), "value": value}


@dataclass(frozen=True)
class Group:
    """Leaves and groups joined by AND (``all``) or OR (``any``)."""

    op: Combinator
    items: tuple[Node, ...]

    def as_dict(self) -> dict[str, Any]:
        return {self.op: [item.as_dict() for item in self.items]}


Node = Predicate | Group


def all_of(*items: Node) -> Node:
    """These, all of them. One item is itself; none is an error the validator reports."""
    return items[0] if len(items) == 1 else Group("all", tuple(items))


def any_of(*items: Node) -> Node:
    """These, any of them."""
    return items[0] if len(items) == 1 else Group("any", tuple(items))


def leaves(node: Node) -> Iterator[Predicate]:
    """Every comparison in the tree, depth first, in the order written."""
    if isinstance(node, Predicate):
        yield node
        return
    for item in node.items:
        yield from leaves(item)


def fields_of(node: Node) -> frozenset[str]:
    """The field keys a tree compares."""
    return frozenset(leaf.field for leaf in leaves(node))


def depth(node: Node) -> int:
    if isinstance(node, Predicate):
        return 1
    return 1 + max((depth(item) for item in node.items), default=0)


def from_dict(payload: Any, *, _level: int = 1) -> Node:
    """The tree :meth:`as_dict` wrote, or one a tool call produced - checked on the way in.

    Raises :class:`QueryError` for anything that is not the language: an unknown operator, a group
    that is empty, a leaf with an extra key, a tree past the bounds. Nothing here is executed.
    """
    if _level > MAX_DEPTH:
        raise QueryError("התנאי מורכב מדי: אפשר לקנן עד ארבע רמות.")
    if not isinstance(payload, Mapping):
        raise QueryError("תנאי הסינון אינו במבנה המוכר.")
    present = [key for key in COMBINATORS if key in payload]
    if present:
        if len(payload) != 1 or len(present) != 1:
            raise QueryError("קבוצת תנאים יכולה להכיל רק 'all' או 'any'.")
        raw_items = payload[present[0]]
        if not isinstance(raw_items, list | tuple) or not raw_items:
            raise QueryError("קבוצת תנאים ריקה.")
        node: Node = Group(
            present[0],
            tuple(from_dict(item, _level=_level + 1) for item in raw_items),
        )
    else:
        unknown = set(payload) - {"field", "operator", "value"}
        if unknown:
            raise QueryError(f"שדה לא מוכר בתנאי: {sorted(unknown)[0]}.")
        try:
            operator = Operator(str(payload["operator"]))
        except (KeyError, ValueError):
            raise QueryError("אופרטור לא מוכר בתנאי.") from None
        field = payload.get("field")
        if not isinstance(field, str) or not field.strip():
            raise QueryError("לתנאי חסר שם שדה.")
        value = payload.get("value")
        if isinstance(value, list | tuple):
            value = tuple(value)
        node = Predicate(field.strip(), operator, value)
    if _level == 1 and sum(1 for _ in leaves(node)) > MAX_LEAVES:
        raise QueryError(f"התנאי מורכב מדי: עד {MAX_LEAVES} תנאים בשאלה אחת.")
    return node


__all__ = [
    "COMBINATORS",
    "MAX_DEPTH",
    "MAX_IN_VALUES",
    "MAX_LEAVES",
    "MAX_VALUE_CHARS",
    "VALUELESS",
    "Combinator",
    "Group",
    "Node",
    "Operator",
    "Predicate",
    "QueryError",
    "all_of",
    "any_of",
    "depth",
    "fields_of",
    "from_dict",
    "leaves",
]
