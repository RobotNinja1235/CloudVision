"""Export a reproducible local field catalog; no database or network access."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.services.assistant.field_inventory import inventory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.jobs.export_assistant_schema")
    parser.add_argument("--out", type=Path, help="Write JSON to this path; otherwise print it")
    args = parser.parse_args(argv)
    payload = json.dumps(inventory(), ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.write_bytes(payload.encode("utf-8"))  # LF, whatever the platform
        print(f"Wrote {args.out}")
    else:
        print(payload, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
