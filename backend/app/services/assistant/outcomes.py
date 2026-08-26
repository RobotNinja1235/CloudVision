"""Why a turn ended the way it did, as a value rather than a log line.

Several very different situations all end with "CloudVision did not give you a
grounded answer", and collapsing them is how a system starts lying politely:

``NO_EVIDENCE``
    Search ran against the current active generation and matched nothing. The
    question was understood; the data does not contain an answer.

``RETRIEVAL_UNAVAILABLE``
    Search could not run at all - no active generation, or one incompatible
    with the configured backend. This is **not** absence of evidence. Reporting
    it as such tells the user their data has nothing in it when the truth is
    that the index has not been built.

``PARTIAL``
    A hybrid turn where PostgreSQL answered and retrieval could not. The number
    is authoritative and the narrative half is missing, and the answer has to
    say which half is which rather than reading as fully checked.

``RECORD_NOT_FOUND``
    The question named a well-formed record CloudVision does not hold. Answered
    deterministically: broadening to whatever ranks nearest would describe a
    *different* record, which is worse than saying nothing.

``INVALID_MODEL_RESPONSE``
    The gateway replied with something that is not a valid answer. Distinct
    from an outage, and never shown as prose - unvalidated model output must
    not reach a user as a company answer.

``GATEWAY_UNAVAILABLE``
    The model could not be reached. Everything else - the mirror, the index,
    every dashboard - is unaffected, and saying so is more useful than a
    generic error.

The API and the frontend both carry this, so a reader can tell the cases apart
without reading the prose and guessing.
"""

from __future__ import annotations

from enum import StrEnum


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    CLARIFICATION = "clarification"
    NO_EVIDENCE = "no_evidence"
    RECORD_NOT_FOUND = "record_not_found"
    RETRIEVAL_UNAVAILABLE = "retrieval_unavailable"
    PARTIAL = "partial"
    GATEWAY_UNAVAILABLE = "gateway_unavailable"
    INVALID_MODEL_RESPONSE = "invalid_model_response"


#: Statuses where CloudVision did not stand behind a grounded factual answer.
#: ``insufficient_evidence`` is derived from this rather than tracked beside
#: it, so the flag and the status can never disagree.
NOT_GROUNDED: frozenset[AnswerStatus] = frozenset(
    {
        AnswerStatus.NO_EVIDENCE,
        AnswerStatus.RECORD_NOT_FOUND,
        AnswerStatus.RETRIEVAL_UNAVAILABLE,
        AnswerStatus.GATEWAY_UNAVAILABLE,
        AnswerStatus.INVALID_MODEL_RESPONSE,
    }
)


MESSAGES: dict[AnswerStatus, str] = {
    AnswerStatus.NO_EVIDENCE: ("אין ל-CloudVision מידע שעונה על השאלה הזו בנתונים הקיימים."),
    AnswerStatus.RETRIEVAL_UNAVAILABLE: (
        "החיפוש הסמנטי אינו זמין כרגע - אין אינדקס פעיל ותואם. "
        "זו אינה אמירה שאין נתונים: הנתונים והדשבורדים של CloudVision אינם מושפעים."
    ),
    AnswerStatus.GATEWAY_UNAVAILABLE: (
        "שירות ה-AI אינו זמין כרגע, ולכן אין לי תשובה מבוססת. "
        "הנתונים והדשבורדים של CloudVision אינם מושפעים."
    ),
    AnswerStatus.INVALID_MODEL_RESPONSE: (
        "קיבלתי תשובה לא תקינה משירות ה-AI, ולכן אינני מציג אותה. "
        "הנתונים של CloudVision אינם מושפעים - אפשר לנסות שוב."
    ),
}


def record_not_found_message(references: tuple[str, ...]) -> str:
    """Name what was looked for. A generic miss is not a useful answer."""
    named = ", ".join(references)
    return (
        f"לא מצאתי את {named} בנתונים הקיימים של CloudVision. "
        "לא חיפשתי רשומות אחרות במקום, כדי לא להציג רשומה שונה מזו שביקשת."
    )


def partial_message(reason: str = "") -> str:
    """A hybrid answer that is half authoritative and half missing."""
    del reason  # The reason is operator detail; the user needs the shape.
    return (
        "המספר להלן חושב ישירות ממסד הנתונים ולכן הוא מדויק, "
        "אך החיפוש הסמנטי אינו זמין כרגע ולכן אין תיאור מבוסס של הרשומות."
    )


__all__ = [
    "MESSAGES",
    "NOT_GROUNDED",
    "AnswerStatus",
    "partial_message",
    "record_not_found_message",
]
