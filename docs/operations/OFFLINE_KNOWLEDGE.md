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

## 0. The general technology library was retired (2026-10-16)

This document was written for a library of general technology articles (Redis, Kubernetes,
PostgreSQL …). That library no longer ships. The closed-network model already knows what those
technologies are, and carrying the explanation in again costs embeddings, prompt budget and — worse —
the risk of an article being read as a fact about the company. The decision is the owner's; the
ledger is [`knowledge-packs/RETIRED.md`](../../knowledge-packs/RETIRED.md).

What changed:

- `knowledge-packs/cloud-technologies/` holds **one document**, `cloudvision/terminology` (the
  product's own words for its records), and a `retired` list of the 55 keys that left.
- Importing it (`knowledge_import --confirm`) marks those keys **not current**. Nothing is deleted:
  their versions stay in `knowledge_documents` with `retired_at`, so an answer given last month can
  still be checked.
- Their chunks and vectors stay in the active search generation until the next refresh, **but are not
  returned**: retrieval accepts a general-knowledge result only when its document is current and its
  hash is the one the builder would produce today (`retrieval_adapter._indexed_current`). The reverse
  pass `reconcile_search_index --confirm` (the forward refresh only ever adds) or a full
  `build_search_index --confirm` removes them from the index.
- A question about a technology the library does not hold is answered with what CloudVision does have:
  "לא נמצא מסמך ידע טכני מאומת על X …", followed by "לגבי הארגון:" — the catalogue row and its
  records, or that the catalogue has no such service. The model's own general knowledge is **not** used
  to fill the gap (`generation.py` rule 1). If the owner later wants an explicitly-labelled general
  answer from the model, that is a separate decision and a separate route - **and the route exists,
  on by default since 2026-11-03** (`AI_ASSISTANT_GENERAL_EXPLANATIONS_ENABLED=true`; `false` restores the refusal): when it is on, a
  definition or an explanation of such a technology is asked of the model alone, with the general part
  of the question and nothing of the company's, and shown under a label the code writes ("הסבר כללי
  (ידע כללי של המודל, לא מקור ארגוני)"), apart from the company's half. A reply that is not Hebrew,
  holds another script, a link, an evidence marker or a sentence about the organisation - or a model
  that is unsure, down or absent - leaves the refusal above. It has **not** been evaluated against the
  deployment's model: its Hebrew, its abstention and its tables must be before it is switched on.
- Nothing in `backend/app` or `frontend/src` names a retired key (a test greps for it).
- **The library's page and its API were removed (2026-10-27).** The AI page had a "ידע כללי"
  button that opened a read-only dialog over the library (the same panel was a fourth tab of the
  knowledge-management section), served by `GET /api/knowledge/documents` and
  `GET /api/knowledge/documents/{id}`. The owner's reason: the future model brings its own general
  knowledge, and the general-knowledge work continues only in the copy of the project that was
  made for it. Gone: the button, the dialog, the panel, their client hooks and types, the two
  routes with their schemas, `services/company_knowledge/library.py`, and the tests and styles
  that served them (the contract test now asserts no path under `/documents` is served). **Kept,
  deliberately:** the import pipeline, the `knowledge_documents` and `knowledge_imports` tables
  (no migration - history is not deleted), and the search index and the assistant's use of a
  document as evidence, which still carry `cloudvision/terminology` (the product's own words for
  its records). Nothing here lists, browses or edits documents any more.

To apply on an existing environment:

```bash
cd backend
python -m app.jobs.knowledge_import ../knowledge-packs/cloud-technologies --dry-run   # retired: 55
python -m app.jobs.knowledge_import ../knowledge-packs/cloud-technologies --confirm
python -m app.jobs.refresh_search_index --dry-run
python -m app.jobs.refresh_search_index --confirm      # adds what changed
python -m app.jobs.reconcile_search_index --dry-run
python -m app.jobs.reconcile_search_index --confirm    # retires what was withdrawn
```

The rest of this document describes the mechanism (packs, versions, retirement, refresh), which is
unchanged, and is the procedure for any **company** document added in future. Examples below that name
a technology are illustrations of the format, not files that exist.

---

## 1. What a pack is

A directory containing `manifest.json` and Markdown or plain-text documents:

```text
knowledge-packs/cloud-technologies/
    manifest.json
    cloudvision/terminology.md
    (further documents, each listed in manifest.json)
```

Files may sit in sub-folders: a `path` is relative to the pack directory and
may not climb out of it. The folder is the author's grouping of articles by
technology; the identity of an article is its `key`, never its location.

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
| `role` | no | `overview` or `detail` (the default). The overview is the one article a bare "what is X?" is answered from; a technology has at most one. |
| `aliases` | no | Names of a **term** whose home is this article: `TTL`, `PKCE`, a transliteration people type. At most 60, each at most 64 characters. |
| `technology_aliases` | no | Other names of the **technology itself** (`רדיס`, `k8s`). Overview only. |
| `definition_aliases` | no | Words that identify this overview only as the whole subject of a bare definition question (`מה זה פעילות?`). Overview only. |

A name that two *different* technologies claim is **refused** at read time: it
would send a question to whichever article was read last. The same name on two
articles of one technology is normal ("Redis" names the whole family) and is
allowed.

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

## 6. After an import: refresh the active index

The importer writes documents. It does not touch the search index, because
embedding is expensive and an operator importing three packs in a row should
pay only for changed representations. For an ordinary revision of a current
article, use the incremental refresh rather than building a new generation:

```bash
cd backend
python -m app.jobs.refresh_search_index --dry-run
python -m app.jobs.refresh_search_index --confirm
```

Only the **current** version of each canonical key may answer. The refresh
embeds a document only when its searchable content changed. If an import
**retires** a key, also run the documented reverse-reconciliation procedure in
[`SEARCH_INDEX.md`](SEARCH_INDEX.md) so the prior representation is retired.
Use a full `build_search_index --confirm` when changing the embedding model or
building a generation from scratch, not for one article edit.

The full build follows the fail-closed lifecycle: a new generation is built,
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

## 9. נוהל עריכה: להוסיף, לשנות ולבדוק מאמר

> **מאז 2026-10-16 לא נכתבים מאמרי עיון על טכנולוגיות כלליות** (ראו §0 ו־`knowledge-packs/RETIRED.md`).
> הנוהל שלהלן חל על מסמך שמוסיף **מידע ארגוני ייחודי** בלבד; מסמך שמסביר מהו שירות טכנולוגי כללי לא
> יוחזר. הדוגמאות עם שמות טכנולוגיות הן להמחשת הפורמט.

הסעיף הזה בעברית. הוא הנוהל שמחבר מאמרים עובר, מהקובץ הראשון ועד לתשובה שמצטטת אותו. אין בו
שלב שפונה לאינטרנט; ההכנה על מכונה מחוברת היא עניין של המחבר, והייצור נשאר סגור.

### 9.1 כתיבה

- **עברית מקורית, מונחים באנגלית.** הפרוזה בעברית. שמות מוצרים, פקודות, פרמטרים ומונחים טכניים
  נשארים באנגלית. טקסט של אחרים לא מועתק; מקור נרשם ב-`source_reference` ומסוכם במילים של המחבר.
- **מבנה קבוע.** כותרת ראשית; `## תשובה קצרה בעברית` (פסקה אחת שאפשר לצטט כהגדרה); סעיפי תוכן;
  `## אמירות נפוצות – מתי נכון ומתי לא` לאי־הבנות שכיחות; `## מונחים באנגלית וכינויים`; `## מקורות לבדיקה`.
  שני הסעיפים האחרונים אינם תוכן: משפט מהם לא מוצע כתשובה.
- **משפט שעומד לבד.** התשובה מורכבת ממשפטי המאמר כלשונם. משפט שפותח ב"היא…" או ב"לכן…" מצוטט עם
  המשפט שלפניו, אבל עדיף משפט שאומר מה הוא מדבר עליו. משפט אחד, טענה אחת, עד כ-300 תווים.
  נימוק שלם נכתב כפסקה קצרה (עד חמישה משפטים): בשאלות "למה" ו"איך עובד" התשובה כוללת את כולה.
- **כינויים שמקלידים.** תעתיק עברי ("סנאפשוט"), קיצור או שם ישן יופיעו פעם אחת בפרוזה ובשדה
  `aliases`. בלי זה שאלה בתעתיק לא תיפגש עם המשפט שמסביר את המושג.
- **הפרדה בין ידע כללי לידע ארגוני.** מאמר מסביר איך טכנולוגיה עובדת בכל מקום. מי אחראי עליה אצלנו,
  איך היא מוגדרת וכמה פעילויות היו - לא נכתב במאמר, ולא ייענה ממנו.

### 9.2 אימות לפני ייבוא

```bash
cd backend
python -m app.jobs.knowledge_import ../knowledge-packs/cloud-technologies --dry-run
```

הפלט מציג כמה מסמכים יתווספו (`added`), יוחלפו (`superseded`), יישארו (`unchanged`) או יופסלו
(`retired`). מאמר אחד ששונה צריך להופיע כ-`superseded: 1` ו-`unchanged: <כל השאר>`. אם הרבה מסמכים
מופיעים כמוחלפים - משהו שינה את כולם (כותרת, `topic`, כינוי) ויש לבדוק מה. אותו כינוי שנתבע בידי שתי
טכנולוגיות שונות, שתי סקירות (`overview`) לאותה טכנולוגיה, כינוי ארוך מ-64 תווים או נתיב שיוצא מהתיקייה -
כולם נעצרים כאן, לפני כתיבה.

### 9.3 ייבוא ורענון

```bash
python -m app.jobs.knowledge_import ../knowledge-packs/cloud-technologies --confirm
python -m app.jobs.refresh_search_index --dry-run
python -m app.jobs.refresh_search_index --confirm
```

הרענון מוסיף לאינדקס הפעיל רק מה ששונה. בפלט הצפוי למאמר ששונה: `replaced: 1`, `embedded: 1`,
`skipped_unchanged` = כל השאר, `failed: 0`. `touched` פירושו שינוי שאינו גוף המאמר שלא דרש וקטורים
חדשים. אם `embedded` שווה כמעט ל-`scanned`, הגיבוב חדל לעבוד, ויש לברר למה לפני שממשיכים.

### 9.4 בדיקה שהמאמר עונה ומצוטט

1. **גרסה.** `SELECT canonical_key, version, is_current, left(content_hash, 12) FROM knowledge_documents WHERE canonical_key = '<key>' ORDER BY version;`
   - שורה אחת עם `is_current = true`, והגיבוב החדש.
2. **אינדקס.** `SELECT status, left(document_hash, 12), generation_id FROM search_documents WHERE source_kind = 'general_knowledge' AND source_identity = '<key>';`
   - `status = 'current'` ב-generation הפעיל.
3. **שליפה וציטוט.** שואלים בעוזר שאלה שהמאמר אמור לענות עליה, ובודקים שהמאמר מופיע בכרטיסי המקורות
   ושכל משפט בתשובה מסומן ב-`[S#]` ונמצא בו כלשונו. שאלה בכינוי חדש (תעתיק) נבדקת בנפרד.
4. **מערך הבדיקות.** מוסיפים לשאלה מקרה ב-`backend/tests/ai_eval/dataset/` (ראו
   [`AI_EVALUATION.md`](AI_EVALUATION.md)) ומריצים `python -m app.jobs.ai_evaluate --case <id>`.

### 9.5 איתור מאמר שאינו עדכני

מאמר שיובא ולא נכנס לאינדקס לא מוצג כאילו הוא הספרייה של היום:

- שאלה על טכנולוגיה בשמה מקבלת "המסמך הטכני קיים בספריית הידע, אך עדיין אינו עדכני באינדקס החיפוש
  הפעיל" (`retrieval_unavailable`).
- בשאלה מושגית בלי שם, מאמר כזה פשוט אינו מועמד.
- `python -m app.jobs.refresh_search_index --dry-run` מציג כמה רשומות ממתינות. מספר חיובי אחרי ייבוא
  הוא המצב התקין עד שמריצים `--confirm`; מספר חיובי אחרי רענון הוא תקלה.

### 9.6 החזרת מהדורה פגומה

גרסאות אינן נמחקות, אבל ה"נוכחית" נקבעת לפי הייבוא האחרון. לכן החזרה היא ייבוא קדימה:

1. משחזרים מבקרת הגרסאות (או מהעותק של המהדורה הקודמת) את תיקיית החבילה כפי שהייתה.
2. מעלים את `pack_version` (מספר חדש). גיבוב החבילה כולל אותו: חבילה זהה בכל בייט לייבוא שכבר
   בוצע מזוהה כ"כבר יובא" ואינה משנה דבר, גם כשהמאגר מחזיק היום טקסט אחר.
3. `--dry-run`, ואז `--confirm`: המאמרים הפגומים יופיעו כ-`superseded` וייווצרו להם גרסאות חדשות עם הטקסט הטוב.
4. מרעננים את האינדקס (§9.3).

מאמר שצריך להיעלם מיד, בלי תחליף, נרשם ב-`retired` של המניפסט; עד שיש תחליף התשובה אומרת שאין עליו מסמך.
שינוי מודל הווקטורים או גרסת המסמך באינדקס אינו עניין של מאמר: זה `build_search_index` מלא וחילופי
generation אטומיים, וה-generation הקודם נשמר להחזרה (ראו [`SEARCH_INDEX.md`](SEARCH_INDEX.md)).

---

## Related documents

- [`SEARCH_INDEX.md`](SEARCH_INDEX.md) — the index the documents are published into
- [`AI_ASSISTANT.md`](AI_ASSISTANT.md) — how evidence becomes an answer
- [`../DATABASE_MODEL.md`](../DATABASE_MODEL.md) §4.4 — the two tables and the constraints that carry these invariants
- [`../../knowledge-packs/README.md`](../../knowledge-packs/README.md) — the packs that ship with the repository
