"""The seven change types, and nothing else.

The vocabulary is closed. There is deliberately no ``Other``, ``Unknown`` or
``General``: those are not project categories, and inventing one would turn
"the classifier could not decide" into a category that later dashboards would
count, average and chart as though it meant something.

Two representations exist and must not be confused:

``label``
    What the model is asked to return, and what a person reads -
    ``"Backup and Restore"``.
``key``
    What the database stores - ``"backup_restore"``. It is the primary key of
    ``change_type_values``, which both ``change_request.change_type_db`` and
    ``change_classifications.classification_value`` reference.

Both come from :data:`~app.models.change_analysis.CHANGE_TYPE_SEED`, so the
enum cannot drift from the rows the migration actually seeded.
"""

from __future__ import annotations

from enum import Enum

from app.models.change_analysis import CHANGE_TYPE_SEED


class ChangeType(Enum):
    """A project change category.

    ``value`` is the display label the model returns; ``key`` is the stored
    lookup key. Every write to ``change_type_db`` goes through this enum, so
    an unrecognised label cannot reach the database.
    """

    MAINTENANCE = "Maintenance"
    UPGRADE = "Upgrade"
    BACKUP_RESTORE = "Backup and Restore"
    MIGRATION = "Migration"
    DECOMMISSIONING = "Decommissioning"
    CERTIFICATE_RENEWAL = "Certificate Renewal"
    INCIDENT_REMEDIATION = "Incident Remediation"

    @property
    def label(self) -> str:
        return self.value

    @property
    def key(self) -> str:
        return _LABEL_TO_KEY[self.value]

    @classmethod
    def from_label(cls, label: str) -> ChangeType:
        """Parse a model-supplied label, or raise.

        Matching is case- and whitespace-insensitive because a local model
        will occasionally answer ``"upgrade"``. It is not fuzzy beyond that:
        ``"Upgrades"`` is a different word, and guessing what it meant is how
        a closed vocabulary stops being closed.
        """
        try:
            return _NORMALISED[_normalise(label)]
        except KeyError:
            raise ValueError(
                f"{label!r} is not one of the seven allowed change types: "
                f"{', '.join(t.label for t in cls)}"
            ) from None

    @classmethod
    def from_key(cls, key: str) -> ChangeType:
        try:
            return _KEY_TO_TYPE[key]
        except KeyError:
            raise ValueError(f"{key!r} is not a known change type key") from None


def _normalise(label: str) -> str:
    return " ".join(label.strip().lower().split())


#: Display label -> lookup key, taken from the seeded rows.
_LABEL_TO_KEY: dict[str, str] = {
    display_en: key for key, display_en, _display_he, _order in CHANGE_TYPE_SEED
}

_NORMALISED: dict[str, ChangeType] = {_normalise(t.value): t for t in ChangeType}
_KEY_TO_TYPE: dict[str, ChangeType] = {_LABEL_TO_KEY[t.value]: t for t in ChangeType}

#: Definitions handed to the model. Deliberately terse and stable: the model
#: picks the *primary operational purpose*, and a longer list of examples
#: would quietly become a keyword rule engine wearing a prompt as a costume.
TAXONOMY_DEFINITIONS: tuple[tuple[ChangeType, str], ...] = (
    (
        ChangeType.MAINTENANCE,
        "Routine upkeep, corrective maintenance, configuration upkeep, or "
        "operational servicing that does not primarily fit another category.",
    ),
    (
        ChangeType.UPGRADE,
        "Moving software, platform, firmware, component, or infrastructure to "
        "a newer version, release, or capability level.",
    ),
    (
        ChangeType.BACKUP_RESTORE,
        "Creating, changing, validating, restoring, recovering, or operating "
        "backup and recovery workflows where backup or restore is the primary "
        "purpose.",
    ),
    (
        ChangeType.MIGRATION,
        "Moving workloads, services, data, systems, platforms, environments, "
        "or infrastructure from one location, technology, or environment to "
        "another.",
    ),
    (
        ChangeType.DECOMMISSIONING,
        "Retiring, shutting down, removing, dismantling, or permanently taking "
        "a system, service, or component out of use.",
    ),
    (
        ChangeType.CERTIFICATE_RENEWAL,
        "Renewing, replacing, rotating, installing, or updating certificates "
        "when the certificate lifecycle is the primary purpose.",
    ),
    (
        ChangeType.INCIDENT_REMEDIATION,
        "A change whose primary purpose is to remediate, mitigate, or "
        "permanently fix an incident, problem, outage, or production fault.",
    ),
)


def verify_taxonomy_matches_lookup() -> None:
    """Fail loudly if the enum and the seeded lookup rows disagree.

    They are two halves of one contract: the enum decides what may be
    written, the lookup table's foreign key decides what may be stored. A
    divergence would surface as a foreign-key violation mid-classification.
    """
    seeded = {key for key, _en, _he, _order in CHANGE_TYPE_SEED}
    declared = {member.key for member in ChangeType}
    if seeded != declared:
        raise RuntimeError(
            "Change type taxonomy does not match change_type_values: "
            f"seeded-only={sorted(seeded - declared)}, "
            f"declared-only={sorted(declared - seeded)}"
        )


__all__ = [
    "TAXONOMY_DEFINITIONS",
    "ChangeType",
    "verify_taxonomy_matches_lookup",
]
