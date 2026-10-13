"""Running a dataset end to end and assembling the report."""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.services.assistant_eval import oracle as oracle_module
from app.services.assistant_eval import report as report_module
from app.services.assistant_eval.dataset import Case
from app.services.assistant_eval.runner import EvalRunner, TurnTrace
from app.services.assistant_eval.scoring import score_turn
from app.services.search import repository


def _git_output(repo_root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def evaluator_fingerprint() -> str:
    """Identity of the local evaluation harness, including its scoring rules."""
    evaluator_files = (
        "dataset.py",
        "evaluate.py",
        "oracle.py",
        "report.py",
        "runner.py",
        "scoring.py",
    )
    evaluator_hash = hashlib.sha256()
    for filename in evaluator_files:
        path = Path(__file__).with_name(filename)
        evaluator_hash.update(filename.encode("utf-8"))
        evaluator_hash.update(path.read_bytes())
    return evaluator_hash.hexdigest()


def environment(
    session_factory: sessionmaker[Session], gateway: Any, backend: Any, *, run_at: datetime
) -> dict[str, Any]:
    """What was measured: models and index generation, never an endpoint or a key."""
    with session_factory() as session:
        generation = repository.active_generation(session)
        generation_info = (
            {
                "generation_id": generation.id,
                "embedding_model": generation.embedding_model,
                "dimension": generation.dimension,
                "document_version": generation.document_version,
            }
            if generation is not None
            else {}
        )
    repo_root = Path(__file__).resolve().parents[4]
    revision = _git_output(repo_root, "rev-parse", "HEAD")
    status = _git_output(repo_root, "status", "--porcelain", "--untracked-files=all")
    return {
        "run_at": run_at.isoformat(timespec="seconds"),
        "answering_model": getattr(gateway, "model_id", None) if gateway is not None else None,
        "embedding_model": getattr(backend, "model_id", None) if backend is not None else None,
        "code_revision": revision,
        "code_worktree_dirty": bool(status) if status is not None else None,
        "evaluator_sha256": evaluator_fingerprint(),
        **generation_info,
    }


def evaluate(
    cases: list[Case],
    runner: EvalRunner,
    session_factory: sessionmaker[Session],
    *,
    clock: oracle_module.OracleClock,
    raw_vector: bool = False,
    progress: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    """Run every case in order and return one result per case."""
    results: list[dict[str, Any]] = []
    for case in cases:
        conversation_id: int | None = None
        turn_results: list[dict[str, Any]] = []
        for turn in case.turns:
            trace = runner.ask(turn.question, conversation_id=conversation_id, inject=turn.inject)
            conversation_id = trace.conversation_id or conversation_id
            oracle_rows: dict[str, list[tuple]] = {}
            if not trace.error:
                try:
                    for key in ("numeric", "oracle_numbers", "oracle_text"):
                        if key in turn.expect:
                            oracle_rows[key] = oracle_module.run(
                                session_factory, turn.expect[key]["sql"], clock
                            )
                except Exception as exc:  # noqa: BLE001 - preserve a failed case in the report
                    trace.error = f"oracle {type(exc).__name__}: {exc}"[:300]
            raw = None
            if not trace.error and raw_vector and turn.expect.get("retrieval_relevant"):
                try:
                    raw = runner.raw_search(turn.question, 20)
                except Exception as exc:  # noqa: BLE001 - report the failed probe, never a pass
                    trace.error = f"raw retrieval {type(exc).__name__}: {exc}"[:300]
            score = score_turn(turn, trace, oracle=oracle_rows, raw_vector=raw)
            entry = score.as_dict()
            entry["trace"] = trace.as_dict()
            entry["oracle"] = {
                key: [[str(value) for value in row] for row in rows[:25]]
                for key, rows in oracle_rows.items()
            }
            turn_results.append(entry)
        result = report_module.case_result(case, turn_results)
        results.append(result)
        if progress is not None:
            progress(f"{case.id:8} {result['status']}  {case.category}")
    return results


def rescore(
    stored: dict[str, Any], cases: list[Case], *, retrieval_k: int = 8
) -> list[dict[str, Any]]:
    """Score the traces of an earlier run again, with the dataset as it is now.

    A run measures the system; a dataset measures the run. When an expectation is
    corrected - a regex that could not see the scope of a negation, say - the earlier
    run does not have to be repeated against code that no longer exists: its traces are
    the observations, and only the scoring changes. The baseline is re-scored this way so
    that it and the final run are judged by the same instrument.
    """
    traces = {case["id"]: case for case in stored["cases"]}
    results: list[dict[str, Any]] = []
    for case in cases:
        earlier = traces.get(case.id)
        if earlier is None or len(earlier["turns"]) != len(case.turns):
            continue
        turn_results: list[dict[str, Any]] = []
        for turn, old in zip(case.turns, earlier["turns"], strict=True):
            trace = TurnTrace(
                **{key: value for key, value in old["trace"].items() if key in _TRACE_FIELDS}
            )
            oracle_rows = {
                key: [tuple(row) for row in rows] for key, rows in old.get("oracle", {}).items()
            }
            score = score_turn(turn, trace, oracle=oracle_rows, retrieval_k=retrieval_k)
            entry = score.as_dict()
            entry["trace"] = old["trace"]
            entry["oracle"] = old.get("oracle", {})
            turn_results.append(entry)
        results.append(report_module.case_result(case, turn_results))
    return results


_TRACE_FIELDS = frozenset(TurnTrace.__dataclass_fields__)


def build_report(
    label: str,
    split: str,
    results: list[dict[str, Any]],
    env: dict[str, Any],
    *,
    planned_cases: int | None = None,
) -> dict[str, Any]:
    return {
        "label": label,
        "split": split,
        "environment": env,
        "summary": report_module.summarise(results, planned_cases=planned_cases),
        "failures": report_module.failures(results),
        "cases": results,
    }


def now_utc() -> datetime:
    return datetime.now(UTC)


__all__ = [
    "build_report",
    "environment",
    "evaluate",
    "evaluator_fingerprint",
    "now_utc",
    "rescore",
]
