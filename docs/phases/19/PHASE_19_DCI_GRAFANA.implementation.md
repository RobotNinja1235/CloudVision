# Phase 19 --- Grafana DCI Ingestion

## Production Implementation Specification

**Status:** PLANNED --- execute only after Phase 18 is complete,
verified, and accepted.

**Phase owner:** Grafana/DCI source integration, source-contract
discovery, normalization, persistence, current-state derivation,
historical observations, freshness, pair-health aggregation, backend
read APIs, diagnostics, and acceptance evidence.

**Primary consumer:** Phase 20 --- DCI Topology and Statistics Page.

**Explicit non-goal:** Phase 19 does **not** implement the final Phase
20 DCI page, topology canvas, pair drawer, or visual styling. It
prepares the trustworthy backend contract required to build them.

------------------------------------------------------------------------

## 0. Why this document exists

Phase 19 is not "connect to Grafana and return JSON."

It establishes the operational truth boundary between Grafana and
CloudVision for DCI. The implementation must remain correct when:

-   all four site names change;
-   line names change;
-   the number of lines per site pair changes;
-   some site pairs have no DCI relationship at all;
-   a connected pair has only DATA lines;
-   a connected pair has only OOB lines;
-   a connected pair has both families;
-   Grafana exposes additional metrics in the real company environment;
-   the demo dashboard exposes fewer metrics than production;
-   Grafana is temporarily unavailable;
-   observations become stale;
-   source series arrive in a different order;
-   repeated polling returns the same observation;
-   one source query succeeds while another fails;
-   historical windows become large enough to require
    aggregation/downsampling.

The implementation must therefore separate:

1.  **source access** --- how Grafana/datasource data is queried;
2.  **source mapping** --- how source labels/frames become CloudVision
    DCI concepts;
3.  **domain truth** --- sites, real circuits, line families, status,
    freshness, pair health;
4.  **persistence** --- accepted normalized facts and observations;
5.  **publication** --- the current trustworthy projection exposed to
    the application;
6.  **read APIs** --- a stable Phase 20 contract independent of Grafana
    panel internals.

------------------------------------------------------------------------

## 1. Binding project context

Read this specification together with the current repository versions
of:

-   `PROJECT_SPEC.md`
-   `PHASES.md`
-   `DATA_DICTIONARY.md`
-   `DATABASE_MODEL.md`
-   the repository's current settings/configuration documentation
-   the repository's current scheduler/sync documentation
-   the repository's current API conventions
-   the current Alembic migration chain

The current accepted data model already defines:

``` text
dci_sites
dci_links
dci_observations
```

The accepted model uses **`dci_links`**, not a new parallel `dci_lines`
table.

Do not create a second Grafana/DCI schema merely because a new adapter
is being implemented.

If the actual repository differs from these planning documents, do not
silently "fix" the discrepancy. Record the evidence, explain the
conflict, and choose the smallest implementation that preserves accepted
project invariants.

------------------------------------------------------------------------

## 2. Phase sequencing and ownership

The project sequence is binding:

``` text
Phase 18 accepted
        ↓
Phase 19 — Grafana DCI Ingestion
        ↓
Phase 19 acceptance
        ↓
Phase 20 — DCI Topology and Statistics Page
```

Before modifying code:

1.  inspect branch and HEAD;
2.  inspect `git status --short`;
3.  verify accepted Phase 18 work is present;
4.  identify the current Alembic head;
5.  inspect the actual DCI ORM/models/migrations;
6.  inspect existing source-sync and scheduler patterns;
7.  inspect existing settings and secret-loading patterns;
8.  inspect current API/router/service patterns;
9.  inspect current test structure and quality gates;
10. inspect any existing Grafana/DCI code before proposing replacements.

If Phase 18 is not accepted or the repository base is ambiguous, stop
implementation and report the sequencing problem.

Phase 19 must not absorb Phase 20 UI scope.

------------------------------------------------------------------------

## 3. Source authority

Grafana, or the configured Grafana-backed datasource route reached
through supported Grafana APIs, is the operational source of truth for:

-   DCI site identity;
-   DCI site display names;
-   real peer relationships;
-   DCI circuit identity;
-   line display names;
-   DATA/OOB family;
-   current line state;
-   observation timestamps;
-   source freshness;
-   Grafana-backed capacity;
-   Grafana-backed throughput/traffic;
-   Grafana-backed utilization;
-   Grafana-backed latency;
-   historical DCI measurements;
-   source-backed status history where available.

The following are **not** DCI operational authorities:

-   WhatsApp;
-   ServiceNow;
-   screenshots;
-   hard-coded demo fixtures;
-   an LLM;
-   a topology inferred from the fact that four sites exist.

CloudVision may correlate or display other sources elsewhere, but Phase
19 must not use them to manufacture DCI truth.

------------------------------------------------------------------------

## 4. Demo Grafana and production Grafana

The current discovery/reference dashboard is:

`https://eloquentsushi1888.grafana.net/d/han62lx/dci-lines-status-demo?from=now-6h&to=now&timezone=browser&var-dc=TLV-DC1&var-peer=HFA-DC1`

This dashboard contains demo data.

The real company Grafana is expected to contain additional graphs/series
and may differ in:

-   site names;
-   line names;
-   datasource UIDs;
-   panel IDs;
-   query expressions;
-   labels;
-   field names;
-   metric availability;
-   sampling interval;
-   units;
-   aggregation semantics.

Therefore the demo is a **discovery and acceptance input**, not the
CloudVision domain schema.

### 4.1 Prohibited coupling

Do not make production behavior depend on:

-   a demo panel ID;
-   a demo dashboard UID;
-   a demo site literal;
-   a demo line literal;
-   a fixed pair count;
-   a fixed line count;
-   array position;
-   screenshot text;
-   the visual order of Grafana panels.

### 4.2 Preferred source route

Prefer, in order:

1.  supported Grafana API/datasource query mechanisms;
2.  a configured underlying datasource route already accepted by the
    project;
3.  another documented read-only API exposed by the monitoring stack.

Rendered HTML scraping is not the normal implementation path. If no
supported data route exists, stop and document the limitation rather
than silently building a fragile scraper.

------------------------------------------------------------------------

## 5. Reference images and their role

The owner may attach:

-   `C:\VSCode Projects\CloudVision\docs\phases\20\PHASE_20_REFERENCE_OVERVIEW.png`
-   `C:\VSCode Projects\CloudVision\docs\phases\20\PHASE_20_REFERENCE_PAIR_DETAIL.png`

They are useful in Phase 19 only to understand the **data contract Phase
20 will require**.

They are not source data.

Do not copy from the images:

-   site names;
-   line names;
-   line counts;
-   capacities;
-   throughput values;
-   latency values;
-   statuses.

Phase 19 must expose enough source-backed data for Phase 20 to render
those interaction states with real values.

------------------------------------------------------------------------

## 6. Non-negotiable topology invariant

The deployment expects exactly **four active DCI sites**.

That is the only topology fact CloudVision may know in advance.

It is a cardinality expectation, not an identity list.

Production code must not hard-code the four names.

### 6.1 Sparse topology

Four sites do **not** imply six connected pairs.

A site pair exists only when Grafana exposes at least one real DCI
circuit between those sites.

If Grafana exposes zero lines for a pair:

-   the pair does not exist in the current topology;
-   no topology edge exists;
-   no aggregate pair tile exists;
-   no "0 lines" connection object should be fabricated for
    presentation;
-   absence is not `DOWN`;
-   absence is not `UNKNOWN`;
-   absence is not a degraded relationship.

This rule must be represented in backend behavior and tests, not left as
a Phase 20 convention.

### 6.2 Parallel circuits

Several real circuits may connect the same site pair.

Do not enforce uniqueness on `(site_a_id, site_b_id)`.

Each circuit remains a separate `dci_links` identity.

------------------------------------------------------------------------

## 7. Existing normalized DCI model

Phase 19 starts from the accepted model.

### 7.1 `dci_sites`

Accepted fields include:

``` text
id
site_key
display_name
active
metadata
created_at
updated_at
```

Accepted invariant:

``` text
site_key is unique
```

Use `site_key` as the stable CloudVision identity backed by source
evidence.

Do not derive identity from display text if a stronger source-native key
exists.

### 7.2 `dci_links`

Accepted fields include:

``` text
id
link_key
site_a_id
site_b_id
link_type
display_name
active
metadata
created_at
updated_at
```

Accepted constraints include:

``` text
link_key is unique
site_a_id != site_b_id
link_type IN ('data', 'OOB')
```

Several links may share one site pair.

The source-facing term may be "line", "circuit", "interface", or another
label. In CloudVision persistence, preserve the accepted `dci_links`
model unless repository evidence requires a narrowly justified
migration.

### 7.3 `dci_observations`

Accepted fields include:

``` text
id
dci_link_id
observed_at
status
source_name
source_observation_key
payload_hash
metadata
created_at
```

Accepted status values:

``` text
up
down
unknown
```

Accepted uniqueness includes the observation point and source
observation identity already defined by the repository.

Do not weaken idempotency.

### 7.4 Schema extension policy

A migration is allowed only when a real Phase 19 requirement cannot be
represented cleanly using the current accepted schema and metadata
conventions.

Before adding a column/table:

1.  show the actual source fact that requires it;
2.  show the query/API requirement that requires first-class storage;
3.  show why existing fields/metadata are insufficient;
4.  show the read/query performance implications;
5.  keep the change minimal;
6.  append a migration; never rewrite historical migrations;
7.  update `DATA_DICTIONARY.md` and `DATABASE_MODEL.md` if project
    conventions require it;
8.  test both clean database creation and upgrade from the current head.

Do not build a speculative generic telemetry platform.

------------------------------------------------------------------------

## 8. GrafanaAdapter responsibility boundary

Implement or complete a server-side `GrafanaAdapter` using existing
repository conventions.

The adapter owns Grafana-specific behavior:

-   authentication;
-   base URL handling;
-   request construction;
-   supported API selection;
-   datasource discovery where required;
-   query execution;
-   timeouts;
-   bounded retries where appropriate;
-   response validation;
-   source error classification;
-   source frame/series parsing;
-   label extraction;
-   safe source metadata;
-   conversion into typed source records.

The adapter must **not** own CloudVision pair-health business rules.

The domain/service layer owns:

-   canonical site identity;
-   canonical link identity;
-   endpoint canonicalization;
-   DATA/OOB normalization;
-   status normalization;
-   freshness;
-   pair aggregation;
-   persistence/publication semantics.

This separation is required so a Grafana query or field rename can be
repaired without rewriting Phase 20 or the DCI domain.

------------------------------------------------------------------------

## 9. Source-contract discovery

Before finalizing mapping code, document the actual source contract.

For every source query used by Phase 19, record:

  Property                   Required evidence
  -------------------------- ---------------------------------------------
  Purpose                    topology, status, throughput, latency, etc.
  Grafana/datasource route   safe route description, no secret
  Dimensions                 site, peer, line, type, direction, etc.
  Stable identity labels     labels used to form site/link keys
  Display labels             source values intended for UI display
  Timestamp semantics        sample time vs query time
  Status semantics           exact source values and mapping
  Unit                       bps, Mbps, %, ms, etc.
  Scope                      line, direction, pair, site
  Aggregation                source-provided vs CloudVision-derived
  Sampling interval          observed/expected cadence
  Missing-data behavior      absent series vs null vs stale
  Historical support         range query availability
  Provenance                 enough metadata to explain mapping

Do not guess a unit from the visual shape of a graph.

Do not assume a status value means UP/DOWN without documenting the
source mapping.

------------------------------------------------------------------------

## 10. Site identity

Site identity must be source-backed and stable.

Preferred order:

1.  source-native stable site identifier;
2.  stable datasource label documented as identity;
3.  deterministic composite only when the source provides no stronger
    key.

The display name is not automatically the identity.

### 10.1 Four-site validation

After normalization, the intended deployment expects exactly four active
sites.

If the accepted source snapshot resolves to:

-   **4 sites** --- normal;
-   **fewer than 4** --- source/configuration inconsistency;
-   **more than 4** --- source/configuration inconsistency.

In inconsistent cases:

-   do not fabricate missing sites;
-   do not discard extra sites to force four;
-   do not publish a misleading "healthy" topology;
-   preserve diagnostic evidence;
-   preserve the previous accepted projection according to existing
    safe-publication conventions;
-   expose source health/configuration diagnostics.

Observed data may be retained for diagnosis if the repository's
publication model supports that distinction.

------------------------------------------------------------------------

## 11. Link identity

Every real DCI circuit requires stable identity independent of frontend
ordering.

Preferred identity order:

1.  source-native circuit/interface/series key;
2.  deterministic composite of documented source labels.

A composite may include:

``` text
canonical_site_a
canonical_site_b
source_line_name
source_line_type
source_scope
source_native_interface_id
```

Use only labels that actually exist.

Do not use:

-   array index;
-   panel row number;
-   visual order;
-   transient query position.

A display-name change must not create a new physical circuit when a
stable source key proves continuity.

Preserve raw/source labels in safe metadata when useful for diagnosis.

------------------------------------------------------------------------

## 12. Pair canonicalization

A topology pair is unordered.

Canonicalize pair identity deterministically:

``` text
pair(site_a, site_b) == pair(site_b, site_a)
```

A practical domain representation is:

``` text
(min(site_key_a, site_key_b), max(site_key_a, site_key_b))
```

or an equivalent stable canonical pair key.

Do not mutate direction-specific measurements into unordered values
unless their semantics justify it.

For example, traffic A→B and B→A may remain distinct measurements while
still belonging to one unordered topology pair.

------------------------------------------------------------------------

## 13. DATA/OOB line-family normalization

The required canonical families are:

``` text
DATA
OOB
```

The accepted persistence constraint currently uses:

``` text
data
OOB
```

Respect the repository's accepted storage representation while exposing
a clear typed API representation.

Implement one explicit mapping layer.

Examples of source values may differ in case or naming, but production
mappings must be based on discovered source evidence.

### 13.1 Unknown type

Never silently classify an unknown type as DATA.

If the source returns an unrecognized type:

-   preserve the raw type in safe metadata;
-   emit a structured mapping diagnostic;
-   do not allow the unknown type to produce a false green pair;
-   choose one documented behavior:
    -   reject publication of the affected current projection; or
    -   preserve the link with an explicitly unsupported/unknown
        classification outside the accepted pair-health computation.

Because the current accepted DB constraint only allows `data` and `OOB`,
do not invent a third stored enum without an explicitly justified
migration.

------------------------------------------------------------------------

## 14. Line operational state

Canonical current operational meaning is:

``` text
UP
DOWN
UNKNOWN
```

Persistence follows the accepted lowercase values:

``` text
up
down
unknown
```

`UNKNOWN` is a first-class truth state, not an error string.

Use `UNKNOWN` when a trustworthy current UP/DOWN statement cannot be
made, including:

-   source returned no usable status;
-   status mapping is ambiguous;
-   latest observation is stale;
-   required query partially failed;
-   current observation is missing;
-   line identity is known but current state is not.

Never convert missing to DOWN.

Never convert stale to UP.

Never preserve an old UP indefinitely as if it were current.

------------------------------------------------------------------------

## 15. Freshness model

Current status and freshness are separate facts.

Define freshness using configuration appropriate to the source
polling/sample cadence.

At minimum current responses should be able to explain:

``` text
observed_at
ingested_at or equivalent provenance time
age_seconds
freshness_threshold_seconds
is_stale
effective current status
```

A source sample may say `up`, but if it is too old to prove current
state, the effective operational result is `UNKNOWN`/stale.

### 15.1 Clock discipline

Use timezone-aware timestamps.

Follow the application's accepted timezone contract.

Do not compare naive and aware datetimes.

Do not use frontend local time as the authority for backend freshness.

------------------------------------------------------------------------

## 16. Family-state derivation

For each existing pair, classify each line family independently.

Canonical family states:

``` text
UP
DOWN
PARTIAL
UNKNOWN
ABSENT
```

### 16.1 `ABSENT`

No lines of that family exist for the pair.

`ABSENT` is not failure.

Examples:

-   DATA exists, OOB absent --- valid;
-   OOB exists, DATA absent --- valid.

### 16.2 `UP`

The family exists and every required current line is fresh and UP.

### 16.3 `DOWN`

The family exists and every required current line is fresh and DOWN.

### 16.4 `PARTIAL`

The family exists, current evidence is fresh, and the family contains
both UP and DOWN lines.

### 16.5 `UNKNOWN`

The family exists but current source evidence is insufficient for a
truthful UP/DOWN/PARTIAL classification.

------------------------------------------------------------------------

## 17. Pair-health aggregation

Pair health is a backend/domain responsibility.

Canonical states:

``` text
HEALTHY
PARTIAL
CRITICAL
UNKNOWN
```

Phase 20 visual mapping:

``` text
HEALTHY  -> green
PARTIAL  -> yellow
CRITICAL -> red
UNKNOWN  -> gray
```

### 17.1 Precedence

Use deterministic precedence:

1.  prove `CRITICAL` when a present family is completely DOWN;
2.  otherwise return `UNKNOWN` if a present family cannot be classified
    truthfully;
3.  otherwise return `PARTIAL` if a present family is PARTIAL;
4.  otherwise return `HEALTHY` when every present family is UP.

`ABSENT` families do not participate as failures.

### 17.2 Truth table

  DATA family   OOB family   Pair state   Reason
  ------------- ------------ ------------ ----------------------------------
  UP            UP           HEALTHY      every existing line up
  UP            ABSENT       HEALTHY      all existing lines up
  ABSENT        UP           HEALTHY      all existing lines up
  PARTIAL       UP           PARTIAL      DATA redundancy survives
  UP            PARTIAL      PARTIAL      OOB redundancy survives
  PARTIAL       PARTIAL      PARTIAL      both families retain an UP line
  DOWN          UP           CRITICAL     all existing DATA down
  UP            DOWN         CRITICAL     all existing OOB down
  DOWN          ABSENT       CRITICAL     all existing DATA/all lines down
  ABSENT        DOWN         CRITICAL     all existing OOB/all lines down
  DOWN          DOWN         CRITICAL     all lines down
  UNKNOWN       UP           UNKNOWN      cannot prove healthy/partial
  UP            UNKNOWN      UNKNOWN      cannot prove healthy/partial
  UNKNOWN       ABSENT       UNKNOWN      existing family unresolved
  ABSENT        UNKNOWN      UNKNOWN      existing family unresolved

A pair with no DATA and no OOB lines does not exist and therefore has no
pair-health state.

### 17.3 Strong critical evidence with unrelated unknown data

If implementation can prove that a complete present family is DOWN from
fresh evidence, the pair may be `CRITICAL` even if unrelated optional
metrics are missing.

If line-status evidence itself is incomplete, do not manufacture
criticality.

Document and test the exact distinction between:

-   unknown **status evidence**;
-   missing **optional measurement**.

------------------------------------------------------------------------

## 18. Current measurements

Phase 19 may expose source-backed current values such as:

-   capacity;
-   throughput/traffic;
-   utilization;
-   latency.

A missing metric is `null`/unavailable, not zero.

Zero is valid only when the source actually reports zero with known
semantics.

### 18.1 Metric descriptor

For each metric family, preserve or document:

``` text
metric_key
display label if needed
unit
scope
aggregation
observed_at
source/provenance
availability
```

### 18.2 No invented formulas

Before computing pair-level metrics, settle the source semantics.

Questions that must be answered:

-   Is throughput directional?
-   If directional, should Phase 20 receive both directions?
-   Is pair traffic a sum, max, or source-provided aggregate?
-   Is latency average, max, p95, or per-line?
-   Is utilization already a percentage?
-   Is utilization capacity-weighted?
-   Is capacity additive across parallel circuits?
-   Are source units bits/sec, bytes/sec, Mbps, Gbps, ms, seconds?

Do not implement a formula because it "looks right."

------------------------------------------------------------------------

## 19. Historical data contract

Phase 20 requires bounded historical series below the topology.

Use the accepted half-open interval:

``` text
from <= timestamp < to
```

Use the configured application timezone semantics already established by
CloudVision.

Historical support should cover source-backed data for:

-   throughput/traffic;
-   utilization;
-   latency;
-   line status transitions;
-   failure/outage counts where derivable;
-   outage duration where derivable;
-   last state change;
-   recovery history.

The real Grafana may expose additional graphs. Phase 19 may extend the
normalized metric contract only after source meaning and units are
validated.

### 19.1 Current vs historical separation

Current topology means latest trustworthy operational state.

Historical range selection means a bounded chart/report interval.

Do not silently redefine "current topology" to mean "last point inside
the selected historical range."

------------------------------------------------------------------------

## 20. Historical storage strategy

Inspect the existing repository before choosing storage behavior.

Do not blindly persist every Grafana point forever.

Decide, based on source and query needs:

-   which status observations must be retained;
-   whether metric samples are stored locally or queried through Grafana
    on demand server-side;
-   retention;
-   downsampling;
-   rollups;
-   indexes;
-   deduplication.

The chosen design must support Phase 20 without browser-to-Grafana
credentials and without unbounded frontend payloads.

### 20.1 Preserve explainability

Any retention/downsampling design must preserve enough evidence to
explain:

-   why a line was shown DOWN;
-   when an outage began;
-   when it recovered;
-   why a pair became CRITICAL/PARTIAL;
-   which source observation supported the visible state.

------------------------------------------------------------------------

## 21. Transition and outage derivation

When source evidence supports it, derive transitions:

``` text
UP -> DOWN = confirmed outage start
DOWN -> UP = confirmed recovery
```

Do not create a new outage for:

``` text
DOWN -> DOWN
```

Do not turn an UNKNOWN/stale interval into confirmed downtime.

An outage representation, whether materialized or derived, should be
attributable to:

-   `dci_link_id`;
-   canonical pair;
-   line family;
-   outage start;
-   recovery time if known;
-   duration if computable;
-   evidence observations.

If a materialized outage table is proposed, justify why derived queries
over observations are insufficient.

------------------------------------------------------------------------

## 22. Ingestion pipeline

The logical pipeline should be explicit:

``` text
Grafana / datasource
        ↓
GrafanaAdapter
        ↓
validated source frames / typed source DTOs
        ↓
DCI mapper
        ↓
site identities
link identities + endpoints + family
status observations
optional measurements
        ↓
validation
        ↓
idempotent persistence
        ↓
current-state derivation
        ↓
family-state derivation
        ↓
pair-health aggregation
        ↓
accepted publication / sync state
        ↓
Phase 20 read API
```

Keep source mapping separate from domain aggregation.

------------------------------------------------------------------------

## 23. Safe publication semantics

A source query completing is not enough to publish a new current
projection.

A candidate run should be accepted only after required validation
succeeds.

Recommended logical sequence:

1.  start sync run;
2.  query source;
3.  validate response shape;
4.  normalize sites;
5.  validate site count;
6.  normalize links;
7.  validate link endpoints;
8.  normalize line families;
9.  normalize statuses;
10. normalize timestamps/units;
11. persist observations idempotently;
12. derive current state;
13. derive family state;
14. derive pair state;
15. validate internal consistency;
16. publish/advance successful sync state;
17. record success diagnostics.

If required steps fail:

-   do not advance the successful watermark/projection;
-   do not delete the previous valid topology;
-   preserve failure diagnostics;
-   allow old data to age into stale/UNKNOWN;
-   isolate the failure from unrelated source jobs.

------------------------------------------------------------------------

## 24. Idempotency

Repeated ingestion of the same source evidence must not create
duplicates.

Test at least:

-   same source run twice;
-   same observation twice;
-   duplicate series in one source response;
-   out-of-order observations;
-   retry after timeout;
-   display-name change with stable key;
-   A↔B vs B↔A endpoint ordering.

Idempotency must be enforced by both application logic and existing
database constraints where appropriate.

------------------------------------------------------------------------

## 25. Deactivation and disappearance semantics

A line disappearing from one query result does not automatically prove
the physical circuit was removed.

Discover and document source semantics before marking `active=false`.

Distinguish:

-   source query failed;
-   source returned incomplete data;
-   line is temporarily missing;
-   line was intentionally removed/decommissioned;
-   dashboard variable/filter hid the line.

Do not convert "not seen in one failed/partial poll" into deletion.

Use accepted project conventions for last-seen/active publication if
they exist.

------------------------------------------------------------------------

## 26. Scheduler and concurrency

Integrate with the existing scheduler/job architecture.

Do not create an unrelated daemon.

Required properties:

-   configuration-driven enable/disable;
-   configuration-driven poll interval;
-   one logical DCI sync at a time;
-   bounded request timeout;
-   bounded retry behavior;
-   no overlapping publication;
-   structured run metadata;
-   clear not-configured state;
-   clear disabled state;
-   Grafana failure isolated from ServiceNow/WhatsApp jobs.

If the project already has a shared advisory lock or job lock pattern,
reuse it carefully and test ownership/reentrancy semantics.

------------------------------------------------------------------------

## 27. Configuration and secret boundary

Expected configuration should follow existing project
naming/conventions. Examples already documented in planning include:

``` text
GRAFANA_URL
GRAFANA_SERVICE_ACCOUNT_TOKEN
```

Do not assume these exact names if the current repository already
defines canonical alternatives; inspect first.

Requirements:

-   credentials server-side only;
-   `.env` ignored;
-   `.env.example` placeholders only;
-   no token in source;
-   no token in tests/fixtures;
-   no token in frontend bundle;
-   no token in API response;
-   no token in logs;
-   no token in exception text;
-   TLS verification remains enabled;
-   no "temporary" hard-coded credential fallback.

CloudVision is read-only to Grafana.

------------------------------------------------------------------------

## 28. Error taxonomy

Do not collapse every failure into "Grafana error."

Classify failures sufficiently for operations and tests:

``` text
not_configured
authentication_failed
authorization_failed
tls_error
timeout
connection_error
rate_limited
source_http_error
datasource_not_found
query_invalid
response_malformed
mapping_ambiguous
site_count_invalid
line_identity_invalid
line_type_unrecognized
timestamp_invalid
partial_source_failure
internal_persistence_failure
publication_rejected
```

Public API errors should remain safe and not leak secrets/raw sensitive
payloads.

Structured logs may include safe identifiers, query purpose, run ID,
timing, counts, and error class.

------------------------------------------------------------------------

## 29. Provenance

CloudVision should be able to answer:

-   which source produced this line;
-   which source labels establish identity;
-   which observation produced this state;
-   when the source observed it;
-   when CloudVision ingested it;
-   whether it is stale;
-   which mapping version normalized it;
-   why the pair state is HEALTHY/PARTIAL/CRITICAL/UNKNOWN.

Do not store enormous raw payloads on every row merely for convenience.

Prefer compact, structured provenance sufficient for diagnosis.

------------------------------------------------------------------------

## 30. Backend read contract for Phase 20

Phase 19 must expose frontend-ready typed APIs.

Exact route names must follow the repository's current API conventions.
The conceptual contract is binding even if paths differ.

### 30.1 Current topology snapshot

Conceptually:

``` text
GET /api/.../dci/topology
```

Response must support:

``` text
source health / freshness
four source-discovered sites
only real connected pairs
pair stable identity
pair endpoint identities
pair state
total line count
DATA line count
OOB line count
current aggregate metrics when source-backed
pair freshness / newest observation
```

Do not include zero-line synthetic pairs.

### 30.2 Pair detail

Conceptually:

``` text
GET /api/.../dci/pairs/{pair_id}
```

Response must support:

``` text
pair identity
site identities and display names
pair state
family states
all real links
link_key
display_name
family
status
observed_at
freshness
capacity if available
traffic if available
latency if available
utilization if available
last transition/recovery if derivable
```

The frontend must not need to reconstruct DATA/OOB membership from
line-name parsing.

### 30.3 Historical series

Conceptually:

``` text
GET /api/.../dci/history?from=...&to=...&timezone=...
```

or repository-equivalent routes.

Requirements:

-   validated bounded range;
-   accepted half-open semantics;
-   server-side aggregation/downsampling;
-   source-backed units;
-   chart-ready timestamps;
-   no browser Grafana credential;
-   no unbounded raw-history dump.

### 30.4 Optional metadata endpoint

If useful under repository conventions, expose source-backed filter
metadata.

Do not maintain hidden frontend lists of site names or line names.

------------------------------------------------------------------------

## 31. API response semantics

Use explicit nullability.

Examples:

-   unavailable latency → `null`, not `0`;
-   unknown state → explicit `UNKNOWN`, not empty string;
-   absent family → explicit family count `0` or `ABSENT` in pair
    detail, but never a fake line;
-   stale source → explicit freshness fields;
-   no pair → no pair object.

Prefer stable machine fields plus human-safe display names.

Do not make Phase 20 parse presentation strings to recover domain
meaning.

------------------------------------------------------------------------

## 32. API consistency invariants

For one accepted snapshot:

``` text
sum(pair line counts) == count(active links represented by those pairs)
pair detail line count == topology pair line count
DATA count + OOB count == pair total line count
every returned link endpoint references a returned site
every returned pair contains >= 1 real link
no pair is duplicated by reversed endpoint order
HEALTHY pair has no effective DOWN/UNKNOWN line
CRITICAL reason is explainable from family state
```

Add tests for these invariants.

------------------------------------------------------------------------

## 33. Performance and boundedness

The demo is small; production design must not depend on that.

Avoid:

-   N+1 database queries per line;
-   one Grafana request per UI card;
-   one Grafana request per React component;
-   browser fan-out to Grafana;
-   unbounded history;
-   loading every observation to calculate one current snapshot;
-   repeated parsing of the same source payload.

Prefer:

-   batched source queries;
-   normalized typed mapping;
-   indexed latest-observation access;
-   server-side grouping;
-   bounded historical windows;
-   downsampling for large windows;
-   pair detail fetched on demand;
-   one current topology payload per refresh.

Use query plans/evidence before adding speculative indexes.

------------------------------------------------------------------------

## 34. Caching

Caching is optional and must not weaken truth semantics.

If used:

-   define cache key;
-   define TTL;
-   define freshness relationship;
-   do not let cache TTL exceed operational freshness in a way that
    creates false UP;
-   invalidate or version when source contract changes;
-   do not cache secrets;
-   do not make stale cache look current.

The persisted accepted projection may itself be the preferred
current-state cache.

------------------------------------------------------------------------

## 35. Observability

Add operationally useful structured diagnostics consistent with existing
project conventions.

Useful run fields include:

``` text
run_id
source_name
query purpose
started_at
finished_at
duration_ms
site_count
link_count
observation_count
pair_count
unknown_count
stale_count
accepted/rejected
error_class
safe error detail
```

Do not log:

-   tokens;
-   authorization headers;
-   full secret-bearing URLs;
-   unnecessarily large raw source payloads.

------------------------------------------------------------------------

## 36. Health/readiness behavior

Grafana being temporarily unavailable should not necessarily make the
entire CloudVision application unavailable.

Follow existing readiness philosophy.

Distinguish:

-   application process health;
-   DCI source configured/not configured;
-   last successful DCI sync;
-   current DCI data freshness;
-   current source failure.

The DCI API may return stale/unknown source metadata while unrelated
product areas remain operational.

------------------------------------------------------------------------

## 37. Testing strategy

Tests must prove semantics, not only code coverage.

### 37.1 Adapter tests

Cover:

-   successful authenticated request using mocked transport;
-   URL joining;
-   query parameter encoding;
-   timeout;
-   non-2xx;
-   malformed JSON;
-   malformed frame/series;
-   missing expected label;
-   additional unexpected label;
-   safe error redaction;
-   no token in logged/raised output.

### 37.2 Site tests

Cover:

-   exactly four arbitrary names;
-   Unicode/non-English names;
-   long names;
-   stable key + changed display name;
-   fewer than four;
-   more than four;
-   duplicate source identity;
-   ambiguous identity.

### 37.3 Link tests

Cover:

-   one line;
-   many lines on one pair;
-   same line repeated;
-   reversed endpoints;
-   line display-name change with stable key;
-   punctuation/spaces in line name;
-   source-native key preferred over display text;
-   two different links with same display name but different stable key.

### 37.4 Sparse topology tests

Cover:

-   four sites and six connected pairs;
-   four sites and five connected pairs;
-   four sites and one connected pair;
-   pair with zero lines absent;
-   no synthetic pair from site count;
-   several lines per real pair.

### 37.5 Family tests

Cover:

-   DATA only;
-   OOB only;
-   DATA + OOB;
-   source aliases mapping to accepted family;
-   unknown source family;
-   absent family not treated as down.

### 37.6 Status/freshness tests

Cover:

-   fresh UP;
-   fresh DOWN;
-   explicit UNKNOWN;
-   stale UP becomes effective UNKNOWN;
-   stale DOWN handling according to documented truth rule;
-   missing observation;
-   partial query failure;
-   timestamp exactly at freshness boundary.

### 37.7 Pair-health tests

Required direct cases:

1.  DATA UP + OOB UP → HEALTHY.
2.  DATA UP + OOB ABSENT → HEALTHY.
3.  DATA ABSENT + OOB UP → HEALTHY.
4.  DATA PARTIAL + OOB UP → PARTIAL.
5.  DATA UP + OOB PARTIAL → PARTIAL.
6.  DATA PARTIAL + OOB PARTIAL → PARTIAL.
7.  DATA DOWN + OOB UP → CRITICAL.
8.  DATA UP + OOB DOWN → CRITICAL.
9.  DATA DOWN + OOB ABSENT → CRITICAL.
10. DATA ABSENT + OOB DOWN → CRITICAL.
11. DATA DOWN + OOB DOWN → CRITICAL.
12. DATA UNKNOWN + OOB UP → UNKNOWN.
13. DATA UP + OOB UNKNOWN → UNKNOWN.
14. zero lines → no pair.

### 37.8 Idempotency tests

Cover:

-   same sync twice;
-   same observation twice;
-   same source key twice;
-   retry after persistence interruption;
-   out-of-order observations;
-   duplicate source frame;
-   duplicate pair ordering.

### 37.9 Historical tests

Cover:

-   half-open range;
-   timezone conversion;
-   DST boundary using accepted application semantics;
-   empty range;
-   invalid range;
-   maximum range;
-   downsampling;
-   unit preservation;
-   source missing metric;
-   current topology unaffected by historical filter.

### 37.10 Outage tests

Cover:

``` text
UP -> DOWN
DOWN -> DOWN
DOWN -> UP
UP -> UNKNOWN
UNKNOWN -> DOWN
DOWN -> UNKNOWN
```

Only source-backed confirmed transitions may become confirmed
outage/recovery facts.

### 37.11 Failure isolation tests

Cover:

-   Grafana fails while ServiceNow job remains unaffected;
-   Grafana fails while WhatsApp job remains unaffected;
-   failed DCI run does not advance successful state;
-   prior accepted projection remains;
-   prior data ages to stale/UNKNOWN.

### 37.12 API tests

Cover:

-   topology schema;
-   pair detail schema;
-   history schema;
-   no zero-line pair;
-   counts consistent;
-   no secrets;
-   bounded ranges;
-   arbitrary names;
-   null metric semantics;
-   stale metadata.

------------------------------------------------------------------------

## 38. Migration verification

If Phase 19 adds a migration, verify:

1.  current DB → new head;
2.  empty DB → new head;
3.  downgrade if project policy requires it;
4.  constraints;
5.  indexes;
6.  data preservation;
7.  no historical migration edits;
8.  data dictionary/model docs updated where required.

If no migration is needed, explicitly state that the existing accepted
DCI schema was sufficient.

------------------------------------------------------------------------

## 39. Static and quality gates

Use the repository's actual commands rather than inventing replacements.

At minimum, identify and run the applicable equivalents of:

-   backend unit/integration tests;
-   formatter check;
-   linter;
-   type checks if present;
-   migration validation;
-   API tests;
-   `git diff --check`.

Do not report "all tests passed" without exact command/output evidence.

If a full suite is too expensive or blocked by an unrelated pre-existing
failure, separate:

-   Phase 19 targeted result;
-   full-suite result;
-   unrelated pre-existing failure evidence.

------------------------------------------------------------------------

## 40. Live read-only acceptance

Unit fixtures are necessary but insufficient.

When a configured demo/development Grafana is available, perform
read-only cross-checking.

Produce an acceptance evidence table containing at least:

``` text
source endpoint/environment label
discovered site count
discovered site display names
discovered link count
real connected pair count
pairs with no source-backed line
DATA count per connected pair
OOB count per connected pair
UP/DOWN/UNKNOWN count
newest observation timestamp
freshness
available metric families
pair aggregate state + reason
```

Clearly label demo data as demo data.

Do not mutate Grafana.

Do not expose credentials in the report.

------------------------------------------------------------------------

## 41. Source-to-API reconciliation

For a sample of connected pairs, prove:

``` text
Grafana source line identities
        ==
CloudVision normalized dci_links
        ==
topology pair line counts
        ==
pair-detail returned lines
```

For sampled statuses, prove:

``` text
source observation
        ==
stored normalized observation
        ==
effective current line state
        ==
family state
        ==
pair aggregate state
```

For sampled historical metrics, prove source values/units align with API
output after any documented aggregation.

------------------------------------------------------------------------

## 42. Security verification

Before completion, verify:

-   no Grafana token in Git diff;
-   no token in frontend source;
-   no token in built frontend output if build is run;
-   no token in test snapshots;
-   no token in logs;
-   no token in API responses;
-   TLS verification not disabled;
-   adapter performs read-only operations;
-   errors redact authorization material.

Search the diff/repository for accidental secret inclusion using safe
patterns without printing secret values.

------------------------------------------------------------------------

## 43. Git safety

During implementation:

-   do not `git clean`;
-   do not reset unrelated work;
-   do not discard owner changes;
-   do not rewrite history;
-   do not stage unrelated files;
-   do not commit;
-   do not push.

Unless the owner later gives an explicit separate instruction, final
state is an uncommitted reviewed working tree.

Before and after implementation, record:

``` text
git status --short
git diff --stat
git diff --check
```

------------------------------------------------------------------------

## 44. Out of scope

Phase 19 must not:

-   implement the final DCI React topology;
-   implement the right-side pair drawer;
-   redesign the CloudVision shell;
-   implement Phase 21;
-   add AI-generated DCI status;
-   infer topology from WhatsApp;
-   infer topology from ServiceNow;
-   infer topology from screenshots;
-   assume a full mesh;
-   hard-code demo identities;
-   fabricate missing metrics;
-   build a generic monitoring platform unrelated to Phase 20;
-   perform Grafana writes/deletes;
-   expose Grafana credentials to the browser.

------------------------------------------------------------------------

## 45. Deliverables

Phase 19 implementation should leave the repository with:

1.  secure Grafana configuration boundary;
2.  tested `GrafanaAdapter` or repository-equivalent source adapter;
3.  documented source-contract mapping;
4.  normalized ingestion using existing `dci_sites`, `dci_links`,
    `dci_observations`;
5.  deterministic current line state/freshness;
6.  deterministic family state;
7.  deterministic pair-health aggregation;
8.  bounded historical data access;
9.  source-backed metric normalization;
10. safe scheduler integration;
11. typed Phase 20 read APIs;
12. structured diagnostics;
13. comprehensive automated tests;
14. live read-only acceptance evidence when source access exists;
15. documentation updates required by actual code/schema changes.

------------------------------------------------------------------------

## 46. Required implementation evidence

The final implementation report must include:

### Repository/base

-   branch;
-   HEAD;
-   Phase 18 acceptance/base evidence;
-   initial `git status --short`;
-   Alembic head before/after.

### Source contract

-   source route used;
-   datasource/query purpose;
-   identity labels;
-   status mapping;
-   family mapping;
-   timestamp semantics;
-   units;
-   metric scope;
-   freshness policy.

### Persistence

-   existing tables reused;
-   migrations added, if any;
-   exact reason for each schema change;
-   idempotency mechanism.

### Runtime/domain

-   discovered site validation;
-   sparse topology behavior;
-   multiple-line behavior;
-   current-state derivation;
-   family-state derivation;
-   pair-health derivation;
-   historical behavior;
-   failure behavior.

### API

-   routes;
-   response model names;
-   current topology example with safe/demo values;
-   pair-detail example with safe/demo values;
-   historical contract;
-   null/missing semantics.

### Tests

-   exact commands;
-   exact passed/failed counts;
-   targeted Phase 19 tests;
-   full applicable suite;
-   lint/format/type results;
-   migration results;
-   `git diff --check`.

### Live acceptance

-   demo/development source evidence;
-   source/API cross-check;
-   secret-safety confirmation.

### Final Git state

-   `git status --short`;
-   `git diff --stat`;
-   confirmation that no commit/push occurred unless separately
    authorized.

------------------------------------------------------------------------

## 47. Definition of done

Phase 19 is complete only when CloudVision can truthfully answer,
through its own backend contract:

-   Which four active sites does the configured Grafana-derived source
    currently define?
-   Which unordered site pairs actually have at least one real DCI
    circuit?
-   Which pairs do **not** exist because there are zero source-backed
    lines?
-   Exactly which real circuits belong to each connected pair?
-   Which circuit is DATA and which is OOB?
-   What is the latest trustworthy UP/DOWN/UNKNOWN state of each
    circuit?
-   Is each state fresh?
-   What is the state of each present family?
-   Why is the pair HEALTHY/PARTIAL/CRITICAL/UNKNOWN?
-   Which current metrics are genuinely available?
-   Which historical series are genuinely available?
-   What source evidence supports the visible answer?
-   Can Phase 20 consume all of this without a Grafana token, hard-coded
    identities, or a full-mesh assumption?

Completion requires automated proof, safe failure behavior, and live
read-only source reconciliation when access is available.

A successful Grafana HTTP request by itself is **not** Phase 19
completion.

------------------------------------------------------------------------

## 48. Acceptance checklist

Use this as the final owner-facing checklist.

### Source and security

-   [ ] Grafana is read-only.
-   [ ] Credentials are server-side only.
-   [ ] No credential appears in Git/frontend/log/API.
-   [ ] TLS verification remains enabled.
-   [ ] Supported API/datasource route is used.

### Identity and topology

-   [ ] Exactly four active sites are dynamically discovered/validated.
-   [ ] No production site name is hard-coded.
-   [ ] No production line name is hard-coded.
-   [ ] No full-mesh assumption exists.
-   [ ] Zero-line pair is absent.
-   [ ] Multiple circuits per pair work.
-   [ ] A↔B and B↔A group into one topology pair.

### Status and health

-   [ ] UP/DOWN/UNKNOWN are distinct.
-   [ ] Freshness is explicit.
-   [ ] DATA/OOB are explicit.
-   [ ] ABSENT family is not DOWN.
-   [ ] HEALTHY rule is tested.
-   [ ] PARTIAL rule is tested.
-   [ ] CRITICAL DATA-family outage is tested.
-   [ ] CRITICAL OOB-family outage is tested.
-   [ ] UNKNOWN/stale rule is tested.

### Persistence and history

-   [ ] Existing DCI schema reused.
-   [ ] Repeated ingestion is idempotent.
-   [ ] Historical range is bounded.
-   [ ] Half-open interval semantics are preserved.
-   [ ] Timezone behavior follows project contract.
-   [ ] Missing metric remains unavailable/null.
-   [ ] Outage/recovery evidence is source-backed.

### API and Phase 20 handoff

-   [ ] Current topology API is typed.
-   [ ] Pair detail API is typed.
-   [ ] Historical API is bounded/chart-ready.
-   [ ] Pair counts and detail counts reconcile.
-   [ ] Browser never needs Grafana credentials.
-   [ ] Current topology is separate from historical range.

### Verification

-   [ ] Targeted tests pass.
-   [ ] Applicable full suite result recorded.
-   [ ] Lint/format/type checks recorded.
-   [ ] Migration state recorded.
-   [ ] Live source reconciliation recorded when available.
-   [ ] `git diff --check` clean.
-   [ ] No commit/push unless explicitly authorized.

------------------------------------------------------------------------

## 49. Phase 20 handoff note

Phase 20 should be able to treat Phase 19 as the sole DCI backend
authority.

Phase 20 must not need to know:

-   Grafana panel IDs;
-   datasource query syntax;
-   site constants;
-   line constants;
-   source status encodings;
-   source line-family encodings;
-   pair-health formulas.

If Phase 20 must reconstruct those details, Phase 19's contract is
incomplete.

The correct boundary is:

``` text
Grafana complexity
        ↓
Phase 19 normalization and truth
        ↓
stable typed DCI API
        ↓
Phase 20 presentation
```

That boundary is the primary architectural acceptance criterion for this
phase.
