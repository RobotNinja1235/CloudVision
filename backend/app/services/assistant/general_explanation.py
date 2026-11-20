"""A general explanation of a technology, from the model's own knowledge - and labelled as such.

The reference library holds almost no general articles any more (``knowledge-packs/RETIRED.md``):
the company model is expected to know what Kubernetes is. Until now a question about a technology
the library does not hold got an honest refusal ("no verified document on X") plus whatever the
company's own records say about it, so retiring the articles removed the explanation altogether.

This is the distinct route the reviewed specification asks for (section 20.1-20.3): the model
explains **in general terms**, the answer says so in a sentence the code writes (never the model),
and the company's half of the question is answered separately from the company's own records, as it
always was. Three things keep the two apart:

* the prompt gives the model **no company data** - not a record, not a number, not a team - so it
  has nothing about the organisation to state, and it is told to claim nothing about it;
* the reply is **validated, not trusted**: Hebrew prose, no foreign script, no link, no evidence
  marker, no sentence that speaks of the organisation ("אצלנו", "בארגון"...), at most a handful of
  sentences. A reply that fails any of these is not shown - the refusal that stood before stands;
* it is **off by default** (``AI_ASSISTANT_GENERAL_EXPLANATIONS_ENABLED``). Free text written by a
  model is exactly what the extractive route exists to avoid, and the deployment's model is the
  judge of whether it is good enough: the Hebrew, the abstention and the table compatibility have to
  be evaluated on that model before the switch is turned on.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.services.ai.exceptions import LLMGatewayError
from app.services.ai.gateway_types import LLMGateway
from app.services.assistant.generation import (
    AnswerUnavailableError,
    InvalidModelResponseError,
    has_foreign_script,
    has_hebrew_prose,
)

#: The sentence the code puts in front of a general explanation - never written by the model.
GENERAL_LABEL = "הסבר כללי (ידע כללי של המודל, לא מקור ארגוני):"

#: The most the explanation may say.
MAX_SENTENCES = 6
MAX_CHARS = 900

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)
_LINK = re.compile(r"https?://|www\.", re.IGNORECASE)
_MARKER = re.compile(r"\[[A-Za-z]{1,3}\d{1,3}\]")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
#: A sentence that speaks of the organisation. A general explanation has nothing to say about it,
#: and a model that does is guessing: the company's facts come from its records, or not at all.
_ABOUT_US = re.compile(
    r"(?<![א-ת])[ובכלהמש]{0,3}(?:אצלנו|שלנו|ארגון|ארגונ[וה])(?![א-ת])|CloudVision"
)

_PROMPT = """\
אתה מסביר טכנולוגיה במילים פשוטות, מהידע הכללי שלך.

סגנון: עברית יומיומית, כמו עמית שמסביר לעמית - משפטים קצרים וישירים, בלי שפה גבוהה ובלי ניסוח רשמי.
דבר בסתמי ולא בגוף ראשון. שמות מוצרים ומונחים טכניים נשארים באנגלית.

חוקים:
1. הסבר רק מה שהטכנולוגיה היא ואיך היא עובדת בדרך כלל. עד {sentences} משפטים.
2. אל תכתוב דבר על הארגון, על מערכות, צוותים, מספרים או רשומות של חברה כלשהי. אין לך מידע כזה.
3. אל תצטט מקורות, אל תכתוב קישורים ואל תוסיף סימוני ראיה כמו [S1].
4. אם אינך מכיר את המונח, או שיש לו כמה משמעויות לא קשורות, אמור זאת ואל תנחש.
5. כתוב בעברית בלבד, בלי אותיות משפה אחרת פרט לשמות מוצרים ומונחים טכניים.

השאלה: {question}

החזר JSON בלבד במבנה:
{{"answer": "...", "unsure": false}}\
"""


@dataclass(frozen=True)
class GeneralExplanation:
    """A validated general explanation, ready to be shown after its label."""

    text: str
    model_id: str


def build_prompt(question: str) -> str:
    return _PROMPT.format(sentences=MAX_SENTENCES, question=question.strip())


def _parse(content: str) -> tuple[str, bool]:
    found = _JSON_BLOCK.search(content or "")
    if found is None:
        raise InvalidModelResponseError("the reply is not a JSON object")
    try:
        parsed = json.loads(found.group(0))
    except json.JSONDecodeError as exc:
        raise InvalidModelResponseError("the reply is not valid JSON") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("answer"), str):
        raise InvalidModelResponseError("the reply has no answer")
    return parsed["answer"].strip(), bool(parsed.get("unsure"))


def check(text: str) -> str:
    """The explanation if it may be shown; raises :class:`InvalidModelResponseError` otherwise."""
    if not text:
        raise InvalidModelResponseError("the explanation is empty")
    if len(text) > MAX_CHARS:
        raise InvalidModelResponseError("the explanation is too long")
    if not has_hebrew_prose(text):
        raise InvalidModelResponseError("the explanation is not Hebrew")
    if has_foreign_script(text):
        raise InvalidModelResponseError("the explanation drifted into another script")
    if _LINK.search(text) or _MARKER.search(text):
        raise InvalidModelResponseError("the explanation cites a source it was not given")
    if _ABOUT_US.search(text):
        raise InvalidModelResponseError("the explanation speaks of the organisation")
    if len([part for part in _SENTENCE_END.split(text) if part.strip()]) > MAX_SENTENCES + 2:
        raise InvalidModelResponseError("the explanation is too long")
    return text


def explain(gateway: LLMGateway, question: str) -> GeneralExplanation | None:
    """Ask the model for a general explanation. ``None`` means it was not sure and said so.

    Raises :class:`AnswerUnavailableError` when the gateway is down and
    :class:`InvalidModelResponseError` when what it sent may not be shown.
    """
    try:
        completion = gateway.complete(build_prompt(question))
    except LLMGatewayError as exc:
        raise AnswerUnavailableError(type(exc).__name__) from exc
    text, unsure = _parse(completion.content)
    if unsure:
        return None
    return GeneralExplanation(text=check(text), model_id=completion.model_id)


__all__ = [
    "GENERAL_LABEL",
    "GeneralExplanation",
    "build_prompt",
    "check",
    "explain",
]
