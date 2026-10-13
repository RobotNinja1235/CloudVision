"""A browser says it has CloudVision open.

One POST, no body, nothing returned. It writes a timestamp for the scheduler to read (see
:mod:`app.services.presence`) and does nothing else: it never contacts ServiceNow and never starts a
synchronisation - it can only make the scheduler *willing* to run the one it would have run anyway.
"""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.deps import SessionDep
from app.services import presence

router = APIRouter()


@router.post(
    "/presence",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="A browser has CloudVision open",
)
def browser_is_open(session: SessionDep) -> Response:
    presence.touch(session)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
