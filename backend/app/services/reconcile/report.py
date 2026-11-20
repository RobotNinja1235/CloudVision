"""The readable report of a reconciliation run, built from the manifest and the sealed findings.

Nothing here reads either database. A run that is not complete says ``INCOMPLETE`` at the top and
lists what is pending or failed; the report never reads a missing table as "no differences".
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from app.services.reconcile import engine
from app.services.reconcile.run import (
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_SKIPPED,
    Manifest,
)

ROW_STATUS_ORDER = (
    engine.ROW_IDENTICAL,
    engine.ROW_DIFFERENT,
    engine.ROW_OLD_ONLY,
    engine.ROW_NEW_ONLY,
    engine.ROW_DUPLICATE,
)


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += [
        "| " + " | ".join(str(cell).replace("|", "\\|") for cell in row) + " |" for row in rows
    ]
    return "\n".join(lines)


def build(manifest: Manifest, *, examples: int = 3) -> str:
    done = {
        name: item for name, item in manifest.tables.items() if item.get("status") == STATUS_DONE
    }
    skipped = {
        name: item for name, item in manifest.tables.items() if item.get("status") == STATUS_SKIPPED
    }
    failed = {
        name: item for name, item in manifest.tables.items() if item.get("status") == STATUS_FAILED
    }
    pending = [
        name
        for name, item in manifest.tables.items()
        if name != "__structure__" and item.get("status") == STATUS_PENDING
    ]
    out: list[str] = []
    verdict = "COMPLETE" if manifest.complete and not failed else "INCOMPLETE"
    out.append(f"# Reconciliation report - run {manifest.run_id} - {verdict}\n")
    if verdict != "COMPLETE":
        out.append(
            "**This run is incomplete.** What follows is what was compared; tables that failed "
            "or are "
            "pending are listed and are *not* evidence of no differences.\n"
        )
    out.append(
        f"Tool `{manifest.tool_version}`, comparison rules `{manifest.canon_version}`, policy "
        f"`{manifest.policy_digest[:12]}`. Started {manifest.created_at}"
        f"{', finished ' + manifest.finished_at if manifest.finished_at else ''}.\n"
    )
    out.append("## 1. The two sides\n")
    side_rows = []
    for role in ("old", "new"):
        side = getattr(manifest, role)
        side_rows.append(
            [
                role,
                side["label"],
                f"{side['database']} / {side['schema']}",
                side["revision"],
                ", ".join(side["instance"]) or "(none recorded)",
                ", ".join(f"{t}:{s}" for t, s in sorted(side["load_states"].items())) or "(none)",
                side["snapshot_at"],
            ]
        )
    out.append(
        _table(
            [
                "role",
                "label",
                "database / schema",
                "revision",
                "instance",
                "first loads",
                "read at",
            ],
            side_rows,
        )
    )
    for note in manifest.notes:
        out.append(f"\n> {note}")
    structure = manifest.tables.get("__structure__", {})
    table_map = structure.get("table_map", [])
    column_map = structure.get("column_map", [])
    out.append("\n## 2. Tables\n")
    out.append(
        _table(
            ["old", "new", "mapping", "class", "old rows", "new rows", "compared"],
            [
                [
                    t["old"] or "-",
                    t["new"] or "-",
                    t["status"],
                    t["table_class"],
                    t["old_rows"],
                    t["new_rows"],
                    manifest.tables.get(t["old"] or t["new"], {}).get("status", "-"),
                ]
                for t in table_map
            ],
        )
    )
    out.append("\n## 3. Columns\n")
    status_counts = Counter(item["status"] for item in column_map)
    out.append(_table(["status", "columns"], [[k, v] for k, v in sorted(status_counts.items())]))
    open_columns = [
        i for i in column_map if i["status"] in ("UNMAPPED", "UNMAPPED_NEW", "TYPE_CHANGED")
    ]
    if open_columns:
        out.append("\nColumns that need a decision (no policy, or a type that differs):\n")
        out.append(
            _table(
                ["table", "old column", "new column", "status", "old type", "new type", "evidence"],
                [
                    [
                        i["old_table"] or i["new_table"],
                        i["old_column"] or "-",
                        i["new_column"] or "-",
                        i["status"],
                        i["old_type"] or "-",
                        i["new_type"] or "-",
                        i["evidence"],
                    ]
                    for i in open_columns
                ],
            )
        )
    explained = [
        i
        for i in column_map
        if i["status"]
        not in (engine.EXACT, "SAME_COLUMN", "UNMAPPED", "UNMAPPED_NEW", "TYPE_CHANGED")
    ]
    if explained:
        out.append("\nColumns that changed on purpose:\n")
        out.append(
            _table(
                [
                    "table",
                    "old column",
                    "new column",
                    "status",
                    "where the meaning is",
                    "consumers",
                ],
                [
                    [
                        i["old_table"] or i["new_table"],
                        i["old_column"] or "-",
                        i["new_column"] or "-",
                        i["status"],
                        i["maps_to"] or i["evidence"],
                        ", ".join(i["consumers"][:2]),
                    ]
                    for i in explained
                ],
            )
        )
    out.append("\n## 4. Records\n")
    record_rows = []
    totals: Counter[str] = Counter()
    for name, item in sorted(done.items()):
        r = item["result"]
        record_rows.append(
            [
                name,
                r["table_class"],
                ",".join(r["identity"]) or "(multiset)",
                r["old_rows"],
                r["new_rows"],
                r["common"],
                r["old_only"],
                r["new_only"],
                r["duplicate_keys_old"] + r["duplicate_keys_new"],
                r["identical"],
                r["different"],
                r["cells_compared"],
            ]
        )
        for key in (
            "old_rows",
            "new_rows",
            "common",
            "old_only",
            "new_only",
            "identical",
            "different",
            "cells_compared",
        ):
            totals[key] += r[key]
    out.append(
        _table(
            [
                "table",
                "class",
                "identity",
                "old rows",
                "new rows",
                "common",
                "old only",
                "new only",
                "dup keys",
                "identical",
                "different",
                "cells compared",
            ],
            record_rows,
        )
    )
    out.append(
        f"\nTotals over compared tables: {totals['old_rows']} old rows, "
        f"{totals['new_rows']} new rows, "
        f"{totals['common']} common identities, {totals['old_only']} old-only, "
        f"{totals['new_only']} new-only, {totals['cells_compared']} cells compared. "
        f"Units are physical rows unless the identity column says otherwise.\n"
    )
    if skipped:
        out.append("Not compared (with the reason):\n")
        out.append(
            _table(
                ["table", "class", "old rows", "new rows", "reason"],
                [
                    [
                        n,
                        i.get("table_class", ""),
                        i.get("old_rows"),
                        i.get("new_rows"),
                        i.get("reason", ""),
                    ]
                    for n, i in sorted(skipped.items())
                    if n != "__structure__"
                ],
            )
        )
    if failed:
        out.append("\nFailed (not compared):\n")
        out.append(
            _table(
                ["table", "reason"], [[n, i.get("reason", "")] for n, i in sorted(failed.items())]
            )
        )
    if pending:
        out.append(f"\nPending: {', '.join(sorted(pending))}\n")
    out.append("\n## 5. Findings by classification\n")
    by_class: Counter[str] = Counter()
    for item in done.values():
        for key, value in item["result"]["classifications"].items():
            by_class[key] += value
    out.append(
        _table(["classification", "findings"], [[k, v] for k, v in sorted(by_class.items())])
        if by_class
        else "No findings."
    )
    out.append("\n### Per table\n")
    rows = []
    for name, item in sorted(done.items()):
        for key, value in sorted(item["result"]["classifications"].items()):
            rows.append([name, key, value])
    if rows:
        out.append(_table(["table", "classification", "findings"], rows))
    out.append("\n### Differences by column\n")
    column_rows = []
    for name, item in sorted(done.items()):
        for column, value in sorted(item["result"]["column_differences"].items()):
            column_rows.append([name, column, value])
    out.append(
        _table(["table", "column", "rows with a difference"], column_rows)
        if column_rows
        else "None."
    )
    out.append("\n## 6. Examples\n")
    shown = 0
    for name, item in sorted(done.items()):
        for classification, samples in sorted(item["result"]["samples"].items()):
            for sample in samples[:examples]:
                shown += 1
                out.append(
                    f"* `{name}` {sample['row_status']} / **{classification}** - identity "
                    f"`{sample['identity']}`"
                    + (f", column `{sample['column']}`" if sample.get("column") else "")
                    + f". {sample['evidence']}"
                )
    if not shown:
        out.append("None.")
    out.append("\n## 7. Relationships\n")
    if manifest.relations:
        out.append(
            _table(
                ["relation", "orphans old", "orphans new"],
                [
                    [r["name"], r["old"].get("orphans"), r["new"].get("orphans")]
                    for r in manifest.relations
                ],
            )
        )
    else:
        out.append("None declared.")
    out.append("\n## 8. Meaning checks\n")
    if not manifest.business:
        out.append("None ran.")
    for check in manifest.business:
        out.append(f"**{check['check']}**\n")
        if check.get("failed"):
            out.append(f"FAILED: {check['failed']}")
            continue
        states = sorted({s for item in check["resources"].values() for s in item})
        out.append(
            _table(
                ["resource", *states],
                [
                    [name, *[item.get(s, 0) for s in states]]
                    for name, item in check["resources"].items()
                ],
            )
        )
        out.append(
            f"\nRetired columns still holding a value on the new side: "
            f"{check['new_side_requests_with_a_value_in_a_retired_column']}. "
            f"Where the new facts come from: {check['new_side_resources_source']}."
        )
        for example in check["examples"]:
            out.append(
                f"* `{example['request']}` {example['resource']} {example['state']}: "
                f"old {example['old']} / new {example['new']}"
            )
        out.append("\n" + check["reading"])
    out.append("\n## 9. Findings files\n")
    out.append(
        _table(
            ["table", "file", "findings", "sha256"],
            [
                [
                    n,
                    i["result"]["findings_file"],
                    i["result"]["findings_count"],
                    i["result"]["findings_sha256"],
                ]
                for n, i in sorted(done.items())
            ],
        )
    )
    return "\n".join(out) + "\n"
