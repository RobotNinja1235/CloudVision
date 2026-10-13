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
        "שירות ה-AI אינו זמין כרגע, ולכן אין תשובה מבוססת. "
        "הנתונים והדשבורדים של CloudVision אינם מושפעים."
    ),
    AnswerStatus.INVALID_MODEL_RESPONSE: (
        "שירות ה-AI החזיר תשובה לא תקינה, ולכן היא לא מוצגת. "
        "הנתונים של CloudVision אינם מושפעים - אפשר לנסות שוב."
    ),
}


def record_not_found_message(references: tuple[str, ...]) -> str:
    """Name what was looked for. A generic miss is not a useful answer."""
    named = ", ".join(references)
    found = "הרשומה" if len(references) == 1 else "הרשומות"
    verb = "לא נמצאה" if len(references) == 1 else "לא נמצאו"
    return (
        f"{found} {named} {verb} בנתונים הקיימים של CloudVision. "
        "לא הוצגה רשומה אחרת במקום, כדי לא להציג משהו שונה ממה שביקשת."
    )


#: Why the narrative half is missing, per failure. One clause each, phrased to
#: follow "the number below is accurate, but …".
_PARTIAL_REASONS: dict[AnswerStatus, str] = {
    AnswerStatus.RETRIEVAL_UNAVAILABLE: (
        "אך החיפוש הסמנטי אינו זמין כרגע ולכן אין תיאור מבוסס של הרשומות."
    ),
    AnswerStatus.GATEWAY_UNAVAILABLE: (
        "אך שירות ה-AI אינו זמין כרגע ולכן אין תיאור מבוסס של הרשומות."
    ),
    AnswerStatus.INVALID_MODEL_RESPONSE: (
        "אך שירות ה-AI לא החזיר תשובה תקינה ולכן אין תיאור מבוסס של הרשומות. אפשר לנסות שוב."
    ),
}

#: Used when the caller names no failure. Deliberately vague about the cause
#: rather than confidently wrong about it.
_PARTIAL_UNSPECIFIED = "אך אין כרגע תיאור מבוסס של הרשומות."


def partial_message(failure: AnswerStatus | None = None) -> str:
    """A hybrid answer that is half authoritative and half missing.

    **Name the half that failed.** This used to blame the semantic search
    whatever had actually gone wrong - it took a ``reason`` argument and threw
    it away - and that is worse than saying nothing. A measured example: a
    question whose retrieval succeeded in 231 ms was reported to the operator as
    "semantic search is not available right now", because the *language model*
    had failed. The message sent the investigation to the embedding container,
    Docker and WSL, none of which was involved.

    CloudVision already distinguishes these failures; :data:`MESSAGES` carries a
    correct sentence for each. Only this function was discarding the
    distinction.
    """
    tail = _PARTIAL_REASONS.get(failure, _PARTIAL_UNSPECIFIED) if failure else _PARTIAL_UNSPECIFIED
    return f"המספר להלן חושב ישירות ממסד הנתונים ולכן הוא מדויק, {tail}"


__all__ = [
    "MESSAGES",
    "NOT_GROUNDED",
    "AnswerStatus",
    "partial_message",
    "record_not_found_message",
]
