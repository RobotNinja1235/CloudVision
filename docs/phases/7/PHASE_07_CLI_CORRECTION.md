# Phase 07 — Classification CLI Success Semantics

**Status:** FINAL — accepted by independent product-correctness review.

**Scope:** an operator-facing correction required by audit finding
`CV-07-001`, plus the obsolete operator wording the LiteLLM amendment left
behind. Classification correctness is unchanged: the seven-label taxonomy, the
confidence rules, the classifier fingerprint, per-record failure isolation, the
prompt, and the shared LiteLLM gateway architecture are all exactly as
accepted.

---

## What was wrong

`python -m app.jobs.classify_changes --confirm` returned `0` in two cases where
the work it was asked to do had not happened:

1. **Lock contention.** Another run held the advisory lock, so this one
   classified nothing — and reported success. Two overlapping schedulers
   therefore produced two successful-looking backfills, one of which did
   nothing at all. This is the case most likely to hide, because it leaves no
   error anywhere.
2. **Transport failures.** The gateway was unreachable for some or all records.
   Those records were left owed, and the exit code said the run completed.

Under a scheduler the previous exit code is often the only signal anyone sees,
so "the process did not crash" was standing in for "the requested operation
ran".

## The correction

Two new exit codes:

| exit | meaning |
|---|---|
| `0` | the requested classification ran and completed |
| `1` | the run failed, or a bad flag |
| `2` | confirmation missing — nothing read or written |
| `3` | no LLM gateway configured — nothing to run |
| **`4`** | **another run holds the lock — this one did nothing** |
| **`5`** | **it ran, but the gateway failed for some records** |

`4` is not success: a run that classified nothing did not do what it was asked.
`5` is not outright failure either: everything that classified is committed, no
previous label was overwritten, the fingerprint still marks the rest as owed,
and re-running is the whole remedy. Keeping them distinct is what lets a runbook
decide whether to retry, wait, or escalate.

## Which outcomes count as completion

The line is between **a model that answered** and **a gateway that did not**.
Not between accepted and everything else — making every non-accepted label a
process failure would turn an honest model into a broken deployment.

| outcome | meaning | affects exit? |
|---|---|---|
| `accepted` | classified, label written | no |
| `low_confidence` | the model answered and was not certain enough; recorded as a rejection, previous label untouched | no |
| `invalid_response` | the model answered outside the taxonomy; recorded, record stays owed | no |
| `empty_input` | nothing classifiable in the record | no |
| `skipped_current` | already classified at this fingerprint | no |
| `skipped_locked` | another worker holds the row — ordinary concurrency | no |
| `failed_transport` | the gateway did not answer | **yes — exit 5** |

`low_confidence` remains a valid processed outcome under the documented Phase 07
contract. A model replying "I am not sure" has done its job; a gateway that
times out has not.

A dry run that hit transport failures also exits `5`: a dry run calls the
gateway too, so its answer is incomplete in exactly the same way.

## Documentation correction

The LiteLLM amendment moved classification onto the shared gateway, but the
CLI's own operator-facing text still described a "local model" and instructed
operators to set `LOCAL_AI_ENABLED`, `LOCAL_AI_BASE_URL` and `LOCAL_AI_MODEL`.
Those settings no longer exist. That is not merely dated wording — it is
instructions that cannot work, and an operator following them concludes
CloudVision is broken rather than that the message is.

Corrected in `app/jobs/classify_changes.py` (module docstring, `--help`
description, the not-configured message, the retry note) and in
`docs/operations/CHANGE_TYPE_CLASSIFICATION.md`. The current settings are
`AI_LLM_BASE_URL` (the gateway) and `AI_CLASSIFIER_MODEL` (the model alias
the classifier uses).

Historical records are **not** rewritten: `PHASE_07_PROMPT.md`,
`PHASE_07_IMPLEMENTATION.md` and the amendment record continue to describe what
was built and when. Only current operational documentation was corrected.

## What did not change

- The seven-label taxonomy, exactly.
- Confidence thresholds and the meaning of every rejection code.
- Classifier fingerprint semantics, so re-runs stay cheap and `--force` remains
  the deliberate escape hatch after a model swap.
- Per-record failure isolation: one bad record never affects another, and
  successful records stay committed.
- The classification lock stays separate from the synchronisation lock, so a
  backfill never blocks a sync cycle.
- **No ServiceNow contact, no `sync_runs` row, no watermark movement**, and no
  rollback of source sync for any classification outcome.
- No API key, endpoint or prompt content appears in any exit path, message or
  log line.

## Tests

`tests/jobs/test_classify_changes_cli.py::TestSuccessMeansTheWorkRan` — all at
`main()` level:

- lock contention exits `EXIT_LOCKED`, not zero
- transport failures exit `EXIT_PARTIAL`
- a wholly successful batch exits zero
- `low_confidence` and `invalid_response` are processed outcomes and exit zero
- a mixed batch exits nonzero and still reports its successes
- a dry run that could not reach the gateway exits nonzero
- the codes are distinct and documented

`TestGatewayNotConfigured` additionally asserts the message names the settings
that exist and does not name the retired `LOCAL_AI_*` ones.

## Mutations

- *the classification CLI reports success on lock contention*
- *the classification CLI reports success after transport failures*
