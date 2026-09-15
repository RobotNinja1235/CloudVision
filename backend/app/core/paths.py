"""Where things are on disk, decided once.

Every path CloudVision reads from configuration is either absolute, or relative
**to the repository root** - never to whatever directory an operator happened to
be standing in when they started a process. The distinction is not academic: the
scheduler resolved ``input-export`` against the process working directory, so

    cd CloudVision        && python -m app.jobs...   # monitor ran
    cd CloudVision/backend && python -m app.jobs...  # "no_export_directory"

and the second form silently disabled WhatsApp ingestion while reporting a
perfectly ordinary-looking reason. A deployment that starts its scheduler from a
service directory would never have imported an export at all.

The root is derived from this file's own location, so it is the same answer in
every process, under every working directory, and from any entry point. Three
other modules had each re-derived it with their own ``parents[N]`` arithmetic;
this module is the one place that counts, and the constant is re-exported rather
than recomputed.

Nothing here imports application configuration. Callers pass the configured
value in, which keeps this module importable from anywhere - including from
``app.core.config`` itself - and keeps it trivially testable without an
environment.
"""

from __future__ import annotations

from pathlib import Path

#: ``backend/`` - the Python package root's parent.
#:
#: ``app/core/paths.py`` -> ``app/core`` -> ``app`` -> ``backend``.
BACKEND_DIR = Path(__file__).resolve().parents[2]

#: The CloudVision repository root, which is what relative configuration means.
REPO_ROOT = BACKEND_DIR.parent


def resolve_repo_path(value: str | Path) -> Path:
    """A configured path, anchored to the repository rather than the caller.

    An absolute value is returned untouched - a deployment that configures
    ``/var/lib/cloudvision/exports`` means exactly that. A relative value is
    resolved against :data:`REPO_ROOT`, which is what every ``.env`` example and
    every runbook in this repository has always meant by ``input-export``.
    """
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate.resolve()
    return (REPO_ROOT / candidate).resolve()


def resolve_export_directory(configured: str | Path) -> Path:
    """The canonical WhatsApp export directory.

    Thin by design: the *rule* is `resolve_repo_path`, and this exists so the
    scheduler and the manual importer name the same function rather than each
    remembering to apply the rule.
    """
    return resolve_repo_path(configured)


def export_file_candidates(requested: str | Path, directory: Path) -> list[Path]:
    """Where an operator's ``--file`` argument might reasonably mean.

    Ordered by intent, most specific first. An absolute path is taken literally
    and is the only candidate; containment is still checked by the caller, so
    being explicit is not a way around the canonical directory.

    For a relative argument the two forms the runbooks actually use both have to
    work from any directory:

    ``_chat.txt``                 -> inside the export directory
    ``input-export/_chat.txt``    -> from the repository root

    and the caller's own working directory is tried last, so somebody standing
    in the export directory and typing the name they can see still gets what
    they expect. Every candidate is returned resolved, and the caller rejects
    any that escapes the canonical directory - so this widens *convenience*,
    never reach.
    """
    candidate = Path(requested)
    if candidate.is_absolute():
        return [candidate.resolve()]

    ordered = [
        (directory / candidate).resolve(),
        (REPO_ROOT / candidate).resolve(),
        (Path.cwd() / candidate).resolve(),
    ]

    seen: set[Path] = set()
    unique: list[Path] = []
    for path in ordered:
        if path not in seen:
            seen.add(path)
            unique.append(path)
    return unique


def resolve_export_request(requested: str | Path, directory: Path) -> Path:
    """The one path an operator's ``--file`` argument refers to.

    The first candidate that exists wins. When none exists the *first* candidate
    is returned rather than the caller's guess, so the resulting error names the
    canonical directory - "not in input-export/" is a far more useful thing to
    read than the accidental absolute path a shell happened to produce.

    Existence is all that is decided here. Containment, file-ness and suffix
    remain the selector's job, which is what keeps traversal and symlink
    refusal in one place.
    """
    candidates = export_file_candidates(requested, directory)
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


__all__ = [
    "BACKEND_DIR",
    "REPO_ROOT",
    "export_file_candidates",
    "resolve_export_directory",
    "resolve_export_request",
    "resolve_repo_path",
]
