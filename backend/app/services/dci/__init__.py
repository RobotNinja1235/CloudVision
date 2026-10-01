"""Grafana DCI ingestion and read model (Phase 19).

The boundary this package exists to hold::

    Grafana complexity  ->  normalisation and truth  ->  stable DCI API  ->  Phase 20

Modules, in pipeline order:

``config``    the source contract, from settings: dashboard, panels, field roles,
              family and status vocabularies, thresholds
``grafana``   the read-only HTTP adapter: GET a dashboard, POST a datasource query
``source``    panel queries -> executed -> flattened rows, completeness checked
``identity``  site, pair and circuit identities
``mapping``   rows -> a candidate inventory, or a rejection with a reason
``ingest``    one run: lock, run record, read, validate, publish in one transaction
``health``    line / family / pair state - the only implementation of the rule
``outages``   outage and recovery derivation from observation events
``read``      topology, pair detail and history, evaluated at request time
``runtime``   wiring to the real database, lock and client

Nothing outside `grafana` and `source` knows Grafana exists, and nothing outside
`health` decides whether a pair is healthy.
"""
