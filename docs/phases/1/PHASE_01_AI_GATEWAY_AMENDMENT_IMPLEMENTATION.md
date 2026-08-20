# CloudVision — PHASE_01_AI_GATEWAY_AMENDMENT_IMPLEMENTATION.md
## Technical expectations for AI Deployment Profiles and Gateway Foundation

This file complements `PHASE_01_AI_GATEWAY_AMENDMENT_PROMPT.md`.

The amendment is intentionally configuration-focused. Do not perform inference.

# 1. Recommended structure

Use current repository conventions. Conceptually:

```text
backend/app/core/
├─ config.py
└─ ai_policy.py

backend/app/services/ai/
├─ __init__.py
├─ gateway_types.py
└─ embedding_types.py

docs/architecture/
└─ AI_DEPLOYMENT_PROFILES.md
```

Do not introduce a vendor SDK merely for configuration.

# 2. Typed settings

Conceptual types:

```python
class DeploymentProfile(str, Enum):
    DEVELOPMENT = "development"
    COMPANY = "company"
```

```python
class LLMGatewaySettings(BaseModel):
    gateway_type: Literal["litellm"] = "litellm"
    base_url: AnyHttpUrl | None = None
    api_key: SecretStr | None = None
    classifier_model: str | None = None
    assistant_model: str | None = None
```

```python
class EmbeddingBackendSettings(BaseModel):
    backend: str = "disabled"
    model: str | None = None
    base_url: AnyHttpUrl | None = None
```

Names may differ to match the existing config module.

# 3. Policy validation belongs near configuration

Do not scatter deployment-policy checks across classification/RAG services.

One central policy component should answer questions such as:

```text
Is an external LLM endpoint permitted under this profile?
Is the company hostname allowlisted?
Is external development explicitly enabled?
Is the external development data policy synthetic-only?
```

Later phases consume validated settings.

# 4. Development policy

Safe default:

```text
DEPLOYMENT_PROFILE=development
AI_ALLOW_EXTERNAL_DEV=false
AI_DATA_POLICY=synthetic_only
```

An external URL must not become usable merely because `AI_LLM_BASE_URL` is set.

Require opt-in.

# 5. Company policy

Company mode should validate hostname against an explicit configured allowlist.

Avoid weak checks such as:

```python
"company-name" in hostname
```

Use normalized hostname equality or deliberate suffix rules with dot-boundary semantics.

Example:

```text
allowed: models.ai-services.company-name
not allowed: models.ai-services.company-name.attacker.example
```

If suffixes are supported, define them explicitly and test boundary behavior.

# 6. URL credential safety

Reject or sanitize URLs containing embedded userinfo such as:

```text
https://user:password@host/
```

Prefer credentials in `SecretStr`/headers later.

Never include secret-bearing URLs in repr or logs.

# 7. No DNS-as-trust shortcut

Do not trust an endpoint simply because DNS currently resolves to an RFC1918 address.

The company policy should be based on approved configured host identity; network routing/firewall is a second layer enforced in Phase 23/25.

This avoids DNS rebinding and environment-dependent validation.

# 8. LLM gateway protocol

A minimal protocol may be defined now if useful:

```python
class LLMGateway(Protocol):
    ...
```

But do not implement `chat()`, `classify()`, or HTTP calls in this amendment unless an interface method is required for type structure and remains uninvoked.

The Phase 07 amendment will adapt the classifier.
Phase 11 will use the gateway for assistant generation.

# 9. Embedding protocol

Likewise, define the conceptual boundary without implementing vector generation:

```python
class EmbeddingBackend(Protocol):
    ...
```

Phase 10 owns:
- actual embedding calls
- vector dimensions
- pgvector storage/indexes
- embedding provenance
- rebuild policy

# 10. Configuration names

Prefer a consistent namespace such as:

```text
DEPLOYMENT_PROFILE
AI_LLM_GATEWAY_TYPE
AI_LLM_BASE_URL
AI_LLM_API_KEY
AI_CLASSIFIER_MODEL
AI_ASSISTANT_MODEL
AI_ALLOW_EXTERNAL_DEV
AI_DATA_POLICY
AI_INTERNAL_HOST_ALLOWLIST
EMBEDDING_BACKEND
EMBEDDING_MODEL
EMBEDDING_BASE_URL
```

Do not retain duplicate old names indefinitely unless backward compatibility is truly required.

If old Phase 07 names currently exist, this amendment may add a clearly documented temporary compatibility mapping, but the Phase 07 amendment should complete the migration to the shared settings.

# 11. Secret types

Use Pydantic `SecretStr` or repository equivalent for the AI key.

Tests should prove:

```text
repr(settings)
logs
validation errors
sanitized config
```

do not expose the raw secret.

# 12. Startup behavior

Configuration construction must not instantiate an HTTP client that performs discovery/model listing.

No:

```text
GET /models
POST /chat/completions
DNS reachability probe
embedding probe
```

during startup.

# 13. Health endpoint

The base application health endpoint remains infrastructure health.

Do not make overall `/api/health` fail because an AI model is absent during this foundation amendment.

Later explicit readiness can distinguish:
- core app ready
- AI gateway configured
- AI service reachable

# 14. Tests should discriminate policy layers

Mutation-sensitive tests should prove:

- removing external-dev opt-in check fails
- removing synthetic-only check fails
- removing company-host allowlist check fails
- weakening host equality to substring fails
- exposing secret repr fails
- triggering a network call on startup fails
- weakening ServiceNow method restrictions fails

# 15. Documentation consistency

`PROJECT_SPEC.md` should describe:
- environment-aware AI
- LiteLLM LLM gateway
- separate embedding backend
- development vs company policies
- Phase 25 cutover

`PHASES.md` should record:
- Phase 01 amendment
- Phase 07 amendment
- updated Phase 10
- updated Phase 11
- updated Phase 23
- new Phase 25

`DATABASE_MODEL.md` should state this amendment has no relational migration.

`DATA_DICTIONARY.md` must not be hand-edited. If models did not change, it should remain unchanged.

# 16. End state

After this amendment:

```text
configuration knows WHERE AI may run
configuration knows WHICH capability is LLM vs embedding
company mode cannot accidentally point at public AI
development external AI is explicit and synthetic-only
no AI request has been made yet
no schema changed
ServiceNow remains GET-only
```

The next step is the Phase 07 LiteLLM Amendment.
