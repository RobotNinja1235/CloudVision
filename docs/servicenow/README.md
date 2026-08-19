# ServiceNow discovery artifacts

This directory holds the output of the read-only schema discovery command:

```text
discovery.json        machine-readable, versioned; consumed by Phase 03
SCHEMA_DISCOVERY.md   human review report
```

Generate them from the repository root:

```bash
cd backend
python -m app.jobs.servicenow_discover
```

Both files are generated. Do not edit them by hand - re-run discovery instead,
and record any human decision discovery could not make in
`config/servicenow_source_overrides.toml`.

## Current state

**No discovery run has been performed yet.** The command requires
`SERVICENOW_URL`, `SERVICENOW_USERNAME` and `SERVICENOW_PASSWORD` in the
repository-root `.env`, and those are not configured. Until discovery runs
against the real instance, CloudVision has no validated ServiceNow table or
field names, and Phase 03 cannot generate the mirror schema.

Discovery results are never written by hand. An artifact in this directory
always reflects what a real instance reported.
