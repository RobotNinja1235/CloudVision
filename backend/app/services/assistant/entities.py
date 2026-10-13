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

**Services can now, and for the same reason teams can.** ``cmdb_ci_service`` is
a real local catalogue - name, number, short description, operational status and
owning group - and the mirror is asymmetric in exactly the way it is for teams:
``change_request.business_service`` holds the display name ("OpenShift"),
``incident``/``problem``/``sc_req_item`` hold the referenced ``sys_id``. So a
resolved service returns both forms, and the one that does not belong to the
target table matches nothing.

This module used to state the opposite - that ``business_service`` was a sys_id
everywhere with nothing local to join - and returned a clarification for every
service term without looking. That was true when it was written and stopped
being true twice over: migration ``0016`` moved the Change column to display
names, and the service catalogue arrived. The stale premise is what made
"מהו שירות MongoDB" unanswerable while MongoDB sat in the catalogue as
BSN0001058, visible on CloudVision's own Services page.

**Customers still cannot.** ``company`` remains a reference sys_id and there is
no customer catalogue to join, so that resolver stays a clarification.

What this module will not do is guess. An unresolvable term becomes a
clarification, because the alternatives are worse in a way the user cannot
see: picking the closest-looking team silently answers a question about the
wrong team, and dropping the constraint silently answers a broader question
than the one asked. Both produce a confident, well-sourced, wrong answer.

If Phase 21 later populates ``servicenow_group_sys_id`` for more teams, or a
service catalogue arrives, resolution improves here and nowhere else.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.organization import Team
from app.models.servicenow import ChangeRequest, CmdbCiService, SysUserGroup

#: Short forms operators type, mapped to the catalogue name they mean.
#:
#: Keys and values are both in :func:`_normalise_service` form, so the table is
#: consulted after case and separators have already been taken out of play - it
#: only has to carry the abbreviations that are *not* substrings of the real
#: name. "postgres" and "mongo" need no entry; containment already finds them.
#:
#: Every entry names a service that exists in this catalogue, and nothing here
#: is a guess about what two products have in common: OpenShift is not aliased
#: from "k8s", because a question about Kubernetes is not a question about
#: OpenShift and answering it as one would be wrong in a way the reader cannot
#: see.
SERVICE_ALIASES = {
    "pg": "postgresql",
    "psql": "postgresql",
    "ocp": "openshift",
    "vm": "virtualmachines",
    "vms": "virtualmachines",
    "lb": "loadbalancer",
    "s3": "objectstorage",
    "objectstore": "objectstorage",
    "apigw": "apigateway",
    "fw": "firewall",
    "logs": "logging",
    "prom": "prometheus",
    "ai": "aiservices",
}

#: The fuzzy pass needs a floor. One and two character terms prefix half the
#: catalogue by accident, and a match made that way is indistinguishable from a
#: real one in the answer. Short forms that genuinely mean something are in
#: :data:`SERVICE_ALIASES`, which is exact and runs first.
_MIN_CONTAINMENT = 3

#: What counts as part of a word, for deciding whether a catalogue name was
#: *named* or merely appears inside something else.
#:
#: Both alphabets, because the corpus mixes them in one sentence: "ב-metadata"
#: has a Latin letter on the left of "data" and "בשירותMongoDB" would have a
#: Hebrew one. Substring matching with no boundary resolved "metadata" to the
#: Data team and "notMongoDB" to MongoDB - two confident answers about entities
#: the question never named.
_WORD_CHARACTER = re.compile(r"[0-9A-Za-z֐-׿]")


def _is_standalone(text: str, start: int, length: int) -> bool:
    """Whether ``text[start:start+length]`` is a whole token, not part of one."""
    before = text[start - 1] if start > 0 else ""
    after = text[start + length] if start + length < len(text) else ""
    return not (_WORD_CHARACTER.match(before) or _WORD_CHARACTER.match(after))


def _find_standalone(text: str, name: str, start: int = 0) -> int:
    """The first index where ``name`` appears as a whole token, or ``-1``."""
    index = text.find(name, start)
    while index != -1 and not _is_standalone(text, index, len(name)):
        index = text.find(name, index + 1)
    return index


def _follows_service_name(blanked: str, original: str | None, start: int) -> bool:
    """Whether the word right before ``start`` was part of a service name.

    ``blanked`` is the question with service names replaced by spaces and ``original`` the same
    text before that, so they are the same length. If the text up to ``start`` is shorter once
    trailing whitespace goes in ``blanked``, the whitespace it lost was a service name.
    """
    if original is None:
        return False
    return len(blanked[:start].rstrip()) < len(original[:start].rstrip())


#: The word immediately before a name, when the question says which kind of
#: thing it is. Anchored to the end of the text preceding the match, so it reads
#: the one word that qualifies *this* occurrence rather than any word anywhere
#: in the question. The optional Hebrew maqaf and hyphen are there because
#: "צוות-Compute" is how people type it as often as not.
_TEAM_MARKED = re.compile(r"(?:צוות|team)\s*[-־]?\s*$", re.IGNORECASE)
_SERVICE_MARKED = re.compile(r"(?:שירות|service)\s*[-־]?\s*$", re.IGNORECASE)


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


def _team_vocabulary(session: Session) -> tuple[str, ...]:
    """Every name that means "a team" here, from all three places one lives.

    The Change mirror's own display values, CloudVision's ``teams`` catalogue,
    and ``sys_user_group`` - which is where most of them actually are, because
    Incident, Problem and Request Item store the group's ``sys_id`` and the
    mirror of that table is what turns it back into a name.

    Used to notice that a word is spoken for twice. "Compute" is a group in
    ``sys_user_group`` and a service in ``cmdb_ci_service``; reading only the
    Change mirror would have missed that, because no Change happens to be
    assigned to Compute.
    """
    names: set[str] = set(change_team_names(session))
    for source in (
        select(Team.display_name).where(Team.display_name.isnot(None)),
        select(SysUserGroup.name).where(SysUserGroup.name.isnot(None)),
    ):
        names.update(str(name).strip() for name in session.execute(source).scalars())
    return tuple(sorted(name for name in names if name))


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
            f"לא נמצא צוות בשם '{cleaned}' בנתונים של CloudVision. "
            "אפשר לכתוב את שם הצוות כמו שהוא מופיע ב-ServiceNow?"
        )
    )


def mentions(
    session: Session, question: str
) -> tuple[tuple[Resolution, ...], tuple[Resolution, ...]]:
    """The teams and the services one question names, over one span budget.

    Returns ``(teams, services)``. Services are matched **first** and the text
    they matched is blanked before teams are looked for, because the two
    catalogues share words: "Storage" is a team here and the tail of three
    service names, so "על איזה התכוונת? Object Storage" resolved the service
    *and* filtered by the Storage team - an intersection of two constraints
    where the user stated one, quietly answering about a narrower population.

    Longest name first within each pass, for the same reason it always was: a
    name that contains another must not be decided by the shorter one.
    """
    services, remaining = _service_mentions(session, question)
    teams = _team_mentions(session, remaining, original=question.lower())
    return teams, services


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

    Callers that also resolve services want :func:`mentions`, which runs both
    over one span budget so the two catalogues cannot claim the same words.
    """
    return _team_mentions(session, question)


def _team_mentions(
    session: Session, question: str, *, original: str | None = None
) -> tuple[Resolution, ...]:
    """The teams a question names; see :func:`team_mentions`.

    ``original`` is the same question *before* the service pass blanked its names. With it, a
    team word that stands directly after a service name can be recognised as the rest of a
    phrase and not as a team: "MongoDB Database" is a request title, and "Database" is also
    the name of a team here.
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
    #: Each name as it is written, so an answer can say "של צוות Compute" even for a team the
    #: mirrors know only by a sys_id.
    written: dict[str, str] = {}
    for name, identity in rows:
        by_name.setdefault(str(name).lower(), []).append(identity)
        written.setdefault(str(name).strip().lower(), str(name).strip())

    # **``sys_user_group`` is where the identities actually are.** Incident,
    # Problem and Request Item store ``assignment_group`` as the group's sys_id,
    # and ``teams`` - CloudVision's own mapping - is empty on this deployment.
    # Reading only it meant "התקלות של צוות Data" resolved to the *name* "Data",
    # which no incident's column can equal, and the answer was a confident zero
    # about a team with work in the mirror.
    groups = session.execute(
        select(SysUserGroup.name, SysUserGroup.sys_id).where(SysUserGroup.name.isnot(None))
    ).all()
    for name, identity in groups:
        candidates = by_name.setdefault(str(name).strip().lower(), [])
        written.setdefault(str(name).strip().lower(), str(name).strip())
        if identity not in candidates:
            candidates.append(identity)

    # The Change mirror's own names join the same catalogue. A team appearing
    # in both contributes its name *and* its identity, so one question can be
    # answered about either kind of table without the caller choosing first.
    for name in change_team_names(session):
        candidates = by_name.setdefault(name.lower(), [])
        if name not in candidates:
            candidates.append(name)

    # A team that is also the last word of service names ("Storage": Object Storage, Block
    # Storage, File Storage) cannot be told apart from them when it stands alone.
    service_tails: dict[str, list[str]] = {}
    service_names_exact: set[str] = set()
    for (service_name,) in session.execute(
        select(CmdbCiService.name).where(CmdbCiService.name.isnot(None))
    ).all():
        words = str(service_name).strip().split()
        service_names_exact.add(str(service_name).strip().lower())
        if len(words) > 1:
            service_tails.setdefault(words[-1].lower(), []).append(str(service_name).strip())

    found: list[Resolution] = []
    remaining = lowered
    for name in sorted(by_name, key=len, reverse=True):
        if not name:
            continue
        # The first *standalone* occurrence the question does not mark as a
        # service. Three guards, and each caught a real defect:
        #
        # Boundaries, because "data" sits inside "metadata" and "כמה תקלות יש
        # ב-metadata" came back filtered to the Data team.
        #
        # The service marker, because the two catalogues share words - "Storage"
        # is a team and the tail of three service names - and "בשירות storage"
        # says which one it means. Reading it as a team as well added a
        # constraint nobody stated.
        #
        # The service name before it, because a team that shares a word with the thing being
        # described ("בקשה ל-MongoDB Database") was filtering the answer by a team nobody
        # mentioned. A team that *is* meant is said as one: "צוות Database" has the marker
        # between the two words, so it is never adjacent to the service.
        start = _find_standalone(remaining, name)
        while start != -1 and (
            _SERVICE_MARKED.search(remaining[:start])
            or _follows_service_name(lowered, original, start)
        ):
            start = _find_standalone(remaining, name, start + len(name))
        if start == -1:
            continue
        marked_as_team = bool(_TEAM_MARKED.search(remaining[:start]))
        remaining = remaining[:start] + " " * len(name) + remaining[start + len(name) :]
        tail_of = sorted(service_tails.get(name, []))
        # A team that is also a service by that very name is asked about by the service pass,
        # in its own words; this is for the tail of longer service names only.
        if tail_of and not marked_as_team and name not in service_names_exact:
            found.append(
                Resolution(
                    clarification=(
                        f"'{name[:1].upper()}{name[1:]}' הוא שם של צוות וגם סוף שמם של כמה שירותים "
                        f"({', '.join(tail_of)}). על איזה מהם התכוונת?"
                    )
                )
            )
            continue
        identities = by_name[name]
        # More than one *identity* under one name is an ambiguity. A name
        # sitting beside its own identity is not: they are two spellings of one
        # team, and both are needed because the mirrors store different ones -
        # Change keeps the display name and the other three keep the sys_id.
        #
        # Compared without case, because the key is lowered and the stored
        # display name is not. Comparing them directly counted "Data" as a
        # second catalogue row beside its own group, and a team that exists
        # exactly once was refused as ambiguous.
        catalogue_rows = {value for value in identities if value.lower() != name}
        if len(catalogue_rows) > 1:
            found.append(
                Resolution(clarification=f"יש כמה צוותים בשם '{name}'. לאיזה מהם התכוונת?")
            )
        else:
            # The name beside the identity, when the mirrors know the team only by a sys_id.
            # The tickets store the sys_id and the name matches nothing there, so the filter is
            # the same; what it buys is that the answer can say which team it is about, instead
            # of reading like "no open tickets" for a question about one team.
            label = written.get(name)
            if label and not any(value.lower() == name for value in identities):
                identities = [label, *identities]
            found.append(Resolution(identities=tuple(identities)))
    return tuple(found)


def service_mentions(session: Session, question: str) -> tuple[Resolution, ...]:
    """Every catalogue service the question names, matched by full name.

    The same inversion :func:`team_mentions` uses, and for the same reason: a
    pattern that pulls one token out after the word "שירות" cannot see "Object
    Storage", and most questions never say "שירות" at all. "כמה תקלות היו
    ב-MongoDB?" names a service as plainly as a question can.

    **Some names belong to a team and to a service at once.** "Compute" is a
    cloud team in ``sys_user_group`` and a cloud service in the catalogue, and
    the two filters select different records. What decides is the word in front
    of it - "צוות Compute" is a team, "שירות Compute" is a service - and a bare
    "Compute" with neither word is genuinely ambiguous, so it asks. Guessing
    would answer about the wrong population, and dropping it would answer about
    every one.
    """
    return _service_mentions(session, question)[0]


def _service_mentions(session: Session, question: str) -> tuple[tuple[Resolution, ...], str]:
    """Service mentions, and the question with their words blanked out.

    The second return value is what makes :func:`mentions` work: a team pass run
    over the original text would match "Storage" inside "Object Storage" and add
    a constraint the question never carried.
    """
    lowered = question.lower()
    shared_with_teams = {name.lower() for name in _team_vocabulary(session)}

    rows = session.execute(
        select(CmdbCiService.name, CmdbCiService.sys_id).where(CmdbCiService.name.isnot(None))
    ).all()
    by_name: dict[str, list[str]] = {}
    for name, identity in rows:
        cleaned = str(name).strip()
        if len(_normalise_service(cleaned)) < _MIN_CONTAINMENT:
            continue
        by_name.setdefault(cleaned.lower(), []).append(identity)
        by_name[cleaned.lower()].insert(0, cleaned)

    found: list[Resolution] = []
    remaining = lowered
    for name in sorted(by_name, key=len, reverse=True):
        # The first *standalone* occurrence this question does not mark as a
        # team. Standalone because "notMongoDB" contains "mongodb" and used to
        # resolve to it; marked because a name can appear twice - "צוות Compute
        # שמחזיק את שירות Compute" - and the marked-as-team one must not decide.
        start = _find_standalone(remaining, name)
        while start != -1 and _TEAM_MARKED.search(remaining[:start]):
            start = _find_standalone(remaining, name, start + len(name))
        if start == -1:
            continue
        if name in shared_with_teams and not _SERVICE_MARKED.search(remaining[:start]):
            found.append(
                Resolution(
                    clarification=(
                        f"'{by_name[name][0]}' הוא גם שם של צוות וגם שם של שירות. "
                        "על איזה מהם התכוונת לשאול?"
                    )
                )
            )
            continue
        remaining = remaining[:start] + " " * len(name) + remaining[start + len(name) :]
        identities = by_name[name]
        # Two catalogue rows under one name is a real ambiguity. The display
        # name sitting beside its sys_id is not - see the module docstring.
        if len(identities) > 2:
            found.append(Resolution(clarification=_ambiguous([name])))
        else:
            found.append(Resolution(identities=tuple(identities)))
    return tuple(found), remaining


def exact_service(session: Session, name: str) -> Resolution:
    """The catalogue service whose name *is* ``name`` after folding, or nothing.

    No aliases, no prefixes, no containment, no clarification: this is the question
    "does the catalogue hold a service called exactly this?", asked when another
    component (the reference library, a conversation's earlier subject) already knows
    the name and only needs to know whether it is also a service.
    """
    wanted = _normalise_service(name)
    if not wanted:
        return Resolution()
    rows = session.execute(
        select(CmdbCiService.name, CmdbCiService.sys_id).where(CmdbCiService.name.isnot(None))
    ).all()
    hits = [
        (row_name, sys_id) for row_name, sys_id in rows if _normalise_service(row_name) == wanted
    ]
    if len(hits) != 1:
        return Resolution()
    return Resolution(identities=(hits[0][0], hits[0][1]))


def resolve_service(session: Session, term: str) -> Resolution:
    """One service from the local catalogue, or a question worth asking.

    Four passes, narrowest first, and the order is the whole design: an exact
    name must never lose to a fuzzy match, and a fuzzy match that hits several
    services must ask rather than pick.

    1. the catalogue's own number (``BSN0001058``), which is unambiguous;
    2. the name, normalised - case, surrounding whitespace, and the separators
       people vary freely ("Mongo DB", "mongo-db", "MONGODB");
    3. a known alias, for the short forms operators actually type;
    4. containment, accepted only when exactly one service matches.

    Returns both the display name and the ``sys_id``, because the mirror stores
    one or the other depending on the table - see the module docstring.
    """
    term = term.strip()
    if not term:
        return Resolution(clarification="על איזה שירות תרצה לשאול?")

    rows = session.execute(
        select(CmdbCiService.name, CmdbCiService.sys_id, CmdbCiService.number).where(
            CmdbCiService.name.isnot(None)
        )
    ).all()
    if not rows:
        return Resolution(
            clarification=(
                "קטלוג השירותים של CloudVision ריק כרגע, ולכן אי אפשר לאמת שם שירות. "
                "אפשר לבדוק את מקור קטלוג השירותים ולנסות שוב לאחר סנכרון."
            )
        )

    wanted = _normalise_service(term)
    by_number = {(number or "").lower(): (name, sys_id) for name, sys_id, number in rows}
    if term.lower() in by_number:
        name, sys_id = by_number[term.lower()]
        return Resolution(identities=(name, sys_id))

    exact = [(name, sys_id) for name, sys_id, _ in rows if _normalise_service(name) == wanted]
    if len(exact) == 1:
        return Resolution(identities=(exact[0][0], exact[0][1]))
    if len(exact) > 1:
        return Resolution(clarification=_ambiguous([name for name, _ in exact]))

    aliased = SERVICE_ALIASES.get(wanted)
    if aliased is not None:
        alias_hits = [
            (name, sys_id) for name, sys_id, _ in rows if _normalise_service(name) == aliased
        ]
        if len(alias_hits) == 1:
            return Resolution(identities=(alias_hits[0][0], alias_hits[0][1]))

    # **A prefix of a catalogue name, and nothing else.** "mongo" opens
    # "mongodb"; that is the abbreviation people actually type.
    #
    # Containment in the other direction is what made this dangerous, and an
    # independent review reproduced it: "mongodb" is inside "notMongoDB", inside
    # "MongoDBCluster" and inside "XMongoDB", so all three resolved confidently
    # to MongoDB. A term that *contains* a service name is not that service -
    # it is a different word that happens to spell one.
    #
    # A whole *word* of the name counts too: "storage" is one of the two words
    # in "Object Storage", and asking about storage is a real question even
    # though it names three services. That is a token match, not containment -
    # "notmongodb" is not a word of "MongoDB".
    #
    # Bounded to one hit either way: "mon" prefixes both MongoDB and Monitoring
    # and "storage" is a word in three names, and guessing between them is how
    # an answer about the wrong service gets made.
    partial = (
        [
            (name, sys_id)
            for name, sys_id, _ in rows
            if _normalise_service(name).startswith(wanted) or wanted in _name_words(name)
        ]
        if len(wanted) >= _MIN_CONTAINMENT
        else []
    )
    if len(partial) == 1:
        return Resolution(identities=(partial[0][0], partial[0][1]))
    if len(partial) > 1:
        return Resolution(clarification=_ambiguous([name for name, _ in partial]))

    return Resolution(
        clarification=(
            f"לא נמצא שירות בשם '{term}' בקטלוג השירותים של CloudVision. "
            "אפשר לבדוק את השם בעמוד 'צוותי הענן', או לציין מספר שירות מהקטלוג."
        )
    )


def _normalise_service(name: str | None) -> str:
    """One spelling for the many a service name is written in.

    Case, surrounding whitespace and the separators that carry no meaning here -
    spaces, hyphens, underscores, dots. "Mongo DB", "mongo-db" and "MONGODB" are
    the same service and must not depend on which the user typed.
    """
    if not name:
        return ""
    return re.sub(r"[\s\-_.]+", "", name).lower()


def _name_words(name: str | None) -> set[str]:
    """The separate words a service name is made of, normalised.

    "Object Storage" is two words, and a question about storage names one of
    them. Matching on the words rather than on any substring is what keeps
    "storage" a candidate while leaving "notmongodb" out.
    """
    if not name:
        return set()
    return {_normalise_service(word) for word in re.split(r"[\s\-_.]+", name) if word}


def _ambiguous(names: list[str]) -> str:
    """Ask, naming the real candidates rather than asking the user to guess."""
    shown = ", ".join(sorted(names)[:6])
    return f"יש כמה שירותים שמתאימים לשם הזה: {shown}. על איזה מהם התכוונת לשאול?"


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
    "exact_service",
    "resolve_customer",
    "mentions",
    "resolve_service",
    "resolve_team",
    "service_mentions",
    "team_mentions",
]
