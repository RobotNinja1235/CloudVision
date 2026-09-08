# AI Deployment Profiles

Where CloudVision is allowed to send text for inference, and why that is
configuration rather than code.

This document covers the **Phase 01 AI Gateway Amendment**: the profiles, the
policy, and the two capability contracts. No inference happens yet. Nothing
in this amendment opens a socket.

---

## 1. Why there are two profiles

The same codebase runs in two environments that differ in exactly one way
that matters:

```text
development
├─ regular network
├─ an external LiteLLM-compatible test gateway MAY be used
├─ only on explicit opt-in
└─ only with synthetic/test data

company
├─ closed network
├─ approved internal LiteLLM service only
├─ local embedding backend
└─ no public-internet dependency
```

The difference decides whether a customer's change description may leave the
building. That makes `DEPLOYMENT_PROFILE` a **security boundary**, not a
convenience flag — and it is why the profile is never inferred.

Not from a hostname. Not from whether the internet answers. Not from whether
a key happens to be set. Every one of those makes the boundary depend on the
environment it exists to constrain: a laptop that loses Wi-Fi would "become"
the company profile, and a company host with a stale key would "become"
development. It is configured, or the process does not start.

---

## 2. Two capabilities, not one subsystem

```text
CloudVision
├─ LLMGateway
│  └─ LiteLLM-compatible HTTP API
└─ EmbeddingBackend
   └─ pluggable; implemented in Phase 10
```

They are separate contracts on purpose. In the intended company deployment
the LLMs are reached through the internal LiteLLM service while text
embeddings come from a locally deployed `Multilingual-e5-Large-Instruct`.
Forcing the embedding model through LiteLLM because the LLMs use it would
couple two things with no reason to move together — and would make local
embedding depend on the gateway being up.

| | LLM gateway | Embedding backend |
|---|---|---|
| Transport | LiteLLM-compatible HTTP | pluggable, decided in Phase 10 |
| Configured by | `AI_LLM_*` | `EMBEDDING_*` |
| Contract | [`gateway_types.py`](../../backend/app/services/ai/gateway_types.py) | [`embedding_types.py`](../../backend/app/services/ai/embedding_types.py) |
| Implemented in | Phase 07 amendment (classifier), Phase 11 (assistant) | Phase 10 |

LiteLLM-compatible means an OpenAI-shaped `/chat/completions`. That is a
**wire format, not a vendor commitment**. No business logic may branch on a
provider, a model alias, a URL, or an embedding dimension.

---

## 3. The policy

One component answers every question:
[`app/core/ai_policy.py`](../../backend/app/core/ai_policy.py). Deployment
policy is not scattered across the classifier and the retrieval pipeline,
because a rule enforced in three places is a rule that will eventually be
enforced in two.

It runs during **settings validation**, so a misconfigured endpoint stops the
process at start-up. Discovering that an endpoint was never approved on the
first classification request would mean discovering it after the first record
had already been sent.

### One axis decides, the other declares

`DEPLOYMENT_PROFILE` and `AI_DATA_POLICY` answer different questions, and only
one of them is answered by refusing something:

| | Question | Values | Enforced? |
|---|---|---|---|
| `DEPLOYMENT_PROFILE` | **Where** does CloudVision run, and which endpoints may it be pointed at? | `development`, `company` | yes, at start-up |
| `AI_DATA_POLICY` | **What** does this deployment say its records contain? | `synthetic_only`, `company_internal_allowed` | no |

Until Phase 15.1 they combined into a permission: the data policy had to say
`company_internal_allowed` before the classifier would run, and had to say
`synthetic_only` before an external development endpoint could be configured.
Both were removed. A statement about data cannot answer a question about a
URL, and using it as one blocked correctly configured runtimes over what their
records were *said* to contain — in a development deployment, over a field an
operator had simply left at its default.

`Settings.ai_declares_company_data` still exists and still combines the two,
because a company deployment that has declared real content permitted is worth
seeing in a startup summary. It is read by no runtime path. Nothing decides
whether a request may be made from a declaration about data; that is settled by
which endpoints and models are configured.

`synthetic_only` stays valid in **both** profiles — a company deployment
running a synthetic smoke test against its internal gateway is ordinary — and
now so does `company_internal_allowed` in `development`, which is simply an
operator saying what they have loaded.

### Development

| Endpoint | Result |
|---|---|
| loopback (`127.0.0.1`, `localhost`, `::1`) | allowed, no opt-in needed |
| a host in `AI_INTERNAL_HOST_ALLOWLIST` | allowed, no opt-in needed |
| anything else, `AI_ALLOW_EXTERNAL_DEV=false` | **refused** |
| anything else, `AI_ALLOW_EXTERNAL_DEV=true` | allowed, whatever the data policy says |

**Setting the URL is not consent.** An external endpoint requires a separate,
deliberate switch — and that switch is the whole of the rule. The external
gateway exists to exercise CloudVision's API contract and workflow; keeping
company records away from it is an operator's judgement, stated here and not
enforced by a settings field.

### Company

| Condition | Result |
|---|---|
| `AI_INTERNAL_HOST_ALLOWLIST` empty | **refused** |
| scheme is not `https` | **refused** |
| host not matched by the allowlist | **refused** |
| host matched by the allowlist | allowed |

There is **no allow-all fallback**. An empty allowlist means nobody has said
which endpoint is approved, and "allow everything" is the one answer that
must never be a default.

The data policy is **not consulted here**, and since Phase 15.1 it is not
consulted anywhere. A company deployment running a synthetic smoke test
against its internal gateway is an ordinary thing to want, and refusing
`synthetic_only` would use a data declaration to guess which `.env` file
somebody copied — which is the endpoint policy's job, not this field's.

`AI_ALLOW_EXTERNAL_DEV` has no meaning in company mode. Company is not
development with a switch: an external endpoint is refused whatever the data
policy says and whatever the opt-in flag says.

---

## 4. Three things the policy refuses to do

### It does not trust DNS

An endpoint is **not** approved because its name currently resolves to an
RFC1918 address. That is a DNS-rebinding hole, and it makes validation depend
on where the process happens to be running rather than on what was approved.

Approval is configured identity. Network routing and firewalling are a
separate layer, enforced in Phase 23 and Phase 25.

> **Closed.** The Phase 07 classifier used to carry
> `validate_endpoint_policy()`, which resolved hostnames and trusted a private
> answer. The Phase 07 LiteLLM amendment removed it; the classifier consumes
> this policy's result instead. Tests fail if `getaddrinfo`, a private-address
> check, or a second host allowlist reappears in that package.

### It does not match substrings

```text
allowed:     models.ai-services.company-name
NOT allowed: models.ai-services.company-name.attacker.example
```

`"company-name" in hostname` accepts the second. Comparison is normalised
equality — case-folded, trailing root dot stripped — or a suffix rule written
with a leading dot so it can only match at a label boundary:

```text
.ai-services.example   matches  a.b.ai-services.example
                       matches  models.ai-services.example
                   NOT matches  notai-services.example
                   NOT matches  ai-services.example
```

### It does not accept credentials in a URL

`https://user:token@host/` is refused outright. A credential in a URL ends up
in logs, exception text, metrics labels and error pages. Keys belong in
`AI_LLM_API_KEY` as a `SecretStr` and travel in a header.

---

## 5. No inference, anywhere, yet

Settings loading, FastAPI startup, `/api/health`, migrations, CLI imports and
the test suite make **zero** AI calls. Specifically none of:

```text
GET  /models          POST /chat/completions
DNS reachability probe    embedding probe
```

The contracts in `app/services/ai/` are `Protocol` declarations with no
implementation. That is the point: it lets configuration and policy be
finished, tested and reviewed before a single change description is sent
anywhere.

`/api/health` remains **infrastructure** health. It does not fail because a
model is absent — dashboards, ingestion and synchronisation are all fully
operable with no AI configured at all. A later phase may add an explicit,
bounded AI readiness check that distinguishes *core ready* from *gateway
configured* from *service reachable*.

---

## 6. Secrets

`AI_LLM_API_KEY` is backend-only and is registered in `SECRET_ENV_KEYS`.

| Never | Enforced by |
|---|---|
| committed | `.env.example` holds placeholders only |
| in `repr()` / `str()` | `SecretStr` |
| in sanitized diagnostics | `safe_summary()` reports scheme + host only |
| exposed as `VITE_*` | a test pins the frontend example to `VITE_API_BASE_URL` |
| in an error message | the policy strips userinfo before it can be echoed |

`safe_summary()` reports the profile, gateway type, whether a gateway is
configured, a sanitized `scheme://host[:port]`, the opt-in flag, the data
policy and the embedding backend. The **path is dropped**, because a gateway
URL can carry a deployment key in it.

---

## 7. ServiceNow is unaffected

LiteLLM uses `POST`. ServiceNow remains **GET-only**.

Network-method policy is adapter-scoped, so "POST is allowed" can never
become a global statement. `ServiceNowClient` exposes no `post`, `patch`,
`put` or `delete`, its transport refuses them before any network I/O, and a
regression test asserts that configuring a POST-based AI gateway grants
ServiceNow nothing.

---

## 8. Configuration reference

| Variable | Default | Meaning |
|---|---|---|
| `DEPLOYMENT_PROFILE` | `development` | `development` or `company` |
| `AI_LLM_GATEWAY_TYPE` | `litellm` | wire format |
| `AI_LLM_BASE_URL` | *(empty)* | gateway endpoint; empty means none |
| `AI_LLM_API_KEY` | *(empty)* | backend-only secret |
| `AI_CLASSIFIER_MODEL` | *(empty)* | alias, used from the Phase 07 amendment |
| `AI_ASSISTANT_MODEL` | *(empty)* | alias, used from Phase 11 |
| `AI_ALLOW_EXTERNAL_DEV` | `false` | external development opt-in |
| `AI_DATA_POLICY` | `synthetic_only` | `synthetic_only` or `company_internal_allowed`; declarative, gates nothing |
| `AI_INTERNAL_HOST_ALLOWLIST` | *(empty)* | comma separated; exact hosts or `.suffix` rules |
| `EMBEDDING_BACKEND` | `disabled` | Phase 10 implements the rest |
| `EMBEDDING_MODEL` | *(empty)* | company target `Multilingual-e5-Large-Instruct` |
| `EMBEDDING_BASE_URL` | *(empty)* | transport decided in Phase 10 |

### Retired naming

`LOCAL_AI_ENABLED`, `LOCAL_AI_BASE_URL`, `LOCAL_AI_MODEL`,
`LOCAL_AI_TIMEOUT_SECONDS` and `LOCAL_AI_ALLOWED_HOSTS` are **gone**. The
Phase 07 LiteLLM amendment completed the migration: the classifier now reaches
its model through the shared `AI_LLM_*` gateway, and there is one AI
configuration namespace rather than two.

---

## 9. What each later phase owns

| Phase | Adds |
|---|---|
| **07 amendment** | *done* - classifier moved onto the gateway; `LOCAL_AI_*` and the DNS-trust policy retired |
| **10** | embedding calls, vector dimension, pgvector storage and indexes, embedding provenance, rebuild path |
| **11** | Hebrew assistant generation through the gateway |
| **23** | closed-network hardening: enforce `company`, hostname allowlist, DNS/proxy, TLS/CA trust, credential rotation, readiness checks |
| **25** | validate the real internal LiteLLM URL, auth, TLS chain and model aliases; validate the local embedding contract and dimension; re-embed; deliberate reclassification |

Model aliases (`qwen3.6-27B-FP8` for classification, `OpenAI gpt-oss--120b`
for the assistant) are documented intent only. They are validated against the
real gateway in Phase 25 and must never be hard-coded into business logic.

---

## 10. Database

This amendment adds **no migration**. It is configuration and transport
architecture, not a new source or a persisted business fact.

Classification provenance already records the model-facing facts Phase 07
needs (`model_name`, `model_version`, classifier/prompt version, input
fingerprint, status, failure reason). Gateway URLs, API tokens, allowlists
and TLS settings are runtime configuration and must **not** be persisted into
classification rows.

Embedding provenance — model, semantic version, vector dimension, input hash,
index version — belongs to Phase 10.

---

## 11. Related documents

- [`../PROJECT_SPEC.md`](../PROJECT_SPEC.md) — §2.5, §4.1, §7
- [`../PHASES.md`](../PHASES.md) — the amendment execution order
- [`../DATABASE_MODEL.md`](../DATABASE_MODEL.md) — §4.1, why there is no migration
- [`../operations/CHANGE_TYPE_CLASSIFICATION.md`](../operations/CHANGE_TYPE_CLASSIFICATION.md) — the classifier as it stands today
