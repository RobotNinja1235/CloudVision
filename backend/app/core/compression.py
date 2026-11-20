"""Compress the API's answers, but not the files it serves (2026-11-09).

JSON and text of a kilobyte or more are worth compressing: on the company network the page's data
arrives smaller. A **file** is another thing: its bytes are served as stored, with their exact
``Content-Length`` and version-aware ``ETag`` (the activity record's attachments, ``.../file``), and
a picture or an archive does not compress. So the middleware leaves those routes alone.
"""

from __future__ import annotations

from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

#: The tail of the path of a route that serves a stored file.
FILE_SUFFIX = "/file"


class CompressExceptFiles:
    """GZip for everything but a stored file's bytes."""

    def __init__(self, app: ASGIApp, minimum_size: int = 1024, compresslevel: int = 5) -> None:
        self._plain = app
        self._zipped = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=compresslevel)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and str(scope.get("path", "")).endswith(FILE_SUFFIX):
            await self._plain(scope, receive, send)
            return
        await self._zipped(scope, receive, send)


__all__ = ["FILE_SUFFIX", "CompressExceptFiles"]
