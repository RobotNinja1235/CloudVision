# CloudVision developer commands.
#
# Windows hosts without `make` can run the raw commands documented in README.md
# or the PowerShell helpers in `scripts/`.

PY := python
BACKEND := backend
FRONTEND := frontend

.PHONY: help db-up db-down db-logs db-reset \
        backend-install backend-dev backend-test backend-test-integration \
        backend-lint backend-format backend-lock migrate migrate-status \
        frontend-install frontend-dev frontend-build frontend-test frontend-lint \
        frontend-format test lint

help:
	@echo "CloudVision - available targets:"
	@grep -E '^[a-zA-Z_-]+:' Makefile | grep -v '^\.PHONY' | cut -d: -f1 | sort | uniq

# --- Database --------------------------------------------------------------
db-up:
	docker compose up -d db

db-down:
	docker compose down

db-logs:
	docker compose logs -f db

# Destroys the local development data volume.
db-reset:
	docker compose down -v

# --- Backend ---------------------------------------------------------------
backend-install:
	cd $(BACKEND) && $(PY) -m venv .venv
	cd $(BACKEND) && .venv/Scripts/python -m pip install --upgrade pip
	cd $(BACKEND) && .venv/Scripts/python -m pip install -e ".[dev]"

backend-dev:
	cd $(BACKEND) && .venv/Scripts/python -m uvicorn app.main:app --reload

backend-test:
	cd $(BACKEND) && .venv/Scripts/python -m pytest

backend-test-integration:
	cd $(BACKEND) && .venv/Scripts/python -m pytest -m integration

backend-lint:
	cd $(BACKEND) && .venv/Scripts/ruff check .
	cd $(BACKEND) && .venv/Scripts/ruff format --check .

backend-format:
	cd $(BACKEND) && .venv/Scripts/ruff format .

# Regenerate the pinned dependency lock from the current environment.
backend-lock:
	$(BACKEND)/.venv/Scripts/python scripts/lock_backend_deps.py

migrate:
	cd $(BACKEND) && .venv/Scripts/alembic upgrade head

migrate-status:
	cd $(BACKEND) && .venv/Scripts/alembic current

# --- Frontend --------------------------------------------------------------
frontend-install:
	cd $(FRONTEND) && npm install

frontend-dev:
	cd $(FRONTEND) && npm run dev

frontend-build:
	cd $(FRONTEND) && npm run build

frontend-test:
	cd $(FRONTEND) && npm run test:run

frontend-lint:
	cd $(FRONTEND) && npm run lint

frontend-format:
	cd $(FRONTEND) && npm run format

# --- Aggregate -------------------------------------------------------------
test: backend-test frontend-test

lint: backend-lint frontend-lint
