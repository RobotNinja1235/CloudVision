# CloudVision

CloudVision is an internal, local-first cloud operations intelligence platform.
It consolidates operational knowledge from ServiceNow, WhatsApp exports and
Grafana into one PostgreSQL database and one web application, and is designed to
run in a closed network with no public internet access at runtime.

The authoritative project documents are:

- [`docs/PROJECT_SPEC.md`](docs/PROJECT_SPEC.md) - product and architecture specification
- [`docs/PHASES.md`](docs/PHASES.md) - phase-by-phase delivery plan
- `docs/phases/<n>/` - the prompt and implementation contract for each phase

---

## Current implementation status

**Phase 01 implements project infrastructure only.**
**Source-system ingestion and product dashboards are not implemented yet.**

Implemented in Phase 01:

- FastAPI backend with a router layer and `GET /api/health`
- Centralised, typed configuration via `pydantic-settings`
- SQLAlchemy 2.x engine/session management with bounded connection timeouts
- Alembic migrations, with the local database made pgvector-ready
- Structured logging with request correlation and secret redaction
- React + TypeScript + Vite frontend that reports backend and database health
- Backend and frontend test suites, linting and formatting
- Docker Compose PostgreSQL for local development

Not implemented yet (later phases): ServiceNow discovery and adapters, the
historical import, incremental synchronisation, derived change metrics, AI
classification, WhatsApp ingestion and correlation, embeddings and RAG, the
Hebrew assistant, dashboards, the activity coordination calendar, Grafana/DCI,
and the cloud teams editor.

---

## Architecture

```text
Browser
   |
   v
React + TypeScript (Vite)
   |
   |  HTTP / JSON
   v
FastAPI  -->  PostgreSQL (pgvector-ready)
```

Future source systems and local models connect to the backend only. The browser
never receives credentials for ServiceNow, Grafana, PostgreSQL or a local model
runtime.

---

## Prerequisites

- Python 3.12 or newer (verified on 3.14)
- Node.js 20 or newer (verified on 22)
- Docker Desktop, for the local PostgreSQL container
- `make` is optional; Windows users can use `scripts/dev.ps1` or the raw
  commands below

---

## Environment setup

Copy the example environment file and adjust it if needed:

```bash
cp .env.example .env
```

```powershell
Copy-Item .env.example .env
```

`.env` is git-ignored and must never be committed. `.env.example` contains
placeholders and clearly non-production local development values only.

The backend reads `.env` from the repository root, and Vite is configured with
`envDir: ".."` so `VITE_*` variables live in the same file.

> **Database port.** CloudVision's container publishes PostgreSQL on host port
> **5433**, not 5432. A natively installed PostgreSQL commonly owns 5432, and
> the application would then silently connect to the wrong server. If you change
> `POSTGRES_PORT`, change the port inside `DATABASE_URL` to match.

> **Password.** `POSTGRES_PASSWORD=local-development-only` is an illustrative
> value for a disposable local database. Change it for anything that is not
> throwaway local development.

---

## Start PostgreSQL

```bash
docker compose up -d db
docker compose ps
```

Wait until the service reports `healthy`.

The image is `pgvector/pgvector:pg16`, so the `vector` extension is available.
On first start the container also creates an empty `cloudvision_test` database
used by the opt-in integration tests.

Stop it with `docker compose down`, or `docker compose down -v` to also destroy
the data volume.

---

## Backend setup

```bash
cd backend
python -m venv .venv
```

Activate the environment:

```bash
source .venv/Scripts/activate
```

```powershell
.\.venv\Scripts\Activate.ps1
```

Install dependencies:

```bash
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

## Run database migrations

Migrations are always an explicit step. The application never runs them on
startup.

```bash
cd backend
alembic upgrade head
alembic current
```

`alembic current` should report `0001_enable_pgvector (head)`.

Verify that pgvector is enabled:

```bash
docker exec cloudvision-db psql -U cloudvision -d cloudvision -c "SELECT extname FROM pg_extension WHERE extname = 'vector'"
```

## Start the backend

```bash
cd backend
uvicorn app.main:app --reload
```

- API: <http://localhost:8000/api/health>
- Interactive docs (non-production only): <http://localhost:8000/docs>

---

## Frontend setup

```bash
cd frontend
npm install
npm run dev
```

The application is served on <http://localhost:5173> and shows the backend and
database status reported by `GET /api/health`.

---

## Run tests

Backend unit tests need no database:

```bash
cd backend
pytest
```

Backend integration tests are opt-in and skipped unless `TEST_DATABASE_URL`
points at a disposable database:

```bash
cd backend
TEST_DATABASE_URL=postgresql+psycopg://cloudvision:local-development-only@localhost:5433/cloudvision_test pytest -m integration
```

```powershell
cd backend
$env:TEST_DATABASE_URL = "postgresql+psycopg://cloudvision:local-development-only@localhost:5433/cloudvision_test"
pytest -m integration
```

Frontend:

```bash
cd frontend
npm run test:run
```

## Lint and format

```bash
cd backend
ruff check .
ruff format .
```

```bash
cd frontend
npm run lint
npm run format
npm run typecheck
```

## Task shortcuts

With `make`:

```bash
make help
make db-up
make migrate
make backend-dev
make frontend-dev
make test
make lint
```

Without `make`, on Windows:

```powershell
./scripts/dev.ps1 help
./scripts/dev.ps1 setup
./scripts/dev.ps1 db-up
./scripts/dev.ps1 migrate
./scripts/dev.ps1 test
```

---

## Repository structure

```text
.
├── backend/
│   ├── app/
│   │   ├── api/             # router, routes, shared dependencies
│   │   ├── core/            # config, logging, middleware, error handling
│   │   ├── db/              # declarative base, engine/session, health probe
│   │   ├── models/          # ORM models (empty until Phase 03)
│   │   ├── schemas/         # Pydantic request/response models
│   │   ├── services/        # source adapters and analytics (later phases)
│   │   ├── jobs/            # manually launched jobs (later phases)
│   │   └── main.py
│   ├── alembic/             # migration environment and versions
│   ├── tests/               # api / core / db test suites
│   ├── alembic.ini
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── api/             # typed API client and queries
│   │   ├── components/      # shared presentational components
│   │   ├── features/        # feature-scoped UI
│   │   ├── pages/           # route components
│   │   ├── styles/
│   │   └── types/
│   └── tests/
├── docker/postgres/         # container initialisation SQL
├── docs/                    # project specification, phase plan, phase contracts
├── export-input/            # WhatsApp exports (git-ignored, later phases)
├── scripts/                 # developer helper scripts
├── docker-compose.yml
├── Makefile
└── .env.example
```

---

## Security rules

- All secrets live in environment variables. `.env` is git-ignored; only
  `.env.example` is committed, and it holds placeholders.
- `DATABASE_URL` and every source-system credential are held as secret types and
  are never logged, serialised into API responses, or included in the settings
  summary written at startup.
- Structured logs redact credential-like fields; request headers and bodies are
  never logged.
- Unexpected server errors return a generic JSON payload with a request id, no
  stack trace and no connection details.
- CORS is an explicit allow-list from `FRONTEND_ORIGIN`; wildcard origins are
  discarded, and production refuses to start without an explicit origin.
- The browser bundle contains no source-system credentials. All adapters stay
  server-side.
- Authentication and RBAC are deferred to the production-hardening phase.

## ServiceNow read-only policy

CloudVision **never** creates, updates or deletes records in ServiceNow. Every
ServiceNow integration - added from Phase 02 onwards - is read-only, and write
methods must be absent or explicitly blocked. Phase 01 contains no ServiceNow
code at all.

## Closed-network goal

Production must run without public internet access. Dependencies are installed
during development, but no runtime behaviour may depend on a public SaaS
service. Question answering will use local models and locally indexed company
data only.

---

## Phase development workflow

Work proceeds one phase at a time. Before implementing phase `N`, read all of:

1. `docs/PROJECT_SPEC.md`
2. `docs/PHASES.md`
3. `docs/phases/<N>/PHASE_<N>_PROMPT.md`
4. `docs/phases/<N>/PHASE_<N>_IMPLEMENTATION.md`

A phase is finished only when its acceptance criteria hold, tests and linters
pass, and the repository is in a working state. Do not implement future-phase
features early.
