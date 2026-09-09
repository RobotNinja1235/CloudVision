# Offline knowledge operations

CloudVision answers questions about this company's cloud from this company's
own records. Sometimes answering one well also needs background — what a
consumer group is, why a certificate expiry breaks SSO, what "quorum" means.
That background is not in ServiceNow and never will be, so it is **carried in**:
written or collected on a connected machine, packed into a directory, copied
across, and imported.

Three things are true of this subsystem and worth stating before anything else:

- **Production never reaches the internet.** The import job opens local files
  and writes rows. It makes no HTTP request of any kind — not at import, not at
  query time. A test severs sockets and runs the whole command to keep it so.
- **No model is trained, tuned or changed.** Documents are embedded by the same
  model everything else is, used exactly as given.
- **This is general knowledge, and it never outranks company truth.** It
  explains how a technology works anywhere. What *this* company runs, who owns
  it and how it is configured comes from ServiceNow and the local knowledge
  graph, and those win wherever the two disagree.

---

## 1. What a pack is

A directory containing `manifest.json` and Markdown or plain-text documents:

```text
knowledge-packs/cloud-technologies/
    manifest.json
    postgresql.md
    kafka.md
    ...
```

Nothing else is a pack. There is no archive format, no database dump and no
installer — the format is a directory precisely so that what is about to be
imported can be read by a person first.

### `manifest.json`

| Key | Required | Meaning |
|---|---|---|
| `pack_id` | yes | Names the collection. Stable across editions: `cloud-technologies`. |
| `pack_version` | yes | The edition. Advanced by whoever prepares the pack: `2026.09.1`. |
| `prepared_at` | no | ISO date the pack was assembled. |
| `defaults` | no | Document fields applied to every entry that does not set its own. Licence and author usually belong here. |
| `documents` | yes | The entries, at least one. |
| `retired` | no | Canonical keys this pack **withdraws**. See §5. |

Each entry in `documents`:

| Key | Required | Meaning |
|---|---|---|
| `key` | yes | The canonical key. Stable across editions — this is what makes a new version a *version* rather than a second document. Usually path-like: `postgresql/backups`. |
| `path` | yes | The file, relative to the pack directory. `.md` or `.txt`. |
| `title` | no | Human title. Defaults to the key. |
| `topic` | no | Coarse grouping: `cloud-platform`, `security`. |
| `technology` | no | What it explains: `PostgreSQL`, `Kafka`. Indexed. |
| `source_title` | no | Where the material came from, as a citation. |
| `source_reference` | no | A URL or document identifier. Stored as **text and never resolved**. |
| `author` | no | Who wrote it. |
| `organization` | no | Who published it. |
| `license` | no | The licence. Record it. |
| `license_note` | no | Anything the licence field alone would misrepresent. |

An unknown key anywhere in the manifest is **refused**, not ignored. A typo in
`licence` should not silently drop the licence, and a field nobody implemented
should not look as though it worked.

### What may go in one

Material you have the right to carry: internal notes, openly licensed or
public-domain references, or concise summaries written for this purpose.
Record the licence.

CloudVision does not mirror websites and has no scraper. If a summary is drawn
from a source, cite it in `source_reference` and write the summary — do not
paste the source.

---

## 2. Importing

Always from the repository root, and always dry-run first:

```bash
python -m app.jobs.knowledge_import knowledge-packs/cloud-technologies --dry-run
python -m app.jobs.knowledge_import knowledge-packs/cloud-technologies --confirm
```

`--dry-run` applies the import against a transaction it then rolls back, so the
numbers it prints are measured rather than estimated. Without `--confirm` or
`--dry-run` the command refuses and does nothing — a mistyped path should be
inert.

Output is safe to paste into a ticket: pack id and version, a hash prefix,
counts. No local paths, no document bodies, no credentials.

| Exit code | Meaning |
|---|---|
| 0 | Completed. |
| 1 | The pack could not be read, validated or imported. Nothing was stored. |
| 2 | Confirmation missing. Nothing was read or written. |

### Validation happens whole, before any write

A missing file, a path climbing out of the directory, a duplicate key, an empty
document, an unreadable body — each aborts the read, and the read happens
before a session is opened. Importing eight documents and failing on the ninth
would leave a reference library nobody could reason about.

The write itself is one transaction. A failure leaves nothing behind except a
`knowledge_imports` row with `status = 'failed'` and a summary — which is what
distinguishes *nobody imported this* from *somebody tried and it broke*.

---

## 3. Re-importing is safe

Re-running an import is something operators do routinely — after a restore, on
a second environment, when they are not sure whether the first one took.

The manifest hash identifies a pack by content. A successful import of that
exact hash means a re-run stops immediately and says so. Nothing is written and
no version numbers move.

If the content *has* changed, each document is compared by content hash:

| Outcome | What happened |
|---|---|
| `added` | A canonical key nobody had imported before. |
| `unchanged` | Same content hash as the current version. Nothing written. |
| `superseded` | Different content. A new version becomes current; the old row stays and stops being current. |
| `retired` | The manifest withdrew the key explicitly. No version is current. |

The `unchanged` case is why content hashes exist here. Re-importing a pack in
which one document changed must not manufacture a new version of all forty.

---

## 4. Versions are kept, never overwritten

Superseding writes a new row and clears `is_current` on the old one. The old
text stays readable.

This is not archival tidiness. An answer the assistant gave last month cited a
document, and being able to read what that document actually said is the whole
difference between a citation and a decoration.

A partial unique index guarantees at most one version per canonical key is
current. Application code maintains that today; the database is what holds when
some future writer forgets.

---

## 5. Retirement is explicit

A key vanishing from a manifest means **nothing**. Packs get split, renamed and
rebuilt, and treating absence as withdrawal would empty a library because
somebody reorganised a folder.

To withdraw a document, name it:

```json
{
  "pack_id": "cloud-technologies",
  "pack_version": "2026.10.1",
  "retired": ["memcached/overview"],
  "documents": [ ... ]
}
```

Retiring a key that was never imported is not an error — a pack should be able
to state a withdrawal without knowing which environments ever had it.

---

## 6. After an import: rebuild the index

The importer writes documents. It does not touch the search index, because
embedding is expensive and an operator importing three packs in a row should
pay for it once.

```bash
cd backend
python -m app.jobs.build_search_index --confirm
```

Only the **current** version of each canonical key is indexed. Superseded and
retired versions stay in the database and stay out of the corpus, so a rebuild
after an import changes the corpus rather than accumulating into it.

The build follows the usual fail-closed lifecycle: a new generation is built,
proven complete, and published atomically; the previous one keeps answering
until then and is preserved for rollback. See
[`SEARCH_INDEX.md`](SEARCH_INDEX.md).

---

## 7. How it reaches an answer

Retrieved documents carry a `source_kind`, one of four:

| `source_kind` | What it is |
|---|---|
| `servicenow` | Changes, incidents, problems, requested items. |
| `whatsapp` | Operational conversations from an imported export. |
| `company_knowledge` | Service profiles, customers, customer systems — this company's own cloud. |
| `general_knowledge` | Carried-in reference material. |

The first three describe this deployment. The fourth does not, and the
difference is enforced in two places:

**Ordering.** General reference is moved behind everything company-sourced
before evidence is numbered. A page about PostgreSQL replication can easily
embed closer to "how is PostgreSQL replicated here" than this company's own
service profile does — and if it arrived as `S1` it would be the first thing
the model reads and the most likely thing to be quoted.

**Display.** Each source card states its origin, and general knowledge is
marked apart from the rest. A reference page and a service profile read almost
identically once excerpted; only the label separates them.

Nothing is dropped. Reference material is still retrieved, still cited, still
visible — it is offered second, and the assistant is instructed that company
evidence wins on company facts. General knowledge may explain a technology; it
must never be used to state what this company runs.

---

## 8. When something is wrong

### "Pack rejected: …"

The pack never reached a transaction, so nothing was written. The message names
the file or key inside the pack that is wrong. Fix it and re-run the dry run.

### "This exact pack was already imported"

Correct behaviour, not a failure. The content hash matches a successful import.
If you meant to change something, change it — the hash follows the content.

### Documents an operator expected are missing

Look at `knowledge_imports`. A `failed` row with a summary means an import was
attempted and rolled back. No row at all means nobody ran the job here.

### An answer cites general knowledge for a company fact

That is a prompt or ordering issue, not a data one — report it. The corpus is
allowed to contain the reference page; presenting it as a local fact is what
must not happen.

---

## Related documents

- [`SEARCH_INDEX.md`](SEARCH_INDEX.md) — the index the documents are published into
- [`AI_ASSISTANT.md`](AI_ASSISTANT.md) — how evidence becomes an answer
- [`../DATABASE_MODEL.md`](../DATABASE_MODEL.md) §4.4 — the two tables and the constraints that carry these invariants
- [`../../knowledge-packs/README.md`](../../knowledge-packs/README.md) — the packs that ship with the repository
