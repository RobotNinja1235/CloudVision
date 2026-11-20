# AI assistant evaluation dataset

Synthetic evaluation cases for the CloudVision assistant. Every record number, service and team
named here exists in the **synthetic** development ServiceNow instance (`AI_DATA_POLICY=synthetic_only`);
no case contains real company data. Cases that need a number from PostgreSQL carry an independent
read-only `sql` oracle, so the expected value is computed from the same database the assistant reads
without going through the assistant's own planner.

Files (JSON Lines, one case per line):

| File | Categories |
|---|---|
| `general_knowledge.jsonl` | `general_definition`, `advanced_explanation`, `spelling_variants`, `unknown_product` |
| `company_data.jsonl` | `company_service`, `general_plus_company`, `change_history`, `problems`, `incidents`, `requests`, `cross_source`, `numeric`, `ambiguous`, `insufficient_evidence` |
| `multi_turn_and_adversarial.jsonl` | `multi_turn`, `adversarial` |
| `fresh.jsonl` | every category, split `fresh` only |
| `final.jsonl` | every category, split `final` only |

The `split` field is one of:

| Split | Meaning |
|---|---|
| `dev` | May be used while tuning. The `OC-*` cases (conceptual questions that name no technology) were added to it after the route they test existed. |
| `heldout` | Written before any tuning and not consulted while building. Its **first run** (`heldout1`) is clean evidence; once that run was read and its failures diagnosed, later changes were made with the failures in view, so a later run of this split is reported as "after diagnosis" and is not independent. Three of its cases (`CH-09`, `IS-05`, `GD-16`) had flawed expectations, corrected and listed in `docs/operations/AI_EVALUATION.md`. |
| `fresh` | Written after that diagnosis, from the product's contract and the data (record numbers, owners, SQL oracles) without running the assistant on it. Its **first run** (`fresh1`) is the independent generalisation measurement. Its three failures were then diagnosed and fixed, so a later run of this split is "after diagnosis" too, and a new generalisation claim needs a new split. |

| `final` | Written after the last code and pack change, from the contract, the library's own text and the mirror's rows (every expectation is checked against the article files and the database when the file is generated, never against an answer), on records no earlier split mentions. Run once, when nothing is left to change; a failure found there is reported, not tuned away. |

All four are reported separately; `--split all` mixes them and is only for the integrity checks.

Run with `python -m app.jobs.ai_evaluate --dataset backend/tests/ai_eval/dataset --split heldout`.
See `docs/operations/AI_EVALUATION.md` for the schema, the metrics and how to read a report.

## Retired cases

On 2026-10-16 the general technology library was retired (`knowledge-packs/RETIRED.md`). The cases
that asked what one of its articles said - the whole `general_definition`, `advanced_explanation` and
`spelling_variants` categories, and any case whose expectation names a withdrawn article - stay in
these files as history and are marked `retired` when the dataset is loaded. `python -m
app.jobs.ai_evaluate` **skips them by default** and says how many it skipped: scoring them would
report the retirement as a failure of the assistant. `--include-retired` runs them anyway (they are
expected to fail: there is no library to be right about). New cases about what only this company has -
the meaning of its codes, filters, time, follow-ups, nature classification - belong in
`knowledge-packs/ai_knowledge/evaluation/`, where `expected_plans.jsonl` is executed by a test.
