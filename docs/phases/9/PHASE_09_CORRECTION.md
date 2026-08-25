# Phase 09 — Source-Publication Barrier Integration

**Status:** FINAL — accepted by independent product-correctness review.

**Scope:** a narrow integration correction required by Phase 10 finding
`CV-10-002`. Phase 09 itself — exact deterministic correlation, no fuzzy or AI
matching, the conversation grouping algorithm, atomic projection replacement —
is unchanged and remains implemented as accepted.

Full reasoning:
[`../10/PHASE_10_CORRECTIONS.md`](../10/PHASE_10_CORRECTIONS.md#cv-10-002--activation-was-not-serialized-with-authoritative-commits).

---

## Why Phase 09 needed this more than Phase 05 did

Phase 05 commits mirror rows and then indexes them best-effort. Phase 09 has no
equivalent hook at all: it replaces the whole conversation projection —
`delete_grouping` followed by fresh `insert_conversation` rows — and nothing
tells the search index that the group ids it recorded have just been deleted and
rewritten.

So a generation could be proven complete against projection A, and activate
while projection B was being committed. It would go live citing
`conversation_group_id` values that no longer exist, and its completeness proof
had already passed, so nothing was scheduled to notice.

## What changed

`WhatsAppCorrelationService.run` joins the barrier immediately before the first
authoritative write:

```python
projection = self._project(session, record.id, outcome)   # the expensive half

if not dry_run:
    join_source_publication(session)          # shared, transaction-scoped
    outcome.groups_deleted = repository.delete_grouping(...)
    for conversation in projection.conversations:
        repository.insert_conversation(session, conversation)

self._synchronise(...)
session.commit()                              # releases the barrier
```

## Why this placement

**Grouping stays outside the barrier.** Computing the projection is the
expensive half and no cutover cares about it. Holding the barrier across it
would block ServiceNow synchronisation for the duration of a grouping run, for
no benefit.

**Publication stays inside the same transaction.** The barrier is acquired
inside the transaction that already existed, so Phase 09's atomicity is
untouched: the reads that build the projection and the writes that publish it
still see one snapshot, and a failed replacement still leaves the previous
projection intact.

## What did not change

- **Correlation stays exact and deterministic.** No fuzzy matching, no model,
  no scoring.
- **Replacement stays atomic.** One transaction, all of it or none of it.
- **A dry run still writes nothing** — it never reaches the barrier, because it
  never reaches the writes.
- The grouping algorithm, the conversation key, the evidence rules and the
  message-record links are untouched.

## Tests

`tests/schema/search/test_cross_phase.py`

- a generation proven against projection A does not pass completeness once
  projection B has replaced it
- structural guards: `run` joins the barrier, and the join precedes
  `delete_grouping` rather than following it — joining after the first write
  would leave exactly the window this closes
- the barrier's blocking behaviour, shared with Phase 05, is covered by the same
  file's barrier tests

## Mutations

- *the WhatsApp projection replacement stops joining the barrier*
