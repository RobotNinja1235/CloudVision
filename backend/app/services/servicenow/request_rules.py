"""What a request to ServiceNow must look like on the wire, checked on the request itself.

Everything else in the sync is built from the registry, the models and the plans, and a test of any
of those only proves the code agrees with itself. This module does not read the registry, a model
or a plan. It reads the one thing that is certain to be what the instance receives - the final URL -
and applies rules that come from the Table API and from this project's own query conventions:

* only known parameters, each once (a repeated ``sysparm_fields`` is read by the instance as one of
  the two, silently);
* ``sysparm_fields``: dotted lower-case names, no blanks, no repeats, a sane size;
* ``sysparm_query``: a well-formed ``^``-joined list - no empty condition (``^^``, a leading or a
  trailing ``^``, which an unescaped ``^`` inside a value would also cause), every branch of a
  ``^NQ`` union non-empty, every field name and operator known, every time literal complete - plain
  text (which the instance reads as UTC) or the one expression
  ``javascript:gs.dateGenerate('YYYY-MM-DD','HH:MM:SS')`` (which it reads in the account's zone);
  any other ``javascript:`` is never sent;
* a window whose lower bound is after its upper bound is empty and says so;
* a branch with a lower time bound has the upper one on the same field, and a condition that narrows
  one branch of a union narrows all of them (``^NQ`` branches are independent queries; a scope on
  only one of them reads the whole table through the other);
* ``IN`` lists of identities: well-formed ids, no repeats, a bounded size.

:func:`violations` returns what is wrong; :func:`require_valid` raises. The transport applies it to
every request before the request is counted, so a malformed request is never sent and never spends
the hourly budget.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qsl, urlsplit

from app.services.servicenow import timebase
from app.services.servicenow.exceptions import ServiceNowError

#: The Table API list/record parameters this system uses. Anything else is a typo or a feature
#: nobody reviewed.
ALLOWED_PARAMETERS = frozenset(
    {
        "sysparm_query",
        "sysparm_fields",
        "sysparm_limit",
        "sysparm_offset",
        "sysparm_display_value",
        "sysparm_exclude_reference_link",
    }
)
DISPLAY_VALUES = frozenset({"true", "false", "all"})
BOOLEAN_VALUES = frozenset({"true", "false"})

MAX_LIMIT = 10_000
MAX_FIELDS = 200
MAX_IN_IDS = 500
MAX_QUERY_LENGTH = 7_500
MAX_BRANCHES = 4

FIELD_NAME = r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){0,4}"
_FIELD = re.compile(rf"^{FIELD_NAME}$")
_ORDER = re.compile(rf"^ORDERBY(?:DESC)?(?P<field>{FIELD_NAME})$")
_CONDITION = re.compile(
    rf"^(?P<join>OR)?(?P<field>{FIELD_NAME})"
    r"(?P<op>>=|<=|!=|=|>|<|NOT IN|IN|STARTSWITH|ENDSWITH|NOT LIKE|LIKE|DOES NOT CONTAIN|"
    r"CONTAINS|ISNOTEMPTY|ISEMPTY)(?P<value>.*)$"
)
_TIME_LITERAL = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
_LOOKS_LIKE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}")
_ID = re.compile(r"^[0-9a-f]{32}$")
_TABLE_PATH = re.compile(r"^/api/now/table/(?P<table>[a-z][a-z0-9_]*)(?:/(?P<id>[A-Za-z0-9_-]+))?$")
_ATTACHMENT_PATH = re.compile(r"^/api/now/attachment(?:/[0-9a-f]{32}/file)?$")

#: Fields that carry the position in time or in identity: a union's branches differ here by design.
#: (``element_id`` is a journal entry's ticket: the branches of the journal read name different
#: tickets - the ones read before, with a window, and the ones never read, without. The window is on
#: ``sys_created_on``: the journal has no ``sys_updated_on``, and the instance ignores a condition
#: on a column a table does not have.)
_POSITION_SUFFIXES = ("sys_updated_on", "sys_created_on", "sys_id", "element_id")


class ServiceNowMalformedRequest(ServiceNowError):
    """The request would not be understood as intended, so it was not sent."""


@dataclass(frozen=True)
class Condition:
    field: str
    op: str
    value: str
    joined_by_or: bool = False


_TIME_OPERATORS = (">=", "<=", ">", "<", "=")


def _is_position(field: str) -> bool:
    return field.endswith(_POSITION_SUFFIXES)


def _is_cursor_clock(field: str) -> bool:
    """The clock a table's own window is on: its ``sys_updated_on`` (also as another table's dotted
    column in a plan's window) or, for the journal, its own bare ``sys_created_on``. A dotted
    ``request_item.sys_created_on`` is a baseline floor on another table and needs no upper end."""
    return field.endswith("sys_updated_on") or field == "sys_created_on"


def _instant(value: str) -> datetime | None:
    """The instant a time literal names (plain text: UTC; ``gs.dateGenerate``: the literal zone).

    None when the value is not a complete time literal, or names no single instant (a clock change).
    """
    if not (_TIME_LITERAL.match(value) or timebase.ZONED_LITERAL.fullmatch(value)):
        return None
    try:
        return timebase.read_literal(value)
    except (timebase.TimebaseError, ValueError):
        return None


def _zoned_problems(field: str, op: str, value: str) -> list[str]:
    """What is wrong with a ``javascript:`` value: anything but the one expression, on a time."""
    if op not in _TIME_OPERATORS or timebase.ZONED_LITERAL.fullmatch(value) is None:
        return [
            f"{field}{op} carries a javascript: expression that is not "
            f"gs.dateGenerate('YYYY-MM-DD','HH:MM:SS'): {value[:60]!r}"
        ]
    if _instant(value) is None:
        return [f"{field}{op}{value} names no single instant in the literal zone (a clock change)"]
    return []


def parse_query(query: str) -> tuple[list[list[Condition]], list[str]]:
    """The branches of a query and its problems (an empty list of problems = well-formed)."""
    problems: list[str] = []
    branches: list[list[Condition]] = [[]]
    if query.startswith("^") or query.endswith("^"):
        problems.append("the query starts or ends with '^' (an empty condition)")
    for token in query.split("^"):
        if token == "":
            if query.strip("^") != "":
                problems.append("an empty condition between two '^' (an unescaped '^' in a value?)")
            continue
        if token.startswith("NQ"):
            branches.append([])
            token = token[2:]
            if not token:
                problems.append("'^NQ' is followed by nothing")
                continue
        if token.startswith("javascript:"):
            problems.append("a javascript: expression is never sent")
            continue
        order = _ORDER.match(token)
        if order:
            continue
        if token.startswith("ORDERBY"):
            problems.append(f"an ORDERBY with a field name that is not one: {token[:60]!r}")
            continue
        match = _CONDITION.match(token)
        if not match:
            problems.append(f"a condition that is not <field><operator><value>: {token[:60]!r}")
            continue
        op, value = match["op"], match["value"]
        field = match["field"]
        if op in ("ISEMPTY", "ISNOTEMPTY") and value:
            problems.append(f"{field} {op} takes no value")
        if op not in ("ISEMPTY", "ISNOTEMPTY") and value == "":
            problems.append(f"{field}{op} has an empty value")
        if value.startswith("javascript:"):
            problems += _zoned_problems(field, op, value)
        if (
            op in (">=", "<=", ">", "<", "=")
            and _LOOKS_LIKE_TIME.match(value)
            and not _TIME_LITERAL.match(value)
        ):
            problems.append(f"{field} compares with an incomplete time {value!r}")
        if op in ("IN", "NOT IN"):
            ids = value.split(",")
            if "" in ids:
                problems.append(f"{field} IN list has an empty element")
            if len(ids) != len(set(ids)):
                problems.append(f"{field} IN list repeats an element")
            if len(ids) > MAX_IN_IDS:
                problems.append(f"{field} IN list has {len(ids)} elements (> {MAX_IN_IDS})")
            if field.endswith("sys_id") or field in ("sys_id",):
                bad = [item for item in ids if not _ID.match(item)]
                if bad:
                    problems.append(f"{field} IN list holds {len(bad)} malformed id(s)")
        branches[-1].append(Condition(field, op, value, bool(match["join"])))
    if len(branches) > MAX_BRANCHES:
        problems.append(f"{len(branches)} NQ branches (> {MAX_BRANCHES})")
    for index, branch in enumerate(branches):
        if not branch:
            problems.append(f"NQ branch {index + 1} has no condition")
    return branches, problems


def _window_problems(branches: list[list[Condition]]) -> list[str]:
    problems: list[str] = []
    for index, branch in enumerate(branches):
        lowers: dict[str, datetime] = {}
        uppers: dict[str, datetime] = {}
        for item in branch:
            at = _instant(item.value)
            if at is None or item.joined_by_or:
                continue
            if item.op in (">=", ">"):
                lowers[item.field] = at
            elif item.op in ("<=", "<"):
                uppers[item.field] = at
        for field in lowers:
            if not _is_cursor_clock(field):
                continue  # a floor such as the baseline's ``sys_created_on>=`` has no upper bound
            if field not in uppers:
                problems.append(
                    f"NQ branch {index + 1}: {field} has a lower bound and no upper one"
                )
            elif lowers[field] > uppers[field]:
                problems.append(
                    f"NQ branch {index + 1}: {field} lower bound is after the upper one"
                )
    return problems


def _scope_problems(branches: list[list[Condition]]) -> list[str]:
    """A narrowing condition on some branches of a union and not on all of them."""
    if len(branches) < 2:
        return []
    keyed = [
        {
            (item.field, item.op, item.value)
            for item in branch
            if not _is_position(item.field) and not item.joined_by_or
        }
        for branch in branches
    ]
    everywhere = set.intersection(*keyed)
    anywhere = set.union(*keyed)
    return [
        f"scope condition {field}{op}{value[:40]} is on some NQ branches and not on all of them"
        for field, op, value in sorted(anywhere - everywhere)
    ]


def violations(url: str) -> list[str]:
    """Everything wrong with one request URL (path, parameters, fields, query). Empty = fine."""
    problems: list[str] = []
    parts = urlsplit(str(url))
    path = parts.path
    table_path = _TABLE_PATH.match(path)
    if not table_path and not _ATTACHMENT_PATH.match(path):
        return [f"the path {path[:80]!r} is not an endpoint this system reads"]
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    names = Counter(name for name, _ in pairs)
    problems += [
        f"parameter {name} is sent {count} times" for name, count in names.items() if count > 1
    ]
    problems += [
        f"parameter {name!r} is not one this system sends"
        for name in names
        if name not in ALLOWED_PARAMETERS
    ]
    values = dict(pairs)
    if not table_path:
        return problems

    fields = values.get("sysparm_fields")
    if fields is not None:
        listed = fields.split(",")
        bad = [item for item in listed if not _FIELD.match(item)]
        if bad:
            problems.append(f"sysparm_fields has names that are not field paths: {bad[:3]}")
        repeated = [item for item, n in Counter(listed).items() if n > 1]
        if repeated:
            problems.append(f"sysparm_fields repeats {repeated[:3]}")
        if len(listed) > MAX_FIELDS:
            problems.append(f"sysparm_fields has {len(listed)} names (> {MAX_FIELDS})")
    limit = values.get("sysparm_limit")
    if limit is not None and not (limit.isdigit() and 1 <= int(limit) <= MAX_LIMIT):
        problems.append(f"sysparm_limit {limit!r} is not an integer in 1..{MAX_LIMIT}")
    offset = values.get("sysparm_offset")
    if offset is not None and not offset.isdigit():
        problems.append(f"sysparm_offset {offset!r} is not a non-negative integer")
    display = values.get("sysparm_display_value")
    if display is not None and display not in DISPLAY_VALUES:
        problems.append(f"sysparm_display_value {display!r} is not one of {sorted(DISPLAY_VALUES)}")

    exclude_link = values.get("sysparm_exclude_reference_link")
    if exclude_link is not None and exclude_link not in BOOLEAN_VALUES:
        allowed = sorted(BOOLEAN_VALUES)
        problems.append(f"sysparm_exclude_reference_link {exclude_link!r} is not one of {allowed}")

    query = values.get("sysparm_query")
    if query is not None:
        if query == "":
            problems.append("sysparm_query is present and empty")
        else:
            if len(query) > MAX_QUERY_LENGTH:
                problems.append(f"sysparm_query is {len(query)} characters (> {MAX_QUERY_LENGTH})")
            branches, found = parse_query(query)
            problems += found
            if not found:
                problems += _window_problems(branches) + _scope_problems(branches)
    return problems


def parse_qs_query(url: str) -> str:
    """The ``sysparm_query`` of a URL (for a message), or an empty string."""
    return dict(parse_qsl(urlsplit(str(url)).query, keep_blank_values=True)).get(
        "sysparm_query", ""
    )


def require_valid(url: str) -> None:
    """Raise :class:`ServiceNowMalformedRequest` naming every problem, or return."""
    found = violations(url)
    if found:
        raise ServiceNowMalformedRequest(
            "the request was not sent because it is malformed: "
            + "; ".join(found[:6])
            + f" [query: {parse_qs_query(url)[:240]}]"
        )
