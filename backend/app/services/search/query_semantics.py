"""How a retrieval question is phrased for the embedding model.

`intfloat/multilingual-e5-large-instruct` is an **asymmetric** model. It is
trained so that a query carrying a task instruction lands near a passage
carrying none - and CloudVision was sending both sides raw, which is a third
arrangement the model was not trained for. It still ranked plausibly, because
the two halves were at least consistent with each other, but the pairing was
not the one the model was built to answer.

Two rules follow, and they are the whole module:

**A query is instructed. A passage is not.** Prefixing indexed text as well
would remove the asymmetry again, and it would put a sentence about CloudVision
into the searchable body of every record.

**Only the embedding input is transformed.** The question the user typed goes
into the conversation, into the planner and into the prompt exactly as written.
This transformation happens at the last possible moment, on the way to the
embedding service, and is never stored.

The instruction is deliberately about *retrieval*, not about answering. The
model is being asked which records to fetch, not what to say about them.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from app.services.ai.embedding_types import EmbeddingResult

#: The task description handed to an instruct-tuned embedding model.
#:
#: One sentence, naming the corpus and the job. E5's instruction is a *task*
#: description rather than a persona or a rule list: it tells the model what
#: kind of neighbour to look for, and a longer one measurably helps less.
RETRIEVAL_QUERY_INSTRUCTION = (
    "Given a CloudVision operational question, retrieve the most relevant "
    "CloudVision records needed to answer the question."
)

#: Identity of the query-side contract, carried in the compatibility key.
#:
#: Query semantics decide what a stored vector is comparable *to*. A generation
#: built while queries were sent raw is not answering the same question as one
#: built while they carry an instruction, and nothing else in the key would
#: notice the difference: the backend, model, width, document text and chunking
#: rules are all identical on both sides of such a change.
#:
#: Bump this whenever the instruction text, the template, or the decision about
#: which side gets prefixed changes. The cost is one rebuild; the alternative is
#: a silent change to what retrieval means.
RETRIEVAL_SEMANTICS_VERSION = "retrieval-e5-instruct-v1"


def format_retrieval_query(text: str) -> str:
    """The query, as the embedding model should receive it.

    The single seam. Every caller that embeds a question goes through here, so
    the instruction cannot drift between the indexer, retrieval and a future
    caller - and so `RETRIEVAL_SEMANTICS_VERSION` describes exactly one
    behaviour rather than whichever copy a reader happened to find.

    The question is embedded verbatim, including its Hebrew, its punctuation
    and its record numbers. Nothing is normalised here: normalisation belongs
    to the document pipeline, where it is versioned, and applying a second
    unversioned rule to one side of the comparison is how two halves of a
    similarity score stop meaning the same thing.
    """
    return f"Instruct: {RETRIEVAL_QUERY_INSTRUCTION}\nQuery: {text}"


class SupportsEmbedding(Protocol):
    """The half of the backend contract this module needs."""

    def embed(self, texts: Sequence[str]) -> EmbeddingResult: ...


class QueryEmbeddingMixin:
    """`embed_query` for any backend that can embed a passage.

    Implemented once, here, rather than on each backend. The distinction
    between a query and a passage is a property of *retrieval*, not of any
    particular transport, and a backend that reimplemented it would be free to
    disagree with the version string that claims to describe it.

    A backend with genuinely different query semantics - a symmetric model, say
    - overrides this and bumps the version. That is the intended way to differ.
    """

    def embed_query(self: SupportsEmbedding, text: str) -> EmbeddingResult:
        """Embed one retrieval question, instructed."""
        return self.embed([format_retrieval_query(text)])


__all__ = [
    "RETRIEVAL_QUERY_INSTRUCTION",
    "RETRIEVAL_SEMANTICS_VERSION",
    "QueryEmbeddingMixin",
    "format_retrieval_query",
]
