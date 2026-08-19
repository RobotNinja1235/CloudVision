# CloudVision — PHASE_01_PROMPT.md

## Phase 01 — Repository Foundation and Architecture

You are implementing **Phase 01 only** of the CloudVision project.

Before making any changes, read these two project-level documents completely:

1. `PROJECT_SPEC.md`
2. `PHASES.md`

Treat them as the source of truth for the project. Do not implement features that belong to later phases unless a very small foundation is strictly required for Phase 01.

---

# 1. Objective

Build a clean, production-oriented foundation for CloudVision that future phases can extend safely.

At the end of this phase, the repository must contain:

- A working FastAPI backend.
- A working React + TypeScript frontend.
- A working PostgreSQL database connection.
- Alembic migrations.
- A PostgreSQL environment that is ready for `pgvector`.
- Centralized environment configuration.
- Structured application logging.
- Backend and frontend test foundations.
- A health API.
- A minimal frontend page that proves backend connectivity.
- Local development commands.
- Safe secret handling.
- Basic repository documentation.

Do **not** implement ServiceNow ingestion, WhatsApp parsing, Grafana ingestion, AI/RAG, dashboards, DCI topology, the activity calendar, or organization editing in this phase.

---

# 2. Non-Negotiable Project Rules

These rules apply from the first line of code.

## 2.1 ServiceNow must remain read-only

Do not create any ServiceNow integration in this phase.

When its adapter is added in a later phase, the project architecture must make it clear that ServiceNow is a read-only source.

Never introduce code that suggests CloudVision will POST, PATCH, PUT, or DELETE records in ServiceNow.

## 2.2 No hard-coded credentials

Do not place real passwords, usernames, API tokens, Grafana tokens, ServiceNow credentials, database passwords, or model credentials in source files.

Use environment variables.

Create `.env.example` with placeholder values only.

Ensure `.env` is ignored by Git.

## 2.3 Closed-network compatibility

CloudVision will eventually run in a closed network.

Runtime application behavior must not assume access to public internet services.

Dependencies may be installed during development, but the application architecture must not depend on public SaaS services at runtime.

## 2.4 Keep the architecture simple

Do not create microservices.

Use one backend application, one frontend application, one PostgreSQL database, and clearly separated internal modules.

## 2.5 No business logic in Phase 01

Do not create speculative ServiceNow schemas or fake business tables.

The exact ServiceNow table names and columns will be discovered in Phase 02.

---

# 3. Required Technology Choices

Use the following stack unless the existing repository already contains an equivalent approved setup.

## Backend

- Python 3.12+
- FastAPI
- Uvicorn
- SQLAlchemy 2.x
- Alembic
- Pydantic v2
- `pydantic-settings`
- PostgreSQL driver using modern Psycopg
- HTTPX installed for future source adapters, but no external source integration yet
- Pytest
- Ruff for Python linting/formatting

## Database

- PostgreSQL
- `pgvector` extension available in the local development database

## Frontend

- React
- TypeScript
- Vite
- React Router
- TanStack Query
- Vitest
- React Testing Library
- ESLint
- Prettier

Do not add a large UI framework in Phase 01 unless it is already present.

A small styling layer is enough.

---

# 4. Target Repository Structure

Create or normalize the repository toward this structure:

```text
cloudvision/
├─ backend/
│  ├─ app/
│  │  ├─ api/
│  │  │  ├─ routes/
│  │  │  │  └─ health.py
│  │  │  └─ router.py
│  │  ├─ core/
│  │  │  ├─ config.py
│  │  │  └─ logging.py
│  │  ├─ db/
│  │  │  ├─ base.py
│  │  │  ├─ session.py
│  │  │  └─ health.py
│  │  ├─ models/
│  │  ├─ schemas/
│  │  ├─ services/
│  │  ├─ jobs/
│  │  └─ main.py
│  ├─ alembic/
│  │  ├─ versions/
│  │  └─ env.py
│  ├─ tests/
│  │  ├─ api/
│  │  ├─ core/
│  │  └─ conftest.py
│  ├─ alembic.ini
│  └─ pyproject.toml
├─ frontend/
│  ├─ src/
│  │  ├─ api/
│  │  ├─ components/
│  │  ├─ features/
│  │  ├─ pages/
│  │  ├─ hooks/
│  │  ├─ types/
│  │  ├─ styles/
│  │  ├─ App.tsx
│  │  └─ main.tsx
│  ├─ tests/
│  ├─ package.json
│  ├─ tsconfig.json
│  └─ vite.config.ts
├─ export-input/
│  └─ .gitkeep
├─ docs/
│  ├─ PROJECT_SPEC.md
│  └─ PHASES.md
├─ scripts/
├─ .env.example
├─ .gitignore
├─ docker-compose.yml
├─ Makefile
└─ README.md
```

If the repository already has `PROJECT_SPEC.md` and `PHASES.md` at the root, do not break their location. It is acceptable to keep them at the root and document that choice.

Do not duplicate the same source-of-truth document in two locations.

---

# 5. Backend Requirements

## 5.1 Application factory / startup structure

Create a clear FastAPI entry point.

The backend should expose:

```text
GET /api/health
```

The application should have a clean router layer rather than placing all endpoints directly in `main.py`.

Recommended structure:

```python
app.include_router(api_router, prefix="/api")
```

`main.py` should remain small.

---

## 5.2 Configuration

Create one strongly typed settings object using `pydantic-settings`.

At minimum support:

```text
APP_NAME
APP_ENV
APP_HOST
APP_PORT
APP_LOG_LEVEL
DATABASE_URL
FRONTEND_ORIGIN

SERVICENOW_URL
SERVICENOW_USERNAME
SERVICENOW_PASSWORD

GRAFANA_URL
GRAFANA_SERVICE_ACCOUNT_TOKEN

LOCAL_LLM_BASE_URL
LOCAL_LLM_MODEL
LOCAL_EMBEDDING_MODEL
```

The source-specific values may be optional in Phase 01 because those integrations are not active yet.

`DATABASE_URL` is required for normal backend operation.

Do not read environment variables independently throughout the codebase.

All configuration should flow through the central settings object.

Provide a cached `get_settings()` helper if useful.

---

## 5.3 Database connection

Configure SQLAlchemy 2.x with PostgreSQL.

Create:

- engine initialization
- session factory
- dependency/helper for acquiring a database session
- a lightweight database connectivity check

Use explicit transaction boundaries.

Do not create ServiceNow mirror models yet.

---

## 5.4 Alembic

Initialize Alembic correctly.

Alembic must import the application's SQLAlchemy metadata.

Create a first migration whose purpose is only foundational.

The local database must be `pgvector` ready.

If the selected PostgreSQL image supports `pgvector`, the migration may enable:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

Make the migration safe and repeatable.

Do not create business-domain tables in this phase.

---

# 6. Health Endpoint

Implement:

```text
GET /api/health
```

A successful response should be concise and machine-readable.

Example shape:

```json
{
  "status": "ok",
  "service": "cloudvision-api",
  "database": "ok"
}
```

If the database is unavailable:

- do not expose credentials or stack traces
- return a meaningful degraded/unhealthy result
- use an appropriate HTTP status

The health check must perform a real lightweight database query such as `SELECT 1`.

Do not check ServiceNow, Grafana, WhatsApp, or an LLM in this phase.

---

# 7. Structured Logging

Configure centralized structured logging.

Requirements:

- timestamp
- log level
- logger/component
- message
- environment
- optional request correlation/request ID

Never log secrets.

Do not log complete future WhatsApp bodies or credentials by default.

For local development, human-readable structured logs are acceptable.

For production mode, JSON-compatible logs are preferred.

Add request logging middleware if it remains small and safe.

Do not log request bodies.

---

# 8. API Error Handling

Create a minimal reusable error-handling foundation.

Requirements:

- internal exceptions do not expose stack traces in API responses
- validation errors use FastAPI's normal structured format
- unexpected failures are logged
- responses remain JSON

Do not create a huge custom exception framework.

---

# 9. CORS

Configure CORS from environment configuration.

Do not allow `*` by default in production.

Use `FRONTEND_ORIGIN` or an equivalent explicit list.

Local development may default to the local Vite origin only.

---

# 10. Frontend Requirements

Create a minimal CloudVision frontend.

The purpose of the frontend in this phase is only to prove the project shell and API connection.

Do not build the final navigation/dashboard UI yet.

## Required page

Create a minimal home page containing:

- `CloudVision` title
- short text such as `Cloud Operations Intelligence`
- backend health status

The frontend must call:

```text
GET /api/health
```

using a small typed API client and TanStack Query.

States to handle:

- loading
- healthy
- API/database unavailable

Do not hard-code the backend URL in components.

Use:

```text
VITE_API_BASE_URL
```

or a development proxy.

---

# 11. Frontend Routing

Install and configure React Router.

For Phase 01, one root route is enough:

```text
/
```

Add a simple not-found route if it is clean to do so.

Do not create all future pages yet.

---

# 12. Development Database and Docker

Provide a local PostgreSQL development environment.

Recommended:

```text
docker-compose.yml
```

with:

- PostgreSQL/pgvector-compatible image
- persistent named volume
- healthcheck
- environment values sourced safely

Do not put production secrets in Compose.

It is acceptable to provide safe local development defaults that are clearly non-production.

Do not containerize every application component unless it improves the developer experience without adding unnecessary complexity.

At minimum, database startup via Docker Compose must be straightforward.

---

# 13. Environment Files

Create `.env.example`.

It must contain placeholders or safe development examples only.

Example categories:

```text
# Application
APP_NAME=CloudVision
APP_ENV=development
APP_HOST=0.0.0.0
APP_PORT=8000
APP_LOG_LEVEL=INFO

# Database
DATABASE_URL=postgresql+psycopg://cloudvision:change-me@localhost:5432/cloudvision

# Frontend
FRONTEND_ORIGIN=http://localhost:5173
VITE_API_BASE_URL=http://localhost:8000/api

# Future read-only sources
SERVICENOW_URL=
SERVICENOW_USERNAME=
SERVICENOW_PASSWORD=
GRAFANA_URL=
GRAFANA_SERVICE_ACCOUNT_TOKEN=

# Future local AI
LOCAL_LLM_BASE_URL=
LOCAL_LLM_MODEL=
LOCAL_EMBEDDING_MODEL=
```

Ensure `.env` and local variants containing credentials are in `.gitignore`.

---

# 14. Tests

## Backend

At minimum implement tests for:

1. Settings load.
2. `/api/health` successful response.
3. Database connectivity helper.
4. Health endpoint failure behavior when database check fails.
5. No secret values appear in a representative API error response.

Prefer dependency overrides/mocking for unit tests.

Provide at least one integration-friendly database test structure for future phases.

## Frontend

At minimum implement tests for:

1. App renders.
2. Health loading state.
3. Health success state.
4. Health failure state.

Do not make frontend tests depend on a live backend.

---

# 15. Developer Commands

Provide simple commands through a `Makefile` or equivalent scripts.

Recommended commands:

```text
make db-up
make db-down
make backend-install
make backend-dev
make backend-test
make backend-lint
make migrate
make frontend-install
make frontend-dev
make frontend-test
make frontend-lint
make test
```

If the host environment is Windows-oriented, also document the raw commands in `README.md` so the project is not dependent on `make`.

---

# 16. README

Create a useful root `README.md`.

It should explain:

- what CloudVision is
- Phase 01 scope
- prerequisites
- how to create `.env`
- how to start PostgreSQL
- how to install backend dependencies
- how to run migrations
- how to start backend
- how to install/start frontend
- how to run tests
- repository structure
- security note that ServiceNow is always read-only
- note that real secrets must never be committed

Do not write future feature documentation as if it is already implemented.

---

# 17. Security Baseline

Implement a small but correct baseline.

Requirements:

- secrets only in environment variables
- `.env` ignored
- no credentials in frontend bundle
- no source credentials in API responses
- explicit CORS
- no debug stack traces returned to clients
- dependency boundaries that keep source adapters server-side
- no ServiceNow write methods

Do not add full authentication/RBAC yet; that belongs to a later production-hardening phase.

---

# 18. Code Quality

Requirements:

- typed Python where practical
- typed TypeScript
- small modules
- no circular imports
- no large utility dumping ground
- clear naming
- no unused example code
- no fake production data
- no commented-out abandoned implementations
- linting and tests pass

---

# 19. What NOT to Implement in Phase 01

Do not implement:

- ServiceNow API calls
- ServiceNow table discovery
- ServiceNow database mirror tables
- 1-year import
- 30-minute synchronization
- state-history calculations
- actual-duration calculations
- AI activity classification
- WhatsApp parsing
- WhatsApp deduplication
- WhatsApp correlation
- embeddings
- pgvector document index
- LLM chat
- dashboards
- Big Project page
- activity coordination calendar
- Grafana API calls
- DCI topology
- cloud teams editor

Only create extension points/directories where appropriate.

---

# 20. Verification Checklist

Before declaring the phase complete, run and verify all of the following.

## Database

- PostgreSQL starts.
- Database healthcheck passes.
- `vector` extension can be enabled/exists.
- Alembic upgrade to head succeeds from an empty database.
- Alembic can report the current revision.

## Backend

- Backend starts without source-system credentials.
- `GET /api/health` returns healthy when PostgreSQL is available.
- Health response becomes unhealthy when PostgreSQL is unavailable.
- No credentials appear in logs or responses.
- Backend tests pass.
- Backend lint passes.

## Frontend

- Frontend starts.
- Root page renders.
- Health query reaches the configured backend.
- Loading, success, and failure UI states work.
- Frontend tests pass.
- Frontend lint passes.

## Repository

- `.env` is ignored.
- `.env.example` contains no real secrets.
- README instructions work.
- No future-phase feature was accidentally implemented.

---

# 21. Required Final Response From Claude Code

When implementation is finished, respond with a structured summary containing:

1. **Implemented**
2. **Files created/changed**
3. **Architecture decisions**
4. **How to run**
5. **Tests executed and results**
6. **Migration status**
7. **Security checks**
8. **Anything intentionally deferred to Phase 02**
9. **Any blocker or assumption that needs approval**

Do not merely say "done".

If something could not be completed, explain exactly why and leave the repository in a working state.

---

# 22. Definition of Done

Phase 01 is complete only when all of the following are true:

- Backend starts successfully.
- Frontend starts successfully.
- PostgreSQL is reachable.
- Alembic works from a clean database.
- The database is pgvector-ready.
- `/api/health` performs a real DB check.
- The frontend displays backend health.
- Tests pass.
- Linting passes.
- Environment/secrets handling is safe.
- README is sufficient for another developer to start the project.
- No ServiceNow/Grafana/WhatsApp/AI business feature has been prematurely implemented.
