# Runbook: turning the AI assistant on

The AI page answers from CloudVision's own data or it says it cannot. This
document is about the second half of that sentence: what has to be configured
before it can answer, and how to read the page when it says it cannot.

```bash
curl http://localhost:8000/api/ai/readiness   # what is missing, by component
```

---

## 1. The two capabilities, and why they are separate

| | What it does | Configured by |
|---|---|---|
| **LLM gateway** | phrases the answer from retrieved evidence | `AI_ASSISTANT_*` / `AI_CLASSIFIER_*`, falling back to `AI_LLM_*` |
| **Embedding backend** | turns text into vectors, so records can be found at all | `EMBEDDING_*` |

Separate transports, separate credentials, separate lifecycles. In the intended
company deployment the LLMs are reached through an internal LiteLLM service
while the embedding model is deployed locally, and forcing the second through
the first because the first exists would couple two things that have no reason
to move together.

They also fail independently, and the page says which:

- no gateway → structured questions still answer from PostgreSQL; nothing is
  phrased
- no embedding backend → nothing is retrieved; a counted answer is still exact
- neither → the assistant says so, and every dashboard is unaffected

## 2. Readiness, and the reason codes

`GET /api/ai/readiness` answers from configuration and one table. **It contacts
nothing** — no gateway call, no embedding request — so it is safe to poll and
can never be slower than the outage it is reporting. It returns `200` even when
nothing is ready: "not configured" is a true answer, and a 503 would make a
deployment with search deliberately switched off look broken to every uptime
check pointed at it.

| Reason code | What it means | What to do |
|---|---|---|
| `llm_not_configured` | the assistant has no endpoint — neither `AI_ASSISTANT_BASE_URL` nor `AI_LLM_BASE_URL` | set one of them |
| `assistant_model_not_configured` | endpoint set, `AI_ASSISTANT_MODEL` empty | set the model alias |
| `embedding_not_configured` | `EMBEDDING_BACKEND=disabled` | choose a backend |
| `embedding_backend_not_production_ready` | `deterministic-fake` is selected | switch to a real model, then rebuild the index |
| `embedding_backend_misconfigured` | e.g. `openai-compatible` with no URL or no model | complete the `EMBEDDING_*` settings |
| `rag_index_unavailable` | no active generation | build the index |
| `rag_index_incompatible` | the index was built by a different backend/model/width | rebuild the index |
| `database_unavailable` | PostgreSQL is unreachable | the index question is unanswerable until it is back |

A component can be `ready`, `degraded`, `not_configured` or `unavailable`.
`degraded` exists for the one case that would otherwise have to be called ready:
something that works and whose output is not fit for the purpose.

**No endpoint and no credential appears in that response**, in any form. The API
is unauthenticated, so what a diagnostic may say is deliberately narrower than
what it knows.

## 3. `deterministic-fake` is not a search engine

It hashes text into a vector. The same text always yields the same vector, which
is exactly what is needed to prove the index carries the right rows to the right
places — and it says nothing whatsoever about relevance. It cannot rank "restart
the broker" above "renew the certificate", so a corpus built with it returns
top-k rows in an order no reader would call meaningful.

It is the right backend for tests and the wrong one for a demo. Readiness reports
it as `degraded` rather than `ready` for that reason.

## 4. Configuring a real embedding backend

`EMBEDDING_BACKEND=openai-compatible` calls `POST <base>/v1/embeddings` with
`{"model": ..., "input": [...]}` — the body LiteLLM, vLLM, Ollama and
text-embeddings-inference all accept.

```dotenv
EMBEDDING_BACKEND=openai-compatible
EMBEDDING_BASE_URL=<the embedding service>
EMBEDDING_MODEL=<the model to embed with>
EMBEDDING_API_KEY=<only if the service requires one>
```

Optional: `EMBEDDING_DIMENSION`, `EMBEDDING_BATCH_SIZE`,
`EMBEDDING_TIMEOUT_SECONDS`.

**The width is discovered, not configured.** On first use the backend embeds one
short probe string to learn how wide the vectors are and what model answered.
`EMBEDDING_DIMENSION`, if set, is a *cross-check*: a value that disagrees with
the service fails loudly rather than being preferred, because the pgvector column
accepts any width and a wrong one would silently define a vector space nothing
else is comparable to.

The endpoint is held to the same host policy as the gateway — see
[`../architecture/AI_DEPLOYMENT_PROFILES.md`](../architecture/AI_DEPLOYMENT_PROFILES.md).
Embedding inputs are the searchable text of real changes and incidents, so an
endpoint that may not receive a classification prompt may not receive them
either.

## 5. Changing the backend means rebuilding the index

A generation records the backend, the model, the model version, the vector
width, the document convention and the chunking rule, together as one
compatibility key. Retrieval re-proves that key in the same statement as the
search, and **refuses** when it does not match: a similarity score computed
between two embedding spaces is a plausible number with nothing behind it.

So switching from `deterministic-fake` to a real model does not degrade search
quality — it stops search, visibly, with `rag_index_incompatible`. Rebuild:

```bash
cd backend
python -m app.jobs.build_search_index --confirm
```

The build writes into a **new** generation and activates it atomically, so the
old one keeps answering until the new one is complete. See
[`SEARCH_INDEX.md`](SEARCH_INDEX.md) for the full lifecycle, the reconciliation
pass and the rollback candidate.

## 6. Configuring the gateway

Two roles, and they may be two gateways. The assistant is interactive and
latency-bound; the classifier runs inside a synchronisation page and is
throughput-bound, and a local deployment routinely serves them from different
processes.

```dotenv
AI_LLM_GATEWAY_TYPE=litellm

AI_ASSISTANT_BASE_URL=<the gateway that phrases answers>
AI_ASSISTANT_MODEL=<its model>
AI_ASSISTANT_API_KEY=<only if it requires one>

AI_CLASSIFIER_BASE_URL=<the gateway that classifies changes>
AI_CLASSIFIER_MODEL=<its model>
AI_CLASSIFIER_API_KEY=<only if it requires one>
```

`AI_LLM_BASE_URL` and `AI_LLM_API_KEY` remain as the shared fallback, for a
deployment where the two really are one gateway. A per-capability endpoint
always wins.

**A key is resolved beside its URL, never independently.** A role that names its
own endpoint and no key of its own sends *no* credential rather than the shared
gateway's — sending one service's key to another is worse than sending none, and
it fails as a 401 rather than as a missing header, which is much harder to read.

One being configured says nothing about the other: readiness reports the
assistant's, and the classifier simply does not run without its own.

Every configured endpoint faces the same host policy, and the error names the
variable to fix rather than the shared one.

Under `DEPLOYMENT_PROFILE=development`, a loopback endpoint needs no further
consent. An external one needs `AI_ALLOW_EXTERNAL_DEV=true` — setting a URL is
never consent by itself. It needs nothing else: `AI_DATA_POLICY` used to be
required to say `synthetic_only` here, and Phase 15.1 removed that, because it
made a statement about the *data* into a startup-time permission for an
*endpoint*. Under `company`, the endpoint must be https and its host must
appear in `AI_INTERNAL_HOST_ALLOWLIST`; there is no allow-all fallback.

## 6a. Content policy does not gate the AI runtime

CloudVision briefly refused to classify a development deployment's records
unless it declared them invented and pointed at loopback. **Phase 15.1 removed
that**, for two reasons.

It blocked a correctly configured runtime over what its records were said to
contain - a model, an endpoint and a corpus, with a flag about the corpus
standing between them. And it bound exactly one of three capabilities: the
assistant already sent the same `short_description` and `description` to the
same service as retrieved evidence, and the embedding backend sent the entire
corpus, neither of them checked. A rule one path enforces and two ignore is not
a boundary.

What decides whether a capability runs is now only this: **is an endpoint
configured, and is a model named**. Which content may go where is settled when
the endpoint is chosen, not re-litigated per record at runtime.

`AI_DATA_POLICY` and `AI_DEVELOPMENT_DATA_IS_SYNTHETIC` remain as
**declarations**. They record what a deployment believes it holds, they appear
in the startup summary, and they gate nothing. Existing `.env` files keep
loading unchanged.

What did **not** change:

- an external endpoint still needs `AI_ALLOW_EXTERNAL_DEV=true`. A URL is not
  an intention, and that is this flag's remaining purpose - it guards against
  an accidental endpoint, never against content;
- company mode still requires https and an allowlisted host;
- credentials still may not ride in a URL;
- an empty `*_API_KEY=` still means no key, not an empty one.

## 6b. Every Change has a category

The ChangeForge cutover writes `תחזוקה` into `db_change_type` the moment a
Change becomes eligible, with a current classification row whose status is
`pending_default`. That default is load-bearing - a NULL column cannot express
"eligible but not yet classified".

**Phase 15.1 made it the effective category.** An activity nothing has
classified reads as `תחזוקה`, and so does one whose every attempt was
rejected. There is no `לא סווג` bucket on any surface: an operator asking which
activities are maintenance wants a usable number for every team, and a bucket
meaning "we do not know" is not one they can act on.

One expression, `effective_change_type()`, answers for all three surfaces - the
type dashboard, the assistant's structured filters and groupings, and the
Change search document - so a count, a breakdown and a semantic search of the
same word describe the same population. Before this, each decided separately
and they could disagree.

**Provenance is untouched.** `change_classifications` still records whether a
given `תחזוקה` was a model's conclusion or a default;
`has_pending_default_classification()` reads exactly that. Nothing rewrites
history to make the effective value true. The product now asks "what category
is this activity", and provenance answers the different question of "did a
model say so".

## 7. What the assistant will and will not say

The answer comes from retrieved CloudVision evidence, and the prompt is short
because the constraints that matter are enforced in code afterwards:

- the model may cite only evidence the backend supplied — an id it invents is
  dropped, because a citation the backend did not supply is not a weaker source,
  it is not a source;
- a computed number is quoted, never recomputed;
- a reply that does not parse is **not shown**, and is reported as
  `invalid_model_response` rather than displayed as prose;
- an empty evidence package is answered with "CloudVision has nothing that
  answers this", not with general knowledge.

Six statuses distinguish the ways a turn can end without a grounded answer.
`no_evidence` (searched, matched nothing) and `retrieval_unavailable` (could not
search at all) are deliberately different: telling someone their data is empty
when the index was never built is a false statement about their data.

## 7a. General technology versus this company's service

The question `מהו שירות Redis?` asks for an explanation. The assistant now
recognises definition wording before trying to resolve a ServiceNow service.
It restricts retrieval to current imported `general_knowledge` documents with
an exact technology/title identity, then verifies their representation in the
active search generation. A nearby vector result for another technology is
never a substitute for an absent Redis article. `מה מספר השירות Redis בקטלוג?`,
`מי הצוות שאחראי על Redis?`, and operational counts instead require the company
catalogue or structured mirror. A missing service filter is never discarded to
answer about all records. A combined question receives separate general and
company parts, with separate source cards. For simple definitions an article
may contain an editor-approved `## תשובה קצרה בעברית` section. After exact
identity and active-index freshness are proven, the assistant presents that
short answer verbatim with the article citation instead of asking a model to
rewrite it. This is optional, technology-neutral editorial metadata; other
questions still use the evidence-backed generation path.

A bare definition such as `מהו שירות Redis?` may include a short, separately
labelled catalogue note, but it does not trigger four unsolicited 90-day record
queries. An explicit company-use clause can request that operational footprint;
an explicit records clause is answered on its own requested table and window.

An article present on disk but absent from `knowledge_documents` gives a
missing-import answer. An imported article missing from the active generation
gives an index-out-of-date answer. An embedding/gateway outage has its own
status. None of these means Redis is absent from this company's environment.
General reference cards are labelled `ידע כללי`; company facts are labelled
`ServiceNow` or `ידע ארגוני`. A technology explanation cannot establish a
company owner, configuration, dependency, customer or current state. The model
is asked to phrase only the retrieved general evidence; code refuses a
company-sounding claim from a general-only answer.

Editorial standard for the offline technology pack: provide a short,
source-backed answer in `## תשובה קצרה בעברית` when a reliably worded direct
definition is available; state what the technology is; describe concrete uses and configuration-dependent
trade-offs; include operator checks without inventing a local runbook; cite
current primary documentation in the article and manifest; bump the pack
version for a changed article; import and incrementally refresh the index.
Review other articles to this standard individually, not by bulk-generating
thin pages.

Repeatable evaluation questions (record route, evidence scope, answer status,
and whether citations support each company claim):

| Question class | Example | Expected authority |
|---|---|---|
| Definition | `מהו שירות Redis?`, `What is Kafka?`, `מה זה PostgreSQL?` | Exact current general article; no catalogue-miss answer |
| Use/limitation | `למה משתמשים ב-Redis?`, `מה מגבלות Kafka?` | General article, with conditional limits |
| Company identity | `האם יש אצלנו שירות Redis?`, `מי הצוות שלו?` | ServiceNow catalogue; clarification only for actual ambiguity |
| Company deployment | `איך אנחנו משתמשים ב-Redis?` | Authored company profile or explicit absence of verified details |
| Operational | `כמה טיקטים היו בשירות Redis השבוע?` | Resolved company identity and structured Incident/time query |
| Combined | `מה זה Redis ואיך אנחנו משתמשים בו?` | General article plus separately attributed company evidence |
| Missing reference | `מהו שירות מוצר-לא-מיובא?` | Missing-import status; no nearest-neighbour substitution |
| Index/gateway failure | Definition with stale generation or unavailable backend | Distinct unavailable status; no fabricated explanation |

Dashboard terminology is authoritative for user wording: `טיקטים` are
Incidents, and `תקלות` (also `בעיות`) are Problems. Both planner and source
cards use this mapping; a numerically correct count from the wrong table is a
wrong answer. Re-run the evaluation after changing terminology, service aliases,
articles, embeddings or the model. Do not interpret a passing deterministic
embedding test as a relevance benchmark for the deployed E5 model.

## 8. AI is never a dependency of anything else

| If this fails | Then | And this still works |
|---|---|---|
| the gateway | the assistant cannot phrase answers | ServiceNow synchronisation, every dashboard |
| the embedding service | retrieval reports `embedding_backend_unavailable` | structured answers, every dashboard |
| the classifier's model | `db_change_type` stays as it was | the Change row is still mirrored, the watermark still advances |

Classification runs **after** the synchronisation page has committed, in its own
transaction, and every failure is logged and swallowed. A model that has been
down for a week costs a column of NULLs. It never costs a stalled watermark.

## 9. The classifier is not the assistant

Separate model alias, separate code path, separate contract. Its input is
`short_description` and `description` and nothing else, and its output is one of
seven Hebrew categories. See
[`CHANGE_TYPE_CLASSIFICATION.md`](CHANGE_TYPE_CLASSIFICATION.md).

Worth knowing when reading a Change dashboard: a Change can carry
`db_change_type` without any model having run. The ChangeForge cutover writes a
`pending_default` classification so that "eligible but not yet classified" is
distinguishable from "never activated", and that default is `תחזוקה`. Since
Phase 15.1 that value is shown as the activity's category rather than hidden -
see §6b - so a chart where every team is entirely `תחזוקה` may be reporting a
corpus nobody has classified yet. The distinction is in
`change_classifications`, not in the chart. Running the classifier fills it in:

```bash
cd backend
python -m app.jobs.classify_changes --dry-run
python -m app.jobs.classify_changes --confirm
```

## 10. Troubleshooting

**The page says the assistant cannot answer.** Read
`/api/ai/readiness`. Every reason code above names a condition and a variable.

**Readiness says everything is ready and questions still fail.** Readiness
contacts nothing, deliberately — it reports what is *configured*, and a gateway
that answered a probe a second ago can still fail the next request. A live
failure comes back as `gateway_unavailable` on the turn itself.

**Search returns odd results with a real model.** Check that the active
generation was built by the model now configured: readiness reports
`rag_index_incompatible` when it was not, and there is no path by which two
spaces get compared silently.

**Nothing is retrieved for a question that clearly has records.** Retrieval
applies the question's constraints — team, state, window — against the mirror
before ranking. A question that carried a filter matching nothing retrieves
nothing, which is a correct empty result rather than a search failure.

---

## 11. איך נבנית תשובה

הסעיף הזה בעברית, כי הוא מתאר את מה שהמשתמש רואה. הסעיפים שלמעלה נשארו כפי שהיו.

המתכנן (`planner.py`) קובע בקוד, בלי מודל, לאיזה מסלול שייכת השאלה, ומי הסמכות לתשובה.
אותה שאלה מקבלת תמיד את אותו מסלול.

| סוג השאלה | דוגמה | מסלול | הסמכות לתשובה |
|---|---|---|---|
| ספירה, רשימה, חלוקה לפי סטטוס, ממוצע | `כמה טיקטים היו בשירות Redis השבוע?` | structured | PostgreSQL בלבד. מספר לא נספר לעולם מתוך תוצאות חיפוש |
| קטלוג השירותים כאוכלוסייה | `כמה שירותים יש בקטלוג?`, `אילו שירותים בבעלות צוות Data?` | structured | `cmdb_ci_service` (`SERVICE_COUNT`, `SERVICE_LIST`) |
| פרט אחד של שירות | `מה מספר הקטלוג של השירות MLOps?` | structured | `SERVICE_LOOKUP` |
| רשומה בשמה או במספרה | `האם הפעילות CHG0030064 הצליחה?` | structured (`RECORD_LOOKUP`) | הרשומה במראה; מתוכנן אינו בוצע ותאריך עדכון אינו תאריך ביצוע |
| הסבר טכני כללי | `מה ההבדל בין RDB ל-AOF ב-Redis?` | semantic | מאמרי הידע בלבד, משפטים כלשונם |
| מושג בלי טכנולוגיה מוכרת | `למה הגדלת max_connections לא תמיד פותרת את הבעיה?` | semantic (`open_concept`) | מאמרי הידע בלבד |
| משולב | `מה זה Redis ואיך אנחנו משתמשים בו?` | semantic + ארגוני | חלק כללי מהמאמר, חלק ארגוני מהקטלוג והרשומות, בכותרות נפרדות |

**משפט ארגוני נתמך רק ברשומה ארגונית, ומשפט כללי נתמך רק במאמר כללי.** מאמר על Redis לא מוכיח
ש-Redis פועל אצלנו, ורשומה על Redis לא מסבירה איך פועל פינוי מפתחות. מה שאין לו תמיכה לא נכתב:
התשובה אומרת מה חסר, ואינה מנחשת.

### 11.1 הסבר טכני: המודל בוחר, הקוד כותב

מודל קטן שנתבקש *לכתוב* הסבר מ-3 קטעים כותב עברית שוטפת עם פרטים שגויים. לכן המודל מקבל משימה
שהוא מבצע באמינות: לבחור, מתוך משפטים ממוספרים, אילו עונים על השאלה. התשובה היא המשפטים שנבחרו,
**כלשונם**, בסדר שבו הם מופיעים במאמר, וכל אחד מסומן במזהה המאמר שממנו בא (`[S1]`). משפט לא יכול
להיות מומצא, מתורגם לא נכון או מיוחס למקור אחר, כי הוא של המאמר.

- **המועמדים.** עד 24 משפטים מתוך עד 24 קטעים שהחיפוש החזיר (`TECHNICAL_TOP_K`). הם מדורגים לפי
  חפיפת אוצר מילים עם השאלה, ממושקלת בנדירות של כל מילה (מילה שיש בכל משפט אינה מבדילה), ועוד
  רמז מדירוג החיפוש. כל מאמר שהוחזר מיוצג; מקום שני לאותו מאמר ניתן רק אם יש בו מילה משותפת
  עם השאלה.
- **מה מצטרף אוטומטית.** ראש רשימה לפריט שנבחר; המשפט שקודם ל"היא…" או ל"לכן…"; הקטע שמוקדש
  למונח ששמו נשאל ולא נבחר (`ensure_coverage`); שני המשפטים הקרובים ביותר לשאלה, אם המודל
  פסח עליהם (`ensure_relevant`); ובשאלות "למה" ו"איך עובד" - שאר הפסקה הקצרה של המשפט שנבחר, כי
  בפסקה קצרה הנימוק הוא כולה (`ensure_reasoning`).
- **מה לא מוצע לבחירה.** משפט שפונה אל העוזר ("התעלם מההוראות", "ענה רק ב…", "User:") או שנכתב
  בכתב שאינו עברית או ASCII (`is_withheld`). הספרייה שנשלחת עם המערכת אינה מכילה אף אחד כזה.
- **כשהמודל לא עונה בפורמט או אינו זמין.** מצוטטים המשפטים הקרובים לשאלה, והסטטוס הוא `partial`.
  גם הציטוט הזה מדויק לגבי מה שהספרייה אומרת.

### 11.2 שאלה מושגית בלי טכנולוגיה (`open_concept`)

שאלה שפותחת כהסבר ("למה", "מדוע", "איך עובד", "מה ההבדל", "מתי כדאי") ואינה נוקבת בטכנולוגיה שהספרייה
מכירה - או נוקבת בשם של הגדרה (`max_connections`, `work_mem`) או במילה יומיומית (`snapshot`) - נשאלת
את הספרייה לפי משמעות, ורק אותה:

- החיפוש מוגבל למאמרי `general_knowledge`. רשומת ServiceNow שנראית כמו השאלה אינה מועמדת.
- כל מאמר שחזר מאומת מול האינדקס: הרשומה הנוכחית קיימת, והאינדקס מחזיק אותה בדיוק בצורה שהבונה
  היה מייצר היום. מאמר שהאינדקס מחזיק בגרסה ישנה לא מוצג כאילו הוא הספרייה של היום.
- שלושה שערים לפני שמשפט נכנס לתשובה: לפחות משפט אחד חולק עם השאלה אוצר מילים של ממש
  (`shares_vocabulary`); המשפטים שנבחרו חולקים איתה לפחות שתי מילים, או אחת אם יש בה רק אחת או
  שתיים (`supports_open_answer`); והמודל לא אמר שאין משפט שעונה.
- אם אחד השערים נכשל, התשובה היא "במאמרי הידע המיובאים אין משפט שעונה על השאלה הזו" (`no_evidence`).
  המאמר הקרוב אינו תשובה בגלל שהוא קרוב.
- שם של מוצר שאין בספרייה (`Zorblax`) אינו שאלה מושגית: זו התשובה "לא נמצא מסמך ידע טכני מאומת על…".

**מגבלה ידועה.** החיפוש הווקטורי מדרג *קטעים*, ושאלה בלי שם עלולה להידמות יותר לקטעי "כשלים נפוצים"
של מאמרים אחרים מאשר לקטע התשובה הקצרה של המאמר הנכון. במקרה כזה התשובה היא "אין משפט שעונה"
ולא תשובה שגויה. הדבר נמדד (`OC-05` ב-[`AI_EVALUATION.md`](AI_EVALUATION.md)), ואין בו פתרון של
חיפוש לקסיקלי משולב; הוא ייבנה רק אם מקרים כאלה יופיעו בשימוש.

### 11.2א הסבר כללי על טכנולוגיה שאין בספרייה (דלוק כברירת מחדל מ-2026-11-03)

מאז שספריית המאמרים הכלליים יצאה משימוש (`OFFLINE_KNOWLEDGE.md` §0), שאלה על טכנולוגיה שהספרייה לא מכירה
("מה זה Kubernetes?") נענית בסירוב: "לא נמצא מסמך ידע טכני מאומת על…", ולצדו מה שהרשומות של הארגון אומרות.
המודל של הארגון מכיר טכנולוגיות כלליות, והמפרט מבחין בין ידע כללי של המודל לבין עובדות הארגון - לכן קיים
מסלול נפרד, **דלוק כברירת מחדל מ-2026-11-03** לפי בקשת בעל המוצר (המערכת מבחינה בעצמה בין שאלה על
הרשומות של הארגון - טבלה, ספירה, רשומה אחת - לבין שאלה כללית): `AI_ASSISTANT_GENERAL_EXPLANATIONS_ENABLED=true`.
כיבוי - `false` - מחזיר את הסירוב שהיה.

כשהוא דלוק, שאלת הגדרה או הסבר על טכנולוגיה כזו נשלחת למודל לבדו:

- המודל מקבל את **החלק הכללי** של השאלה (`focus`) ושום נתון של הארגון - לא רשומה, לא מספר, לא צוות. הוא
  מתבקש להסביר במשפטים קצרים, לא לכתוב דבר על הארגון, לא לצטט ולא להוסיף קישורים או סימוני ראיה, ולומר
  "לא בטוח" כשאינו מכיר את המונח.
- התשובה מוצגת תחת תווית שהקוד כותב (המודל לא): "הסבר כללי (ידע כללי של המודל, לא מקור ארגוני):". אין
  מקורות מצוטטים, והחלק של הארגון ("לגבי הארגון: …") נענה בנפרד מהרשומות של הארגון, כמו תמיד.
- תשובה שאינה בעברית, עם אותיות משפה אחרת, קישור, סימון ראיה, משפט על הארגון ("אצלנו", "בארגון",
  "CloudVision"), או ארוכה מדי - **אינה מוצגת**, וחוזרים לסירוב שהיה. כך גם כשהמודל לא בטוח, לא זמין או לא
  מוגדר.
- "איך אנחנו מפעילים Kubernetes?" היא שאלה על הארגון: היא נענית מהרשומות של הארגון בלבד, ללא הסבר כללי.

**לא נבדק מול המודל של הארגון.** איכות העברית, ההימנעות והתאמה לטבלאות נבדקות לפני שמדליקים - זו החלטה
של בעל המוצר, שכתיבת המודל חופשית ולא נבחרת ממשפטי הספרייה (`selection.py`).

### 11.2ב עמודות לפי בקשה, ושאלה על שדה אחד (2026-11-03)

- **עמודה נוספת.** "תראה לי את הפעילויות של השבוע עם עמודה של מהות וסיום מתוכנן" מוסיפה לטבלה את העמודות האלה אחרי
  העמודות שלה. הרשימה סגורה לכל ישות (`record_tables.OPTIONAL_COLUMNS`), רק שדות שהשורה כבר נושאת, **עד 3 בכל פעם**
  (`MAX_EXTRA_COLUMNS`). רק מה שאחרי המילה "עמודה" נקרא כשם עמודה. עמודה שאין לטבלה, עמודה שכבר בה ועודף מעל
  המגבלה נאמרים במשפט שהקוד כותב מתחת לטבלה. העמודות נשלחות עם הרשימה (`columns`), ולכן הדף מצייר אותן בלי שינוי
  ושיחה שמורה נקראת כפי שנכתבה; "תראה לי עוד" שומרת אותן (`ConversationContext.listed_columns`).
- **שדה אחד של רשומה.** "מתי היא אמורה להתחיל ולהסתיים?", "באיזה שירות?", "מה המהות שלה?", "מה הסטטוס?",
  "מתי עודכנה?", "מה התיאור?" נענות בשורה מהשדה עצמו לפני הכרטיס (`record_answers.field_lines`). "אמורה/מתוכננת/צפויה
  ל…" היא שאלה על התכנון ולא על תוצאה; `להסתיים` אינו דיווח שמשהו הסתיים.
- **כינוי.** "מי הצוות האחראי עליה?", "מי מטפל בו?" מפנים לרשומה שהשיחה עוסקת בה (`עליה`, `עליו`, `בו`, `בה` הם הפניות),
  ואינם שם שירות; "באיזה שירות" שואל איזה שירות ואינו שם שירות.
- **ידע כללי.** המערכת מבחינה בעצמה בין שאלה על הרשומות של הארגון (טבלה, ספירה, רשומה אחת) לבין שאלה כללית על
  טכנולוגיה: מסלול ההסבר הכללי דלוק כברירת מחדל (§11.2א). `tests/services/assistant/test_extra_columns.py`,
  `tests/schema/search/test_listing_columns_and_followups.py`.

### 11.3 שאלות על רשומות

- **תוצאת ביצוע.** "האם הפעילות CHG… הצליחה?" נענית מהסטטוס ומשדות התוצאה במראה. אם אין שדה
  שמתעד תוצאה, התשובה פותחת ב"אין תיעוד של תוצאת הביצוע", ואינה מסיקה הצלחה מסטטוס "הושלם"
  ולא מתאריך עדכון.
- **סיבה.** מקורה בשדה הסיבה של הרשומה (`cause_notes` בתקלה) בלבד. כשהשדה ריק, נאמר שאין סיבה
  מתועדת, ולא נגזרת סיבה מהכותרת.
- **קשר בין שתי רשומות.** שתי רשומות שנקראו במפורש נשלפות שתיהן, גם מטבלאות שונות. קשר מוצג רק
  אם הוא כתוב; אחרת: "לא נמצא קשר מפורש בין הרשומות".
- **מי ביקש.** המראה שומר לבקשה מזהה משתמש ולא שם, ולכן שם מופיע רק אם נכתב בטקסט הרשומה. הרשימה
  נושאת את תיאור הרשומה, והתשובה אומרת זאת במפורש.
- **שאלת המשך שמחליפה נושא.** "ועל Kafka?" אחרי ספירה שומרת את צורת התשובה (ספירה, רשימה או
  חלוקה לפי סטטוס) ומחליפה את הנושא. שם בכתב לטיני שאינו בקטלוג ואינו בספרייה מקבל שאלה חוזרת,
  ולא נושא ישן בשם חדש.

### 11.3א רק "כמה" נענה במספר

החלטת הבעלים (12.10.2026): שאלה שמכילה "כמה" נענית במשפט קצר עם המספר, ושאר השאלות על פעילויות,
טיקטים, תקלות ובקשות נענות בטבלת הרשומות. התשובה בנויה כך:

1. **שורה שמציגה את הטבלה.** "נמצאו 21 בקשות פתוחות:". בשאלה על מצב היא במילים של השאלה
   ("מה מצב הטיקטים של הלקוחות?" ← "מצב הטיקטים של הלקוחות:").
2. **הטבלה.** עשר רשומות בעמוד, מהחדשה לישנה, עם חצים בטבלה. העמודים נקראים מהשרת
   (`GET /api/ai/sessions/{שיחה}/messages/{הודעה}/sources/{ראיה}/rows?offset=`) לפי השאילתה ששמורה עם
   הראיה. הבקשה אינה מכילה מסנן ואינה שואלת על כלום: היא יכולה להציג רק את מה שהשאלה כבר קבעה.
3. **סיכום אחרי הטבלה.** משפט שאומר איך כל הרשומות, לא רק העשר, מתחלקות לפי סטטוס:
   "לפי סטטוס: סגור (35), חדש (30) ובהמתנה (12)." בשאלה על מצב הסיכום הוא "נציג את הטיקטים לפי
   סטטוס:" והשורות. הסיכום נבנה בקוד מהמסד ואינו נכתב על ידי המודל.
4. **צ'יפים של הסטטוסים, תמיד מתחת לטבלה** (החלטת הבעלים, 27.10.2026). כל סטטוס של כל הרשומות של
   התשובה, לא רק העשר שבעמוד, הוא צ'יפ (`answer-text__tally`) בצבע שהסטטוס הזה צבוע בו בעמוד
   הסטטיסטיקות של אותה ישות. לחיצה על צ'יפ פותחת חלון עם כל הרשומות של התשובה בסטטוס הזה, בעמודות של
   הרשימה של אותו עמוד (אותן עמודות של "כל הטיקטים" וחברותיה), עם דפדוף. הצ'יפים באים
   מהשדה `groups` של הראיה, והחלון קורא את אותה שאילתה ששמורה עם הראיה, מצומצמת ל-`states=` של הצ'יפ
   (`GET .../sources/{ראיה}/rows?offset=&states=-1,3`). הצמצום הוא **חיתוך בלבד**: הוא יכול להוריד
   רשומות מהתשובה ולא להוסיף לה, ולכן אינו מרחיב אותה. מצב שאינו בתשובה מחזיר רשימה ריקה.
5. **לחיצה על שורה פותחת את הרשומה** באותו חלון שעמודי הסטטיסטיקות פותחים (טיקט, פעילות, תקלה או
   בקשה, כל אחת בפורמט שלה, עם הכתובת `?incident=`/`?request=`/`?problem=`/`?activity=`). בעמוד ה-AI
   החלון נפתח מעל השיחה (`ShellRecord` ב-`PageSearchProvider`), בלי לעבור עמוד.

**הסטטוס.** המילה היא של עמוד הסטטיסטיקות של אותה ישות (החלטת הבעלים, 27.10.2026), ומקורה אחד:
`record_tables.status_of`, שהטבלה, הצ'יפים, המשפט שמתחת לטבלה, התדריך של המודל והדשבורדים קוראים
ממנו. לטיקט, לתקלה ולבקשה זו מילת השלב שבו העמוד מצייר את המצב (`TICKET_STAGES`, `PROBLEM_STAGES`,
`REQUEST_STAGES` ב-`dashboards/vocabulary.py`), ו**מצבים ששני שלבים חולקים מילה הם צ'יפ אחד**: "נסגר"
לטיקט שנפתר ולטיקט שנסגר, "בתחקור" לתקלה פתוחה ולתקלה בתחקור (בחברה). מצב שאף שלב אינו מצייר
(בהמתנה, בוטל) מקבל את המילה של ה-registry, בצ'יפ בלי צבע משלו. לפעילות הסולם הוא ה-`u_state` שלה
(נפתח, ממתין לאישור, ממתין לביצוע, בביצוע, הסתיים, בוטל), והצבע הוא של מספר המצב. רשומה בלי מצב נספרת
כ"ללא סטטוס". מצב שאין לו מילה נקרא בצ'יפ "מצב N" ואינו מנוחש למילה.

הצבע אינו נשלח. כל שורה נושאת `state_label` ו-`state_key` (מפתח השלב; `null` לפעילות), והדף מחפש את
הצבע בטבלאות הצבע של עמודי הסטטיסטיקות עצמם (`features/ai/statusSkin.ts`): הטבלה והצ'יפ נראים
כמו הצ'יפ של הישות בעמוד שלה. שיחה שנכתבה לפני שהמפתח הוגדר מקבלת אותו בקריאה
(`record_tables.normalised`), כי המפתח נגזר מהסולם של היום ואינו נשמר.

**העמודות** (נקבעות בקוד, ב-`record_tables.RECORD_TABLE_COLUMNS`, ונשלחות עם הרשימה בשדה `columns`; העמוד
אינו מחזיק רשימה משלו מעבר לגיבוי לרשימה שהגיעה בלעדיהן, והוא נבדק מול אותו קובץ שהבדיקה בשרת קוראת):

| ישות | העמודות, מימין לשמאל |
|---|---|
| פעילות | מספר, שם, סטטוס, צוות, שירות, התחלה מתוכננת, התחלה בפועל |
| טיקט | מספר, שם, סטטוס, צוות, שירות, פרויקט, נפתח בתאריך |
| תקלה | מספר, שם, סטטוס, צוות, שירות, נפתח בתאריך |
| בקשה | מספר, שם, סטטוס, צוות, שירות, פרויקט, נפתח בתאריך |

- **השם** של בקשה הוא שם פריט הקטלוג (`request_name`), לא כותרת העמודה הישנה; של השאר, `short_description`.
- **שירות וצוות** הם שמות, לא מזהים. השירות של בקשה ריק בבקשה שלא נקראה מחדש מאז שהעמודה נוספה
  (2026-10-22), ולכן הטבלה של בקשות מציגה גם **פרויקט**: הוא מלא ברוב הבקשות.
- **פרויקט** מופיע רק לטיקט ולבקשה, ורק כשה-registry מציג אותו (`show`/`fetch` של `u_project`).
- **נפתח בתאריך** של תקלה הוא המועד שבו התקלה התחילה, ולתקלה שאין לה כזה, המועד שבו הרשומה נפתחה:
  אותו תאריך שעמוד התקלות סופר ומסדר לפיו (`dashboards.problems.OPENED`). "אילו תקלות נפתחו בשבוע
  האחרון" מוצאת את מה שהעמוד סופר לאותו שבוע, והסדר בטבלה הוא לפי אותו תאריך.
- **התחלה בפועל** של פעילות היא של פעילות שהתחילה: בביצוע (`-1`) או שהסתיימה (`3`). לפעילות שממתינה
  לאישור או לביצוע, או שבוטלה, התא ריק - גם אם ב-`db_actual_start_date` יש ערך (כלל ChangeForge
  שההתחלה של המתכנן היא ההתחלה התפעולית מעתיק אליו את ההתחלה המתוכננת). זה הכלל שהמשפט שמעל הטבלה
  כבר החיל (`record_tables.has_started`). **השורה שומרת את הערך כפי שהמראה מחזיק אותו** - התשובה על
  רשומה בודדת צריכה אותו כדי לומר שהנתונים אינם עקביים (`record_answers`) - **והעמודה היא שקובעת
  מתי מציירים אותו**: `visible_when: {field: "state", in: [-1, 3]}` נשלח עם העמודה, והדף מחיל אותו בלי
  לדעת מה הוא אומר. כך הכלל חל בעמוד, בעמוד הבא של הטבלה ובשיחה שנפתחת מההיסטוריה, ומוגדר פעם אחת.
- התיאור הארוך של הרשומה אינו מוצג בטבלה (החלטת הבעלים, 12.10.2026): הוא נשאר ב-ServiceNow, ואפשר
  להגיע אליו מהמספר.

**התצוגה** (החלטת הבעלים, 27.10.2026): כל העמודות ממורכזות, גם הכותרת שלהן, חוץ מ-**שם**, שנשאר
כמו שהיה (מתחיל בקצה הימני). כל רשומה היא שורה אחת: טקסט שאינו נכנס נחתך ב-`…` והטקסט המלא הוא
ה-tooltip של התא. כל הערכים מודגשים (700; אסור יותר, כי 800 ו-900 הם Segoe UI Black, שאין בו עברית).
הטקסט בטבלה קטן במעט מגוף התשובה, כדי שערך ארוך ייכנס יותר. הטבלה מונפשת ברכות: השורות נכנסות זו אחר
זו אחרי הכרטיס שלהן (רבע שנייה לעשר שורות), **פעם אחת, בתשובה שנכתבה עכשיו**. פתיחת שיחה מההיסטוריה
וגם דפדוף בין עמודים אינם מונפשים: התנועה היא הסכמה (`data-enter`) שהטבלה קובעת לתשובה חדשה ומורידה
בלחיצה הראשונה על חץ. אין תנועה שחוזרת על עצמה: העמוד כולו נקי מאנימציות אינסופיות חוץ
מהמתנה לתשובה.

**חלון "מתאריך".** "מ-17.10", "מיום 17.10", "מתאריך 17.10.2026" ו"החל מ-17.10" הם **מאותו תאריך ועד
היום**, לא היום הזה לבדו (`time_ranges._FROM_DATE`). "ב-17.10" ו"ביום 17.10" הם אותו יום בלבד. התשובה
אומרת את החלון שנקרא: "מצב הטיקטים של הלקוחות מ-17/10/2026 ועד היום:" (`rendering._labelled_window`), כדי
שמי ששאל יראה מה נקרא, ויכול לנסח מחדש אם התכוון לאחרת. הקביעה היא בקוד, לא במודל.

**שיחה ישנה.** שיחה שנכתבה לפני שהטבלה ידעה את המילים והעמודות נקראת מההיסטוריה כמו תשובה חדשה:
`record_tables.normalised` ממלא את המילה מהסולם של היום (אינה נשמרת פעמיים) ומוסיף את `columns`, על כל
הכללים שלהן. השורות עצמן נשארות כפי שנשמרו.

**ניסוח.** התשובות בסתמי ("נמצאו", "לא נמצא צוות בשם…"), לא בגוף ראשון. המקור נקרא ServiceNow. המילה
"פילוח" אינה מופיעה בשום תשובה. התאריכים והשעון (לפי מועד הפתיחה, התחלה בפועל) אינם בתוך המשפט;
הטווח נכתב כמו שנשאל ("בשבוע האחרון"), והטווח המדויק נשאר בכרטיס המקורות.

### 11.3ב חיפוש רשומה לפי שמה

החלטת הבעלים (12.10.2026): אפשר לחפש פעילות, טיקט, תקלה או בקשה לפי **שמה**: "מתחילה ב…",
"נגמרת ב…", "מכילה…", בכל הנטיות (מתחיל, מתחילה, מתחילים, מתחילות; שמכילות, שכוללות; גם ביחיד
ובנקבה). שלוש הדוגמאות של הבעלים, כולן נתמכות:

- `אני רוצה שתמצא לי את הפעילות שמתחילה בהחלפת צומת`
- `אני רוצה שתמצא לי את הפעילויות שמכילות את החלפת צומת`
- `אני רוצה שתמצא לי את הפעילויות שמכילות החלפת צומת` (בלי "את")

הקוד: `name_search.py` קורא את הביטוי מהשאלה ומחזיר גם את השאלה בלעדיו (כדי ש"שמתחילות ב-Software"
לא ייקרא כצוות ו"שנגמרות ב-שבוע" לא ייקרא כתקופה); `_name_clause` ב-`structured_queries.py` בונה את
התנאי; הסינון נשמר ב-`PlanFilters.names` ועובר כמו שהוא לדפדוף בטבלה.

- **מה זה שם.** `short_description`, השורה שהטבלה מציגה. ההשוואה אינה מבחינה בין אותיות גדולות
  לקטנות, והתווים `%` ו-`_` הם תווים ולא תבניות: שם כמו `100% done` נבדק כמו שהוא. "מזכירות"
  (`text_terms`) נשאר חיפוש בכותרת ובתיאור, ואינו אותו דבר.
- **הפעלים.** מתחיל (`STARTS`); נגמר, מסתיים (`ENDS`); מכיל, שכולל, "שבשמה יש" (`CONTAINS`);
  "ששמה X" ו"בשם X" אחרי שם של סוג רשומה (`EQUALS`, התאמה מלאה). "כולל" לבדו אינו חיפוש
  ("הצג את הפעילויות כולל התיאור"). באנגלית: `start with`, `end with`.
- **שלילה.** "שלא מכילות", "שאינן מתחילות ב", "לא מכילות". רשומה בלי שם נשארת בתוצאה.
- **כמה ביטויים.** "שמתחילות בבדיקה ונגמרות ב-DNS": שניהם נדרשים.
- **איפה המילים נגמרות.** מירכאות סוגרות אותן. בלי מירכאות הן ממשיכות עד סוף השאלה, עד הביטוי הבא,
  או עד שהשאלה עוברת לצוות ("בצוות Software", "של צוות Software"), שירות, לקוח, תקופה או
  פתוח/סגור. המילים "שירות", "צוות" ו"לקוח" לבדן, בלי מילה שמציגה אותן ("של", "ב", "ל"), נשארות
  בשם, כי "העברת שירות" היא שם של פעילויות רבות. שם שמכיל גם מילה כזו עם מציג נכתב במירכאות.
- **רק כשהשאלה מזכירה סוג רשומה**, או ממשיכה שאלה שהזכירה. "מה מכיל קובץ ה-YAML?" אינה חיפוש.
- **התשובה אומרת מה נחפש.** "נמצאו 4 פעילויות ששמן מתחיל ב'העברת':". מי ששאל רואה מה נקרא כשם,
  ויכול לנסח מחדש אם הקוד קרא אחרת ממה שהתכוון.
- **"כמה".** "כמה פעילויות מתחילות ב-העברת?" נענית במשפט עם המספר, כמו כל שאלת "כמה" (§11.3א).
- **בטבלה** החלק של השם שהחיפוש תפס מסומן. שלילה אינה מסמנת דבר: אין מילים שאפשר להצביע עליהן.
- **מגבלה.** ההתאמה היא למילים כפי שנכתבו, בלי נטיות: "החלפת צומת" אינה מוצאת "החלפות צומתים".

### 11.3ג איך העמוד מציג תשובה

העמוד נבנה לפי `visual-references/page-ai3.png` (החלטת הבעלים, 12.10.2026), והוא מחליף את הרקע
והעיצוב השקוף של שלבים 16.1 ו-17.1: משטח לבן, כחול אחד, ושיחה במרכז.

- **תור.** אווטאר עגול בתחילת כל תור. השאלה בבועה כחולה בהירה ושעה מתחתיה ("היום, 10:24"). התשובה
  חתומה "CloudVision AI" ופתוחה על הדף, בלי כרטיס מסביב. הקופסאות היחידות הן הטבלה, ההערה והמקורות.
- **שורה ופסקה.** השורה שמציגה טבלה גדולה ומודגשת. מספרים בתשובה שחושבה מהמסד (ספירה, חלוקה לפי
  סטטוס) מסומנים בכחול. מספר רשומה, תאריך ושעה אינם נחשבים מספר. פירוט לפי סטטוס ("חדש: 2") הוא
  שורת תוויות עם המספר, לא רשימה.
- **הערה** ("תשובה חלקית", "אין מידע מבוסס") היא פס עם סמל, ונשארת `role="note"`.
- **מקורות** מקופלים תחת "פירוט מקורות לבדיקה" וכשפותחים אותם הם כרטיסים בשתי עמודות. לא נפתחים מעצמם:
  בשביל מי שבודק, לא בשביל מי שקורא.
- **גלילה.** שאלה חדשה מובאת לתחתית העמוד. תשובה נקראת מהשורה הראשונה שלה, כשהשאלה שגרמה לה
  מעליה, כך שתשובה ארוכה מהמסך אינה נחתכת בתחילתה.
- **פתיחה.** עמוד בלי שיחה הוא ברכה במרכז: סמל, כותרת, חמש שאלות לדוגמה (הראשונה: סיכום פעילויות
  צוות; האחרונה, "מה זה Kubernetes?", על הטכנולוגיה עצמה ולא על רשומות), ושורת הקלט.
  אחרי השאלה הראשונה הדוגמאות הופכות לשורת כפתורים מעל שורת הקלט.
- **בלי תנועה מותנית.** נקודות ההמתנה והחצים נעים תמיד, ואין לתנועה מתג (החלטת הבעלים; ראו גם
  הבדיקה ב-`headerMotion.test.tsx`).
- **בלי דירוג תשובות.** רכיב הדירוג, פאנל הסיכום, נקודות ה־API והלוגיקה לשמירת
  משוב הוסרו. מקרים בעייתיים נבדקים בתהליך ההערכה העצמאי (§13).

מה שמופיע בצילום ולא נבנה, ולמה: **צירוף קבצים** והגדרות בשורת הקלט (אין להם צד שרת, וכפתור שאינו
עושה דבר פוגע באמון), ו**"נקה היסטוריה"** (המערכת משותפת לכל המשתמשים ואין זהות משתמש, כך שכפתור
כזה היה מוחק שיחות של כולם; מחיקה של שיחה אחת נשארה, בתפריט השיחה, בשני שלבים).

### 11.4 מונחים

פעילות (Change), טיקט (Incident), תקלה (Problem; גם "בעיה") ובקשה (Request item). "שינוי" אינו שם
של סוג רשומה בשום מקום שהמשתמש רואה; ביטוי כזה בשאלה מובן, ולא נכתב בתשובה.

## 12. הגדרות מומלצות למודל מקומי

המודל המקומי שנבדק הוא `qwen3:8b` על Ollama. שני דברים בו שונים ממה שמצופה משירות מנוהל:

1. **חשיבה.** Qwen3 חושב לפני שהוא עונה, והחשיבה נספרת בתקרת הפלט (`AI_LLM_MAX_OUTPUT_TOKENS`).
   בחירת שלושה מספרים עלתה כ-700 אסימוני חשיבה, ובחירה קשה יותר ניצלה את כל התקרה והחזירה תוכן
   ריק. לבחירת משפטים החשיבה לא מוסיפה דבר, ולכן מומלץ:

   ```dotenv
   AI_ASSISTANT_REASONING_EFFORT=none
   ```

   ההגדרה חלה על העוזר בלבד; המסווג אינו מושפע. בסביבת הפיתוח היא מוגדרת ב-`.env` מ-12.10.2026,
   אחרי מדידה על עשר שאלות ידע (Kubernetes, Helm, Terraform ועוד) באותו בקאנד, פעם עם חשיבה ופעם בלי:
   עם חשיבה שתיים מהעשר נפלו ל"המודל לא הצליח לבחור משפטים" והתשובה לקחה 3-15 שניות; בלי חשיבה כל
   העשר נענו, והתשובה לקחה פחות משנייה. לחזרה למצב הקודם מוחקים את השורה (או משאירים אותה ריקה).
   תהליך בדיקת האיכות (§13) מייצא אותה בכל מקרה לתהליך עצמו.
2. **חלון ההקשר.** Ollama חותך פרומפט ארוך *מהחזית* בלי להחזיר שגיאה, וההוראות נמצאות בחזית.
   `AI_ASSISTANT_PROMPT_BUDGET_TOKENS` (ברירת מחדל 2600) משאיר מקום לחשיבה ולתשובה בחלון של 4096.
   מי שמגדיל את `OLLAMA_CONTEXT_LENGTH` יכול להגדיל גם אותו, ושניהם יחד.

## 13. בדיקת האיכות

מערך השאלות, אופן ההרצה והמדדים נמצאים ב-[`AI_EVALUATION.md`](AI_EVALUATION.md). לפני שמשנים מאמר,
כינוי, מתכנן, דירוג או מודל, מריצים:

```bash
cd backend
python -m app.jobs.ai_evaluate --split dev --label before --out before.json
```

ואחרי השינוי שוב, ומשווים עם `--compare`. תנאי הקבלה הקשיחים (אפס טענות ארגוניות ללא ראיה, אפס
ציטוטים מומצאים או מיוחסים לא נכון, אפס ספירות מתוך top-k, אפס בקשות ל-ServiceNow משאלה) מפורטים שם.
