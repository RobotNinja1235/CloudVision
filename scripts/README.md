# CloudVision helper scripts

`dev.ps1` is the Windows equivalent of the root `Makefile`, for hosts that do
not have `make` installed.

```powershell
./scripts/dev.ps1 help
./scripts/dev.ps1 setup
./scripts/dev.ps1 db-up
./scripts/dev.ps1 migrate
./scripts/dev.ps1 test
```

Later phases add operational scripts here (for example the one-time ServiceNow
historical import wrapper). Nothing in this directory contacts a source system
in Phase 01.

## `cv.cmd` - the daily commands, no environment to type

`cv.cmd` (at the repository root, backed by `scripts/cv.ps1`) runs the everyday operations on the environment
that `start-cloudvision.cmd` remembers (`.runtime/last-environment.txt`), with that environment's database and
settings, so nothing is typed with `5273`, `DATABASE_URL` or a port, and a job cannot reach the other
environment's database by accident.

```cmd
cv status              where things stand: environment, database, migrations, rows, first sync, processes
cv start               start everything (containers, migrations, API, page, scheduler)
cv restart             replace the running API, page and scheduler after a code change
cv stop                stop the host processes (the containers stay)
cv doctor              the doctor against this environment's database
cv first-sync          the first sync of the whole system on the present database, step by step
cv first-sync -DryRun  only the count of every ServiceNow table (writes nothing)
cv fresh -Yes          back the database up, delete it, build it again, first sync, start, doctor
cv sync-now            the hourly ServiceNow round by hand, outside the hourly budget (5273 only)
cv psql "SELECT 1"     psql on this environment's database (no statement: a prompt)
cv run <job> [args]    python -m app.jobs.<job> [args], e.g.  cv run servicenow_general_sync --status
cv use 5273 | 5173     choose the environment (remembered)
```

`cv fresh -Yes` is the only command that deletes anything. It refuses the development database (shared with
the second checkout), takes a `pg_dump` backup into `.runtime/backups/` first (and stops if the backup does not
read back), saves and re-declares the ServiceNow handoff (without it a new database sends nothing), and every
request it makes to ServiceNow is a GET. `cv first-sync` is safe to run again: every step goes on where it
stopped or does nothing. See `docs/operations/GENERAL_SYNC.md` and `docs/operations/FIRST_CONNECTION.md`.

## `build_company_package.py` - what is carried into the closed network

After `docker build -t cloudvision:<version> .` (the version is `backend/app/__init__.py`'s), run

```cmd
python scripts/build_company_package.py
```

It writes `CloudVision-company-package/` next to the repository - the application image
(`cloudvision-<version>.tar.gz`), the database image (`pgvector-pg16.tar.gz`), the compose file, the settings
template, the Hebrew guide (`README.he.md`), the source zip and `SHA256SUMS.txt` - and the same folder as one
file, `CloudVision-company-package.tar`. It deletes and overwrites nothing: when the folder or the tar exist it
stops, so move the old ones aside first (for example to `CloudVision-company-package-0.1.0`). The source zip
holds what git lists (tracked and not ignored) and refuses a file that looks like a secret or a dump.
`backend/tests/test_company_docker_is_current.py` keeps the version, the settings template and the image's
folders in step with the code.
