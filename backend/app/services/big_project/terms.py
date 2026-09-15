"""What "belongs to the Big Project" means, starting from the canonical phrase.

The phrase is a **product decision**, not an unknown: the Big Project is the
initiative the company calls `הפרויקט הגדול`, and `CANONICAL_PHRASE` below is
the one place that fact is written down. It was previously modelled as
configuration nobody had supplied, which left the page truthfully but uselessly
reporting that it did not know what the project was called. It does know.

**There are no approved aliases.** Not `Big Project`, not `פרויקט גדול`, not
`מיגרציה`, `Atlas` or `שדרוג`. Those are near neighbours, and a near neighbour
admitted quietly is how a source-backed population turns into a guess. Adding
one is a product decision and looks like editing this constant, not like
widening a match rule.

Matching stays literal throughout: substring containment of the canonical
phrase after Unicode normalisation. No fuzzy matching, no embeddings, no RAG
similarity, no model deciding membership.

So this module owns four small things and nothing else:

* naming the canonical phrase, and resolving the effective term set from it;
* turning an override string into a normalised, deduplicated tuple;
* normalising a term and a candidate field the same way, so a match is not
  decided by whitespace or by Unicode composition;
* escaping a term for `ILIKE`, so a phrase containing `%` or `_` matches those
  characters literally instead of becoming a wildcard.

The last is the one worth stating plainly. `ILIKE` gives `%` and `_` meaning,
and a term is *data* - if an override ever contained `%`, an unescaped
pattern would match every row in the table and the page would report the entire
change mirror as the Big Project. That failure is silent, looks like success,
and is exactly the kind of thing a parameterised query does not protect against
on its own: the value is bound safely and still means something different from
what it says.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Any

from sqlalchemy import ColumnElement, func, or_

#: The Big Project, as the product defines it. One phrase, two words, in the
#: order the company says them.
#:
#: This is the source of truth for the whole feature. `Settings` carries an
#: override for deployments that genuinely need one, but the override defaults
#: to blank and blank means *this* - so a checkout with no `.env` entry, and a
#: deployment whose entry was deleted, both still know what the project is.
#:
#: Approved aliases: none. A future one is an explicit product decision and
#: belongs here beside this constant, never in a looser comparison elsewhere.
CANONICAL_PHRASE = "הפרויקט הגדול"

#: The canonical whitespace contract: every character this rule treats as
#: equivalent to an ordinary space, and the only ones. Decided once, here, so
#: Python and PostgreSQL cannot silently drift onto two different definitions
#: of "the same phrase with different spacing".
#:
#: ASCII space, tab, newline and carriage return cover ordinary typing. NO-BREAK
#: SPACE (U+00A0) and NARROW NO-BREAK SPACE (U+202F) are the two Unicode space
#: separators that actually turn up between real words here - phone keyboards
#: and autocorrect insert them routinely, and a reader cannot see the
#: difference from an ordinary space on screen.
#:
#: This is deliberately a short, enumerated set rather than "everything Unicode
#: calls whitespace" (`str.isspace()` also accepts EM SPACE, IDEOGRAPHIC SPACE,
#: LINE SEPARATOR and a dozen others). The project's matching contract is
#: literal phrase containment, not a general text-normalisation umbrella, and
#: widening this silently would widen what counts as "the same phrase" right
#: along with it.
WHITESPACE_CHARS = " \t\n\r  "

#: Runs of the canonical whitespace set, as a Python regex. Used to collapse a
#: run of any mix of these characters to exactly one ASCII space - the same
#: transform `WHITESPACE_RUN` performs in PostgreSQL, from the same source
#: characters, so the two engines cannot describe two different sets without a
#: change to this one constant.
_WHITESPACE_RUN_PATTERN = re.compile("[" + WHITESPACE_CHARS + "]+")


def _pg_char_entry(char: str) -> str:
    """One whitespace character as a PostgreSQL ARE character-entry escape.

    Deliberately not `[:space:]`/`\\s`: PostgreSQL's POSIX character classes are
    resolved through `LC_CTYPE`, and whether the NO-BREAK SPACE family counts as
    "space" under a given server's locale is undocumented and not guaranteed -
    exactly the silent drift this contract exists to rule out. `\\t`/`\\n`/`\\r`
    and the four-hex-digit `\\uwxyz` form are ARE's own mnemonic and numeric
    character-entry escapes (PostgreSQL docs, "Regular Expression Escapes"),
    so the bytes sent to the server are self-describing and independent of any
    server setting.
    """
    mnemonic = {" ": " ", "\t": r"\t", "\n": r"\n", "\r": r"\r"}
    return mnemonic.get(char) or f"\\u{ord(char):04x}"


#: The PostgreSQL ARE equivalent of `_WHITESPACE_RUN_PATTERN`, built from the
#: identical `WHITESPACE_CHARS` so the two engines cannot drift onto different
#: character sets - see `_pg_char_entry` and `membership._collapsed`.
WHITESPACE_RUN = "[" + "".join(_pg_char_entry(c) for c in WHITESPACE_CHARS) + "]+"


def collapse_whitespace(text: str) -> str:
    """Every run of the canonical whitespace set, folded to one ASCII space.

    The one place both matching engines' "these are the same phrase" agrees:
    `normalize_term` calls this for the Python side, and `membership.py` builds
    the identical transform in SQL from the same `WHITESPACE_CHARS`. Trimming
    is deliberately not done here - a run at the very start or end still
    becomes a single leading/trailing space, and it is `normalize_term`'s job
    to strip that, not this shared primitive's.
    """
    return _WHITESPACE_RUN_PATTERN.sub(" ", text)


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
    * **collapsing internal runs of the canonical whitespace set**
      (`collapse_whitespace`), so "Big  Project", "Big\tProject" and a phrase
      typed with a NO-BREAK SPACE between its words are all one term - and so
      that this and the SQL side of `matches_any` cannot drift onto two
      different ideas of "the same spacing".

    Punctuation is deliberately left alone. Stripping it would make "DC-2" and
    "DC2" the same term, which is a guess about the company's naming rather
    than a normalisation, and the false positives it creates are invisible.
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    return collapse_whitespace(folded).strip()


def parse_terms(configured: str) -> tuple[str, ...]:
    """An override string, as the terms it actually declares.

    Comma separated, matching `ai_internal_host_allowlist` rather than
    introducing a second list syntax for one setting. Blank entries are
    dropped - a trailing comma is a typo, not a term meaning "everything" -
    and duplicates are removed by their *normalised* form, so an override
    naming `הפרויקט הגדול` and `הפרויקט  הגדול` yields one term rather than
    two that would match the same rows twice.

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


def resolve_terms(configured: str | None = None) -> tuple[str, ...]:
    """The term set the application actually matches on. Never empty.

    One accessor, so no caller has to remember the precedence and no caller can
    accidentally implement a different one. An override that declares terms
    wins; anything that declares none - unset, empty, whitespace, a lone comma
    - falls back to `CANONICAL_PHRASE`.

    Blank falling back rather than meaning "no terms" is the whole point of the
    remediation. The product knows what the Big Project is called, so an absent
    environment variable is a deployment that never needed to override it, not
    a deployment that has disowned the phrase. The previous behaviour - blank
    selecting nothing and the page reporting its own configuration as missing -
    was truthful about the setting and wrong about the product.

    What it must never become is blank meaning *everything*: the caller in
    `membership.py` still refuses an empty tuple outright, so even a future bug
    that routed around this function cannot turn the whole change mirror into
    the Big Project.
    """
    return parse_terms(configured or "") or (CANONICAL_PHRASE,)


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


def collapsed_column(column: ColumnElement[Any]) -> ColumnElement[Any]:
    """One SQL column with the canonical whitespace set collapsed to spaces.

    `WHITESPACE_RUN` is built from the same `WHITESPACE_CHARS` `collapse_whitespace`
    uses, as PostgreSQL ARE character-entry escapes rather than the
    locale-dependent `[:space:]`/`\\s` class - so a field carrying a NO-BREAK
    SPACE between the phrase's two words is recognised here exactly as
    `contains_term` recognises the identical text in Python, regardless of the
    server's `LC_CTYPE`.

    A NULL column stays NULL through `regexp_replace`, and `NULL ILIKE ...` is
    not true, so an empty field is excluded rather than matched.
    """
    return func.regexp_replace(column, WHITESPACE_RUN, " ", "g")


def sql_contains_any(
    columns: Sequence[ColumnElement[Any]], terms: tuple[str, ...]
) -> ColumnElement[bool]:
    """The SQL half of `contains_term`, over one or more columns.

    The single implementation of the containment contract in SQL, so the Change
    mirror and the WhatsApp mirror cannot drift onto two spellings of the same
    rule. Both sides have their whitespace collapsed first - the column through
    `collapsed_column`, the term through `collapse_whitespace` - and every term
    is escaped and bound as a parameter, so a phrase containing `%` matches a
    literal percent sign rather than every row in the table.

    Collapsing is the *only* liberty taken: the words must still appear
    together, in order, as the phrase.

    An empty term set is refused rather than defaulted. `resolve_terms` can
    never produce one, and `or_()` of nothing is false in SQLAlchemy - the safe
    answer by accident - but a future caller that inverted the predicate would
    silently select an entire mirror. Failing loudly keeps that a crash rather
    than a plausible-looking page.
    """
    if not terms:
        raise ValueError("no Big Project terms; resolve_terms() never returns an empty set")
    return or_(
        *(
            collapsed_column(column).ilike(
                f"%{escape_for_ilike(collapse_whitespace(term))}%", escape=ILIKE_ESCAPE
            )
            for term in terms
            for column in columns
        )
    )


def matching_terms(text: str | None, terms: tuple[str, ...]) -> tuple[str, ...]:
    """Every term present in one piece of text, in term order.

    Returns all of them rather than the first: the page explains *why* a record
    is present, and with an override declaring more than one phrase, naming
    every phrase that hit is a more complete answer than whichever the loop
    happened to reach first.
    """
    return tuple(term for term in terms if contains_term(text, term))


__all__ = [
    "CANONICAL_PHRASE",
    "ILIKE_ESCAPE",
    "WHITESPACE_CHARS",
    "WHITESPACE_RUN",
    "collapse_whitespace",
    "collapsed_column",
    "contains_term",
    "escape_for_ilike",
    "matching_terms",
    "normalize_term",
    "parse_terms",
    "resolve_terms",
    "sql_contains_any",
]
