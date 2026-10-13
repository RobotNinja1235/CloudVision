# Closed-network transfer and acceptance

This is an operator checklist, not proof that an as-yet unavailable company
network or answering model has passed. Start with `../catalog.json` and
`README.md`; only entries marked `importable` belong in the answer corpus.
ServiceNow, Grafana and WhatsApp records in the development environment are
**demo data**, not company knowledge to copy into a production knowledge pack.

## Prepare on the connected side

1. Record the Git revision, schema revision, Python and Node versions, selected
   answering-model alias and context length, embedding model ID and dimension,
   active search generation, pack ID/version/hash, and evaluation dataset version.
   Do not export `.env`, bearer tokens, database passwords, conversation history,
   or demo operational records as reference articles.
2. Transfer the source tree with `backend/` dependencies (`uv.lock`),
   `frontend/package-lock.json`, migrations, `docker-compose.yml`, scripts,
   `knowledge-packs/`, and local frontend assets. Verify hashes after transfer.
   Include approved installation archives or an internal package mirror for
   Python, Node and container images; the lockfiles alone are not packages.
3. Transfer the approved model artifacts and tokenizer separately: the
   answering model served by the configured AI gateway and the embedding model
   compatible with the generation to be built. The Compose E5 cache is a
   runtime model cache, not a substitute for transfer verification. The E5
   endpoint is configured independently of the answering model.
4. Provide an internal PostgreSQL with pgvector and an internal embedding
   endpoint. Configure credentials **inside** the target network. Verify any
   company data source is read with its approved policy; ServiceNow transport
   must remain GET-only. Never copy the demo mirror as company fact.

## Bring up an empty target

1. Install from transferred artifacts or an approved internal mirror, with
   external network access disabled. If dependency resolution tries the public
   internet, the transfer is incomplete; record the missing artifact.
2. Apply the repository's migrations to the **new target database** using the
   normal deployment procedure. Never point this step at the development DB.
3. Configure the internal model gateway and embedding service; check model
   identity, embedding dimension and input formatting. A matching vector width
   alone does **not** make two embedding models compatible.
4. From `backend/`, validate and dry-run the curated pack:

   ```powershell
   .\.venv\Scripts\python.exe -m app.jobs.validate_handoff_catalog
   .\.venv\Scripts\python.exe -m app.jobs.knowledge_import ..\knowledge-packs\cloud-technologies --dry-run
   ```

5. After operator approval, import with the documented `--confirm` command.
   For a fresh index use `app.jobs.build_search_index --dry-run`, then its
   approved `--confirm` cutover. For later article edits use
   `app.jobs.refresh_search_index --dry-run` and the approved `--confirm`.
   Check failed counts, generation compatibility and completeness before
   treating the index as searchable. A dry-run on an empty database is not an
   index activation.
6. Run deterministic assistant, source-boundary and frontend tests against a
   dedicated **test** database. Run `npm run check:offline` against the frontend
   bundle. Then run `ai_evaluate` on a deliberately chosen sample and held-out
   set, recording PASS/FAIL/ERROR/SKIPPED/NOT_RUN, source identities, latency
   and model calls. The evaluator writes conversation rows: set its database
   deliberately. Compare the current and target models only on identical
   questions, data snapshots, index/pack versions and scoring rules.
   The report records the selected-case SHA-256, evaluator-code SHA-256,
   Git revision and dirty-worktree flag when Git is available. A re-score
   records its new dataset/evaluator hashes separately: it does not rerun the
   model or replace the original trace provenance. A dirty Git flag is a
   warning, not a complete snapshot of every changed source file.
   If the same disposable test database is also used for a live model
   evaluation, finish `pytest` **before** importing/indexing the pack there.
   PostgreSQL Search fixtures clear imported knowledge and index generations;
   running them after a live evaluation invalidates that test index. Never use
   the application or DEVELOPMENT database as a substitute for this test DB.
7. In a browser on the closed network, verify a technical explanation, a
   company service query with and without evidence, a structured count, a
   multi-row table, source summary and unavailable-source states. Inspect
   browser requests for unexpected external hosts.

## Safe updates and rollback

An edited article keeps its canonical key. The pack manifest records its new
version/hash and provenance; import supersedes its prior version. A deletion
uses the manifest's explicit `retired` list. Refresh/reconciliation removes
stale active representations after publication, and unchanged content should
not be re-embedded. Keep a compatible prior search generation for rollback.
If the embedding model or chunk contract changes, build an isolated new
generation and activate only after completeness checks. Changing only the
answering LLM does not require document re-embedding.

User feedback is review input, **not** automatic fine-tuning or an automatic
company fact. Investigate an incorrect answer, correct its source or routing,
add a regression case, obtain source approval where needed, then compare a
new run. A proposed corrected answer remains a candidate until reviewed.

## Evidence still required in the target environment

The development machine can validate files and local services, but it cannot
prove a cold installation in the closed network or performance of an unknown
future model. Keep a signed inventory of transferred artifacts, a record of
offline installation attempts, the target schema/index state, a target-model
evaluation report, and browser evidence. Treat missing items as **not
verified**, never as passed by inference from the current machine.
