"""Measure the AI assistant against a dataset of questions.

    python -m app.jobs.ai_evaluate --split dev --label baseline --out baseline.json
    python -m app.jobs.ai_evaluate --split heldout --label final --out final.json
    python -m app.jobs.ai_evaluate --compare baseline.json final.json

Every question is answered by the production assistant, against the real database, the
configured embedding service and the configured answering model - nothing is mocked.
That means a run takes a few minutes and uses the local model; it is a deliberate manual
check, never part of the test suite or of start-up.

**Read-only toward ServiceNow, and checked.** An outbound request to the ServiceNow host
made while a question is being answered is blocked and counted; the report lists the
count, and an acceptable run shows zero. The only rows written are the conversation rows
the assistant writes for every turn, and the run hides those conversations from the
history sidebar afterwards (``--keep-conversations`` leaves them visible).

Exit codes: 0 every selected case passed; 1 a case failed or the run could not finish.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_session_factory
from app.services.ai.factory import build_assistant_gateway
from app.services.assistant import sessions
from app.services.assistant_eval import evaluate as evaluate_module
from app.services.assistant_eval import oracle, report
from app.services.assistant_eval.dataset import DatasetError, fingerprint, load_dataset, select
from app.services.assistant_eval.runner import EvalRunner
from app.services.search.factory import build_embedding_backend

DEFAULT_DATASET = Path(__file__).resolve().parents[2] / "tests" / "ai_eval" / "dataset"

EXIT_OK = 0
EXIT_FAILED = 1


def _report_exit_code(full: dict[str, object]) -> int:
    """A completed evaluation with failed cases must not look green to automation."""
    summary = full["summary"]
    assert isinstance(summary, dict)
    return (
        EXIT_OK
        if summary["passed"] == summary.get("planned_cases", summary["cases"])
        and summary.get("error", 0) == 0
        else EXIT_FAILED
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.ai_evaluate",
        description="Run the assistant evaluation dataset and write a report.",
    )
    parser.add_argument(
        "--dataset", type=Path, default=DEFAULT_DATASET, help="Directory or file of *.jsonl cases"
    )
    parser.add_argument(
        "--split", choices=("dev", "heldout", "fresh", "final", "all"), default="all"
    )
    parser.add_argument(
        "--category", action="append", default=[], help="Only this category (repeatable)"
    )
    parser.add_argument(
        "--case", action="append", default=[], help="Only this case id (repeatable)"
    )
    parser.add_argument(
        "--include-retired",
        action="store_true",
        help=(
            "Also run the cases about the retired general technology library (they now fail by "
            "design: there is no library to be right about)"
        ),
    )
    parser.add_argument("--label", default="run", help="A name for this run, printed in the report")
    parser.add_argument("--out", type=Path, help="Write the full JSON report here")
    parser.add_argument("--markdown", type=Path, help="Write the readable report here")
    parser.add_argument(
        "--raw-vector", action="store_true", help="Also measure unfiltered vector recall@8/@20"
    )
    parser.add_argument(
        "--keep-prompts", action="store_true", help="Keep model prompts in the JSON report"
    )
    parser.add_argument(
        "--keep-conversations", action="store_true", help="Do not hide the run's conversations"
    )
    parser.add_argument("--list", action="store_true", help="List the selected cases and stop")
    parser.add_argument(
        "--rescore",
        type=Path,
        metavar="REPORT",
        help="Score the traces of an earlier JSON report again with the current dataset",
    )
    parser.add_argument(
        "--compare",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        type=Path,
        help="Compare two JSON reports and stop",
    )
    return parser


def _compare(before_path: Path, after_path: Path) -> int:
    before = json.loads(before_path.read_text(encoding="utf-8"))
    after = json.loads(after_path.read_text(encoding="utf-8"))
    delta = report.compare(before, after)
    sys.stdout.write(report.render_comparison(delta, before["label"], after["label"]))
    return EXIT_OK


def _rescore(args: argparse.Namespace) -> int:
    try:
        cases = select(
            load_dataset(args.dataset), split=args.split, categories=args.category, ids=args.case
        )
    except DatasetError as exc:
        print(f"Dataset rejected: {exc}", file=sys.stderr)
        return EXIT_FAILED
    stored = json.loads(args.rescore.read_text(encoding="utf-8"))
    results = evaluate_module.rescore(stored, cases)
    rescored_environment = {
        **stored["environment"],
        "rescore_dataset_sha256": fingerprint(cases),
        "rescore_evaluator_sha256": evaluate_module.evaluator_fingerprint(),
        "rescored_from": args.rescore.name,
    }
    full = evaluate_module.build_report(
        args.label if args.label != "run" else stored["label"],
        args.split,
        results,
        rescored_environment,
        planned_cases=len(cases),
    )
    if args.out:
        args.out.write_text(json.dumps(full, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.markdown:
        args.markdown.write_text(report.render_markdown(full), encoding="utf-8")
    sys.stdout.write(report.render_markdown(full))
    return _report_exit_code(full)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.compare:
        return _compare(*args.compare)

    if args.rescore:
        return _rescore(args)

    settings = get_settings()
    configure_logging(settings)

    try:
        everything = select(
            load_dataset(args.dataset),
            split=args.split,
            categories=args.category,
            ids=args.case,
        )
    except DatasetError as exc:
        print(f"Dataset rejected: {exc}", file=sys.stderr)
        return EXIT_FAILED
    cases = [case for case in everything if args.include_retired or not case.retired]
    if len(cases) < len(everything):
        print(
            f"{len(everything) - len(cases)} case(s) skipped: they are about the general "
            "technology library, retired on 2026-10-16 (--include-retired runs them anyway).",
            file=sys.stderr,
        )
    if not cases:
        print("No case matches the selection.", file=sys.stderr)
        return EXIT_FAILED
    if args.list:
        for case in cases:
            print(f"{case.id:8} {case.split:8} {case.category:24} {case.turns[0].question}")
        return EXIT_OK

    gateway = build_assistant_gateway(settings)
    backend = build_embedding_backend(settings)
    if gateway is None or backend is None:
        print(
            "The answering model and the embedding backend must both be configured: "
            "an evaluation with either missing would measure the fallback, not the assistant.",
            file=sys.stderr,
        )
        return EXIT_FAILED

    factory = get_session_factory()
    now = evaluate_module.now_utc()
    runner = EvalRunner(
        factory,
        gateway,
        backend,
        timezone=settings.app_timezone,
        servicenow_url=settings.servicenow_url,
        top_k=settings.ai_assistant_retrieval_top_k,
        context_turns=settings.ai_assistant_max_conversation_turns,
        default_recent_days=settings.ai_assistant_default_recent_days,
        prompt_budget_tokens=settings.ai_assistant_prompt_budget_tokens,
        keep_prompts=args.keep_prompts,
    )
    run_environment = evaluate_module.environment(factory, gateway, backend, run_at=now)
    run_environment["dataset_sha256"] = fingerprint(cases)
    results = evaluate_module.evaluate(
        cases,
        runner,
        factory,
        clock=oracle.OracleClock(now=now, timezone=settings.app_timezone),
        raw_vector=args.raw_vector,
        progress=lambda line: print(line, flush=True),
    )
    full = evaluate_module.build_report(
        args.label,
        args.split,
        results,
        run_environment,
        planned_cases=len(cases),
    )

    if not args.keep_conversations:
        with factory() as session:
            for result in results:
                for turn in result["turns"]:
                    conversation_id = turn["trace"].get("conversation_id")
                    if conversation_id:
                        sessions.soft_delete(session, conversation_id)
            session.commit()

    markdown = report.render_markdown(full)
    if args.out:
        args.out.write_text(json.dumps(full, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.markdown:
        args.markdown.write_text(markdown, encoding="utf-8")
    sys.stdout.write("\n" + markdown)
    return _report_exit_code(full)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
