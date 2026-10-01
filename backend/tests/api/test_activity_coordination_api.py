"""The activity coordination API surface.

Contract level: the session and the source reads are substituted. The SQL is
executed against PostgreSQL in ``tests/schema/``, and the ServiceNow reads
against an in-memory instance in ``tests/services/activity_coordination/``.
What is pinned here is what the browser may ask for and what it can get back -
in particular that it names a window, a record and a section key, and never a
table, a field list or a query.

The one thing the browser may *write* is the meeting's approval of an activity.
It is CloudVision's own record, so what is pinned for it is the opposite of what
is pinned for the reads: that the request names only the activity, that the plan
an approval is given for is the server's and never the caller's, and that
nothing reaches ServiceNow.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.services.activity_coordination import approvals as approval_rules
from app.services.activity_coordination import attachments as attachment_rules
from app.services.activity_coordination import detail as detail_rules
from app.services.activity_coordination import record as record_rules
from app.services.activity_coordination import related as related_rules
from app.services.activity_coordination import schedule
from app.services.activity_coordination.detail import MirrorSummary
from app.services.activity_coordination.metadata import FieldMeta
from app.services.activity_coordination.values import FieldValue
from app.services.servicenow.exceptions import (
    ServiceNowAuthorizationError,
    ServiceNowNotFoundError,
    ServiceNowUnavailableError,
)

PREFIX = "/api/activity-coordination"
SYS_ID = "d" * 32


class _Session:
    def __init__(self) -> None:
        self.commits = 0

    def rollback(self) -> None:
        pass

    def commit(self) -> None:
        self.commits += 1

    def execute(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - guard
        raise AssertionError("a contract test reached the database")


@pytest.fixture
def session() -> _Session:
    return _Session()


@pytest.fixture
def client(app: FastAPI, session: _Session, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    app.dependency_overrides[get_settings] = lambda: Settings(
        servicenow_url=None, activity_coordination_excluded_states="4, -2"
    )
    app.dependency_overrides[get_db] = lambda: session
    # Nobody has approved anything, unless a test says otherwise: the approval
    # lookup is a database read, and the session here refuses to be one.
    monkeypatch.setattr(approval_rules, "current_approvals", lambda session, plans: {})
    return TestClient(app)


def _summary() -> MirrorSummary:
    return MirrorSummary(
        sys_id=SYS_ID,
        number="CHG0030061",
        title="Upgrade",
        team="Software",
        service="OpenShift",
        planned_start=datetime(2026, 9, 18, 5, tzinfo=UTC),
        planned_end=datetime(2026, 9, 18, 8, tzinfo=UTC),
        u_state=-5,
        state_label="נפתח",
        u_type=0,
        type_label="תיאום פעילות יחידתי",
        planned_duration_seconds=10800,
        actual_start=None,
        actual_end=None,
        change_type=None,
    )


class TestTheWindow:
    def test_the_board_answers_for_the_window_it_was_asked(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, Any] = {}

        def fake(session: object, window: schedule.DateWindow, *, excluded_states: set[int]):
            seen["window"], seen["excluded"] = window, excluded_states
            return schedule.WindowActivities([], 0, "complete", [], 0, None)

        monkeypatch.setattr(schedule, "list_window", fake)
        response = client.get(
            f"{PREFIX}/activities",
            params={
                "start_date": "2026-10-04",
                "end_date_exclusive": "2026-10-11",
                "timezone": "Asia/Jerusalem",
            },
        )
        body = response.json()

        assert response.status_code == 200
        assert body["window"]["start"] == "2026-10-03T21:00:00+00:00"
        assert body["window"]["end"] == "2026-10-10T21:00:00+00:00"
        # The configured cancellation rule, parsed and reported.
        assert seen["excluded"] == frozenset({4, -2})
        assert body["excluded_states"] == [-2, 4]
        assert (body["total"], body["coverage"], body["as_of"]) == (0, "complete", None)

    @pytest.mark.parametrize(
        "params",
        [
            {
                "start_date": "2026-10-11",
                "end_date_exclusive": "2026-10-04",
                "timezone": "Asia/Jerusalem",
            },
            {
                "start_date": "2026-01-01",
                "end_date_exclusive": "2026-06-01",
                "timezone": "Asia/Jerusalem",
            },
            {
                "start_date": "2026-10-04",
                "end_date_exclusive": "2026-10-11",
                "timezone": "Mars/Olympus",
            },
            {
                "start_date": "2026-02-30",
                "end_date_exclusive": "2026-03-02",
                "timezone": "Asia/Jerusalem",
            },
        ],
    )
    def test_an_unanswerable_window_is_refused(
        self, client: TestClient, params: dict[str, str]
    ) -> None:
        assert client.get(f"{PREFIX}/activities", params=params).status_code == 422


class TestOneActivity:
    def test_an_unknown_or_malformed_identity_is_the_same_404(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: None)
        assert client.get(f"{PREFIX}/activities/{SYS_ID}").status_code == 404
        assert client.get(f"{PREFIX}/activities/not-an-id").status_code == 404
        assert client.get(f"{PREFIX}/activities/{'Z' * 32}").status_code == 404

    def test_an_unconfigured_instance_still_opens_with_the_mirror_summary(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        body = client.get(f"{PREFIX}/activities/{SYS_ID}").json()

        assert body["summary"]["number"] == "CHG0030061"
        assert body["form"]["state"] == "not_configured"
        assert body["form"]["fields"] == []
        assert body["attachments"]["state"] == "not_configured"
        assert [s["key"] for s in body["sections"]] == [
            "participants",
            "preparations",
            "execution",
            "rollback",
            "rollback_total",
            "risk",
        ]
        assert {s["state"] for s in body["sections"]} == {"not_configured"}

    def test_the_record_carries_the_named_fields_the_files_and_the_tables(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(
            record_rules, "read_records", lambda settings, summaries: {SYS_ID: _record()}
        )

        body = client.get(f"{PREFIX}/activities/{SYS_ID}").json()

        assert body["form"]["state"] == "loaded"
        assert [(f["name"], f["label"], f["display"]) for f in body["form"]["fields"]] == [
            ("number", "Number", "CHG0030061"),
            ("u_state", "סטטוס פעילות", "הסתיים"),
        ]
        assert body["form"]["schedule_changed"] is True
        groups = body["attachments"]["groups"]
        assert [(g["field"], g["label"], len(g["files"])) for g in groups] == [
            ("u_previous_a", "תחקירים קודמים", 1),
            (None, "קבצים מצורפים", 1),
        ]
        # A picture may be shown in place; a text file is only ever downloaded.
        assert [f["is_image"] for g in groups for f in g["files"]] == [False, True]
        section = body["sections"][0]
        assert (section["key"], section["state"], section["has_more"]) == (
            "participants",
            "loaded",
            True,
        )
        assert [c["name"] for c in section["columns"]] == ["u_name"]
        assert section["rows"][0]["cells"][0]["display"] == "דנה"

    def test_the_form_fields_are_the_servers_list_and_the_request_cannot_change_it(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        seen: dict[str, Any] = {}

        def fake(settings: object, summaries: dict[str, MirrorSummary]):
            seen["summaries"] = summaries
            return {SYS_ID: _record()}

        monkeypatch.setattr(record_rules, "read_records", fake)

        client.get(
            f"{PREFIX}/activities/{SYS_ID}",
            params={"fields": "sys_id,password", "table": "sys_user", "query": "1=1"},
        )

        # The browser names one activity. Which fields are read is the server's.
        assert list(seen["summaries"]) == [SYS_ID]
        assert "sys_user" not in str(seen)
        assert record_rules.RECORD_FIELDS == (
            "number",
            "assignment_group",
            "business_service",
            "cmdb_ci",
            "short_description",
            "description",
            "u_state",
            "u_type",
            "start_date",
            "u_duration",
            "end_date",
        )


class TestRelatedSections:
    def test_only_a_catalogued_key_is_accepted(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        assert client.get(f"{PREFIX}/activities/{SYS_ID}/related/sys_user").status_code == 404
        assert (
            client.get(f"{PREFIX}/activities/{SYS_ID}/related/u_perform_change").status_code == 404
        )

    def test_an_unconfigured_instance_is_its_own_state(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        body = client.get(f"{PREFIX}/activities/{SYS_ID}/related/execution").json()
        assert (body["state"], body["reason"], body["rows"]) == (
            "not_configured",
            "servicenow_not_configured",
            [],
        )
        assert body["table"] == "u_perform_change"

    def test_paging_is_bounded(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        too_many = related_rules.MAX_PAGE_SIZE + 1
        response = client.get(
            f"{PREFIX}/activities/{SYS_ID}/related/risk", params={"limit": too_many}
        )
        assert response.status_code == 422


def _record(sys_id: str = SYS_ID) -> record_rules.ActivityRecord:
    """A record as the assembly returns it: two fields, two groups of files, a table."""
    summary = _summary()
    column = FieldMeta("u_name", "שם", "string", None)
    spec = related_rules.SECTIONS[0]
    return record_rules.ActivityRecord(
        summary=MirrorSummary(**{**summary.__dict__, "sys_id": sys_id}),
        form=record_rules.RecordForm(
            state="loaded",
            fields=[
                FieldValue("number", "Number", "text", "CHG0030061", "CHG0030061"),
                FieldValue("u_state", "סטטוס פעילות", "number", "3", "הסתיים"),
            ],
            schedule_changed=True,
            fetched_at=datetime(2026, 10, 1, 9, 0, tzinfo=UTC),
        ),
        attachments=record_rules.RecordAttachments(
            state="loaded",
            groups=[
                record_rules.AttachmentGroup(
                    field="u_previous_a",
                    label="תחקירים קודמים",
                    files=[
                        record_rules.AttachmentFile(
                            "a" * 32, "perfect.txt", "text/plain", 12, None, "harel"
                        )
                    ],
                ),
                record_rules.AttachmentGroup(
                    field=None,
                    label=record_rules.GENERAL_FILES_LABEL,
                    files=[
                        record_rules.AttachmentFile(
                            "b" * 32, "diagram.png", "image/png", 2048, None, None
                        )
                    ],
                ),
            ],
        ),
        sections=[
            record_rules.RecordSection(
                spec,
                "loaded",
                columns=[column],
                rows=[
                    related_rules.RelatedRow(
                        "r1", [FieldValue("u_name", "שם", "text", "דנה", "דנה")]
                    )
                ],
                total=None,
                has_more=True,
            )
        ],
    )


def _approval(*, plan_changed: bool = False) -> approval_rules.Approval:
    return approval_rules.Approval(
        approved_at=datetime(2026, 10, 1, 9, 30, tzinfo=UTC),
        planned_start=datetime(2026, 9, 18, 5, tzinfo=UTC),
        planned_end=datetime(2026, 9, 18, 8, tzinfo=UTC),
        plan_changed=plan_changed,
    )


class TestApprovalOnTheBoardAndInTheRecord:
    def test_the_board_carries_each_activitys_approval(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake(session: object, window: schedule.DateWindow, *, excluded_states: set[int]):
            one = schedule.ActivitySummary(
                sys_id="1" * 32,
                number="CHG1",
                title="approved one",
                team="Data",
                service=None,
                planned_start=datetime(2026, 10, 5, 6, tzinfo=UTC),
                planned_end=datetime(2026, 10, 5, 8, tzinfo=UTC),
                u_state=-5,
                u_type=0,
                change_type=None,
                updated_at=None,
            )
            two = schedule.ActivitySummary(
                **{**one.__dict__, "sys_id": "2" * 32, "number": "CHG2", "title": "not yet"}
            )
            return schedule.WindowActivities([one, two], 2, "complete", [], 0, None)

        asked: list[dict[str, tuple[object, object]]] = []

        def approvals(session: object, plans: dict[str, tuple[object, object]]):
            asked.append(plans)
            return {"1" * 32: _approval(plan_changed=True)}

        monkeypatch.setattr(schedule, "list_window", fake)
        monkeypatch.setattr(approval_rules, "current_approvals", approvals)

        body = client.get(
            f"{PREFIX}/activities",
            params={
                "start_date": "2026-10-04",
                "end_date_exclusive": "2026-10-11",
                "timezone": "Asia/Jerusalem",
            },
        ).json()

        by_number = {item["number"]: item for item in body["items"]}
        assert by_number["CHG1"]["approval"] == {
            "approved_at": "2026-10-01T09:30:00+00:00",
            "planned_start": "2026-09-18T05:00:00+00:00",
            "planned_end": "2026-09-18T08:00:00+00:00",
            "plan_changed": True,
        }
        assert by_number["CHG2"]["approval"] is None
        # One lookup for the whole window, over exactly the activities on it and
        # the plans the board is drawing - not one lookup per card.
        assert len(asked) == 1
        assert set(asked[0]) == {"1" * 32, "2" * 32}

    def test_the_record_carries_its_approval(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(
            approval_rules, "current_approvals", lambda session, plans: {SYS_ID: _approval()}
        )

        body = client.get(f"{PREFIX}/activities/{SYS_ID}").json()

        assert body["approval"]["plan_changed"] is False
        assert body["approval"]["approved_at"] == "2026-10-01T09:30:00+00:00"

    def test_the_record_is_compared_against_the_mirrors_plan(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, Any] = {}

        def fake(session: object, plans: dict[str, tuple[object, object]]):
            seen.update(plans)
            return {}

        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(approval_rules, "current_approvals", fake)

        client.get(f"{PREFIX}/activities/{SYS_ID}")

        summary = _summary()
        assert seen == {SYS_ID: (summary.planned_start, summary.planned_end)}

    def test_an_activity_nobody_approved_says_so_with_null(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())

        assert client.get(f"{PREFIX}/activities/{SYS_ID}").json()["approval"] is None


class TestSeveralRecordsAtOnce:
    IDS = ["1" * 32, "2" * 32, "3" * 32]

    @pytest.fixture
    def known(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
        """Two of the three are known to the mirror; the third is not."""
        calls: dict[str, Any] = {"read": [], "approvals": []}

        def summaries(session: object, ids: list[str]) -> dict[str, MirrorSummary]:
            return {
                sys_id: MirrorSummary(**{**_summary().__dict__, "sys_id": sys_id})
                for sys_id in ids
                if sys_id != "3" * 32
            }

        def read(settings: object, summaries: dict[str, MirrorSummary]):
            calls["read"].append(list(summaries))
            return {sys_id: _record(sys_id) for sys_id in summaries}

        def approvals(session: object, plans: dict[str, tuple[object, object]]):
            calls["approvals"].append(set(plans))
            return {"2" * 32: _approval()}

        monkeypatch.setattr(detail_rules, "read_summaries", summaries)
        monkeypatch.setattr(record_rules, "read_records", read)
        monkeypatch.setattr(approval_rules, "current_approvals", approvals)
        return calls

    def test_each_known_record_comes_back_in_the_order_asked(
        self, client: TestClient, known: dict[str, Any]
    ) -> None:
        body = client.get(f"{PREFIX}/records", params={"ids": ",".join(self.IDS)}).json()

        assert [r["summary"]["sys_id"] for r in body["records"]] == ["1" * 32, "2" * 32]
        assert body["unknown"] == ["3" * 32]

    def test_it_is_one_read_of_the_instance_and_one_lookup_of_the_approvals(
        self, client: TestClient, known: dict[str, Any]
    ) -> None:
        client.get(f"{PREFIX}/records", params={"ids": ",".join(self.IDS)})

        # Not one per activity: the whole call is one assembly over the known ones.
        assert known["read"] == [["1" * 32, "2" * 32]]
        assert known["approvals"] == [{"1" * 32, "2" * 32}]

    def test_each_record_has_its_own_approval(
        self, client: TestClient, known: dict[str, Any]
    ) -> None:
        body = client.get(f"{PREFIX}/records", params={"ids": ",".join(self.IDS)}).json()

        by_id = {r["summary"]["sys_id"]: r["approval"] for r in body["records"]}
        assert by_id["1" * 32] is None
        assert by_id["2" * 32]["plan_changed"] is False

    def test_a_repeated_identity_is_read_once(
        self, client: TestClient, known: dict[str, Any]
    ) -> None:
        body = client.get(
            f"{PREFIX}/records", params={"ids": f"{self.IDS[0]},{self.IDS[0]}, {self.IDS[0]} "}
        ).json()

        assert len(body["records"]) == 1
        assert known["read"] == [["1" * 32]]

    @pytest.mark.parametrize(
        "ids",
        ["", " , ", "not-an-id", f"{'1' * 32},oops", "Z" * 32, "1" * 31, "1" * 33],
    )
    def test_nothing_malformed_reaches_the_instance(
        self, client: TestClient, known: dict[str, Any], ids: str
    ) -> None:
        assert client.get(f"{PREFIX}/records", params={"ids": ids}).status_code == 422
        assert known["read"] == []

    def test_it_is_bounded(self, client: TestClient, known: dict[str, Any]) -> None:
        within = ",".join(f"{index:032x}" for index in range(record_rules.MAX_RECORDS_PER_REQUEST))
        beyond = ",".join(
            f"{index:032x}" for index in range(record_rules.MAX_RECORDS_PER_REQUEST + 1)
        )

        assert client.get(f"{PREFIX}/records", params={"ids": within}).status_code == 200
        assert client.get(f"{PREFIX}/records", params={"ids": beyond}).status_code == 422

    def test_it_takes_nothing_but_identities(
        self, client: TestClient, known: dict[str, Any]
    ) -> None:
        client.get(
            f"{PREFIX}/records",
            params={"ids": self.IDS[0], "fields": "password", "table": "sys_user"},
        )

        assert known["read"] == [["1" * 32]]


class _FakeClient:
    """Stands in for the read-only client: it answers the two reads a file needs."""

    def __init__(self, info: dict[str, str] | None, *, body: bytes = b"hello") -> None:
        self.info = info
        self.body = body
        self.downloads: list[str] = []
        self.failure: Exception | None = None

    def __enter__(self) -> _FakeClient:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def get_records(self, table: str, **kwargs: Any) -> list[dict[str, str]]:
        assert table == "sys_attachment"
        return [self.info] if self.info else []

    def get_attachment_file(self, attachment_id: str) -> tuple[bytes, str | None]:
        self.downloads.append(attachment_id)
        if self.failure is not None:
            raise self.failure
        return self.body, "application/octet-stream"


def _info(**changes: str) -> dict[str, str]:
    row = {
        "sys_id": "a" * 32,
        "file_name": "perfect.txt",
        "content_type": "text/plain",
        "size_bytes": "5",
        "table_name": "change_request",
        "table_sys_id": SYS_ID,
    }
    row.update(changes)
    return row


class TestServingAFile:
    URL = f"{PREFIX}/attachments/{'a' * 32}/file"

    @pytest.fixture
    def files(self, monkeypatch: pytest.MonkeyPatch) -> _FakeClient:
        fake = _FakeClient(_info())
        monkeypatch.setattr(detail_rules, "open_client", lambda settings: fake)
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        return fake

    def test_a_changes_file_is_a_download_of_opaque_bytes(
        self, client: TestClient, files: _FakeClient
    ) -> None:
        response = client.get(self.URL)

        assert response.status_code == 200
        assert response.content == b"hello"
        # Stored as text/plain, served as opaque bytes: never a page of ours.
        assert response.headers["content-type"] == "application/octet-stream"
        assert response.headers["content-disposition"].startswith("attachment;")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in response.headers["content-security-policy"]
        assert files.downloads == ["a" * 32]

    def test_only_a_picture_is_ever_shown_in_place(
        self, client: TestClient, files: _FakeClient
    ) -> None:
        files.info = _info(file_name="diagram.png", content_type="image/png")
        shown = client.get(self.URL, params={"inline": "true"})
        assert shown.headers["content-type"] == "image/png"
        assert shown.headers["content-disposition"].startswith("inline;")

        # The same request for a file that merely claims to be a web page.
        files.info = _info(file_name="evil.html", content_type="text/html")
        page = client.get(self.URL, params={"inline": "true"})
        assert page.headers["content-type"] == "application/octet-stream"
        assert page.headers["content-disposition"].startswith("attachment;")

    def test_a_picture_that_can_run_code_is_not_a_picture(
        self, client: TestClient, files: _FakeClient
    ) -> None:
        files.info = _info(file_name="logo.svg", content_type="image/svg+xml")

        response = client.get(self.URL, params={"inline": "true"})

        assert response.headers["content-disposition"].startswith("attachment;")
        assert response.headers["content-type"] == "application/octet-stream"

    def test_a_hebrew_name_survives_in_the_header_and_cannot_break_it(
        self, client: TestClient, files: _FakeClient
    ) -> None:
        files.info = _info(file_name='תחקיר "סופי".txt\r\nSet-Cookie: x=1')

        response = client.get(self.URL)

        header = response.headers["content-disposition"]
        assert "filename*=UTF-8''" in header
        assert "%D7%AA%D7%97%D7%A7%D7%99%D7%A8" in header
        assert "\r" not in header and "\n" not in header and "Set-Cookie" not in response.headers

    @pytest.mark.parametrize(
        "table", ["incident", "kb_knowledge", "sys_user", "ZZ_YYsys_user", "change_request_x"]
    )
    def test_a_file_of_anything_but_a_change_is_not_found(
        self, client: TestClient, files: _FakeClient, table: str
    ) -> None:
        files.info = _info(table_name=table)

        assert client.get(self.URL).status_code == 404
        assert files.downloads == []

    def test_a_file_a_change_keeps_in_a_column_is_a_changes_file(
        self, client: TestClient, files: _FakeClient
    ) -> None:
        files.info = _info(
            table_name=f"{attachment_rules.metadata.FIELD_ATTACHMENT_PREFIX}change_request"
        )

        assert client.get(self.URL).status_code == 200

    def test_a_file_of_a_change_the_mirror_does_not_know_is_not_found(
        self, client: TestClient, files: _FakeClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: None)

        assert client.get(self.URL).status_code == 404
        assert files.downloads == []

    def test_an_attachment_the_instance_does_not_have_is_not_found(
        self, client: TestClient, files: _FakeClient
    ) -> None:
        files.info = None

        assert client.get(self.URL).status_code == 404

    @pytest.mark.parametrize("attachment", ["short", "Z" * 32, "../etc/passwd", "a" * 33])
    def test_a_malformed_identity_is_the_same_404(
        self, client: TestClient, files: _FakeClient, attachment: str
    ) -> None:
        assert client.get(f"{PREFIX}/attachments/{attachment}/file").status_code == 404
        assert files.downloads == []

    def test_a_file_too_large_to_open_is_refused_before_it_is_downloaded(
        self, client: TestClient, files: _FakeClient
    ) -> None:
        files.info = _info(size_bytes=str(attachment_rules.MAX_FILE_BYTES + 1))

        assert client.get(self.URL).status_code == 413
        assert files.downloads == []

    def test_a_file_that_turns_out_larger_than_its_record_said_is_refused(
        self, client: TestClient, files: _FakeClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(attachment_rules, "MAX_FILE_BYTES", 4)
        files.info = _info(size_bytes="1")

        assert client.get(self.URL).status_code == 413

    @pytest.mark.parametrize(
        ("failure", "expected"),
        [
            (ServiceNowNotFoundError("gone"), 404),
            (ServiceNowAuthorizationError("denied"), 403),
            (ServiceNowUnavailableError("down"), 502),
        ],
    )
    def test_the_instances_answer_is_told_as_it_is(
        self, client: TestClient, files: _FakeClient, failure: Exception, expected: int
    ) -> None:
        files.failure = failure

        assert client.get(self.URL).status_code == expected

    def test_an_unconfigured_instance_is_its_own_answer(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The default test settings have no ServiceNow URL.
        assert client.get(self.URL).status_code == 503

    def test_only_a_get_is_accepted(self, client: TestClient, files: _FakeClient) -> None:
        for method in ("post", "put", "patch", "delete"):
            assert getattr(client, method)(self.URL).status_code == 405


class TestApproving:
    def test_the_stamp_is_returned_and_saved(
        self, client: TestClient, session: _Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(approval_rules, "approve", lambda session, sys_id: _approval())

        response = client.post(f"{PREFIX}/activities/{SYS_ID}/approval")

        assert response.status_code == 200
        assert response.json()["approval"]["plan_changed"] is False
        assert session.commits == 1

    def test_an_unknown_activity_is_a_404_and_saves_nothing(
        self, client: TestClient, session: _Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(approval_rules, "approve", lambda session, sys_id: None)

        response = client.post(f"{PREFIX}/activities/{SYS_ID}/approval")

        assert response.status_code == 404
        assert session.commits == 0

    def test_a_malformed_identity_is_the_same_404_and_never_reaches_the_service(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def must_not_run(*_a: object, **_k: object) -> None:
            raise AssertionError("a malformed identity reached the approval service")

        monkeypatch.setattr(approval_rules, "approve", must_not_run)
        monkeypatch.setattr(approval_rules, "revoke", must_not_run)

        for bad in ("not-an-id", "Z" * 32, "a" * 31, "a" * 33):
            assert client.post(f"{PREFIX}/activities/{bad}/approval").status_code == 404, bad
            assert client.delete(f"{PREFIX}/activities/{bad}/approval").status_code == 404, bad

    def test_the_request_names_only_the_activity(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The plan an approval is given for is the server's, never the caller's."""
        seen: list[tuple[object, ...]] = []

        def fake(*args: object, **kwargs: object) -> approval_rules.Approval:
            seen.append((*args[1:], *kwargs.items()))
            return _approval()

        monkeypatch.setattr(approval_rules, "approve", fake)

        client.post(
            f"{PREFIX}/activities/{SYS_ID}/approval",
            json={
                "planned_start": "2030-01-01T00:00:00Z",
                "planned_end": "2030-01-02T00:00:00Z",
                "approved_at": "2020-01-01T00:00:00Z",
            },
        )

        # Only the identity reached the service; whatever else was sent was never
        # read.
        assert seen == [(SYS_ID,)]

    def test_it_writes_to_nothing_but_the_approval_table(
        self, client: TestClient, session: _Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ServiceNow is never contacted: no client is even opened."""

        def forbidden(*_a: object, **_k: object) -> None:
            raise AssertionError("an approval reached for ServiceNow")

        monkeypatch.setattr(detail_rules, "open_client", forbidden)
        monkeypatch.setattr(related_rules, "read_related", forbidden)
        monkeypatch.setattr(approval_rules, "approve", lambda session, sys_id: _approval())

        assert client.post(f"{PREFIX}/activities/{SYS_ID}/approval").status_code == 200


class TestTakingAnApprovalBack:
    def test_the_answer_is_no_approval_and_it_is_saved(
        self, client: TestClient, session: _Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(approval_rules, "revoke", lambda session, sys_id: True)

        response = client.delete(f"{PREFIX}/activities/{SYS_ID}/approval")

        assert response.status_code == 200
        assert response.json() == {"approval": None}
        assert session.commits == 1

    def test_withdrawing_what_is_not_approved_is_not_an_error(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Safe to repeat: the second press of a button, or two people's presses.
        monkeypatch.setattr(approval_rules, "revoke", lambda session, sys_id: False)

        response = client.delete(f"{PREFIX}/activities/{SYS_ID}/approval")

        assert response.status_code == 200
        assert response.json() == {"approval": None}

    def test_it_needs_no_mirror_row(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # An approval for an activity the mirror has since lost can still be taken
        # back - so the route never asks the mirror whether the activity exists.
        def must_not_run(*_a: object, **_k: object) -> None:
            raise AssertionError("the withdrawal consulted the mirror")

        monkeypatch.setattr(detail_rules, "read_summary", must_not_run)
        monkeypatch.setattr(approval_rules, "revoke", lambda session, sys_id: True)

        assert client.delete(f"{PREFIX}/activities/{SYS_ID}/approval").status_code == 200


class TestTheApprovalRoute:
    def test_it_is_registered_for_exactly_two_verbs(self, app: FastAPI) -> None:
        operations = app.openapi()["paths"][f"{PREFIX}/activities/{{sys_id}}/approval"]

        assert set(operations) == {"post", "delete"}

    def test_nothing_else_here_writes(self, app: FastAPI) -> None:
        """The reads stay reads; the approval is the only write on this router."""
        paths = {
            path: set(operations)
            for path, operations in app.openapi()["paths"].items()
            if path.startswith(PREFIX)
        }

        writes = {path for path, verbs in paths.items() if verbs - {"get"}}

        assert writes == {f"{PREFIX}/activities/{{sys_id}}/approval"}

    def test_neither_verb_takes_a_body(self, app: FastAPI) -> None:
        operations = app.openapi()["paths"][f"{PREFIX}/activities/{{sys_id}}/approval"]

        for verb in ("post", "delete"):
            assert "requestBody" not in operations[verb], verb

    def test_the_reads_refuse_a_write(self, client: TestClient) -> None:
        for path in (
            f"{PREFIX}/activities",
            f"{PREFIX}/activities/{SYS_ID}",
            f"{PREFIX}/activities/{SYS_ID}/related/execution",
        ):
            for verb in ("post", "put", "patch", "delete"):
                assert getattr(client, verb)(path).status_code == 405, (path, verb)
