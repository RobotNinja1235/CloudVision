"""Turning what the user called something into what the database calls it.

ServiceNow reference columns hold sys_ids. A question says "צוות הפלטפורמה".
Bridging those two is only legitimate where CloudVision actually holds the
mapping, and this module is deliberately blunt about where it does not.

**Teams can be resolved, from two places, because the mirror is not uniform.**

``change_request.assignment_group`` holds the reference's *display value* under
the ChangeForge contract - "Software", "Openspace" - so a Change team resolves
to its own name and needs no catalogue at all. ``incident``, ``problem`` and
``sc_req_item`` still store the referenced ``sys_id``, and for those Phase 21's
``teams`` table carries ``display_name`` beside ``servicenow_group_sys_id``.

Both forms are returned together, and that is safe rather than sloppy: the
filter compares them against whichever table the question targets with ``IN``,
and a 32-character ``sys_id`` never equals a team name. The form that does not
belong to the target table simply matches nothing.

Resolving only through ``teams`` was the bug this replaces. Against a Change
mirror holding display names it matched nothing, so every question about a team
was answered "לא מצאתי צוות בשם 'Software'" - a false statement about data
sitting in the column, and one a reader has no way to see through.

**Services and customers cannot.** ``business_service`` and ``company`` are
reference sys_ids on the mirror, and nothing local maps a display name to them.
There is no table to join, so there is no deterministic answer.

What this module will not do is guess. An unresolvable term becomes a
clarification, because the alternatives are worse in a way the user cannot
see: picking the closest-looking team silently answers a question about the
wrong team, and dropping the constraint silently answers a broader question
than the one asked. Both produce a confident, well-sourced, wrong answer.

If Phase 21 later populates ``servicenow_group_sys_id`` for more teams, or a
service catalogue arrives, resolution improves here and nowhere else.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.organization import Team
from app.models.servicenow import ChangeRequest


@dataclass(frozen=True)
class Resolution:
    """What a term resolved to, or why it did not.

    ``clarification`` being set is the signal to stop and ask. It carries the
    Hebrew question to put to the user, because the reason one term failed -
    unknown, ambiguous, unmappable - changes what is worth asking.
    """

    identities: tuple[str, ...] = ()
    clarification: str = ""

    @property
    def resolved(self) -> bool:
        return bool(self.identities)

    @property
    def needs_clarification(self) -> bool:
        return bool(self.clarification)


def change_team_names(session: Session) -> tuple[str, ...]:
    """The team names the Change mirror actually holds.

    Read from the column rather than from a catalogue, because under the
    ChangeForge contract the column *is* the catalogue: it stores the
    reference's display value, and a team with work in the window is a team a
    question can name whether or not anybody created a ``teams`` row for it.
    """
    rows = session.execute(
        select(ChangeRequest.assignment_group)
        .where(ChangeRequest.assignment_group.isnot(None))
        .distinct()
    ).scalars()
    return tuple(sorted({str(name).strip() for name in rows if str(name).strip()}))


def resolve_team(session: Session, term: str) -> Resolution:
    """A team name to whatever the mirror stores for that team.

    Case-insensitive exact match first. If that finds nothing, a contains match
    - people say "פלטפורמה" for "צוות פלטפורמה" - but only when it is
    unambiguous. Two matches is not a near miss to be broken by a heuristic; it
    is a genuinely ambiguous question.
    """
    cleaned = term.strip()
    if not cleaned:
        return Resolution()

    # The Change mirror first: it needs no catalogue, and it is the dataset
    # most questions are about.
    stored = [name for name in change_team_names(session) if name.lower() == cleaned.lower()]
    if not stored:
        contains = [name for name in change_team_names(session) if cleaned.lower() in name.lower()]
        # Only when unambiguous. Two candidates is a real ambiguity, and
        # picking one would answer about the wrong team with full confidence.
        stored = contains if len(contains) == 1 else []

    exact = (
        session.execute(
            select(Team.servicenow_group_sys_id).where(
                func.lower(Team.display_name) == cleaned.lower(),
                Team.servicenow_group_sys_id.isnot(None),
                Team.active.is_(True),
            )
        )
        .scalars()
        .all()
    )
    if len(exact) == 1:
        return Resolution(identities=(*stored, exact[0]))
    if len(exact) > 1:
        return Resolution(clarification=f"יש כמה צוותים בשם '{cleaned}'. לאיזה מהם התכוונת?")
    if stored:
        # Known to the Change mirror and absent from the catalogue. That is the
        # normal state under this contract, not a partial answer.
        return Resolution(identities=tuple(stored))

    partial = session.execute(
        select(Team.display_name, Team.servicenow_group_sys_id).where(
            Team.display_name.ilike(f"%{cleaned}%"),
            Team.servicenow_group_sys_id.isnot(None),
            Team.active.is_(True),
        )
    ).all()
    if len(partial) == 1:
        return Resolution(identities=(partial[0][1],))
    if len(partial) > 1:
        names = ", ".join(sorted(name for name, _ in partial)[:5])
        return Resolution(clarification=f"למי מהצוותים האלה התכוונת: {names}?")

    return Resolution(
        clarification=(
            f"לא מצאתי צוות בשם '{cleaned}' בנתונים של CloudVision. "
            "אפשר לנסח את שם הצוות כפי שהוא מופיע במערכת?"
        )
    )


def team_mentions(session: Session, question: str) -> tuple[Resolution, ...]:
    """Every known team the question names, matched by full display name.

    Matching the *catalogue against the question* rather than pulling a word
    out of the question and looking it up. That inversion is what makes a
    multi-word name work: "צוות תשתיות ליבה" is one team, and a pattern that
    captures a single token after "צוות" silently constrains to "תשתיות" - a
    team that may not exist, or worse, one that does.

    Longest name first, so a team whose name contains another team's name is
    not decided by the shorter one. Names already matched are blanked out of
    the working copy so an overlapping shorter name cannot match the same span
    twice.
    """
    lowered = question.lower()
    rows = session.execute(
        select(Team.display_name, Team.servicenow_group_sys_id).where(
            Team.servicenow_group_sys_id.isnot(None),
            Team.active.is_(True),
            Team.display_name.isnot(None),
        )
    ).all()

    by_name: dict[str, list[str]] = {}
    for name, identity in rows:
        by_name.setdefault(str(name).lower(), []).append(identity)

    # The Change mirror's own names join the same catalogue. A team appearing
    # in both contributes its name *and* its identity, so one question can be
    # answered about either kind of table without the caller choosing first.
    for name in change_team_names(session):
        candidates = by_name.setdefault(name.lower(), [])
        if name not in candidates:
            candidates.append(name)

    found: list[Resolution] = []
    remaining = lowered
    for name in sorted(by_name, key=len, reverse=True):
        if not name or name not in remaining:
            continue
        remaining = remaining.replace(name, " " * len(name))
        identities = by_name[name]
        # More than one *catalogue* row is an ambiguity. A name sitting beside
        # its own identity is not: they are two spellings of one team, and
        # both are needed because the two mirrors store different ones.
        catalogue_rows = [value for value in identities if value != name]
        if len(catalogue_rows) > 1:
            found.append(
                Resolution(clarification=f"יש כמה צוותים בשם '{name}'. לאיזה מהם התכוונת?")
            )
        else:
            found.append(Resolution(identities=tuple(identities)))
    return tuple(found)


def resolve_service(session: Session, term: str) -> Resolution:
    """Always a clarification, and the message says why.

    CloudVision holds ``business_service`` as a reference sys_id with no local
    catalogue to translate a name into one. Returning "no records" for a
    service the user can see in ServiceNow would be a worse answer than
    admitting the mapping is missing.
    """
    return Resolution(
        clarification=(
            f"אין ל-CloudVision מיפוי מקומי של שם השירות '{term.strip()}' למזהה שירות. "
            "אפשר לציין מספר רשומה (למשל CHG0012345) או לשאול על הצוות?"
        )
    )


def resolve_customer(session: Session, term: str) -> Resolution:
    """Same position as services, for the same reason."""
    return Resolution(
        clarification=(
            f"אין ל-CloudVision מיפוי מקומי של שם הלקוח '{term.strip()}' למזהה לקוח. "
            "אפשר לציין מספר רשומה או לשאול על הצוות?"
        )
    )


__all__ = [
    "Resolution",
    "change_team_names",
    "resolve_customer",
    "resolve_service",
    "resolve_team",
    "team_mentions",
]
