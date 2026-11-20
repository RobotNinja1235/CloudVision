"""PostgreSQL batch upsert helpers.

Two guarantees shape this module:

* **Derived columns are never touched.** The update set is built from an
  explicit column list the caller passes in. A row that has already been
  classified or timed keeps those values when its source row is re-imported.
* **Counts are honest.** ``xmax = 0`` in the ``RETURNING`` clause identifies
  a freshly inserted row, so inserted and updated are distinguished without
  a second query. Rows filtered out by the conflict predicate simply do not
  come back, which is what makes "unchanged" countable.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Table, func, literal_column
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class UpsertCounts:
    """Outcome of one batch."""

    seen: int
    inserted: int
    updated: int

    @property
    def unchanged(self) -> int:
        """Rows offered but skipped because the source had not advanced."""
        return self.seen - self.inserted - self.updated

    def __add__(self, other: UpsertCounts) -> UpsertCounts:
        return UpsertCounts(
            seen=self.seen + other.seen,
            inserted=self.inserted + other.inserted,
            updated=self.updated + other.updated,
        )


EMPTY_COUNTS = UpsertCounts(seen=0, inserted=0, updated=0)


def upsert_rows(
    session: Session,
    table: Table,
    rows: Sequence[dict[str, Any]],
    *,
    conflict_columns: Sequence[str],
    update_columns: Sequence[str],
    only_if_newer_column: str | None = None,
    at_same_version: bool = False,
    merge_json_columns: Sequence[str] = (),
) -> UpsertCounts:
    """Insert or update a batch of rows in one statement.

    ``update_columns`` is explicit on purpose: passing every model column
    would overwrite CloudVision-derived values with NULL on every re-import.

    ``only_if_newer_column`` adds a predicate to the update so a row is
    rewritten only when the source timestamp has actually advanced. That
    makes a re-run of an unchanged dataset a no-op at the storage layer, and
    it is what allows unchanged rows to be counted rather than guessed.

    ``at_same_version`` widens that predicate from "newer" to "newer or equal", and is for the
    one situation where the source has not advanced and the *mirror* has: a column was added, so
    every existing row lacks a value the source already has. A row that is **older** than the
    stored one is still never written, so this cannot move a row backwards; and rewriting a row
    with the values it already holds is harmless.

    ``merge_json_columns`` names JSONB columns that are *merged* key by key on conflict
    (``stored || incoming``) instead of replaced: a key the incoming object does not carry keeps its
    stored value, and one it carries as ``null`` clears it. That is what lets a response that did
    not return a field (an instance without it, an account that cannot read it) leave the stored
    value alone, while a response that returned it empty removes it.
    """
    if not rows:
        return EMPTY_COUNTS

    statement = insert(table).values(list(rows))
    excluded = statement.excluded

    merged = set(merge_json_columns)
    assignments = {
        name: (
            func.coalesce(table.c[name], literal_column("'{}'::jsonb")).op("||")(excluded[name])
            if name in merged
            else excluded[name]
        )
        for name in update_columns
        if name not in conflict_columns
    }
    if not assignments:
        raise ValueError("upsert requires at least one column to update on conflict")

    where_clause = None
    if only_if_newer_column is not None:
        compare = table.c[only_if_newer_column]
        where_clause = (
            compare <= excluded[only_if_newer_column]
            if at_same_version
            else compare < excluded[only_if_newer_column]
        )

    statement = statement.on_conflict_do_update(
        index_elements=list(conflict_columns),
        set_=assignments,
        where=where_clause,
    )
    # xmax is 0 for a tuple produced by INSERT, non-zero for one produced by
    # the DO UPDATE path. Rows excluded by `where` are not returned at all.
    statement = statement.returning(literal_column("(xmax = 0)").label("was_inserted"))

    results = session.execute(statement).scalars().all()
    inserted = sum(1 for was_inserted in results if was_inserted)
    return UpsertCounts(seen=len(rows), inserted=inserted, updated=len(results) - inserted)


__all__ = ["EMPTY_COUNTS", "UpsertCounts", "upsert_rows"]
