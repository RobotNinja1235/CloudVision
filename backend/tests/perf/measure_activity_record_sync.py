"""Measure the activity record synchronisation at the repository's representative scale.

    TEST_DATABASE_URL=... DATABASE_URL=... python -m tests.perf.measure_activity_record_sync

About 2,000 activities, 48,000 related rows (six tables of four rows each) and 200 files of
the 25 MiB limit's kind - small documents, screenshots, a few tens of megabytes of larger
ones, one file of exactly 25 MiB and two above the limit. The source is an in-memory
ServiceNow that honours the queries the synchronisation sends and *streams* each file's
bytes from a seeded generator, so neither the source nor the measurement holds the bodies:
what the process's memory shows is the application's.

It runs against the **dedicated test database only** (the name must end in ``_test``) and
empties what the synchronisation owns before and after. It never touches the development
database and never contacts ServiceNow. Nothing here is a test: it prints a report.

What is measured, per the task that asked for it:

1. the initial fill and file backfill - requests by category, binary requests, bytes
   downloaded, files completed / failed / unsupported, duration, cycles needed;
2. an unchanged incremental cycle - requests by category (binary requests: zero);
3. a changed-file cycle controlled by the fixture - ten files changed, the rest skipped;
4. a batch of twenty records read through the application from PostgreSQL alone - response
   size, SQL statements, whether any file's bytes were selected;
5. a local download - bytes, checksum, and the requests made to the source (zero).
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import sys
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.main import create_app
from app.models.servicenow import ChangeRequest
from app.services.activity_children.service import ActivityChildrenSyncService
from app.services.activity_coordination.attachments import MAX_FILE_BYTES
from app.services.servicenow import access
from tests.database_safety import assert_dedicated_test_database
from tests.schema.activity_children_support import FakeServiceNow, dictionary_entry, row, sys_id
from tests.schema.attachment_world import INSTANCE, wipe

CHANGE = "change_request"
SIX = (
    "u_list_activity_promotions",
    "u_preliminary_actions_preparations",
    "u_perform_change",
    "u_roll_back",
    "u_total_roll_back",
    "u_risk_management",
)
ACTIVITIES = 2_000
ROWS_PER_TABLE = 4
FILES = 200
MIB = 1024 * 1024
OLD = "2026-09-01 08:00:00"
CHUNK = MIB


# --- the source ---------------------------------------------------------------------------


@dataclass
class Spec:
    seed: int
    size: int
    version: str
    name: str
    activity: str
    content_type: str = "application/octet-stream"
    pulled: int = 0
    digest: str = ""


def stream_of(spec: Spec) -> Iterator[bytes]:
    """The file's bytes, generated a chunk at a time - never held whole."""
    rng = random.Random(spec.seed)
    left = spec.size
    while left > 0:
        size = min(CHUNK, left)
        left -= size
        yield rng.randbytes(size)


def digest_of(spec: Spec) -> str:
    h = hashlib.sha256()
    for piece in stream_of(spec):
        h.update(piece)
    return h.hexdigest()


@dataclass
class Source(FakeServiceNow):
    specs: dict[str, Spec] = field(default_factory=dict)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/now/attachment/"):
            spec = self.specs[request.url.path.split("/")[4]]
            self.requests.append(request)

            def body() -> Iterator[bytes]:
                for piece in stream_of(spec):
                    spec.pulled += len(piece)
                    yield piece

            return httpx.Response(
                200,
                headers={"Content-Length": str(spec.size), "Content-Type": spec.content_type},
                content=body(),
            )
        return super().handle(request)


def file_sizes() -> list[int]:
    """200 sizes: mostly small, some screenshots, a few large, one at the limit, two over."""
    sizes: list[int] = []
    rng = random.Random(7)
    sizes += [rng.randint(8_000, 250_000) for _ in range(140)]  # documents
    sizes += [rng.randint(400_000, 3_500_000) for _ in range(49)]  # screenshots, decks
    sizes += [rng.randint(9 * MIB, 18 * MIB) for _ in range(8)]  # large
    sizes += [MAX_FILE_BYTES]  # exactly at the limit
    sizes += [MAX_FILE_BYTES + 1, MAX_FILE_BYTES + 3 * MIB]  # above it
    return sizes[:FILES]


def build_source(activities: list[str]) -> Source:
    source = Source(
        tables={CHANGE, *SIX},
        dictionary={
            CHANGE: [
                dictionary_entry(CHANGE, "number", "string", "Number"),
                dictionary_entry(CHANGE, "short_description", "string", "Short description"),
                dictionary_entry(CHANGE, "u_state", "integer", "State"),
            ],
            **{
                table: [
                    dictionary_entry(table, "u_change", "reference", "Change", CHANGE),
                    dictionary_entry(table, "u_order", "integer", "Order"),
                    dictionary_entry(table, "u_subject", "string", "Subject"),
                ]
                for table in SIX
            },
        },
        list_layouts={table: ["u_order", "u_subject"] for table in SIX},
    )
    source.store = {CHANGE: [row(sys_id=a) for a in activities], "sys_attachment": []}
    for table_index, table in enumerate(SIX):
        rows = []
        for activity_index, activity in enumerate(activities):
            for n in range(ROWS_PER_TABLE):
                rows.append(
                    row(
                        sys_id=sys_id(chr(ord("1") + table_index), activity_index * 10 + n),
                        u_change=activity,
                        u_order=str(n + 1),
                        u_subject=f"{table} step {n + 1} of {activity_index}",
                        sys_created_on=OLD,
                        sys_updated_on=OLD,
                    )
                )
        source.store[table] = rows
    for n, size in enumerate(file_sizes()):
        activity = activities[(n * 7) % 150]
        spec = Spec(
            seed=n + 1,
            size=size,
            version=OLD,
            name=f"file-{n:03d}.bin",
            activity=activity,
            content_type="image/png" if n % 9 == 0 else "application/octet-stream",
        )
        spec.digest = digest_of(spec) if size <= MAX_FILE_BYTES else ""
        file_id = sys_id("f", n)
        source.specs[file_id] = spec
        source.store["sys_attachment"].append(
            row(
                sys_id=file_id,
                table_name=CHANGE,
                table_sys_id=activity,
                file_name=spec.name,
                content_type=spec.content_type,
                size_bytes=str(size),
                sys_created_on=OLD,
                sys_created_by="perf",
                sys_updated_on=OLD,
            )
        )
    return source


def categorise(request: httpx.Request) -> str:
    from urllib.parse import parse_qs

    path = request.url.path
    if path.startswith("/api/now/attachment/"):
        return "binary download"
    query = parse_qs(request.url.query.decode()).get("sysparm_query", [""])[0]
    table = path.removeprefix("/api/now/table/").split("/")[0]
    if table == "sys_attachment":
        if query.startswith("sys_idIN"):
            return "attachment revalidation (batched)"
        if "sys_updated_on" in query:
            return "attachment detection (cursor)"
        return "attachment metadata (per batch)"
    if table in SIX:
        return (
            "related rows (per batch)"
            if "IN" in query.split("^")[0]
            else "related detection (cursor)"
        )
    if table == CHANGE:
        return "file columns"
    return "schema / dictionary"


def requests_since(source: Source, start: int) -> Counter[str]:
    return Counter(categorise(r) for r in source.requests[start:])


# --- measurement -------------------------------------------------------------------------


def peak_working_set_mb() -> float | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
    psapi = ctypes.WinDLL("psapi")  # type: ignore[attr-defined]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(Counters),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    ok = psapi.GetProcessMemoryInfo(
        kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
    )
    return round(counters.PeakWorkingSetSize / MIB, 1) if ok else None


def report(title: str, **values: Any) -> None:
    print(f"\n== {title}")
    for key, value in values.items():
        print(f"  {key:<34} {value}")


def _measure() -> int:
    Settings.model_config["env_file"] = ()  # never the development .env
    url = os.environ.get("TEST_DATABASE_URL", "")
    assert_dedicated_test_database(url, what="the performance measurement")
    engine = create_engine(url, pool_pre_ping=True)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    wipe(engine)
    activities = [sys_id("a", n) for n in range(ACTIVITIES)]
    now = datetime.now(UTC)

    print(
        f"database {engine.url.database}; building {ACTIVITIES} activities, "
        f"{ACTIVITIES * ROWS_PER_TABLE * len(SIX)} related rows, {FILES} files ..."
    )
    started = time.perf_counter()
    source = build_source(activities)
    with sessions() as session:
        session.add_all(
            ChangeRequest(
                sys_id=a,
                number=f"CHG{index:07d}",
                short_description=f"activity {index}",
                sys_created_on=now - timedelta(days=60),
                sys_updated_on=now - timedelta(days=2),
                u_state=-3,
                u_type=0,
                assignment_group="Data",
                business_service="PostgreSQL",
                start_date=now + timedelta(days=1 + index % 60, hours=index % 12),
                end_date=now + timedelta(days=1 + index % 60, hours=index % 12 + 2),
            )
            for index, a in enumerate(activities)
        )
        session.commit()
    built = time.perf_counter() - started
    print(f"built in {built:.1f}s; peak working set {peak_working_set_mb()} MiB")

    settings = Settings(servicenow_url=None)  # defaults: the shipped concurrency and budgets
    clock_free = ActivityChildrenSyncService(source.client(), sessions, settings)

    # 1. Initial fill and backfill ------------------------------------------------------
    cycles: list[dict[str, Any]] = []
    first = len(source.requests)
    t0 = time.perf_counter()
    for number in range(1, 40):
        mark = len(source.requests)
        t = time.perf_counter()
        result = clock_free.run_cycle(trigger="measure")
        files = result.attachments
        cycles.append(
            {
                "cycle": number,
                "status": result.status,
                "seconds": round(time.perf_counter() - t, 1),
                "activities_refreshed": result.refreshed,
                "activities_remaining": result.remaining,
                "files_new": files.downloaded_new if files else None,
                "bytes": files.bytes_downloaded if files else None,
                "stopped_by": files.stopped_by if files else None,
                "files_remaining": files.remaining if files else None,
                "requests": sum(requests_since(source, mark).values()),
            }
        )
        if result.remaining == 0 and files is not None and files.remaining == 0:
            break
        # a failed file waits out its back-off: not measured, not waited for
    total = time.perf_counter() - t0
    counts = requests_since(source, first)
    with sessions() as session:
        statuses = dict(
            session.execute(
                text("SELECT content_status, count(*) FROM activity_attachment_files GROUP BY 1")
            ).all()
        )
        stored_bytes = session.execute(
            text("SELECT coalesce(sum(byte_count), 0) FROM activity_attachment_content")
        ).scalar_one()
        size = session.execute(
            text("SELECT pg_total_relation_size('activity_attachment_content')")
        ).scalar_one()
    report(
        "1. initial fill and file backfill",
        duration_seconds=round(total, 1),
        cycles_needed=len(cycles),
        requests_by_category=dict(counts),
        binary_requests=counts["binary download"],
        bytes_downloaded=sum(c["bytes"] or 0 for c in cycles),
        files_by_status=statuses,
        stored_bytes=int(stored_bytes),
        content_table_size_mib=round(size / MIB, 1),
        peak_working_set_mib=peak_working_set_mb(),
    )
    for cycle in cycles:
        print("   ", json.dumps(cycle))
    manifest = {sid: spec for sid, spec in source.specs.items() if spec.size <= MAX_FILE_BYTES}

    # 2. Unchanged cycle ------------------------------------------------------------------
    mark = len(source.requests)
    t = time.perf_counter()
    again = clock_free.run_cycle(trigger="measure")
    counts = requests_since(source, mark)
    report(
        "2. an unchanged incremental cycle",
        duration_seconds=round(time.perf_counter() - t, 2),
        status=again.status,
        requests_by_category=dict(counts),
        total_requests=sum(counts.values()),
        binary_requests=counts["binary download"],
        files_examined=again.attachments.examined if again.attachments else None,
    )

    # 3. A changed-file cycle ---------------------------------------------------------------
    changed = list(manifest)[:10]
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    kinds: dict[str, str] = {}
    for position, file_id in enumerate(changed):
        spec = source.specs[file_id]
        record = next(r for r in source.store["sys_attachment"] if r["sys_id"] == file_id)
        if position < 5:  # new bytes
            spec.seed += 1000
            spec.digest = digest_of(spec)
            kinds[file_id] = "new bytes"
        elif position < 8:  # touched, same bytes
            kinds[file_id] = "same bytes, newer timestamp"
        else:  # renamed
            record["file_name"] = f"renamed-{position}.bin"
            kinds[file_id] = "renamed"
        record["sys_updated_on"] = stamp
    time.sleep(1.2)  # the cursor works in whole seconds
    mark = len(source.requests)
    t = time.perf_counter()
    after = clock_free.run_cycle(trigger="measure")
    counts = requests_since(source, mark)
    files = after.attachments
    with sessions() as session:
        stored = {
            r.sys_id: (r.sha256, r.source_updated_raw)
            for r in session.execute(
                text("SELECT sys_id, sha256, source_updated_raw FROM activity_attachment_content")
            ).all()
        }
    matching = sum(1 for file_id in changed if stored[file_id][0] == source.specs[file_id].digest)
    report(
        "3. a changed-file cycle (10 changed, the rest unchanged)",
        duration_seconds=round(time.perf_counter() - t, 2),
        status=after.status,
        requests_by_category=dict(counts),
        binary_requests=counts["binary download"],
        files_new_bytes=files.downloaded_updated if files else None,
        files_same_bytes_newer_version=files.identical_versions if files else None,
        unchanged_files_skipped=len(manifest) - 10,
        source_and_local_versions_equal=all(stored[f][1] == stamp for f in changed),
        source_and_local_bytes_equal=f"{matching}/{len(changed)}",
    )

    # 4 and 5. Through the application: PostgreSQL alone -------------------------------------
    outbound: list[str] = []

    def refuse(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        outbound.append(f"{request.method} {request.url.path}")
        raise AssertionError("an outbound request while serving")

    httpx.HTTPTransport.handle_request = refuse  # type: ignore[method-assign]
    app_settings = Settings(
        servicenow_url=f"https://{INSTANCE}",
        servicenow_username="reader",  # type: ignore[arg-type]
        servicenow_password="x",  # type: ignore[arg-type]
    )
    app = create_app(app_settings)

    def database() -> Iterator[Session]:
        session = sessions()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_settings] = lambda: app_settings
    app.dependency_overrides[get_db] = database
    client = TestClient(app, raise_server_exceptions=False)

    holders = [source.specs[f].activity for f in manifest][:20]
    ids = ",".join(dict.fromkeys(holders))
    statements: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany) -> None:  # noqa: ANN001
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    timings = []
    sizes = []
    for _ in range(5):
        statements.clear()
        t = time.perf_counter()
        response = client.get("/api/activity-coordination/records", params={"ids": ids})
        timings.append(time.perf_counter() - t)
        sizes.append(len(response.content))
        assert response.status_code == 200, response.text[:300]
    blob_reads = [
        s for s in statements if re.search(r"activity_attachment_content\.content(?![_a-z])", s)
    ]
    count = len(dict.fromkeys(holders))
    records_json = response.json()
    report(
        f"4. a batch of {count} records, from PostgreSQL alone",
        records_returned=len(records_json["records"]),
        files_listed=sum(
            len(g["files"]) for r in records_json["records"] for g in r["attachments"]["groups"]
        ),
        response_bytes=sizes[-1],
        seconds_median=round(sorted(timings)[len(timings) // 2], 3),
        sql_statements=len(statements),
        statements_selecting_file_bytes=len(blob_reads),
        outbound_requests=len(outbound),
    )

    # one activity, to show the statement count does not grow with the batch
    statements.clear()
    client.get("/api/activity-coordination/records", params={"ids": holders[0]})
    one = len(statements)

    biggest = max(
        (f for f in manifest if source.specs[f].size < 20 * MIB), key=lambda f: source.specs[f].size
    )
    spec = source.specs[biggest]
    t = time.perf_counter()
    download = client.get(f"/api/activity-coordination/attachments/{biggest}/file")
    seconds = time.perf_counter() - t
    event.remove(engine, "before_cursor_execute", capture)
    report(
        "5. a local download",
        file=biggest,
        status=download.status_code,
        bytes=len(download.content),
        expected_bytes=spec.size,
        sha256_matches=hashlib.sha256(download.content).hexdigest() == spec.digest,
        seconds=round(seconds, 2),
        statements_for_one_record_batch=one,
        outbound_requests=len(outbound),
        source_requests_made_by_the_download=0 if not outbound else len(outbound),
        peak_working_set_mib=peak_working_set_mb(),
    )

    wipe(engine)
    print("\ncleaned up; done")
    return 0 if not outbound else 1


def main() -> int:
    """Run as an operator's manual tool: the synchronisation phases read the (fake) source.

    The HTTP phases go through the application, which clears this context for each request,
    so what they measure - zero source requests - is not affected by it.
    """
    with access.synchronization(access.CONTEXT_MANUAL):
        return _measure()


if __name__ == "__main__":
    raise SystemExit(main())
