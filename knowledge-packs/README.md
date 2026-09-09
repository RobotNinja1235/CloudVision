# Offline knowledge packs

General technical reference material, prepared on a connected machine and
imported inside the closed network:

```bash
python -m app.jobs.knowledge_import knowledge-packs/cloud-technologies --dry-run
python -m app.jobs.knowledge_import knowledge-packs/cloud-technologies --confirm
```

A pack is a directory containing `manifest.json` and Markdown or plain-text
documents. The import reads local files and makes no network request; a
`source_reference` is a citation, never something CloudVision resolves.

**This is general knowledge — what is true of a technology anywhere.** It never
describes this company's cloud. Which team runs a service, which customers
depend on it and how it is configured here are company knowledge, they live in
the Phase 15.3 tables, and they win wherever the two disagree.

Only carry material you have the right to: internal notes, openly licensed or
public-domain references, or concise summaries written for this purpose. Record
the licence in the manifest. CloudVision does not mirror websites.
