"""CV-CF-IMPL-010: the gate that decides whether a destructive test may run.

A guard is worth exactly what its rejections are worth, and the two ways this
one can fail are both silent. Accepting development lets a destructive suite
truncate real data. Accepting a mismatched pair lets a test write to one
database while locking another, pass, and prove nothing about the lock it
appeared to exercise.

So the cases below are written as a table of configurations rather than as
tests of the implementation: what an operator can plausibly have set, and what
must happen in each case.
"""

from __future__ import annotations

import pytest

from tests.database_safety import (
    DEDICATED_TEST_SUFFIX,
    UnsafeTestDatabase,
    assert_dedicated_test_database,
    assert_single_test_database,
)

HOST = "postgresql+psycopg://cloudvision:secret@127.0.0.1:5433"
DEVELOPMENT = f"{HOST}/cloudvision"
DEDICATED = f"{HOST}/cloudvision_test"
OTHER_HOST = "postgresql+psycopg://cloudvision:secret@db.internal:5433/cloudvision_test"
OTHER_PORT = "postgresql+psycopg://cloudvision:secret@127.0.0.1:5544/cloudvision_test"


class TestTheDedicatedDatabaseCheck:
    def test_the_dedicated_test_database_is_accepted(self) -> None:
        assert assert_dedicated_test_database(DEDICATED).database == "cloudvision_test"

    def test_development_is_rejected(self) -> None:
        with pytest.raises(UnsafeTestDatabase, match="cloudvision"):
            assert_dedicated_test_database(DEVELOPMENT)

    @pytest.mark.parametrize("database", ["contest", "latest", "attestation", "testing"])
    def test_a_name_that_merely_contains_test_is_rejected(self, database: str) -> None:
        """The old convention was a substring check, and these all passed it.

        `testing` is the one worth naming: a database called that is a real
        thing someone might have, it is not disposable, and `"test" in name`
        waves it through.
        """
        with pytest.raises(UnsafeTestDatabase):
            assert_dedicated_test_database(f"{HOST}/{database}")

    def test_another_suffixed_database_is_accepted(self) -> None:
        """A second checkout or a CI shard may bring its own."""
        assert assert_dedicated_test_database(f"{HOST}/cloudvision_ci_test")

    def test_the_message_says_what_to_do(self) -> None:
        with pytest.raises(UnsafeTestDatabase) as caught:
            assert_dedicated_test_database(DEVELOPMENT, what="the schema suite")
        message = str(caught.value)
        assert "the schema suite" in message
        assert DEDICATED_TEST_SUFFIX in message
        assert "cloudvision_test" in message

    def test_the_password_is_not_in_the_message(self) -> None:
        with pytest.raises(UnsafeTestDatabase) as caught:
            assert_dedicated_test_database(DEVELOPMENT)
        assert "secret" not in str(caught.value)


class TestTheSharedAuthorityCheck:
    """The four configurations, and what each must do.

    Case A is the one the previous guard let through: both URLs pointing at
    development agree with each other perfectly.
    """

    def test_a_both_development_is_rejected(self) -> None:
        with pytest.raises(UnsafeTestDatabase):
            assert_single_test_database(DEVELOPMENT, DEVELOPMENT)

    def test_b_application_development_test_dedicated_is_rejected(self) -> None:
        with pytest.raises(UnsafeTestDatabase, match="advisory lock"):
            assert_single_test_database(DEVELOPMENT, DEDICATED)

    def test_c_application_dedicated_test_development_is_rejected(self) -> None:
        with pytest.raises(UnsafeTestDatabase):
            assert_single_test_database(DEDICATED, DEVELOPMENT)

    def test_d_both_dedicated_is_accepted(self) -> None:
        assert assert_single_test_database(DEDICATED, DEDICATED).database == "cloudvision_test"

    def test_the_dedicated_check_runs_before_the_identity_check(self) -> None:
        """Otherwise case A passes: two development URLs are identical.

        Asserted through the message rather than by ordering the source,
        because which check fires first is the property that matters.
        """
        with pytest.raises(UnsafeTestDatabase) as caught:
            assert_single_test_database(DEVELOPMENT, DEVELOPMENT)
        assert DEDICATED_TEST_SUFFIX in str(caught.value)

    def test_the_same_database_on_a_different_host_is_rejected(self) -> None:
        """Same name, different server, is not the same database."""
        with pytest.raises(UnsafeTestDatabase, match="advisory lock"):
            assert_single_test_database(OTHER_HOST, DEDICATED)

    def test_the_same_database_on_a_different_port_is_rejected(self) -> None:
        with pytest.raises(UnsafeTestDatabase, match="advisory lock"):
            assert_single_test_database(OTHER_PORT, DEDICATED)

    def test_a_differing_user_is_tolerated(self) -> None:
        """Identity is the database, not the credential used to reach it.

        A read-only role and a migration role are the same database, and
        refusing that would fail a legitimate configuration for no safety gain.
        """
        as_other_user = "postgresql+psycopg://someone_else:pw@127.0.0.1:5433/cloudvision_test"
        assert assert_single_test_database(as_other_user, DEDICATED)
