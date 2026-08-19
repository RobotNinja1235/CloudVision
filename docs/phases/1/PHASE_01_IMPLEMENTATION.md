# CloudVision — PHASE_01_IMPLEMENTATION.md

## Phase 01 — Repository Foundation and Architecture

This document defines the expected implementation for Phase 01.

It is a technical companion to `PHASE_01_PROMPT.md`.

The goal is not to force one exact code listing, but to define enough architectural detail that Claude Code can implement the phase consistently and future phases can build on it safely.

---

# 1. Phase Boundaries

Phase 01 establishes infrastructure only.

It should create:

- application structure
- configuration
- database connectivity
- migrations
- logging
- health checks
- frontend shell
- test tooling
- developer tooling
- documentation

It must not create business-specific source ingestion or analytics.

The repository after this phase should feel intentionally incomplete from a product-feature perspective, but complete as a development platform.

---

# 2. Architecture Decision Summary

Use a modular monolith.

```text
Browser
   |
   v
React + TypeScript
   |
   | HTTP / JSON
   v
FastAPI
   |
   v
PostgreSQL + pgvector-ready
```

Future source systems connect to the backend only:

```text
ServiceNow --read-only--\
WhatsApp files ----------> Backend --> PostgreSQL
Grafana ------read-only--/
```

Future local AI also belongs behind the backend:

```text
Backend --> Local LLM / Local Embeddings
```

The browser must never receive credentials for ServiceNow, Grafana, PostgreSQL, or local model administration.

---

# 3. Recommended File Tree

```text
.
├─ backend/
│  ├─ app/
│  │  ├─ __init__.py
│  │  ├─ api/
│  │  │  ├─ __init__.py
│  │  │  ├─ router.py
│  │  │  └─ routes/
│  │  │     ├─ __init__.py
│  │  │     └─ health.py
│  │  ├─ core/
│  │  │  ├─ __init__.py
│  │  │  ├─ config.py
│  │  │  └─ logging.py
│  │  ├─ db/
│  │  │  ├─ __init__.py
│  │  │  ├─ base.py
│  │  │  ├─ health.py
│  │  │  └─ session.py
│  │  ├─ models/
│  │  │  └─ __init__.py
│  │  ├─ schemas/
│  │  │  └─ __init__.py
│  │  ├─ services/
│  │  │  └─ __init__.py
│  │  ├─ jobs/
│  │  │  └─ __init__.py
│  │  └─ main.py
│  ├─ alembic/
│  │  ├─ versions/
│  │  ├─ env.py
│  │  ├─ README
│  │  └─ script.py.mako
│  ├─ tests/
│  │  ├─ api/
│  │  │  └─ test_health.py
│  │  ├─ core/
│  │  │  └─ test_config.py
│  │  └─ conftest.py
│  ├─ alembic.ini
│  └─ pyproject.toml
├─ frontend/
│  ├─ src/
│  │  ├─ api/
│  │  │  ├─ client.ts
│  │  │  └─ health.ts
│  │  ├─ components/
│  │  ├─ features/
│  │  ├─ hooks/
│  │  ├─ pages/
│  │  │  ├─ HomePage.tsx
│  │  │  └─ NotFoundPage.tsx
│  │  ├─ styles/
│  │  │  └─ global.css
│  │  ├─ types/
│  │  │  └─ health.ts
│  │  ├─ App.tsx
│  │  └─ main.tsx
│  ├─ tests/
│  ├─ package.json
│  ├─ tsconfig.json
│  ├─ vite.config.ts
│  ├─ eslint.config.js
│  └─ .prettierrc
├─ export-input/
│  └─ .gitkeep
├─ scripts/
├─ .env.example
├─ .gitignore
├─ docker-compose.yml
├─ Makefile
├─ PROJECT_SPEC.md
├─ PHASES.md
├─ PHASE_01_PROMPT.md
├─ PHASE_01_IMPLEMENTATION.md
└─ README.md
```

If the existing repository is already structured slightly differently, preserve a clean existing convention instead of performing a destructive reorganization.

---

# 4. Backend Packaging

Use a Python project managed from `backend/pyproject.toml`.

Recommended dependency groups:

## Runtime

```text
fastapi
uvicorn[standard]
sqlalchemy
alembic
psycopg[binary]
pydantic
pydantic-settings
httpx
```

## Development

```text
pytest
pytest-asyncio
pytest-cov
ruff
```

Optional if needed:

```text
asgi-lifespan
```

Avoid adding source-specific SDKs in Phase 01.

ServiceNow and Grafana can be consumed by ordinary HTTP clients in later phases.

---

# 5. Backend Configuration Design

Create:

```text
backend/app/core/config.py
```

Use `BaseSettings`.

Recommended conceptual model:

```python
class Settings(BaseSettings):
    app_name: str = "CloudVision"
    app_env: Literal["development", "test", "production"] = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_log_level: str = "INFO"

    database_url: str

    frontend_origin: str = "http://localhost:5173"

    servicenow_url: str | None = None
    servicenow_username: str | None = None
    servicenow_password: SecretStr | None = None

    grafana_url: str | None = None
    grafana_service_account_token: SecretStr | None = None

    local_llm_base_url: str | None = None
    local_llm_model: str | None = None
    local_embedding_model: str | None = None
```

Implementation details may differ, but preserve these principles:

- credentials use secret-aware types where practical
- no automatic logging/dumping of settings containing secrets
- `.env` loading is allowed in development
- actual OS environment values take precedence
- tests can instantiate settings explicitly
- source credentials are optional until their phase activates them

Use one cached settings accessor rather than instantiating settings in every module.

---

# 6. Database Layer

## 6.1 SQLAlchemy style

Use SQLAlchemy 2.x.

A synchronous engine/session is acceptable and is the recommended simple choice for Phase 01.

Do not introduce async SQLAlchemy unless there is a concrete reason.

Suggested split:

### `db/base.py`

Contains:

- `DeclarativeBase`
- shared SQLAlchemy metadata

### `db/session.py`

Contains:

- engine creation
- `SessionLocal`
- `get_db()` FastAPI dependency

### `db/health.py`

Contains:

- `check_database_health()`
- executes `SELECT 1`
- returns a small typed result or raises an internal database-health exception

Do not put domain models in `session.py`.

---

# 7. Engine Configuration

Recommended behavior:

- `pool_pre_ping=True`
- reasonable connection recycle/timeout settings if needed
- do not print SQL by default
- SQL echo may be enabled only by explicit development configuration

Do not log `DATABASE_URL` because it may contain credentials.

---

# 8. Alembic

Alembic should import the same metadata object used by the application.

In `alembic/env.py`:

- load application settings
- set database URL programmatically
- import `Base.metadata`
- avoid hard-coding a database connection string in `alembic.ini`

## Initial migration

Recommended name:

```text
0001_enable_pgvector
```

Purpose:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

Downgrade can either:

- leave the shared extension installed, or
- remove it only if the project explicitly owns the database

Safer default for a shared/non-ephemeral database:

```text
do not DROP the extension on downgrade
```

Document this decision.

No business tables should exist yet.

---

# 9. Docker Compose Database

Recommended service:

```yaml
services:
  db:
    image: pgvector/pgvector:pg16
```

Use:

- named volume
- healthcheck
- non-production defaults
- exposed local port
- database/user/password configurable through environment

Conceptual example:

```yaml
healthcheck:
  test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER:-cloudvision} -d ${POSTGRES_DB:-cloudvision}"]
  interval: 5s
  timeout: 5s
  retries: 10
```

Do not include any real company credentials.

---

# 10. Health API Design

## Route

```text
GET /api/health
```

## Healthy response

Recommended HTTP status:

```text
200
```

Recommended body:

```json
{
  "status": "ok",
  "service": "cloudvision-api",
  "database": "ok"
}
```

Optional additions:

```text
environment
version
```

Do not expose build secrets or host internals.

## Database failure

Recommended HTTP status:

```text
503 Service Unavailable
```

Example:

```json
{
  "status": "unhealthy",
  "service": "cloudvision-api",
  "database": "unavailable"
}
```

The exception itself should be logged server-side.

Do not return raw connection errors.

---

# 11. API Routing

Use:

```text
backend/app/api/router.py
```

Conceptual structure:

```python
api_router = APIRouter()
api_router.include_router(health.router, tags=["health"])
```

Then in `main.py`:

```python
app.include_router(api_router, prefix="/api")
```

This gives future phases a predictable place to add:

```text
/api/sync
/api/changes
/api/incidents
/api/requests
/api/problems
/api/dci
/api/teams
/api/big-project
/api/ai
```

Do not create empty routes for all of them in Phase 01.

---

# 12. FastAPI Application Lifecycle

`main.py` should:

1. Load settings.
2. Configure logging.
3. Create FastAPI application.
4. Configure CORS.
5. Add safe request middleware if implemented.
6. Include API router.

Do not:

- auto-run Alembic migrations
- auto-import ServiceNow
- auto-start future synchronization
- connect to Grafana
- parse WhatsApp
- start an LLM

Migrations should be an explicit deployment/developer step.

---

# 13. Logging Design

Create `core/logging.py`.

Use Python standard logging with a structured formatter, or a small structured logging dependency if already approved.

Every log event should be capable of containing:

```text
timestamp
level
logger
message
environment
request_id
```

A middleware may generate an opaque request ID and place it in:

```text
X-Request-ID
```

If the incoming request supplies a valid ID, reusing it is optional.

Do not overengineer distributed tracing.

## Redaction

Never log:

```text
Authorization
Cookie
SERVICENOW_PASSWORD
GRAFANA_SERVICE_ACCOUNT_TOKEN
DATABASE_URL
full environment dumps
```

Do not log request bodies by default.

---

# 14. Error Foundation

Use FastAPI defaults for request validation.

For unexpected errors:

- log error with request ID
- return a generic JSON error
- do not expose stack trace in production

Example conceptual payload:

```json
{
  "detail": "Internal server error",
  "request_id": "..."
}
```

Debug stack traces may exist in the developer console during local development but must not be returned by custom API responses.

---

# 15. CORS

Read allowed frontend origin(s) from settings.

Development default:

```text
http://localhost:5173
```

Production must require explicit configuration.

Do not use wildcard origin with credentials.

---

# 16. Frontend Foundation

Use Vite + React + TypeScript.

Recommended runtime dependencies:

```text
react
react-dom
react-router-dom
@tanstack/react-query
```

Recommended development dependencies:

```text
typescript
vite
vitest
@testing-library/react
@testing-library/jest-dom
eslint
prettier
jsdom
```

Do not add charting, drag/drop, calendar, topology, or AI chat packages yet unless the repository already requires them.

---

# 17. Frontend App Bootstrap

`main.tsx` should set up:

- React root
- `BrowserRouter`
- `QueryClientProvider`
- global CSS

Conceptually:

```text
React.StrictMode
  QueryClientProvider
    BrowserRouter
      App
```

Configure TanStack Query with conservative defaults.

For health checks, a small retry count is acceptable.

Do not globally retry every error forever.

---

# 18. Typed API Client

Create:

```text
frontend/src/api/client.ts
```

The base URL comes from:

```text
VITE_API_BASE_URL
```

Recommended normalization:

```text
http://localhost:8000/api
```

The client should:

- build relative URLs
- parse JSON
- throw a typed/generic API error on non-2xx
- not contain credentials
- be small enough to replace/enhance later

Do not scatter `fetch("http://localhost:8000/...")` across components.

---

# 19. Health Query

Create:

```text
frontend/src/api/health.ts
```

Define a type:

```typescript
type HealthResponse = {
  status: "ok" | "unhealthy";
  service: string;
  database: "ok" | "unavailable";
};
```

Use TanStack Query to call the health endpoint.

Do not infer application health purely from HTTP connectivity; display the backend-reported database state.

---

# 20. Home Page

The Phase 01 homepage should be intentionally minimal.

Example content:

```text
CloudVision
Cloud Operations Intelligence

System status
API: Connected
Database: Healthy
```

When loading:

```text
Checking system status…
```

On failure:

```text
Backend unavailable
```

Do not build the final Hebrew dashboard/navigation here.

The overall project will later use Hebrew RTL, but Phase 01 only needs a clean foundation.

It is acceptable to set the HTML application language/direction in a future UI phase.

---

# 21. Frontend Styling

Keep styling minimal.

Use a simple stylesheet.

Requirements:

- readable desktop layout
- accessible contrast
- loading/error states visually distinct
- no attempt to reproduce the later activity calendar screenshot in this phase

Do not spend substantial implementation time on visual polish.

---

# 22. Testing Strategy

## 22.1 Backend unit/API tests

Use FastAPI `TestClient` or HTTPX test transport.

### `test_config.py`

Test:

- defaults
- explicit environment override
- secret fields are not accidentally rendered in a normal string representation if possible

### `test_health.py`

Test healthy path by overriding/mocking DB health function.

Expected:

```text
200
status=ok
database=ok
```

Test failed DB path.

Expected:

```text
503
status=unhealthy
database=unavailable
```

Assert raw DB exception text is absent.

## 22.2 Database integration test foundation

Provide a marker or fixture pattern for integration tests.

Possible options:

- test database from environment
- Testcontainers

Do not require Docker for every unit test.

The developer should be able to run fast unit tests even when PostgreSQL is not running.

## 22.3 Frontend tests

Use mocked network layer or mocked health module.

Test:

- application title appears
- loading state
- healthy status
- error status

No live server dependency.

---

# 23. Ruff Configuration

Configure Ruff in `pyproject.toml`.

Recommended categories:

```text
E
F
I
UP
B
```

Use a consistent line length.

Do not enable hundreds of aggressive rules that create noise.

Formatting should be runnable with:

```bash
ruff format .
```

Lint:

```bash
ruff check .
```

---

# 24. Frontend Lint/Format

Configure ESLint + Prettier.

Scripts should include:

```text
dev
build
test
lint
format
```

A clean Phase 01 repository should have zero lint errors.

---

# 25. Makefile

Recommended targets:

```make
db-up:
	docker compose up -d db

db-down:
	docker compose down

backend-install:
	cd backend && python -m pip install -e ".[dev]"

backend-dev:
	cd backend && uvicorn app.main:app --reload

backend-test:
	cd backend && pytest

backend-lint:
	cd backend && ruff check .

backend-format:
	cd backend && ruff format .

migrate:
	cd backend && alembic upgrade head

frontend-install:
	cd frontend && npm install

frontend-dev:
	cd frontend && npm run dev

frontend-test:
	cd frontend && npm test -- --run

frontend-lint:
	cd frontend && npm run lint

test:
	$(MAKE) backend-test
	$(MAKE) frontend-test
```

Adjust exact commands to the selected package setup.

README must also contain raw commands for Windows users without Make.

---

# 26. `.gitignore`

At minimum ignore:

```text
.env
.env.*
!.env.example

__pycache__/
*.py[cod]
.pytest_cache/
.ruff_cache/
.coverage
htmlcov/

backend/.venv/
.venv/

frontend/node_modules/
frontend/dist/
frontend/coverage/

.vscode/
.idea/

.DS_Store
Thumbs.db
```

Do not ignore `export-input/.gitkeep`.

Later real WhatsApp exports should not be committed.

Add:

```text
export-input/*
!export-input/.gitkeep
```

---

# 27. `.env.example`

The file must not contain the real values from the planning document.

Recommended contents:

```dotenv
# Application
APP_NAME=CloudVision
APP_ENV=development
APP_HOST=0.0.0.0
APP_PORT=8000
APP_LOG_LEVEL=INFO

# PostgreSQL
POSTGRES_DB=cloudvision
POSTGRES_USER=cloudvision
POSTGRES_PASSWORD=local-development-only
POSTGRES_PORT=5432
DATABASE_URL=postgresql+psycopg://cloudvision:local-development-only@localhost:5432/cloudvision

# Frontend / CORS
FRONTEND_ORIGIN=http://localhost:5173
VITE_API_BASE_URL=http://localhost:8000/api

# ServiceNow - future read-only integration
SERVICENOW_URL=
SERVICENOW_USERNAME=
SERVICENOW_PASSWORD=

# Grafana - future read-only integration
GRAFANA_URL=
GRAFANA_SERVICE_ACCOUNT_TOKEN=

# Local AI - future phases
LOCAL_LLM_BASE_URL=
LOCAL_LLM_MODEL=
LOCAL_EMBEDDING_MODEL=
```

The local database password is only an illustrative local-development value.

README must state that it must be changed outside disposable local development.

---

# 28. README Outline

Recommended sections:

```text
# CloudVision

## What is CloudVision?
## Current Implementation Status
## Architecture
## Prerequisites
## Environment Setup
## Start PostgreSQL
## Backend Setup
## Run Database Migrations
## Start Backend
## Frontend Setup
## Start Frontend
## Run Tests
## Lint and Format
## Repository Structure
## Security Rules
## ServiceNow Read-Only Policy
## Closed-Network Goal
## Phase Development Workflow
```

Under current status, explicitly state:

```text
Phase 01 implements project infrastructure only.
Source-system ingestion and product dashboards are not implemented yet.
```

---

# 29. Phase Workflow Documentation

README should explain that future work is performed from:

```text
PROJECT_SPEC.md
PHASES.md
PHASE_XX_PROMPT.md
PHASE_XX_IMPLEMENTATION.md
```

A developer/Claude Code run for a phase should read all four relevant documents before editing.

This prevents future implementation from losing project context.

---

# 30. Database Verification

After starting PostgreSQL:

Run:

```bash
cd backend
alembic upgrade head
```

Then verify:

```sql
SELECT extname
FROM pg_extension
WHERE extname = 'vector';
```

Expected:

```text
vector
```

Also verify the application health endpoint performs:

```sql
SELECT 1
```

successfully.

---

# 31. Manual End-to-End Verification

A developer should be able to perform this flow from a fresh clone.

1. Copy `.env.example` to `.env`.
2. Start PostgreSQL.
3. Install backend dependencies.
4. Run Alembic migrations.
5. Start FastAPI.
6. Open `/api/health`.
7. See healthy JSON.
8. Install frontend dependencies.
9. Start Vite.
10. Open the homepage.
11. See CloudVision and a healthy backend/database status.
12. Stop PostgreSQL.
13. Refresh health.
14. See a safe unavailable/unhealthy state.
15. Restart PostgreSQL.
16. Health recovers.

No ServiceNow/Grafana/WhatsApp credentials should be required for this verification.

---

# 32. Security Verification

Before completing Phase 01, search the repository for accidental secrets.

At minimum inspect for:

```text
password=
token=
Authorization
service-now.com
grafana.net
```

Presence of placeholder strings is acceptable.

Presence of a real credential is not.

Also verify:

- frontend source does not reference ServiceNow credentials
- backend never serializes complete settings
- DB error response does not expose connection URI
- `.env` is untracked
- sample environment file contains only safe values

---

# 33. Performance and Complexity Boundaries

Do not add:

- Redis
- Kafka
- Celery
- Kubernetes manifests
- Elasticsearch/OpenSearch
- separate vector database
- service mesh
- multiple backend services

None are justified in Phase 01.

PostgreSQL is intended to handle relational data and, later, pgvector semantic search.

A scheduler process can be added when synchronization is implemented.

---

# 34. Future Extension Points

Create directories/interfaces only where they improve organization.

Future source adapters will eventually live under:

```text
backend/app/services/servicenow/
backend/app/services/whatsapp/
backend/app/services/grafana/
```

Future AI code:

```text
backend/app/services/ai/
```

Future analytics:

```text
backend/app/services/analytics/
```

Do not fill them with speculative code in Phase 01.

Empty directories may contain `.gitkeep` only if necessary.

---

# 35. Important Decisions to Preserve for Phase 02+

The Phase 01 implementation must not make future work difficult.

Preserve these constraints:

1. ServiceNow source data will be read-only.
2. Exact ServiceNow internal names will be discovered before mirror tables are created.
3. Source facts and CloudVision-derived facts must remain distinguishable.
4. Initial import will be manual and idempotent.
5. Incremental synchronization will use persisted watermarks.
6. WhatsApp will require canonical deduplication/provenance.
7. Grafana will be the primary source for DCI state.
8. AI must eventually work with local data in a closed network.
9. PostgreSQL/pgvector will be used for semantic retrieval.
10. The final web UI will be Hebrew/RTL, but is not implemented in this phase.

---

# 36. Acceptance Test Matrix

| Area | Test | Expected |
|---|---|---|
| DB | Compose DB starts | Healthy |
| DB | Alembic from empty DB | Success |
| DB | pgvector extension | Present |
| Backend | App startup | Success |
| Backend | `/api/health` with DB | HTTP 200 |
| Backend | `/api/health` without DB | HTTP 503 |
| Backend | Error response | No DB credential leakage |
| Backend | Pytest | Pass |
| Backend | Ruff | Pass |
| Frontend | Vite startup | Success |
| Frontend | Health loading UI | Works |
| Frontend | Health healthy UI | Works |
| Frontend | Health failure UI | Works |
| Frontend | Vitest | Pass |
| Frontend | ESLint | Pass |
| Security | `.env` ignored | Yes |
| Security | `.env.example` | Placeholders only |
| Scope | Source integrations | Not implemented |
| Scope | Business tables | Not implemented |

---

# 37. Completion Report Format

Claude Code's final phase report should use this structure:

```markdown
## Phase 01 completed

### Implemented
- ...

### Files created/changed
- ...

### Architecture decisions
- ...

### Database / migrations
- ...

### How to run
```bash
...
```

### Verification performed
- ...

### Tests
- Backend: ...
- Frontend: ...
- Lint: ...

### Security checks
- ...

### Deferred to Phase 02
- ServiceNow table/field discovery
- Read-only ServiceNow adapter
- ...

### Blockers / assumptions
- None
```

If there is a blocker, do not hide it.

---

# 38. Phase 01 Definition of Done

The implementation is accepted only when:

- a new developer can bootstrap the repository from README
- PostgreSQL starts locally
- the vector extension is available
- Alembic migrates an empty database
- FastAPI starts
- `/api/health` checks PostgreSQL
- frontend starts
- frontend displays backend health
- backend tests pass
- frontend tests pass
- linters pass
- no real credentials exist in tracked files
- `.env` is ignored
- ServiceNow is not modified or contacted
- no future business functionality is prematurely implemented

After this phase, proceed to **Phase 02 — ServiceNow Schema Discovery and Read-Only Adapter** only after explicit approval.
