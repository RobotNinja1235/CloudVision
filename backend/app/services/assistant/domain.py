"""What the CloudVision world means, as data rather than as a paragraph.

This module is the **cognitive contract**: the durable knowledge a language
model needs in order to behave like an experienced CloudVision operator, stated
once, in a form that both code and prose can consume.

**Why it exists.** Everything the assistant knows about this domain used to be
implementation detail scattered across the modules that happened to need it -
the Hebrew word for an incident lived in the planner, the display noun for the
same dataset lived in the renderer, the clock it is read by lived in the query
builder, and the reason a WhatsApp message is not an activity lived in a prompt
string. None of it was addressable, none of it was testable as *knowledge*, and
the model was never told any of it. A model that has never heard of ServiceNow
cannot infer that ``sc_req_item`` is a request, that ``u_state`` 3 means
finished, or that "טיקטים" is the incident dataset while "תקלות" names the
problem dataset in the current UI. So it guessed, and a guess dressed in a real
citation is the failure this whole architecture exists to prevent.

**The rule that shapes it: teach meaning, query facts.** Nothing here is a row.
Nothing here goes stale when somebody opens a ticket. What an incident *is*, how
it differs from a problem, which timestamp "recent" means for it, which source
outranks which - those are true today and will be true after the next import.
How many incidents are open right now is not knowledge, it is data, and it is
answered by asking PostgreSQL. Baking the second into a prompt is how an
assistant comes to confidently describe a record that was closed last week.

**Derived, not restated.** Requirement of the design, not a nicety: every fact
here that already had a home keeps that home and is read from it. The state
ladders come from the model constants, the time axes from the query builder, the
number prefixes from the identifier parser, the phrase tables from the shared
vocabulary. What this module adds is the knowledge that had *no* home - meaning,
relationships, source authority, capability - and one place for the vocabulary
that was previously duplicated between the planner and the renderer.

**Provider-neutral.** Nothing below mentions a model, a vendor or a prompt
format. :func:`briefing` renders it as text because that is what a chat model
consumes today; the structures are the contract, and a different consumer -
tool-calling schemas, a fine-tuning corpus, a different serialization - reads
the same objects.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    SERVICE_TABLE,
    USER_GROUP_TABLE,
)
from app.services.assistant.identifiers import NUMBER_PREFIXES
from app.services.assistant.plans import GroupDimension, StructuredOperation, TimeAxis
from app.services.assistant.record_tables import state_ladder
from app.services.assistant.structured_queries import (
    default_axis,
    supports_axis,
    supports_dimension,
    supports_lifecycle,
)
from app.services.search.builders import WHATSAPP_PROJECTION_TABLE
from app.services.search.knowledge_builders import (
    CUSTOMER_SYSTEM_TABLE,
    CUSTOMER_TABLE,
    GENERAL_KNOWLEDGE_TABLE,
    SERVICE_PROFILE_TABLE,
)


class Authority(StrEnum):
    """How strongly CloudVision stands behind a fact.

    The order is the whole point: **a weaker source may never answer a question
    a stronger one can answer.** A retrieved paragraph that reads like a status
    update does not get to contradict the state column, and the model's own
    knowledge of how ServiceNow usually works does not get to fill a field the
    mirror left empty.
    """

    #: A row in the mirror or the catalogue. PostgreSQL computed it; it is true
    #: as of the last import and nothing in the answer may contradict it.
    STRUCTURED = "structured"
    #: A link CloudVision established and stored between two records - a
    #: WhatsApp message claimed by an incident, a change owned by a service.
    #: Weaker than the row, stronger than similarity, because something
    #: deterministic decided it.
    CORRELATED = "correlated"
    #: Text that ranked close to the question. Useful for "why" and "what did
    #: people say"; never evidence that a record exists or what state it is in.
    SEMANTIC = "semantic"
    #: The model's own reasoning. May connect and summarise what it was given.
    #: May never become a fact the answer asserts.
    INFERENCE = "inference"


#: Strongest first. Consumers compare positions rather than hard-coding pairs.
AUTHORITY_ORDER: tuple[Authority, ...] = (
    Authority.STRUCTURED,
    Authority.CORRELATED,
    Authority.SEMANTIC,
    Authority.INFERENCE,
)

#: What each authority level is called when a reader is told which one an answer
#: stood on.
AUTHORITY_LABELS: dict[Authority, str] = {
    Authority.STRUCTURED: "עובדה מובנית מהמסד",
    Authority.CORRELATED: "קשר מאומת בין רשומות",
    Authority.SEMANTIC: "הקשר טקסטואלי שאוחזר",
    Authority.INFERENCE: "הסקה של המודל",
}


class Corpus(StrEnum):
    """Where a class of fact physically lives."""

    MIRROR = "servicenow_mirror"
    CATALOGUE = "service_catalogue"
    GROUPS = "assignment_groups"
    WHATSAPP = "whatsapp_projection"
    COMPANY_KNOWLEDGE = "company_knowledge"
    GENERAL_KNOWLEDGE = "general_knowledge"


CORPUS_AUTHORITY: dict[Corpus, Authority] = {
    Corpus.MIRROR: Authority.STRUCTURED,
    Corpus.CATALOGUE: Authority.STRUCTURED,
    Corpus.GROUPS: Authority.STRUCTURED,
    Corpus.WHATSAPP: Authority.SEMANTIC,
    Corpus.COMPANY_KNOWLEDGE: Authority.SEMANTIC,
    Corpus.GENERAL_KNOWLEDGE: Authority.SEMANTIC,
}

CORPUS_LABELS: dict[Corpus, str] = {
    Corpus.MIRROR: "מראה ServiceNow",
    Corpus.CATALOGUE: "קטלוג השירותים",
    Corpus.GROUPS: "קבוצות שיוך",
    Corpus.WHATSAPP: "היסטוריית וואטסאפ",
    Corpus.COMPANY_KNOWLEDGE: "ידע ארגוני",
    Corpus.GENERAL_KNOWLEDGE: "ידע כללי",
}


@dataclass(frozen=True)
class DomainField:
    """One field, and what it *means* - which is not what it is called.

    ``db_actual_start_date`` is a column name. "When the activity actually
    began, as opposed to when it was scheduled to" is the fact a model needs in
    order to answer "which changes ran last week" differently from "which
    changes were scheduled for last week". Nothing infers the second from the
    first.
    """

    name: str
    label: str
    meaning: str


@dataclass(frozen=True)
class Relationship:
    """How two entities connect, and how much that connection is worth.

    ``authority`` is the field that matters. A change belongs to a service
    because a column says so; a WhatsApp conversation relates to an incident
    because a correlation step linked them; a knowledge page relates to a
    service because it ranked closely. Presenting the third with the confidence
    of the first is the mistake this field exists to prevent.
    """

    to: str
    via: str
    authority: Authority
    note: str


@dataclass(frozen=True)
class Entity:
    """One first-class thing in the CloudVision world.

    The vocabulary lists are the *whole* recognised surface for this entity: the
    planner routes a question by them and the renderer names the answer by them,
    so a word missing here is a word the product does not understand and a word
    added here is understood everywhere at once.
    """

    key: str
    noun: str
    singular: str
    meaning: str
    corpus: Corpus
    hebrew: tuple[str, ...] = ()
    english: tuple[str, ...] = ()
    #: The physical table, when this entity is one CloudVision queries. ``None``
    #: for entities that exist only as retrievable documents.
    table: str | None = None
    number_prefix: str | None = None
    identity: tuple[str, ...] = ()
    fields: tuple[DomainField, ...] = ()
    relationships: tuple[Relationship, ...] = ()
    #: Entities a reader - or a model - is likely to conflate with this one, and
    #: must not. Names the confusion rather than hoping it does not happen.
    distinct_from: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def authority(self) -> Authority:
        return CORPUS_AUTHORITY[self.corpus]

    @property
    def is_queryable(self) -> bool:
        """Whether a structured question may be asked about this entity."""
        return self.table is not None and self.table in _STRUCTURED_TABLES

    @property
    def default_time_axis(self) -> TimeAxis | None:
        """The clock "recent" means for this entity, read from the executor."""
        if not self.is_queryable:
            return None
        assert self.table is not None
        return default_axis(self.table)

    @property
    def time_axes(self) -> tuple[TimeAxis, ...]:
        if not self.is_queryable:
            return ()
        assert self.table is not None
        return tuple(axis for axis in TimeAxis if supports_axis(self.table, axis))

    @property
    def dimensions(self) -> tuple[GroupDimension, ...]:
        if not self.is_queryable:
            return ()
        assert self.table is not None
        return tuple(
            dimension for dimension in GroupDimension if supports_dimension(self.table, dimension)
        )

    @property
    def states(self) -> dict[int, str]:
        """This entity's own state ladder, in Hebrew. Empty when the table has none."""
        return state_ladder(self.key)

    @property
    def has_lifecycle(self) -> bool:
        """Whether "open" and "closed" have an authoritative answer here."""
        return self.is_queryable and supports_lifecycle(str(self.table))


#: The tables a structured question may be asked about. Imported lazily as a
#: plain set rather than from ``plans`` to keep this module free of the planning
#: vocabulary it is supposed to explain.
_STRUCTURED_TABLES: frozenset[str] = frozenset(
    {CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE}
)

# State ladders are not kept here: a change's is a contract in code, and the others come from
# the registry for the live profile (``servicenow.vocabulary.state_ladder``) - the company's
# problem ladder has 101 and 102 sharing "בתחקור", and a request has six states since the owner
# confirmed them.

#: Number prefix per table, inverted from the identifier parser so the two
#: cannot disagree about what a ``CHG`` is.
_PREFIX_BY_TABLE: dict[str, str] = {table: prefix for prefix, table in NUMBER_PREFIXES.items()}


_ENTITY_LIST: tuple[Entity, ...] = (
    Entity(
        key=CHANGE_TABLE,
        table=CHANGE_TABLE,
        noun="פעילויות",
        singular="פעילות",
        meaning=(
            "פעילות תשתית מתוכננת שמבוצעת על הענן - שדרוג, מיגרציה, תחזוקה, גריטה. "
            "לפעילות יש חלון מתוכנן ולרוב גם חלון ביצוע בפועל."
        ),
        corpus=Corpus.MIRROR,
        # "שינוי" ו"שינויים" נשארים כאן כמילים שהמשתמש עשוי להקליד - הם מזוהים בקלט
        # ואף פעם לא נכתבים בפלט. השם של Change במוצר הוא "פעילות".
        hebrew=("פעילות", "פעילויות", "שינוי", "שינויים"),
        english=("change", "changes"),
        number_prefix=_PREFIX_BY_TABLE.get(CHANGE_TABLE),
        identity=("number", "sys_id"),
        fields=(
            DomainField("number", "מספר רשומה", "המזהה שאדם מקליד, למשל CHG0030078."),
            DomainField("short_description", "תיאור קצר", "מה הפעילות עושה, בשורה אחת."),
            DomainField(
                "u_state",
                "סטטוס",
                "סולם ששת המצבים של המופע. זהו עמוד הסטטוס של פעילות - לא state המובנה.",
            ),
            DomainField("assignment_group", "צוות מבצע", "שם הצוות, לא מזהה."),
            DomainField("business_service", "שירות", "שם השירות המושפע, לא מזהה."),
            DomainField("start_date", "התחלה מתוכננת", "מתי הפעילות אמורה הייתה להתחיל."),
            DomainField("end_date", "סיום מתוכנן", "מתי הפעילות אמורה הייתה להסתיים."),
            DomainField(
                "db_actual_start_date",
                "התחלה בפועל",
                "מתי הפעילות באמת התחילה. ריק כל עוד לא בוצעה - ולכן 'מתי קרה' נקבע לפי "
                "התחלה בפועל, ובהיעדרה לפי ההתחלה המתוכננת. היא נחשבת רק לפעילות שהתחילה: "
                "בביצוע או הסתיימה. פעילות שממתינה לאישור או לביצוע, או שבוטלה, ממוקמת לפי "
                "התכנון גם אם בשדה יש ערך (ChangeForge מעתיק אליו את ההתחלה המתוכננת), "
                "ובטבלה ובתשובה ההתחלה בפועל שלה ריקה.",
            ),
            DomainField(
                "db_actual_end_date",
                "סיום בפועל",
                "מתי הפעילות באמת הסתיימה. כמו ההתחלה בפועל: רק לפעילות שהתחילה.",
            ),
            DomainField(
                "db_change_type",
                "מהות הפעילות",
                "סיווג של CloudVision לפי טקסונומיה קבועה (תחזוקה, שדרוג, גיבוי ושחזור, "
                "מיגרציה, גריטה, חידוש תעודות, טיפול בתקלה). אינו שדה מקור, ואינו 'סוג "
                "הפעילות' של ServiceNow (u_type).",
            ),
        ),
        relationships=(
            Relationship(
                to=SERVICE_TABLE,
                via="business_service",
                authority=Authority.STRUCTURED,
                note="השם המוצג של השירות נשמר בעמודה עצמה.",
            ),
            Relationship(
                to=USER_GROUP_TABLE,
                via="assignment_group",
                authority=Authority.STRUCTURED,
                note="שם הצוות נשמר בעמודה עצמה.",
            ),
        ),
        distinct_from=(INCIDENT_TABLE, WHATSAPP_PROJECTION_TABLE),
        notes=(
            "פעילות היא עבודה יזומה ומתוכננת. תקלה היא אירוע שקרה. אלה שני מאגרים נפרדים.",
            "הודעת וואטסאפ אינה מקור לגילוי פעילויות. פעילות קיימת רק אם יש לה רשומה.",
        ),
    ),
    Entity(
        key=INCIDENT_TABLE,
        table=INCIDENT_TABLE,
        noun="טיקטים",
        singular="טיקט",
        meaning=(
            "פנייה תפעולית שנפתחה על תקלה או שיבוש בשירות. זהו מאגר הטיקטים - "
            "המאגר הגדול מבין הארבעה. במסכי CloudVision הוא נקרא טיקטים."
        ),
        corpus=Corpus.MIRROR,
        hebrew=("טיקט", "טיקטים", "פנייה", "פניות"),
        english=("ticket", "tickets", "incident", "incidents"),
        number_prefix=_PREFIX_BY_TABLE.get(INCIDENT_TABLE),
        identity=("number", "sys_id"),
        fields=(
            DomainField("number", "מספר רשומה", "המזהה שאדם מקליד, למשל INC0010170."),
            DomainField("short_description", "תיאור קצר", "מה דווח, בשורה אחת."),
            DomainField("state", "סטטוס", "סולם המצבים המובנה של טיקטים: 1-8."),
            DomainField("priority", "עדיפות", "מספר גולמי. אינו מתורגם לשם חומרה."),
            DomainField("assignment_group", "צוות מטפל", "מזהה קבוצה, לא שם."),
            DomainField("business_service", "שירות", "מזהה שירות, לא שם."),
            DomainField(
                "opened_at",
                "נפתחה",
                "מתי הטיקט נפתח. זהו השעון של 'לאחרונה' לטיקטים - ולא sys_created_on, "
                "שהוא מתי השורה נוצרה ב-ServiceNow ונבדל ממנו בכמחצית הרשומות.",
            ),
            DomainField("resolved_at", "נפתרה", "מתי הטיפול הסתיים."),
            DomainField(
                "u_project_name",
                "פרויקט",
                "שם הפרויקט שהטיקט שייך לו. עמודה בטבלת הטיקטים; ריק אם אין.",
            ),
            DomainField("company", "לקוח", "מזהה לקוח. ל-CloudVision אין קטלוג לקוחות מקומי."),
        ),
        relationships=(
            Relationship(
                to=SERVICE_TABLE,
                via="business_service",
                authority=Authority.STRUCTURED,
                note="נשמר כמזהה, ולכן דורש פענוח מול הקטלוג.",
            ),
            Relationship(
                to=USER_GROUP_TABLE,
                via="assignment_group",
                authority=Authority.STRUCTURED,
                note="נשמר כמזהה קבוצה.",
            ),
            Relationship(
                to=WHATSAPP_PROJECTION_TABLE,
                via="message_record_links",
                authority=Authority.CORRELATED,
                note="שיחה שקושרה לתקלה יכולה להסביר אותה. היא אינה מחליפה את הרשומה.",
            ),
        ),
        distinct_from=(PROBLEM_TABLE, CHANGE_TABLE),
        notes=(
            "'טיקט' הוא רשומת Incident. 'תקלה' ו'בעיה' הן רשומות Problem במסכי CloudVision.",
            "הרשומה עונה על מה, מתי, מה הסטטוס. ההקשר הטקסטואלי עשוי לענות על למה.",
        ),
    ),
    Entity(
        key=PROBLEM_TABLE,
        table=PROBLEM_TABLE,
        noun="תקלות",
        singular="תקלה",
        meaning=(
            "תקלת יסוד שנפתחה לניתוח שורש - הסיבה שמאחורי טיקטים, ולא הפנייה עצמה. "
            "מאגר נפרד, סולם מצבים נפרד, ומחזור חיים ארוך יותר."
        ),
        corpus=Corpus.MIRROR,
        hebrew=("תקלה", "תקלות", "בעיה", "בעיות"),
        english=("problem", "problems"),
        number_prefix=_PREFIX_BY_TABLE.get(PROBLEM_TABLE),
        identity=("number", "sys_id"),
        fields=(
            DomainField("number", "מספר רשומה", "המזהה שאדם מקליד, למשל PRB0040001."),
            DomainField("short_description", "תיאור קצר", "מה הבעיה, בשורה אחת."),
            DomainField(
                "state",
                "סטטוס",
                "סולם מצבים משלה, 101-107. אותו מספר אינו אותו מצב כמו בטיקטים.",
            ),
            DomainField("opened_at", "נפתחה", "השעון של 'לאחרונה' לבעיות."),
            DomainField("resolved_at", "נפתרה", "מתי הניתוח הסתיים."),
            DomainField("cause_notes", "סיבת שורש", "מה נמצא כגורם."),
        ),
        relationships=(
            Relationship(
                to=SERVICE_TABLE,
                via="business_service",
                authority=Authority.STRUCTURED,
                note="נשמר כמזהה.",
            ),
            Relationship(
                to=USER_GROUP_TABLE,
                via="assignment_group",
                authority=Authority.STRUCTURED,
                note="נשמר כמזהה קבוצה.",
            ),
        ),
        distinct_from=(INCIDENT_TABLE,),
        notes=(
            "תקלה/בעיה היא Problem במסכי CloudVision; טיקט הוא Incident.",
            "העמודה active היא הקובעת לפתוח/סגור, ולא state - השתיים חלוקות בפועל.",
        ),
    ),
    Entity(
        key=REQUEST_ITEM_TABLE,
        table=REQUEST_ITEM_TABLE,
        noun="בקשות",
        singular="בקשה",
        meaning="פריט שהתבקש מקטלוג השירותים - הקצאה, הרשאה, משאב.",
        corpus=Corpus.MIRROR,
        hebrew=("בקשה", "בקשות", "בקשת", "ביקש"),
        english=("request", "requests", "requested"),
        number_prefix=_PREFIX_BY_TABLE.get(REQUEST_ITEM_TABLE),
        identity=("number", "sys_id"),
        fields=(
            DomainField("number", "מספר רשומה", "המזהה שאדם מקליד, למשל RITM0010001."),
            DomainField("short_description", "תיאור קצר", "מה התבקש."),
            DomainField(
                "state",
                "סטטוס",
                "סולם ששת המצבים של בקשה (נפתחה, בטיפול, נסגרה, ממתינה לפונה, ושניים שאינם "
                "מוצגים: נסגרה לא הושלמה ובהמתנה). המילים הן של הדשבורדים; מצב שאינו ברשימה "
                "נשאר כמספר ואינו מנוחש למילה.",
            ),
            DomainField(
                "u_project_name",
                "פרויקט",
                "שם הפרויקט שהבקשה שייכת לו. עמודה בטבלת הבקשות; ריק אם אין.",
            ),
            DomainField(
                "business_service",
                "שירות",
                "מזהה השירות שהבקשה מבקשת. בטבלה מוצג השם. העמודה נוספה ב-2026-10-22 וריקה "
                "בבקשה שלא נקראה מחדש מאז - ריק כאן אינו 'אין שירות'.",
            ),
            DomainField("opened_at", "נפתחה", "השעון של 'לאחרונה' לבקשות."),
            DomainField("priority", "עדיפות", "מספר גולמי."),
            DomainField("company", "לקוח", "מזהה לקוח."),
        ),
        relationships=(
            Relationship(
                to=USER_GROUP_TABLE,
                via="assignment_group",
                authority=Authority.STRUCTURED,
                note="נשמר כמזהה קבוצה.",
            ),
        ),
        distinct_from=(INCIDENT_TABLE,),
        notes=(
            "שם הבקשה הוא שם פריט הקטלוג, ולכן הוא זהה בכל הבקשות של אותו פריט.",
            "שירות של בקשה מוצג בטבלה, אך אי אפשר עדיין לסנן בקשות לפיו: העמודה חדשה וריקה "
            "בבקשות שלא נקראו מחדש.",
            "פתוח וסגור עובדים כאן דרך active.",
        ),
    ),
    Entity(
        key=SERVICE_TABLE,
        table=SERVICE_TABLE,
        noun="שירותים",
        singular="שירות",
        meaning=(
            "שירות ענן שהחברה מספקת - PostgreSQL, OpenShift, MongoDB, SSO. "
            "קטלוג מקומי אמיתי: שם, מספר, תיאור, סטטוס תפעולי וצוות אחראי."
        ),
        corpus=Corpus.CATALOGUE,
        hebrew=("שירות", "שירותים"),
        english=("service", "services"),
        identity=("number", "sys_id", "name"),
        fields=(
            DomainField("name", "שם", "שם השירות כפי שהוא מוצג, למשל MongoDB."),
            DomainField("number", "מספר בקטלוג", "מזהה הקטלוג, למשל BSN0001058."),
            DomainField("short_description", "תיאור", "מה השירות. במופע הזה בעברית."),
            DomainField(
                "operational_status",
                "סטטוס תפעולי",
                "מחזור החיים של פריט תצורה. אינו אותו דבר כמו סטטוס של רשומה תפעולית.",
            ),
            DomainField("assignment_group", "צוות אחראי", "שם הצוות שמחזיק את השירות."),
        ),
        relationships=(
            Relationship(
                to=USER_GROUP_TABLE,
                via="assignment_group",
                authority=Authority.STRUCTURED,
                note="בעלות על השירות, כשם.",
            ),
            Relationship(
                to=SERVICE_PROFILE_TABLE,
                via="sys_id",
                authority=Authority.SEMANTIC,
                note="פרופיל ידע ארגוני שנכתב על השירות, אם קיים.",
            ),
        ),
        notes=(
            "שאלה על שירות היא חיפוש בקטלוג, לא חיפוש סמנטי של המילה.",
            "המראה אינה אחידה: פעילות שומרת את שם השירות, תקלה שומרת את המזהה שלו.",
            "אם הרשומה דלה - אמור רק את מה שידוע. אל תשלים מידע כללי על הטכנולוגיה.",
        ),
    ),
    Entity(
        key=USER_GROUP_TABLE,
        table=USER_GROUP_TABLE,
        noun="צוותים",
        singular="צוות",
        meaning="קבוצת שיוך - הצוות שמטפל ברשומה או מחזיק שירות.",
        corpus=Corpus.GROUPS,
        hebrew=("צוות", "צוותים", "קבוצה"),
        english=("team", "teams", "group", "assignment group"),
        identity=("sys_id", "name"),
        fields=(DomainField("name", "שם הצוות", "שם הקבוצה כפי שהמופע מציג אותו."),),
        notes=(
            "המראה אינה אחידה: פעילות שומרת את שם הצוות, ושלושת האחרים את המזהה שלו.",
            "שם אחד יכול להיות גם צוות וגם שירות. המילה שלפניו קובעת.",
        ),
    ),
    Entity(
        key=WHATSAPP_PROJECTION_TABLE,
        table=WHATSAPP_PROJECTION_TABLE,
        noun="שיחות",
        singular="שיחה",
        meaning=("שיחה תפעולית שהתנהלה בין אנשים והוטמעה מייצוא וואטסאפ. הקשר, לא רשומה תפעולית."),
        corpus=Corpus.WHATSAPP,
        hebrew=("שיחה", "שיחות", "וואטסאפ"),
        english=("conversation", "whatsapp", "chat"),
        identity=("start_source_key",),
        relationships=(
            Relationship(
                to=INCIDENT_TABLE,
                via="message_record_links",
                authority=Authority.CORRELATED,
                note="קישור שנשמר, ולכן מותר להשתמש בו כהעשרה של תקלה קיימת.",
            ),
        ),
        distinct_from=(CHANGE_TABLE, INCIDENT_TABLE),
        notes=(
            "לעולם לא מקור לגילוי פעילות, תקלה או בקשה.",
            "יכולה לענות על 'למה' ו'מה אמרו'. אינה יכולה לענות על 'מה קיים' או 'מה הסטטוס'.",
        ),
    ),
    Entity(
        key=SERVICE_PROFILE_TABLE,
        noun="פרופילי שירות",
        singular="פרופיל שירות",
        meaning="מסמך ידע ארגוני שמתאר שירות של החברה - מי מחזיק אותו, במה הוא תלוי.",
        corpus=Corpus.COMPANY_KNOWLEDGE,
        hebrew=("פרופיל שירות",),
        english=("service profile",),
        notes=("ידע של החברה על הענן שלה. גובר על ידע כללי בכל סתירה.",),
    ),
    Entity(
        key=CUSTOMER_TABLE,
        noun="לקוחות",
        singular="לקוח",
        meaning="מסמך ידע ארגוני על לקוח.",
        corpus=Corpus.COMPANY_KNOWLEDGE,
        hebrew=("לקוח", "לקוחות"),
        english=("customer", "customers", "company"),
        notes=(
            "אין ל-CloudVision קטלוג לקוחות מובנה לפענוח שם לקוח למזהה, "
            "ולכן סינון לפי שם לקוח אינו נתמך.",
        ),
    ),
    Entity(
        key=CUSTOMER_SYSTEM_TABLE,
        noun="מערכות לקוח",
        singular="מערכת לקוח",
        meaning="מסמך ידע ארגוני על מערכת של לקוח והשירותים שהיא צורכת.",
        corpus=Corpus.COMPANY_KNOWLEDGE,
        hebrew=("מערכת לקוח", "מערכות לקוח"),
        english=("customer system",),
    ),
    Entity(
        key=GENERAL_KNOWLEDGE_TABLE,
        noun="מסמכי ידע",
        singular="מסמך ידע",
        meaning="הסבר כללי על טכנולוגיה. אינו מתאר את הענן של החברה.",
        corpus=Corpus.GENERAL_KNOWLEDGE,
        hebrew=("ידע כללי",),
        english=("reference", "general knowledge"),
        notes=("בכל סתירה מול ראיה של החברה - ראיית החברה גוברת.",),
    ),
)

#: Hebrew words a user may still type for a dataset, that the product no longer says.
#: Matched on input and never written on output.
RETIRED_HEBREW_NAMES: frozenset[str] = frozenset({"שינוי", "שינויים"})

ENTITIES: dict[str, Entity] = {entity.key: entity for entity in _ENTITY_LIST}

#: Entities a structured question may be asked about, in the order a reader
#: meets them.
QUERYABLE: tuple[Entity, ...] = tuple(entity for entity in _ENTITY_LIST if entity.is_queryable)

#: Every word that names a dataset, per table. **The single source** - the
#: planner routes by it and the renderer names answers by it, so the two cannot
#: drift into calling the same dataset different things.
ENTITY_WORDS: dict[str, tuple[str, ...]] = {
    entity.table: entity.hebrew + entity.english for entity in _ENTITY_LIST if entity.is_queryable
}

#: The display noun per table, for the same reason.
ENTITY_NOUNS: dict[str, str] = {
    entity.table: entity.noun for entity in _ENTITY_LIST if entity.table is not None
}

#: The singular, for the places that name one record rather than a population.
#: Derived rather than inflected: "פעילויות" with its ending removed is "פעילוי",
#: which is a different word and not one anybody would write.
ENTITY_SINGULARS: dict[str, str] = {
    entity.table: entity.singular for entity in _ENTITY_LIST if entity.table is not None
}


@dataclass(frozen=True)
class Capability:
    """Something CloudVision can actually do, named so the model knows it can.

    The failure this addresses is specific and was observed: asked "מהו שירות
    MongoDB", the assistant answered that it had no access to service
    information while MongoDB sat in the catalogue under BSN0001058. A model
    cannot use a capability nobody told it about, and it will not invent the
    idea that a service lookup exists.

    Every entry is bounded by what the backend supports, per entity, read from
    the executor's own capability checks - so this list cannot promise a filter
    a table does not carry.
    """

    key: str
    description: str
    entities: tuple[str, ...]
    operation: StructuredOperation | None = None


def _entities_supporting(dimension: GroupDimension) -> tuple[str, ...]:
    return tuple(entity.key for entity in QUERYABLE if dimension in entity.dimensions)


CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        key="lookup_record",
        description="לאתר רשומה לפי מספר (CHG/INC/PRB/RITM) ולהציג את פרטיה",
        entities=tuple(entity.key for entity in QUERYABLE if entity.number_prefix),
        operation=StructuredOperation.RECORD_LOOKUP,
    ),
    Capability(
        key="lookup_service",
        description="לאתר שירות בקטלוג לפי שם, קיצור או מספר קטלוג",
        entities=(SERVICE_TABLE,),
    ),
    Capability(
        key="catalogue_services",
        description="לספור את השירותים שבקטלוג או להציג אותם, גם לפי הצוות שמחזיק אותם",
        entities=(SERVICE_TABLE,),
    ),
    Capability(
        key="count",
        description="לספור רשומות תחת כל סינון נתמך",
        entities=tuple(entity.key for entity in QUERYABLE),
        operation=StructuredOperation.COUNT_RECORDS,
    ),
    Capability(
        key="list",
        description="להציג רשומות - עשר בכל עמוד, מהחדשה לישנה, עם דפדוף בטבלה",
        entities=tuple(entity.key for entity in QUERYABLE),
        operation=StructuredOperation.LIST_RECORDS,
    ),
    Capability(
        key="search_by_name",
        description="לחפש רשומה לפי שמה: מתחילה ב…, נגמרת ב…, מכילה… או ששמה בדיוק",
        entities=tuple(entity.key for entity in QUERYABLE if entity.number_prefix),
        operation=StructuredOperation.LIST_RECORDS,
    ),
    Capability(
        key="group_count",
        description="להציג לפי סטטוס, צוות, שירות, לקוח, עדיפות או מהות הפעילות",
        entities=tuple(entity.key for entity in QUERYABLE if entity.dimensions),
        operation=StructuredOperation.GROUP_COUNT,
    ),
    Capability(
        key="average",
        description="לחשב ממוצע של משך ביצוע, עיכוב, אחוז חריגה ואחוז זמן שלא נוצל",
        entities=(CHANGE_TABLE,),
        operation=StructuredOperation.AVERAGE_FIELD,
    ),
    Capability(
        key="filter_team",
        description="לסנן לפי צוות",
        entities=_entities_supporting(GroupDimension.TEAM),
    ),
    Capability(
        key="filter_service",
        description="לסנן לפי שירות",
        entities=_entities_supporting(GroupDimension.SERVICE),
    ),
    Capability(
        key="filter_state",
        description="לסנן לפי מצב מפורש מתוך סולם המצבים של אותו מאגר",
        entities=tuple(entity.key for entity in QUERYABLE if entity.states),
    ),
    Capability(
        key="filter_lifecycle",
        description="לסנן לפי פתוח או סגור",
        entities=tuple(entity.key for entity in QUERYABLE if entity.has_lifecycle),
    ),
    Capability(
        key="filter_time",
        description="לסנן ולמיין לפי טווח זמן, על ציר הזמן הנכון לאותו מאגר",
        entities=tuple(entity.key for entity in QUERYABLE),
    ),
    # **No `explain_with_context` entry.**
    #
    # It was advertised and is not implemented: retrieval ranks WhatsApp
    # documents by similarity, and nothing traverses the stored
    # ``message_record_links`` correlation to find the conversations a *given*
    # incident actually claimed. Telling the model it can do that is worse than
    # telling it nothing - it is the one kind of error this catalogue exists to
    # prevent, a promise the backend cannot keep.
    #
    # The relationship stays documented on the Incident entity at
    # :class:`Authority.CORRELATED`, so the traversal has a place to be added.
)


#: What the model is told about this product before anything else.
#:
#: Deliberately short. It is sent on every turn, so every line has to earn its
#: tokens; what belongs here is what is true of *every* question, and what
#: belongs in :func:`briefing` is what is true of this one. A prompt that
#: carries the whole incident state dictionary into a service lookup competes
#: with the evidence for the model's attention and pays for the privilege.
CORE_CONTRACT = """\
CloudVision היא מערכת בינה תפעולית. היא מחזיקה מראה מובנית של ServiceNow
(פעילויות, טיקטים, תקלות, בקשות), קטלוג שירותים, קבוצות שיוך, היסטוריית וואטסאפ
תפעולית, ידע ארגוני וידע טכני כללי מסומן בנפרד. אתה העוזר שלה ועונה מתוך מקורות
אלה לפי סוג השאלה; ידע טכני כללי אינו הוכחה לפריסת שירות בארגון.

סדר מקורות - חזק גובר על חלש, תמיד:
1. עובדה מובנית מהמסד: שורה במראה או בקטלוג. היא נכונה, ואין לסתור אותה.
2. קשר מאומת בין רשומות: קישור ש-CloudVision שמר.
3. הקשר טקסטואלי שאוחזר: טקסט שדורג כקרוב לשאלה.
4. הסקה שלך: מותר לחבר ולסכם את מה שקיבלת, אסור להפוך את זה לעובדה.

לעולם אל תענה ממקור חלש על שאלה שמקור חזק כבר ענה עליה.

מונחים: רשומת Change נקראת "פעילות" (ברבים "פעילויות") - אף פעם לא "שינוי" או
"שינויים". Incident הוא "טיקט", Problem הוא "תקלה" או "בעיה", Request item הוא "בקשה".
שמות טכניים, מספרי רשומות (CHG, INC, PRB, RITM) ושמות עמודות נשארים כפי שהם."""


def entity_card(key: str, *, include_fields: bool = True, include_states: bool = False) -> str:
    """One entity, as the few lines a model needs to reason about it.

    ``include_states`` is off by default because the ladder is long and is only
    relevant when the question is about a state. Same reasoning for the field
    list: a count does not need to know what ``db_actual_end_date`` means.
    """
    entity = ENTITIES[key]
    lines = [f"## {entity.singular} ({entity.key})", entity.meaning]

    vocabulary = ", ".join(
        word for word in (*entity.hebrew, *entity.english) if word not in RETIRED_HEBREW_NAMES
    )
    if vocabulary:
        lines.append(f"נקרא גם: {vocabulary}")

    lines.append(
        f"מקור: {CORPUS_LABELS[entity.corpus]} · רמת סמכות: {AUTHORITY_LABELS[entity.authority]}"
    )

    if entity.number_prefix:
        lines.append(f"מספר רשומה מתחיל ב-{entity.number_prefix}.")

    axis = entity.default_time_axis
    if axis is not None:
        lines.append(f"'לאחרונה' כאן נמדד לפי: {_AXIS_MEANING[axis]}")

    if include_fields and entity.fields:
        lines.append("שדות:")
        lines.extend(f"- {field.label} ({field.name}): {field.meaning}" for field in entity.fields)

    if include_states and entity.states:
        ladder = ", ".join(f"{code}={label}" for code, label in sorted(entity.states.items()))
        lines.append(f"סולם מצבים (שלו בלבד): {ladder}")
    elif include_states and entity.is_queryable:
        lines.append("סולם המצבים של המאגר הזה לא אומת, ולכן מצב מפורש אינו נתמך כאן.")

    if entity.has_lifecycle:
        lines.append("פתוח/סגור נתמך.")

    for relationship in entity.relationships:
        target = ENTITIES.get(relationship.to)
        name = target.singular if target else relationship.to
        lines.append(
            f"קשור ל{name} דרך {relationship.via} "
            f"[{AUTHORITY_LABELS[relationship.authority]}]: {relationship.note}"
        )

    if entity.distinct_from:
        names = ", ".join(
            ENTITIES[other].singular for other in entity.distinct_from if other in ENTITIES
        )
        lines.append(f"אין לבלבל עם: {names}.")

    lines.extend(entity.notes)
    return "\n".join(lines)


#: What each time axis means, in words rather than in column names.
_AXIS_MEANING: dict[TimeAxis, str] = {
    TimeAxis.CREATED: "מתי הרשומה נפתחה",
    TimeAxis.UPDATED: "מתי הרשומה עודכנה לאחרונה",
    TimeAxis.PLANNED_START: "מתי היה מתוכנן להתחיל",
    TimeAxis.ACTUAL_START: "מתי התחיל בפועל",
    TimeAxis.ACTIVITY_START: "מתי הפעילות התרחשה - התחלה בפועל, ובהיעדרה ההתחלה המתוכננת",
    TimeAxis.OVERLAP: "מה היה פעיל במהלך הטווח - גם מה שהתחיל לפניו והמשיך לתוכו",
}


def capability_lines(keys: Sequence[str] | None = None) -> list[str]:
    """What CloudVision can do, optionally narrowed to the entities in play."""
    wanted = set(keys) if keys else None
    lines: list[str] = []
    for capability in CAPABILITIES:
        if wanted is not None and not wanted.intersection(capability.entities):
            continue
        scope = ", ".join(ENTITIES[key].noun for key in capability.entities if key in ENTITIES)
        lines.append(f"- {capability.description} ({scope})")
    return lines


def briefing(
    keys: Sequence[str],
    *,
    include_states: bool = False,
    include_fields: bool = True,
    include_capabilities: bool = True,
) -> str:
    """The domain knowledge *this* question needs, and nothing else.

    Composed per turn rather than sent whole. The complete handbook is several
    thousand tokens; a service lookup needs one card of it, and the rest would
    push the actual evidence further from the model's attention while costing
    latency on every single turn.
    """
    sections = [
        entity_card(key, include_fields=include_fields, include_states=include_states)
        for key in keys
        if key in ENTITIES
    ]
    if include_capabilities:
        lines = capability_lines(keys)
        if lines:
            sections.append("## מה אפשר לעשות\n" + "\n".join(lines))
    return "\n\n".join(sections)


__all__ = [
    "AUTHORITY_LABELS",
    "AUTHORITY_ORDER",
    "CAPABILITIES",
    "CORE_CONTRACT",
    "CORPUS_AUTHORITY",
    "ENTITIES",
    "ENTITY_NOUNS",
    "ENTITY_SINGULARS",
    "ENTITY_WORDS",
    "QUERYABLE",
    "Authority",
    "Capability",
    "Corpus",
    "DomainField",
    "Entity",
    "Relationship",
    "briefing",
    "capability_lines",
    "entity_card",
]
