# Completion matrix — 2026-10-11

This is an evidence ledger for the attached completion instructions, not a
claim that the assistant is optimal. Re-run the commands and update statuses
when code, sources, models or data change. Development ServiceNow, Grafana and
WhatsApp values are demo material, not verified facts about the company.

| Stage | Current state | Evidence and remaining gate |
| --- | --- | --- |
| 1. Map the implementation | Partial | `architecture.md`, `database-fields.md`, the executable models and `schema-inventory.json` map the local system. The Q&A examples are editorial/evaluation material, not runtime few-shot input. Remote source-field completeness and company-source mapping are unverified. |
| 2. Central directory | Implemented locally | `../catalog.json` classifies importable, authoring and evaluation-only material; `python -m app.jobs.validate_handoff_catalog` validates paths and the technical pack. No second article corpus was created. Runtime load still requires approved import and index publication. |
| 3. Tables and fields | Partial | Generated inventory records all current local ORM tables and columns, declared source field candidates, indexes and assistant retrieval decisions. At the owner's direction, expanding or auditing Incident `comments`/`work_notes` and journal history is **out of scope** for this completion pass; existing storage/search is left untouched. Local schema still does not prove completeness of other remote fields. |
| 4. Search, computation and conclusions | Partial | `structured_queries.py` computes exact counts and bounded pages over SQL filters, and semantic retrieval is contextual. A previously unfiltered "requests related to X" plan now restricts the population to literal mentions and the renderer labels that scope. Generic topic nouns are stripped; an unquoted ambiguous multiword topic asks for clarification instead of silently using its first word. A text mention is still not a formal service relationship or exhaustive semantic relevance. The bounded narrative path is not a full qualitative scan of every matching row; it must not claim all-history conclusions from top-k. Real company aliases and remote data require validation. |
| 5. Approximately 8,000 rows | Partial | `test_assistant_8000_rows.py` inserts 2,000 rows per four mirrors in `cloudvision_test`, checks counts against independent SQL, ten-row materialization, long-tail chunk coverage, and the production planner's topical-request filter, then rolls back. This is not a full model/browser/embedding performance evaluation. |
| 6. Examples and evaluation | Partial | The existing AI evaluation dataset has 294 listed cases. Reports fingerprint the exact selected cases and evaluator code, record the Git revision/dirty state when available, and distinguish a re-score from a fresh model run. Scoring checks unasked fact tables and reports PASS/FAIL/ERROR/SKIPPED/NOT_RUN separately; trace errors appear in the failure list without copying their potentially sensitive text. On the isolated test corpus, Redis GD-01 and five other selected technical/unknown-product dev cases passed. A separate six-case `heldout` selection (OpenShift, Grafana, Redis TTL/eviction, DCI, RCA, Hebrew Kafka alias) passed 6/6 with recall@8 6/6 and zero automated safety counters on active generation 11; it was selected after implementation and is not an independent quality or future-model score. Its raw trace still contains internal citation tokens; the website strips them before display, as checked by frontend component tests. The 24 handoff examples remain editorial candidates; human answer quality and future-model generalization remain unverified. |
| 7. Hebrew presentation and feedback | Partial | Structured record tables, compact source summary, correctness/usefulness feedback and a separate aggregate panel have component/API and PostgreSQL tests. The aggregate excludes hidden conversations and groups reviewed answers by cited search generation without double-counting multiple citations. No authenticated rater identity exists in the current application. An actual browser walkthrough and human Hebrew-quality review remain necessary. Feedback never auto-publishes a company fact. |
| 8. Operator update | Partial | `README.md` and `OFFLINE_TRANSFER.md` give exact manifest validation, dry-run, approved import, search refresh and recovery paths. With explicit owner approval, the 47-document pack was first imported into `cloudvision_test` (import 2) and isolated generation 1 activated with 458 chunks, zero failures and no ServiceNow requests. Six selected technical questions were evaluated against it. `test_offline_pack_lifecycle.py` verifies initial import, changed-content replacement, explicit retirement, unchanged-document stability and no-op reconciliation through the production PostgreSQL indexing path (fake embeddings, not a retrieval-quality test). The imported pack altered assumptions of older Search tests; that exact 47-document test import was removed, and the disposable Search fixture now clears operator-imported knowledge as well as index rows. The full backend suite then passed **6,872/6,872** against `cloudvision_test`. After all pytest runs, the pack was re-imported **only into `cloudvision_test`** (import 1 after fixture identity reset) and generation 11 activated with 47 documents, 458 chunks and zero failures; six selected held-out cases passed on that generation. The test index is presently active, but later Search tests will clear it again. A target-network install remains unverified. The development database was not changed by this step. |
| 9. Closed-network transfer | Not verified in target | The frontend bundle passes `npm run check:offline`. The future model, model files, package artifacts, internal dependencies and a fresh closed-network installation are not available here. Use `OFFLINE_TRANSFER.md` to collect target-side proof, including a browser run and a model comparison. |

## Quality interpretation

An SQL scale test proves neither that the planner chooses the right query nor
that a language model gives a supported answer. Automatic evaluation passes
are not human approval. A citation lexical overlap score is not proof that a
claim is entailed. Keep these gates distinct when reporting a percentage.

## Safe source boundaries

- Structured mirror facts determine record existence, exact filters, counts,
  states and timestamps. A textual mention is not an official service link.
- Semantic Search is a bounded evidence candidate path, not an exhaustive
  population count. Technical articles explain technology in general only.
- Company claims require independently verified company records/knowledge.
  Demo data can exercise behavior but cannot certify a company claim.
- Redis in the article pack and Redis in the local service catalogue are
  different identities with different authority. Missing one does not erase
  the other.
- `comments` and `work_notes` remain present in the current mirror, but their
  expansion and historical completeness are deliberately not an acceptance
  gate here, per the owner's 2026-10-11 scope update.
