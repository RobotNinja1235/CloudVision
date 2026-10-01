"""A Change's files, served to the page - never to anyone who is not on a Change.

The record lists a Change's files by name, size and identity. The bytes are fetched
only when somebody opens one, through the server, because the browser has no
ServiceNow credentials and must not be given any: a link straight to ServiceNow
would be a login prompt or a dead end, and a link that carried a credential would
be the worse of the two.

What makes serving a file safe here, in the order it is checked:

* **The file is a Change's.** Its identity is looked up in ``sys_attachment`` and
  its table must be the Change table or the table name ServiceNow files a Change's
  *file-column* attachments under. An attachment of an incident, a knowledge
  article or a user is refused with the same 404 as one that does not exist, so
  this route cannot be used to read whatever else the integration account can.
* **That Change is one the mirror knows.** The caller checks it; the page only ever
  asks for files of activities it has shown.
* **It is not larger than a person opens in a browser.** The size comes from the
  attachment record, before a byte is downloaded.
* **What the browser is told about it is not taken on trust.** The content type is
  the stored one if it is a plain ``type/subtype`` and ``application/octet-stream``
  otherwise; only a short list of picture types is ever shown in place; everything
  else is a download, never rendered, with ``nosniff`` and a sandboxing policy on
  top, so a file that claims to be a web page is never one in this origin.

Everything is GET, through the client whose transport refuses every other verb.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote

from app.services.activity_coordination import metadata
from app.services.servicenow.client import ServiceNowClient

#: The largest file the page will open. A Change's attachments are documents and
#: screenshots; anything larger is a different kind of file and a different tool.
MAX_FILE_BYTES = 25 * 1024 * 1024

#: Picture types the page may show in place. SVG is not among them: it can carry
#: script, and "an image" is not a reason to run it.
INLINE_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"})

_CONTENT_TYPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*$")

_SYS_ID = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True)
class AttachmentInfo:
    sys_id: str
    file_name: str
    content_type: str | None
    size_bytes: int | None
    table_name: str
    table_sys_id: str


def change_table_names() -> frozenset[str]:
    """The two table names a Change's files are filed under."""
    table = metadata.CHANGE_TABLE
    return frozenset({table, f"{metadata.FIELD_ATTACHMENT_PREFIX}{table}"})


def _text(raw: object) -> str:
    if isinstance(raw, dict):
        raw = raw.get("value")
    return "" if raw is None else str(raw)


def read_info(client: ServiceNowClient, attachment_id: str) -> AttachmentInfo | None:
    """One attachment's record, or None when the instance has no such attachment."""
    if not _SYS_ID.match(attachment_id):
        raise ValueError("an attachment identity is 32 lowercase hex characters")
    rows = client.get_records(
        "sys_attachment",
        query=f"sys_id={attachment_id}",
        fields=["sys_id", "file_name", "content_type", "size_bytes", "table_name", "table_sys_id"],
        limit=1,
        display_value="false",
    )
    if not rows:
        return None
    row = rows[0]
    size = _text(row.get("size_bytes"))
    return AttachmentInfo(
        sys_id=_text(row.get("sys_id")),
        file_name=_text(row.get("file_name")),
        content_type=_text(row.get("content_type")) or None,
        size_bytes=int(size) if size.isdigit() else None,
        table_name=_text(row.get("table_name")),
        table_sys_id=_text(row.get("table_sys_id")),
    )


def belongs_to_a_change(info: AttachmentInfo) -> bool:
    return info.table_name in change_table_names() and bool(_SYS_ID.match(info.table_sys_id))


def safe_content_type(declared: str | None, fallback: str | None = None) -> str:
    """The content type to send: the stored one when it is a plain `type/subtype`."""
    for candidate in (declared, fallback):
        if candidate:
            base = candidate.split(";", 1)[0].strip()
            if _CONTENT_TYPE.match(base):
                return base.lower()
    return "application/octet-stream"


def is_inline_image(content_type: str) -> bool:
    return content_type in INLINE_IMAGE_TYPES


def is_image_type(content_type: str | None) -> bool:
    return bool(content_type) and safe_content_type(content_type) in INLINE_IMAGE_TYPES


def content_disposition(file_name: str, *, inline: bool) -> str:
    """`inline` or `attachment`, with the name in both forms a browser reads.

    The name is a person's: Hebrew, spaces, quotes. The plain `filename` is an
    ASCII fallback with anything that could end the quoted string or the header
    removed; `filename*` carries the real name percent-encoded, which is what
    browsers use when they understand it.
    """
    kind = "inline" if inline else "attachment"
    ascii_name = re.sub(r"[^A-Za-z0-9._-]+", "_", file_name).strip("._") or "file"
    return (
        f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(file_name or 'file', safe='')}"
    )


__all__ = [
    "INLINE_IMAGE_TYPES",
    "MAX_FILE_BYTES",
    "AttachmentInfo",
    "belongs_to_a_change",
    "change_table_names",
    "content_disposition",
    "is_image_type",
    "is_inline_image",
    "read_info",
    "safe_content_type",
]
