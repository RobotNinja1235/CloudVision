"""Write (or check) the generated parts of the assistant's teaching package.

    python -m app.jobs.build_ai_knowledge --write
    python -m app.jobs.build_ai_knowledge --check
    python -m app.jobs.build_ai_knowledge            # print the manifest

``knowledge-packs/ai_knowledge/`` teaches the closed-network model what only this company has: the
meaning of its codes, how to filter and count, how to answer, how to classify. Most of it is prose
written by a person. Three files are **not**, because a hand-kept copy of them would drift from the
code that is the truth:

``schema/registry_reference.md``
    The choices and bindings of ``config/servicenow_schema.toml`` for the company profile. There is
    no second, manual list of impact levels to keep in step with the first.
``classification/nature_taxonomy.yaml``
    The closed vocabularies a model may choose a nature from (problems: ``record_taxonomy``;
    activities: the change types), so the model is offered exactly what the validator accepts.
``manifest.yaml``
    Every file in the package with its checksum, layer and trust, the version, the language, and
    the fingerprint of the registry and the taxonomy it was written against. It holds no password
    and no address that is reachable only from the internet.

``--check`` exits 1 when any of the three is not what the code produces now, and a test runs it. A
registry edit that forgets the package therefore fails the build, which is the point: whoever
changes what ``Urgent`` means is made to look at the page that explains it.

Nothing here reaches ServiceNow, the database or a model.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

import yaml

from app.core.paths import REPO_ROOT
from app.models.change_analysis import CHANGE_TYPE_SEED
from app.models.record_taxonomy import PROBLEM_NATURES, TAXONOMY_VERSION
from app.services.change_classification.taxonomy import DECISION_RULES, TAXONOMY_DEFINITIONS
from app.services.servicenow import registry as registry_module

PACKAGE = REPO_ROOT / "knowledge-packs" / "ai_knowledge"
REGISTRY_REFERENCE = PACKAGE / "schema" / "registry_reference.md"
TAXONOMY = PACKAGE / "classification" / "nature_taxonomy.yaml"
MANIFEST = PACKAGE / "manifest.yaml"
REGISTRY_FILE = registry_module.REGISTRY_PATH

PACK_ID = "ai-knowledge"
PACK_VERSION = "2026.10.16"
#: When a maintainer last read the prose files against the code they describe. Moved by hand, on
#: purpose: a checksum proves a file is unchanged, not that anyone looked at it.
VERIFIED_ON = "2026-10-16"

EXIT_OK = 0
EXIT_DRIFT = 1

#: Which layer of the four (plus the supporting folders) a directory belongs to.
LAYERS = {
    "schema": "1-schema-and-company-semantics",
    "behavior": "3-answer-contract",
    "classification": "4-nature-and-content",
    "examples": "support-examples",
    "evaluation": "support-evaluation",
    "operations": "support-operations",
}
GENERATED = {
    "schema/registry_reference.md": "registry",
    "classification/nature_taxonomy.yaml": "taxonomy",
}


def _shown(path: Path) -> str:
    """A path relative to the repository when it is inside it (a test may point elsewhere)."""
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _lf(text: str) -> bytes:
    return text.replace("\r\n", "\n").encode("utf-8")


# -- schema/registry_reference.md ---------------------------------------------------------------


def render_registry_reference() -> str:
    """Choices and bindings of the company profile, with the order that is not the number."""
    company = registry_module.load_registry(profile=registry_module.PROFILE_COMPANY)
    pdi = registry_module.load_registry(profile=registry_module.PROFILE_PDI)
    out = [
        "# מיפוי הקודים — נוצר אוטומטית מה־registry",
        "",
        "> **קובץ זה נוצר** מ־`config/servicenow_schema.toml` "
        "(`python -m app.jobs.build_ai_knowledge --write`). אין לערוך אותו ידנית: בדיקה מוודאת "
        "שהוא זהה למה שה־registry מפיק. המשמעות העסקית של הקודים ב־"
        "[`company_semantics.md`](company_semantics.md); רשימת כל השדות ב־"
        "`docs/servicenow/FIELD_CATALOG.md`.",
        "",
        "פרופיל **company** הוא ServiceNow של החברה. פרופיל **pdi_demo** הוא סביבת הפיתוח "
        "(נתוני דמו) ומוצג רק כדי להראות היכן הוא שונה.",
        "",
        "## רשימות בחירה",
        "",
    ]
    for name in sorted(company.choices):
        out += [f"### `{name}`", ""]
        for title, profile in (("company", company), ("pdi_demo", pdi)):
            values = profile.choices[name].values
            if not values:
                out += [f"**{title}** — לא הוגדר בפרופיל", ""]
                continue
            out += [
                f"**{title}**",
                "",
                "| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |",
                "|---|---|---|---|---|",
            ]
            for value, item in values.items():
                cells = [
                    f"`{value}`",
                    item.label,
                    item.label_he or "—",
                    f"`{item.key}`" if item.key else "—",
                    str(item.rank) if item.rank is not None else "—",
                ]
                out.append("| " + " | ".join(cells) + " |")
            out.append("")
    out += ["## קישורים (bindings)", "", "| binding | company | pdi_demo |", "|---|---|---|"]
    for name in sorted(company.bindings):
        mine, theirs = company.bindings.get(name), pdi.bindings.get(name)
        out.append(
            f"| `{name}` | {f'`{mine}`' if mine else '—'} | {f'`{theirs}`' if theirs else '—'} |"
        )
    out += [
        "",
        "binding ריק הוא **לא קושר**: השדה נשאר בקטלוג, אינו נדרש מהמקור ואינו מוצג, ואיש אינו "
        "ממלא אותו בניחוש.",
        "",
        "## מצבים שאינם מוצגים",
        "",
    ]
    for key, source in company.sources.items():
        if source.exclude_states:
            states = ", ".join(f"`{state}`" for state in source.exclude_states)
            out.append(f"- `{key}` (`{source.table}`): {states} — נקלטים ואינם מוצגים בשום מקום.")
    return "\n".join(out).rstrip("\n") + "\n"


# -- classification/nature_taxonomy.yaml ----------------------------------------------------------


def render_taxonomy() -> str:
    problems = [
        {"key": item.key, "label": item.label, "covers": item.hint} for item in PROBLEM_NATURES
    ]
    definitions = {change_type.value: text for change_type, text in TAXONOMY_DEFINITIONS}
    activities = [
        {
            "label": hebrew,
            "english": english,
            "order": order,
            "definition": definitions[hebrew],
        }
        for hebrew, english, _, order in CHANGE_TYPE_SEED
    ]
    document = {
        "schema_version": 1,
        "generated_from": [
            "backend/app/models/record_taxonomy.py",
            "backend/app/models/change_analysis.py",
            "backend/app/services/change_classification/taxonomy.py",
        ],
        "note": (
            "Closed vocabularies. A model answers with exactly one key (problems) or one label "
            "(activities), or declines; a value outside the list is rejected and never coerced."
        ),
        "problem_nature": {"taxonomy_version": TAXONOMY_VERSION, "values": problems},
        "activity_nature": {
            "values": activities,
            "when_two_fit": list(DECISION_RULES),
            "default_before_inference": CHANGE_TYPE_SEED[0][0],
        },
    }
    header = (
        "# נוצר אוטומטית — python -m app.jobs.build_ai_knowledge --write\n"
        "# אין לערוך ידנית: זה הצילום של הטקסונומיה שבקוד.\n"
    )
    body = yaml.safe_dump(document, allow_unicode=True, sort_keys=False, width=100)
    return header + body


# -- manifest.yaml ----------------------------------------------------------------------------


def _files(generated: dict[str, bytes]) -> list[Path]:
    found = {
        path
        for path in PACKAGE.rglob("*")
        if path.is_file() and path != MANIFEST and "__pycache__" not in path.parts
    }
    found |= {PACKAGE / relative for relative in generated}
    return sorted(found)


def _layer(relative: str) -> str:
    folder = relative.split("/", 1)[0] if "/" in relative else "guide"
    return LAYERS.get(folder, "guide")


def render_manifest(generated: dict[str, bytes] | None = None) -> str:
    """The manifest for the package as it is now; generated files are taken from ``generated``."""
    generated = generated if generated is not None else _generated()
    entries = []
    for path in _files(generated):
        relative = path.relative_to(PACKAGE).as_posix()
        data = generated[relative] if relative in generated else path.read_bytes()
        data = data.replace(b"\r\n", b"\n")
        entries.append(
            {
                "path": relative,
                "layer": _layer(relative),
                "trust": (
                    "generated_from_code"
                    if relative in GENERATED
                    else "synthetic_example"
                    if path.suffix == ".jsonl"
                    and path.parent.name in ("examples", "classification")
                    else "maintainer_documented"
                ),
                "generated": relative in GENERATED,
                "bytes": len(data),
                "sha256": sha256(data),
            }
        )
    document = {
        "schema_version": 1,
        "pack_id": PACK_ID,
        "pack_version": PACK_VERSION,
        "language": "he",
        "verified_on": VERIFIED_ON,
        "trust": "maintainer_documented",
        "purpose": (
            "What the closed-network model lacks: the company's schema and codes, how to filter, "
            "count and answer, and how to classify nature. Not general technology knowledge "
            "(retired: knowledge-packs/RETIRED.md); not company facts, which come from the "
            "database at question time."
        ),
        "network": "none required: no file or field here is an address reachable only online",
        "depends_on": {
            "registry": {
                "path": "config/servicenow_schema.toml",
                "sha256": sha256(_lf(REGISTRY_FILE.read_text(encoding="utf-8"))),
                "profiles": [registry_module.PROFILE_COMPANY, registry_module.PROFILE_PDI],
            },
            "taxonomy": {
                "problem_nature_version": TAXONOMY_VERSION,
                "problem_nature_values": len(PROBLEM_NATURES),
                "activity_nature_values": len(CHANGE_TYPE_SEED),
            },
        },
        "files": entries,
    }
    header = (
        "# נוצר אוטומטית — python -m app.jobs.build_ai_knowledge --write\n"
        "# checksums מוכיחים שקובץ לא השתנה, לא שמישהו קרא אותו; verified_on מוזז ידנית.\n"
    )
    return header + yaml.safe_dump(document, allow_unicode=True, sort_keys=False, width=100)


def _generated() -> dict[str, bytes]:
    return {
        "schema/registry_reference.md": _lf(render_registry_reference()),
        "classification/nature_taxonomy.yaml": _lf(render_taxonomy()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.jobs.build_ai_knowledge")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--write", action="store_true", help="Write the generated files")
    group.add_argument("--check", action="store_true", help="Exit 1 when any is out of date")
    args = parser.parse_args(argv)

    generated = _generated()
    manifest = _lf(render_manifest(generated))
    targets = {
        REGISTRY_REFERENCE: generated["schema/registry_reference.md"],
        TAXONOMY: generated["classification/nature_taxonomy.yaml"],
        MANIFEST: manifest,
    }
    if args.write:
        for path, data in targets.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)  # LF, whatever the platform
            print(f"wrote {_shown(path)}")
        return EXIT_OK
    if args.check:
        stale = [
            _shown(path)
            for path, data in targets.items()
            if not path.exists() or path.read_bytes().replace(b"\r\n", b"\n") != data
        ]
        for name in stale:
            print(f"out of date: {name}", file=sys.stderr)
        if stale:
            print("run: python -m app.jobs.build_ai_knowledge --write", file=sys.stderr)
            return EXIT_DRIFT
        print("ai_knowledge is current")
        return EXIT_OK
    sys.stdout.buffer.write(manifest)
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
