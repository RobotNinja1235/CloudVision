"""What can go wrong when an operator edits company knowledge.

Three kinds, because the caller has to answer three different HTTP statuses and
because the difference matters to whoever is looking at the form.

``NotFound``    the thing being edited is not there - 404.
``Conflict``    something equivalent already exists - 409.
``Invalid``     what was sent cannot be stored as asked - 422.

Nothing here carries a database message. A constraint name or a psycopg
diagnostic in a response tells a user nothing they can act on and tells anyone
else the shape of the schema, so the service layer maps integrity errors onto
these before they leave.
"""

from __future__ import annotations


class CompanyKnowledgeError(Exception):
    """Base for every failure this package raises deliberately."""


class NotFoundError(CompanyKnowledgeError):
    """The referenced customer, system, service or profile does not exist."""


class ConflictError(CompanyKnowledgeError):
    """A uniqueness rule refuses this write.

    Raised for a duplicate customer key, a second system with the same name
    under one customer, a service linked to a system twice, and a dependency
    edge already declared.
    """


class InvalidRequestError(CompanyKnowledgeError):
    """The request is well-formed but asks for something meaningless.

    A service depending on itself is the clearest case: the schema refuses it,
    and so does this, before PostgreSQL has to.
    """


__all__ = [
    "CompanyKnowledgeError",
    "ConflictError",
    "InvalidRequestError",
    "NotFoundError",
]
