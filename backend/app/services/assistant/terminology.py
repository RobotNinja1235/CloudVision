"""The product's words for its records, kept consistent in everything it says.

ServiceNow calls the record type *Change*. CloudVision's users call it **פעילות**
(plural **פעילויות**), and the product says so everywhere: on the screen, in the
handbook the model is given, in every deterministic sentence and in the reference
articles. "שינוי" is an ordinary Hebrew noun meaning *modification*; used as the
name of a record type it makes a sentence about a Change read like a sentence about
anything that changed, and it makes the same dataset go by two names in one answer.

The retired word is still **understood** - a person may type it, and the planner
accepts it as a synonym - and is never **written**. A language model that was told the
rule will still produce it now and then, so the clearest cases are corrected here:

* in front of a Change number ("שינוי CHG0030071"), where the noun can only mean the record;
* after a count or a quantifier ("2 שינויים", "כמות השינויים", "רשימת השינויים"), where it
  can only mean the dataset.

A bare "שינוי" in the middle of a sentence is not touched: "שינוי תצורה" is a
modification, and rewriting it would be the same mistake in the other direction.
"""

from __future__ import annotations

import re

#: Hebrew words for a Change that the product no longer says.
RETIRED = ("שינוי", "שינויים")

_BEFORE_NUMBER = re.compile(r"(?<![א-ת])(ה?)שינוי(?=\s+CHG\d)")
_PLURAL_AFTER_COUNT = re.compile(
    r"(?<![א-ת])((?:\d+|שני|שתי|שלושה|שלוש|ארבעה|ארבע|חמישה|חמש|שישה|שש|שבעה|שבע|שמונה|תשעה|תשע|"
    r"עשרה|עשר|כמה|הרבה|מעט|כל|אילו|אלה|אלו)\s+)(ה?)שינויים(?![א-ת])"
)
_PLURAL_AFTER_NOUN = re.compile(
    r"(?<![א-ת])((?:כמות|מספר|רשימת|רשימה\s+של|סך\s+כל|סה\"כ)\s+)(ה?)שינויים(?![א-ת])"
)


def normalize(text: str) -> str:
    """The same text with the unambiguous uses of the retired word replaced."""
    text = _BEFORE_NUMBER.sub(r"\1פעילות", text)
    text = _PLURAL_AFTER_COUNT.sub(r"\1\2פעילויות", text)
    text = _PLURAL_AFTER_NOUN.sub(r"\1\2פעילויות", text)
    return text


def uses_retired_word(text: str) -> bool:
    """Whether any inflection of the retired word is present (for tests and the evaluator)."""
    return bool(re.search(r"(?<![א-ת])[א-ת]{0,3}שינוי(?:ים|י)?(?![א-ת])", text))


__all__ = ["RETIRED", "normalize", "uses_retired_word"]
