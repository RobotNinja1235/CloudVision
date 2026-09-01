"""The seven change types, and nothing else.

The vocabulary is closed. There is deliberately no ``Other``, ``Unknown`` or
``General``: those are not project categories, and inventing one would turn
"the classifier could not decide" into a category that later dashboards would
count, average and chart as though it meant something.

Under the ChangeForge amendment there is only **one** representation. The value
the model returns, the value stored in ``change_request.db_change_type`` and
the value a person reads are the same Hebrew string::

    תחזוקה · שדרוג · גיבוי ושחזור · מיגרציה · גריטה · חידוש תעודות · טיפול בתקלה

The pre-amendment taxonomy had an English label and a separate snake_case key.
That split is gone, and the English labels are **not** translated forward:
baseline ``db_change_type`` is deliberately NULL after cutover, so converting
an old English classification into a Hebrew one would assert a ChangeForge
classification that never happened. The old keys survive only as retired lookup
rows, so historical classification rows keep a valid foreign key.

Both the enum and the lookup table come from
:data:`~app.models.change_analysis.CHANGE_TYPE_SEED`, so the enum cannot drift
from the rows the migration actually seeded.
"""

from __future__ import annotations

from enum import Enum

from app.models.change_analysis import CHANGE_TYPE_SEED, DEFAULT_CHANGE_TYPE


class ChangeType(Enum):
    """A project change category.

    ``value`` is the Hebrew string: what the model returns, what the database
    stores and what the UI shows. Every write to ``db_change_type`` goes
    through this enum, so an unrecognised label cannot reach the database.
    """

    MAINTENANCE = "תחזוקה"
    UPGRADE = "שדרוג"
    BACKUP_RESTORE = "גיבוי ושחזור"
    MIGRATION = "מיגרציה"
    DECOMMISSIONING = "גריטה"
    CERTIFICATE_RENEWAL = "חידוש תעודות"
    INCIDENT_REMEDIATION = "טיפול בתקלה"

    @property
    def label(self) -> str:
        return self.value

    @property
    def key(self) -> str:
        """The stored value. Identical to the label under ChangeForge."""
        return self.value

    @classmethod
    def from_label(cls, label: str) -> ChangeType:
        """Parse a model-supplied label, or raise.

        Matching is whitespace-insensitive because a local model will
        occasionally pad its answer. It is not fuzzy beyond that: a word that
        is not one of the seven is a different word, and guessing what it meant
        is how a closed vocabulary stops being closed.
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
            return _NORMALISED[_normalise(key)]
        except KeyError:
            raise ValueError(f"{key!r} is not a known change type key") from None


def _normalise(label: str) -> str:
    return " ".join(label.strip().split())


_NORMALISED: dict[str, ChangeType] = {_normalise(t.value): t for t in ChangeType}

#: The exact allowlist a model result must satisfy before any write.
ALLOWED_CHANGE_TYPES: frozenset[str] = frozenset(t.value for t in ChangeType)

#: The default for a new or newly eligible live Change: carried before and
#: during inference, and kept if inference fails.
DEFAULT_CHANGE_TYPE_VALUE = DEFAULT_CHANGE_TYPE

#: Definitions handed to the model, from the amendment's category semantics.
#: The model picks the **central purpose** of the activity, not a keyword: the
#: distinctions below are exactly the ones a single keyword gets wrong.
TAXONOMY_DEFINITIONS: tuple[tuple[ChangeType, str], ...] = (
    (
        ChangeType.MAINTENANCE,
        "Planned operational or maintenance work: installing a new system, "
        "service or component; deployment; health, integrity or load testing; "
        "a DR exercise or failover test; releasing a new application version. "
        "Deploying or releasing a new version of an application belongs here, "
        "not under upgrade.",
    ),
    (
        ChangeType.UPGRADE,
        "Upgrading or updating an existing server, platform, system or "
        "component: server updates, patches, operating-system upgrades, "
        "database or platform upgrades, component and firmware version "
        "upgrades.",
    ),
    (
        ChangeType.BACKUP_RESTORE,
        "Backup, restore, recovery from backup, or a snapshot taken "
        "specifically for backup or recovery. A DR or failover exercise stays "
        "under maintenance unless the core task is restoring backed-up data.",
    ),
    (
        ChangeType.MIGRATION,
        "Moving data, a system, a server, a service or a workload to another "
        "environment: data centre to data centre, region to region, cluster to "
        "cluster, environment to environment, platform to platform. Requires "
        "meaningful source-to-destination movement.",
    ),
    (
        ChangeType.DECOMMISSIONING,
        "Decommissioning or removal: deleting or removing an application, "
        "retiring a service, decommissioning a VM or resource, scrapping "
        "physical hardware, taking an old component out of service.",
    ),
    (
        ChangeType.CERTIFICATE_RENEWAL,
        "Certificate renewal, replacement or rotation as the primary purpose, "
        "including SSL/TLS and PKI expiry and replacement. This wins even when "
        "deployment or restart steps are part of the procedure.",
    ),
    (
        ChangeType.INCIDENT_REMEDIATION,
        "Remediating an existing fault, incident, outage or malfunction.",
    ),
)


def verify_taxonomy_matches_lookup() -> None:
    """Fail loudly if the enum and the seeded lookup rows disagree.

    They are two halves of one contract: the enum decides what may be written,
    the lookup table's foreign key decides what may be stored. A divergence
    would surface as a foreign-key violation mid-classification.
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
    "ALLOWED_CHANGE_TYPES",
    "DEFAULT_CHANGE_TYPE_VALUE",
    "TAXONOMY_DEFINITIONS",
    "ChangeType",
    "verify_taxonomy_matches_lookup",
]
