# Runbook: turning the AI assistant on

The AI page answers from CloudVision's own data or it says it cannot. This
document is about the second half of that sentence: what has to be configured
before it can answer, and how to read the page when it says it cannot.

```bash
curl http://localhost:8000/api/ai/readiness   # what is missing, by component
```

---

## 1. The two capabilities, and why they are separate

| | What it does | Configured by |
|---|---|---|
| **LLM gateway** | phrases the answer from retrieved evidence | `AI_ASSISTANT_*` / `AI_CLASSIFIER_*`, falling back to `AI_LLM_*` |
| **Embedding backend** | turns text into vectors, so records can be found at all | `EMBEDDING_*` |

Separate transports, separate credentials, separate lifecycles. In the intended
company deployment the LLMs are reached through an internal LiteLLM service
while the embedding model is deployed locally, and forcing the second through
the first because the first exists would couple two things that have no reason
to move together.

They also fail independently, and the page says which:

- no gateway → structured questions still answer from PostgreSQL; nothing is
  phrased
- no embedding backend → nothing is retrieved; a counted answer is still exact
- neither → the assistant says so, and every dashboard is unaffected

## 2. Readiness, and the reason codes

`GET /api/ai/readiness` answers from configuration and one table. **It contacts
nothing** — no gateway call, no embedding request — so it is safe to poll and
can never be slower than the outage it is reporting. It returns `200` even when
nothing is ready: "not configured" is a true answer, and a 503 would make a
deployment with search deliberately switched off look broken to every uptime
check pointed at it.

| Reason code | What it means | What to do |
|---|---|---|
| `llm_not_configured` | the assistant has no endpoint — neither `AI_ASSISTANT_BASE_URL` nor `AI_LLM_BASE_URL` | set one of them |
| `assistant_model_not_configured` | endpoint set, `AI_ASSISTANT_MODEL` empty | set the model alias |
| `embedding_not_configured` | `EMBEDDING_BACKEND=disabled` | choose a backend |
| `embedding_backend_not_production_ready` | `deterministic-fake` is selected | switch to a real model, then rebuild the index |
| `embedding_backend_misconfigured` | e.g. `openai-compatible` with no URL or no model | complete the `EMBEDDING_*` settings |
| `rag_index_unavailable` | no active generation | build the index |
| `rag_index_incompatible` | the index was built by a different backend/model/width | rebuild the index |
| `database_unavailable` | PostgreSQL is unreachable | the index question is unanswerable until it is back |

A component can be `ready`, `degraded`, `not_configured` or `unavailable`.
`degraded` exists for the one case that would otherwise have to be called ready:
something that works and whose output is not fit for the purpose.

**No endpoint and no credential appears in that response**, in any form. The API
is unauthenticated, so what a diagnostic may say is deliberately narrower than
what it knows.

## 3. `deterministic-fake` is not a search engine

It hashes text into a vector. The same text always yields the same vector, which
is exactly what is needed to prove the index carries the right rows to the right
places — and it says nothing whatsoever about relevance. It cannot rank "restart
the broker" above "renew the certificate", so a corpus built with it returns
top-k rows in an order no reader would call meaningful.

It is the right backend for tests and the wrong one for a demo. Readiness reports
it as `degraded` rather than `ready` for that reason.

## 4. Configuring a real embedding backend

`EMBEDDING_BACKEND=openai-compatible` calls `POST <base>/v1/embeddings` with
`{"model": ..., "input": [...]}` — the body LiteLLM, vLLM, Ollama and
text-embeddings-inference all accept.

```dotenv
EMBEDDING_BACKEND=openai-compatible
EMBEDDING_BASE_URL=<the embedding service>
EMBEDDING_MODEL=<the model to embed with>
EMBEDDING_API_KEY=<only if the service requires one>
```

Optional: `EMBEDDING_DIMENSION`, `EMBEDDING_BATCH_SIZE`,
`EMBEDDING_TIMEOUT_SECONDS`.

**The width is discovered, not configured.** On first use the backend embeds one
short probe string to learn how wide the vectors are and what model answered.
`EMBEDDING_DIMENSION`, if set, is a *cross-check*: a value that disagrees with
the service fails loudly rather than being preferred, because the pgvector column
accepts any width and a wrong one would silently define a vector space nothing
else is comparable to.

The endpoint is held to the same host policy as the gateway — see
[`../architecture/AI_DEPLOYMENT_PROFILES.md`](../architecture/AI_DEPLOYMENT_PROFILES.md).
Embedding inputs are the searchable text of real changes and incidents, so an
endpoint that may not receive a classification prompt may not receive them
either.

## 5. Changing the backend means rebuilding the index

A generation records the backend, the model, the model version, the vector
width, the document convention and the chunking rule, together as one
compatibility key. Retrieval re-proves that key in the same statement as the
search, and **refuses** when it does not match: a similarity score computed
between two embedding spaces is a plausible number with nothing behind it.

So switching from `deterministic-fake` to a real model does not degrade search
quality — it stops search, visibly, with `rag_index_incompatible`. Rebuild:

```bash
cd backend
python -m app.jobs.build_search_index --confirm
```

The build writes into a **new** generation and activates it atomically, so the
old one keeps answering until the new one is complete. See
[`SEARCH_INDEX.md`](SEARCH_INDEX.md) for the full lifecycle, the reconciliation
pass and the rollback candidate.

## 6. Configuring the gateway

Two roles, and they may be two gateways. The assistant is interactive and
latency-bound; the classifier runs inside a synchronisation page and is
throughput-bound, and a local deployment routinely serves them from different
processes.

```dotenv
AI_LLM_GATEWAY_TYPE=litellm

AI_ASSISTANT_BASE_URL=<the gateway that phrases answers>
AI_ASSISTANT_MODEL=<its model>
AI_ASSISTANT_API_KEY=<only if it requires one>

AI_CLASSIFIER_BASE_URL=<the gateway that classifies changes>
AI_CLASSIFIER_MODEL=<its model>
AI_CLASSIFIER_API_KEY=<only if it requires one>
```

`AI_LLM_BASE_URL` and `AI_LLM_API_KEY` remain as the shared fallback, for a
deployment where the two really are one gateway. A per-capability endpoint
always wins.

**A key is resolved beside its URL, never independently.** A role that names its
own endpoint and no key of its own sends *no* credential rather than the shared
gateway's — sending one service's key to another is worse than sending none, and
it fails as a 401 rather than as a missing header, which is much harder to read.

One being configured says nothing about the other: readiness reports the
assistant's, and the classifier simply does not run without its own.

Every configured endpoint faces the same host policy, and the error names the
variable to fix rather than the shared one.

Under `DEPLOYMENT_PROFILE=development`, a loopback endpoint needs no further
consent. An external one needs `AI_ALLOW_EXTERNAL_DEV=true` — setting a URL is
never consent by itself. It needs nothing else: `AI_DATA_POLICY` used to be
required to say `synthetic_only` here, and Phase 15.1 removed that, because it
made a statement about the *data* into a startup-time permission for an
*endpoint*. Under `company`, the endpoint must be https and its host must
appear in `AI_INTERNAL_HOST_ALLOWLIST`; there is no allow-all fallback.

## 6a. Content policy does not gate the AI runtime

CloudVision briefly refused to classify a development deployment's records
unless it declared them invented and pointed at loopback. **Phase 15.1 removed
that**, for two reasons.

It blocked a correctly configured runtime over what its records were said to
contain - a model, an endpoint and a corpus, with a flag about the corpus
standing between them. And it bound exactly one of three capabilities: the
assistant already sent the same `short_description` and `description` to the
same service as retrieved evidence, and the embedding backend sent the entire
corpus, neither of them checked. A rule one path enforces and two ignore is not
a boundary.

What decides whether a capability runs is now only this: **is an endpoint
configured, and is a model named**. Which content may go where is settled when
the endpoint is chosen, not re-litigated per record at runtime.

`AI_DATA_POLICY` and `AI_DEVELOPMENT_DATA_IS_SYNTHETIC` remain as
**declarations**. They record what a deployment believes it holds, they appear
in the startup summary, and they gate nothing. Existing `.env` files keep
loading unchanged.

What did **not** change:

- an external endpoint still needs `AI_ALLOW_EXTERNAL_DEV=true`. A URL is not
  an intention, and that is this flag's remaining purpose - it guards against
  an accidental endpoint, never against content;
- company mode still requires https and an allowlisted host;
- credentials still may not ride in a URL;
- an empty `*_API_KEY=` still means no key, not an empty one.

## 6b. Every Change has a category

The ChangeForge cutover writes `תחזוקה` into `db_change_type` the moment a
Change becomes eligible, with a current classification row whose status is
`pending_default`. That default is load-bearing - a NULL column cannot express
"eligible but not yet classified".

**Phase 15.1 made it the effective category.** An activity nothing has
classified reads as `תחזוקה`, and so does one whose every attempt was
rejected. There is no `לא סווג` bucket on any surface: an operator asking which
activities are maintenance wants a usable number for every team, and a bucket
meaning "we do not know" is not one they can act on.

One expression, `effective_change_type()`, answers for all three surfaces - the
type dashboard, the assistant's structured filters and groupings, and the
Change search document - so a count, a breakdown and a semantic search of the
same word describe the same population. Before this, each decided separately
and they could disagree.

**Provenance is untouched.** `change_classifications` still records whether a
given `תחזוקה` was a model's conclusion or a default;
`has_pending_default_classification()` reads exactly that. Nothing rewrites
history to make the effective value true. The product now asks "what category
is this activity", and provenance answers the different question of "did a
model say so".

## 7. What the assistant will and will not say

The answer comes from retrieved CloudVision evidence, and the prompt is short
because the constraints that matter are enforced in code afterwards:

- the model may cite only evidence the backend supplied — an id it invents is
  dropped, because a citation the backend did not supply is not a weaker source,
  it is not a source;
- a computed number is quoted, never recomputed;
- a reply that does not parse is **not shown**, and is reported as
  `invalid_model_response` rather than displayed as prose;
- an empty evidence package is answered with "CloudVision has nothing that
  answers this", not with general knowledge.

Six statuses distinguish the ways a turn can end without a grounded answer.
`no_evidence` (searched, matched nothing) and `retrieval_unavailable` (could not
search at all) are deliberately different: telling someone their data is empty
when the index was never built is a false statement about their data.

## 8. AI is never a dependency of anything else

| If this fails | Then | And this still works |
|---|---|---|
| the gateway | the assistant cannot phrase answers | ServiceNow synchronisation, every dashboard |
| the embedding service | retrieval reports `embedding_backend_unavailable` | structured answers, every dashboard |
| the classifier's model | `db_change_type` stays as it was | the Change row is still mirrored, the watermark still advances |

Classification runs **after** the synchronisation page has committed, in its own
transaction, and every failure is logged and swallowed. A model that has been
down for a week costs a column of NULLs. It never costs a stalled watermark.

## 9. The classifier is not the assistant

Separate model alias, separate code path, separate contract. Its input is
`short_description` and `description` and nothing else, and its output is one of
seven Hebrew categories. See
[`CHANGE_TYPE_CLASSIFICATION.md`](CHANGE_TYPE_CLASSIFICATION.md).

Worth knowing when reading a Change dashboard: a Change can carry
`db_change_type` without any model having run. The ChangeForge cutover writes a
`pending_default` classification so that "eligible but not yet classified" is
distinguishable from "never activated", and that default is `תחזוקה`. Since
Phase 15.1 that value is shown as the activity's category rather than hidden -
see §6b - so a chart where every team is entirely `תחזוקה` may be reporting a
corpus nobody has classified yet. The distinction is in
`change_classifications`, not in the chart. Running the classifier fills it in:

```bash
cd backend
python -m app.jobs.classify_changes --dry-run
python -m app.jobs.classify_changes --confirm
```

## 10. Troubleshooting

**The page says the assistant cannot answer.** Read
`/api/ai/readiness`. Every reason code above names a condition and a variable.

**Readiness says everything is ready and questions still fail.** Readiness
contacts nothing, deliberately — it reports what is *configured*, and a gateway
that answered a probe a second ago can still fail the next request. A live
failure comes back as `gateway_unavailable` on the turn itself.

**Search returns odd results with a real model.** Check that the active
generation was built by the model now configured: readiness reports
`rag_index_incompatible` when it was not, and there is no path by which two
spaces get compared silently.

**Nothing is retrieved for a question that clearly has records.** Retrieval
applies the question's constraints — team, state, window — against the mirror
before ranking. A question that carried a filter matching nothing retrieves
nothing, which is a correct empty result rather than a search failure.
