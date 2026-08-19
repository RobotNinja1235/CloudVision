"""Regenerate `backend/requirements.lock.txt` from the active environment.

Run with the backend virtual environment's interpreter:

    backend/.venv/Scripts/python scripts/lock_backend_deps.py

Uses nothing but pip, so locking adds no dependency of its own.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = REPO_ROOT / "backend" / "requirements.lock.txt"

HEADER = """\
# CloudVision backend - fully pinned dependency lock.
#
# Generated from the verified development environment:
#     backend/.venv/Scripts/python scripts/lock_backend_deps.py
# (or `make backend-lock` / `./scripts/dev.ps1 backend-lock`)
#
# Purpose: reproducible installs, and offline installation in the target
# closed network. On a machine with internet access, mirror the wheels:
#
#     pip download -r requirements.lock.txt -d wheelhouse
#
# then, on the closed-network host:
#
#     pip install --no-index --find-links wheelhouse -r requirements.lock.txt
#     pip install --no-deps --no-index -e .
#
# Wheels are interpreter- and platform-specific: build the wheelhouse on the
# same OS and CPython version as the target host.
#
# This lock covers runtime AND dev dependencies, so a closed-network host can
# also run the test suite. Split it into a runtime-only lock if the deployment
# target ever needs a smaller footprint.
#
# `pyproject.toml` remains the source of truth for version ranges; this file
# records one resolved, tested set. Regenerate after changing dependencies.
"""


def main() -> int:
    result = subprocess.run(
        [sys.executable, "-m", "pip", "freeze", "--exclude-editable"],
        capture_output=True,
        text=True,
        check=True,
    )
    pinned = sorted(
        line.strip() for line in result.stdout.splitlines() if line.strip()
    )
    LOCK_PATH.write_text(
        HEADER + "\n" + "\n".join(pinned) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"Wrote {LOCK_PATH.relative_to(REPO_ROOT)} with {len(pinned)} pinned packages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
