# syntax=docker/dockerfile:1
#
# CloudVision - the whole system in one image (2026-11-11).
#
#   docker build -t cloudvision:0.2.0 .
#
# One image, several commands (docker/entrypoint.sh): `api` serves the HTTP API and the web page,
# `scheduler` is the only process that reads ServiceNow, `migrate` builds the database schema, and
# `job NAME` runs any command of app/jobs. The image holds NO configuration and NO data: everything
# the company decides (addresses, passwords, the database) arrives as environment variables.
# docker-compose.company.yml runs it with PostgreSQL.

# ---- 1. The web page, built once ---------------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# In the image the page and the API share one address, so the page asks for /api: a path, no host.
ENV VITE_API_BASE_URL=/api
RUN npm run build

# ---- 2. The Python environment -----------------------------------------------------------------
FROM python:3.14-slim AS python-deps
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY backend/requirements.lock.txt ./
# The lock pins the runtime AND the development tools. The image keeps what runs: no test runner, no
# linter, nothing that is only for a Windows console.
RUN grep -viE '^(pytest|pytest-cov|pytest-randomly|ruff|coverage|iniconfig|pluggy|Pygments|colorama)==' \
      requirements.lock.txt > runtime.txt \
 && python -m venv /opt/venv \
 && /opt/venv/bin/pip install -r runtime.txt

# ---- 3. The image ------------------------------------------------------------------------------
FROM python:3.14-slim

ARG CLOUDVISION_VERSION=0.2.0
LABEL org.opencontainers.image.title="CloudVision" \
      org.opencontainers.image.description="Cloud operations intelligence: API, web page and scheduler" \
      org.opencontainers.image.version="${CLOUDVISION_VERSION}"

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/opt/cloudvision/backend \
    FRONTEND_DIST_DIR=/opt/cloudvision/frontend/dist \
    APP_HOST=0.0.0.0 \
    APP_PORT=8000

# The processes run as a user of their own, never as root.
RUN groupadd --system --gid 10001 cloudvision \
 && useradd --system --uid 10001 --gid cloudvision --home-dir /opt/cloudvision \
      --shell /usr/sbin/nologin cloudvision

COPY --from=python-deps /opt/venv /opt/venv

# The tree is laid out as the repository is: the code finds config/, docs/servicenow/ and
# input-export/ relative to its own place (app/core/paths.py).
WORKDIR /opt/cloudvision
COPY backend/app/ backend/app/
COPY backend/alembic/ backend/alembic/
COPY backend/alembic.ini backend/pyproject.toml backend/
COPY config/ config/
COPY knowledge-packs/ knowledge-packs/
# The discovery artifact the source schema is resolved from (a run-time dependency of the code).
# The folder is the user's own: a discovery run writes its report there.
COPY --chown=cloudvision:cloudvision docs/servicenow/ docs/servicenow/
# The WhatsApp exports folder; a volume is mounted over it.
COPY --chown=cloudvision:cloudvision input-export/README.md input-export/
COPY --from=web /build/frontend/dist/ frontend/dist/
COPY docker/entrypoint.sh /usr/local/bin/cloudvision

# Python is compiled once here, so that the first request does not pay for it (and the user that runs
# the code, who cannot write under /opt/cloudvision/backend, never has to).
RUN sed -i 's/\r$//' /usr/local/bin/cloudvision \
 && chmod 0755 /usr/local/bin/cloudvision \
 && python -m compileall -q backend/app backend/alembic

USER cloudvision
WORKDIR /opt/cloudvision/backend
EXPOSE 8000
ENTRYPOINT ["/usr/local/bin/cloudvision"]
CMD ["api"]
