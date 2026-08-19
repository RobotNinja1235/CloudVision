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
