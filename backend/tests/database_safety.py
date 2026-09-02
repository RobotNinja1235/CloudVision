"""The gate every destructive database test passes through.

The repository's convention has always been that a destructive test may only
touch a database whose *name* says it is disposable - the ``refusing to
truncate`` checks scattered through the schema suites. This gathers that
convention into one place and tightens it, because the scattered form had two
weaknesses:

**A substring is not a marker.** ``"test" in name`` accepts ``contest``,
``latest`` and ``attestation``. The name has to end in ``_test`` to count as a
deliberate marker rather than a coincidence.

**Matching URLs are not a safe configuration.** Some tests need the application
engine and the test engine to be the same database, because the code under test
takes an advisory lock through one and writes through the other. Checking only
that the two agree passes when both point at development - which is the exact
configuration the check exists to prevent.

So the two questions are asked separately: *is this the dedicated test
database*, and, where it matters, *is it the only database in play*.
"""

from __future__ import annotations

from sqlalchemy import make_url
from sqlalchemy.engine import URL

#: A database name must end with this to be considered disposable.
#:
#: The repository's dedicated target is ``cloudvision_test``. The suffix rather
#: than the exact name so a second checkout or a CI shard can use its own
#: (``cloudvision_ci_test``) without weakening the rule.
DEDICATED_TEST_SUFFIX = "_test"


class UnsafeTestDatabase(RuntimeError):
    """The configured database is not one a destructive test may touch."""


def _describe(url: URL) -> str:
    """A URL as identity only. Never the password."""
    return f"{url.host or 'localhost'}:{url.port or 5432}/{url.database or '(none)'}"


def assert_dedicated_test_database(url: str | URL, *, what: str = "these tests") -> URL:
    """Refuse anything but a database whose name marks it disposable.

    Returns the parsed URL so a caller can reuse it without parsing twice.
    """
    parsed = make_url(url) if isinstance(url, str) else url
    database = parsed.database or ""

    if not database.endswith(DEDICATED_TEST_SUFFIX):
        raise UnsafeTestDatabase(
            f"refusing to run {what} against {_describe(parsed)}: a destructive test "
            f"may only touch a database whose name ends with {DEDICATED_TEST_SUFFIX!r}. "
            "Point TEST_DATABASE_URL at the dedicated CloudVision test database "
            "(cloudvision_test), never at development."
        )
    return parsed


def assert_single_test_database(
    application_url: str | URL, test_url: str | URL, *, what: str = "these tests"
) -> URL:
    """Both engines must resolve to the same, dedicated, test database.

    For code that takes a lock through the application engine and writes
    through the injected session factory, agreement is a correctness
    requirement: with the two apart, the test writes to one database while
    locking another, and the behaviour it appears to exercise is not the
    behaviour it gets.

    Agreement alone is not enough, which is why the dedicated check runs first.
    Two URLs pointing at development agree perfectly.
    """
    test_parsed = assert_dedicated_test_database(test_url, what=what)
    app_parsed = make_url(application_url) if isinstance(application_url, str) else application_url

    identity = (app_parsed.database, app_parsed.host, app_parsed.port)
    expected = (test_parsed.database, test_parsed.host, test_parsed.port)
    if identity != expected:
        raise UnsafeTestDatabase(
            f"refusing to run {what}: the application engine resolves to "
            f"{_describe(app_parsed)} while the test engine resolves to "
            f"{_describe(test_parsed)}. This code takes its advisory lock through "
            "DATABASE_URL and writes through TEST_DATABASE_URL, so both must name "
            "the dedicated CloudVision test database."
        )
    return test_parsed


__all__ = [
    "DEDICATED_TEST_SUFFIX",
    "UnsafeTestDatabase",
    "assert_dedicated_test_database",
    "assert_single_test_database",
]
