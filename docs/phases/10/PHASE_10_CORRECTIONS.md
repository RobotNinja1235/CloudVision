# Phase 10 — Audit Corrections

**Status:** FINAL — accepted by independent product-correctness review.

Four independent review rounds were needed. Every finding was real, and the
trail below is kept rather than tidied away.

| finding | what it was | status |
|---|---|---|
| `CV-10-001` | retrieval could return a superseded generation | **RESOLVED** |
| `CV-10-002` | activation was not serialized with authoritative commits; then, the cutover finalised against a stale projection boundary | **RESOLVED** |
| `CV-10-003` | write primitives did not verify generation writability; then, the privileged capability was forgeable and revivable | **RESOLVED** |
| `CV-10-004` | refresh/reconciliation reported success after failures | **RESOLVED** |
| `CV-07-001` | classification CLI reported success when the work had not run | **RESOLVED** |
| `CV-FINAL-10-001` | a Phase 07 reclassification never became owed work | **RESOLVED** |
| `CV-FINAL-10-002` | two-sided completeness was documented but not binding | **RESOLVED** |

**Final independent acceptance: PASS.** Phases 01–10 all pass, the Phase 10
scorecard is 33/33, and no blockers remain. Phase 10 is FINAL and Phase 11 is
safe to begin once this work is committed and pushed.

**Scope:** corrections to the delivered Phase 10 work following the independent
Codex Phase 01–10 audit. Not a new phase, and not a re-specification: the
generation lifecycle, the completeness proof, the freshness rule, the document
framework and the CLI surface are unchanged. What changed is where three
invariants are enforced.

The audit raised five findings. Four belong here; the fifth
(`CV-07-001`) is recorded in
[`../7/PHASE_07_CLI_CORRECTION.md`](../7/PHASE_07_CLI_CORRECTION.md). The two
integration corrections it required of earlier phases are recorded in
[`../5/PHASE_05_CORRECTION.md`](../5/PHASE_05_CORRECTION.md) and
[`../9/PHASE_09_CORRECTION.md`](../9/PHASE_09_CORRECTION.md).

---

## CV-10-001 — Retrieval could return a superseded generation

### What was wrong

Retrieval resolved the active generation, closed the session, embedded the
query, then opened a second session, re-confirmed the generation was still
active, and searched it. Three statements, and the last two are separate
statements under `READ COMMITTED` — so each takes its own snapshot. A cutover
committing between the confirmation and the similarity query left the search
running explicitly against a generation that had already been superseded. Its
documents and vectors are still physically present, because that is what makes
rollback possible, so the query succeeded and returned an ordinary looking
ranked list from a generation nobody was reading.

The confirmation was not useless — it closed the much wider window around the
embedding call — but it answered a question about the past.

### The correction

The proof and the search are now **one statement**, and therefore one snapshot.
The active-generation row is a row source, left-joined to a lateral top-k that
is correlated to it:

```sql
SELECT g.generation_id, m.*
FROM (SELECT id AS generation_id
      FROM search_index_generations
      WHERE id = :generation AND status = 'active'
        AND compatibility_key = :key) AS g
LEFT JOIN LATERAL (
    SELECT ... FROM search_chunks JOIN search_documents ...
    WHERE search_documents.generation_id = g.generation_id
      AND search_documents.status = 'current'
    ORDER BY embedding <=> :vector, document_id, chunk_index
    LIMIT :limit
) AS m ON true
```

The candidate chunks are scoped by the very row that proves the generation is
current, so there is no execution in which a result comes from a generation
that was not active in the snapshot the search ran in.

The outer join is what keeps the two empty answers distinct:

| result | meaning |
|---|---|
| no rows | the generation is no longer active — retry |
| one row, `document_id` NULL | still active, nothing matched — a real empty answer |
| *n* rows | results |

Collapsing those two would turn a cutover into a confident "no results found",
which is the worst available answer: wrong, and indistinguishable from normal.

Retries stay bounded at `MAX_RESOLUTION_ATTEMPTS`. Exhaustion raises
`IncompatibleGenerationError` rather than returning `[]` — an empty list would
hide continuous churn behind an answer that looks like an empty index.

Query embedding still runs with no transaction open. Result provenance now
comes from the statement's own guard column rather than from the Python
variable, so `generation_id` names the generation the rows actually came from.

### Tests

`tests/schema/search/test_linearization.py`

- the statement yields nothing once the generation is superseded, proven with
  the old generation's documents and vectors still present
- zero matches against an active generation is one row with a NULL document id
- a search with no matches returns `[]`
- a cutover between resolution and the statement causes a retry (the window the
  old protocol left open, forced by patching `build_query`)
- results name the generation they came from
- endless churn raises rather than looping or returning `[]`

`tests/schema/search/test_concurrency.py` keeps the pre-existing cover: no
transaction open across embedding, and a cutover during embedding retries.

### Mutations

- *retrieval drops the active-generation guard from its statement*
- *retrieval treats a changed generation as an empty result*

---

## CV-10-002 — Activation was not serialized with authoritative commits

### What was wrong

The Phase 10 writer barrier serialised **search** writers against the cutover.
It said nothing about authoritative source publication, so a Phase 05 mirror
commit or a Phase 09 projection replacement could land at any point during a
cutover.

The delivered defence was the post-activation proof: after activating, the
cutover proves completeness again and repairs anything it finds. The argument
was that for any commit C, either C is visible to that proof and is repaired,
or C committed after the proof's snapshot and therefore after activation, so
its post-commit index hook resolves the new generation.

The second half of that argument is the defect. That hook is best-effort *by
design* — Phase 05 swallows every indexing failure so the authoritative mirror
never depends on an embedding backend, a process can die between the source
commit and the hook, and Phase 09 has no such hook at all. An invariant was
resting on something explicitly permitted to fail.

### The correction

One **source-publication barrier**, in `app/services/source_publication.py`,
shared by all three participants.

**Authoritative publishers take it shared and transaction-scoped**
(`pg_advisory_xact_lock_shared`), acquired immediately before their first
authoritative write and released by the commit itself. There is no release call
to forget and no path where an exception leaves it held; "held" means exactly
"this commit has not landed yet".

**The cutover takes it exclusively**, around the final catch-up, proof,
activation and post-activation proof — and only around those. The expensive
build work happens before it is acquired.

The invariant becomes:

> every authoritative commit either happens-before the activation, and is
> therefore visible to the final proof, or happens-after it, and is therefore
> discoverable as work owed to the generation that is now active.

There is no third case, and neither case depends on a hook surviving.

### Global lock order

One order, everywhere:

```text
source-publication barrier  ->  search writer barrier  ->  row locks
```

- The **cutover** is the only caller that holds two, and takes them in that
  order.
- **Authoritative publishers** take the source barrier then row locks. They
  never take the search writer barrier while holding it — their classification
  and indexing hooks run *after* the commit that released it, which is also
  what keeps an authoritative ServiceNow commit from ever waiting on a model.
- **Search publishers** take the writer barrier then row locks, and never take
  the source barrier at all.

No cycle can form because nothing acquires the source barrier while holding
either of the other two.

### Why blocking rather than polling

`pg_try_advisory_lock` never queues, so a stream of shared publishers can starve
an exclusive waiter indefinitely — and a ServiceNow cycle publishes pages back
to back, which is exactly that stream. The blocking forms queue in the lock
manager, so a waiting exclusive request also holds off the shared requests
behind it. `lock_timeout` keeps it bounded: an operator sees a clear failure
rather than a wedged process. A publisher that cannot take the barrier aborts
its transaction, which is the safe direction — the source of truth still holds
the record and the next cycle re-reads it.

### Crash semantics

Unchanged, and deliberately so. The authoritative commit never depends on
indexing. A process that dies between the source commit and its index hook
leaves a committed row that nothing has indexed, and **reconciliation** repairs
it: the forward candidate query asks which records lack a current
representation, not which records were recently synchronised. The barrier does
not replace that path — it closes the window in which nothing would ever know
the work was owed.

### All three activation paths

Normal build activation, manual promotion (`--activate ID`) and rollback all
funnel through `_cutover`, so all three acquire the source barrier. There is no
weaker manual path.

### Tests

`tests/schema/search/test_cross_phase.py` — threads, real connections, real
commits throughout:

- an authoritative commit waits behind a cutover
- a cutover waits for an in-flight authoritative commit
- a publisher that cannot take the barrier commits nothing
- the commit itself releases it
- a commit racing a rebuild reaches the generation that ends up active
- a commit whose index hook never ran is repaired by reconciliation
- a generation is not activated against a replaced Phase 09 projection
- concurrent publishers, rebuilds and refreshes do not deadlock
- structural guards that each of the three publishers actually joins, that the
  join precedes the first write, and that the barrier is released before the
  Phase 07 and Phase 10 hooks
- a superseded generation gains no documents and no pending rows

### Mutations

- *the ServiceNow page stops joining the source-publication barrier*
- *the WhatsApp projection replacement stops joining the barrier*
- *the initial ServiceNow import stops joining the barrier*
- *the cutover stops taking the exclusive source barrier*

---

## CV-10-003 — Write primitives did not verify generation writability

### What was wrong

`publish_document` re-read the generation status before writing, but as a
separate statement — a window, narrow but real, and the cutover is precisely
what lands in it. `touch_document`, `reserve_document` and
`record_attempt_failure` had no generation check at all. Which statuses an
indexer could write was a `writable_statuses` tuple passed to its constructor:
a caller convention, checked nowhere near the write.

So a worker that resolved generation A, spent an embedding call being overtaken
by a cutover, and arrived to touch or reserve or record a failure, did so —
into a generation nobody reads. Worse for reservation: a fresh pending row in a
superseded generation reads as owed work that no runtime writer is permitted to
complete, so that generation's completeness never settles again.

### The correction

Writability is a **capability**, and it is enforced **in SQL**.

`app/services/search/authority.py` defines three `WriteAuthority` values.
`WriteAuthority` refuses direct construction, so one cannot be produced by a
caller that wants a wider capability than it was given:

| authority | may write | who holds it |
|---|---|---|
| `ORDINARY` | `active` | post-sync hook, refresh, forward reconciliation |
| `BUILD` | `building` | a build filling its own private generation |
| `_CUTOVER` (unexported) | `building`, `complete`, `active`, `superseded` | yielded by `cutover_guard`, and by nothing else |

`repository.generation_is_writable(authority, generation_id)` produces an
`EXISTS` against `search_index_generations`, and every write primitive carries
it:

- `publish_document` and `reserve_document` use
  `INSERT ... SELECT ... WHERE EXISTS`, so when the guard fails the proposed row
  does not exist, nothing is inserted, **and** `ON CONFLICT` never fires — one
  predicate covers both paths.
- `touch_document` and `record_attempt_failure` carry a correlated `EXISTS`
  reaching the generation through the document row.

The privileged capability is obtainable only by acquiring the exclusive cutover
barrier, because `cutover_guard` yields it. Code that wanted to catch up a
superseded generation without serialising against other cutovers has nowhere to
get the authority from. `record_attempt_failure` now returns whether it wrote,
so a refusal is observable rather than silent.

`writable_statuses` is gone.

**Retirement carries it too**, for a narrower reason. Reverse retirement already
runs under the exclusive writer barrier, so no cutover can interleave with it.
What the barrier does not cover is a reconciliation that resolved a generation,
waited for the barrier, and acquired it only *after* a cutover had superseded
that generation. Retiring inside it harms nothing retrieval can see — it is not
active — but it deletes the chunks of the generation a rollback would return to.
A rollback would still be *correct*, because the catch-up re-indexes whatever is
missing; it would silently pay to re-embed everything the stale pass discarded,
and the safety net for a bad activation would quietly be the expensive option.

### Tests

`tests/schema/search/test_linearization.py`

- ordinary TOUCH, reservation, failure recording, publication and retirement
  are each refused against a superseded generation, asserted independently
- the reservation test additionally proves no pending row is left behind
- rollback still catches up the superseded candidate it puts back, which is the
  reason the privileged capability exists
- `WriteAuthority` cannot be constructed directly
- `ORDINARY` permits only `active`; `BUILD` only `building`; no authority may
  write a `failed` generation

These call the primitives **directly** rather than through the indexer. The
indexer holds the shared writer barrier, which is a real defence and also what
would mask a missing predicate — with both in place the two hide each other.

### Mutations

- *TOUCH loses its generation-writability guard*
- *reservation loses its generation-writability guard*
- *failure recording loses its generation-writability guard*
- *publication loses its generation-writability guard*
- *retirement loses its generation-writability guard*
- *an ordinary writer is given the privileged capability*

---

## CV-10-004 — Refresh and reconciliation reported success after failures

### What was wrong

Both CLIs returned `EXIT_OK` whenever the pass itself completed, whatever
`counters.failed` held. Under a scheduler the exit code is often the only signal
anyone sees, so an index quietly falling behind looked exactly like one that was
up to date.

### The correction

A new `EXIT_PARTIAL = 5` on both CLIs:

| condition | exit |
|---|---|
| ran, `failed == 0` | `0` |
| ran, `failed > 0` | `5` |
| dry run that reported outstanding work | `0` |
| the pass did not run | existing codes `1`–`4` |

Nothing about persistence changed, and that is the point: the successful
records keep their vectors, the failed ones keep their retryable state, and the
ServiceNow mirror was never in question because it committed long before any
indexing began. This is emphatically not all-or-nothing behaviour. Only the
exit code moved.

`EXIT_PARTIAL` is distinct from `EXIT_FAILED` because the causes differ: one
means the pass ran and committed, the other that it did not run. A runbook that
cannot tell them apart cannot say whether re-running is safe.

A successful reverse retirement does not cancel a forward repair failure —
retiring an orphan and failing to index a record are separate outcomes.

### Tests

`tests/jobs/test_search_index_cli.py::TestPartialFailureIsNotSuccess`, testing
`main()` rather than the result objects: zero failures exits zero, one failure
exits nonzero, a mixed pass still prints what it persisted, a dry run reporting
outstanding work stays successful, and the partial code is distinct from
outright failure and is documented.

### Mutations

- *the refresh CLI reports success whatever failed*
- *the reconciliation CLI reports success whatever failed*

---

## Round two — what the second review found

The first round fixed the right things in the wrong place twice.

### The cutover finalised against a stale projection boundary

`CV-10-002` closed the window in which an authoritative commit could land
during a cutover. It did not change *which boundary the cutover proved
against*, and that was still the one captured when the build began.

So a build could capture WhatsApp projection A, spend two hours filling,
Phase 09 could publish projection B and commit it, and the cutover — now
correctly holding the exclusive barrier — would still catch up, prove and
activate against A. B was left owed to a later reconciliation, and the
generation went live citing conversation groups Phase 09 had already deleted.
The barrier was doing its job; the boundary was simply the wrong one.

Nothing caught it because completeness was a **one-sided** question: does any
eligible record owe this generation work? Against a replaced projection nothing
is owed. There is simply too much.

**The fix.** The boundary used for the final catch-up, proof, activation,
post-activation proof and stored provenance is the one read **while the
exclusive source-publication barrier is held**, and nothing else. The build's
original boundary remains what the long fill runs against, and stops being an
authority at the cutover.

Converging on a projection that moved can cost real embedding, so the cutover
does not do it under the barriers:

1. take both barriers, recapture the current boundary
2. if it matches what this generation has converged on — final catch-up,
   prove, activate, prove again, all under the barriers
3. otherwise release, converge outside them, and try again

Bounded at `MAX_BOUNDARY_RECAPTURES`. A deployment republishing its projection
continuously fails visibly rather than holding every authoritative publisher
behind a cutover, and is never activated against whichever projection it
happened to stop on. At the activation point the boundary is stable by
construction: it was read under the barrier and nothing may have committed
since.

Convergence runs **both** directions. Forward indexing alone would add the new
projection's conversations and leave the old one's representations current
beside them — the generation would hold two projections at once. Reverse
retirement is what makes a replacement a replacement, and it cannot run inside
the cutover guard because it takes the exclusive writer barrier itself.

`generation.source_boundary` is rewritten at activation, so a generation never
claims it was finalised against a projection it was in fact caught up off.

**Completeness is now two-sided.** `CompletenessReport.orphaned` counts current
WhatsApp representations outside the eligible projection, and `is_complete`
requires it to be zero. Scoped to the projection deliberately: it encodes "this
generation must not go live holding a superseded projection", not a general
rule about extra rows.

*Tests* — `test_cross_phase.py`, all driving the real `build()`: a projection
committed in the window before the barrier ends up in the activated generation,
with the current conversation keys, `source_reference` pointing at groups that
exist, completeness passing and no later reconciliation required; a projection
that moves twice still ends on the last one; one that never settles fails
rather than activating, leaving nothing active; a projection published *after*
activation is deterministically owed and repaired; and a generation holding a
replaced projection is not complete.

*Mutations* — do not recapture under the barrier; finalise against the build's
original boundary; converge forward but never retire; completeness ignores
content outside the projection; record the boundary the generation was created
with.

### The privileged capability was not scoped to anything

`CV-10-003` put the writability predicate in SQL, which was right. The
capability model behind it was not: `_CUTOVER` was a module-level singleton, so
anything that could import it held the privileged capability permanently, and
`cutover_guard(None)` handed one out without acquiring a lock at all. A
`GenerationBuilder` defaulting to `engine=None` therefore reached full
privilege by doing nothing. The capability was supposed to mean *this caller
currently owns this live exclusive cutover* and instead meant *somebody
imported a special object*.

**The fix.** Capabilities are minted per cutover scope and expire with it.

`CutoverCoordinator` requires a real engine and grants two kinds:

| grant | may write | barriers held |
|---|---|---|
| `preparing()` | building, complete, superseded — **never active** | none |
| `guard()` | building, complete, active, superseded | source publication, then the writer barrier |

`preparing()` exists so a stale candidate can be caught up without blocking
every authoritative publisher behind an embedding run. It is safe to hold no
barrier precisely because it cannot reach the active generation: the failure a
barrier prevents there is a stale writer corrupting what queries read, and this
capability cannot cause it.

Lifetime is enforced **at mutation time**, in one place. `WriteAuthority.
statuses` raises `ExpiredAuthorityError` once its scope has closed, and
`generation_is_writable` reads `statuses` on every write — so no privileged
primitive can forget the check. Liveness lives in a module-level registry
rather than on the object, so a capability cannot be resurrected by mutating
what it points at. `DocumentIndexer.using` additionally refuses an expired
capability at the swap, which names the mistake instead of surfacing it later
as a write that did nothing.

**Production paths require a coordinator.** `build(activate=True)`, `promote()`
and `roll_back()` raise `CutoverUnavailableError` without one — checked before
the fill, so a build that cannot activate never pays for embedding. A dry run
needs none, because it writes and activates nothing. `engine=None` no longer
means "pretend the exclusive lock exists".

*Tests* — `test_linearization.py`: no privileged capability is reachable as a
module constant; a capability works inside its guard and raises after it; an
expired one cannot mutate, and cannot be revived in another thread; two
cutovers never share one; an ordinary indexer cannot switch into an expired
capability and the runtime service is `ORDINARY` with no way to change that;
`preparing` can never write the active generation; and every mutating builder
path refuses without a coordinator, before embedding.

*Mutations* — capability never expires; closing a scope stops ending it; a
coordinator accepts a missing engine; a build no longer refuses without a
coordinator; an ordinary indexer may switch into an expired capability.

---

## Round three — the capability was still not a capability

The third review reproduced, without modifying the repository: importing the
minting helper and the status constants and minting privilege directly;
retaining a capability past its guard and reopening its scope; and preserving a
live grant through `copy`, `deepcopy` and `pickle`.

All of those are supported operations on importable names. Round two had
treated an underscore as a boundary, and it is not one.

### What the capability now is

An opaque token and a mode. Nothing else. It carries no lifetime state, so
there is nothing on it to reopen and no registry reachable from it. Liveness
lives in a module-private registry the capability cannot address.

That alone answers most of the exploits: a hand-built capability carries a
token no registry ever issued and is dead on arrival; a copy is the same token
governed by the same entry, so it expires at the same instant rather than
becoming a second grant; and `__reduce__` refuses serialisation outright, so a
grant cannot be written to disk and revived.

### Why importing internals does not help

Because `CUTOVER` privilege is issued **against proof**, not against a
convention. Minting a cutover token requires a live connection that PostgreSQL
agrees is holding the exclusive activation lock — the issuer asks `pg_locks`
whether that backend really holds it. There is no argument that stands in for
it: satisfying the check means having acquired the barrier, which is the
legitimate path. The registry being private is not what makes this safe.

`PREPARING` is issued without such proof, because it holds no barrier by
design. Its safety is a different property and does not rest on
unforgeability at all: it may never write the **active** generation, enforced
in SQL on every statement. The worst a forged preparing token reaches is a
generation no query reads. That restriction is evaluated against the target's
state *now*, so a preparing capability whose candidate becomes active
underneath it is refused on its very next write.

### Ordering, which is the invariant

```text
acquire both barriers -> issue -> privileged work -> revoke -> release
```

Issuing happens only after both barriers are held, so a capability never exists
while a lock is still being waited for — a guard that cannot acquire the
barrier raises and issues nothing. Revocation is in `finally`, before either
barrier releases, so there is no instant in which a live capability is not
backed by the barriers it claims, including when the guarded block raises.

### Validation at mutation time

`WriteAuthority.statuses` resolves the permitted statuses **through the
registry**, and `generation_is_writable` reads it on every write. So validation
happens at the statement, not when an indexer was configured: a capability that
was valid while a worker planned and embedded, and expired before it published,
fails the publication. All five primitives — reserve, TOUCH, publish, failure
recording, retirement — go through that one function, and the repository is
therefore safe for callers that never touch `SearchIndexService`.

`DocumentIndexer.using` additionally rejects a value that is not a real
capability, and one that is not current, so an ordinary indexer cannot be
upgraded by passing an authority-shaped object.

### Tests

`test_linearization.py` keeps every exploit as a regression: hand-built
capability; minting refused on a connection that does not hold the lock; no
caller-chosen statuses; nothing to reopen and no registry reachable; `copy` and
`deepcopy` dying with the original; `pickle` refused; cross-thread reuse;
cross-cutover and cross-coordinator reuse; nothing issued when the barrier
cannot be acquired; revocation on an exception inside the guard; a preparing
capability refused once its target became active; the indexer refusing expired,
copied, forged and non-capability values.

The evidence test is PostgreSQL-backed rather than exception-based: an expired
capability is driven through **all five** primitives and the assertion is that
the stored document row and its chunks are byte-for-byte what they were.

### Mutations

Registry hands back a mode for a token it never issued · revocation stops
removing the entry · cutover authority issued without proving the lock ·
preparing may write active · a capability reports its own statuses rather than
the registry's · deepcopy becomes independent · pickle permitted · capability
issued before the barriers · revoked after they release · ordinary indexer
accepts an authority-shaped value.

---

## CV-FINAL-10-001 — searchable text has more than one freshness input

### What was wrong

A change document contains its accepted change type, so its searchable text
depends on a CloudVision-derived field as well as on ServiceNow's columns.
Phase 10 discovered ServiceNow candidates by comparing `sys_updated_on`.

Phase 07 can accept a new classification at any time — an operator running the
CLI with `--force`, a backfill, a reclassification after a model swap — and when
it does, `sys_updated_on` does not move. It must not: that column is
ServiceNow's statement about ServiceNow, and Phase 07 writes derived state.

So a legitimate reclassification produced a database saying Migration and an
index still answering Maintenance, with nothing scheduled to notice. Not the
next reconciliation, not the next rebuild, not ever. The record had simply
stopped being a candidate.

### The freshness signal

The **id of the current accepted `change_classifications` row**. Nothing new was
added to the schema: that id is an autoincrement key, so accepting a new
classification always produces a higher one; the partial unique index on
`is_current` guarantees at most one; and `accept_classification` moves the flag,
the history row and the mirror column in a single transaction. It is exactly the
"current accepted classification" the freshness contract needs, and it already
existed.

It is scoped to the *accepted* row on purpose. A rejected attempt — low
confidence, invalid output, a gateway timeout — is stored with `is_current`
false, so a failed classification run cannot move this and cannot invalidate a
good embedding.

**No migration.** The indexed revision is recorded in the document's existing
metadata payload, which is the same provenance channel that already carries the
change type, and is compared in SQL with a cast. A column would have bought
nothing the metadata does not already provide correctly.

### Candidate freshness is not the embedding decision

This distinction is the point of the design, and the correction preserves it:

| | decides |
|---|---|
| **candidate freshness** | what must be re-**examined** |
| **document hash** | what must be re-**embedded** |

A changed label changes the text, so the hash moves and one embedding
replacement happens. A re-run that keeps the same label under a new classifier
version moves the revision but not a byte of text, so the hash does not move and
the record is **touched**: the new revision is recorded, the vectors are left
exactly where they are, and it stops being re-examined. Paying a model for an
identical document would be waste.

### Monotonic through publication

Candidate discovery alone would have been half a fix. A change document now has
two freshness components, and on `sys_updated_on` alone two workers carrying
different classifications compare **equal** — so the ordering rule would let a
slower worker publish and silently regress the label.

Both the publication guard and the touch guard therefore compare both
components. A publication stands only if neither the source version nor the
classification revision goes backwards; a touch must advance one of them and
regress neither.

### One definition, everywhere

Completeness, generation build catch-up, promotion and rollback all reuse the
same candidate query rather than reimplementing a weaker one, so all of them
inherit this. A generation holding Maintenance while the database says Migration
is **not complete** and will not activate; a rollback catches its candidate up to
the current classification before putting it back — an old vector space may
return, old content may not.

Only `change_request` participates. Incident, problem and request item have no
derived semantic input, and joining Phase 07 onto them would be work with no
question behind it.

### Phase 07 is unchanged

The defect was Phase 10's. Phase 10 chose to put a derived field in its
searchable text and therefore owes that input a freshness signal. No Phase 07
behaviour, schema or contract moved, and no hook was added: correctness comes
from reconciliation, exactly as it does for ServiceNow. Hooks accelerate
convergence; reconciliation guarantees it.

### A guard that could not tell a read from a call

`test_indexing_never_triggers_classification` rejected the substring
`change_classification` anywhere in the search package. Its purpose is that
indexing must never *cause* a classification — but a substring cannot
distinguish a model call from a table read, and reading the accepted
classification is now required. The guard was narrowed to forbid the Phase 07
service, its factory and the classifier entry points, and it says why.

### Tests

`test_classification_freshness.py`, all against real PostgreSQL and all driving
the real product flow rather than editing Phase 10 metadata: the full
cross-phase flow with no hook anywhere in it, asserting `sys_updated_on` is
unchanged, exactly one embedding, retrieval returning the new label, the
recorded revision, and a second pass that does nothing; a same-label
reclassification that touches and does not embed; a rejected attempt that
disturbs nothing; the other three mirrors carrying no revision at all; a stale
worker unable to regress the label; completeness failing while a
reclassification is outstanding; a build absorbing a mid-build reclassification
before activating; and a rollback catching its candidate up.

### Mutations

Change candidates ignore the revision · the freshness rule stops noticing it ·
a same-label reclassification is re-embedded instead of touched · the document
stops recording which classification built it · the builder is handed no
revision · stale publication ignores the revision · a touch looks only at the
timestamp again · the revision subquery accepts rejected attempts.

---

## CV-FINAL-10-002 — two-sided completeness was documented but not binding

### What was wrong

Mine, from round two. The `orphaned` field was added to `CompletenessReport`,
the docstrings and the runbook were written to say completeness asks both
halves, and tests asserted the count — but `is_complete` still read:

```python
return self.missing_total == 0 and self.unfinished == 0
```

So `missing = 0, unfinished = 0, orphaned = 1` reported **complete**. The
measurement was correct and the gate ignored it. A generation could hold a
replaced Phase 09 projection beside the current one and certify itself fit to
activate, because the forward half has nothing to complain about: nothing is
missing, there is simply too much.

### The correction

```python
return self.missing_total == 0 and self.unfinished == 0 and self.orphaned == 0
```

`unrepresentable` is deliberately **not** included, and I checked rather than
assumed. A Phase 09 group written without a conversation key has no identity to
index under, so no amount of indexing would ever clear it — blocking on it would
mean one malformed row made every future build fail with nothing able to repair
it. That reading is documented in the field, stated in the runbook ("reported,
not fatal") and pinned by an existing test that asserts a build activates with
`unrepresentable == 1`. It stays diagnostic.

### Convergence, not just refusal

Making the gate binding on its own would have broken promotion and rollback: a
candidate holding a replaced projection would have been refused with no way to
fix itself, because reverse retirement takes the exclusive writer barrier the
cutover already holds.

So the cutover now treats obsolete content as work owed, exactly as it treats a
moved boundary — it releases the barriers, converges (forward *and* reverse),
and tries again, bounded. A promotion or rollback whose candidate still holds a
replaced projection retires it and then activates. One that cannot converge does
not activate at all, and the previous generation keeps answering.

### Tests

`test_cross_phase.py`. `TestCompletenessIsTwoSided` proves the contract
directly, asserting **both** `orphaned > 0` and `is_complete is False` — without
the first assertion the test would also pass if reverse reconciliation had
already run and there were nothing left to be incomplete about. It covers a
replaced projection, an emptied projection, and a replacement whose text is
byte-identical but whose identity is not.

`TestActivationRefusesObsoleteContent` proves the lifecycle: a build cannot go
live while obsolete content remains, and promotion and rollback retire the old
projection before activating.

### Mutations

Completeness stops asking whether anything is obsolete · the cutover stops
converging on obsolete content · a keyless conversation starts blocking
completeness again (which must also be caught — the diagnostic reading is part
of the contract, not an accident).

---

## What was deliberately not changed

- **No migration.** The corrections are advisory locks, SQL predicates, CLI
  behaviour and repository guards. No schema change was required, and none was
  added. Head remains `0011_search_index`.
- **ServiceNow stays read-only**, and the mirror commit still never depends on
  classification or indexing succeeding.
- **No embedding, model or network work inside an authoritative source
  transaction.** The barrier is acquired inside the source transaction and
  released by its commit; the hooks run afterwards, and the structural tests
  pin that ordering.
- **No ANN index.** Still an exact scan, still deferred until there is a corpus
  to measure.
- **Phase 11 is not started.**
