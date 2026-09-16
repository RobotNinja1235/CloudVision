"""Accepting a replacement export from the browser, safely.

The owner's workflow has always been "drop the new `_chat.txt` into
`input-export/`". This is that same act performed from the Knowledge Sources
page, and it is deliberately the *same* act: the upload replaces exactly the
file the automatic pipeline reads, so the scheduler, the manual CLI and the
upload end up at one canonical export rather than three. Nothing watches that
file for changes - this upload *is* the change, and it records what it did.

**Replacement is the last step, not the first.** This is the correction an
independent review forced. The previous version streamed to a temporary file,
validated it, and then replaced the canonical export *before ingestion had been
attempted* - so a file that parsed but failed to ingest left the system with the
old known-good export already destroyed and a new one that demonstrably could
not be imported. "Nothing was changed" was printed in the error message while
the change had already happened.

The order is now:

    stage  ->  validate  ->  (caller: lock, check semantics, ingest, project,
                              publish)  ->  promote  ->  (caller: search, ack)

`stage` writes a **durable staged candidate** under `input-export/.staging/`,
never touching the live file. `promote` is a separate call the caller makes only
once the candidate has actually been ingested and published. Every failure in
between leaves the canonical export exactly as it was, and leaves the candidate
on disk with a manifest beside it so a crash is recoverable rather than merely
survivable.

Four rules carry the rest, and each exists because of a specific way this could
destroy data.

**Never write into the live file.** The upload streams into the staging
directory. A browser tab closed halfway through, a dropped connection, or a file
that turns out not to be a WhatsApp export therefore leaves the current export
exactly as it was.

**Replace atomically.** `os.replace` within one filesystem is atomic, so the
monitor - which may be running in another process at that moment - sees either
the old file or the new one, never a partially written one. The staging
directory is a child of the destination directory for exactly this reason: a
rename across filesystems is a copy, and a copy is not atomic.

**The client never supplies a path, and the computed one is still checked.**
The destination is computed here, from configuration, so `..%2f`, absolute paths
and UNC paths are impossible rather than filtered. That was believed to settle
it, and it does not: the *configured* directory, the staging directory and the
canonical file are all still filesystem objects that a symlink or a junction can
point somewhere else entirely. A `_chat.txt` symlinked out of the tree would
have had `os.replace` write through it. Every path this module writes to is
therefore resolved and proved to be inside the configured export root, with the
same rule `selector.resolve_explicit` applies to an operator's `--file`.

**Validate as an export before accepting it.** A `.txt` file is not evidence of
anything. The bytes must decode as UTF-8, the parser must find at least one
message in them, and the timestamps must not go backwards - the last because a
message's identity is its second plus its position within that second, so a
regression would mint a duplicate identity (see `source_key.OrdinalAssigner`).
The realistic accident is uploading the wrong file - a CSV, a PDF renamed, the
previous *year's* export - and a file that parses to zero messages would import
successfully, publish an empty projection and replace a working one.

Size is bounded while streaming rather than after, so an oversized upload is
refused without ever being held in memory or written in full.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.core.logging import get_logger
from app.services.whatsapp import selector
from app.services.whatsapp.normalization import file_sha256
from app.services.whatsapp.parser import WhatsAppExportParser
from app.services.whatsapp.source_key import NonMonotonicTimestampError, OrdinalAssigner

logger = get_logger(__name__)

COMPONENT = "whatsapp_upload"

#: A candidate identity: the SHA-256 of its own bytes.
_TOKEN = re.compile(r"[0-9a-f]{64}")

#: The largest export accepted, in bytes.
#:
#: 256 MB. A million-message export of this corpus is roughly 100 MB, so this is
#: comfortably above the scale the system is designed for and far below anything
#: that could exhaust the disk. It is a guard against a mistaken upload - a video,
#: a disk image - rather than a capacity policy.
MAX_UPLOAD_BYTES = 256 * 1024 * 1024

#: Read granularity while streaming to disk.
CHUNK_BYTES = 1024 * 1024

#: Where a candidate waits between validation and promotion.
#:
#: A directory rather than a sibling file, for two reasons. `selector`'s own
#: discovery iterates the export directory and takes *files*, so a candidate
#: inside a subdirectory cannot be mistaken for an export to import. And a
#: single well-known location is what makes a crash recoverable: after an
#: unclean shutdown there is one place to look.
STAGING_DIR_NAME = ".staging"

#: How long an unconfirmed candidate is kept before a later upload sweeps it.
#:
#: Long enough that an operator can validate, read what it says, think, and
#: confirm; short enough that abandoned uploads do not accumulate. Sweeping
#: happens on staging rather than on a timer, because that is the only moment
#: anything here runs.
CANDIDATE_TTL = timedelta(hours=12)


def candidate_name(token: str) -> str:
    """The staged file's name, which **is** its identity.

    Content-addressed: the name carries the digest of the bytes inside it, so a
    token names exactly one immutable file and two concurrent validations cannot
    tread on each other.

    An independent review found the previous scheme - one fixed
    `.staging/_chat.txt` - failing exactly that way: stage A, stage B, confirm
    A, and A's token promoted B's bytes, because there was only ever one file
    and B had overwritten it. A token is a promise about *which bytes*, and a
    promise about bytes has to be kept by the filesystem, not by hoping nobody
    uploads twice.

    Keeps the `.txt` suffix because the selector refuses anything else, and the
    candidate is ingested from where it lies.
    """
    return f"{token}.txt"


def manifest_name(token: str) -> str:
    """Written beside its own candidate, so a recovery knows what each one is
    without re-reading a million-message file to find out."""
    return f"{token}.json"


class UploadRejected(ValueError):
    """The uploaded bytes are not an export this system will accept.

    One class with a reason rather than a family of them: every case ends the
    same way - nothing is written to the canonical export, the existing one is
    untouched, and the operator is told what was wrong with the file they chose.
    """


class UploadPathError(RuntimeError):
    """A path this module would have written to is not inside the export root.

    Separate from :class:`UploadRejected` because it is not about the operator's
    file: it means the *deployment's* filesystem does not look the way the
    configuration claims, and no upload should proceed until that is understood.
    """


@dataclass(frozen=True)
class StagedCandidate:
    """A validated export, staged and **not yet** in place."""

    #: Where the validated bytes are, right now.
    path: Path
    #: Where :func:`promote` will move them.
    target: Path
    size: int
    #: What the parser found. Reported so the browser can say "we read 1,240
    #: messages from this file" before ingestion has done anything, which is the
    #: reassurance an operator replacing a year of history actually wants.
    logical_messages: int
    #: SHA-256 of the accepted bytes.
    #:
    #: Carried rather than recomputed by the caller. The scheduler records this
    #: as the content it has processed, and re-reading a million-message file to
    #: learn a digest this function already computed is exactly the cost the
    #: upload-triggered design exists to avoid.
    sha256: str


def _resolved_root(export_dir: Path) -> Path:
    """The export directory as it really is on disk.

    `resolve()` follows links, so a configured directory that is itself a
    junction is compared as its target. Everything else in this module is
    checked against this value.
    """
    return export_dir.resolve()


def _assert_inside(root: Path, candidate: Path, *, what: str) -> Path:
    """Prove a path this module is about to write to lies inside ``root``.

    Resolved first, so a symlink or a junction is judged by where it actually
    leads rather than by where its name suggests. A `_chat.txt` symlinked to
    somewhere outside the tree is the case that matters: `os.replace` would
    follow it and write through.

    Returns the resolved path, so a caller cannot accidentally use the
    unresolved one afterwards.
    """
    resolved = candidate.resolve()
    if resolved != root and not resolved.is_relative_to(root):
        raise UploadPathError(
            f"the {what} resolves to {resolved}, which is outside the configured "
            f"export directory {root}. Refusing to write there. A symbolic link or "
            "junction in the export directory is the usual cause."
        )
    return resolved


def destination(export_dir: Path) -> Path:
    """Where an upload lands. Computed, never supplied - and still checked."""
    root = _resolved_root(export_dir)
    return _assert_inside(root, root / selector.MONITORED_EXPORT_NAME, what="canonical export")


def staging_directory(export_dir: Path) -> Path:
    """Where a candidate waits. Computed, never supplied - and still checked."""
    root = _resolved_root(export_dir)
    return _assert_inside(root, root / STAGING_DIR_NAME, what="staging directory")


def candidate_path(export_dir: Path, token: str) -> Path:
    """One candidate's path, checked the same way.

    `token` must be a digest - 64 hex characters - and is validated as one
    before it is joined to anything. That is not defence in depth against a
    traversal the API could produce (the token comes from a digest CloudVision
    computed), it is a refusal to let a malformed identity become a path at all.
    """
    if not _TOKEN.fullmatch(token or ""):
        raise UploadPathError(
            f"{token!r} is not a candidate identity. A candidate is named by the "
            "SHA-256 of its own bytes."
        )
    root = _resolved_root(export_dir)
    return _assert_inside(
        root, staging_directory(export_dir) / candidate_name(token), what="candidate"
    )


def _manifest_path(export_dir: Path, token: str) -> Path:
    if not _TOKEN.fullmatch(token or ""):
        raise UploadPathError(f"{token!r} is not a candidate identity.")
    root = _resolved_root(export_dir)
    return _assert_inside(
        root, staging_directory(export_dir) / manifest_name(token), what="manifest"
    )


def _validate(path: Path, *, date_order: str, timezone: str) -> int:
    """How many messages the parser reads, and whether the file is well ordered.

    The same parser the importer uses, so "this will import" is answered by the
    thing that will do the importing rather than by a second opinion about what
    a WhatsApp export looks like.

    Source order is proved here rather than left to ingestion, because ingestion
    publishes a page at a time: a regression eight hundred messages in would be
    discovered with eight hundred rows already committed. Validation happens
    while the canonical export is still untouched, which is the whole point of
    staging.

    This is a second full parse of the file - validation here, then ingestion
    afterwards - and that is accepted deliberately. Stopping at the first
    message would prove the file is an export just as well, but the count is
    what lets the browser say "7 new out of 1,240 in this file", which is the
    reassurance somebody replacing a year of history is actually looking for.
    Parsing is CPU and a sequential read, with no database and no network, and
    an upload is a manual act rather than something on a cadence.
    """
    parser = WhatsAppExportParser(date_order=date_order, timezone=timezone)
    assigner = OrdinalAssigner()

    def lines() -> Iterator[str]:
        with path.open("r", encoding="utf-8-sig", errors="strict", newline="") as handle:
            yield from handle

    count = 0
    for parsed in parser.parse(lines()):
        assigner.assign(parsed.timestamp)
        count += 1
    return count


async def stage(
    chunks: AsyncIterator[bytes],
    *,
    export_dir: Path,
    date_order: str,
    timezone: str,
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> StagedCandidate:
    """Stream an upload to the staging directory and validate it.

    **The canonical export is not touched.** On return the candidate is on disk,
    validated, with a manifest beside it; the caller decides whether it is ever
    promoted.

    Raises :class:`UploadRejected` if the upload is empty, oversized, not UTF-8,
    not something the parser can read messages out of, or not well ordered.
    Raises :class:`UploadPathError` if any path involved leaves the export root.
    """
    export_dir.mkdir(parents=True, exist_ok=True)
    root = _resolved_root(export_dir)
    target = destination(export_dir)
    staging = staging_directory(export_dir)
    staging.mkdir(parents=True, exist_ok=True)
    # Re-checked after creation: a directory that existed already may be a link,
    # and `mkdir(exist_ok=True)` would not have told us.
    staging = _assert_inside(root, staging, what="staging directory")

    # A unique part-file, so two uploads arriving together cannot interleave
    # their bytes in one file. Only one of them will win the rename, and the
    # caller's writer lock decides which of them proceeds.
    part = _assert_inside(root, staging / f".upload-{uuid.uuid4().hex}.part", what="upload part")

    written = 0
    try:
        with part.open("wb") as handle:
            async for chunk in chunks:
                written += len(chunk)
                if written > max_bytes:
                    raise UploadRejected(
                        f"The file is larger than the {max_bytes // (1024 * 1024)} MB limit. "
                        "Export the chat without media and try again."
                    )
                handle.write(chunk)

        if written == 0:
            raise UploadRejected(
                "The file is empty. Nothing was changed; the previous export is still in place."
            )

        try:
            messages = _validate(part, date_order=date_order, timezone=timezone)
        except UnicodeDecodeError:
            raise UploadRejected(
                "The file is not valid UTF-8 text, so it is not a WhatsApp export. "
                "Nothing was changed."
            ) from None
        except NonMonotonicTimestampError as exc:
            raise UploadRejected(
                f"The export's timestamps go backwards at message {exc.position}. "
                "CloudVision identifies a message by its timestamp and its position "
                "within that second, so a file that steps backwards in time would "
                "give two different messages the same identity. Nothing was changed; "
                "the previous export is still in place."
            ) from None

        if messages == 0:
            raise UploadRejected(
                "No WhatsApp messages could be read from this file. It is probably "
                "not a chat export, or was exported in an unsupported format. "
                "Nothing was changed."
            )

        # Computed here, while the bytes are already being read, so the
        # scheduler never has to re-read the export to learn what it holds. It
        # is also the candidate's identity: the file is named after it.
        digest = file_sha256(part)
        final = candidate_path(export_dir, digest)

        # Atomic within the staging directory. From here the candidate is
        # durable and named, which is what makes a crash recoverable - and the
        # name is the digest, so a concurrent validation of different bytes
        # lands on a different file and neither can overwrite the other.
        os.replace(part, final)
    except BaseException:
        part.unlink(missing_ok=True)
        raise

    candidate = StagedCandidate(
        path=final, target=target, size=written, logical_messages=messages, sha256=digest
    )
    _write_manifest(export_dir, candidate, stage_reached="staged")
    _sweep(export_dir, keep=digest)

    logger.info(
        "whatsapp_export_staged",
        extra={
            # Counters and paths, never message content.
            "component": COMPONENT,
            "path": str(final),
            "bytes": written,
            "logical_messages": messages,
        },
    )
    return candidate


def _write_manifest(export_dir: Path, candidate: StagedCandidate, *, stage_reached: str) -> None:
    """Record what the candidate is and how far it got.

    Small and boring on purpose: enough for a recovery to decide what to do
    without re-parsing the file, and nothing that could be mistaken for the
    authoritative pipeline state, which lives in the database.
    """
    payload = {
        "sha256": candidate.sha256,
        "bytes": candidate.size,
        "logical_messages": candidate.logical_messages,
        "target": str(candidate.target),
        "stage": stage_reached,
        "staged_at": datetime.now(UTC).isoformat(),
    }
    _manifest_path(export_dir, candidate.sha256).write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )


def read_manifest(export_dir: Path, token: str) -> dict[str, object] | None:
    """One candidate's manifest, if that candidate is waiting.

    Returns ``None`` when this token has nothing staged, which is the ordinary
    state for every token but the one in hand. A manifest that cannot be read is
    treated as absent: a recovery must not crash on a half-written bookkeeping
    file.
    """
    try:
        path = _manifest_path(export_dir, token)
    except UploadPathError:
        return None
    if not path.is_file():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def load_candidate(export_dir: Path, token: str) -> StagedCandidate | None:
    """The candidate this token names, if it is still staged and still itself.

    **The digest is re-verified against the bytes on disk.** The token is a
    promise about which bytes will be promoted, and a promise nobody checks is
    a hope; a candidate whose content no longer hashes to its own name is
    refused rather than promoted.
    """
    try:
        path = candidate_path(export_dir, token)
    except UploadPathError:
        return None
    if not path.is_file():
        return None

    manifest = read_manifest(export_dir, token) or {}
    if file_sha256(path) != token:
        logger.error(
            "whatsapp_candidate_digest_mismatch",
            extra={"component": COMPONENT, "token": token[:12]},
        )
        return None

    return StagedCandidate(
        path=path,
        target=destination(export_dir),
        size=int(manifest.get("bytes") or path.stat().st_size),
        logical_messages=int(manifest.get("logical_messages") or 0),
        sha256=token,
    )


def pending_candidates(export_dir: Path) -> list[str]:
    """Every candidate token currently staged, newest first.

    What a crash recovery needs: after an unclean shutdown the question "was
    there an upload in flight, and which" has an answer on disk rather than
    being lost with the request.
    """
    try:
        staging = staging_directory(export_dir)
    except UploadPathError:
        return []
    if not staging.is_dir():
        return []
    found = [
        (entry.stat().st_mtime, entry.stem)
        for entry in staging.glob("*.txt")
        if entry.is_file() and _TOKEN.fullmatch(entry.stem)
    ]
    return [token for _, token in sorted(found, reverse=True)]


def promote(export_dir: Path, candidate: StagedCandidate) -> Path:
    """Make **this** staged candidate the canonical export. Atomic.

    Called **after** the candidate has been ingested and its projection
    published, never before. Both paths are re-checked immediately beforehand,
    because the filesystem can change between staging and promotion and this is
    the one call that overwrites the owner's history.

    The source is addressed by the candidate's own digest, so what is promoted
    is what the operator confirmed even if other validations happened in
    between. The digest is checked once more here, immediately before the
    replace, so the bytes that land are provably the bytes that were approved.
    """
    root = _resolved_root(export_dir)
    source = _assert_inside(root, candidate.path, what="candidate")
    target = _assert_inside(root, candidate.target, what="canonical export")
    if not source.is_file():
        raise UploadPathError(
            f"the staged candidate {source} is no longer on disk, so there is nothing "
            "to promote. The canonical export was not changed."
        )
    if file_sha256(source) != candidate.sha256:
        raise UploadPathError(
            "the staged candidate no longer matches the digest it was approved under, "
            "so it is not the file that was confirmed. The canonical export was not "
            "changed."
        )

    os.replace(source, target)
    _manifest_path(export_dir, candidate.sha256).unlink(missing_ok=True)
    # Anything else staged is moot now: the operator chose this one.
    _sweep(export_dir, keep=None)
    logger.info(
        "whatsapp_export_promoted",
        extra={"component": COMPONENT, "path": str(target), "bytes": candidate.size},
    )
    return target


def _sweep(export_dir: Path, *, keep: str | None) -> None:
    """Remove abandoned candidates, never the one in hand.

    Bounded housekeeping rather than a policy: a validation that is never
    confirmed would otherwise leave its bytes in the staging directory for ever.
    Anything older than :data:`CANDIDATE_TTL` goes, and a promotion sweeps
    everything because the decision has been made.
    """
    try:
        staging = staging_directory(export_dir)
    except UploadPathError:
        return
    if not staging.is_dir():
        return

    cutoff = (datetime.now(UTC) - CANDIDATE_TTL).timestamp()
    for entry in list(staging.glob("*.txt")) + list(staging.glob("*.json")):
        if not entry.is_file():
            continue
        token = entry.stem
        if not _TOKEN.fullmatch(token) or token == keep:
            continue
        try:
            if keep is None or entry.stat().st_mtime < cutoff:
                entry.unlink(missing_ok=True)
        except OSError:
            # Housekeeping must never fail an upload.
            continue


def discard(export_dir: Path, token: str) -> None:
    """Remove a staged candidate and its manifest.

    Used when a candidate will never be promoted - a refused upload, or a
    recovery that decided the candidate is superseded. Never touches the
    canonical export.
    """
    try:
        candidate_path(export_dir, token).unlink(missing_ok=True)
        _manifest_path(export_dir, token).unlink(missing_ok=True)
    except UploadPathError:
        return


__all__ = [
    "CANDIDATE_TTL",
    "CHUNK_BYTES",
    "MAX_UPLOAD_BYTES",
    "STAGING_DIR_NAME",
    "StagedCandidate",
    "UploadPathError",
    "UploadRejected",
    "candidate_name",
    "candidate_path",
    "destination",
    "discard",
    "load_candidate",
    "manifest_name",
    "pending_candidates",
    "promote",
    "read_manifest",
    "stage",
    "staging_directory",
]
