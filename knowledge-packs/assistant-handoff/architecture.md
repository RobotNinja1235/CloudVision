# What a replacement model receives

The answering model is **not** a database or the keeper of company memory.
For curated technical explanations it selects source sentences that CloudVision
then renders verbatim; for supported operational narratives it may compose
wording over a bounded evidence package. Structured counts and record facts
never become model-owned. Moving to an offline network does not require
fine-tuning on the demo database. It requires moving this repository and its approved packs,
connecting the new local model, importing the articles and making retrieval
compatible with the embedding model.

```text
user question
  → planner + typed conversation context
  → exact service/record resolution when needed
  → PostgreSQL query for counts, lists, states and time windows
  → scoped retrieval from the active search generation for relevant prose
  → evidence package with source kind, identity, timestamp and generation
  → deterministic facts + source-grounded technical selection or optional model wording
  → validation, history and human-readable UI
```

| Need | Read this first | Why it matters |
|---|---|---|
| General technology explanation | `../cloud-technologies/manifest.json`, then the selected article | Versioned reference with an editor and provenance; no local deployment claim |
| CloudVision product vocabulary | `../cloud-technologies/cloudvision/terminology.md`, then `backend/app/services/assistant/domain.py` | "טיקטים" and "תקלות" must select different tables; code is the operational contract |
| Company service facts | `backend/app/models/knowledge.py`, `backend/app/services/assistant/technical_questions.py` | Verified profiles/dependencies and catalogue rows, never generic articles |
| Counts and record lists | `backend/app/services/assistant/structured_queries.py`, `rendering.py` | SQL computes them; model prose cannot replace row membership or totals |
| Operational fields and concept search | `database-fields.md`, then `structured_queries.py` and `search/builders.py` | Search meaningful text across the four mirrors; keep service/team/time/state filters typed and return bounded evidence |
| Search completeness/freshness | `backend/app/services/search/` and `docs/operations/SEARCH_INDEX.md` | Only current representations in the active compatible generation may answer |
| Question evaluation | `qa/examples.jsonl`, `backend/tests/ai_eval/dataset/` | Source-independent patterns here; synthetic DB oracles in executable tests |
| What the user sees | `frontend/src/features/ai/ChatMessage.tsx`, `RecordResultsTable.tsx` | Row tables, plain-language summary and expandable provenance |

There are **two model roles** in this system: embeddings retrieve relevant
text, while the answering LLM selects reviewed technical sentences or, where
the route supports it, phrases bounded operational evidence. CloudVision still
validates the selected sources and owns the final structured facts. Replacing
the answering LLM does not retrain the embedding index. Replacing the embedding
model changes the vector space and requires a new complete generation. The new model must be
benchmarked with the same test set before cutover; a stronger-sounding answer
can still be wrong if it cites the wrong source or silently drops a filter.
The interaction is in Hebrew; English names such as Redis and Kubernetes may
remain intact. A prompt instruction alone is not proof of language compliance:
the evaluation set must check the rendered answer as well as its evidence.

## What is never preloaded as permanent knowledge

- Today’s ServiceNow, WhatsApp and Grafana DEVELOPMENT records: all demo.
- Search chunks and embeddings: rebuildable representations, not source truth.
- AI conversation history: questions and answers may contain errors.
- Synthetic evaluation oracles: expected behavior for tests, not company policy.

After the real source cutover, the application reads the **current** mirror and
published observations with their own timestamps. Curated company-specific
procedures require an approved author, source, revision and review date; do
not manufacture them from patterns seen in operational records.
