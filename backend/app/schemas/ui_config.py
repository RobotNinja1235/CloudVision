"""Non-secret configuration the web UI needs at runtime.

The frontend has to know the application timezone: dashboard presets are
computed against it, and letting the browser's own zone stand in would answer
"what happened yesterday" for whichever day the viewer's laptop thinks it is.

That is the whole contract. One field, because one field is what the frontend
reads - an endpoint returning more than its consumer uses is a claim nobody
checks, and it drifts. If a later phase genuinely needs another safe UI value,
it is added here deliberately, with a consumer and a test, rather than left
lying around in case someone wants it.

This is an allow-list, not a filter. The field is named explicitly, so adding
one is a reviewed act rather than a side effect of the settings object growing.
`Settings` carries the database DSN, the ServiceNow password, the Grafana token
and the AI gateway key; a response built by *excluding* known-bad names would
leak the next credential someone adds.

The same reasoning already governs `Settings.safe_summary()` for logs. That
stays an internal concern: a log line is read by an operator, this is read by a
browser, and the two audiences do not get the same list.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class UiConfigResponse(BaseModel):
    """What the browser is allowed to know about the deployment."""

    timezone: str = Field(
        description=(
            "IANA application timezone. Dashboard preset boundaries are computed in "
            "it, and it is validated when settings are constructed, so the frontend "
            "can rely on it being a zone the platform knows."
        )
    )
    servicenow_base_url: str | None = Field(
        default=None,
        description=(
            "The ServiceNow instance's public base URL, so the dashboard can link a "
            "person to a filtered list. Host only - never a credential."
        ),
    )
    grafana_dashboard_url: str | None = Field(
        default=None,
        description=(
            "The DCI dashboard's address in Grafana, offered to the person as a link. "
            "Scheme, host, port and path only - never a credential, query or token - "
            "and null when no dashboard is configured. The browser opens it in a new "
            "tab; the application itself never requests it."
        ),
    )
    sights_url: str | None = Field(
        default=None,
        description=(
            "Where the header's Sights link goes: an absolute http(s) address the person opens "
            "in a new tab, with no credential in it, and null when none is configured (the link "
            "is then not drawn). The application itself never requests it."
        ),
    )


__all__ = ["UiConfigResponse"]
