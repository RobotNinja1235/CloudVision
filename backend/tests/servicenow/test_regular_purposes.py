"""Every reason a request is made is the regular pull, the first sync or a tool - never undecided.

The "ServiceNow queries" window keeps, per table, the last request of the *regular pull*
(`access.REGULAR_PURPOSES`) and of the *first sync* (`access.GENERAL_PURPOSES`, its own category
of the window), so that a tool's one-off read of a table cannot take the place of the request the
schedule sends. A purpose added later has to be put on one side or the other on purpose: left out
of all three, its requests would silently never appear in the window - or, worse, a tool's would.
"""

from __future__ import annotations

from app.services.servicenow import access

#: What an operator runs now and then, or what is not a table read: never the pull.
TOOLING = frozenset(
    {
        access.PURPOSE_SCHEMA,  # schema discovery
        access.PURPOSE_COMPARE,  # a manual source comparison
        access.PURPOSE_RECONCILIATION,  # the nightly inventory
        access.PURPOSE_ATTACHMENT_DOWNLOAD,  # a file's bytes, not a table read
    }
)


def every_purpose() -> set[str]:
    return {
        value
        for name, value in vars(access).items()
        if name.startswith("PURPOSE_") and isinstance(value, str)
    }


def test_every_purpose_is_decided() -> None:
    undecided = every_purpose() - access.REGULAR_PURPOSES - access.GENERAL_PURPOSES - TOOLING

    assert undecided == set(), (
        "purposes that are neither the regular pull, the first sync nor a tool: "
        f"{sorted(undecided)}. Put each in access.REGULAR_PURPOSES (the hourly pull) or in "
        "access.GENERAL_PURPOSES (the first sync) - their requests are shown in the ServiceNow "
        "queries window - or in TOOLING here (they are not)."
    )


def test_a_purpose_is_not_both() -> None:
    assert set() == access.REGULAR_PURPOSES & TOOLING
    assert set() == access.GENERAL_PURPOSES & TOOLING
    # The first sync's request never takes the place of the hourly pull's, nor the other way.
    assert set() == access.REGULAR_PURPOSES & access.GENERAL_PURPOSES


def test_the_regular_pull_has_a_place_in_the_window() -> None:
    """The window orders tables by purpose; one it does not know goes last, not missing."""
    from app.services.sync import servicenow_queries

    ordered = set(servicenow_queries._PURPOSE_ORDER)
    assert ordered <= access.REGULAR_PURPOSES
