"""From the configured Grafana dashboard to plain rows.

Resolves the configured panels' queries from the dashboard definition, executes
them through Grafana's datasource query API, and flattens the returned data
frames into ``{field name: value}`` rows. What the rows *mean* is decided in
`mapping`; this module guarantees that they are a **complete and unambiguous**
inventory, and fails closed when it cannot.

"Complete" is the important word, because an incomplete answer that is taken
for a complete one deactivates real circuits. So every one of these is an
error, never a smaller inventory:

* A visible query that produced no result, no table, or a table with no fields.
  A panel whose data is shaped in the browser (the demo's second panel uses
  Infinity's frontend parser) returns no fields to an API client.
* A table that does not carry every configured field. Two partial tables that
  *between them* name every field are two partial tables, not an inventory.
* A table that names one field twice. Which ``status`` is the status?
* A field without a name, a column that is not a list, a cell that is not a
  scalar, or columns of different lengths.
* Two queries in one panel with the same ``refId``. Their results cannot be
  told apart, so one could go missing unnoticed.

**One request per panel, with the panel's own refIds.** Grafana server-side
expressions refer to other queries by refId (``$A``), and renaming them to make
them unique across panels would break exactly those panels. Hidden queries are
sent, because an expression may depend on them, but their results are not part
of the panel's data - Grafana does not draw them either - so they are not read
as inventory.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.services.dci import contract
from app.services.dci.captures import panel_purpose
from app.services.dci.config import REQUIRED_ROLES, DciSourceConfig
from app.services.dci.grafana import GrafanaClient, GrafanaSourceError

#: Variable types whose values are stated in the dashboard itself. A query
#: variable's options are whatever the browser last resolved, which is not a
#: source-backed inventory.
_STATIC_VARIABLE_TYPES = frozenset({"custom", "constant"})
#: Grafana's "All" option. Its value is a sentinel, not a site.
_ALL_VALUES = frozenset({"$__all"})
_SCALARS = (str, int, float, bool)


@dataclass(frozen=True)
class SourceInventory:
    """Everything one read of the source returned."""

    rows: tuple[dict[str, Any], ...]
    #: Site keys named by the configured site variable, if any.
    site_values: tuple[str, ...]
    #: Field names present in *every* returned table - each table is required
    #: to carry all the configured ones.
    field_names: frozenset[str]
    #: When the source was read, by this server's clock. The configured source
    #: carries no sample time of its own, so this is when its answer was true.
    queried_at: datetime
    panel_ids: tuple[int, ...]
    dashboard_version: int | None


def required_fields(config: DciSourceConfig) -> tuple[str, ...]:
    """The source field names every inventory table must carry."""
    names = [config.fields[role] for role in REQUIRED_ROLES]
    if "time" in config.fields:
        names.append(config.fields["time"])
    return tuple(names)


def read_inventory(
    client: GrafanaClient,
    config: DciSourceConfig,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> SourceInventory:
    required = required_fields(config)
    dashboard = client.get_dashboard(config.dashboard_uid)
    panels = _panels_by_id(dashboard.get("panels") or [])

    rows: list[dict[str, Any]] = []
    common: set[str] | None = None
    for panel_id in config.panel_ids:
        panel = panels.get(panel_id)
        if panel is None:
            raise GrafanaSourceError(
                contract.ERROR_QUERY_INVALID, f"panel {panel_id} is not on the dashboard"
            )
        queries, visible = _panel_queries(panel_id, panel)
        results = client.query(queries, purpose=panel_purpose(panel_id))
        for ref in visible:
            label = f"panel {panel_id} query {ref}"
            result = results.get(ref)
            if not isinstance(result, dict):
                raise GrafanaSourceError(
                    contract.ERROR_PARTIAL_SOURCE_FAILURE, f"{label} returned no result"
                )
            frames = result.get("frames")
            if not isinstance(frames, list) or not frames:
                raise GrafanaSourceError(
                    contract.ERROR_RESPONSE_MALFORMED, f"{label} returned no table"
                )
            for frame in frames:
                names, frame_rows = _frame_rows(frame, label, required)
                common = set(names) if common is None else common & set(names)
                rows.extend(frame_rows)
    queried_at = clock()

    version = dashboard.get("version")
    return SourceInventory(
        rows=tuple(rows),
        site_values=_site_values(dashboard, config.site_variable),
        field_names=frozenset(common or ()),
        queried_at=queried_at,
        panel_ids=config.panel_ids,
        dashboard_version=version if isinstance(version, int) else None,
    )


def _panels(items: list[Any]) -> Iterator[dict[str, Any]]:
    """Every panel, including those inside collapsed rows."""
    for item in items:
        if not isinstance(item, dict):
            continue
        yield item
        yield from _panels(item.get("panels") or [])


def panels_of(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    """Every panel of a dashboard in the order Grafana draws them, rows' own panels included."""
    return list(_panels(dashboard.get("panels") or []))


def _panels_by_id(items: list[Any]) -> dict[int, dict[str, Any]]:
    panels: dict[int, dict[str, Any]] = {}
    for panel in _panels(items):
        panel_id = panel.get("id")
        if not isinstance(panel_id, int):
            continue
        if panel_id in panels:
            # Grafana keeps ids unique; a dashboard that does not is damaged,
            # and "which panel 7?" has no safe answer.
            raise GrafanaSourceError(
                contract.ERROR_QUERY_INVALID, f"panel id {panel_id} appears more than once"
            )
        panels[panel_id] = panel
    return panels


def _panel_queries(panel_id: int, panel: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """The panel's queries as Grafana will run them, and which of them are visible."""
    targets = panel.get("targets")
    if not isinstance(targets, list) or not targets:
        raise GrafanaSourceError(
            contract.ERROR_QUERY_INVALID, f"panel {panel_id} has no query to execute"
        )
    panel_datasource = panel.get("datasource")
    queries: list[dict[str, Any]] = []
    visible: list[str] = []
    seen: set[str] = set()
    for target in targets:
        if not isinstance(target, dict):
            raise GrafanaSourceError(
                contract.ERROR_QUERY_INVALID, f"panel {panel_id} has a malformed query"
            )
        ref = target.get("refId")
        if not isinstance(ref, str) or not ref.strip():
            raise GrafanaSourceError(
                contract.ERROR_QUERY_INVALID, f"panel {panel_id} has a query with no refId"
            )
        if ref in seen:
            raise GrafanaSourceError(
                contract.ERROR_QUERY_INVALID,
                f"panel {panel_id} has more than one query named {ref!r}; "
                "their results could not be told apart",
            )
        seen.add(ref)
        datasource = target.get("datasource") or panel_datasource
        uid = datasource.get("uid") if isinstance(datasource, dict) else None
        if not isinstance(uid, str) or not uid or uid.startswith("$"):
            # A datasource named by a dashboard variable is resolved by the
            # browser. The API cannot resolve it, and guessing is not an option.
            raise GrafanaSourceError(
                contract.ERROR_QUERY_INVALID,
                f"panel {panel_id} has no concrete datasource for query {ref!r}",
            )
        queries.append({**target, "datasource": datasource})
        if not target.get("hide"):
            visible.append(ref)
    if not visible:
        raise GrafanaSourceError(
            contract.ERROR_QUERY_INVALID, f"panel {panel_id} has no visible query"
        )
    return queries, visible


def _malformed(label: str, problem: str) -> GrafanaSourceError:
    return GrafanaSourceError(contract.ERROR_RESPONSE_MALFORMED, f"{label} {problem}")


def _frame_rows(
    frame: Any, label: str, required: tuple[str, ...]
) -> tuple[list[str], list[dict[str, Any]]]:
    schema = frame.get("schema") if isinstance(frame, dict) else None
    data = frame.get("data") if isinstance(frame, dict) else None
    if not isinstance(schema, dict) or not isinstance(data, dict):
        raise _malformed(label, "returned a malformed table")
    fields = schema.get("fields")
    if not isinstance(fields, list):
        raise _malformed(label, "returned a table without a field list")
    if not fields:
        raise GrafanaSourceError(
            contract.ERROR_QUERY_INVALID,
            f"{label} returned a table with no fields; its data may be parsed only in the browser",
        )

    names: list[str] = []
    for field in fields:
        name = field.get("name") if isinstance(field, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise _malformed(label, "returned a field without a name")
        names.append(name)
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise _malformed(label, "names a field more than once: " + ", ".join(map(repr, repeated)))
    missing = [name for name in required if name not in names]
    if missing:
        raise _malformed(label, "lacks required fields: " + ", ".join(map(repr, missing)))

    values = data.get("values")
    if not isinstance(values, list) or len(values) != len(names):
        raise _malformed(label, "returned values that do not match its fields")
    if not all(isinstance(column, list) for column in values):
        raise _malformed(label, "returned a column that is not a list")
    if len({len(column) for column in values}) > 1:
        raise _malformed(label, "returned ragged columns")
    for column in values:
        if not all(cell is None or isinstance(cell, _SCALARS) for cell in column):
            raise _malformed(label, "returned a value that is not a scalar")

    count = len(values[0]) if values else 0
    rows = [{name: values[index][row] for index, name in enumerate(names)} for row in range(count)]
    return names, rows


def _site_values(dashboard: dict[str, Any], variable: str | None) -> tuple[str, ...]:
    if variable is None:
        return ()
    templating = (dashboard.get("templating") or {}).get("list") or []
    found = next(
        (item for item in templating if isinstance(item, dict) and item.get("name") == variable),
        None,
    )
    if found is None:
        raise GrafanaSourceError(
            contract.ERROR_QUERY_INVALID, f"site variable {variable!r} is not on the dashboard"
        )
    if found.get("type") not in _STATIC_VARIABLE_TYPES:
        raise GrafanaSourceError(
            contract.ERROR_QUERY_INVALID,
            f"site variable {variable!r} is a {found.get('type')!r} variable; only "
            "custom and constant variables state their values in the dashboard",
        )
    values: list[str] = []
    for option in found.get("options") or []:
        if isinstance(option, dict) and option.get("value") not in (None, *_ALL_VALUES):
            values.append(str(option["value"]))
    if not values:
        values = _custom_query_values(str(found.get("query") or ""))
    return tuple(dict.fromkeys(value for value in values if value.strip()))


def _custom_query_values(query: str) -> list[str]:
    """Grafana's custom-variable syntax: ``a,b`` or ``text : value`` items."""
    values: list[str] = []
    for item in query.split(","):
        _, separator, value = item.partition(" : ")
        values.append((value if separator else item).strip())
    return values


__all__ = ["SourceInventory", "panels_of", "read_inventory", "required_fields"]
