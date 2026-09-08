"""The effective Change category: one rule, two shapes.

Every CloudVision surface that shows or filters a Change category asks the same
question - *what is this activity?* - and until this module existed they each
answered it their own way. The dashboard and the assistant's structured half
coalesced a NULL to the default; the search document builder wrote its own
``or DEFAULT_CHANGE_TYPE``; and neither checked whether the stored value was a
category at all. Three copies of one business rule, which is two more than can
be kept in step.

The rule, stated once:

    a stored value that is one of the seven categories  ->  that category
    anything else - NULL, empty, whitespace, a label
    outside the taxonomy                                ->  תחזוקה

The mirror's own ``CHECK`` constraint already limits ``db_change_type`` to NULL
or one of the seven, so NULL is the only unusable value a *stored* row can
hold. The rest are handled here rather than assumed away: this module is also
called with values that never passed through that column - a builder handed a
plain object, a projection assembled in memory - and a rule that is total is
one nobody has to reason about twice.

Two shapes are genuinely needed. Queries build SQL and cannot call Python per
row; document builders hold an ORM object and cannot embed a SQL expression in
a string. So this module derives both from :data:`USABLE_CHANGE_TYPES`, and
there is no second list and no second fallback constant anywhere.

**Provenance is a different question, and it is untouched.**
``change_classifications`` still records whether a given ``תחזוקה`` was a
model's conclusion or the ChangeForge placeholder;
:func:`~app.services.changeforge.classification.has_pending_default_classification`
reads exactly that. Nothing here rewrites history to make the effective value
true. The product asks "what category is this activity"; provenance answers
"did a model say so", and both answers stay available.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, case, func, literal

from app.models.change_analysis import CHANGE_TYPE_SEED, DEFAULT_CHANGE_TYPE
from app.models.servicenow import ChangeRequest

#: The categories a Change may actually be shown as.
#:
#: Derived from the seed that populates ``change_type_values`` rather than
#: retyped, so the taxonomy cannot drift between the table a foreign key points
#: at and the rule that decides what to display.
USABLE_CHANGE_TYPES: frozenset[str] = frozenset(key for key, _en, _he, _order in CHANGE_TYPE_SEED)


def effective_change_type_of(value: str | None) -> str:
    """The category to show for one stored value.

    The Python shape, for a builder or any caller holding an ORM row.

    Whitespace is stripped before the comparison and the *stripped* value is
    returned: a category padded by an import is the same category, and keeping
    the padding would put an invisible difference into a document hash and a
    chart label.
    """
    if value is None:
        return DEFAULT_CHANGE_TYPE
    stripped = value.strip()
    return stripped if stripped in USABLE_CHANGE_TYPES else DEFAULT_CHANGE_TYPE


def effective_change_type(column: ColumnElement[str | None] | None = None) -> ColumnElement[str]:
    """The same rule, as a SQL expression. Defaults to ``change_request``.

    Written as a ``CASE`` over the trimmed column rather than a ``COALESCE``,
    because ``COALESCE`` only answers the NULL half. An empty string, a value
    left padded by an import, or a label outside the taxonomy would all have
    passed through it as a category - producing a chart bucket, a filter value
    and a searchable phrase that no classifier could ever have produced.

    ``BTRIM`` mirrors :func:`effective_change_type_of`'s ``strip()``, so the
    two shapes agree on a padded value instead of disagreeing invisibly.

    ``column`` exists so the rule can be evaluated over a value that is not in
    the table - the only way to exercise the cases the mirror's own ``CHECK``
    constraint makes unreachable. Aiming it elsewhere is not a second rule; it
    is this one, pointed at a different source.
    """
    source = ChangeRequest.db_change_type if column is None else column
    trimmed = func.btrim(source)
    return case(
        (trimmed.in_(sorted(USABLE_CHANGE_TYPES)), trimmed),
        else_=literal(DEFAULT_CHANGE_TYPE),
    )


__all__ = [
    "USABLE_CHANGE_TYPES",
    "effective_change_type",
    "effective_change_type_of",
]
