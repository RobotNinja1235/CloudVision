# Classification that does not depend on the model

Two things are classified by a model: the **nature of an activity** (one of seven change types) and the
**nature of a problem** (its cause, one of seven keys). The prompt, the closed vocabularies, the thresholds and
the rule "answer `null` rather than guess" live in code and in the knowledge pack. They are not enough to
make a label *stable*: the same model, asked twice about the same problem on 2026-10-19, disagreed with
itself on 7 of 57, and a different model disagrees more. A label that moves for no reason in the source
cannot be charted.

So the **decision** is kept apart from the model that made it - `classification_decisions`, one row per
(task, content):

* **The key is the content the classifier reads**, normalised - an activity's title and description; a
  problem's title, description and context fields - never the model, the prompt or the classifier's
  version.
* **Memory first.** Before a model is asked, the memory is asked. A hit is used as it stands: the same
  content gets the same label whichever model runs, and a replaced model cannot flip a label already
  decided. Only content the memory has not seen goes to the model; its accepted answer is remembered, so
  it is asked once. A new prompt version re-asks (the fingerprint moves) and the decision still stands.
* **A decision is used only while its label is in the closed vocabulary.** A label the taxonomy no longer
  has is ignored, never coerced.
* **Precedence:** `human` over `imported` over `model`. A model never overwrites an earlier decision.
* **Changed content is new content:** it has no decision, so the model is asked, exactly as before.
* What the model could not place (`insufficient_evidence`, `low_confidence`, an invalid answer) is not
  remembered.

## Carrying the previous installation's classification over

```bash
# 1. from the old database (read-only; no description or close note is written)
set OLD_DSN=postgresql+psycopg://...
python -m app.jobs.classification_memory --export-env OLD_DSN --out reference.jsonl
# 2. into this installation
python -m app.jobs.classification_memory --import reference.jsonl --note "previous installation"
# 3. make the records of this installation follow the decisions (no model is called)
python -m app.jobs.classification_memory --apply --dry-run
python -m app.jobs.classification_memory --apply
# 4. what is still undecided goes to the model, once
python -m app.jobs.classify_changes --confirm
python -m app.jobs.classification_memory --status
```

Only labels that were made for the text the record holds *now* are exported. The file holds content
keys, labels, confidence, the model's name and a short title for a reviewer.

## Replacing the model

The decisions already made are not re-asked, so replacing the model changes nothing that was decided. To
see how a candidate model would classify what the previous one decided:

```bash
python -m app.jobs.classification_memory --conformance --limit 50 --require 0.9
```

It asks the configured model about records with an imported or human decision, reports the agreement per
task (`agree`, `differ`, `no_answer`) and the differences, writes `.runtime/evidence/classification_conformance.json`
and exits `1` when the agreement is below `--require`. It writes nothing else and contacts only the local
model.

## What was measured (2026-10-19, demonstration data)

| | |
|---|---|
| Problems: same text, same model, two installations | 50 of 57 same label, 4 different, 3 not answered once and answered once |
| Decisions exported from the previous installation | 96 activity types, 65 problem natures |
| After `--apply` on the fresh installation | all 78 activities and all 55 problems that have a decision agree with it; the rest were decided by the model once |
