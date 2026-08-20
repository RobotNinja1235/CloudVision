# CloudVision — Phase 01 Amendment
## AI Deployment Profiles & LiteLLM Gateway Foundation

Implement this as an **additive amendment to the already accepted Phase 01**.

Do not reopen Phase 01 from scratch.
Do not start the Phase 07 LiteLLM migration yet.
Do not implement embeddings, RAG, or the assistant yet.
Do not start Phase 10 or Phase 11.

## Goal

Add the configuration foundation that allows the same CloudVision codebase to run in two environments:

1. `development` — normal network, where an external LiteLLM-compatible gateway may be used explicitly for synthetic/test data only.
2. `company` — the final closed company network, where external AI is forbidden and LLM access is through an approved internal LiteLLM-compatible gateway.

The company's final embedding path is separate from the LLM gateway. `Multilingual-e5-Large-Instruct` will later be integrated through a pluggable embedding backend in Phase 10.

This amendment must perform **no AI inference and no AI network calls**.

---

## 1. Inspect before changing

Inspect the current repository first, especially:

- current backend settings/config structure
- `.env.example`
- Docker/Compose environment handling
- frontend Vite environment handling
- current Phase 07 local-AI settings/client
- logging/redaction helpers
- secret-scan tests
- README / architecture docs
- any existing environment/profile concept

Reuse existing abstractions where possible.

---

## 2. Deployment profile

Introduce one explicit typed profile:

```text
development
company
```

Recommended setting:

```text
DEPLOYMENT_PROFILE=development
```

Do not infer the profile from hostname, IP, DNS, or internet connectivity.

---

## 3. Shared LiteLLM gateway configuration

Add a generic backend configuration foundation for a LiteLLM-compatible LLM gateway.

Recommended logical settings:

```text
AI_GATEWAY_ENABLED=false
AI_GATEWAY_TYPE=litellm
AI_GATEWAY_BASE_URL=
AI_GATEWAY_API_KEY=
AI_GATEWAY_TIMEOUT_SECONDS=30
AI_GATEWAY_ALLOWED_HOSTS=
AI_NETWORK_POLICY=disabled
AI_DATA_POLICY=synthetic_only
AI_ALLOW_EXTERNAL_GATEWAY=false
AI_CLASSIFIER_MODEL=
AI_ASSISTANT_MODEL=
```

Use the repository's naming/style if it already has conventions.

Do not hard-code any model alias or endpoint into business logic.

Do not add vendor-specific OpenAI/Anthropic/etc. SDK dependencies.

---

## 4. Typed policies

Introduce typed values equivalent to:

```text
AI_NETWORK_POLICY:
- disabled
- external_development
- internal_only

AI_DATA_POLICY:
- synthetic_only
- internal_data_allowed
```

### Development rules

If external AI is enabled in `development`:

```text
AI_NETWORK_POLICY=external_development
AI_ALLOW_EXTERNAL_GATEWAY=true
AI_DATA_POLICY=synthetic_only
```

must all be true.

Reject external-development AI when explicit opt-in is missing.

Reject:

```text
development + external_development + internal_data_allowed
```

This environment is for synthetic/test data only when using an external gateway.

### Company rules

`company` must reject:

```text
AI_NETWORK_POLICY=external_development
AI_ALLOW_EXTERNAL_GATEWAY=true
```

If the AI gateway is enabled in company mode:

```text
AI_NETWORK_POLICY=internal_only
```

and the gateway hostname must be explicitly present in:

```text
AI_GATEWAY_ALLOWED_HOSTS
```

A company hostname may later be configured as:

```text
models.ai-services.company-name
```

but do not hard-code it into application logic.

---

## 5. Internal-host validation

For `internal_only`, validate the parsed URL hostname against the explicit allowlist.

Use exact normalized hostname matching.

Do not rely only on RFC1918 IP checks because the company gateway may use internal DNS.

Do not perform DNS lookup or network access while loading settings.

Reject embedded URL credentials such as:

```text
https://user:password@host/
```

No public URL may be the application default.

---

## 6. Separate embedding-backend foundation

Create separate high-level embedding configuration.

Conceptually:

```text
EMBEDDING_BACKEND_ENABLED=false
EMBEDDING_BACKEND_TYPE=
EMBEDDING_MODEL=
EMBEDDING_ENDPOINT=
```

Important invariant:

```text
LLM gateway configuration != embedding backend configuration
```

Do not implement embedding calls.
Do not choose vector dimensions.
Do not install/download an embedding model.
Do not change pgvector schema.

Phase 10 owns that work.

---

## 7. AI disabled by default

Current CloudVision must still start and work with:

```text
AI_GATEWAY_ENABLED=false
EMBEDDING_BACKEND_ENABLED=false
```

When disabled, no AI URL, key, or model name is required.

This amendment must not break Phases 01–09.

---

## 8. Secret and frontend isolation

`AI_GATEWAY_API_KEY` is backend-only.

It must never:

- be committed
- be logged
- appear in settings repr/error text
- appear in health/status APIs
- be exposed to frontend/Vite

Preserve the accepted Phase 01 rule that only explicit `VITE_*` values reach the frontend.

Add regression coverage for this.

---

## 9. Do not migrate Phase 07 yet

Do not replace the existing Phase 07 classifier transport in this amendment.

The already accepted classifier must remain operational.

A later dedicated **Phase 07 LiteLLM Amendment** will migrate classification to this shared gateway configuration.

Only make tiny compatibility refactors if required for settings imports/compilation.

Do not change classification semantics, confidence, fingerprinting, or history.

---

## 10. Do not change Phase 09

WhatsApp correlation remains deterministic/local and AI-independent.

Do not modify its algorithm for this amendment.

---

## 11. Documentation

Create:

```text
docs/architecture/AI_DEPLOYMENT_PROFILES.md
```

Document:

```text
Development
- external LiteLLM-compatible gateway may be explicitly enabled
- synthetic/test data only
- external use disabled by default

Company
- external AI forbidden
- approved internal LiteLLM-compatible gateway
- explicit hostname allowlist
- internal data allowed according to company policy

Embeddings
- separate pluggable backend
- actual implementation deferred to Phase 10
```

Also document the future flow:

```text
Phase 07 Amendment -> classifier uses shared LiteLLM gateway
Phase 10           -> pluggable embeddings
Phase 11           -> assistant uses shared LiteLLM gateway
Phase 23           -> closed-network hardening
Phase 25           -> exact company network/model cutover
```

Add to `PHASES.md`:

```text
Phase 25 — Company Network & AI Platform Cutover
```

Do not implement Phase 25 now.

Add only a small architecture amendment to `PROJECT_SPEC.md`; do not rewrite completed historical phases.

---

## 12. `.env.example`

Add safe placeholders equivalent to:

```dotenv
DEPLOYMENT_PROFILE=development

AI_GATEWAY_ENABLED=false
AI_GATEWAY_TYPE=litellm
AI_GATEWAY_BASE_URL=
AI_GATEWAY_API_KEY=
AI_GATEWAY_TIMEOUT_SECONDS=30
AI_GATEWAY_ALLOWED_HOSTS=
AI_NETWORK_POLICY=disabled
AI_DATA_POLICY=synthetic_only
AI_ALLOW_EXTERNAL_GATEWAY=false
AI_CLASSIFIER_MODEL=
AI_ASSISTANT_MODEL=

EMBEDDING_BACKEND_ENABLED=false
EMBEDDING_BACKEND_TYPE=
EMBEDDING_MODEL=
EMBEDDING_ENDPOINT=
```

No real token.

No public AI URL as a default.

---

## 13. Mandatory tests

Add tests proving:

1. AI-disabled defaults load with no URL/key/model.
2. Development external AI requires explicit opt-in.
3. Development external AI requires `synthetic_only`.
4. Valid explicitly enabled development external URL is accepted without making a network request.
5. Company profile rejects external-development mode.
6. Company internal mode accepts only an allowlisted hostname.
7. Non-allowlisted company hostname is rejected.
8. URL-embedded credentials are rejected.
9. API key is redacted from repr/log/error surfaces.
10. Backend AI secrets do not reach frontend/Vite.
11. LLM and embedding configuration are independent.
12. Settings/config tests pass with sockets/network blocked.
13. Existing Phase 07/08/current Phase 09 regressions remain green.

---

## 14. Database

No database migration is expected.

If you believe one is required, stop and explain before creating it.

Alembic autogenerate must remain empty.

---

## 15. Verification

Run:

- new profile/config tests
- full backend suite
- Phase 07 regression
- Phase 08 regression
- current Phase 09 regression if available
- Ruff check + format
- frontend lint
- TypeScript check
- frontend tests/build
- Alembic drift check
- secret scan

Explicitly verify:

```text
AI disabled by default
no AI network request
development external mode = explicit + synthetic-only
company external mode impossible
company internal hostname explicitly allowlisted
AI secrets never reach frontend
LLM and embeddings remain separate abstractions
no DB migration
Phase 07 not migrated yet
Phase 10/11 not started
```

---

## Required completion report

Return:

```markdown
## Phase 01 AI Gateway Amendment completed

### Deployment profiles
- Supported profiles:
- Default profile:
- Existing settings integration:

### LLM gateway foundation
- Gateway type:
- Enabled default:
- Network policies:
- Data policies:
- External-development opt-in:
- Company allowlist behavior:
- URL validation:

### Embedding foundation
- Separate backend config:
- Actual embedding implemented:
- Model/dimension selected:

### Secrets/frontend
- API-key handling:
- Redaction:
- Frontend exposure:
- Secret scan:

### Existing-phase impact
- Phase 07 changed:
- Phase 08 changed:
- Phase 09 changed:
- Database migration:

### Documentation
- architecture doc:
- README:
- PROJECT_SPEC:
- PHASES:
- Phase 25 added:

### Tests
- new profile/config tests:
- backend total:
- Phase 07 regression:
- Phase 08 regression:
- Phase 09 regression:
- frontend:
- lint/type/build:
- Alembic drift:

### Next step
- Phase 07 LiteLLM Amendment ready: YES / NO
- blockers:
```

Do not start the Phase 07 LiteLLM Amendment until this amendment is reviewed and accepted.
