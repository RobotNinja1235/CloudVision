"""The closed vocabulary a model may choose from when it reads a problem.

**The nature of a problem** (``מהות התקלה``) - the *cause* of an operational problem, in general
terms. Seven values (six causes and ``אחר``), each of at most two words, one per problem, chosen
from the problem's title and description alone. The owner narrowed it from twelve areas to the
main causes (2026-11-20): what a fault is *about* (the network, a database ...) is not what
*caused* it, and a dashboard that counts causes is the one that says what to fix.

The list is closed on purpose: a label outside it is rejected, never stored and never guessed at,
because a dashboard that counts "something the model said" is counting noise. ``אחר`` exists for
the problem whose cause is clear and fits no other value; it is a category like the rest, and the
model is told to prefer a specific one. A problem the text is too thin to place at all is not
forced into any of them: it stays unclassified.

**Kept in code, not in the database.** The database is disposable (it is rebuilt from the first
sync): the keys, the labels and the sentences that teach the model what each cause means live
here, so a new database classifies the same way the old one did, with no data to carry over.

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
#: ``2`` (2026-11-20): the twelve areas were replaced by seven causes.
TAXONOMY_VERSION = 2


@dataclass(frozen=True)
class Label:
    """One allowed value: the stored key, the words people read, and what it covers."""

    key: str
    label: str
    #: What the value covers, written for the model. Not shown to people.
    hint: str


PROBLEM_NATURES: tuple[Label, ...] = (
    Label(
        "configuration",
        "שגיאת תצורה",
        "הסיבה היא הגדרה שגויה או שינוי שבוצע לא נכון. זה כולל: קונפיגורציה, פרמטר או משתנה סביבה "
        "שגויים; שינוי, שדרוג, Patch או פריסה (Deployment) שנכשלו או שפגעו במשהו שעבד; טעות אנוש "
        "בביצוע פעולה; כלל Firewall, מדיניות או התראה שהוגדרו לא נכון; סטייה בין סביבות. אם הטקסט "
        "אומר שהתקלה התחילה אחרי שינוי, או שמשהו הוגדר לא נכון, זו הסיבה. לא לבחור כאן כשהקוד "
        "עצמו פגום (תקלת תוכנה) או כשהמשאבים אזלו (עומס משאבים).",
    ),
    Label(
        "software",
        "תקלת תוכנה",
        "הסיבה היא פגם בתוכנה עצמה. זה כולל: באג, קריסה או Exception בקוד של יישום או שירות; "
        "תהליך Batch או Job שנכשל בגלל הקוד; גרסה או תלות (ספרייה) שבורה; נזילת זיכרון; שגיאת "
        "לוגיקה; Deadlock או נעילה שנובעים מהקוד; באג במנוע של מסד נתונים או של תוכנת מערכת. "
        "לא לבחור כאן כשהתוכנה תקינה והבעיה בהגדרה שלה (שגיאת תצורה) או במשאבים שלא מספיקים לה "
        "(עומס משאבים).",
    ),
    Label(
        "resources",
        "עומס משאבים",
        "הסיבה היא שהמשאבים אינם מספיקים לעומס. זה כולל: ניצול גבוה או מלא של CPU, זיכרון או "
        "דיסק; מקום פנוי שאזל; חריגה ממכסות (Quota) או ממגבלות; עומס יתר או תעבורה חריגה; חוסר "
        "קיבולת; חיבורים שנגמרו (Connection Pool, Timeout בגלל עומס); תור שמתמלא; האטה וזמני "
        "תגובה ארוכים שנובעים מעומס. לא לבחור כאן כשההאטה נובעת מבאג בקוד (תקלת תוכנה) או מכשל "
        "חומרה או רשת (כשל תשתית).",
    ),
    Label(
        "infrastructure",
        "כשל תשתית",
        "הסיבה היא כשל ברכיב תשתית, פיזי או וירטואלי. זה כולל: שרת, צומת (Node) או מכונה "
        "וירטואלית שנפלו; דיסק או מערך אחסון פגומים; כשל חומרה; ניתוק או שיבוש ברשת (קישוריות, "
        "DNS, Load Balancer, ניתוב, Packet Loss, קישור בין אתרים); הפסקת חשמל או קירור; כשל "
        "באתר או ב-Data Center; כשל באשכול Kubernetes או OpenShift כתשתית; כשל בשכפול או "
        "בגיבוי של אחסון. לא לבחור כאן כשהרכיב תקין והוגדר לא נכון (שגיאת תצורה).",
    ),
    Label(
        "security",
        "אבטחה והרשאות",
        "הסיבה קשורה בהרשאות, בזהות או באבטחה. זה כולל: משתמש או שירות ללא הרשאה (Access "
        "Denied, 403); כשל אימות (SSO, LDAP, MFA, Token שפג); חשבון או סיסמה שננעלו או פגו; תעודה "
        "(Certificate) שפגה או לא תקפה; כשל בהצפנה או ב-TLS; חשד לחדירה או לפגיעות; הפרת מדיניות "
        "אבטחה; חסימה על ידי כלי אבטחה.",
    ),
    Label(
        "external",
        "גורם חיצוני",
        "הסיבה אצל צד אחר ומחוץ לשליטת הצוות. זה כולל: ספק חיצוני, ספק ענן או שירות של צד שלישי "
        "שלא עובד; מערכת של לקוח או של גוף אחר; ממשק או API חיצוני שמחזיר שגיאה או שהשתנה; תקלה "
        "אצל ספק תקשורת; שינוי שבוצע אצל הלקוח. כשהתקלה היא בין מערכות פנימיות של הארגון, לא "
        "לבחור כאן.",
    ),
    Label(
        "other",
        "אחר",
        "רק כשהסיבה מתוארת בבירור ואינה מתאימה באופן סביר לאף אחד מהערכים האחרים. טקסט קצר או "
        "מעורפל מדי לא נכנס לכאן: הוא נשאר בלי סיווג.",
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
