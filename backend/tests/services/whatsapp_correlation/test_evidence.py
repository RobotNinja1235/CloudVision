"""The evidence payload: canonical form, ownership and stale removal.

Two properties carry the whole rebuild story, and both are pure functions of
the payload, so neither needs a database to pin:

* recomputing the same conclusion must produce **identical** JSON, or every
  rerun would look like a change;
* recomputing must remove this phase's stale signals while leaving anybody
  else's alone, or "rebuildable" would mean "destructive".
"""

from __future__ import annotations

import json

from app.services.whatsapp_correlation.evidence import (
    EvidenceSignal,
    build_evidence,
    existing_signals,
    has_evidence,
    replace_owned_signals,
)
from app.services.whatsapp_correlation.types import (
    CORRELATION_VERSION,
    EVIDENCE_OWNER,
    EVIDENCE_SCHEMA_VERSION,
    SIGNAL_CONVERSATION_CONTEXT,
    SIGNAL_EXPLICIT_NUMBER,
    SIGNAL_EXPLICIT_SYS_ID,
)


def number(index: int, value: str = "CHG0012345") -> EvidenceSignal:
    return EvidenceSignal(
        kind=SIGNAL_EXPLICIT_NUMBER,
        source_import_id=12,
        source_message_index=index,
        value=value,
    )


def context(index: int, key: str = "import=12|v1|gap=1800|start=0") -> EvidenceSignal:
    return EvidenceSignal(
        kind=SIGNAL_CONVERSATION_CONTEXT,
        source_import_id=12,
        source_message_index=index,
        value=key,
    )


MANUAL = {
    "owner": "human",
    "kind": "reviewed",
    "value": "confirmed by duty engineer",
}


class TestCanonicalForm:
    def test_a_signal_records_who_computed_it_and_from_where(self) -> None:
        payload = build_evidence([number(42)])

        assert payload["schema_version"] == EVIDENCE_SCHEMA_VERSION
        assert payload["signals"] == [
            {
                "owner": EVIDENCE_OWNER,
                "algorithm_version": CORRELATION_VERSION,
                "kind": SIGNAL_EXPLICIT_NUMBER,
                "source_import_id": 12,
                "source_message_index": 42,
                "value": "CHG0012345",
            }
        ]

    def test_discovery_order_does_not_change_the_stored_value(self) -> None:
        # The property that makes a rerun a no-op: two runs that find the
        # same signals in different internal orders must persist byte-
        # identical JSONB.
        first = build_evidence([number(3), context(9), number(1)])
        second = build_evidence([context(9), number(1), number(3)])

        assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)

    def test_nothing_volatile_takes_part_in_a_signal(self) -> None:
        # No wall-clock value, so the same conclusion twice is the same
        # bytes twice rather than an endlessly growing list.
        payload = build_evidence([number(1), context(2)])
        serialised = json.dumps(payload)

        assert "timestamp" not in serialised
        assert "computed_at" not in serialised

    def test_an_identical_signal_offered_twice_is_stored_once(self) -> None:
        payload = build_evidence([number(7), number(7)])

        assert len(payload["signals"]) == 1

    def test_positions_sort_numerically_not_lexically(self) -> None:
        payload = build_evidence([number(100), number(9)])
        indexes = [signal["source_message_index"] for signal in payload["signals"]]

        assert indexes == [9, 100]


class TestOwnership:
    def test_a_rerun_finding_the_same_signals_changes_nothing(self) -> None:
        before = build_evidence([number(1), context(2)])

        merged = replace_owned_signals(before, [number(1), context(2)])

        assert merged.payload == before
        assert (merged.added, merged.removed) == (0, 0)
        assert merged.changed is False

    def test_a_signal_no_longer_justified_is_removed(self) -> None:
        before = build_evidence([number(1), context(2)])

        merged = replace_owned_signals(before, [number(1)])

        assert [s["kind"] for s in merged.payload["signals"]] == [SIGNAL_EXPLICIT_NUMBER]
        assert (merged.added, merged.removed) == (0, 1)

    def test_another_owners_signal_survives_a_rebuild(self) -> None:
        # A review decision must not be erased by a recompute.
        before = {"schema_version": EVIDENCE_SCHEMA_VERSION, "signals": [MANUAL]}

        merged = replace_owned_signals(before, [number(1)])

        assert MANUAL in merged.payload["signals"]
        assert len(merged.payload["signals"]) == 2

    def test_another_owners_signal_survives_having_everything_removed(self) -> None:
        before = build_evidence([number(1)])
        before["signals"].append(MANUAL)

        merged = replace_owned_signals(before, [])

        assert merged.payload["signals"] == [MANUAL]
        assert merged.removed == 1

    def test_an_unrecognised_top_level_key_is_carried_through(self) -> None:
        before = {"record_number": {"matched": True}, "signals": []}

        merged = replace_owned_signals(before, [number(1)])

        assert merged.payload["record_number"] == {"matched": True}

    def test_a_completely_new_link_starts_from_nothing(self) -> None:
        merged = replace_owned_signals(None, [number(1)])

        assert merged.added == 1
        assert merged.payload["schema_version"] == EVIDENCE_SCHEMA_VERSION


class TestEmptiness:
    def test_a_payload_with_no_signals_left_is_empty(self) -> None:
        merged = replace_owned_signals(build_evidence([number(1)]), [])

        assert has_evidence(merged.payload) is False

    def test_a_payload_holding_a_foreign_signal_is_not_empty(self) -> None:
        before = {"schema_version": EVIDENCE_SCHEMA_VERSION, "signals": [MANUAL]}

        merged = replace_owned_signals(before, [])

        assert has_evidence(merged.payload) is True

    def test_a_payload_holding_a_foreign_top_level_key_is_not_empty(self) -> None:
        # Something else put it there; the link is not this phase's to delete.
        merged = replace_owned_signals({"time_proximity": {"seconds": 180}}, [])

        assert has_evidence(merged.payload) is True


class TestTolerance:
    def test_a_missing_payload_reads_as_no_signals(self) -> None:
        assert existing_signals(None) == []
        assert existing_signals({}) == []

    def test_a_malformed_signal_list_does_not_crash_a_rebuild(self) -> None:
        assert existing_signals({"signals": "not a list"}) == []
        assert existing_signals({"signals": ["not a dict", {"owner": "x"}]}) == [{"owner": "x"}]


class TestMultipleSignalsOneLink:
    def test_a_number_and_a_sys_id_for_one_record_are_two_signals(self) -> None:
        # The anti-double-counting rule in miniature: one pair, one link,
        # several reasons to believe it.
        payload = build_evidence(
            [
                number(5),
                EvidenceSignal(
                    kind=SIGNAL_EXPLICIT_SYS_ID,
                    source_import_id=12,
                    source_message_index=5,
                    value="287ebd7da9fe198100f92cc8d1d2154e",
                ),
            ]
        )

        assert len(payload["signals"]) == 2
        assert {s["kind"] for s in payload["signals"]} == {
            SIGNAL_EXPLICIT_NUMBER,
            SIGNAL_EXPLICIT_SYS_ID,
        }
