"""Carry classification decisions from one database to another, and keep them stable.

    python -m app.jobs.classification_memory --status
    python -m app.jobs.classification_memory --export-env OLD_DSN --out reference.jsonl
    python -m app.jobs.classification_memory --import reference.jsonl --note "previous installation"
    python -m app.jobs.classification_memory --apply [--dry-run]
    python -m app.jobs.classification_memory --conformance [--limit 20]

The *decision* a classification made (activity nature and problem nature) is kept apart from the
model that made it (``classification_decisions``, see :mod:`app.services.classification_memory`):
the same content gets the same label whichever model runs. This command is how those decisions are
carried over from a previous installation and applied to the records of this one:

``--export-env VAR``
    Reads the database named by the environment variable ``VAR`` (read-only) and writes every
    accepted label that was made for the text its record holds now, as a file of content keys and
    labels. No description or close note is written - a short title is kept for a reviewer.
``--import FILE``
    Records those decisions here as ``imported`` (they outrank a model's answer, never a human's).
``--apply``
    For each record of this database whose label differs from the decision kept for its content,
    make the label the decision. A Change is re-accepted through the ordinary acceptance guard; a
    problem's
    classification row is rewritten. No model is called and nothing is sent anywhere.
``--conformance``
    Asks the configured model about records that have an imported or human decision and says how
    often it agrees. This is how a replacement model is checked before it is trusted; it writes
    nothing. It calls only the configured local model.
``--status``
    How many decisions are kept, by task and origin, and how many records disagree with theirs.

Nothing here contacts ServiceNow. Exit codes: ``0`` done; ``1`` conformance below ``--require``;
``2`` bad usage.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_session_factory
from app.models.record_facts import RecordClassification
from app.models.record_taxonomy import TASK_PROBLEM_NATURE as TAXONOMY_TASK
from app.models.record_taxonomy import keys_of
from app.models.servicenow import PROBLEM_TABLE, ChangeRequest, Problem
from app.services.change_classification.exceptions import ClassificationModelError
from app.services.change_classification.factory import build_classification_model
from app.services.change_classification.service import ChangeClassificationService
from app.services.change_classification.taxonomy import ChangeType
from app.services.classification_memory import (
    TASK_CHANGE_TYPE,
    TASK_PROBLEM_NATURE,
    ClassificationMemory,
    exporter,
)
from app.services.record_facts import problem_nature
from app.services.servicenow import presentation
from app.services.servicenow import vocabulary as servicenow_vocabulary

EXIT_OK = 0
EXIT_BELOW = 1
EXIT_USAGE = 2

EVIDENCE = Path(".runtime") / "evidence" / "classification_conformance.json"


class _NoModel:
    """A stand-in for a model that is never asked: every decision applied here comes from memory."""

    model_id = "none"

    def classify(self, prompt: str) -> Any:
        raise ClassificationModelError("no model is asked while decisions are applied")


def _valid(task: str) -> list[str]:
    if task == TASK_CHANGE_TYPE:
        return [item.key for item in ChangeType]
    return list(keys_of(TAXONOMY_TASK))


def _print(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _status(factory: sessionmaker[Any], memory: ClassificationMemory) -> dict[str, Any]:
    with factory() as session:
        current = list(exporter.everything(session))
    decisions = {
        task: memory.lookup_many(
            task, [item.content_key for item in current if item.task == task], _valid(task)
        )
        for task in (TASK_CHANGE_TYPE, TASK_PROBLEM_NATURE)
    }
    agree: Counter[str] = Counter()
    for item in current:
        decision = decisions[item.task].get(item.content_key)
        if decision is None:
            agree[f"{item.task}: no decision kept"] += 1
        elif decision.label == item.label:
            agree[f"{item.task}: agrees"] += 1
        else:
            agree[f"{item.task}: DISAGREES"] += 1
    return {"decisions": memory.counts(), "records": dict(agree)}


def _apply_changes(
    factory: sessionmaker[Any], memory: ClassificationMemory, *, dry_run: bool
) -> dict[str, Any]:
    """Changes: the ordinary acceptance path, forced, with the decision as the answer."""
    with factory() as session:
        ids = list(session.execute(select(ChangeRequest.sys_id)).scalars())
    service = ChangeClassificationService(_NoModel(), memory=memory)  # type: ignore[arg-type]
    outcome = service.classify_batch(factory, ids, force=True, dry_run=dry_run)
    return {
        "scanned": outcome.scanned,
        "from_memory": outcome.from_memory,
        "accepted": outcome.accepted,
        "changed_label": outcome.changed_label,
        "unchanged_label": outcome.unchanged_label,
        "left_for_the_model": outcome.eligible - outcome.from_memory,
    }


def _apply_problems(
    factory: sessionmaker[Any], memory: ClassificationMemory, *, dry_run: bool
) -> dict[str, Any]:
    """Problems: the classification row is rewritten from the decision where it differs."""
    with factory() as session:
        keyed = {}
        for problem in session.execute(select(Problem)).scalars():
            evidence = problem_nature.evidence_of(
                problem.short_description,
                servicenow_vocabulary.problem_description_of(problem),
                presentation.classification_context(servicenow_vocabulary.PROBLEM, problem),
            )
            if not evidence.is_empty:
                keyed[problem.sys_id] = (problem.sys_updated_on, evidence)
        existing = {
            row.source_sys_id: row
            for row in session.execute(
                select(RecordClassification).where(
                    RecordClassification.source_table == PROBLEM_TABLE,
                    RecordClassification.task == TAXONOMY_TASK,
                )
            ).scalars()
        }
    decisions = memory.lookup_many(
        TASK_PROBLEM_NATURE,
        [e.memory_key for _u, e in keyed.values()],
        list(keys_of(TAXONOMY_TASK)),
    )
    now = datetime.now(UTC)
    rows: list[dict[str, Any]] = []
    for sys_id, (updated, evidence) in keyed.items():
        decision = decisions.get(evidence.memory_key)
        if decision is None:
            continue
        row = existing.get(sys_id)
        if row is not None and row.status == "accepted" and row.label == decision.label:
            continue
        rows.append(
            {
                "source_table": PROBLEM_TABLE,
                "source_sys_id": sys_id,
                "task": TAXONOMY_TASK,
                "label": decision.label,
                "status": "accepted",
                "confidence": decision.confidence,
                "reason": decision.reason,
                "input_fingerprint": evidence.fingerprint,
                "classifier_version": problem_nature.CLASSIFIER_VERSION,
                "model_name": f"memory:{decision.origin}"
                + (f":{decision.model_name}" if decision.model_name else ""),
                "source_updated_at": updated,
                "classified_at": now,
            }
        )
    if rows and not dry_run:
        with factory() as session, session.begin():
            statement = pg_insert(RecordClassification).values(rows)
            session.execute(
                statement.on_conflict_do_update(
                    index_elements=[
                        RecordClassification.source_table,
                        RecordClassification.source_sys_id,
                        RecordClassification.task,
                    ],
                    set_={
                        column: getattr(statement.excluded, column)
                        for column in rows[0]
                        if column not in ("source_table", "source_sys_id", "task")
                    },
                )
            )
    return {
        "records_with_text": len(keyed),
        "decisions_found": len(decisions),
        ("would_rewrite" if dry_run else "rewritten"): len(rows),
    }


def _apply(
    factory: sessionmaker[Any], memory: ClassificationMemory, *, dry_run: bool
) -> dict[str, Any]:
    return {
        "dry_run": dry_run,
        "changes": _apply_changes(factory, memory, dry_run=dry_run),
        "problems": _apply_problems(factory, memory, dry_run=dry_run),
    }


def _conformance(
    factory: sessionmaker[Any], memory: ClassificationMemory, limit: int, require: float | None
) -> tuple[dict[str, Any], bool]:
    settings = get_settings()
    model = build_classification_model(settings)
    if model is None:
        raise SystemExit("no classifier model is configured")
    with factory() as session:
        current = list(exporter.everything(session))
    results: dict[str, Counter[str]] = {TASK_CHANGE_TYPE: Counter(), TASK_PROBLEM_NATURE: Counter()}
    disagreements: list[dict[str, str]] = []
    with factory() as session:
        for task in (TASK_CHANGE_TYPE, TASK_PROBLEM_NATURE):
            items = [item for item in current if item.task == task][:limit]
            decided = memory.lookup_many(task, [i.content_key for i in items], _valid(task))
            for item in items:
                decision = decided.get(item.content_key)
                if decision is None or decision.origin == "model":
                    continue
                answer = _ask(session, model, task, item.record_id, settings)
                state = (
                    "agree"
                    if answer == decision.label
                    else ("no_answer" if answer is None else "differ")
                )
                results[task][state] += 1
                if state == "differ":
                    disagreements.append(
                        {
                            "task": task,
                            "record": item.record_id[:8],
                            "decided": decision.label,
                            "model": str(answer),
                        }
                    )
    summary = {
        "model": getattr(model, "model_id", "unknown"),
        "asked_at": datetime.now(UTC).isoformat(),
        "results": {task: dict(counter) for task, counter in results.items()},
        "agreement": {},
        "differences": disagreements[:20],
    }
    ok = True
    for task, counter in results.items():
        asked = sum(counter.values())
        rate = counter["agree"] / asked if asked else None
        summary["agreement"][task] = rate
        if require is not None and (rate is None or rate < require):
            ok = False
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), "utf-8")
    return summary, ok


def _ask(session: Any, model: Any, task: str, record_id: str, settings: Any) -> str | None:
    """What the model alone says about one record. Nothing is written."""
    if task == TASK_CHANGE_TYPE:
        from app.services.change_classification import repository

        sources = repository.load_inputs(session, [record_id])
        service = ChangeClassificationService(
            model, min_confidence=settings.change_classification_min_confidence
        )
        attempt = service.classify_one(sources[0])
        return attempt.change_type.key if attempt.accepted and attempt.change_type else None
    problem = session.get(Problem, record_id)
    evidence = problem_nature.evidence_of(
        problem.short_description,
        servicenow_vocabulary.problem_description_of(problem),
        presentation.classification_context(servicenow_vocabulary.PROBLEM, problem),
    )
    try:
        raw = model.classify(problem_nature.build_prompt(evidence))
    except ClassificationModelError:
        return None
    verdict = problem_nature.judge(
        raw.content, min_confidence=settings.problem_nature_min_confidence, model_name=raw.model_id
    )
    return verdict.label if verdict.status == "accepted" else None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.classification_memory",
        description="Carry classification decisions between databases and keep them stable.",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--status", action="store_true")
    action.add_argument("--export-env", metavar="VAR")
    action.add_argument("--import", dest="import_file", metavar="FILE")
    action.add_argument("--apply", action="store_true")
    action.add_argument("--conformance", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--note", default="imported")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--require", type=float, default=None, help="Minimum agreement, 0-1.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(get_settings())
    if args.export_env:
        dsn = os.environ.get(args.export_env)
        if not dsn or not args.out:
            print("--export-env needs the variable to be set and --out", file=sys.stderr)
            return EXIT_USAGE
        engine = create_engine(dsn, connect_args={"options": "-c default_transaction_read_only=on"})
        with sessionmaker(engine)() as session:
            rows = [item for item in exporter.everything(session) if item.current]
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("w", encoding="utf-8") as handle:
            for item in rows:
                handle.write(json.dumps(item.as_row(), ensure_ascii=False) + "\n")
        _print(
            {
                "written": len(rows),
                "file": str(args.out),
                "by_task": dict(Counter(r.task for r in rows)),
            }
        )
        return EXIT_OK
    factory = get_session_factory()
    memory = ClassificationMemory(factory)
    if args.import_file:
        lines = Path(args.import_file).read_text(encoding="utf-8").splitlines()
        counts = memory.import_rows(
            (json.loads(line) for line in lines if line.strip()), source_note=args.note
        )
        _print({"read": len(lines), **counts})
        return EXIT_OK
    if args.apply:
        _print(_apply(factory, memory, dry_run=args.dry_run))
        return EXIT_OK
    if args.conformance:
        summary, ok = _conformance(factory, memory, args.limit, args.require)
        _print(summary)
        return EXIT_OK if ok else EXIT_BELOW
    _print(_status(factory, memory))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
