"""The closed vocabulary a model may choose from when it reads a problem.

**The nature of a problem** (``מהות התקלה``) - what kind of fault an operational problem is.
Thirteen values, one per problem, chosen from the problem's title and description alone. The
list is closed on purpose: a label outside it is rejected, never stored and never guessed at,
because a dashboard that counts "something the model said" is counting noise. ``אחר`` exists for
the problem that genuinely fits no other value; it is a category like the rest, and the model is
told to prefer a specific one. A problem the text is too thin to place at all is not forced into
any of them: it stays unclassified.

The stored value is the **key**, not the Hebrew label, so rewording a label never needs a data
migration. The labels, their order and their hints live here and nowhere else; the order is the
order the legend and the stacked bar draw them in. Changing the list - adding, removing or
re-meaning a value - is a change to :data:`TAXONOMY_VERSION`, which re-asks the model about every
problem; rewording a label or a hint that does not change what a value means is not.
"""

from __future__ import annotations

from dataclasses import dataclass

TASK_PROBLEM_NATURE = "problem_nature"

#: Moves whenever a value is added, removed or re-meant. Part of the classifier's version, so a
#: new contract re-asks the model and an unchanged one never does.
TAXONOMY_VERSION = 1


@dataclass(frozen=True)
class Label:
    """One allowed value: the stored key, the words people read, and what it covers."""

    key: str
    label: str
    #: What the value covers, written for the model. Not shown to people.
    hint: str


PROBLEM_NATURES: tuple[Label, ...] = (
    Label(
        "availability",
        "זמינות שירות",
        "השירות או רכיב מרכזי בו אינו זמין, קורס או מחזיר שגיאות כלליות "
        "(השבתה, Service Unavailable).",
    ),
    Label(
        "performance",
        "ביצועים ועומסים",
        "האטה, זמני תגובה ארוכים, עומס יתר, ניצול גבוה של CPU או זיכרון, חריגה ממכסות משאבים.",
    ),
    Label(
        "network",
        "רשת ותקשורת",
        "קישוריות, DNS, Load Balancer, Firewall, ניתוב, חביון, ניתוק רשת, תקלות באתרים מרוחקים.",
    ),
    Label(
        "storage",
        "אחסון וגיבוי",
        "Object Storage, Block Storage, דיסקים, מקום פנוי, גיבויים ושחזור, כשל בהעתקת נתונים.",
    ),
    Label(
        "database",
        "מסדי נתונים",
        "PostgreSQL, MongoDB, Redis, Oracle ודומיהם: חיבורים, שכפול, נעילות, שאילתות איטיות.",
    ),
    Label(
        "security",
        "אבטחת מידע",
        "פגיעות, תעודות שפגו, הצפנה, חשד לחדירה, הפרת מדיניות אבטחה.",
    ),
    Label(
        "identity",
        "הרשאות וזהויות",
        "SSO, LDAP, MFA, חשבונות משתמשים, הרשאות גישה, כשל באימות.",
    ),
    Label(
        "configuration",
        "קונפיגורציה ושינוי",
        "הגדרה שגויה, שינוי או שדרוג שגרם לתקלה, סטייה בין סביבות, פריסה כושלת.",
    ),
    Label(
        "containers",
        "תשתיות Kubernetes ו-Containers",
        "Kubernetes, OpenShift, Pods, צמתים, Container Registry, Scheduling של עומסי עבודה.",
    ),
    Label(
        "integration",
        "ממשקים ואינטגרציות",
        "API, API Gateway, Kafka, Webhooks, תקשורת בין מערכות, כשל בממשק מול גורם חיצוני.",
    ),
    Label(
        "monitoring",
        "ניטור והתראות",
        "Prometheus, Grafana, לוגים, דשבורדים, התראות שלא נשלחו או הצפת התראות.",
    ),
    Label(
        "application",
        "תקלות יישום",
        "באג או קריסה בקוד של יישום, תהליך Batch שנכשל, תלות או גרסה שבורה בתוך היישום עצמו.",
    ),
    Label(
        "other",
        "אחר",
        "רק כשהתקלה מתוארת בבירור ואינה מתאימה באופן סביר לאף אחד מהערכים האחרים.",
    ),
)

VOCABULARIES: dict[str, tuple[Label, ...]] = {TASK_PROBLEM_NATURE: PROBLEM_NATURES}


def keys_of(task: str) -> tuple[str, ...]:
    return tuple(label.key for label in VOCABULARIES[task])


def label_of(task: str, key: str) -> str | None:
    """The Hebrew words for a stored key, or None for a key outside the vocabulary."""
    for label in VOCABULARIES.get(task, ()):
        if label.key == key:
            return label.label
    return None


__all__ = [
    "PROBLEM_NATURES",
    "TASK_PROBLEM_NATURE",
    "TAXONOMY_VERSION",
    "VOCABULARIES",
    "Label",
    "keys_of",
    "label_of",
]
