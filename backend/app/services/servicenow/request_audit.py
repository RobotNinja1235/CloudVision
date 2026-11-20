"""Where every requested field comes from and where it goes (brief #2, section 31).

For each table the hourly mirror and the plans read, :func:`lineage` lists every field name that is
put in ``sysparm_fields``, built from the **same functions the sync calls** (so it cannot drift from
what is sent), and says for each: where the request gets the name from, where the value is kept
locally, and what reads it (the dialog's registry entry, the assistant's exposure, or "code only").

It makes no request. Whether a field *exists* on the instance, and what type it is, cannot be known
without asking the instance, and asking field by field would spend the budget. So
:func:`metadata_script` writes **one** read-only server script for an operator to run once in the
instance's Scripts - Background, which checks every (table, field path) in a single run, and
:func:`check_metadata` compares its output with what the registry declares. The comparison is the
validator that does not trust the registry: the instance is the authority, the registry is checked.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.db.base import Base
from app.services.servicenow import registry
from app.services.servicenow.datasets import REQUESTED_AS, requested_fields
from app.services.servicenow.importer import get_importable_source_columns

#: The tables whose one hourly read is built from the model and the registry.
MIRROR_TABLES = (
    "incident",
    "problem",
    "sc_req_item",
    "change_request",
    "cmdb_ci_service",
    "sys_user_group",
)

#: Plans that read through a registry-declared field list, by registry source key.
PLAN_SOURCES = ("request_variables", "sys_user")

#: What a plan or tool asks for that is fixed in code, not in the registry.
CODE_FIELDS: dict[str, tuple[str, ...]] = {
    "sys_journal_field": ("sys_id", "element_id", "sys_created_on", "sys_created_by"),
    "sys_attachment": ("sys_id", "table_sys_id", "table_name", "sys_updated_on"),
    # The first answer from the ticket's SLA (the company's read, app.services.sync.sla_response).
    # `stage` is conditioned on, not asked for: a condition on a column a table lacks is ignored by
    # the instance (the whole table would come back), so the audit checks that it exists.
    "task_sla": (
        "sys_id",
        "sys_created_on",
        "sys_updated_on",
        "task",
        "sla",
        "start_time",
        "end_time",
        "stage",
    ),
}


@dataclass(frozen=True)
class Lineage:
    table: str
    field: str
    reader: str  # which read asks for it: mirror | plan:<key> | code
    origin: str  # model column | registry attribute | virtual | dot-walk | plan list | code
    stored_as: str
    declared_type: str | None
    shown: bool | None
    ai_exposed: bool | None
    evidence: str | None

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def _registry_field_for(source: registry.SourceDef | None, name: str) -> registry.FieldDef | None:
    if source is None:
        return None
    for item in source.fields:
        if item.requested and item.source == name:
            return item
    return None


def _mirror(table: str) -> list[Lineage]:
    live = registry.get_registry()
    source = live.source_for_table(table) if hasattr(live, "source_for_table") else None
    if source is not None and not hasattr(source, "fields"):
        source = None
    columns = get_importable_source_columns(table)
    model_columns = set(Base.metadata.tables[table].columns.keys())
    virtual = {requested: column for column, requested in REQUESTED_AS.get(table, {}).items()}
    rows: list[Lineage] = []
    for name in requested_fields(table, list(columns)):
        declared = _registry_field_for(source, name)
        if declared is not None and declared.is_attribute:
            origin, stored = "registry attribute", f"attributes[{declared.store_name!r}]"
        elif name in virtual:
            origin, stored = "virtual column", virtual[name]
        elif name in columns:
            origin, stored = "model column", name
        elif "." in name:
            origin, stored = "dot-walk", "attributes (registry) or companion column"
        else:
            origin, stored = "UNEXPLAINED", "?"
        if declared is not None and declared.store_kind == "column" and declared.store_name:
            stored = declared.store_name
        if origin == "model column" and name not in model_columns:
            origin = "UNEXPLAINED"
        rows.append(
            Lineage(
                table=table,
                field=name,
                reader="mirror",
                origin=origin,
                stored_as=stored,
                declared_type=declared.type if declared else None,
                shown=declared.show if declared else None,
                ai_exposed=declared.ai_expose if declared else None,
                evidence=declared.evidence if declared else None,
            )
        )
    return rows


def _plan(key: str) -> list[Lineage]:
    source = registry.get_registry().source(key)
    names = list(source.plan("request_fields", []))
    return [
        Lineage(
            source.table, name, f"plan:{key}", "plan list", f"plan:{key}", None, None, None, None
        )
        for name in names
    ]


def _code() -> list[Lineage]:
    return [
        Lineage(table, name, "code", "code", "code", None, None, None, None)
        for table, names in CODE_FIELDS.items()
        for name in names
    ]


def lineage() -> list[Lineage]:
    rows: list[Lineage] = []
    for table in MIRROR_TABLES:
        if registry.table_enabled(table):  # a table the registry does not read asks for no field
            rows += _mirror(table)
    for key in PLAN_SOURCES:
        rows += _plan(key)
    return rows + _code()


def unexplained(rows: list[Lineage]) -> list[Lineage]:
    """Fields that are requested and that nothing in the model or the registry accounts for."""
    return [row for row in rows if row.origin == "UNEXPLAINED"]


def paths(rows: list[Lineage]) -> list[tuple[str, str]]:
    """The distinct (table, field path) pairs to check on the instance, in a stable order."""
    return sorted({(row.table, row.field) for row in rows})


_SCRIPT = """\
// CloudVision - field audit. READ ONLY: no insert, update or delete; it only reads the dictionary.
// Run once in Scripts - Background (global scope). Copy the single JSON line it prints.
(function () {
  var wanted = __WANTED__;
  var out = [];
  for (var i = 0; i < wanted.length; i++) {
    var table = wanted[i][0], path = wanted[i][1].split('.');
    var result = { table: table, path: wanted[i][1], exists: false, hops: [] };
    var gr = new GlideRecord(table);
    if (!gr.isValid()) { result.error = 'table'; out.push(result); continue; }
    var ok = true;
    for (var h = 0; h < path.length && ok; h++) {
      var element = gr.isValidField(path[h]) ? gr.getElement(path[h]) : null;
      if (!element) { result.error = 'field:' + path[h]; ok = false; break; }
      var descriptor = element.getED();
      var hop = { name: path[h], type: String(descriptor.getInternalType()) };
      var target = descriptor.getReference();
      if (target) hop.reference = String(target);
      result.hops.push(hop);
      if (h < path.length - 1) {
        if (!target) { result.error = 'not_a_reference:' + path[h]; ok = false; break; }
        gr = new GlideRecord(String(target));
      }
    }
    result.exists = ok;
    out.push(result);
  }
  gs.info('CLOUDVISION_FIELD_AUDIT ' + JSON.stringify(out));
})();
"""


def metadata_script(rows: list[Lineage] | None = None) -> str:
    wanted = paths(rows if rows is not None else lineage())
    return _SCRIPT.replace("__WANTED__", json.dumps([list(item) for item in wanted]))


def check_metadata(answer: list[dict[str, Any]], rows: list[Lineage] | None = None) -> list[str]:
    """What the instance says that the requests or the registry do not agree with. Empty = agree."""
    rows = rows if rows is not None else lineage()
    by_path = {(item["table"], item["path"]): item for item in answer}
    expected = registry.SERVICENOW_TYPE
    problems: list[str] = []
    for table, field in paths(rows):
        found = by_path.get((table, field))
        if found is None:
            problems.append(f"{table}.{field}: the instance was not asked (script out of date?)")
            continue
        if not found.get("exists"):
            problems.append(
                f"{table}.{field}: does not exist on the instance ({found.get('error')})"
            )
    for row in rows:
        found = by_path.get((row.table, row.field))
        if not found or not found.get("exists") or row.declared_type is None:
            continue
        actual = found["hops"][-1]["type"]
        wanted = expected.get(row.declared_type, row.declared_type)
        if actual != wanted and not (wanted == "string" and actual in ("string", "journal_input")):
            problems.append(
                f"{row.table}.{row.field}: declared {wanted}, the instance says {actual}"
            )
    return problems
