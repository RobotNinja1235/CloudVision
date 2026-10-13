---
name: cloudvision-evaluate
description: Run a bounded, repeatable offline evaluation of CloudVision AI answers and turn operator feedback into regression cases.
disable-model-invocation: true
---

Read `knowledge-packs/assistant-handoff/README.md`, `qa/scorecard.md`, and
`docs/operations/AI_EVALUATION.md`. Do not infer company facts from demo
ServiceNow, Grafana or WhatsApp data. Confirm the chosen database and model
endpoints before a run: evaluation writes ordinary conversation rows.

Select a small named set of cases first; record the exact command, case IDs,
pass count/denominator, category rates, unsupported-claim checks, latency,
model calls, embedding calls and prompt size. Use the same case set and data
snapshot for before/after comparisons. Do not paste every example into a model
prompt or confuse a stored 1–5 rating with an objective correctness score.

When an operator flags a bad answer, reproduce it, identify whether routing,
structured data, retrieval, freshness, evidence, generation or presentation
failed, and add a held-out or development regression case as appropriate.
Never edit the expected answer just to make a run green. The skill guides
Claude Code; it does not train the CloudVision model or upload information.
