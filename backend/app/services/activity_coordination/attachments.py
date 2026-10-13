"""A Change's files, served to the page from PostgreSQL - never to anyone not on a Change.

The record lists a Change's files by name, size, identity and the state of their stored
bytes. The bytes themselves are in PostgreSQL (``activity_attachment_content``), put there
by the synchronisation; opening or downloading a file reads them from there and never
contacts ServiceNow. This module holds the rules that make serving them safe - the size
limit, which types may be shown in place, how the name travels in a header - and nothing
that reads the source.

What makes serving a file safe, in the order the route checks it:

* **The file is one the mirror holds, of the configured instance.** Its identity is
  ``(source instance, sys_id)``: the same filename is not the same file, and a file
  stored under another instance is not found at all.
* **Its activity is one the mirror knows, and its removal was not confirmed.** After a
  confirmed deletion the stored bytes are gone and the old URL answers 404.
* **It is not larger than the supported limit** (:data:`MAX_FILE_BYTES`). A larger file
  is never fetched and never stored; the record says so and the page explains it.
* **What the browser is told about it is not taken on trust.** The content type is the
  stored one if it is a plain ``type/subtype`` and ``application/octet-stream``
  otherwise; only a short list of picture types is ever shown in place; everything else
  is a download, never rendered, with ``nosniff`` and a sandboxing policy on top, so a
  file that claims to be a web page is never one in this origin.
"""

from __future__ import annotations

import re
from urllib.parse import quote

#: The largest file stored and served: 25 MiB, exactly 26,214,400 bytes. A Change's
#: attachments are documents and screenshots; a file above this is a different kind of
#: file. The limit is enforced on the bytes actually received while streaming, never on a
#: declared size alone, and a file of exactly this size is supported.
MAX_FILE_BYTES = 25 * 1024 * 1024

#: Picture types the page may show in place. SVG is not among them: it can carry
#: script, and "an image" is not a reason to run it.
INLINE_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"})

_CONTENT_TYPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*$")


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
    "content_disposition",
    "is_image_type",
    "is_inline_image",
    "safe_content_type",
]
