"""Write (or check) the field catalog generated from the registry.

    python -m app.jobs.export_servicenow_schema --write
    python -m app.jobs.export_servicenow_schema --check
    python -m app.jobs.export_servicenow_schema            # print it

``docs/servicenow/FIELD_CATALOG.md`` is **generated** from ``config/servicenow_schema.toml`` and is
never edited by hand: there is no second, manual list of fields to go stale. ``--check`` exits 1
when the file on disk is not what the registry produces, and a test runs it, so a registry change
that forgets the catalog fails the build.

The catalog says, for every source the system reads: the table, whether it is on and why not, its
request budget and position, and every field - its semantic key, the path asked for in each
profile (``company`` and ``pdi_demo`` side by side, empty when the profile has no name for it),
its type, where it is stored, whether it is shown and exposed to the assistant, and how sure the
registry is of it. Fields that are not read are listed with the reason. Nothing here reaches
ServiceNow.
"""

from __future__ import annotations

import argparse
import sys

from app.core.paths import REPO_ROOT
from app.services.servicenow.registry import (
    PROFILE_COMPANY,
    PROFILE_PDI,
    Condition,
    FieldDef,
    SourceDef,
    load_registry,
)

CATALOG_PATH = REPO_ROOT / "docs" / "servicenow" / "FIELD_CATALOG.md"

EXIT_OK = 0
EXIT_DRIFT = 1

HEADER = [
    "# קטלוג שדות ServiceNow",
    "",
    "> **קובץ זה נוצר אוטומטית** מ־`config/servicenow_schema.toml` "
    "(`python -m app.jobs.export_servicenow_schema --write`). אין לערוך אותו ידנית: "
    "בדיקה מוודאת שהוא זהה למה שה־registry מפיק.",
    "",
    "הסימונים בעמודת ״ראיה״: `USER_CONFIRMED` נאמר במפורש על ידי המשתמש · "
    "`PHOTO_OBSERVED` נקרא מצילום (אינו מעיד על טיפוס האחסון) · `REPO_VERIFIED` אומת בקוד · "
    "`DEV_VERIFIED` נבדק מול ה־PDI בלבד · `COMPANY_UNVERIFIED` מתוכנן לחברה ללא בדיקה חיה · "
    "`UNKNOWN` חסר מידע.",
    "",
    "פרופיל **company** הוא ServiceNow של החברה (כפי שנקרא מהצילומים); **pdi_demo** הוא סביבת "
    "הפיתוח, שאינה החברה: שדות מותאמים עשויים להיות חסרים בה וה־choices שונים. כל מה שנקרא "
    "מה־PDI הוא נתוני דמו.",
]

BINDINGS_NOTE = (
    "binding ריק = **לא קושר**: השדה מופיע בקטלוג, אינו נדרש מהמקור ואינו מוצג, ואיש אינו "
    "ממלא אותו בניחוש."
)

FIELDS_HEADER = [
    "| מפתח | תווית | נתיב — חברה | נתיב — PDI | טיפוס | יעד אחסון | מצב | מוצג | AI | ראיה |"
    " הערה |",
    "|---|---|---|---|---|---|---|---|---|---|---|",
]


def _cell(text: object) -> str:
    """A value for a Markdown table cell: one line, pipes escaped, empty as a dash."""
    value = str(text if text is not None else "").replace("\n", " ").replace("|", "\\|").strip()
    return value or "—"


def _yes(flag: bool) -> str:
    return "כן" if flag else "לא"


def _path(item: FieldDef | None) -> str:
    if item is None:
        return "—"
    if item.source is None:
        return f"לא קושר ({item.binding})" if item.binding else "לא קושר"
    return f"`{item.source}`"


def _storage(item: FieldDef) -> str:
    return "JSONB attributes" if item.is_attribute else f"עמודה `{item.store_name}`"


def _state(item: FieldDef) -> str:
    if item.source is None:
        return "לא קושר — לא נדרש"
    if not item.fetch:
        return "כבוי (לא נמשך)"
    return "פעיל"


def describe(condition: Condition) -> str:
    """A ``show_when`` in words, for a person reading the catalog."""
    op = condition.op
    if op == "all":
        return " וגם ".join(f"({describe(child)})" for child in condition.children)
    if op == "any":
        return " או ".join(f"({describe(child)})" for child in condition.children)
    if op == "not":
        return f"לא ({describe(condition.children[0])})"
    field = f"`{condition.field}`"
    if op == "equals":
        return f"{field} = `{condition.value}`"
    if op == "not_equals":
        return f"{field} ≠ `{condition.value}`"
    if op == "in":
        return f"{field} ∈ {list(condition.value or [])}"
    if op == "not_in":
        return f"{field} ∉ {list(condition.value or [])}"
    if op == "is_empty":
        return f"{field} ריק"
    return f"{field} אינו ריק"


def _note(item: FieldDef) -> str:
    parts = [item.note] if item.note else []
    if item.show_when is not None:
        parts.append(f"מוצג כאשר: {describe(item.show_when)}")
    if item.optional:
        parts.append("עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה)")
    return " · ".join(parts)


def _fields_table(company: SourceDef, pdi: SourceDef) -> list[str]:
    lines = list(FIELDS_HEADER)
    by_key = {item.key: item for item in pdi.fields}
    for item in sorted(company.fields, key=lambda f: (f.order, f.key)):
        type_text = f"`{item.type}`" + (f" ← `{item.choices}`" if item.choices else "")
        cells = [
            f"`{item.key}`",
            _cell(item.label_he),
            _path(item),
            _path(by_key.get(item.key)),
            type_text,
            _storage(item),
            _state(item),
            _yes(item.show),
            _yes(item.ai_expose),
            f"`{item.evidence}`",
            _cell(_note(item)),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def _plan_lines(source: SourceDef) -> list[str]:
    lines: list[str] = []
    for name in sorted(source.extra):
        value = source.extra[name]
        if isinstance(value, list):
            lines.append(f"- **{name}**: " + ", ".join(f"`{item}`" for item in value))
        elif isinstance(value, dict):
            pairs = ", ".join(f"`{key}` = `{item}`" for key, item in value.items())
            lines.append(f"- **{name}**: {pairs}")
        else:
            lines.append(f"- **{name}**: `{value}`")
    return lines


def _choices_section(company, pdi) -> list[str]:  # noqa: ANN001 - two Registry objects
    out = ["", "## רשימות בחירה (choices)", ""]
    for name in sorted(company.choices):
        out += [f"### `{name}`", ""]
        for profile_name, registry in ((PROFILE_COMPANY, company), (PROFILE_PDI, pdi)):
            values = registry.choices[name].values
            out.append(f"**{profile_name}**" + ("" if values else " — לא הוגדר בפרופיל"))
            if values:
                out += ["", "| ערך | תווית | עברית | מפתח | דירוג חומרה |", "|---|---|---|---|---|"]
                for value, item in values.items():
                    out.append(
                        f"| `{value}` | {_cell(item.label)} | {_cell(item.label_he)} "
                        f"| {_cell(item.key)} | {_cell(item.rank)} |"
                    )
            out.append("")
    return out


def render() -> str:
    """The catalog, from the registry as it is now. Deterministic: no times, no paths."""
    company = load_registry(profile=PROFILE_COMPANY)
    pdi = load_registry(profile=PROFILE_PDI)
    out: list[str] = [
        *HEADER,
        "",
        "## פרופילים ו־bindings",
        "",
        "| binding | company | pdi_demo |",
        "|---|---|---|",
    ]
    for name in sorted(company.bindings):
        mine, theirs = company.bindings.get(name), pdi.bindings.get(name)
        out.append(
            f"| `{name}` | {_cell(f'`{mine}`' if mine else '')} "
            f"| {_cell(f'`{theirs}`' if theirs else '')} |"
        )
    out += [
        "",
        BINDINGS_NOTE,
        "",
        "## מקורות",
        "",
        "| מקור | טבלה | מופעל | תקציב GET לסבב | ניהול | שדה cursor |",
        "|---|---|---|---|---|---|",
    ]
    for key, source in company.sources.items():
        out.append(
            f"| `{key}` | `{source.table}` | {_yes(source.enabled)} | {source.request_budget} "
            f"| {source.managed_by} | `{source.cursor_field}` |"
        )
    for key, source in company.sources.items():
        out += ["", f"### `{key}` — `{source.table}`", ""]
        reason = source.plan("reason_disabled")
        state = f"**כבוי** — {reason}" if not source.enabled else "פעיל"
        out.append(
            f"מצב: {state} · dataset: `{source.dataset}` · ניהול: {source.managed_by} · "
            f"תקציב: {source.request_budget} GET לסבב"
        )
        if source.required_fields:
            required = ", ".join(f"`{name}`" for name in source.required_fields)
            out += ["", f"שדות זהות וזמן חובה: {required}"]
        if source.exclude_states:
            states = ", ".join(f"`{state}`" for state in source.exclude_states)
            out += ["", f"מצבים שאינם מוצגים (נקלטים אך מוסתרים בכל תצוגה): {states}"]
        plan_lines = _plan_lines(source)
        if plan_lines:
            out += ["", "תוכנית/הגדרות:", "", *plan_lines]
        if source.fields:
            out += ["", *_fields_table(source, pdi.source(key))]
        if source.excluded:
            out += ["", "שדות שאינם נמשכים:", ""]
            out += [f"- `{name}` — {why}" for name, why in sorted(source.excluded.items())]
    out += _choices_section(company, pdi)
    return "\n".join(out).rstrip("\n") + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.jobs.export_servicenow_schema")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--write", action="store_true", help="Write docs/servicenow/FIELD_CATALOG.md"
    )
    group.add_argument("--check", action="store_true", help="Exit 1 when the file is out of date")
    args = parser.parse_args(argv)

    text = render()
    if args.write:
        CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CATALOG_PATH.write_bytes(text.encode("utf-8"))  # LF, whatever the platform
        print(f"wrote {CATALOG_PATH.relative_to(REPO_ROOT)}")
        return EXIT_OK
    if args.check:
        current = CATALOG_PATH.read_bytes().decode("utf-8") if CATALOG_PATH.exists() else ""
        if current != text:
            print("FIELD_CATALOG.md is out of date; run --write", file=sys.stderr)
            return EXIT_DRIFT
        print("FIELD_CATALOG.md is current")
        return EXIT_OK
    sys.stdout.buffer.write(text.encode("utf-8"))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
