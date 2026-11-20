"""Serve the built web page from the API's own process (the Docker image, 2026-11-11).

On a server the built page (``frontend/dist``) is served by a web server that also passes ``/api``
on to the backend. In the image there is one process that does both, so a company platform runs one
container and needs no second one for the page.

It is **off** unless ``FRONTEND_DIST_DIR`` names a folder that holds an ``index.html``: the
development API, the tests and a server that already has its web server are unchanged.

The page is a single-page application: ``/tickets`` is not a file, it is a route of the page, so an
address that names no file answers with ``index.html`` and the page decides what to show. Two things
never do: an address under ``/api`` (an API that does not know a route answers with its own JSON
404, never with a web page), and a file that is asked for by its name and is missing (a
``/assets/app.js`` that is gone is a 404, not a page the browser then fails to run as a script).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

#: The page's entry file.
INDEX = "index.html"
#: The path an unknown address must not be answered with the page for.
API_PREFIX = "api"
#: Files the build gives a content hash to may be kept by the browser; the page itself may not.
LONG_CACHE = "public, max-age=31536000, immutable"
NO_CACHE = "no-cache"


class SpaStaticFiles(StaticFiles):
    """Static files, and ``index.html`` for the address of a route of the page."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        # Starlette hands the path over in the operating system's own form (``api\\x`` on Windows).
        path = path.replace(os.sep, "/")
        try:
            response = await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404 or not self._is_a_page_route(path):
                raise
            response = await super().get_response(INDEX, scope)
        response.headers["Cache-Control"] = LONG_CACHE if path.startswith("assets/") else NO_CACHE
        return response

    @staticmethod
    def _is_a_page_route(path: str) -> bool:
        """An address that is a route of the page and not a missing file or an API address."""
        if path.split("/", 1)[0] == API_PREFIX:
            return False
        # A name with an extension is a file somebody asked for (a script, a stylesheet, an icon).
        return "." not in path.rsplit("/", 1)[-1]


def mount_frontend(app: FastAPI, directory: str | None) -> bool:
    """Serve ``directory`` at ``/`` when it holds the built page; say whether it was mounted."""
    if not directory:
        return False
    root = Path(directory)
    if not (root / INDEX).is_file():
        return False
    mount: Any = SpaStaticFiles(directory=str(root), html=True)
    # Last, after the API router: a route of the API always wins over a file of the page.
    app.mount("/", mount, name="frontend")
    return True


__all__ = ["INDEX", "LONG_CACHE", "NO_CACHE", "SpaStaticFiles", "mount_frontend"]
