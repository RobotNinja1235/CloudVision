"""What counts as "the same interpretation" must include the settings.

R08. The semantic identity was four version constants. Three *settings* change
how bytes become messages and groups just as decisively, and none of them was
represented:

* `WHATSAPP_EXPORT_DATE_ORDER` decides whether `05/06/2026` is June or May;
* `WHATSAPP_EXPORT_TIMEZONE` decides what instant a wall-clock stamp denotes;
* `WHATSAPP_CONVERSATION_GAP_MINUTES` decides where one conversation ends.

An operator correcting a wrong date order would have seen `unchanged` for ever,
because the file's bytes had not moved - and the misread conversation would have
stayed published.
"""

from __future__ import annotations

import pytest

from app.services.whatsapp.monitor import current_semantics
from app.services.whatsapp.noise import NOISE_VERSION
from app.services.whatsapp.types import MESSAGE_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation.types import GROUPING_VERSION


def semantics(**overrides: object) -> str:
    base: dict[str, object] = {
        "date_order": "DMY",
        "timezone": "Asia/Jerusalem",
        "conversation_gap_minutes": 30,
    }
    base.update(overrides)
    return current_semantics(**base)  # type: ignore[arg-type]


class TestTheVersionConstantsAreStillThere:
    @pytest.mark.parametrize(
        "version",
        [PARSER_VERSION, MESSAGE_VERSION, GROUPING_VERSION, NOISE_VERSION],
    )
    def test_each_version_appears(self, version: str) -> None:
        assert version in semantics()

    def test_it_is_name_value_pairs(self) -> None:
        """A positional tuple would change meaning when a field is inserted."""
        for key in ("parser=", "message=", "grouping=", "noise="):
            assert key in semantics()

    def test_the_retired_field_name_is_gone_from_new_identities(self) -> None:
        assert "fingerprint=" not in semantics()


class TestTheRenameDoesNotStrandStoredIdentities:
    """`fingerprint=` became `message=`, and identities on disk say the old name.

    The value never changed - it always meant "which rules turn a line into a
    stored message" - so a recorded identity and a freshly built one describe
    the same interpretation and must not compare as drifted. They also must not
    compare as *compatible when they genuinely differ*, which is the trap in the
    other direction: the field-wise comparison ignores a recorded field the
    current identity does not carry, so without normalisation a real
    message-version drift recorded under the old name would go unnoticed.
    """

    def _legacy(self, version: str = MESSAGE_VERSION) -> str:
        return semantics().replace(f"message={MESSAGE_VERSION}", f"fingerprint={version}")

    def test_a_legacy_identity_is_not_a_drift(self) -> None:
        from app.services.whatsapp.semantics import semantics_drifted

        assert not semantics_drifted(self._legacy(), semantics())

    def test_a_legacy_identity_with_a_different_version_is_a_drift(self) -> None:
        from app.services.whatsapp.semantics import semantics_drifted

        assert semantics_drifted(self._legacy("whatsapp-message-v1"), semantics())

    def test_the_difference_is_reported_under_the_current_name(self) -> None:
        from app.services.whatsapp.semantics import semantics_difference

        difference = semantics_difference(self._legacy("whatsapp-message-v1"), semantics())
        assert difference == {"message": ("whatsapp-message-v1", MESSAGE_VERSION)}

    def test_parsing_returns_the_current_field_name(self) -> None:
        from app.services.whatsapp.semantics import semantics_fields

        fields = semantics_fields(self._legacy())
        assert fields["message"] == MESSAGE_VERSION
        assert "fingerprint" not in fields


class TestTheSettingsChangeTheIdentity:
    """Each one must defeat the unchanged-bytes no-op."""

    def test_a_different_date_order_is_a_different_interpretation(self) -> None:
        assert semantics(date_order="DMY") != semantics(date_order="MDY")

    def test_a_different_timezone_is_a_different_interpretation(self) -> None:
        assert semantics(timezone="Asia/Jerusalem") != semantics(timezone="UTC")

    def test_a_different_conversation_gap_is_a_different_interpretation(self) -> None:
        assert semantics(conversation_gap_minutes=30) != semantics(conversation_gap_minutes=45)

    def test_the_same_settings_are_the_same_identity(self) -> None:
        """The control: a stable configuration must keep the cheap path."""
        assert semantics() == semantics()

    def test_each_setting_is_labelled(self) -> None:
        text = semantics()
        for key in ("date_order=", "timezone=", "gap_minutes="):
            assert key in text


class TestAbsentValuesAreExplicit:
    """An unconfigured value must not collide with a configured one."""

    def test_an_absent_date_order_differs_from_a_present_one(self) -> None:
        assert current_semantics() != semantics()

    def test_absent_values_are_rendered_rather_than_dropped(self) -> None:
        text = current_semantics()
        assert "date_order=-" in text
        assert "timezone=-" in text
        assert "gap_minutes=-" in text

    def test_a_zero_gap_is_not_treated_as_absent(self) -> None:
        """`0` is falsy and would vanish under a truthiness test."""
        assert "gap_minutes=0" in semantics(conversation_gap_minutes=0)
