"""Comparing the copy with ServiceNow, record by record and file by file.

A manual tool: it reads ServiceNow (GET), so it runs only when an operator asks for it -
never from a request a user makes. The page is served from the copy alone; this is how
"the copy matches" becomes something *observed* on the company's own data, not assumed
from a double.

What is compared is what a person would see differ:

* the form's fields - each name's raw value;
* the files - which attachments there are, by identity, and in which column;
* each related table - its state, and for a loaded one its rows by identity and the
  text of every cell;
* with ``--content``, each stored file's **bytes**: the source's own download against
  what PostgreSQL holds, by size and SHA-256.

What is *not* compared: ``fetched_at`` (the two reads are minutes apart by design),
the order of cells inside a row's identity, and a section the copy reports as
``not_synced`` against one the source reports as loaded - that is listed, as a
difference of *coverage*, because it means the copy has not caught up yet rather than
that it is wrong.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models.activity_children import ActivityAttachmentContent, ActivityAttachmentFile
from app.services.activity_children import streams
from app.services.activity_coordination.attachments import MAX_FILE_BYTES
from app.services.activity_coordination.record import ActivityRecord
from app.services.activity_coordination.related import identity
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.exceptions import ServiceNowError


@dataclass
class Difference:
    activity: str
    piece: str
    #: ``coverage`` - the copy has not published it yet; ``content`` - it has, and it
    #: differs.
    kind: str
    detail: str


@dataclass
class Comparison:
    compared: int = 0
    differences: list[Difference] = field(default_factory=list)

    @property
    def matching(self) -> bool:
        return not self.differences

    @property
    def content_differences(self) -> list[Difference]:
        return [d for d in self.differences if d.kind == "content"]


def _fields(record: ActivityRecord) -> dict[str, tuple[str, str | None, str]]:
    # The copy keeps a reference as the name a person reads (the Change mirror holds
    # the team and the service that way), the source as an identity: what is
    # comparable is the name. The kind and the label are compared too - a field the
    # page would draw differently is a difference.
    return {
        f.name: (f.kind, f.display if f.kind == "reference" else f.value, f.label)
        for f in record.form.fields
    }


def _files(record: ActivityRecord) -> dict[str, str | None]:
    return {file.sys_id: group.field for group in record.attachments.groups for file in group.files}


def compare_record(activity: str, copy: ActivityRecord, live: ActivityRecord) -> list[Difference]:
    found: list[Difference] = []

    if copy.form.state == "loaded" and live.form.state == "loaded":
        mine, theirs = _fields(copy), _fields(live)
        for name in sorted(set(mine) | set(theirs)):
            if mine.get(name) != theirs.get(name):
                found.append(
                    Difference(
                        activity,
                        f"form.{name}",
                        "content",
                        f"copy {mine.get(name)!r} / source {theirs.get(name)!r}",
                    )
                )

    if copy.attachments.state == "not_synced":
        found.append(Difference(activity, "files", "coverage", "not published yet"))
    elif copy.attachments.state == live.attachments.state == "loaded":
        mine_files, their_files = _files(copy), _files(live)
        if mine_files != their_files:
            found.append(
                Difference(
                    activity,
                    "files",
                    "content",
                    f"copy {sorted(mine_files.items(), key=str)} / "
                    f"source {sorted(their_files.items(), key=str)}",
                )
            )

    live_sections = {s.spec.key: s for s in live.sections}
    for section in copy.sections:
        other = live_sections.get(section.spec.key)
        if other is None:
            continue
        if section.state == "not_synced":
            found.append(Difference(activity, section.spec.key, "coverage", "not published yet"))
            continue
        if section.state != other.state:
            found.append(
                Difference(
                    activity,
                    section.spec.key,
                    "content",
                    f"state copy {section.state} / source {other.state}",
                )
            )
            continue
        if section.state != "loaded":
            continue
        mine_rows = {row.sys_id: [c.display for c in row.cells] for row in section.rows}
        their_rows = {row.sys_id: [c.display for c in row.cells] for row in other.rows}
        if mine_rows != their_rows or section.total != other.total:
            found.append(
                Difference(
                    activity,
                    section.spec.key,
                    "content",
                    f"rows copy {len(mine_rows)} (total {section.total}) / "
                    f"source {len(their_rows)} (total {other.total})",
                )
            )
    return found


def compare_records(copy: dict[str, ActivityRecord], live: dict[str, ActivityRecord]) -> Comparison:
    result = Comparison()
    for activity, mine in copy.items():
        theirs = live.get(activity)
        if theirs is None:
            continue
        result.compared += 1
        result.differences.extend(compare_record(activity, mine, theirs))
    return result


# --- the files' bytes ----------------------------------------------------------------------

MATCH = "match"
DIFFERENT = "different"
NOT_STORED = "not_stored"
OUTDATED = "outdated"
NOT_IN_SOURCE = "not_in_source"
NOT_IN_COPY = "not_in_copy"
UNREADABLE = "unreadable"


@dataclass(frozen=True)
class FileComparison:
    """One file, the copy against the source: identities, sizes, digests and versions."""

    sys_id: str
    activity: str
    verdict: str
    local_bytes: int | None = None
    local_sha256: str | None = None
    local_version: str | None = None
    source_bytes: int | None = None
    source_sha256: str | None = None
    source_version: str | None = None


@dataclass
class ContentComparison:
    files: list[FileComparison] = field(default_factory=list)

    @property
    def differing(self) -> list[FileComparison]:
        return [f for f in self.files if f.verdict != MATCH]


class _Discard:
    """A sink that keeps nothing: the source's bytes are only counted and hashed."""

    def seek(self, *_: object) -> None:
        return None

    def truncate(self, *_: object) -> None:
        return None

    def write(self, data: bytes) -> int:
        return len(data)


def compare_content(
    client: ServiceNowClient,
    session_factory: sessionmaker[Session],
    *,
    instance: str,
    activities: Sequence[str],
) -> ContentComparison:
    """Each file of these activities: what PostgreSQL stores against what the source serves.

    The source is asked twice per file, both GET: its attachment record (version, size)
    and its bytes (counted and hashed as they arrive, never kept). A file the source has
    and the copy lacks is ``not_in_copy``; one the copy holds and the source no longer
    lists is ``not_in_source`` - a *report*, never a deletion.
    """
    result = ContentComparison()
    wanted = list(dict.fromkeys(activities))
    if not wanted:
        return result
    source_rows, _ = streams.read_attachments(client, wanted)
    source = {identity(row.get("sys_id")): row for row in source_rows}

    f, c = ActivityAttachmentFile, ActivityAttachmentContent
    with session_factory() as session:
        local = {
            file.sys_id: (file, stored)
            for file, stored in session.execute(
                select(f, c)
                .outerjoin(c, (c.source_instance == f.source_instance) & (c.sys_id == f.sys_id))
                .where(
                    f.source_instance == instance,
                    f.activity_sys_id.in_(wanted),
                    f.missing_at.is_(None),
                )
            ).all()
        }
        session.commit()

    for sys_id in sorted(set(source) | set(local)):
        file, stored = local.get(sys_id, (None, None))
        row = source.get(sys_id)
        activity = (
            file.activity_sys_id if file else identity(row.get("table_sys_id") if row else "")
        )
        local_bytes = stored.byte_count if stored else None
        local_sha = stored.sha256 if stored else None
        local_version = (
            (stored.source_updated_raw or stored.source_updated_at.isoformat()) if stored else None
        )
        if row is None:
            result.files.append(
                FileComparison(
                    sys_id, activity, NOT_IN_SOURCE, local_bytes, local_sha, local_version
                )
            )
            continue
        source_version = identity(row.get("sys_updated_on")) or None
        if file is None:
            result.files.append(
                FileComparison(sys_id, activity, NOT_IN_COPY, source_version=source_version)
            )
            continue
        try:
            received = client.download_attachment(sys_id, _Discard(), max_bytes=MAX_FILE_BYTES)  # type: ignore[arg-type]
        except ServiceNowError:
            result.files.append(
                FileComparison(
                    sys_id,
                    activity,
                    UNREADABLE,
                    local_bytes,
                    local_sha,
                    local_version,
                    source_version=source_version,
                )  # fmt: skip
            )
            continue
        if stored is None:
            verdict = NOT_STORED
        elif stored.sha256 == received.sha256 and stored.byte_count == received.byte_count:
            verdict = MATCH
        elif source_version and local_version and source_version > local_version:
            verdict = OUTDATED
        else:
            verdict = DIFFERENT
        result.files.append(
            FileComparison(
                sys_id,
                activity,
                verdict,
                local_bytes,
                local_sha,
                local_version,
                received.byte_count,
                received.sha256,
                source_version,
            )  # fmt: skip
        )
    return result


__all__ = [
    "DIFFERENT",
    "MATCH",
    "NOT_IN_COPY",
    "NOT_IN_SOURCE",
    "NOT_STORED",
    "OUTDATED",
    "UNREADABLE",
    "Comparison",
    "ContentComparison",
    "Difference",
    "FileComparison",
    "compare_content",
    "compare_record",
    "compare_records",
]
