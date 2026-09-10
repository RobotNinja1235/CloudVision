"""Every module has to be importable on its own.

A circular import is invisible until something imports the modules in the
unlucky order. Phase 15.7 introduced one - `app.services.sync.cursor` reached
into `app.services.servicenow.importer` for a formatting function, and that
module imports back into `app.services.sync` - and nothing caught it: the whole
test suite passed, because pytest's conftest happens to import the application
in an order where the cycle resolves. It surfaced as the scheduler refusing to
start:

    ImportError: cannot import name 'IndexAction' from partially initialized
    module 'app.services.search.freshness'

The property that was actually broken is the simple one below. `import X` must
work for any X, from a cold interpreter, with nothing else imported first -
which is exactly what a process entry point does.

Each module is imported in its own subprocess, because that is the only way to
ask the question: once a module is in `sys.modules`, importing it again proves
nothing, and the import order inside one pytest process is fixed by whatever
ran first.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

#: The modules the Phase 15.7 cycle broke, plus the entry points that load
#: them. Every one of these failed a bare `import` at commit `ddfd1ec`.
#:
#: Not the whole package tree: this is a regression guard, and a sweep of every
#: module would spend a minute of CI proving things no bug has ever touched.
STANDALONE_IMPORTS = (
    # The two halves of the cycle.
    "app.services.sync.cursor",
    "app.services.servicenow.importer",
    # Reached through it, and broken by it.
    "app.services.search.freshness",
    "app.services.search.knowledge_refresh",
    "app.services.company_knowledge.publication",
    "app.services.source_publication",
    # The leaf that dragged the whole tree in through the package init.
    "app.services.sync.locking",
    "app.services.sync.watermark",
    # The process entry points. The scheduler is the one that failed.
    "app.jobs.servicenow_sync_scheduler",
    "app.jobs.servicenow_sync",
    "app.jobs.initial_servicenow_import",
    "app.main",
)


@pytest.mark.parametrize("module", STANDALONE_IMPORTS)
def test_the_module_imports_from_a_cold_interpreter(module: str) -> None:
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", f"import {module}"],
        capture_output=True,
        text=True,
        timeout=180,
    )

    assert result.returncode == 0, (
        f"`import {module}` failed on its own:\n{result.stderr.strip()[-2000:]}"
    )


def test_the_sync_package_init_imports_nothing() -> None:
    """Importing a submodule must not execute its siblings.

    `app/services/sync/__init__.py` used to re-export fifteen names from
    `audit` and `watermark`. Nothing imported any of them, and the cost was
    that `import app.services.sync.locking` - a few lines of advisory-lock
    arithmetic - ran `watermark`, which since Phase 15.7 runs `cursor`, which
    ran the entire ServiceNow importer tree. That is what turned one bad edge
    into four unimportable modules.

    Asserted on the loaded package rather than by reading the file, so it holds
    however the imports are spelled.
    """
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            sys.executable,
            "-c",
            "import sys; import app.services.sync.locking; "
            "print(','.join(sorted(m for m in sys.modules "
            "if m.startswith('app.services.sync.'))))",
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr

    loaded = {name for name in result.stdout.strip().split(",") if name}

    assert loaded == {"app.services.sync.locking"}, (
        "importing one submodule pulled in others: " + ", ".join(sorted(loaded))
    )
