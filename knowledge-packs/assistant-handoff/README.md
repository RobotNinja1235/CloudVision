# CloudVision assistant: offline handoff

Start here when moving CloudVision to a closed network or changing its answering model.
First validate the root `../catalog.json` with
`python -m app.jobs.validate_handoff_catalog` from `backend/`. It separates
importable reference material, authoring guides, and evaluation-only cases.
This directory is the **portable teaching and evaluation guide**, not a dump of the
development database. Read `source-rules.md` before adding material, then the Q&A
examples in `qa/`. `architecture.md` maps the runtime stages and the files a
replacement model deployment needs. The actual curated technical articles live in the sibling
`../cloud-technologies/` pack; its `manifest.json` is the import authority.
`database-fields.md` maps the four operational mirrors, their meaningful text
fields and the distinction between searchable mentions and authoritative filters.
`OFFLINE_TRANSFER.md` is the cold-start, update and acceptance checklist for a
new closed-network deployment; it distinguishes preparation from proof on the
actual target.
`COMPLETION_MATRIX.md` tracks the nine requested stages and their open evidence
gates; a green unit test is not substituted for model or target-network proof.

| Material | Location | What the runtime does with it |
|---|---|---|
| Curated technical explanations | `../cloud-technologies/manifest.json` and its article paths | Import into versioned `knowledge_documents`, then incrementally index for RAG |
| Answer examples and source-boundary tests | `qa/examples.jsonl` | Human review and regression design; **not** imported as company facts or pasted into every prompt |
| Company knowledge authoring template | `templates/company-service.md` | Complete with verified company evidence before publication; never fill it from demo records |
| Operational field/authority map | `database-fields.md` | Guide to SQL filters, bounded content search and field coverage; not an importable document |
| Exhaustive local ORM column inventory | `schema-inventory.json` | Generated 51-table/539-column audit starting point; not the remote source schema, not imported into the model |
| Product/domain rules | `backend/app/services/assistant/domain.py`, `planner.py`, `structured_queries.py` | Executable routing and authoritative queries, not model memory |
| Production evaluation cases | `backend/tests/ai_eval/dataset/` | Synthetic DEVELOPMENT fixtures only; never promoted as real company knowledge |

The two last rows remain in their executable locations. This directory points to
them rather than keeping an unaudited second copy. **Adding a file here alone does
not train a model.** A new article needs an entry in the technical pack manifest,
import, search refresh and evaluation. A new Q&A example is a test or editorial
guide until code explicitly selects it; by design, all examples are not sent to
every user question.

Only the compact routing and source rules implemented in `backend/app/services/assistant/`
are used on every turn. The article selected for a question is retrieved from the
active compatible search generation. `architecture.md` documents the *implemented*
pipeline; phase prompts describe plans and are not evidence that a capability
exists. The Q&A examples and held-out tests never enter answer retrieval. The
question trace identifies the selected source identities and generation; it does
not paste the complete pack into the model context.

When correcting an article, retain its canonical key and update the pack
manifest/version and source reference as appropriate. Import and refresh
incrementally: the publication mechanism retires replaced search representations
only after a complete successful refresh. To remove an article, use the manifest's
explicit `retired` list; simply deleting a path is rejected as a broken pack.
Keep the previous compatible search generation available for rollback as
described in `docs/operations/SEARCH_INDEX.md`.

## Repeatable update, without internet

Run from `backend/`, with the closed-network PostgreSQL and embedding endpoint
configured. The import and refresh jobs use local files and internal services;
the article's `source_reference` is stored for provenance and is never fetched.

```powershell
.\.venv\Scripts\python.exe -m app.jobs.knowledge_import ..\knowledge-packs\cloud-technologies --dry-run
.\.venv\Scripts\python.exe -m app.jobs.knowledge_import ..\knowledge-packs\cloud-technologies --confirm
.\.venv\Scripts\python.exe -m app.jobs.refresh_search_index --dry-run
.\.venv\Scripts\python.exe -m app.jobs.refresh_search_index --confirm
```

Review the dry-run output before either `--confirm`. An unchanged article is
skipped; a changed article gets a new retained version and only its changed
search representation is embedded. Never rebuild all generations just to add
one service article. **If the embedding model or dimensions change**, build a
new isolated search generation with `app.jobs.build_search_index --confirm` and
check completeness before activation; old vectors are not comparable to a new
model's vectors. Changing only the answering LLM does not require re-embedding.
See `docs/operations/OFFLINE_KNOWLEDGE.md` and `SEARCH_INDEX.md` for recovery.

## Evaluation sequence

1. Check pack integrity and the source-independent examples:
   `python -m pytest tests/services/knowledge/test_assistant_handoff.py`.
2. Run the existing deterministic assistant tests on `cloudvision_test`, never
   on the development database.
3. Run a *small* representative `ai_evaluate --case ...` set against the current
   model; record answer quality, unsupported claims, p50/p95 latency, LLM calls,
   embeddings and prompt size. The evaluation writes normal AI conversation
   rows, so choose its environment deliberately.
4. Run the same unchanged cases on the new closed-network model. Do not call
   the new model better until source accuracy, presentation and cost are
   compared on the same cases. Keep a separate held-out set for acceptance.

`ai_evaluate` reports the percentage of passing cases *for each run*. Its cases
are automatically scored against expected routes, evidence and unsupported
claims; `qa/scorecard.md` is the manual review rubric. When a reviewer finds a
bad answer, write a reproducible evaluation case, correct the source or routing
rule, and compare a later run. Evaluation results do not alter the model or enter
retrieval automatically.

For an unnamed technical concept, the current assistant keeps the search corpus
restricted to current general-reference documents. It compares a bounded vector
shortlist with the question's meaningful words and still sends at most the
configured top-k passages to the answer selector. This can recover a relevant
paragraph that E5 placed below its first eight results without adding a second
embedding call or putting an entire article in the model prompt. The larger
database shortlist is not a larger model context; evaluate both recall and
latency when the article library grows. A failed evaluation case returns a
nonzero CLI exit code as well as a visible failed-case count.

No automatic scan of the ServiceNow, Grafana or WhatsApp **demo** data belongs
in this pack. After cutover, those sources remain live, time-stamped operational
evidence. Company knowledge is authored and verified separately.
