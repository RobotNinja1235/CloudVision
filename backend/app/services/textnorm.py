"""Making the words of a question comparable, without changing what they say.

A person types the prefix and the product name joined by a Hebrew maqaf, another with
a hyphen, a third with nothing at all, and a phone keyboard inserts a right-to-left
mark in front of the Latin word. All four mean the same thing and none of them is the
same string. The planner used to compare raw text, so the maqaf spelling captured the
name together with a leading maqaf as a service name, failed to find it in the
catalogue and answered "no such service" about a service that is in the catalogue.

Everything here is **lossless in meaning and lossy in form**: invisible controls go,
every dash (the Hebrew maqaf included) becomes the ASCII hyphen, every quotation mark
becomes the ASCII one, no-break spaces become spaces, vowel points and cantillation
marks are removed, and runs of whitespace collapse. Letters, digits and punctuation
that carry meaning (question mark, slash, dot) are untouched.

The user's own question is never rewritten: this produces the planner's *working
copy*, and the original is what is stored, embedded and shown.

Code points are written as integers on purpose. Escape sequences for invisible or
look-alike characters do not survive every editor and tool, and a constant that cannot
be read is a constant that cannot be reviewed.
"""

from __future__ import annotations

import re
import unicodedata

#: Characters with no visible form: bidi controls, zero-width joiners, soft hyphen.
_INVISIBLE = dict.fromkeys(
    [
        0x200B,
        0x200C,
        0x200D,
        0x200E,
        0x200F,  # zero-width space/joiners, LRM, RLM
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,  # bidi embeddings and overrides
        0x2060,
        0x2066,
        0x2067,
        0x2068,
        0x2069,  # word joiner, bidi isolates
        0xFEFF,
        0x00AD,  # byte-order mark, soft hyphen
    ],
    None,
)

#: No-break and typographic spaces, all as a plain space.
_SPACES = dict.fromkeys(
    [
        0x00A0,
        0x1680,
        0x2000,
        0x2001,
        0x2002,
        0x2003,
        0x2004,
        0x2005,
        0x2006,
        0x2007,
        0x2008,
        0x2009,
        0x200A,
        0x202F,
        0x205F,
        0x3000,
    ],
    " ",
)

#: Every dash and hyphen variant and the Hebrew maqaf (05BE), as one ASCII hyphen.
_DASHES = dict.fromkeys(
    [0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212, 0x05BE, 0xFE58, 0xFE63, 0xFF0D],
    "-",
)

#: Double and single quotation marks, including Hebrew gershayim (05F4) and geresh (05F3).
_QUOTES = {
    **dict.fromkeys([0x201C, 0x201D, 0x201E, 0x201F, 0x05F4, 0x00AB, 0x00BB], '"'),
    **dict.fromkeys([0x2018, 0x2019, 0x201A, 0x201B, 0x05F3, 0x2032], "'"),
}

_TABLE = {**_INVISIBLE, **_SPACES, **_DASHES, **_QUOTES}

#: Hebrew cantillation marks and vowel points. Not the maqaf (handled above), nor the
#: paseq (05C0) and sof pasuq (05C3), which are punctuation.
_POINTS = re.compile(
    "["
    + chr(0x0591)
    + "-"
    + chr(0x05BD)
    + chr(0x05BF)
    + chr(0x05C1)
    + chr(0x05C2)
    + chr(0x05C4)
    + chr(0x05C5)
    + chr(0x05C7)
    + "]"
)

#: Attached Hebrew prefixes - and, in, to, from, the, that, as - two-letter first.
_PREFIXES = (
    "וב", "ול", "ומ", "וה", "וכ", "כש", "מה", "לה", "שה", "שב", "של",
    "ו", "ב", "ל", "מ", "ה", "ש", "כ",
)  # fmt: skip

_QUESTION_WORDS = "מה|כמה|איך|איזה|איזו|אילו|למה|מתי|מי|האם|איפה|לאן|מדוע"
_CONJUNCTION_QUESTION = re.compile(rf"^ו({_QUESTION_WORDS})\b")


def normalize_question(text: str) -> str:
    """The planner's working copy of a question."""
    folded = unicodedata.normalize("NFKC", text).translate(_TABLE)
    folded = _POINTS.sub("", folded)
    return " ".join(folded.split())


def without_leading_conjunction(text: str) -> str:
    """A follow-up opens with a prefixed vav before the question word.

    Only before a *known* question word, so a sentence that merely begins with a word
    starting with vav is left alone.
    """
    return _CONJUNCTION_QUESTION.sub(r"\1", text.strip())


def strip_hebrew_prefix(token: str) -> str:
    """A token without its attached Hebrew prefix, when the rest is long enough to stand.

    Longest prefix first, and never so much that fewer than three letters remain.
    """
    for prefix in _PREFIXES:
        if token.startswith(prefix) and len(token) - len(prefix) >= 3:
            return token[len(prefix) :]
    return token


_NAME_PARTS = re.compile("[0-9a-z" + chr(0x0590) + "-" + chr(0x05FF) + "]+")


def name_key(value: str | None) -> str:
    """One spelling for a product or service name: case, separators and points folded.

    "Mongo DB", "mongo-db" and "MONGODB" are the same name; so are "Open ID Connect" and
    "OpenID Connect". Letters and digits survive, everything between them goes.
    """
    if not value:
        return ""
    folded = normalize_question(value).casefold()
    return "".join(_NAME_PARTS.findall(folded))


__all__ = [
    "name_key",
    "normalize_question",
    "strip_hebrew_prefix",
    "without_leading_conjunction",
]
