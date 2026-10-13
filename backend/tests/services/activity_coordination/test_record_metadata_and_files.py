"""The record's metadata and files, against an in-memory instance.

A file is served from PostgreSQL (pinned in the API tests); what is pinned here is
what the synchronisation uses to put it there - the real client's file read - and the
narrow dictionary read that says which fields and which file columns a Change has.

As everywhere in this package, the instance is a test double: what these prove is
what CloudVision asks for and how it reads the answer, not that a particular
ServiceNow instance holds such fields.
"""

from __future__ import annotations

import pytest

from app.services.activity_coordination import attachments, metadata
from app.services.servicenow.exceptions import (
    ServiceNowAuthorizationError,
    ServiceNowConfigurationError,
    ServiceNowNotFoundError,
    ServiceNowResponseError,
)

from .fake_instance import FakeInstance, dictionary_entry

ATTACHMENT = "f" * 32


@pytest.fixture(autouse=True)
def _fresh_metadata() -> None:
    metadata.clear_cache()


# --- the narrow dictionary read --------------------------------------------------------


def dictionary_instance() -> FakeInstance:
    return FakeInstance(
        dictionary={
            "change_request": [
                dictionary_entry("change_request", "number", "string", "Number"),
                dictionary_entry(
                    "change_request", "business_service", "reference", "Service", "cmdb_ci_service"
                ),
                dictionary_entry("change_request", "u_previous_b", "file_attachment", "תחקירים 2"),
                dictionary_entry("change_request", "u_previous_a", "file_attachment", "תחקירים"),
                dictionary_entry("change_request", "u_photo", "user_image", "Photo"),
                dictionary_entry("change_request", "work_notes", "journal_input", "Work notes"),
                dictionary_entry("change_request", "u_blank_label", "string", ""),
                dictionary_entry("change_request", "", "collection", ""),
            ]
        }
    )


def read_meta(
    instance: FakeInstance, wanted: tuple[str, ...] = ("number", "business_service", "end_date")
) -> metadata.RecordMeta:
    with instance.client() as client:
        return metadata.read_record_meta(client, "change_request", wanted)


class TestTheNarrowDictionaryRead:
    def test_a_wanted_field_the_instance_does_not_have_is_simply_absent(self) -> None:
        meta = read_meta(dictionary_instance())

        assert list(meta.fields) == ["number", "business_service"]
        assert meta.fields["business_service"].label == "Service"
        assert meta.fields["business_service"].reference == "cmdb_ci_service"

    def test_every_file_column_is_found_in_name_order_whatever_its_type_name(self) -> None:
        meta = read_meta(dictionary_instance())

        assert [column.name for column in meta.attachment_fields] == [
            "u_photo",
            "u_previous_a",
            "u_previous_b",
        ]
        assert [column.label for column in meta.attachment_fields][1:] == ["תחקירים", "תחקירים 2"]

    def test_only_two_narrow_queries_are_made_never_the_whole_dictionary(self) -> None:
        instance = dictionary_instance()

        read_meta(instance)

        assert instance.queries_for("sys_dictionary") == [
            "nameINchange_request^elementINnumber,business_service,end_date",
            "nameINchange_request^internal_typeINfile_attachment,user_image",
        ]

    def test_a_column_without_a_label_is_called_by_its_name(self) -> None:
        meta = read_meta(dictionary_instance(), ("u_blank_label",))

        assert meta.fields["u_blank_label"].label == "u_blank_label"

    def test_a_field_name_is_checked_before_it_reaches_a_query(self) -> None:
        instance = dictionary_instance()

        with pytest.raises(ServiceNowConfigurationError):
            read_meta(instance, ("number^ORDERBYsys_id",))

        assert instance.requests == []

    def test_only_reads_are_made(self) -> None:
        instance = dictionary_instance()

        read_meta(instance)

        assert {request.method for request in instance.requests} == {"GET"}


class TestWhatTheBrowserIsTold:
    @pytest.mark.parametrize(
        ("declared", "fallback", "expected"),
        [
            ("text/plain", None, "text/plain"),
            ("Text/Plain; charset=utf-8", None, "text/plain"),
            ("application/vnd.ms-excel", None, "application/vnd.ms-excel"),
            ("text/html<script>", None, "application/octet-stream"),
            ("not a type", "image/png", "image/png"),
            ("", "", "application/octet-stream"),
            (None, None, "application/octet-stream"),
        ],
    )
    def test_a_content_type_is_a_plain_type_or_opaque_bytes(
        self, declared: str | None, fallback: str | None, expected: str
    ) -> None:
        assert attachments.safe_content_type(declared, fallback) == expected

    @pytest.mark.parametrize(
        ("content_type", "is_image"),
        [
            ("image/png", True),
            ("image/JPEG; q=1", True),
            ("image/svg+xml", False),
            ("text/html", False),
            ("", False),
            (None, False),
        ],
    )
    def test_the_picture_check_is_the_one_the_page_asks(
        self, content_type: str | None, is_image: bool
    ) -> None:
        assert attachments.is_image_type(content_type) is is_image

    def test_an_empty_name_still_downloads_as_a_file(self) -> None:
        header = attachments.content_disposition("", inline=False)

        assert header == "attachment; filename=\"file\"; filename*=UTF-8''file"


# --- reading the bytes -----------------------------------------------------------------


class TestReadingAFile:
    def test_the_bytes_come_back_untouched_with_their_declared_type(self) -> None:
        body = bytes(range(256)) + "תחקיר".encode()
        instance = FakeInstance(files={ATTACHMENT: (body, "application/pdf")})

        with instance.client() as client:
            assert client.get_attachment_file(ATTACHMENT) == (body, "application/pdf")

        [request] = instance.requests
        assert request.method == "GET"
        assert request.url.path == f"/api/now/attachment/{ATTACHMENT}/file"
        assert request.headers["accept"] == "*/*"

    @pytest.mark.parametrize(
        ("status", "error"),
        [(404, ServiceNowNotFoundError), (403, ServiceNowAuthorizationError)],
    )
    def test_the_instances_refusals_keep_their_names(self, status: int, error: type) -> None:
        instance = FakeInstance(files={ATTACHMENT: status})

        with instance.client() as client, pytest.raises(error):
            client.get_attachment_file(ATTACHMENT)

    def test_an_attachment_the_instance_does_not_have_is_not_found(self) -> None:
        with FakeInstance().client() as client, pytest.raises(ServiceNowNotFoundError):
            client.get_attachment_file(ATTACHMENT)

    @pytest.mark.parametrize("attachment", ["", "../etc/passwd", "a/b", "a b", "x?y=1", "a.b"])
    def test_an_identity_that_could_change_the_path_asks_nothing(self, attachment: str) -> None:
        instance = FakeInstance(files={ATTACHMENT: (b"x", "text/plain")})

        with instance.client() as client, pytest.raises(ServiceNowResponseError):
            client.get_attachment_file(attachment)

        assert instance.requests == []
