# Phase 19 --- Grafana DCI Ingestion

## Claude Execution Prompt --- Production / Deep Implementation Run

You are implementing **Phase 19 --- Grafana DCI Ingestion** for the
CloudVision repository.

Repository root:

``` text
C:\VSCode Projects\CloudVision
```

This is a production implementation task, not a mockup task and not a
planning-only review.

Read the complete implementation specification before editing:

``` text
PHASE_19_DCI_GRAFANA.implementation.md
```

Also read the current repository versions of:

``` text
PROJECT_SPEC.md
PHASES.md
DATA_DICTIONARY.md
DATABASE_MODEL.md
```

If those files live under a repository documentation directory rather
than the root, locate the canonical current versions. Do not assume an
outdated duplicate is authoritative.

The owner may also attach:

``` text
The owner may attach:
C:\VSCode Projects\CloudVision\docs\phases\20\PHASE_20_REFERENCE_OVERVIEW.png
C:\VSCode Projects\CloudVision\docs\phases\20\PHASE_20_REFERENCE_PAIR_DETAIL.png
```

Those images are UX/data-contract references for the future Phase 20
page. Their demo names, counts, metrics, colors, and values are **not
production data**.

------------------------------------------------------------------------

# 1. Operating mode

Work carefully and evidence-first.

Do not begin by generating a large patch from assumptions.

Use this sequence:

``` text
inspect
→ understand
→ report plan
→ implement
→ test
→ reconcile with live/read-only source
→ report evidence
```

Do not commit or push.

Do not stage unrelated files.

Do not delete or reset owner work.

Do not use destructive cleanup commands.

------------------------------------------------------------------------

# 2. Phase-order gate

Phase 19 may start only after Phase 18 has been completed and accepted.

Before changing code:

1.  show current branch;
2.  show current HEAD;
3.  show `git status --short`;
4.  verify Phase 18 implementation is present in the current base;
5.  inspect current Alembic head;
6.  inspect existing DCI schema/model code;
7.  inspect scheduler/sync patterns;
8.  inspect settings/secret patterns;
9.  inspect API/router/service patterns;
10. inspect current tests for DCI/Grafana, if any.

If Phase 18 is not accepted/present, **STOP** and report the exact
sequencing gap.

Do not implement Phase 20 UI.

------------------------------------------------------------------------

# 3. Document authority and conflict handling

Treat these as binding project inputs:

-   current actual repository;
-   current `PROJECT_SPEC.md`;
-   current `PHASES.md`;
-   current `DATA_DICTIONARY.md`;
-   current `DATABASE_MODEL.md`;
-   `PHASE_19_DCI_GRAFANA.implementation.md`;
-   this execution prompt.

Do not silently reconcile contradictions.

If a planning document conflicts with the actual accepted schema:

1.  identify the conflict;
2.  quote/reference the relevant repository evidence;
3.  preserve accepted invariants;
4.  choose the smallest safe change;
5.  explain the decision before broad schema work.

The accepted DCI model is currently expected to use:

``` text
dci_sites
dci_links
dci_observations
```

Do **not** create a parallel `dci_lines`, `grafana_links`, or
`grafana_observations` model without strong repository evidence and
explicit justification.

------------------------------------------------------------------------

# 4. Product truth --- memorize before coding

Grafana, or the configured Grafana-backed datasource route, is the
operational authority for DCI.

The only topology fact CloudVision may know in advance is:

``` text
expected active site count = 4
```

That does **not** mean:

``` text
known site names
known site IDs
six pair connections
full mesh
known line names
known line counts
known DATA/OOB membership
known status
known throughput
known latency
known capacity
```

All of those are source-derived.

Production logic must survive all four site names and every line name
changing.

------------------------------------------------------------------------

# 5. Critical sparse-topology rule

There may be two sites with **zero DCI lines** between them.

Therefore:

> A site pair exists only when the source exposes at least one real DCI
> line/circuit between those sites.

If a pair has zero source-backed lines:

-   no topology relationship exists;
-   no backend synthetic pair should be published for Phase 20;
-   no edge should later be rendered;
-   no aggregate tile should later be rendered;
-   do not label it DOWN;
-   do not label it UNKNOWN;
-   do not return it merely to complete a six-pair matrix.

Four sites do not imply six connected pairs.

Add direct tests proving this.

------------------------------------------------------------------------

# 6. Multiple circuits per pair

A real pair may contain several independent DCI circuits.

The accepted model has:

``` text
dci_links.link_key
```

as circuit identity.

Do not move uniqueness to:

``` text
(site_a_id, site_b_id)
```

because that would collapse legitimate parallel circuits.

A↔B and B↔A must group into one topology pair while preserving every
separate `dci_links` row.

------------------------------------------------------------------------

# 7. Source discovery before implementation

Use the configured demo/development Grafana read-only when available.

Current demo/reference URL:

`https://eloquentsushi1888.grafana.net/d/han62lx/dci-lines-status-demo?from=now-6h&to=now&timezone=browser&var-dc=TLV-DC1&var-peer=HFA-DC1`

The owner states:

-   this is demo data;
-   the real company Grafana has additional graphs;
-   the real source may differ in names/series.

Do not treat the demo dashboard structure as the domain schema.

Before finalizing the adapter, determine and document:

-   supported API/datasource route;
-   datasource UID/type where relevant;
-   source labels identifying site;
-   source labels identifying peer;
-   source labels identifying circuit;
-   source line-family representation;
-   source status representation;
-   source timestamp semantics;
-   metric names;
-   metric units;
-   metric scope;
-   sampling interval;
-   historical query behavior;
-   missing-data behavior.

Prefer supported Grafana/datasource APIs.

Do not scrape rendered dashboard HTML unless there is no supported route
and you have stopped to explain why.

------------------------------------------------------------------------

# 8. Secret and network boundary

Grafana credentials remain server-side.

Inspect current repository configuration first.

Planning documentation has referenced variables such as:

``` text
GRAFANA_URL
GRAFANA_SERVICE_ACCOUNT_TOKEN
```

Use the repository's canonical names if they differ.

Hard requirements:

-   no token in source;
-   no token in frontend;
-   no token in API output;
-   no token in logs;
-   no token in test snapshots;
-   no token in exception messages;
-   no token committed to Git;
-   TLS verification stays enabled;
-   no browser-to-Grafana credentialed calls;
-   no Grafana write/delete operations.

Never print a real token while proving configuration.

------------------------------------------------------------------------

# 9. Existing schema --- inspect, then reuse

Verify actual current definitions before coding.

Expected accepted model:

## `dci_sites`

Expected concepts include:

``` text
site_key
display_name
active
metadata
```

## `dci_links`

Expected concepts include:

``` text
link_key
site_a_id
site_b_id
link_type
display_name
active
metadata
```

Expected family constraint:

``` text
data
OOB
```

## `dci_observations`

Expected concepts include:

``` text
dci_link_id
observed_at
status
source_name
source_observation_key
payload_hash
metadata
```

Expected statuses:

``` text
up
down
unknown
```

Do not change schema merely to make implementation aesthetically
cleaner.

A migration requires source/query evidence.

------------------------------------------------------------------------

# 10. Architecture to implement

Keep the following boundaries explicit:

``` text
Grafana / datasource
        ↓
GrafanaAdapter
        ↓
typed validated source frames/records
        ↓
DCI source mapper
        ↓
canonical sites
canonical links
normalized observations
normalized optional metrics
        ↓
idempotent persistence
        ↓
current-state service
        ↓
family-state service
        ↓
pair-health service
        ↓
typed read API
        ↓
Phase 20
```

Grafana-specific panel/query details must not leak into React or
pair-health code.

Pair-health rules must not live in `GrafanaAdapter`.

------------------------------------------------------------------------

# 11. Site identity

Implement stable source-backed site identity.

Prefer a source-native stable key.

Do not use display name as identity when a stronger key exists.

Validate exactly four active sites for the intended deployment.

If source yields fewer/more than four:

-   do not invent sites;
-   do not discard sites to force four;
-   reject/flag the candidate current projection according to existing
    publication conventions;
-   preserve diagnostics;
-   preserve prior accepted projection;
-   allow prior state to become stale rather than claiming health.

Add tests for arbitrary and Unicode site names.

------------------------------------------------------------------------

# 12. Link identity

Implement stable circuit identity.

Prefer:

1.  source-native circuit/interface/series key;
2.  deterministic composite of actual source labels.

Never use array position.

Preserve enough safe source labels to diagnose identity mapping.

A display-name change must not create a new circuit if stable source
identity is unchanged.

Two circuits may have the same display name if their stable source keys
differ.

------------------------------------------------------------------------

# 13. Pair canonicalization

Treat topology pairs as unordered:

``` text
A ↔ B == B ↔ A
```

Canonicalize deterministically.

Do not duplicate pairs when source series reverse endpoint order.

Direction-specific traffic may remain directional under one physical
pair.

------------------------------------------------------------------------

# 14. DATA/OOB normalization

Canonical product families are:

``` text
DATA
OOB
```

Respect the accepted persistence representation, currently expected as:

``` text
data
OOB
```

Create one explicit mapping layer from source values.

Do not infer family from arbitrary line-name substring unless the real
source contract explicitly requires and documents that mapping.

Unknown family must never silently become DATA.

Because the accepted DB constraint may only allow `data`/`OOB`, do not
invent `UNKNOWN_TYPE` storage without migration evidence. Prefer
publication rejection/diagnostic behavior if classification is required
for correctness.

------------------------------------------------------------------------

# 15. UP/DOWN/UNKNOWN normalization

Canonical operational meaning:

``` text
UP
DOWN
UNKNOWN
```

Do not default missing state to UP.

Do not default missing state to DOWN.

Use UNKNOWN when source evidence cannot support a current binary
statement.

Examples:

-   missing status;
-   ambiguous mapping;
-   stale observation;
-   partial query failure;
-   known line with no current sample.

------------------------------------------------------------------------

# 16. Freshness

Implement explicit freshness.

A historical `UP` is not current forever.

Define a configuration-driven threshold consistent with source cadence.

Current API/domain state should be able to explain:

``` text
observed_at
age_seconds
is_stale
effective status
```

Use timezone-aware backend timestamps.

Test the exact threshold boundary.

------------------------------------------------------------------------

# 17. Family state

For every present pair, derive DATA and OOB independently as:

``` text
UP
DOWN
PARTIAL
UNKNOWN
ABSENT
```

Rules:

-   `ABSENT`: no lines of that family;
-   `UP`: family exists and every required current line is fresh UP;
-   `DOWN`: family exists and every required current line is fresh DOWN;
-   `PARTIAL`: family has a fresh mix of UP and DOWN;
-   `UNKNOWN`: family exists but cannot be truthfully classified.

ABSENT is not DOWN.

This distinction is mandatory.

------------------------------------------------------------------------

# 18. Pair-health rule --- implement once

Backend/domain owns the aggregate.

Canonical states:

``` text
HEALTHY
PARTIAL
CRITICAL
UNKNOWN
```

Use this precedence:

``` text
if any PRESENT family is completely DOWN:
    CRITICAL
elif any PRESENT family is UNKNOWN:
    UNKNOWN
elif any PRESENT family is PARTIAL:
    PARTIAL
elif every PRESENT family is UP:
    HEALTHY
```

A pair with zero total lines does not exist.

Required examples:

``` text
DATA UP      + OOB UP      -> HEALTHY
DATA UP      + OOB ABSENT  -> HEALTHY
DATA ABSENT  + OOB UP      -> HEALTHY
DATA PARTIAL + OOB UP      -> PARTIAL
DATA UP      + OOB PARTIAL -> PARTIAL
DATA DOWN    + OOB UP      -> CRITICAL
DATA UP      + OOB DOWN    -> CRITICAL
DATA DOWN    + OOB ABSENT  -> CRITICAL
DATA ABSENT  + OOB DOWN    -> CRITICAL
DATA UNKNOWN + OOB UP      -> UNKNOWN
```

Add direct unit tests for every branch.

Do not let Phase 20 independently recompute this rule.

------------------------------------------------------------------------

# 19. Metrics --- source-backed only

Phase 20 may need:

-   capacity;
-   throughput/traffic;
-   utilization;
-   latency;
-   historical failures/outages.

The real Grafana may expose more.

For each metric actually implemented, document:

-   source query;
-   metric key;
-   unit;
-   scope;
-   directionality;
-   timestamp semantics;
-   aggregation;
-   null/missing behavior.

Do not invent formulas.

Do not convert missing to zero.

If a pair-level value is derived, add tests for the exact formula.

------------------------------------------------------------------------

# 20. Current topology vs historical range

Keep these semantics separate:

``` text
topology + pair detail = latest trustworthy current state
historical graphs       = selected bounded time range
```

Changing a chart time range must not silently redefine the meaning of
current topology.

This separation must be visible in service/API design.

------------------------------------------------------------------------

# 21. Historical contract

Use the accepted half-open interval:

``` text
from <= timestamp < to
```

Use the application's configured timezone contract.

Support bounded server-side historical queries.

Do not make the browser download all raw observations and aggregate them
locally.

For large windows, use source/query-appropriate
aggregation/downsampling.

Test DST/timezone behavior using existing project conventions.

------------------------------------------------------------------------

# 22. Observation persistence and idempotency

Repeated polling must be safe.

Prove:

-   same sample twice does not duplicate;
-   same run twice does not duplicate;
-   source retry does not duplicate;
-   duplicate series does not duplicate;
-   out-of-order samples remain valid;
-   A↔B/B↔A does not duplicate pair;
-   stable key + changed display name updates identity metadata rather
    than creating a new physical circuit.

Use existing DB uniqueness rather than replacing it.

------------------------------------------------------------------------

# 23. Safe publication

A partial or failed Grafana run must not replace the last accepted
current projection.

Implement according to existing CloudVision sync/publication
conventions.

Candidate acceptance should validate at least:

-   source response usable;
-   site identities valid;
-   exactly four active sites;
-   link endpoints valid;
-   link identities valid;
-   line families valid;
-   statuses/timestamps valid;
-   required current-state queries complete enough to publish.

On failure:

-   record failure;
-   preserve prior accepted projection;
-   do not advance successful sync state;
-   allow freshness to age;
-   expose stale/UNKNOWN;
-   do not show fake green.

------------------------------------------------------------------------

# 24. Source disappearance/deactivation

Do not mark a line inactive merely because one poll omitted it.

First determine source semantics.

Differentiate:

-   failed query;
-   partial response;
-   dashboard filter effect;
-   temporary absence;
-   true decommission/removal.

Only update `active` based on a documented, source-backed rule.

------------------------------------------------------------------------

# 25. Scheduler integration

Use existing scheduler/job infrastructure.

Do not create an unrelated daemon.

Requirements:

-   config-driven enablement;
-   config-driven cadence;
-   one logical DCI sync at a time;
-   bounded timeout;
-   bounded retries;
-   no overlapping publication;
-   structured run metadata;
-   failure isolated from ServiceNow/WhatsApp.

Inspect any existing locking primitives before reuse. Do not introduce
self-lock/deadlock behavior.

------------------------------------------------------------------------

# 26. Error classification

Implement structured errors/diagnostics for materially different cases,
such as:

``` text
not_configured
authentication_failed
authorization_failed
timeout
connection_error
tls_error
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
persistence_failure
publication_rejected
```

Do not leak raw credentials or authorization headers.

------------------------------------------------------------------------

# 27. Provenance

Preserve enough provenance to explain:

-   where a line came from;
-   what labels established its identity;
-   what observation established status;
-   source observation time;
-   ingestion time;
-   freshness;
-   mapping version/contract;
-   pair-health reason.

Do not store huge redundant raw payloads in every observation if compact
provenance is sufficient.

------------------------------------------------------------------------

# 28. Phase 20 read API

Follow current repository route/model conventions.

The API must support three capabilities.

## A. Current topology

Return:

-   source health/freshness;
-   four dynamic sites;
-   only real connected pairs;
-   stable pair identity;
-   endpoints;
-   pair health;
-   total line count;
-   DATA count;
-   OOB count;
-   current source-backed metrics when available.

No zero-line synthetic pairs.

## B. Selected pair detail

Return every real circuit with:

-   stable identity;
-   display name;
-   DATA/OOB;
-   UP/DOWN/UNKNOWN;
-   observation time;
-   freshness;
-   capacity if available;
-   traffic if available;
-   latency if available;
-   utilization if available;
-   last transition/recovery if derivable.

Do not make frontend parse line names to determine family.

## C. Historical series

Accept normalized bounded time range and return chart-ready
source-backed series.

Do server-side aggregation/downsampling where needed.

No direct browser-to-Grafana request.

------------------------------------------------------------------------

# 29. API invariants

Add tests proving:

``` text
every pair has >= 1 line
no reversed duplicate pair
pair detail count == topology pair count
DATA count + OOB count == total count
every link endpoint references a returned site
missing metric remains null/unavailable
no secret appears
```

If an API schema already exists, extend it minimally and preserve
compatibility where required.

------------------------------------------------------------------------

# 30. Outage/transition semantics

Where source history supports it:

``` text
UP -> DOWN = outage start
DOWN -> UP = recovery
```

Do not create repeated outages for `DOWN -> DOWN`.

Do not convert UNKNOWN/stale time into confirmed downtime.

If you materialize outages, justify why.

If you derive them on read, prove query performance.

------------------------------------------------------------------------

# 31. Migration policy

Before any migration:

1.  inspect current Alembic head;
2.  inspect ORM;
3.  inspect `DATA_DICTIONARY.md`;
4.  inspect `DATABASE_MODEL.md`;
5.  prove the source/API requirement cannot be represented cleanly
    today.

If migration is required:

-   append only;
-   never edit historical migration;
-   keep it minimal;
-   preserve data;
-   test existing DB upgrade;
-   test clean DB;
-   update schema docs according to repository convention.

If no migration is required, say so explicitly in final report.

------------------------------------------------------------------------

# 32. Performance

Do not optimize blindly, but do not build demo-only behavior.

Avoid:

-   N+1 DB queries;
-   N+1 Grafana calls;
-   unbounded history;
-   frontend aggregation of raw history;
-   one source request per card;
-   loading all observations for current state.

Prefer:

-   batched source queries;
-   indexed latest-state access;
-   grouped DB reads;
-   bounded history;
-   downsampling;
-   pair detail on demand.

Use actual query plans/evidence before speculative indexes.

------------------------------------------------------------------------

# 33. Tests --- minimum mandatory matrix

Create/extend automated tests for all of the following.

## Identity/topology

-   four arbitrary site names;
-   arbitrary Unicode line names;
-   stable site key + changed display name;
-   stable link key + changed display name;
-   multiple links same pair;
-   pair with zero lines absent;
-   fewer than six pair connections valid;
-   A↔B and B↔A one pair.

## Family

-   DATA only;
-   OOB only;
-   both;
-   absent family;
-   unrecognized source type.

## Status/freshness

-   fresh UP;
-   fresh DOWN;
-   explicit UNKNOWN;
-   stale UP;
-   stale DOWN;
-   missing observation;
-   partial source failure.

## Pair health

-   all existing lines UP → HEALTHY;
-   mixed with surviving redundancy → PARTIAL;
-   all DATA DOWN → CRITICAL;
-   all OOB DOWN → CRITICAL;
-   all lines DOWN → CRITICAL;
-   stale/unknown evidence → UNKNOWN;
-   zero OOB does not mean OOB DOWN;
-   zero DATA does not mean DATA DOWN.

## Idempotency

-   duplicate run;
-   duplicate observation;
-   duplicate source frame;
-   out-of-order observations;
-   retry.

## History

-   half-open range;
-   timezone;
-   DST according to existing app contract;
-   bounded maximum range;
-   aggregation/downsampling;
-   missing metric.

## Failure isolation

-   Grafana unavailable;
-   auth failure;
-   malformed response;
-   site-count mismatch;
-   mapping ambiguity;
-   DCI failure does not break other jobs;
-   failed run does not replace accepted projection.

## API

-   topology contract;
-   pair detail contract;
-   history contract;
-   count reconciliation;
-   null semantics;
-   secret absence.

------------------------------------------------------------------------

# 34. Live read-only acceptance

If demo/development Grafana access is configured, perform a real
read-only acceptance.

Do not stop at "HTTP 200."

Report:

``` text
site count
site names
link count
connected pair count
pairs with no lines
DATA/OOB count per pair
UP/DOWN/UNKNOWN count
newest observation
freshness
available metrics
pair health + reason
```

Then cross-check several lines and pairs against the source.

Clearly label all demo values as demo.

If live access is unavailable, do not invent results. Report exactly
what configuration/access is missing and rely on automated fixtures only
for the blocked portion.

------------------------------------------------------------------------

# 35. Quality gates

Use repository-native commands.

Run:

1.  targeted Phase 19 tests;
2.  applicable backend suite;
3.  formatter check;
4.  linter;
5.  type checks if present;
6.  migration validation if schema changed;
7.  API tests;
8.  `git diff --check`.

Record exact commands and exact results.

Do not summarize a failed command as passed.

------------------------------------------------------------------------

# 36. Security verification before completion

Check the diff and generated/built artifacts, where applicable, for
accidental secret exposure.

Confirm:

-   no token/password in diff;
-   no token in frontend;
-   no token in API fixtures;
-   no token in logs;
-   TLS verification enabled;
-   Grafana operations read-only.

Do not print the real secret during this verification.

------------------------------------------------------------------------

# 37. Git safety

Do not:

-   commit;
-   push;
-   merge;
-   rebase;
-   reset;
-   clean;
-   discard unrelated changes.

At the end show:

``` text
git status --short
git diff --stat
git diff --check
```

If the working tree contained pre-existing unrelated changes,
distinguish them from Phase 19 changes.

------------------------------------------------------------------------

# 38. Prohibited shortcuts

Do not:

-   hard-code site names;
-   hard-code line names;
-   hard-code six pairs;
-   build a full mesh;
-   infer topology from the reference images;
-   infer status using an LLM;
-   use WhatsApp as DCI status authority;
-   use ServiceNow as DCI status authority;
-   convert missing metric to zero;
-   convert stale status to UP;
-   convert missing status to DOWN;
-   duplicate the accepted DCI schema;
-   disable TLS verification;
-   expose Grafana token to browser;
-   implement the full Phase 20 page;
-   add unrelated architecture.

------------------------------------------------------------------------

# 39. Reference-image contract

If the two images are attached:

## `PHASE_20_REFERENCE_OVERVIEW.png`

Use it to understand that Phase 20 needs:

-   four dynamic site cards;
-   sparse real connections;
-   one aggregate tile per real connected pair;
-   dynamic line count;
-   pair health;
-   source-backed compact measurements;
-   historical graphs.

## `PHASE_20_REFERENCE_PAIR_DETAIL.png`

Use it to understand that Phase 20 needs:

-   selected pair identity;
-   all real lines;
-   DATA/OOB grouping;
-   per-line state;
-   per-line source-backed metrics;
-   freshness/last change where available.

Do not implement their final visual layout in Phase 19.

Do not copy demo values from them.

------------------------------------------------------------------------

# 40. Required final report

Your final report must be detailed and evidence-based.

Use these sections.

## A. Base and scope

Report:

-   branch;
-   HEAD;
-   Phase 18 base verification;
-   initial Git status;
-   files changed by Phase 19;
-   explicit confirmation Phase 20 UI was not implemented.

## B. Existing DCI model

Report:

-   actual `dci_sites` model;
-   actual `dci_links` model;
-   actual `dci_observations` model;
-   constraints reused;
-   migrations added or "none."

## C. Grafana source contract

Report:

-   read route used;
-   source labels/fields;
-   site identity mapping;
-   link identity mapping;
-   DATA/OOB mapping;
-   UP/DOWN/UNKNOWN mapping;
-   timestamp semantics;
-   freshness;
-   metric units/scope;
-   historical behavior.

Never report secret values.

## D. Ingestion/publication

Report:

-   adapter;
-   mapper;
-   persistence;
-   idempotency;
-   candidate validation;
-   successful publication behavior;
-   failure behavior.

## E. Topology semantics

Report proof that:

-   exactly four sites are dynamically validated;
-   site names are not hard-coded;
-   line names are not hard-coded;
-   zero-line pair is absent;
-   multiple links per pair work;
-   reversed endpoints do not duplicate pair.

## F. Health semantics

Report:

-   family-state implementation;
-   pair-health implementation;
-   freshness behavior;
-   CRITICAL precedence;
-   UNKNOWN behavior;
-   absent family behavior.

## G. Metrics/history

Report:

-   metrics actually supported;
-   metrics unavailable in source;
-   units;
-   aggregation formulas;
-   bounded history;
-   outage/transition behavior.

Do not claim support for a metric that was not
implemented/source-validated.

## H. API

Report:

-   routes;
-   response models;
-   topology contract;
-   pair-detail contract;
-   historical contract;
-   current-vs-history distinction.

## I. Verification

Report exact:

-   test commands;
-   pass/fail counts;
-   lint result;
-   format result;
-   type-check result;
-   migration result;
-   live acceptance result;
-   `git diff --check`.

## J. Remaining risks

List only real unresolved items.

Examples:

-   production Grafana labels not yet available;
-   demo lacks a production metric;
-   live credentials unavailable;
-   source semantics need owner confirmation.

Do not hide a blocker behind "future improvement."

## K. Final Git state

Report:

``` text
git status --short
git diff --stat
```

End with explicit:

``` text
NO COMMIT.
NO PUSH.
```

unless the owner separately authorized them.

------------------------------------------------------------------------

# 41. Definition of success

Do not declare Phase 19 complete merely because Grafana can be queried.

Declare it complete only when the implementation and evidence prove that
CloudVision can provide Phase 20 with a stable, typed, source-backed DCI
contract containing:

-   four dynamically discovered/validated sites;
-   only real connected site pairs;
-   multiple real circuits per pair;
-   DATA/OOB classification;
-   current UP/DOWN/UNKNOWN per circuit;
-   freshness;
-   deterministic family state;
-   deterministic pair health;
-   source-backed current metrics;
-   bounded historical series;
-   safe failure semantics;
-   no browser Grafana credential;
-   no hard-coded production identities;
-   no full-mesh assumption.

The desired architecture is:

``` text
Grafana complexity
        ↓
Phase 19 source adapter + normalization + truth
        ↓
stable CloudVision DCI API
        ↓
Phase 20 presentation
```

If Phase 20 would still need to understand Grafana panel IDs, datasource
query syntax, source status encodings, source family encodings, or
pair-health rules, Phase 19 is not complete.
