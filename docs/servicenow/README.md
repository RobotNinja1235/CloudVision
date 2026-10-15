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

## Before production deployment

The committed artifact reflects the CloudVision **development PDI**, not the
company's production ServiceNow instance. Re-run discovery against the real
instance before deploying, compare the result with the committed artifact,
and apply any required schema change through a reviewed Alembic migration.
Never let the application modify the database in response to drift. See
[`../DATABASE_MODEL.md`](../DATABASE_MODEL.md#5-schema-drift-before-production-deployment).

## Current state

Discovery has run against the CloudVision development PDI. All four logical
datasets resolved to verified internal tables:

| Logical dataset | Internal table |
|---|---|
| Problems | `problem` |
| Change activities | `change_request` |
| Incidents | `incident` |
| Request items | `sc_req_item` |

The Phase 03 mirror schema was generated from this artifact.

Discovery results are never written by hand. An artifact in this directory
always reflects what a real instance reported.

The per-field mapping of the owner's updated incident, problem and request-item fields, and the
inventory of every read CloudVision makes (so it can be seen that the fields were added by editing
existing reads, not by adding any), are in [`FIELD_MAPPING.md`](FIELD_MAPPING.md).
