# The CloudVision Domain Handbook

What the assistant permanently knows, what it looks up every time, and where a
developer changes either.

This document explains a structure; it is not the structure. The knowledge
itself lives in `backend/app/services/assistant/domain.py` as typed objects, and
everything below is a reader's guide to it. That direction matters: a handbook
maintained as prose beside the code drifts away from the code, and the model is
then taught one thing while the executor does another.

---

## 1. The problem this solves

Plug a capable language model into a closed network. It has never heard of this
company, this schema, ServiceNow, or the word "טיקטים". Ask it "אילו טיקטים
פתוחות כרגע?" and it has no way to know that:

- `incident` is the hundred-row ticket dataset and `problem` is a different,
  forty-row one;
- "recent" for a change means when it *ran*, and for a ticket when it was
  *opened*;
- `u_state` 3 means finished on a change and does not exist on a problem;
- `cmdb_ci_service` is a real local catalogue, so a service question is a lookup
  rather than a search;
- a WhatsApp message is not evidence that an activity happened.

None of that is inferable from column names. Before this layer existed the model
was told none of it, so it guessed - and a guess wearing a real citation is
indistinguishable from an answer.

**The rule the whole design turns on: teach meaning, query facts.** What an
incident *is* will be true after the next import. How many are open right now
will not be, and belongs in PostgreSQL rather than in a prompt.

---

## 2. What is taught, and what is queried

| The model is **taught** (durable) | The model **queries** (volatile) |
| --- | --- |
| What an incident, change, problem, request, service and team are | How many exist, and which |
| That `תקלה` and `טיקט` name incidents, `בעיה` names problems | Whether a given ticket is open |
| Which timestamp "recent" means, per dataset | What today's records are |
| That incident state 3 is "בהמתנה" and problem 103 is "ניתוח שורש" | Which state a record is actually in |
| Which source outranks which | What any particular source says |
| That a service catalogue exists and can be looked up | Whether MongoDB is in it, and who owns it |
| What CloudVision is able to do | What the answer is |
| That WhatsApp explains but never establishes | What people actually said |

Nothing in the first column changes when data changes. Nothing in the second is
ever written into a prompt as a standing fact.

---

## 3. The four levels of authority

`domain.Authority`, strongest first. A weaker source may never answer a question
a stronger one can answer.

1. **`STRUCTURED`** - a row in the mirror or the catalogue. PostgreSQL computed
   it. Nothing in the answer may contradict it.
2. **`CORRELATED`** - a link CloudVision established and stored, such as a
   WhatsApp conversation claimed by an incident. Something deterministic decided
   it, so it outranks similarity.
3. **`SEMANTIC`** - text that ranked close to the question. Good for "why" and
   "what did people say"; never evidence that a record exists or what state it
   is in.
4. **`INFERENCE`** - the model's own reasoning. It may connect and summarise
   what it was given. It may never become a fact the answer asserts.

Every entity carries the level its corpus sits at, and every relationship
carries the level *it* was established at - which is how "a change belongs to
this service" and "this page seems to be about that service" stay
distinguishable in a sentence.

---

## 4. The entity dictionary

`domain.ENTITIES`, keyed by table. Each entry carries meaning, Hebrew and
English vocabulary, the authoritative corpus, identity fields, user-facing
fields with their *meanings*, relationships with authority levels, and the
entities it must not be confused with.

Four are queryable - a structured question may be asked about them:

| Entity | Hebrew | "Recent" means | State ladder |
| --- | --- | --- | --- |
| `change_request` | שינוי, פעילות | actual start, else planned start | `u_state`, six values |
| `incident` | תקלה, טיקט, פנייה | opened | built-in `state`, 1-8 |
| `problem` | בעיה | opened | built-in `state`, 101-107 |
| `sc_req_item` | בקשה | opened | built-in `state`, six values (the registry's `request_state`) |

The rest are described but not counted: the service catalogue, assignment
groups, the WhatsApp projection, and the company- and general-knowledge corpora.

**Lifecycle and state are two different questions, deliberately.**

- `פתוח` / `סגור` is a **lifecycle** question, and each dataset answers it from
  one authoritative column: `active` where the source provides it, and
  `u_state` on Change, which ChangeForge dropped `active` from.
- A word from the dataset's own ladder - `הסתיים`, `נפתר`, `בהמתנה`,
  `ניתוח שורש` - is a **state** question, and selects that exact code.

They were both, which gave one question two answers: "כמה בעיות סגורות"
counted state 107 and returned seven while `active` said nine - and seven plus
thirty-one open did not even reach the forty problems that exist. Now `סגור`
resolves through `active` only, and 9 + 31 = 40.

A **negated** lifecycle resolves to its opposite: "אינן סגורות" is open. A
negated *state* is refused, because the complement of one code is not another
code - and dropping it silently counted the whole population.

Two entries in that table are the ones a reader should look at twice:

- **`incident` versus `problem`.** Different datasets, disjoint vocabulary,
  disjoint state codes, and each names the other in `distinct_from`. `תקלה` and
  `טיקט` are incidents by the product owner's ruling; `בעיה` is a problem.
- **`sc_req_item`'s ladder.** Until 2026-10-20 it had none: discovery captured its
  state choices from sample records rather than from the instance's choice
  dictionary, so CloudVision refused a named state there. The owner then
  confirmed the six states (Open, Work in Progress, Closed Complete, Closed
  Incomplete, On Hold, Awaiting Caller) and the registry carries them, so a
  request has its words like the other tables. A state the registry does not
  list (the demonstration instance holds `-5` and `7`) still has no word: it
  stays its number and is never guessed. Open and closed work through `active`.
  What a *table* of records calls a status is a separate question from what a
  question may select: on the AI page the word is the Cloud Statistics page's own
  stage (`record_tables.status_of`, `docs/operations/AI_ASSISTANT.md` 11.3א), so a
  ticket Resolved and a ticket Closed are one chip, `נסגר`, and a state no page
  lists is the chip `מצב N`.

---

## 5. Capabilities

`domain.CAPABILITIES` is what CloudVision can actually do, said out loud, scoped
per entity and derived from the executor's own capability checks.

This exists because of an observed failure: asked "מהו שירות MongoDB", the
assistant replied that it had no access to service information while MongoDB sat
in the catalogue under BSN0001058. A model cannot reach for a capability nobody
mentioned, and it will not invent the idea that a service lookup exists.

The scoping is what keeps it honest: `filter_service` does not list
`sc_req_item`: a request's service is *shown* (a column of its table) but not
yet *asked about* - the column is new, and holds NULL for every request not read
again since - so the executor refuses to filter by it.

**An advertised capability has to be a real one.** `lookup_service` is backed by
`StructuredOperation.SERVICE_LOOKUP`, which reads the catalogue row and returns
it as itself - name, number, owning team, operational status and whatever
description the instance holds. "מהו שירות MongoDB" answered with a count of
the changes that touched MongoDB answers a different question with a real
number, and answered from retrieval describes the technology rather than this
deployment. A sparse row comes back sparse; nothing is filled in from what a
model knows about MongoDB.

---

## 6. What the model receives, and when

Composed per turn by `generation.build_prompt`, in three parts:

1. **`domain.CORE_CONTRACT`** - what CloudVision is and the authority hierarchy.
   Short, and sent on every turn, because it governs every turn.
2. **Behaviour rules** - cite from the package, quote computed numbers exactly,
   the WhatsApp boundary, the partial-list rule, the zero-results rule.
3. **A briefing** - `domain.briefing(...)`, the cards for the datasets *this*
   question touches, with the state ladder only when the question is about a
   state and the field dictionary only when records are being shown.

The third part is the one that needed design. The full handbook is several
thousand tokens; sending it whole on every turn would push the evidence further
from the model's attention and buy latency with it. A service lookup gets one
card. A count gets no field dictionary. An incident question never carries the
problem ladder.

---

## 7. Conversation state

A conversation is not a sequence of unrelated questions, and the state that
makes it one is typed - assembled by the application from its own plan, never
parsed back out of the assistant's prose. `ConversationContext` carries the
population in play, the pending clarification, and the position of any listing
on screen.

Four behaviours fall out of it, each of which was a visible defect first:

- **Inheritance.** "וכמה מהם היו תחזוקה?" keeps the dataset and the window and
  adds the classification. Narrowing only: a follow-up naming a different team
  replaces the team rather than searching both.
- **Continuation without a pronoun.** Hebrew marks continuation with a prefixed
  vav. "ומה מהשבוע האחרון?" refers back while referring to nothing by name, and
  was planned as a fresh question - losing the dataset and the team the
  conversation had just established.
- **Pronouns are references, not names.** "מי הצוות שלו?" captures "שלו" after
  the word צוות. Resolving that as a team name produced "לא מצאתי צוות בשם
  'שלו'": a confident refusal to answer a question whose subject was already
  known.
- **Answering a clarification.** A clarification stores the question it could
  not answer and, where it offered one, the alternative. So "Object Storage"
  completes the sentence it answers, and "כן" means the question CloudVision
  proposed rather than the one it refused.

`listed_table` and `next_offset` are what make "תראה לי עוד" return records
eleven to twenty, under the same filters, and say "that was the whole list"
when there is no more - rather than silently running the same query again.

---

## 8. Zero results, and stale sources

Four outcomes that look alike and are not, kept apart deliberately:

- **zero matches** - the query ran and matched nothing. A real answer.
- **stale source** - it matched nothing *because the data does not reach into
  the window asked about*.
- **unsupported** - CloudVision will not answer that as asked, and says why.
- **unavailable** - the index or the gateway is down; see
  `outcomes.AnswerStatus`, which has carried this distinction since Phase 11.

The second is the one that was missing. When a structured result comes back
empty, the executor asks one more question - when was this dataset last added to
- and attaches the answer as `StructuredFact.source_newest`. The renderer and
the prompt both use it, so a correct zero reads as "no incidents opened in the
last seven days; the newest record here is from 08/09/2026" rather than as
"CloudVision has no information".

It is asked only on the empty path. On a non-empty result it would cost a query
to answer a question nobody asked.

---

## 9. Who owns the answer

The hierarchy in section 3 is enforced by `assistant.authority`, not requested
by a prompt. When a turn produced structured facts, the answer is composed:

1. the deterministic rendering of the facts, which PostgreSQL computed;
2. then the model's prose, **if** it survives validation.

Validation is blunt on purpose. Any integer the model writes must be one the
authoritative answer already contains, and a lookup additionally requires the
prose to *name* the record it looked up. Prose that fails is dropped whole and
the turn still answers correctly from the deterministic half.

This exists because the hierarchy was previously only documented. With `Q1 = 65`
in the package, a model replying "יש 999 תקלות פתוחות [Q1]" was shown verbatim:
the citation was well formed and nothing compared the sentence to the number it
cited. No additional prompt sentence fixes that - a prompt is a request, and
this is a rule.

It is also what makes section 10 true. A replacement model can be worse at
Hebrew, worse at arithmetic or actively wrong, and the operational answer stays
correct.

---

## 10. Provider independence

Nothing in `domain.py` names a model, a vendor or a prompt format. The
structures are the contract; `briefing()` renders them as text because that is
what a chat model consumes today, and a different consumer - tool-calling
schemas, a fine-tuning corpus, another serialization - reads the same objects.

If the current model is replaced tomorrow, what the replacement loses is fluency
in Hebrew phrasing. What it keeps: the entity definitions, the vocabulary, the
resolved entities, the normalized dates, the typed plan, the bounded records,
the source authority, the response schema and the conversation state. The model
supplies language. CloudVision supplies the operational intelligence.

`tests/services/assistant/test_caveman_model.py` holds that claim to account by
building the real prompt for real plans and checking that a reader with no prior
CloudVision knowledge would have everything needed to act.

---

## 11. Where to change things

One source, many consumers. A developer changing domain knowledge edits exactly
one place:

| To change | Edit | Consumers that follow automatically |
| --- | --- | --- |
| Terminology (Hebrew/English words for a dataset) | `domain.ENTITIES[...].hebrew` / `.english` | planner routing, `ENTITY_WORDS` |
| A dataset's display name | `domain.ENTITIES[...].noun` | renderer, `ENTITY_NOUNS`, source cards |
| What an entity or field means | `domain.ENTITIES[...].meaning` / `.fields` | the model briefing |
| Relationships and their authority | `domain.ENTITIES[...].relationships` | the model briefing |
| What CloudVision advertises it can do | `domain.CAPABILITIES` | the model briefing |
| The standing contract and source hierarchy | `domain.CORE_CONTRACT` | every prompt |
| State code meanings | `models/servicenow.py` state constants | handbook, renderer, vocabulary |
| Which timestamp a dataset is read by | `structured_queries.DEFAULT_AXES` | handbook, planner, executor |
| Record-number prefixes | `identifiers.NUMBER_PREFIXES` | handbook, identifier parsing |
| Date phrases | `time_ranges` | planner |
| State and lifecycle phrases | `vocabulary` | planner |
| How many records a list shows in full | `plans.FULL_LIST_THRESHOLD` | executor, renderer, prompt |
| Service name aliases | `entities.SERVICE_ALIASES` | service resolution |
| What the model may and may not override | `assistant.authority` | every generated answer |
| Whether a host-wide teardown is safe | `scripts/cloudvision-lifecycle.ps1` | `stop-cloudvision.ps1` |

The direction is always *derive, never restate*. `domain.py` reads the state
ladders from the model constants, the time axes from the executor, and the
number prefixes from the identifier parser, and `tests/services/assistant/
test_domain.py` fails if any of them drift apart.

The two facts that used to be duplicated - the words that name a dataset and the
noun that displays it - now live only here. When they were two lists they
disagreed, and a question the planner routed to `incident` came back announced
as "טיקטים" while a count over `problem` called itself "תקלות".

The current product vocabulary deliberately uses those latter labels:
`טיקט`/`טיקטים` selects `incident`; `תקלה`/`תקלות` and `בעיה`/`בעיות` select
`problem`. The planner and renderer derive both words from `domain.py`; do not
restore an older Incident/Problem synonym list when updating prompt text.
