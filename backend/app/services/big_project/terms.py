"""What "belongs to the Big Project" means, as a set of configured phrases.

Membership is configuration. The phrase a company calls its long-running
migration is a fact about that company, not something to infer from whichever
words happen to recur in a development database - an inferred term set would
make the entire page's population a guess, and one that changes silently when
the data does.

So this module owns three small things and nothing else:

* turning the configured string into a normalised, deduplicated tuple;
* normalising a term and a candidate field the same way, so a match is not
  decided by whitespace or by Unicode composition;
* escaping a term for `ILIKE`, so a phrase containing `%` or `_` matches those
  characters literally instead of becoming a wildcard.

The third is the one worth stating plainly. `ILIKE` gives `%` and `_` meaning,
and a configured term is *data* - if an alias ever contained `%`, an unescaped
pattern would match every row in the table and the page would report the entire
change mirror as the Big Project. That failure is silent, looks like success,
and is exactly the kind of thing a parameterised query does not protect against
on its own: the value is bound safely and still means something different from
what it says.
"""

from __future__ import annotations

import unicodedata

#: What `ILIKE` treats as special, and therefore what a literal term must
#: escape. The escape character itself is first: escaping it last would
#: double-escape the escapes added for the other two.
_ILIKE_SPECIALS = ("\\", "%", "_")

#: The escape character declared to PostgreSQL alongside every pattern. A
#: backslash is `ILIKE`'s default, but the default is a server setting rather
#: than a guarantee, so every pattern this module builds is used with an
#: explicit `ESCAPE` clause - see `matches_any` in `membership.py`.
ILIKE_ESCAPE = "\\"


def normalize_term(text: str) -> str:
    """One spelling of a phrase, for comparison rather than for display.

    Four steps, each answering a way the same phrase can be written twice:

    * **NFKC**, so a composed and a decomposed Hebrew or accented form are one
      string rather than two that look identical;
    * **case folding**, which is the case-insensitive comparison Unicode
      actually defines - `str.lower()` is not it for every script, and the
      corpus here is mixed Hebrew and English;
    * **trimming**, because a configured value arrives from an environment
      variable and often carries the space after a comma;
    * **collapsing internal runs of whitespace**, so "Big  Project" written
      with two spaces still matches.

    Punctuation is deliberately left alone. Stripping it would make "DC-2" and
    "DC2" the same term, which is a guess about the company's naming rather
    than a normalisation, and the false positives it creates are invisible.
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(folded.split())


def parse_terms(configured: str) -> tuple[str, ...]:
    """The configured string, as the terms it actually declares.

    Comma separated, matching `ai_internal_host_allowlist` rather than
    introducing a second list syntax for one setting. Blank entries are
    dropped - a trailing comma is a typo, not a term meaning "everything" -
    and duplicates are removed by their *normalised* form, so configuring
    "Big Project" and "big  project" yields one term rather than two that
    would match the same rows twice.

    Order is the configured order, with the first spelling of a duplicate
    kept: it is what an operator will recognise when the page reports which
    term qualified a record.
    """
    seen: set[str] = set()
    terms: list[str] = []
    for raw in configured.split(","):
        candidate = raw.strip()
        if not candidate:
            continue
        normalised = normalize_term(candidate)
        if not normalised or normalised in seen:
            continue
        seen.add(normalised)
        terms.append(candidate)
    return tuple(terms)


def escape_for_ilike(term: str) -> str:
    """One term as an `ILIKE` pattern fragment that matches itself literally.

    The caller wraps the result in `%...%`; this escapes only what is inside,
    so the wildcards the caller adds stay wildcards and everything the term
    contains stays literal.
    """
    escaped = term
    for special in _ILIKE_SPECIALS:
        escaped = escaped.replace(special, f"{ILIKE_ESCAPE}{special}")
    return escaped


def contains_term(text: str | None, term: str) -> bool:
    """Whether one piece of text contains one term, under the shared rule.

    The Python half of the same question `matches_any` asks in SQL. Used for
    WhatsApp message bodies, which are grouped and digested in application
    code rather than aggregated in the database - and written here so the two
    halves cannot drift into disagreeing about what a match is.
    """
    if not text:
        return False
    return normalize_term(term) in normalize_term(text)


def matching_terms(text: str | None, terms: tuple[str, ...]) -> tuple[str, ...]:
    """Every configured term present in one piece of text, in configured order.

    Returns all of them rather than the first: the page explains *why* a record
    is present, and "Big Project" and "מיזם התשתיות" both appearing is a more
    complete answer than whichever the loop happened to reach first.
    """
    return tuple(term for term in terms if contains_term(text, term))


__all__ = [
    "ILIKE_ESCAPE",
    "contains_term",
    "escape_for_ilike",
    "matching_terms",
    "normalize_term",
    "parse_terms",
]
