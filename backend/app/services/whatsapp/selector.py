"""Choosing which export to import, and proving it did not move.

Two jobs that both protect against quiet corruption:

* pick exactly one file, deterministically, rather than sweeping a directory;
* refuse a file that is still being written, because half a conversation
  imported and marked successful is worse than no import at all.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.core.paths import resolve_export_directory, resolve_export_request
from app.services.whatsapp.exceptions import (
    ExportChangedError,
    ExportPathError,
    NoEligibleExportError,
    UnsupportedExportError,
)
from app.services.whatsapp.normalization import file_sha256
from app.services.whatsapp.types import ExportFile

#: The canonical directory. Not `export-input/`, which appears in older
#: planning text and is not the name the repository uses.
#:
#: Anchored to the repository root rather than left relative. A bare
#: ``Path("input-export")`` is resolved against the *process* working directory,
#: so the same configuration meant two different directories depending on where
#: a command was started from - and the wrong one simply looked absent.
DEFAULT_EXPORT_DIR = resolve_export_directory("input-export")

#: Archived exports live here and are never selected: re-importing them would
#: be a no-op, but scanning them makes "newest" meaningless.
ARCHIVE_DIR_NAME = "archive"

SUPPORTED_SUFFIX = ".txt"

#: The one canonical export, and the one an upload replaces.
#:
#: Nothing polls it: the upload is the arrival and records what it did. The name
#: is fixed so that the upload, the CLI and the scheduler all mean one file.
#:
#: A fixed name rather than "the newest `.txt`", because the workflow this
#: exists for is replacing the *same* file in place. Picking the newest would
#: make an operator's leftover export silently become the current projection,
#: and it would make "unchanged" impossible to define. The manual import command
#: still accepts any file, which is where choosing belongs.
#:
#: It lives here rather than in the scheduler because three callers need it now -
#: the scheduler, the upload endpoint and the runbook - and a constant that
#: decides where an upload lands must not be owned by a module the web process
#: has no reason to import.
MONITORED_EXPORT_NAME = "_chat.txt"

#: Suffixes a download or an editor leaves behind mid-write.
TEMP_SUFFIXES: tuple[str, ...] = (".tmp", ".part", ".crdownload", ".partial", ".swp", "~")

#: Extensions an operator plausibly supplies by mistake. Refused with an
#: explicit message rather than silently ignored, because "nothing happened"
#: is a terrible answer to "I put the export in the folder".
BUNDLE_SUFFIXES: tuple[str, ...] = (".zip", ".7z", ".rar", ".tar", ".gz")


@dataclass(frozen=True)
class Candidate:
    path: Path
    mtime_ns: int
    size: int

    @property
    def name(self) -> str:
        return self.path.name


def is_temp_name(name: str) -> bool:
    lowered = name.lower()
    return lowered.startswith((".", "~$")) or lowered.endswith(TEMP_SUFFIXES)


def list_candidates(directory: Path) -> list[Candidate]:
    """Eligible regular ``.txt`` files directly under the directory."""
    if not directory.is_dir():
        return []

    candidates: list[Candidate] = []
    for entry in directory.iterdir():
        # Directories are skipped, which is what keeps the archive
        # subdirectory out of selection without needing a special case.
        if not entry.is_file() or entry.is_symlink():
            continue
        if entry.suffix.lower() != SUPPORTED_SUFFIX or is_temp_name(entry.name):
            continue
        stat = entry.stat()
        if stat.st_size == 0:
            # An empty file is almost always an interrupted download. It
            # would import as zero messages and mark itself successful.
            continue
        candidates.append(Candidate(entry, stat.st_mtime_ns, stat.st_size))
    return candidates


def select_newest(directory: Path = DEFAULT_EXPORT_DIR) -> Path:
    """The newest eligible export.

    Ordered by ``mtime_ns`` descending, then by filename ascending. The
    tie-breaker matters: two files written in the same nanosecond would
    otherwise be picked by directory order, which is filesystem-dependent and
    would make the same directory import differently on two machines.
    """
    candidates = list_candidates(directory)
    if not candidates:
        raise NoEligibleExportError(
            f"No eligible WhatsApp export in {directory}/. Expected a non-empty "
            f"'{SUPPORTED_SUFFIX}' file directly in that directory."
        )
    candidates.sort(key=lambda item: (-item.mtime_ns, item.name))
    return candidates[0].path


def resolve_explicit(path: Path, directory: Path = DEFAULT_EXPORT_DIR) -> Path:
    """Validate an operator-supplied ``--file``.

    The argument is interpreted through the shared resolver, so the two forms
    the runbooks use - ``_chat.txt`` and ``input-export/_chat.txt`` - both mean
    the same file from any working directory. That is a convenience about
    *spelling*, not about reach: containment is still checked below on the
    resolved path, so no spelling walks out of the canonical directory with
    ``../..`` and no symlink smuggles a target from outside it.
    """
    resolved = resolve_export_request(path, directory)
    root = directory.resolve()
    if not resolved.is_relative_to(root):
        raise ExportPathError(
            f"{path} resolves outside {directory}/. Exports are read only from the "
            "canonical directory."
        )
    if not resolved.is_file():
        raise NoEligibleExportError(f"{path} is not a file.")
    reject_unsupported(resolved)
    return resolved


def reject_unsupported(path: Path) -> None:
    """Refuse anything that is not exported ``.txt`` chat history."""
    suffix = path.suffix.lower()
    if suffix in BUNDLE_SUFFIXES:
        raise UnsupportedExportError(
            f"{path.name} looks like an archive. CloudVision imports WhatsApp "
            "exported text chat history only; export the chat 'without media' and "
            "supply the .txt file."
        )
    if suffix != SUPPORTED_SUFFIX:
        raise UnsupportedExportError(
            f"{path.name} is not a supported export. Expected a '{SUPPORTED_SUFFIX}' file."
        )


def describe(path: Path) -> ExportFile:
    """Stat and hash the file, then confirm it did not move underneath us.

    Order matters: stat, then read every byte, then stat again. A file still
    being copied changes size or mtime between the two, and importing it
    would store a truncated conversation as a complete one.
    """
    before = path.stat()
    digest = file_sha256(path)
    after = path.stat()

    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ExportChangedError(
            f"{path.name} changed while it was being read. It is probably still "
            "being copied; retry once the copy has finished."
        )

    return ExportFile(
        path=str(path),
        name=path.name,
        size=after.st_size,
        mtime_ns=after.st_mtime_ns,
        sha256=digest,
    )


def verify_unchanged(export: ExportFile) -> None:
    """Re-check stability after parsing, before success is recorded."""
    stat = os.stat(export.path)  # noqa: PTH116 - stat only
    if (stat.st_size, stat.st_mtime_ns) != (export.size, export.mtime_ns):
        raise ExportChangedError(
            f"{export.name} changed during ingestion; the import was not marked successful."
        )


__all__ = [
    "ARCHIVE_DIR_NAME",
    "BUNDLE_SUFFIXES",
    "DEFAULT_EXPORT_DIR",
    "SUPPORTED_SUFFIX",
    "TEMP_SUFFIXES",
    "Candidate",
    "describe",
    "is_temp_name",
    "list_candidates",
    "reject_unsupported",
    "resolve_explicit",
    "select_newest",
    "verify_unchanged",
]
