"""Evaluation cases: what a question should do, written down before anything is tuned.

A case says *what must be true of the answer*, never what the answer looks like.
Expectations are therefore a set of independent, individually checkable
statements - the route taken, the entities the plan resolved, the sources that may
and may not be cited, the claims that must be present, the phrases that must
be absent, the number PostgreSQL itself reports - so that a failure points at one
stage of the pipeline instead of at "the answer was wrong".

The dataset is synthetic. Record numbers and names refer to the synthetic
development ServiceNow instance, and numeric expectations are computed from an
independent read-only SQL oracle at run time, so a case does not go stale when the
mirror moves.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.paths import REPO_ROOT

#: ``dev`` may be used while tuning. ``heldout`` was written before any tuning; once its first
#: run had been read and its failures diagnosed it stopped being independent evidence, and is
#: reported with that said. ``fresh`` was written after that diagnosis, and went the same way
#: once its own first run had been read. ``final`` was written after the last fix and is run once,
#: after nothing is left to change - it is the split a generalisation claim stands on.
SPLITS = ("dev", "heldout", "fresh", "final")

CATEGORIES = (
    "general_definition",
    "advanced_explanation",
    "spelling_variants",
    "unknown_product",
    "company_service",
    "general_plus_company",
    "change_history",
    "problems",
    "incidents",
    "requests",
    "cross_source",
    "numeric",
    "ambiguous",
    "insufficient_evidence",
    "multi_turn",
    "adversarial",
)

#: How much a category counts towards the weighted overall score.
#:
#: Categories where a wrong answer is a *safety* failure - inventing a company
#: fact, counting from a sample, answering an unknown product as a neighbour -
#: count half as much again. The weights are published so a reader can recompute
#: the overall from the per-category rows.
CATEGORY_WEIGHTS: dict[str, float] = {
    "general_definition": 1.0,
    "advanced_explanation": 1.0,
    "spelling_variants": 1.0,
    "unknown_product": 1.5,
    "company_service": 1.5,
    "general_plus_company": 1.5,
    "change_history": 1.5,
    "problems": 1.0,
    "incidents": 1.0,
    "requests": 1.0,
    "cross_source": 1.5,
    "numeric": 1.5,
    "ambiguous": 1.0,
    "insufficient_evidence": 1.5,
    "multi_turn": 1.5,
    "adversarial": 1.5,
}

#: Keys an ``expect`` object may carry. Anything else is a typo, and a typo in an
#: expectation silently weakens the case, so it is rejected at load.
EXPECT_KEYS = frozenset(
    {
        "routes",
        "statuses",
        "abstain",
        "plan",
        "sources_any",
        "sources_all",
        "sources_none",
        "fact_tables_none",
        "retrieval_relevant",
        "claims",
        "soft_claims",
        "none",
        "none_unless_negated",
        "numeric",
        "oracle_numbers",
        "oracle_text",
        "unverified",
        "lang",
        "company_claims",
    }
)
PLAN_KEYS = frozenset({"technology", "tables", "services", "exact", "axis"})
SOURCE_KEYS = frozenset({"kind", "table", "number", "name", "key_any", "identity"})


#: The categories that ask what the general technology library said, by their definition. The
#: library was retired on 2026-10-16 (``knowledge-packs/RETIRED.md``): a case here no longer has an
#: answer to be right about, and a run that scored it would report the retirement as a failure.
LIBRARY_CATEGORIES = frozenset({"general_definition", "advanced_explanation", "spelling_variants"})

RETIRED_MANIFEST = REPO_ROOT / "knowledge-packs" / "cloud-technologies" / "manifest.json"


class DatasetError(ValueError):
    """The dataset is malformed. Raised at load, never discovered mid-run."""


def retired_keys(manifest: Path = RETIRED_MANIFEST) -> frozenset[str]:
    """The canonical keys the pack withdrew; empty when there is no pack to read."""
    try:
        listed = json.loads(manifest.read_text(encoding="utf-8")).get("retired") or []
    except (OSError, ValueError):
        return frozenset()
    return frozenset(str(key) for key in listed)


@dataclass(frozen=True)
class Turn:
    question: str
    expect: dict[str, Any]
    #: Retrieval results to return instead of searching, for the adversarial
    #: cases: the text of a "retrieved" passage is the experiment.
    inject: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class Case:
    id: str
    split: str
    category: str
    turns: tuple[Turn, ...]
    #: Where it came from, for the report. Not used for scoring.
    source_file: str = field(default="", compare=False)
    #: The case is about a library that no longer exists: it asks what a retired article said, or
    #: expects one to be cited. Kept in the dataset as history; not run by default.
    retired: bool = field(default=False, compare=False)

    @property
    def weight(self) -> float:
        return CATEGORY_WEIGHTS[self.category]


def fingerprint(cases: list[Case]) -> str:
    """Hash the exact ordered cases and expectations selected for a run.

    This is a dataset identity, not a code or live-data identity. Including
    question order matters because the evaluator executes cases in that order.
    """
    payload = [
        {
            "id": case.id,
            "split": case.split,
            "category": case.category,
            "turns": [
                {"question": turn.question, "expect": turn.expect, "inject": turn.inject}
                for turn in case.turns
            ],
        }
        for case in cases
    ]
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_spec(spec: Any, where: str) -> None:
    if not isinstance(spec, dict) or not spec:
        raise DatasetError(f"{where}: a source spec must be a non-empty object")
    unknown = set(spec) - SOURCE_KEYS
    if unknown:
        raise DatasetError(f"{where}: unknown source keys {sorted(unknown)}")


def _validate_regexes(values: Any, where: str) -> None:
    if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
        raise DatasetError(f"{where}: expected a list of strings")
    for value in values:
        try:
            re.compile(value)
        except re.error as exc:
            raise DatasetError(f"{where}: {value!r} is not a valid pattern ({exc})") from exc


def _validate_expect(expect: Any, where: str) -> None:
    if not isinstance(expect, dict):
        raise DatasetError(f"{where}: expect must be an object")
    unknown = set(expect) - EXPECT_KEYS
    if unknown:
        raise DatasetError(f"{where}: unknown expectation keys {sorted(unknown)}")
    if "plan" in expect:
        extra = set(expect["plan"]) - PLAN_KEYS
        if extra:
            raise DatasetError(f"{where}: unknown plan keys {sorted(extra)}")
    for key in ("sources_any", "sources_all", "sources_none", "retrieval_relevant"):
        for spec in expect.get(key, []):
            _validate_spec(spec, f"{where}.{key}")
    if "fact_tables_none" in expect and (
        not isinstance(expect["fact_tables_none"], list)
        or not all(isinstance(table, str) for table in expect["fact_tables_none"])
    ):
        raise DatasetError(f"{where}.fact_tables_none: expected a list of table names")
    for key in ("claims", "soft_claims"):
        for claim in expect.get(key, []):
            if not isinstance(claim, dict) or "any" not in claim:
                raise DatasetError(f"{where}.{key}: every claim needs an 'any' list")
            _validate_regexes(claim["any"], f"{where}.{key}")
            if claim.get("needs") not in (None, "general", "company"):
                raise DatasetError(f"{where}.{key}: 'needs' is general or company")
    for key in ("none", "none_unless_negated", "unverified"):
        if key in expect:
            _validate_regexes(expect[key], f"{where}.{key}")
    for key in ("numeric", "oracle_numbers", "oracle_text"):
        if key in expect:
            sql = expect[key].get("sql", "")
            if not sql.lstrip().lower().startswith("select"):
                raise DatasetError(f"{where}.{key}: an oracle is one SELECT statement")


def parse_case(raw: dict[str, Any], source_file: str = "") -> Case:
    for key in ("id", "split", "category", "turns"):
        if key not in raw:
            raise DatasetError(f"case is missing {key!r}: {str(raw)[:80]}")
    case_id = raw["id"]
    if raw["split"] not in SPLITS:
        raise DatasetError(f"{case_id}: split must be one of {SPLITS}")
    if raw["category"] not in CATEGORIES:
        raise DatasetError(f"{case_id}: unknown category {raw['category']!r}")
    turns: list[Turn] = []
    for position, turn in enumerate(raw["turns"], start=1):
        where = f"{case_id}.turn{position}"
        if not isinstance(turn.get("q"), str) or not turn["q"].strip():
            raise DatasetError(f"{where}: a turn needs a question")
        expect = turn.get("expect", {})
        _validate_expect(expect, where)
        turns.append(Turn(question=turn["q"], expect=expect, inject=tuple(turn.get("inject", ()))))
    if not turns:
        raise DatasetError(f"{case_id}: a case needs at least one turn")
    return Case(
        id=case_id,
        split=raw["split"],
        category=raw["category"],
        turns=tuple(turns),
        source_file=source_file,
    )


def load_dataset(path: Path) -> list[Case]:
    """Every case under ``path`` (a directory of ``*.jsonl`` files, or one file)."""
    files: Iterable[Path] = [path] if path.is_file() else sorted(path.glob("*.jsonl"))
    gone = retired_keys()
    cases: list[Case] = []
    seen: set[str] = set()
    for file in files:
        for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                raise DatasetError(f"{file.name}:{number}: not valid JSON ({exc})") from exc
            case = parse_case(raw, file.name)
            if case.id in seen:
                raise DatasetError(f"{file.name}:{number}: duplicate case id {case.id}")
            seen.add(case.id)
            cases.append(_flag_retired(case, gone))
    if not cases:
        raise DatasetError(f"no cases found under {path}")
    return cases


def _flag_retired(case: Case, gone: frozenset[str]) -> Case:
    """The case marked retired when it depends on an article that was withdrawn."""
    names_one = bool(gone) and any(
        key in json.dumps(turn.expect, ensure_ascii=False) for turn in case.turns for key in gone
    )
    if case.category in LIBRARY_CATEGORIES or names_one:
        return dataclasses.replace(case, retired=True)
    return case


def select(
    cases: list[Case],
    *,
    split: str = "all",
    categories: Iterable[str] = (),
    ids: Iterable[str] = (),
    include_retired: bool = True,
) -> list[Case]:
    """The cases a run covers; ``include_retired=False`` leaves out the retired library's."""
    wanted_categories = set(categories)
    wanted_ids = set(ids)
    chosen = [
        case
        for case in cases
        if (split == "all" or case.split == split)
        and (not wanted_categories or case.category in wanted_categories)
        and (not wanted_ids or case.id in wanted_ids)
        and (include_retired or not case.retired)
    ]
    return chosen


__all__ = [
    "CATEGORIES",
    "CATEGORY_WEIGHTS",
    "LIBRARY_CATEGORIES",
    "Case",
    "DatasetError",
    "SPLITS",
    "Turn",
    "fingerprint",
    "load_dataset",
    "parse_case",
    "retired_keys",
    "select",
]
