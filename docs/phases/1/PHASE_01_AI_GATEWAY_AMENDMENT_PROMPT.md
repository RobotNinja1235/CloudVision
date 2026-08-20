# CloudVision — PHASE_01_AI_GATEWAY_AMENDMENT_PROMPT.md
## AI Deployment Profiles and Gateway Foundation

This is a **formal amendment to completed Phase 01** introduced after Phase 09.

Implement this amendment only.

Do not start the Phase 07 LiteLLM amendment.
Do not start Phase 10.
Do not perform model inference.

Before changing code, inspect the current repository and the updated general documents:

- `PROJECT_SPEC.md`
- `PHASES.md`
- `DATABASE_MODEL.md`
- `DATA_DICTIONARY.md`
- `.env.example`
- current Pydantic/settings implementation
- current HTTP/network security helpers
- Phase 07 `change_classification` model abstraction
- existing health/readiness behavior
- secret-scan tests
- ServiceNow GET-only enforcement tests

The current repository is the source of truth for names and conventions.

# 1. Goal

Create the configuration and policy foundation that lets the same CloudVision codebase run in two environments:

```text
development
→ regular internet network
→ optional external LiteLLM-compatible test gateway
→ synthetic/test data only

company
→ closed company network
→ approved internal LiteLLM-compatible gateway
→ local company embedding backend
→ no public-internet dependency
```

This amendment establishes contracts and safety boundaries only.

It must make **zero LLM inference calls and zero embedding calls**.

# 2. Deployment profile

Add an explicit deployment profile, at minimum:

```text
development
company
```

Use a typed enum/settings model.

Recommended environment variable:

```text
DEPLOYMENT_PROFILE=development
```

Do not infer the deployment profile from hostname, internet availability, or whether a secret happens to exist.

Invalid profile values must fail startup/settings validation clearly.

# 3. Separate LLM and embedding capabilities

Create separate configuration/contracts:

```text
LLMGatewayConfig
EmbeddingBackendConfig
```

or repository-equivalent names.

They are not the same subsystem.

The intended architecture is:

```text
CloudVision
├─ LLMGateway
│  └─ LiteLLM-compatible HTTP API
└─ EmbeddingBackend
   └─ pluggable; implemented in Phase 10
```

Do not force the embedding backend through LiteLLM.

# 4. LiteLLM-compatible LLM gateway configuration

Add configuration fields conceptually equivalent to:

```text
AI_LLM_GATEWAY_TYPE=litellm
AI_LLM_BASE_URL=
AI_LLM_API_KEY=
AI_CLASSIFIER_MODEL=
AI_ASSISTANT_MODEL=
```

Model fields may remain optional/unused until their owning phases.

Do not hard-code model names into business logic.

The planned company roles are documented only for future phases:

```text
classifier: qwen3.6-27B-FP8
assistant: OpenAI gpt-oss--120b
```

Actual LiteLLM aliases are validated in Phase 25.

# 5. Development external gateway policy

Development may use an external LiteLLM-compatible endpoint only when explicitly enabled.

Recommended settings:

```text
AI_ALLOW_EXTERNAL_DEV=false
AI_DATA_POLICY=synthetic_only
```

Default must be external AI disabled.

If development is configured with a public/external AI URL:

- require explicit opt-in
- require `synthetic_only` policy
- reject a missing/unsafe policy
- never silently downgrade the policy

The current public compatibility endpoint may be used manually later for testing, but do not hard-code it as a required dependency and do not call it in this amendment.

# 6. Company endpoint policy

Company profile must reject accidental public/external AI endpoints.

Provide an explicit internal-host allowlist mechanism, conceptually:

```text
AI_INTERNAL_HOST_ALLOWLIST=models.ai-services.company-name
```

The exact production value remains environment configuration.

Requirements:

- parse/validate the URL
- require HTTPS unless an explicitly documented internal exception is later approved
- hostname must match the configured internal allowlist/policy
- credentials must never appear in logs/errors
- do not resolve an unknown/public hostname and simply assume it is private
- do not use a permissive `allow_all` fallback in company mode

Do not hard-code company credentials.

# 7. Embedding configuration foundation

Add only the generic settings contract needed by Phase 10, e.g.:

```text
EMBEDDING_BACKEND=disabled
EMBEDDING_MODEL=
EMBEDDING_BASE_URL=
```

Do not implement embeddings yet.

Document the intended company target:

```text
Multilingual-e5-Large-Instruct
```

The actual runtime transport and vector dimension are intentionally deferred to Phase 10 / Phase 25.

# 8. No inference on startup

Settings loading, FastAPI startup, `/api/health`, migrations, CLI imports and tests must not call:

- LiteLLM
- an LLM
- an embedding model
- a public endpoint

This amendment validates configuration only.

If later readiness endpoints need AI probes, they must be explicit and bounded in later phases.

# 9. ServiceNow isolation must remain intact

Do not weaken the accepted rule:

```text
ServiceNow outbound operations = GET only
```

The fact that LiteLLM later uses HTTP POST must not cause a test or helper to interpret "POST is now allowed" globally.

Network-method policy must remain adapter/service scoped.

Add a regression test proving:

- AI gateway configuration may describe a future POST-based API
- ServiceNow still has no POST/PATCH/PUT/DELETE capability

# 10. Secrets

AI secrets are backend-only.

Never:

- commit `AI_LLM_API_KEY`
- include it in `.env.example` as a real value
- log it
- expose it through frontend `VITE_*`
- return it in health/config APIs
- include Authorization headers in exception text

`.env.example` contains placeholders only.

# 11. Sanitized configuration diagnostics

If the project already exposes safe configuration diagnostics, they may show:

```text
deployment profile
gateway type
gateway configured yes/no
sanitized hostname
embedding backend type
```

They must not show:

```text
API keys
Authorization header
passwords
full credential-bearing URLs
```

Do not add a public config endpoint solely for this amendment unless repository conventions already require one.

# 12. No database migration

This amendment is expected to require no SQLAlchemy model or Alembic change.

Verify:

```text
Alembic autogenerate = empty
```

Do not add a database table for deployment settings or API secrets.

`DATA_DICTIONARY.md` is generated from models and should remain unchanged if no model changes occur.

# 13. Documentation

Create:

```text
docs/architecture/AI_DEPLOYMENT_PROFILES.md
```

Document:

- why there are two profiles
- development external-gateway safety
- synthetic/test-only restriction
- company internal-only rule
- LLM gateway vs embedding backend separation
- future Phase 07 amendment
- future Phase 10 embedding backend
- future Phase 11 assistant
- Phase 23 hardening
- Phase 25 company cutover
- secret handling
- no startup inference

Update `.env.example` with placeholders.

Ensure updated `PROJECT_SPEC.md`, `PHASES.md`, and `DATABASE_MODEL.md` remain consistent.

Do not manually edit generated `DATA_DICTIONARY.md`.

# 14. Tests

At minimum test:

A. `development` profile loads with AI disabled.

B. `company` profile loads with correctly allowlisted internal URL.

C. Invalid deployment profile rejected.

D. External development URL + `AI_ALLOW_EXTERNAL_DEV=false` rejected.

E. External development URL + opt-in but non-synthetic data policy rejected.

F. External development URL + opt-in + `synthetic_only` accepted.

G. Company profile + public/external URL rejected.

H. Company profile + hostname outside allowlist rejected.

I. API key never appears in settings repr/logging/sanitized diagnostics.

J. Frontend env exposure remains limited to approved `VITE_*` variables and does not include AI secrets.

K. Settings import/startup/health makes zero AI/network calls.

L. ServiceNow write-method guard remains intact.

M. No database schema change; Alembic drift empty.

N. Existing Phase 01–09 regression suite remains green.

# 15. Completion report

Return:

```markdown
## Phase 01 AI Gateway Amendment completed

### Deployment profiles
- values:
- default:
- validation:

### LLM gateway foundation
- interface/config:
- LiteLLM compatibility:
- external-development policy:
- company internal-host policy:
- startup network calls:

### Embedding foundation
- interface/config:
- current implementation:
- company target:
- deferred items:

### Secrets and logging
- env variables:
- frontend exposure:
- sanitized diagnostics:

### ServiceNow regression
- GET-only enforcement:

### Database
- migrations:
- Alembic drift:
- DATA_DICTIONARY change:

### Documentation
- files:

### Tests
- focused:
- backend total:
- frontend:
- lint/type/build:

### Next step
- Phase 07 LiteLLM Amendment readiness: YES / NO
- blockers:
```

Do not start the Phase 07 amendment.
Do not start Phase 10.
