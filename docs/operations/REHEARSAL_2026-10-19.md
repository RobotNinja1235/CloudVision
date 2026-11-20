# Fresh-start rehearsal, 2026-10-19 (demonstration instance `dev285329`)

What a first installation does, run for real on this machine against the demonstration instance with a
brand-new empty database, and what each step proved. It is evidence for `FIRST_CONNECTION.md`; it is not
evidence about the company's instance, its data or its permissions.

Two proofs are kept apart. **Rehearsal** (this file): the install, load and delta mechanism, using the
internet-reachable demonstration instance. **Offline readiness**: dependencies and runtime behaviour on a
closed network, which cannot need the demonstration instance; see `FIRST_CONNECTION.md`, section 11.

| Stage | State | Evidence |
|---|---|---|
| Tools and ports (no GET) | done | Python 3.14.6, Node 22.21.0, npm 10.9.4, Docker 29.7.2; dev API on 8000, dev frontend on 5173; 8100 and 5273 free; PostgreSQL 16 container `cloudvision-db` on 5433 |
| Old state kept | done | `cloudvision` database untouched at revision 0047; backup `.runtime/backups/cloudvision-20261019-132904.dump` (sha256 9FBA248F...CD590D) restores to an identical copy |
| New database created | done | `cloudvision_fresh_20261019` on the same server, role `cloudvision` |
| Empty before migrations | done | 0 user tables, only the `public` schema, only the `plpgsql` extension |
| Migrations from the start | done | `alembic upgrade head` ran 50 revisions from nothing in 2.3 s; `alembic current` = `0050_servicenow_handoff (head)` |
| Technical rows after migrations | done | 16 rows in 68 tables: `alembic_version` 1, `change_type_values` 14, `whatsapp_sync_state` 1. No ServiceNow, derived, embedding or search rows |
| Isolated processes | done | API on 127.0.0.1:8100, frontend on localhost:5273, logs in `.runtime/rehearsal/logs`, state in `.runtime/rehearsal/state.json` (`scripts/rehearsal.ps1`); configuration is passed as process environment, `.env` is not edited |
| Isolation proved from the running process | done | the API's own start-up log carries `database_name=cloudvision_fresh_20261019`; the frontend module served on 5273 carries `VITE_API_BASE_URL=http://127.0.0.1:8100/api`; `GET /api/health` on 8100 answers `database: ok` while the dev API on 8000 keeps serving |
| Requests made by the rehearsal API | done | 0 `servicenow_request` lines in its log (the API never reads ServiceNow) |
| First-load plan | done | six tables `PLANNED` (staged API, one batch each, inside the hourly budget) |
| Handoff | waiting for the owner | the dev scheduler is the only other reader; stopping it is the owner's run (`scripts/rehearsal-pause-dev-reader.ps1`) |
| Baseline, variables, people, delta, restart, UI and AI | not yet run | blocked on the handoff |
