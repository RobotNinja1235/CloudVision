---
name: cloudvision-knowledge
description: Curate and evaluate CloudVision's offline knowledge without promoting demo operational data to company facts.
disable-model-invocation: true
---

Read `knowledge-packs/assistant-handoff/README.md` and `source-rules.md` first.
General technology articles are retired (`knowledge-packs/RETIRED.md`): the closed-network
model already knows them, so do not add one. The assistant's teaching package is
`knowledge-packs/ai_knowledge/` (start at `START_HERE.md`); after editing it, or the registry it
describes, run `python -m app.jobs.build_ai_knowledge --write` and `--check`.
For an organization-specific document, require verified company evidence, not
ServiceNow/Grafana/WhatsApp DEVELOPMENT demo rows. Add a Q&A example that checks
the source boundary, then run the dry-run import and focused tests. Never run a
`--confirm` import or index refresh without the operator's explicit approval.
Report which files changed, whether the active index was updated, and what
remains unverified. The skill assists Claude Code; it does not train or
configure CloudVision's answering model.
