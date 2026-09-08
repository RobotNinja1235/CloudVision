# Runbook: change-type classification

How CloudVision decides what a change activity is *about*, using a local
model only.

```bash
cd backend
python -m app.jobs.classify_changes --dry-run          # what would be classified
python -m app.jobs.classify_changes --confirm          # classify
python -m app.jobs.classify_changes --confirm --force  # after swapping the model
```

Off by default. With no gateway configured nothing is classified, no model
is contacted, and every other part of CloudVision behaves exactly as before.

---

## 1. Source fact versus derived fact

| ServiceNow source fact | CloudVision-derived |
|---|---|
| `change_request.u_type` — the instance's operational activity type | `change_request.db_change_type` — CloudVision's AI classification |

`u_type` is **never written**, and it is **not evidence**. It was offered to
the model as weak secondary evidence under the previous contract; it is not
offered at all now. The two are different dimensions - one is what the
instance says the activity is, the other is what CloudVision infers the work
was about - and there is no mapping between ServiceNow's three values and the
seven CloudVision categories in either direction.

The built-in `type` column is retired from the Change source contract
entirely, along with `implementation_plan`. Neither is mirrored, so neither
can reach the classifier.

## 2. The seven categories

The vocabulary is closed. There is deliberately no `Other`, `Unknown`,
`General` or `Routine`: those are not project categories, and one would turn
"the classifier could not decide" into something dashboards would count and
chart as if it meant something.

The label **is** the stored value, and it is Hebrew:

| Category | Stored value |
|---|---|
| Maintenance | `תחזוקה` |
| Upgrade | `שדרוג` |
| Backup and Restore | `גיבוי ושחזור` |
| Migration | `מיגרציה` |
| Decommissioning | `גריטה` |
| Certificate Renewal | `חידוש תעודות` |
| Incident Remediation | `טיפול בתקלה` |

The English names in the left column are for readers of this document. They
are **not** stored, not returned by the model and not accepted as input: the
pre-ChangeForge taxonomy used ASCII keys (`maintenance`, `upgrade`, …) and
those are retired. A label outside the seven Hebrew strings is rejected.

The stored values are the primary key of `change_type_values`, which both
`db_change_type` and `change_classifications.classification_value` reference.
The enum and the seeded rows are checked against each other at start-up, so
they cannot drift into a foreign-key violation mid-run.

## 3. What the model sees

Included, in this order — which is also the truncation priority:

```text
short_description      ->  Title
description            ->  Description
```

Two fields, and deliberately only two — this is the whole classifier input
contract. `implementation_plan` and the built-in `type` are not mirrored at
all any more, so they cannot be offered. `u_type`, `assignment_group` and
`business_service` *are* mirrored and are still **not** offered: they say how
the instance categorises the work and who owns it, not what the work is.

### The team is mirrored, and it is still not evidence

`change_request.assignment_group` holds the team's **display name** — the
value ServiceNow shows, taken straight from the `change_request` record. It is
read directly; there is no lookup through `teams`, and
`teams.servicenow_group_sys_id` is not part of the Change contract. An earlier
design resolved a name by joining the organisation model on that column and
fed the result to the model. Both halves of that are gone.

The name being readable does not make it evidence. It is excluded on
principle: tying a team to an activity type would let a dashboard present "the
network team does migrations" — a statement about who was on shift — as a
statement about what the work was. And because it is not in the fingerprint,
reassigning a change never reclassifies work whose purpose has not moved.

`ClassificationInput` carries `change_sys_id`, `short_description` and
`description`. Nothing else is a field on the type, so nothing else can reach
a prompt or a fingerprint by accident — not by configuration, and not by
someone adding a line to the prompt builder.

Excluded, permanently:

```text
assignment_group   business_service   u_type   u_state
db_duration        db_actual_start_date       db_actual_end_date
db_actual_duration db_actual_unused_percents  db_actual_percents_exceeded
db_delay_duration  start_date   end_date   sys_updated_on
```

What a change is about has nothing to do with how long it ran, or with who
ran it.

**Normalisation.** NFC composition, CRLF to LF, runs of whitespace collapsed,
paragraph boundaries preserved. Hebrew and mixed Hebrew/English pass through
intact. A NULL or blank field is *omitted*, never rendered as `"None"`.

**Budget.** 4 000 characters per field, 6 000 in total, truncated
deterministically from the lowest-priority field with a visible
`[…truncated]` marker.

## 4. When the model is called

Almost never, by design. Every candidate is fingerprinted first:

```text
input_fingerprint = SHA-256( normalisation-version + ordered (field, value) pairs )
```

The model runs only when the stored fingerprint or the stored versions differ
from the current ones.

| Change to the record | Model called? |
|---|---|
| `short_description` or `description` edited | **yes** |
| `u_type` changed | no |
| `u_state` changed | no |
| reassigned to a different group (`assignment_group`) | no |
| the team's **name** changed | no |
| `business_service` changed | no |
| `start_date` / `end_date` moved | no |
| `u_duration` changed | no |
| any `db_*` metric recomputed | no |
| `sys_updated_on` advanced, nothing else | no |
| Overlap window replayed the same record | no |
| `PROMPT_VERSION` or `CLASSIFIER_VERSION` bumped | **yes** |

SHA-256 rather than Python's `hash()`, whose value is randomised per process —
two processes would disagree about whether anything had changed and the model
would be called at random.

## 5. Prompt-injection boundary

A change description is arbitrary text and may contain something shaped like
an instruction. Three defences, weakest last:

1. **The classifier has no tools.** Nothing in the prompt can be executed,
   fetched or called, so instruction-shaped text is inert.
2. **The output is validated against a closed vocabulary.** Even a fully
   successful injection can only produce a *label*, and a label outside the
   seven is rejected before it reaches the database.
3. **The content is fenced** between `<<<UNTRUSTED_CHANGE_RECORD>>>` and its
   closing tag, and named as evidence rather than instruction. Fence tokens
   appearing *inside* the record are replaced, so a description cannot close
   the fence early and escape into the instruction region.

The third is a request to the model, not a guarantee — which is exactly why
the first two exist.

## 6. Output contract

```json
{"label": "Upgrade", "confidence": 0.93, "reason": "installs a newer release"}
```

| Rule | Behaviour |
|---|---|
| `label` outside the seven | rejected, `invalid_label` |
| `confidence` outside `[0, 1]` | rejected, `invalid_confidence` |
| a bare `95` meaning "95%" | **rejected** — not silently read as 0.95 |
| unparseable output | rejected, `invalid_json` |
| a code fence or surrounding prose | tolerated, JSON extracted |
| `reason` over 500 characters | truncated, not rejected |

Confidence is stored as `NUMERIC(5, 4)` via `Decimal`, never float or text.
`temperature=0` is requested so the same record does not land in different
categories on different runs.

## 7. Acceptance

Only a result that is structurally valid, carries an allowed label **and**
meets the confidence threshold may change `db_change_type`:

```text
confidence >= CHANGE_CLASSIFICATION_MIN_CONFIDENCE   ->  accepted
```

The boundary is inclusive, and the default is `0.70`. Deliberately
conservative: a wrongly categorised change silently corrupts every dashboard
that groups by type, while an uncategorised one is visibly absent.

Every attempt is recorded either way. A rejected attempt is stored with
`is_current = false`, so it never claims to be the answer but still leaves
evidence that the model was asked and what happened.

| Status | Meaning | Current label |
|---|---|---|
| `accepted` | valid, allowed, confident enough | **updated** |
| `low_confidence` | valid label, below threshold | untouched |
| `invalid_label` | outside the seven | untouched |
| `invalid_json` | unparseable | untouched |
| `invalid_confidence` | outside `[0, 1]` | untouched |
| `empty_input` | no text at all; model not called | untouched |
| `model_unavailable` | endpoint unreachable | untouched |
| `timeout` | no answer in time | untouched |
| `internal_validation_error` | defensive | untouched |

`model_unavailable` and `timeout` are the only statuses retried immediately,
and only once. An invalid label would come back identical, so retrying it
just burns the model.

### An unexpected classifier bug

A `TypeError` or `AttributeError` from inside the classifier is not an AI
failure mode — it is a defect, and it must not disappear the way a timeout
reasonably does. Such an exception is caught **per change**, so:

- the rest of the batch is still classified;
- an `internal_validation_error` attempt is persisted, carrying the change
  `sys_id` and that status code — never the record's text;
- `db_change_type` is untouched, and since no accepted classification was
  written the record stays eligible, so the next run retries the same input;
- the traceback is logged at **ERROR** as
  `change_classification_internal_error` with the change identity attached.

The synchronisation itself still succeeds and the watermark still advances:
the mirror is authority, AI is enrichment, and that ordering does not change
just because the enrichment has a bug.

## 8. Failure isolation

**A gateway outage must never make the ServiceNow mirror stale.** That is the
invariant the integration is built around.

```text
GET -> convert -> upsert mirror -> transitions -> timing projection -> COMMIT
                                                                        |
                                          classification (own transaction)
```

Classification runs *after* the sync page has committed, in its own
transaction, and every failure — including an outright bug in the classifier —
is logged and swallowed. A model that has been down for a week costs a column
of NULLs and a trail of `model_unavailable` rows. It never costs a stalled
watermark.

If classification-relevant text changes while the model is unavailable:

- `db_change_type` keeps its previous accepted value;
- the failed attempt is recorded with the *new* fingerprint;
- the record stays eligible, because the stored **accepted** fingerprint is
  still the old one, so the next run retries it automatically.

## 9. Provenance and history

`change_classifications` holds every attempt:

```text
change_sys_id  classification_value  confidence  reason
status  failure_reason  input_fingerprint
model_name  classifier_version  prompt_version
classified_at  is_current
```

`change_request.db_change_type` is the current accepted value; the row flagged
`is_current` is the classification that explains it. Both move in one
transaction, so they cannot disagree.

A partial unique index on `(change_sys_id, classification_type) WHERE
is_current` makes two current classifications impossible at the database
level, not merely unlikely.

```sql
-- what a change is classified as, and why
SELECT c.number, c.db_change_type, k.classification_value, k.confidence,
       k.status, k.model_name, k.classifier_version, k.prompt_version, k.reason
FROM change_request c
LEFT JOIN change_classifications k
  ON k.change_sys_id = c.sys_id AND k.is_current
WHERE c.number = :number;

-- the full attempt history for one change
SELECT status, classification_value, confidence, failure_reason,
       input_fingerprint, classified_at
FROM change_classifications
WHERE change_sys_id = (SELECT sys_id FROM change_request WHERE number = :number)
ORDER BY id;

-- how much of the table is classified
SELECT count(*) FILTER (WHERE db_change_type IS NOT NULL) AS classified,
       count(*) AS total
FROM change_request;
```

## 10. Versioning

| Version | Meaning | Effect of a bump |
|---|---|---|
| `CLASSIFIER_VERSION` | the pipeline: normalisation, prompt, parsing, acceptance | everything becomes eligible |
| `PROMPT_VERSION` | the prompt's meaning | everything becomes eligible |
| `NORMALIZATION_VERSION` | canonicalisation rules | every fingerprint changes, so everything becomes eligible |
| model identifier | provenance only | **no** automatic reclassification |

The model id is deliberately outside the currentness key. Swapping the
underlying model is an operator decision with a cost, so it needs
`--force` rather than silently reclassifying the whole table on next start-up.

## 11. Gateway configuration

The classifier has **no endpoint settings of its own**. It reaches a model
through the shared AI gateway, and *which* endpoints are permitted is a
deployment-profile question answered once at start-up by
[`../architecture/AI_DEPLOYMENT_PROFILES.md`](../architecture/AI_DEPLOYMENT_PROFILES.md).

```text
ChangeClassificationService
        |
        v
ClassificationModel                 <- domain boundary, faked in tests
        |
        v
GatewayBackedClassificationModel    <- translates gateway failures
        |
        v
LLMGateway  (LiteLLM-compatible)    <- shared with every LLM consumer
        |
        v
configured classifier model alias
```

**Development** — an external test gateway, reachable because the opt-in says so:

```dotenv
DEPLOYMENT_PROFILE=development
AI_LLM_GATEWAY_TYPE=litellm
AI_LLM_BASE_URL=<development gateway>
AI_LLM_API_KEY=<secret>
AI_CLASSIFIER_MODEL=<development model alias>
AI_ALLOW_EXTERNAL_DEV=true
AI_DATA_POLICY=synthetic_only
CHANGE_CLASSIFICATION_MIN_CONFIDENCE=0.70
```

**Company** — the approved internal gateway:

```dotenv
DEPLOYMENT_PROFILE=company
AI_LLM_GATEWAY_TYPE=litellm
AI_LLM_BASE_URL=<approved internal gateway>
AI_LLM_API_KEY=<secret>
AI_CLASSIFIER_MODEL=qwen3.6-27B-FP8
AI_INTERNAL_HOST_ALLOWLIST=<approved host>
AI_DATA_POLICY=company_internal_allowed
CHANGE_CLASSIFICATION_MIN_CONFIDENCE=0.70
```

`AI_DATA_POLICY` appears in both blocks as a **declaration**, not a
permission. `AI_ALLOW_EXTERNAL_DEV=true` is what makes the development endpoint
usable; `synthetic_only` neither grants nor withholds it, and since Phase 15.1
no runtime path consults it or `AI_DEVELOPMENT_DATA_IS_SYNTHETIC` before
classifying. The classifier sends the same two fields whatever either
declaration says. Company mode ignores the opt-in flag entirely: there the
endpoint must be https with an allowlisted host, and that is unchanged.

The model alias is configuration. `qwen3.6-27B-FP8` is the *intended* company
classifier and is validated against the real gateway in Phase 25; no business
logic branches on it, and development uses whatever alias its gateway offers.

With no gateway or no classifier alias configured, nothing is classified, no
request is made, and every other part of CloudVision works normally.
Classification is enrichment, never a prerequisite for the mirror being
correct.

### What this section used to say

Phase 07 shipped its own endpoint policy: it resolved hostnames and accepted
an endpoint because the answer happened to be an RFC1918 address, with a
table of allowed forms and its own `LOCAL_AI_ALLOWED_HOSTS`.

That is retired, for two reasons. DNS is not an authorisation mechanism — the
answer can change between the check and the request, and it made trust depend
on where the process was running rather than on what had been approved. And it
was a *second* deployment policy competing with the one in
`app.core.ai_policy`, which is exactly how two policies drift apart.

Resolving a hostname while making a request is ordinary networking. Resolving
one to decide whether the request is *allowed* is what was removed. Tests fail
if `getaddrinfo`, a private-address check, or a host allowlist reappears
anywhere in the classification package.

No credential is ever logged. The model identifier is recorded as provenance;
the gateway URL is not, because its path can carry a deployment key.

## 12. Backfill command

```bash
cd backend
python -m app.jobs.classify_changes --dry-run
python -m app.jobs.classify_changes --confirm
python -m app.jobs.classify_changes --confirm --force --batch-size 50
```

```powershell
cd backend
.venv\Scripts\python -m app.jobs.classify_changes --dry-run
.venv\Scripts\python -m app.jobs.classify_changes --confirm
```

Same service as the incremental path. Local PostgreSQL plus the configured
LLM gateway only: no ServiceNow request, no `sync_runs` row, no watermark
change.

A dry run evaluates eligibility and may call the model, but writes nothing —
no `db_change_type`, no attempt rows, no fingerprints.

Held under its own advisory lock, separate from the synchronisation lock, so
a backfill never blocks a sync cycle and two backfills cannot send the same
record twice. Rows locked by another transaction are **skipped**, not waited
on, and counted as `skipped_locked`.

| Exit | Meaning |
|---|---|
| 0 | the requested classification ran and completed |
| 1 | failed, or a bad flag |
| 2 | confirmation missing — nothing read or written |
| 3 | no LLM gateway or classifier model configured — nothing to run |
| 4 | another run held the lock — this one did nothing |
| 5 | it ran, but the gateway failed for some records |

Exit `0` is a claim about the requested operation, not about the process
surviving. A run that could not take the lock classified nothing (`4`), and a
run the gateway would not answer for left records owed (`5`) — neither is
success, and neither is outright failure, because everything that did classify
is committed and re-running is the remedy.

What counts as *completed* is not the same as *accepted*. A model that answers
"I am not confident" has done its job: `low_confidence` and `invalid_response`
are recorded rejections, the previous label is left untouched, the record stays
owed by fingerprint, and the exit code stays `0`. Only `failed_transport` — the
gateway not answering at all — moves it. See
[`../phases/7/PHASE_07_CLI_CORRECTION.md`](../phases/7/PHASE_07_CLI_CORRECTION.md).

### Reading the report

```text
Selection:                      Result:
  eligible                        accepted
  skipped_current                   of which unchanged
  skipped_locked                    of which changed
  model_called                    low_confidence
                                  invalid_response
                                  empty_input
                                  failed_transport
```

`eligible + skipped_current + skipped_locked == scanned`. The two label
counters are a **subset** of `accepted`, not additions to it: a result that
confirms the existing label is still a real classification.

## 13. Troubleshooting

**Nothing is classified and no model is called.** No gateway is configured —
`AI_LLM_BASE_URL` is empty, or `AI_CLASSIFIER_MODEL` is. That is the default.
Exit code 3 says so explicitly.

**The process refuses to start with an endpoint message.** The configured
gateway is not permitted under this deployment profile — an external URL
without the development opt-in, a company profile pointed outside the
allowlist, plain http in company mode, or a malformed URL. It fails at
start-up rather than at the first record, deliberately: discovering it later
would mean discovering it after a change description had already been sent.
See §11.

**Every classification fails with a gateway error.** The endpoint is approved
but not answering — wrong port, service down, or a rejected key (an HTTP 401
surfaces as a gateway failure, without echoing the key). The ServiceNow mirror
is unaffected: sync commits first, and classification failure never rolls it
back.

**`low_confidence` dominates.** The model is unsure, usually because the
records carry little text. Check `empty_input` too; lowering the threshold
makes more answers stick but accepts weaker ones.

**`invalid_json` dominates.** The model is not honouring the reply shape.
Confirm it is instruction-tuned and that `temperature=0` is respected.

**A label looks wrong.** The full history is in `change_classifications`,
including the confidence and the one-sentence reason. Re-run with `--force`
after correcting the prompt and bumping `PROMPT_VERSION`.

**The model is called on every sync.** Should be impossible: check that
`input_fingerprint`, `classifier_version` and `prompt_version` are populated
on the current row. An empty fingerprint means the row predates migration
`0008`.

## 14. Guarantees

| Guarantee | How |
|---|---|
| ServiceNow is never modified | Classification is local; the sync stays GET-only |
| No source column is ever written | Classification writes `db_change_type` and `change_classifications`, nothing else |
| Only seven labels can be stored | Enum validation plus a foreign key to `change_type_values` |
| Low confidence never overwrites a good label | Acceptance is the only path to `db_change_type` |
| An AI outage cannot stall the watermark | Classification runs after the page commit, in its own transaction, and never raises |
| A transient failure loses nothing | The previous label stays; the record remains eligible |
| Timing changes never reclassify | Timing fields are absent from the input type |
| No two current classifications | Partial unique index, enforced by PostgreSQL |
| No public AI call is possible | Endpoint policy at construction; no provider host appears anywhere in the package |
| No secret is logged | Model id is provenance; URL and credentials are never logged |
| No sensitive text in logs | Rejections carry a `sys_id` and a status code only |
| Reassignment never reclassifies | `assignment_group` is not a field on the input type, in any form |
| A classifier bug is never silent | Caught per change, persisted as `internal_validation_error`, logged at ERROR with the change identity |
