# Search index operations

The search index is a **derived projection**. The ServiceNow mirror and the
Phase 09 WhatsApp projection are authority; nothing here can change them, and
nothing here can make them fail. If the whole index were dropped, every other
part of CloudVision would keep working and one command would rebuild it.

This is not model training. Nothing is learned, nothing is fine-tuned, and no
weights exist. Text is turned into vectors by an embedding model that is used
exactly as given, and those vectors are stored so a query can find similar
text.

---

## 1. What is indexed

| Source | Searchable unit | Fields that become text |
|---|---|---|
| `change_request` | one change | number, short description, description, CloudVision change type |
| `incident` | one incident | number, short description, description, latest comment, latest work note |
| `problem` | one problem | number, short description, description, cause notes |
| `sc_req_item` | one requested item | number, short description, description |
| WhatsApp | one **conversation** from the currently selected Phase 09 projection | the authored message bodies, in order |
| `cmdb_ci_service` + local knowledge | one **service profile** | name, description, owning team, operational status, the customer systems that consume it, and its dependencies in both directions |
| `customers` | one **customer or project** | name, description, and the systems it runs |
| `customer_systems` | one **customer system** | name, description, its customer, and the services it consumes |
| `knowledge_documents` | one **reference document**, current version only | title, topic, technology and body |

**Four source kinds, and the split is the point.** `source_kind` is one of
`servicenow`, `whatsapp`, `company_knowledge` or `general_knowledge`. The first
three describe this deployment. The fourth explains how a technology works
anywhere and says nothing about what this company runs.

That distinction survives all the way to the answer. Retrieval returns both;
`app/services/assistant/evidence.py` orders general reference behind everything
company-sourced before the numbering is assigned, so a page about PostgreSQL
replication cannot arrive as `S1` in an answer about this cloud simply because
it embedded closer. The source card states the origin, so a reader can see
which they are holding. Nothing is dropped - reference material is still
offered, still cited - it is offered second, and company evidence wins wherever
the two disagree about a local fact.

Superseded and retired knowledge documents are **not** indexed. Only the
current version of each `canonical_key` is, which is what makes a rebuild after
a pack import change the corpus rather than accumulate into it.

What is deliberately **not** in the text:

- **`sys_id` and other opaque identifiers.** They mean nothing to a reader or a
  model, and they dilute the vector. They are the record's identity, stored as
  such.
- **State codes, priorities, timestamps, assignment groups.** These are
  metadata. A filter wants an exact match; a vector would match them fuzzily,
  and putting a state label in the text would make every state transition cost
  an embedding call for a record whose description never changed.
- **WhatsApp system events.** "Alice added Bob" is group housekeeping. Indexing
  it would let a search for a service name match a membership notice.
- **Message senders.** Phase 09 deliberately resolves no person; putting a raw
  sender into an embedding would quietly build the identity model that was
  declined.
- **Anything that could be a secret.** No URL with credential material, no
  token, no configuration value.

---

## 2. Freshness: why a re-sync usually costs nothing

**Freshness is not ServiceNow's timestamp alone.** A change document contains
its accepted Phase 07 change type, so its searchable text has more than one
input:

- ServiceNow source facts (`sys_updated_on`)
- the current accepted Phase 07 classification
- the document semantics version
- the embedding generation's compatibility identity

Phase 07 can accept a new classification without `sys_updated_on` moving — a
`--force` run, a backfill, a reclassification after a model swap — and the index
must still notice. It does, by comparing the id of the current accepted
classification row against the one the document was built from. Only
`change_request` has such a derived input; the other three mirrors do not.

Two questions, deliberately kept apart:

| | decides |
|---|---|
| **candidate freshness** | what must be re-**examined** |
| **document hash** | what must be re-**embedded** |

A new label changes the text, so the hash moves and the record is re-embedded
once. A re-run that reaches the same label under a new classifier version moves
the provenance but not the text, so it is **touched** — the revision is
recorded, the vectors stay, and it stops being re-examined. No model call is
made for an identical document.

Correctness does not depend on any hook firing after classification.
Reconciliation discovers it either way, which is the same contract ServiceNow
already has: hooks accelerate convergence, reconciliation guarantees it.


There is no global "last indexed" timestamp anywhere. Freshness is asked per
record:

> Does a successfully indexed representation of this record's **current**
> searchable form exist in this generation?

The rule has two stages, and the split is what makes the index affordable:

```text
source sys_updated_on advanced  ->  rebuild the document, compare hashes
hash actually changed           ->  call the embedding backend
```

ServiceNow advances `sys_updated_on` for reassignments, approvals and state
changes - things nobody would ever search for. Those move the recorded source
version and nothing else. A 30-minute cycle that touched two hundred records
typically shows `touched: 200, embedded: 0`.

Watch two counters. `skipped_unchanged` should be large. `embedded` rising to
match `scanned` means the hash has stopped discriminating and every cycle is
paying for the model.

### Company documents carry an authoritative revision

Added by the Phase 15.5 remediation, after a checkpoint found that a company
document had no version of its own.

It borrowed `cmdb_ci_service.sys_updated_on`, and that timestamp does not move
when somebody writes an internal knowledge profile, renames a customer, links a
system or declares a dependency. Two refresh workers holding different content
therefore compared equal, and the one that finished last won.

`company_search_revisions` holds a counter per document identity, advanced in
the same transaction as the write it describes. Three things follow:

- **A stale worker cannot regress a document.** Publication refuses an incoming
  revision older than the stored one, and refuses an equal revision carrying
  different content.
- **Owed work survives a crash.** The revision is committed with the write, so
  a process dying before its refresh leaves a database that already knows.
  `authoritative revision > indexed revision` is the whole owed condition.
- **A rollback is not silently fresh.** An older generation's documents carry
  the revisions they were built with; the authoritative table has moved past
  them, and reconciliation reads that difference from persisted state rather
  than inferring anything from a status flip.

An out-of-band SQL edit - changing a row without going through the API or the
sync - changes the content without advancing the revision, and publication
refuses it. That shows up as a `superseded` counter and a
`search_document_publication_superseded` log line rather than as silent
staleness. The remedy is to make the change through a supported path.

### Company writes take the source-publication barrier

Every write that can change searchable company knowledge - customers, systems,
usage links, dependency edges, service knowledge - enrols in the same
transaction-scoped barrier that ServiceNow's mirror pages and the WhatsApp
projection take, and that a generation cutover takes exclusively.

Without it, a save could commit between the cutover's final completeness proof
and its activation, and the newly active generation would answer without a fact
that had already been committed. With it there are only two cases, and both are
covered: the write lands before the proof and is seen by it, or it lands after
the activation and is owed to the generation that is now active.

An operator who saves during a cutover may see the save wait, and - if the
cutover runs long - fail with a message saying so. That is the safe direction:
nothing was committed, and pressing save again works.

### A ServiceNow service change reaches its profile

`cmdb_ci_service` is a source table whose document is something else: the
assembled `company_knowledge / cloud_service_profile`. It is deliberately not a
direct ServiceNow RAG document, because a bare catalogue row in retrieval
beside the profile that already describes it is a worse index, not a better one.

So the sync page does two extra things when it writes service rows. Inside the
page transaction it advances the revision of every company document those
services appear in; after the commit it refreshes them. A dead embedding backend
costs freshness and nothing else, because the revision is already committed.

"Every company document those services appear in" is wider than the profile
itself, and each part of it was found the hard way:

- the service's own profile;
- the documents of the customer systems that consume it, which render its name;
- **the profiles of the services on either end of a dependency edge with it** -
  a profile lists what it depends on and what depends on it, by name, so
  renaming a service changes both of its neighbours' text.

The dependency hop stops at one, because a profile names its immediate
neighbours and says nothing about theirs.

### Targeted and full refresh produce the same text

A post-edit refresh rebuilds a handful of documents; a reconciliation pass
rebuilds them all. For one document and one database state the two produce
identical text, and that is a property the code has to maintain rather than one
it gets for free.

It was briefly broken: the dependency-name lookup was built from the subset
being rebuilt, so a targeted refresh could write `Depends on: 9f2c…` where a
full pass wrote `Depends on: Redis`. Both were the same document at the same
revision, so the equal-revision rule refused the correction and whichever
landed first stayed. Migration `0022` advanced every dependency-connected
profile's revision once so the corrected text could be published.

If you ever see a raw identifier where a service name belongs, that is the
signature of this class of bug, and the fix is never to relax the ordering
rule.

### The knowledge corpora are rebuilt, not queried for candidates

Company knowledge and general reference work differently from the mirror, and
deliberately. Every knowledge document is rebuilt on each pass and compared by
hash; there is no candidate query over timestamps.

Two reasons, and the second is the one that matters.

The corpus is small - a service catalogue and a curated library, tens to
hundreds of documents against the mirror's hundreds of thousands - so building
them all is a handful of queries and some string joining. The hash still gates
every embedding call, so an unchanged corpus costs no model time.

More importantly, **a timestamp cannot see the changes that matter most here**.
Removing a service from a system, deleting a customer, retiring a reference
page: each of those deletes a row, so no surviving `updated_at` moves. A
candidate query would report nothing owed while a service profile went on
listing a consumer that no longer exists. Rebuilding notices it, because the
document itself is different.

The reverse pass covers the other half. A knowledge representation whose source
is gone has nothing to rebuild - only something that should stop answering - so
reconciliation retires anything outside the set of identities the loaders
produce right now.

### After a knowledge edit in the UI

Saving in the Phase 15.5 knowledge-management section refreshes only the
documents that edit touched, resolved through the graph: renaming a customer
rebuilds its own document, its systems' documents, and every service profile
that lists one of those systems. It is not a rebuild, and it is not the whole
corpus.

That refresh runs **after** the save has committed, never inside it. An
embedding backend that is down therefore leaves index work owed rather than
rolling back a knowledge profile somebody just wrote. Owed work is exactly what
the pass above finds, so a failed refresh, a killed process and a restarted
machine all resolve the same way - by running a refresh.

The closure includes an edge that is easy to miss: a service's *name* is
rendered in the "uses cloud services" line of every customer system that
consumes it, so renaming a service - in ServiceNow or otherwise - rebuilds
those system documents too. Phase 15.5 shipped without that edge, and a renamed
service went on being listed under its old name until the next full pass.

### מאמרי הידע הכללי: מה נכנס לאינדקס ומה נחשב שינוי

הסעיף הזה בעברית. מאמר `general_knowledge` נבנה כך (`search-general-knowledge-v3`):

- **גוף המאמר כפי שנכתב, תחת כותרת זהות** של שתי שורות, החוזרת בראש *כל* קטע:
  `Reference: <כותרת> | Technology: <טכנולוגיה> | General technical reference, not company-specific`
  ואחריה `Aliases: …` (כינויי הטכנולוגיה, כינויי ההגדרה וכינויי המונחים של המאמר). קטע שנשלף מאמצע
  מאמר נשאר מזוהה כידע כללי ומציין על איזו טכנולוגיה הוא.
- **סעיף `## מקורות לבדיקה` אינו חלק מהמסמך המוטמע.** הוא מקור, לא תוכן: כשהיה מוטמע, הוא היה
  הקטע הקרוב ביותר לכל שאלה שנקבה בשם מוצר, וצוטט בחזרה כתשובה. המקורות נשארים בשורת המסמך
  (`source_title`, `source_reference`) ובכל כרטיס מקור.
- **מפתח התאימות** של ה-generation כולל את ה-backend, המודל, גרסת המודל, רוחב הווקטור,
  `INDEX_DOCUMENT_VERSION` (`search-documents-v3`), `CHUNK_VERSION` (`search-chunk-v2`) ואת חוזה
  השאילתה (`retrieval-e5-instruct-v1`). שינוי באחד מהם הוא generation חדש ובנייה מלאה, לא רענון.
  גרסת המסמך של הידע הכללי נמצאת בתוך הגיבוב של כל מאמר: העלאתה מחליפה את כל המאמרים ברענון הבא,
  בלי generation חדש.

תוצאות של רענון (`refresh_search_index`) למאמרי ידע:

| מונה | משמעות | מה צפוי אחרי עריכת מאמר אחד |
|---|---|---|
| `replaced` | מסמך שהגיבוב שלו השתנה: נבנה מחדש, הוטמע ונכתב במקום הקודם | 1 |
| `touched` | השורה השתנתה בלי שהטקסט המוטמע השתנה; אין קריאה למודל | 0 |
| `skipped_unchanged` | הגיבוב זהה | כל השאר |
| `indexed` | מסמך שלא היה באינדקס הפעיל | 0 (מאמר חדש: 1) |
| `failed` | הטמעה או כתיבה נכשלו; הקוד נשמר בשורה, בלי הודעת ספק | 0 |

**שליפה לא מציגה מאמר שהאינדקס מחזיק בצורה ישנה.** לפני תשובה מכל מאמר נבדק שהרשומה הנוכחית שלו
קיימת, שהאינדקס מחזיק לו מסמך במצב `current` ב-generation הפעיל, ושגיבוב המסמך זהה לזה שהבונה היה
מייצר ממנה עכשיו. שאלה על טכנולוגיה בשמה שנתקלה במאמר כזה נענית "אינו עדכני באינדקס", ושאלה מושגית
בלי שם מדלגת עליו.

---

## 3. Commands

All three are local: PostgreSQL plus the configured embedding backend. None of
them contacts ServiceNow, and none modifies a source row.

### First build

```bash
cd backend
python -m app.jobs.build_search_index --dry-run     # how much work, no embedding
python -m app.jobs.build_search_index --confirm
```

The build fills a new generation, proves it covers every eligible record, and
activates it. Whatever was answering queries before keeps answering throughout -
and keeps answering if the build fails.

Useful variants:

```bash
python -m app.jobs.build_search_index --confirm --no-activate
python -m app.jobs.build_search_index --activate 7
python -m app.jobs.build_search_index --rollback
```

### Incremental refresh

```bash
python -m app.jobs.refresh_search_index --dry-run
python -m app.jobs.refresh_search_index --confirm
```

The cheap, frequent path. Finds records with no proven current representation,
rebuilds their documents, embeds only the ones whose hash moved. It never
removes anything.

### Reconciliation

```bash
python -m app.jobs.reconcile_search_index --status
python -m app.jobs.reconcile_search_index --dry-run
python -m app.jobs.reconcile_search_index --confirm
```

The correctness backstop, and the only command that can *retire* a
representation. Run it on a schedule - daily is ample - and after any WhatsApp
import.

Exit codes are documented in each command's `--help` and module docstring.
Two are worth knowing before you write a scheduler around them:

| Exit | Meaning |
|---|---|
| `4` | another run holds the lock — nothing was written |
| `5` | the pass ran and committed, but some records are still unindexed |

`5` is not a failure and not a success. Everything that succeeded is committed,
the failed records keep their retryable state, and the ServiceNow mirror was
never in question — it committed long before any indexing began. It means the
next run still has work to do, and it exists because a scheduler that only sees
the exit code would otherwise read a steadily worsening index as healthy.

A dry run that reports outstanding work exits `0`. It was asked what is owed,
and owed work is the answer, not a fault.

---

## 4. Generations

A generation is one compatible vector space: backend, model, model version,
dimension and document framework version. Two generations sharing that identity
hold comparable vectors; two that differ in any part do not, and a similarity
score computed across them is a plausible number that means nothing.

```text
building    filling up; never retrievable
complete    proven to cover every eligible record
active      the one generation retrieval reads
superseded  kept, so a bad activation can be undone
failed      abandoned, and never once active
```

**Completeness is proven, not counted.** It would be easier to count indexed
documents, count source rows and activate when the two match - and it would be
wrong, because the two counts are taken at different moments and the database
commits in between. Instead coverage is proven with an anti-join evaluated in a
single snapshot: *is there an eligible source record with no current
representation?*

**Eligibility is identity, never a timestamp window.** An earlier version of
this phase froze a "boundary" as each table's maximum `sys_updated_on` and
filtered both the enumeration and the proof by it. That reads like a frozen
slice and is not one — the sync moves that column continuously. A record present
when the boundary was captured and updated during the build rose above it,
disappearing from the enumeration and from the proof in the same stroke, so the
generation activated holding nothing for that record and the anti-join agreed it
was complete. A boundary a record can fall out of proves nothing.

What survives an update is a row's identity, so coverage is defined over
identities: every mirrored row must have a current representation. The
timestamps are still recorded on the generation, as **provenance** — what the
mirror looked like when the build began — not as a filter.

A record *inserted* during a build is genuinely missing, so the build repairs
and re-proves in a bounded loop (`MAX_COMPLETENESS_PASSES`) rather than failing
a race it can win. Each round only covers what appeared during the previous one,
so it settles almost immediately; if it has not settled after a few rounds,
something is wrong that repetition will not fix — an embedding backend that is
down, most often — and the generation fails with the previous one still
answering.

WhatsApp keeps a real frozen boundary, because the selected import id is
immutable: a different import is a different projection, not a newer version of
this one.

**Conversations with no key are reported, not fatal.** A Phase 09 group written
without a `conversation_key` has no identity to index under, so enumeration
skips it. Counting it as missing would mean one malformed legacy row made every
future build fail with nothing able to repair it. It is surfaced as
`unrepresentable` in the build report instead — a conversation that silently
cannot be searched is worth an operator's attention, and worth fixing in
Phase 09 where the group is written.

### Manual activation and rollback are cutovers, not status flips

Both `--activate ID` and `--rollback` run the full protocol above — catch up,
prove, activate, prove again — and both need the embedding backend, because
catching up means embedding.

That is not ceremony. A generation whose status says `complete` was complete
*when it was built*, and every ServiceNow commit since has made that a little
less true. A `superseded` generation is worse: it receives no incremental work
at all — that is what superseded means — so by the time anyone wants it back it
is behind by everything that happened since. Promoting either on the strength of
its status would put a stale index in front of users with a success message
attached.

Rollback only ever moves to a generation with the same compatibility key, and
refuses outright when the configured backend cannot produce comparable vectors:
catching it up would file this backend's vectors beside another's, and a
similarity score across two embedding spaces is a plausible number that means
nothing. A refusal leaves the current generation active and untouched.

A requested activation or rollback that did not happen exits non-zero. Exit `0`
would tell a deployment script the cutover succeeded while retrieval still
answers from the previous generation.

---

## 5. When something is wrong

### Search returns nothing

```bash
python -m app.jobs.reconcile_search_index --status
```

`"queryable": false` means no generation is active. That is a normal state on a
fresh deployment - run the first build. Every other part of CloudVision works
without one.

### "the configured embedding backend does not match the active generation"

The embedding model, its version, or the document framework version changed.
Incremental work into that generation is refused on purpose: writing new vectors
into a space they cannot be compared in would corrupt every future score.

A full rebuild is the only way forward:

```bash
python -m app.jobs.build_search_index --confirm
```

### Records are stuck failed

```bash
python -m app.jobs.reconcile_search_index --status
```

`failed_documents` lists identities and a reason code - never source text, which
is customer content and would tell you nothing ServiceNow cannot.

| Reason code | Meaning |
|---|---|
| `embedding_backend_error` | The backend was unreachable or answered unusably. Usually transient; the next run retries. |
| `embedding_contract_error` | The backend answered in a shape that must not be persisted - wrong count, wrong width, mixed widths, wrong model, non-finite values. Not an outage: check whether the backend was upgraded under a running generation. |
| `persistence_error` | The database refused the write. |

A failed record stays visible and is retried by every later run. A record that
already had a good representation keeps serving it and keeps being retried; a
failure never advances the recorded source version, which is what stops a record
going permanently missing.

### The index seems to be growing forever

Run reconciliation. Forward passes only ever *add*; only reconciliation retires
representations that are no longer eligible - a superseded WhatsApp projection,
most often. `retired` rising while nothing else changes is that working, not a
problem.

---

## 6. Concurrency

Five PostgreSQL advisory locks. Four belong to the search index, deliberately
distinct so a long rebuild does not block the 30-minute refresh; the fifth is
shared with the phases that publish authoritative data:

```text
cloudvision:source:publication               <- the source-publication barrier
cloudvision:search:incremental_refresh
cloudvision:search:reconciliation
cloudvision:search:generation_rebuild
cloudvision:search:generation_activation     <- the writer barrier
```

### The global lock order

One order, everywhere, no exceptions:

```text
source publication  ->  search writer barrier  ->  row locks
```

The cutover is the only caller that holds two of these, and it takes them in
that order. Authoritative publishers take the source barrier and then row locks,
and never the search writer barrier while holding it — their index hooks run
*after* the commit that released it. Search publishers take the writer barrier
and then row locks, and never the source barrier at all. No cycle can form,
because nothing acquires the source barrier while holding either of the others.

If you add a caller, put it in that order or take only a prefix of it.

The first three are plain mutexes: non-blocking, so a second run reports and
stops rather than queueing, and released when their session ends, so a killed
process cannot block indexing permanently.

### The source-publication barrier

The one lock this document shares with Phase 05 and Phase 09.

| Mode | Who takes it | Scope |
|---|---|---|
| **shared** | the ServiceNow sync page, the initial import, the WhatsApp projection replacement | **transaction**-scoped: taken before the first authoritative write, released by the commit |
| **exclusive** | the generation cutover, around its final catch-up, proof and activation | session-scoped, on its own connection |

The invariant it buys:

> every authoritative commit either happens-before the activation, and is
> therefore visible to the cutover's final proof, or happens-after it, and is
> therefore discoverable as work owed to the generation that is now active.

There is no third case. The earlier design relied on the post-activation proof
alone, which meant relying on the post-commit index hook for anything that
landed after the proof's snapshot — and that hook is best effort by design.
Phase 05 swallows every indexing failure so the mirror never depends on an
embedding backend, a process can die between the commit and the hook, and Phase
09 has no hook at all.

Being transaction-scoped on the publisher side is what makes "held" mean exactly
"this commit has not landed yet": no release call to forget, and a crashed
process releases it too.

Unlike the search locks, this one **blocks** rather than polling. A ServiceNow
cycle publishes pages back to back, and non-blocking attempts never queue, so an
exclusive waiter could starve indefinitely behind that stream. The blocking
forms queue in the lock manager, and `lock_timeout` keeps the wait bounded — a
publisher that times out aborts its transaction, which is the safe direction:
nothing is committed, and the next cycle re-reads the same records from the
source of truth.

It is never held across a model call. The classification and indexing hooks run
after the commit that releases it, which is what keeps an authoritative
ServiceNow commit from ever waiting on an embedding backend.

### The writer barrier

The last one is not a mutex. It has two modes on one key, and the asymmetry is
the point:

| Mode | Who takes it | Effect |
|---|---|---|
| **shared** | every publisher — incremental refresh, the post-sync hook, retries, metadata touches | holders do not block each other, so indexing runs at full speed |
| **exclusive** | reverse retirement, and the cutover | waits for publishers in flight and keeps new ones out |

Publishers hold it only for the publication *transaction*, never across an
embedding call — a barrier held over a model call would let one slow backend
stall every cutover in the deployment.

**The ordering rule is: take the barrier, then touch rows.** A holder that took
row locks first and then queued for the barrier could deadlock against one doing
the reverse. Nothing does that today, and nothing should start.

### Why retirement needs it

Reverse reconciliation is one of only two operations that can *remove* a
representation. An earlier version selected orphan ids in one statement and
retired them in another, and the world moves between two statements: a sync can
re-insert the mirror row and a publisher can put a current representation back,
and the retirement — still holding authorisation from the earlier snapshot —
would delete it. Two independent defences now apply:

- every retirement carries its **own eligibility predicate**, evaluated by the
  `UPDATE` itself, so a record that came back is simply not selected; and
- retirement holds the barrier **exclusively**, so publishers cannot interleave.

Either alone is sufficient. Both are in place because each is cheap and they
fail in different ways.

### The cutover

A generation going live is the other operation that needs the field to itself.
The whole handoff runs under the exclusive barrier:

```text
1. final catch-up and proof   (no publisher can interleave)
2. mark complete
3. activate
4. prove again and repair     (now that the new generation is the active one)
5. release
```

Step 4 is what closes the window, and it closes it for *every* commit rather
than a lucky subset. Take any ServiceNow commit C: either C is visible to the
proof in step 4, in which case it is repaired before the barrier is released —
or it is not, which means C committed after that snapshot and therefore after
activation, so the post-sync hook resolves the new generation and indexes it
there. There is no third case, and neither leaves work for a later
reconciliation.

If step 4 cannot converge, the activation is **undone**: the previous generation
is restored, or — on a first build, where there is nothing to fall back to — the
generation is marked failed and nothing is active. An index that knowingly
misses records is worse than the older one it replaced.

The steps before the barrier (the full build and its unbounded catch-up) are
where the expensive embedding happens, so the exclusive window stays short —
normally a proof over zero outstanding records.

The database constraints — the partial unique index on `status = 'active'`, the
source-identity constraint, the version-ordered publication predicate — remain
the final correctness layer. The locks turn a lost race into a clean answer;
they are not what makes it safe.

### Retrieval is cutover-safe

A search is three steps, and the shape matters:

```text
1. resolve the active generation in a short session, and close it
2. embed the query with no database transaction open
3. open a new session, confirm the same generation is still active, search
```

Step 3 is not a formality. A cutover can land while the query is being
embedded, and the vector produced belongs to the generation resolved in step 1.
Searching a newly active generation with it compares against whichever space won
the race — a ranked list that looks entirely normal and means nothing. A cutover
therefore causes a retry, bounded by `MAX_RESOLUTION_ATTEMPTS`, so a deployment
cutting over continuously fails visibly instead of spinning.

### Read transactions and embedding never overlap

Every source read — the candidate enumeration, the document load, and the
generation resolution behind a query — happens in its own short session that is
closed before the embedding backend is called.
Nothing holds a transaction open across a model call, which is the same rule
that keeps an embedding outage from rolling back a ServiceNow commit, applied to
connection lifetime rather than to failure isolation.

Reconciliation therefore owns its sessions rather than borrowing one from the
caller. A caller-supplied session would have to survive the whole pass, and that
is precisely how a read ends up idle in transaction for the length of a rebuild
— pinning a connection and holding back vacuum.

The queries are bounded as well as the sessions. Candidates are read
`page_size` at a time by **keyset pagination**, never by materialising the
backlog and slicing it in Python, so memory is O(page) rather than O(backlog):

| Source | Ordering key | Why |
|---|---|---|
| ServiceNow mirrors | `sys_id` | unique within the table, never updated, already the primary key |
| WhatsApp projection | `conversation_groups.id` | monotonic within one selected import |

**The cursor advances over rows read, never over documents produced.** A source
row can be read and legitimately yield nothing — a Phase 09 group with no
conversation key is skipped — and a cursor derived from the surviving documents
would have nothing to advance past, so the walk would stall on that page or stop
early and silently skip everything after it.

A record that still owes work when its page is done is not retried inside the
same pass; it stays a candidate and the next pass takes it. A pass that re-read
its own failures would spin on one permanently broken record instead of making
progress on the rest. Records inserted behind the cursor mid-pass are found by
the next pass, and by the cutover's catch-up loop, which re-proves until the
candidate query comes back empty.

---

### The boundary a cutover finalises against

Not the one the build started with. A build takes as long as it takes, and
Phase 09 replaces its projection wholesale, so the projection that existed when
a build began may be gone by the time it finishes.

The cutover therefore **recaptures the current boundary while holding the
exclusive source-publication barrier**, and proves against that. If the
projection moved, it releases the barriers, converges on the new one — forward
indexing *and* reverse retirement, because a replacement that only adds leaves
the generation holding two projections at once — and tries again, bounded. The
long convergence never happens under the barriers, so authoritative publishers
are not blocked behind an embedding run.

A generation that cannot settle on a stable boundary is **not activated**. The
previous generation keeps answering.

`source_boundary` on the generation row records what it was finalised against,
which is not necessarily what it was created with.

### Which generation a writer may write

Every write into a generation carries a capability, and the repository turns it
into a SQL predicate on `search_index_generations.status`:

| Capability | May write | Who holds it | Lifetime |
|---|---|---|---|
| ordinary | `active` | the post-sync hook, incremental refresh, forward reconciliation | permanent |
| build | `building` | a build filling its own generation, which nothing reads yet | permanent |
| preparing | `building`, `complete`, `superseded` — never `active` | a cutover catching a candidate up outside the barriers | the `preparing()` block |
| cutover | `building`, `complete`, `active`, `superseded` | a cutover holding both barriers | the `guard()` block |

The last two are **not constants**. They are issued by a `CutoverCoordinator`
and stop working when their block exits — using one afterwards raises rather
than silently doing nothing.

A capability is an opaque token and a mode; it holds no lifetime state, so
there is nothing on it to reopen and copies of it expire with the original. It
cannot be serialised. A cutover capability is issued only **against proof** that
the exclusive activation lock is genuinely held, so obtaining one means having
acquired the barrier. The order is fixed: acquire both barriers, issue, work,
revoke, release — nothing is issued if acquisition fails, and revocation happens
before release even when the block raises.

Every write re-checks the capability through the registry, so one that expires
between planning and publication fails the publication.

Every operation that can change which generation is active — a build that
activates, a promotion, a rollback — requires a real coordinator, and therefore
a real engine. There is no configuration in which those run without the
barriers.

The distinction that matters: a worker resolves a generation, spends real time
embedding, and arrives to write. If a cutover happened in between, an ordinary
write must be **refused** — publishing into a superseded generation files the
work where no query reads it while the record stays missing from the generation
that is answering. Nothing is lost: the freshness rule asks which records lack a
current representation, so the now-active generation still owes exactly that
work and the next pass does it there.

The wide capability exists because rollback needs it. A superseded generation
receives no ordinary work — that is what superseded means — so by the time
anyone wants it back it is missing everything that happened since, and putting
it back untouched would answer today's questions with last week's index. It is
therefore caught up first, under the exclusive barrier that makes doing so safe.

Because the check is a predicate inside the writing statement rather than a
status read before it, there is no window between deciding and writing.

### Retrieval and the active generation

A query resolves the active generation, closes that session, embeds with no
transaction open, then runs **one statement** that re-proves the generation and
searches it together. One statement is one snapshot, which is the point: a
separate confirmation followed by a separate search leaves a window for a
cutover to commit between them, and the search would then return an entirely
normal looking ranked list from a generation that had stopped answering
queries.

If the generation changed, the query re-resolves and re-embeds, bounded — under
continuous churn it raises rather than looping, and never returns an empty list,
which would be indistinguishable from a genuinely empty index. An active
generation with no close matches is a different answer and stays distinct from
it.

---

## 7. Failure isolation

Indexing runs **outside** the ServiceNow source transaction, always. A page of
mirror rows is committed first; only then are its records handed to the index.
None of the following can roll back a ServiceNow commit, move a sync watermark
backwards, or fail a sync cycle:

- document construction failure
- embedding backend outage
- an invalid embedding response
- pgvector persistence failure
- index publication failure
- reconciliation failure

The post-sync hook is an optimisation and nothing depends on it. If it is
disabled, if the process dies before it runs, or if the backend is down for a
week, reconciliation finds exactly the same records - because it asks the index
what it is missing rather than remembering what happened recently.

---

## 8. Configuration

```bash
EMBEDDING_BACKEND=disabled            # default; search is simply off
EMBEDDING_MODEL=                      # identifier recorded as provenance
EMBEDDING_BASE_URL=                   # held to the same host policy as the LLM gateway
EMBEDDING_DIMENSION=                  # only when a deployment already knows it
```

`deterministic-fake` is a local, non-semantic backend used by the test suite. It
produces reproducible vectors from a hash and contacts nothing. It proves
plumbing and lifecycle; **no claim about retrieval quality may be made from it.**

`EMBEDDING_BASE_URL` is validated at start-up under the same deployment-profile
and internal-host policy as `AI_LLM_BASE_URL`. Embedding inputs are the
searchable text of real changes, incidents and conversations - the same
operational content the classifier sends, in larger volume - so there is no
reading under which it deserves a weaker rule.

---

## 9. Phase 25: the real embedding backend

The company target is `Multilingual-e5-Large-Instruct`, deployed locally and
reached over HTTP. Phase 10 ships the contract, the validation and the whole
lifecycle around it; the HTTP client itself is Phase 25's, deliberately not
written speculatively against a service nobody can call yet.

When it arrives:

1. Configure `EMBEDDING_BACKEND`, `EMBEDDING_MODEL` and `EMBEDDING_BASE_URL`.
2. Let the dimension come from the backend. Do not guess it.
3. Run a full build. The new compatibility key means a new generation; the
   existing one keeps answering until the new one is proven.
4. Evaluate a dimension-specific ANN index once the real width is known.

---

## Related documents

- `docs/DATABASE_MODEL.md` §4.2 - the schema and the constraints that carry the invariants
- `docs/PROJECT_SPEC.md` §7.4 - source authority versus derived projections
- `docs/operations/SERVICENOW_INCREMENTAL_SYNC.md` - the cycle this hooks into
- `docs/operations/WHATSAPP_CORRELATION.md` - the projection the conversations come from
- `docs/operations/OFFLINE_KNOWLEDGE.md` - where the general-knowledge documents come from, and how to import them
