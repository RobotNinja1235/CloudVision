"""A small world for the files' bytes: three activities, a mapped section, files in the source.

Used by the tests that put an attachment's bytes in PostgreSQL and serve them from there.
The source is the in-memory instance of :mod:`activity_children_support`, which honours the
encoded queries the synchronisation really sends and serves each file's bytes the way the
test says (whole, cut short, mis-declared, compressed, changed meanwhile).

Everything is test data. What these prove is what CloudVision asks for and how it stores
and serves the answer - not that a particular ServiceNow instance behaves this way.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.activity_children import ActivityAttachmentContent, ActivityAttachmentFile
from app.models.servicenow import ChangeRequest
from app.services.activity_children.mapping import SOURCE_NAME
from app.services.activity_children.service import ActivityChildrenSyncService

from .activity_children_support import (
    INSTANCE,
    Blob,
    FakeServiceNow,
    dictionary_entry,
    row,
    sys_id,
)

__all__ = [
    "A",
    "B",
    "C",
    "CHANGE",
    "EXECUTION",
    "FILE_COLUMN",
    "INSTANCE",
    "NOW",
    "V1",
    "V2",
    "V3",
    "Blob",
    "change_file",
    "downloads_of",
    "file_ids",
    "mirror",
    "put_file",
    "remove_file",
    "service",
    "settings",
    "stored_of",
    "wipe",
    "world",
]

CHANGE = "change_request"
EXECUTION = "u_perform_change"
FILE_COLUMN = "u_previous_a"
A, B, C = sys_id("a"), sys_id("b"), sys_id("c")
NOW = datetime(2026, 10, 6, 12, 0, 0, tzinfo=UTC)
#: Three source versions of a file, as the instance writes them (UTC, second precision). The
#: first predates every cycle; the others fall after the cursor the first cycle starts
#: (five minutes behind ``NOW``), so each is found by the cycle that follows its edit.
V1 = "2026-10-02 08:15:00"
V2 = "2026-10-06 12:04:00"
V3 = "2026-10-06 12:14:00"


def wipe(engine: Engine) -> None:
    """Empty everything the children synchronisation owns (the content goes with its file)."""
    with engine.begin() as connection:
        for table in (
            "activity_child_rows",
            "activity_attachment_files",
            "activity_child_state",
            "activity_child_sources",
            "change_classifications",
            "change_request",
        ):
            connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list
        connection.execute(
            text("DELETE FROM sync_state WHERE source_name = :s"), {"s": SOURCE_NAME}
        )
        connection.execute(text("DELETE FROM sync_runs WHERE source_name = :s"), {"s": SOURCE_NAME})


def settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "servicenow_url": None,
        "activity_children_batch_size": 20,
        "activity_children_page_size": 200,
        "activity_children_concurrency": 2,
        "activity_attachments_concurrency": 2,
        "activity_attachments_round_files": 8,
        "activity_attachments_attempts_per_run": 2,
        # The files window has its own tests (test_activity_files_window.py); the content tests
        # are about the fill and the bytes, so its one extra list is off unless a test turns it on.
        "activity_files_window_enabled": False,
        **overrides,
    }
    return Settings(**values)  # type: ignore[arg-type]


def mirror(session_factory: sessionmaker[Session], *ids: str) -> None:
    with session_factory() as session:
        for index, activity in enumerate(ids):
            session.add(
                ChangeRequest(
                    sys_id=activity,
                    number=f"CHG{index:07d}",
                    short_description=f"activity {index}",
                    description="<p>Move the <b>workloads</b></p>",
                    sys_created_on=NOW - timedelta(days=30),
                    sys_updated_on=NOW - timedelta(days=1),
                    u_state=-3,
                    u_type=0,
                    assignment_group="Data",
                    business_service="PostgreSQL",
                    start_date=NOW + timedelta(days=index + 1),
                    end_date=NOW + timedelta(days=index + 1, hours=3),
                    u_duration=timedelta(hours=3),
                )
            )
        session.commit()


def world(session_factory: sessionmaker[Session], *activities: str) -> FakeServiceNow:
    """The mirror holds these activities; the instance has one mapped related table."""
    activities = activities or (A, B, C)
    fake = FakeServiceNow(
        tables={CHANGE, EXECUTION},
        dictionary={
            CHANGE: [
                dictionary_entry(CHANGE, "number", "string", "Number"),
                dictionary_entry(CHANGE, "short_description", "string", "Short description"),
                dictionary_entry(CHANGE, "description", "html", "Description"),
                dictionary_entry(CHANGE, "u_state", "integer", "סטטוס פעילות"),
                dictionary_entry(CHANGE, "start_date", "glide_date_time", "Planned start date"),
                dictionary_entry(CHANGE, FILE_COLUMN, "file_attachment", "תחקירים קודמים"),
            ],
            EXECUTION: [
                dictionary_entry(EXECUTION, "u_change", "reference", "Change", CHANGE),
                dictionary_entry(EXECUTION, "u_order", "integer", "Order"),
                dictionary_entry(EXECUTION, "u_subject", "string", "Subject"),
            ],
        },
        list_layouts={EXECUTION: ["u_order", "u_subject"]},
    )
    fake.store = {
        CHANGE: [row(sys_id=a, **{FILE_COLUMN: ""}) for a in activities],
        EXECUTION: [],
        "sys_attachment": [],
    }
    mirror(session_factory, *activities)
    return fake


def put_file(
    fake: FakeServiceNow,
    n: int,
    activity: str,
    name: str,
    body: bytes,
    *,
    version: str = V1,
    table: str = CHANGE,
    content_type: str = "text/plain",
    size: str | None = None,
    **blob: Any,
) -> str:
    """A file in the source: its attachment record, and what its download answers."""
    file_id = sys_id("f", n)
    fake.put(
        "sys_attachment",
        row(
            sys_id=file_id,
            table_name=table,
            table_sys_id=activity,
            file_name=name,
            content_type=content_type,
            size_bytes=str(len(body)) if size is None else size,
            sys_created_on="2026-10-02 08:15:00",
            sys_created_by="harel",
            sys_updated_on=version,
        ),
    )
    fake.blobs[file_id] = Blob(body, content_type, **blob)
    return file_id


def change_file(
    fake: FakeServiceNow,
    file_id: str,
    *,
    body: bytes | None = None,
    version: str | None = None,
    name: str | None = None,
    activity: str | None = None,
    size: str | None = None,
    content_type: str | None = None,
) -> None:
    """The source edits a file: a newer version, new bytes, a new name, another activity."""
    record = next(r for r in fake.store["sys_attachment"] if r["sys_id"] == file_id)
    if content_type is not None:
        record["content_type"] = content_type
        fake.blobs[file_id].content_type = content_type
    if body is not None:
        fake.blobs[file_id].body = body
        record["size_bytes"] = str(len(body))
    if size is not None:
        record["size_bytes"] = size
    if version is not None:
        record["sys_updated_on"] = version
    if name is not None:
        record["file_name"] = name
    if activity is not None:
        record["table_sys_id"] = activity


def remove_file(fake: FakeServiceNow, file_id: str) -> None:
    fake.remove("sys_attachment", file_id)
    fake.blobs.pop(file_id, None)


def service(
    fake: FakeServiceNow,
    session_factory: sessionmaker[Session],
    *,
    now: datetime = NOW,
    engine: Engine | None = None,
    **overrides: object,
) -> ActivityChildrenSyncService:
    return ActivityChildrenSyncService(
        fake.client(), session_factory, settings(**overrides), engine=engine, clock=lambda: now
    )


def stored_of(
    session_factory: sessionmaker[Session], file_id: str
) -> tuple[ActivityAttachmentFile | None, ActivityAttachmentContent | None]:
    """The file's metadata row and its stored bytes row (bytes loaded), either may be absent."""
    with session_factory() as session:
        file = session.execute(
            select(ActivityAttachmentFile).where(
                ActivityAttachmentFile.source_instance == INSTANCE,
                ActivityAttachmentFile.sys_id == file_id,
            )
        ).scalar_one_or_none()
        content = session.execute(
            select(ActivityAttachmentContent).where(
                ActivityAttachmentContent.source_instance == INSTANCE,
                ActivityAttachmentContent.sys_id == file_id,
            )
        ).scalar_one_or_none()
        if content is not None:
            _ = content.content  # load the deferred bytes before the session closes
        session.expunge_all()
        session.commit()
    return file, content


def file_ids(session_factory: sessionmaker[Session]) -> list[str]:
    with session_factory() as session:
        ids = list(
            session.execute(
                select(ActivityAttachmentFile.sys_id).order_by(ActivityAttachmentFile.sys_id)
            ).scalars()
        )
        session.commit()
    return ids


def downloads_of(fake: FakeServiceNow, file_id: str | None = None) -> int:
    """How many times the instance was asked for a file's bytes (of one file, or of all)."""
    asked = fake.downloads()
    return len(asked) if file_id is None else asked.count(file_id)
