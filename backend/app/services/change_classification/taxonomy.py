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

#: Definitions handed to the model: what each type is, with examples and the line that separates it
#: from the type nearest to it. Written in Hebrew (the language the activities are written in) from
#: the owner's own definitions (2026-11-20) and kept **here, in code, not in the database**: the
#: database is disposable, and a database built from empty must classify the way the old one did.
#: The model picks the **central purpose** of the activity, not a keyword: the lines that say
#: "when it is X instead" are exactly the distinctions a single keyword gets wrong.
TAXONOMY_DEFINITIONS: tuple[tuple[ChangeType, str], ...] = (
    (
        ChangeType.MAINTENANCE,
        "התקנה של מערכת, שירות או רכיב חדש; בדיקות תקינות; שחרור עומסים וצוואר בקבוק; "
        "תרגיל DR או Failover; Deployment (פריסה של משהו שעדיין לא היה קיים). "
        "דוגמאות: התקנת שרת חדש, הקמת שירות או רכיב, בדיקת עומסים או תקינות, ניקוי לוגים ופינוי "
        "מקום, איזון עומסים, בדיקת Failover, פריסה ראשונה של יישום. "
        "כשהפעילות מעדכנת גרסה של דבר שכבר קיים, זה שדרוג ולא תחזוקה.",
    ),
    (
        ChangeType.UPGRADE,
        "עדכון של שרתים, התקנת Patch, שדרוג גרסה, או עדכון לגרסה חדשה של אפליקציה שכבר רצה. "
        "דוגמאות: Patch אבטחה, שדרוג מערכת הפעלה, שדרוג גרסה של מסד נתונים, Kubernetes או "
        "פלטפורמה, עדכון Firmware, העלאת גרסה חדשה של יישום קיים. "
        "כשהפעילות מתקינה משהו חדש שלא היה קיים, זו תחזוקה; כשהמטרה היא להעביר לסביבה אחרת, זו "
        "מיגרציה.",
    ),
    (
        ChangeType.BACKUP_RESTORE,
        "גיבוי של מידע במערכת, או שחזור של דבר אחרי שנמחק או אבד. "
        "דוגמאות: הפעלת גיבוי, שחזור מגיבוי, Snapshot שנלקח לצורך גיבוי או שחזור, בדיקת שחזור, "
        "החזרת קובץ או מסד נתונים שנמחקו. "
        "תרגיל DR או Failover נשאר תחזוקה, אלא אם המשימה המרכזית היא שחזור נתונים מגיבוי.",
    ),
    (
        ChangeType.MIGRATION,
        "העברה של מידע, מערכת או שרת לסביבה אחרת, כולל יצירת מסד נתונים חדש בין Data Centers, "
        "אזורים או מערכות. "
        "דוגמאות: העברת מכונה וירטואלית בין אתרים, העברת מסד נתונים לאשכול אחר, מעבר בין אזורי "
        "ענן, מעבר מפלטפורמה לפלטפורמה, העתקת סביבה לסביבה חדשה. "
        "חייבת להיות תנועה ממשית ממקור ליעד. העתקה לצורך גיבוי בלבד היא גיבוי ושחזור.",
    ),
    (
        ChangeType.DECOMMISSIONING,
        "מחיקה של דברים שאין בהם שימוש במערכת: מחיקה אפליקטיבית (אפליקציה, שירות, משאב או "
        "מכונה וירטואלית שאינם בשימוש), או גריטה ומחיקה של רכיב פיזי. "
        "דוגמאות: הוצאת שרת משימוש, מחיקת מכונה שאינה בשימוש, גריטת חומרה, סגירת שירות ישן, "
        "ניקוי רכיבים שיצאו מהשימוש. "
        "מחיקה שנעשית כחלק מתיקון תקלה היא טיפול בתקלה, ושחזור של משהו שנמחק הוא גיבוי ושחזור.",
    ),
    (
        ChangeType.CERTIFICATE_RENEWAL,
        "חידוש תעודות (Certificate או CA) שפגו או עומדות לפוג. "
        "דוגמאות: חידוש תעודת SSL או TLS, החלפת תעודת CA, רוטציה של תעודה, החלפת תעודה לפני פקיעה. "
        "זה גובר גם כשבנוהל יש צעדי פריסה או הפעלה מחדש.",
    ),
    (
        ChangeType.INCIDENT_REMEDIATION,
        "טיפול בתקלה, באירוע או בהשבתה קיימים: הפעילות הועלתה בגלל שקיימת תקלה. "
        "סימנים: התייחסות לתקלה או לאירוע (INC, PRB, תקלה, השבתה, כשל, קריסה), תיקון דחוף, "
        "מניעת הרחבה של פגיעה. "
        "פעילות שמזכירה תקלה רק כרקע, כשמטרתה שדרוג, תחזוקה או משהו אחר, שייכת לסוג האחר ולא לכאן.",
    ),
)

#: Rules for the choices where two types fit. Kept beside the definitions, so that what teaches the
#: model lives in one place.
DECISION_RULES: tuple[str, ...] = (
    "חידוש תעודות גובר על כל סוג אחר כשחידוש תעודה הוא מטרת הפעילות.",
    "דבר חדש שלא היה קיים הוא תחזוקה; עדכון גרסה של דבר שקיים הוא שדרוג.",
    "תנועה ממקור ליעד היא מיגרציה, גם אם בדרך מתבצע גם עדכון.",
    "מחיקה של משהו שאינו בשימוש היא גריטה; שחזור של משהו שנמחק הוא גיבוי ושחזור.",
    "טיפול בתקלה נבחר רק כשמטרת הפעילות היא לתקן תקלה או אירוע קיימים.",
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
    "DECISION_RULES",
    "DEFAULT_CHANGE_TYPE_VALUE",
    "TAXONOMY_DEFINITIONS",
    "ChangeType",
    "verify_taxonomy_matches_lookup",
]
