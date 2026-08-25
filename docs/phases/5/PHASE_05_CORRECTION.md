# Phase 05 — Source-Publication Barrier Integration

**Status:** FINAL — accepted by independent product-correctness review.

**Scope:** a narrow integration correction required by Phase 10 finding
`CV-10-002`. Phase 05 itself — GET-only ServiceNow access, per-table
watermarks, stale-source protection, the page transaction, the ordering of the
derived hooks — is unchanged and remains implemented as accepted.

Full reasoning:
[`../10/PHASE_10_CORRECTIONS.md`](../10/PHASE_10_CORRECTIONS.md#cv-10-002--activation-was-not-serialized-with-authoritative-commits).

---

## What changed

Both authoritative mirror-write paths now enrol their transaction in the shared
source-publication barrier immediately before their first write:

- `ServiceNowSyncService._process_page` — the incremental 30-minute cycle
- `InitialServiceNowImporter._write_page` — the initial import, which is the
  path most likely to be running while somebody builds the first generation

```python
with self._session_factory() as session:
    existing = self._load_existing(...)
    counts, writable, transitions = self._classify(...)

    join_source_publication(session)      # shared, transaction-scoped

    upsert_rows(...)                      # authoritative writes
    ...
    session.commit()                      # releases the barrier

# derived, best-effort, outside the barrier and outside the transaction
self._classify_changes(...)               # Phase 07
self._refresh_search_index(...)           # Phase 10
```

The lock is shared, so ordinary sync pages never block each other. It is
transaction-scoped, so the commit releases it and there is no release path to
forget.

## Why this placement

**After the reads, before the first write.** The reads that classify a page are
not something a cutover cares about, and holding the barrier across them would
extend the window for no benefit.

**Released by the commit, before the hooks.** Classification and indexing must
never run while this is held. Holding it across them would make an authoritative
ServiceNow commit wait on a model call — the exact dependency Phase 05 was built
to refuse, and the reason both hooks live outside the transaction in the first
place.

## What did not change

- **ServiceNow remains strictly read-only.** No new request, no write, no
  change to the GET-only enforcement.
- **The source commit remains authoritative and independent of derived work.**
  If classification or indexing fails, the page stays committed and the
  watermark still moves.
- **A crash after the source commit is still safe.** The row is committed;
  reconciliation finds it, because the forward candidate query asks which
  records lack a current representation rather than which were recently
  synchronised. The barrier closes a race; it does not replace that path.
- Per-table watermarks, stale-payload rejection, transition recording and the
  Phase 06 timing projection are untouched.

## New failure mode

A page that cannot take the barrier within `lock_timeout` raises
`SourcePublicationBusyError`, which aborts that transaction. Nothing is
committed and nothing is half-written; the source of truth still holds the
records and the next cycle re-reads them. This is the safe direction, and it
only happens if a cutover is wedged — an ordinary cutover holds the barrier for
one catch-up, one proof and one row update.

## Tests

`tests/schema/search/test_cross_phase.py`

- an authoritative commit waits behind a cutover, and lands once it is released
- a cutover waits for an in-flight authoritative commit
- a publisher that cannot take the barrier commits nothing
- a commit racing a rebuild reaches whichever generation ends up active
- a commit whose index hook never ran is repaired by reconciliation
- structural guards: `_process_page` and `_write_page` both join the barrier,
  and `_process_page` releases it before `_classify_changes` and
  `_refresh_search_index`
- concurrent publishers, rebuilds and refreshes do not deadlock

## Mutations

- *the ServiceNow page stops joining the source-publication barrier*
- *the initial ServiceNow import stops joining the barrier*
