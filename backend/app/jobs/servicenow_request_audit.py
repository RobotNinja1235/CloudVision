"""Audit what the system asks ServiceNow for, without asking it anything (brief #2, section 31).

    python -m app.jobs.servicenow_request_audit --lineage
    python -m app.jobs.servicenow_request_audit --metadata-script
    python -m app.jobs.servicenow_request_audit --check-metadata FILE

``--lineage`` lists every requested field with its lineage, built from the same functions the
synchronisation calls. ``--metadata-script`` prints one server script for the instance's Scripts -
Background; it only reads the dictionary and prints one line. Paste that line into FILE and run
``--check-metadata`` to find a field that is requested but does not exist, or exists with another
type than the registry declares.

Nothing here makes a request to ServiceNow. Exit codes: ``0`` clean; ``1`` a problem was found;
``2`` usage.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.services.servicenow import request_audit

EXIT_OK = 0
EXIT_PROBLEM = 1
EXIT_USAGE = 2
MARK = "CLOUDVISION_FIELD_AUDIT "


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.servicenow_request_audit",
        description="Audit the requested fields and their lineage. Makes no request.",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--lineage", action="store_true")
    action.add_argument("--metadata-script", action="store_true")
    action.add_argument("--check-metadata", metavar="FILE")
    return parser


def _answer_of(text: str) -> list[dict[str, object]]:
    """The script's output: a bare JSON array, or a log line holding the marker and the array."""
    start = text.find(MARK)
    payload = text[start + len(MARK) :] if start >= 0 else text
    return json.loads(payload.strip())  # type: ignore[no-any-return]


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    rows = request_audit.lineage()
    if args.lineage:
        print(json.dumps([row.as_dict() for row in rows], ensure_ascii=False, indent=1))
        lost = request_audit.unexplained(rows)
        if lost:
            print(f"{len(lost)} requested field(s) nothing accounts for", file=sys.stderr)
            return EXIT_PROBLEM
        return EXIT_OK
    if args.metadata_script:
        print(request_audit.metadata_script(rows))
        return EXIT_OK
    try:
        answer = _answer_of(Path(args.check_metadata).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"cannot read the script output: {type(exc).__name__}", file=sys.stderr)
        return EXIT_USAGE
    problems = request_audit.check_metadata(answer, rows)  # type: ignore[arg-type]
    print(json.dumps({"checked": len(request_audit.paths(rows)), "problems": problems}, indent=1))
    return EXIT_PROBLEM if problems else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
