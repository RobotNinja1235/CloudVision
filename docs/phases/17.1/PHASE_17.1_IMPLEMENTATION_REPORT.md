# CLOUDVISION PHASE 17.1 IMPLEMENTATION REPORT

Written for an independent reviewer who has the planning package but has not
watched the implementation.

The report covers two delivery rounds against the same phase. Sections 1–25 are
the original stabilization package. Section 26 covers the later orchestration,
incremental-sync, startup and finalization package, and supersedes sections 1
and 20 where they disagree.

---

## 0. Owner-completed manual actions

Recorded separately from work done by this implementation, because the
distinction matters to a reviewer: the following were executed by the **owner**
and are reproduced here as provided evidence, not as commands this round ran.

| Action | Result as reported by the owner |
|---|---|
| `whatsapp_reconcile_noise --confirm` | policy `whatsapp-noise-v1`; scanned 25; found 1 (`encryption_banner`); canonical message id 2 removed; 2 occurrences; 2 group memberships; 0 correlation links. `_chat.txt` itself not modified |
| `reconcile_search_index --confirm` | generation 5; failed 0; orphaned_tables 0; retired 1; the retired representation is no longer retrievable; no ServiceNow/WhatsApp source row deleted |
| Manual WhatsApp import | import id 4; parser `whatsapp-parser-v2`; fingerprint `whatsapp-message-v2`; logical_messages 25; canonical_inserted 2; canonical_reused 22; occurrences_inserted 24 |
| Correlation for import 4 | occurrences_scanned 24; canonical_messages_seen 24; conversations 1; groups_created 1; no ambiguous candidates; no source rows modified |
| Search reconciliation after that projection | generation 5 retained; one current representation indexed; one old retired; unchanged documents skipped; failed 0; orphaned_tables 0 |
| Scheduler automatic WhatsApp path | `whatsapp_monitor_cycle` → `imported`, source_import_id 5, stage `indexed`; canonical_inserted 3, canonical_reused 24, occurrences_inserted 27 |
| Git staged-deletion cleanup | the three intentional deletions unstaged; `git diff --cached --name-status` empty |
| Concurrent-writer stability check | 30-second window; `git status` unchanged |
| Rehearsal database removal | `cloudvision_noise_rehearsal` dropped; 0 rows in the follow-up `pg_database` query |

**The 25 → 24 arithmetic is not data loss.** The importer contract is
`occurrences_total + filtered_total == logical_messages`, and the noise filter
runs before persistence and before fingerprinting. One filtered artefact
therefore turns 25 parsed logical messages into 24 persisted occurrences. This
round re-read the current code and tests and found nothing that contradicts that
invariant, so it is not reopened.

---

## 1. Repository

| | |
|---|---|
| Starting branch | `phase-17-big-project-timeline` @ `8b044f2` |
| Final branch | `phase-17.1-site-data-stabilization` |
| HEAD | `8b044f2906010cdff4323cdf3dc64fa91d8af389` — **unchanged** |
| Origin | `https://github.com/RobotNinja1235/CloudVision.git` |
| Alembic head | `0026_whatsapp_message_columns` (was `0023`) |
| Git authority | **NO COMMIT / NO PUSH / NO MERGE.** None performed. |

`git reflog` confirms it: the newest entry since `8b044f2` is a `checkout` onto
the implementation branch. No commit, push, merge, rebase, hard reset or clean
was run at any point in either round.

The three intentional deletions (`big_project/timeline.py`,
`test_big_project_timeline.py`, `ProgressTimeline.tsx`) had been left staged by
an earlier `git stash` / `git stash pop`; the owner unstaged them. They remain
intentional **working-tree** deletions with replacements in place, and this
round did not restore them — no active source consumer of the old names exists,
and only historical Phase 17 documentation still mentions them.

`git diff --check` and `git diff --cached --check` are both clean. The staged
set is empty. Section 26 carries the final counts.

Everything under `docs/phases/17.1/` remains untracked, as the package requires.

## 2. AI background

The owner-approved artwork itself, not a CSS approximation.

| | |
|---|---|
| Source | `visual-references/new-background-ai.png` |
| Shipped as | `frontend/src/assets/backgrounds/ai-background.png` |
| Bytes | 983,108 — identical |
| SHA-256 | `70DA750B1A058B7B8E0F564EB1591692251F41CD505E156B0A58E44FB5E87AE3` — identical |
| In the build | `dist/assets/ai-background-DZkEDQvB.png`, 983.11 kB |

Verified **in the browser**, not merely in the stylesheet: the computed
`background-image` on `.page--ai` resolves to that asset, the image decodes
(`naturalWidth` 1344 × 752), and `isGradientApproximation` is false — no
`gradient` token appears in the computed value at either viewport.

`npm run check:visual` passes: the rendered `/ai` background matches the golden
references at all six sample points, including `below-dock`.

Readability and scroll are covered in §21.

## 3. Cloud Statistics team identity

**The defect.** `assignment_group` on Incident, Problem and Request Item holds
ServiceNow *reference identities*. CloudVision had nothing to resolve them
against — `teams` belongs to Phase 21 and is empty — so every owning team on
three of four dashboards rendered `צוות לא ממופה`.

**The fix.** A read-only `sys_user_group` mirror carrying one fact: the group's
name. No membership, manager or hierarchy. Phase 21 remains the organisation
authority, and nothing synthetic was written into `teams`.

Resolution is one shared function, `analytics/common.team_resolution()`. Before
this phase the same four-state mapping rule existed as three byte-identical
copies; the first test written against it caught only the Problems copy, which
is why it is now one function that all four dashboards call.

Ambiguity is deliberately **not** rescued: where two sources disagree, the label
is unresolved rather than guessed.

**The window problem, measured rather than assumed.** A one-year import window
would have half-fixed this. Three of the twelve referenced groups — `Database`,
`Openspace`, `Hardware` — predate it. Reference data is therefore imported
unwindowed (`UNWINDOWED_DATASETS`): a group nobody has edited since 2018 is
still the current answer to "who owns this ticket".

`UNWINDOWED_DATASETS` was deliberately **not** extended to `services`. Its one
out-of-window row is `All`, a 2014 umbrella CI, and importing it would add a
26th `cloud_service_profile` document and change the indexed corpus.

**Live coverage through the running API**, not through a fixture:

| Dashboard | Result |
|---|---|
| `problems/by-team` | Problem Solving 6, Observability 4, Data 4, Network 3, Software 3, Storage 3, Compute 2, Identity 1; `none` 11 |
| `incidents/by-team` | Network 15, Data 15, Software 14, Storage 10, Service Desk 10, Hardware 9, Observability 5, Identity 5, Database 2; `none` 12 |
| `requests/by-team` | Data 5, Software 4, Network 3, Compute 3, Observability 2, Storage 2, Identity 1; `none` 1 |

Every non-NULL group resolves to a real authoritative name — including
`Hardware` (9), `Database` (2) and `Compute`, which a windowed baseline would
have missed. `none` remains a distinct bucket: a genuinely unassigned ticket is
not an unresolved one.

In the browser, across all 30 page × viewport × timezone combinations, the
string `צוות לא ממופה` appears **0 times**.

GET-only, discovery, model, importer, cursor, cadence and status proofs are the
existing framework's — the mirror was added to `DATASET_SPECS` / `IMPORT_ORDER`
/ `SYNC_ORDER` rather than given a one-off client. `test_sync_status_api.py` and
`test_cadence_and_contract.py` both required updating for the new dataset, which
is the registry contract working as designed.

## 4. Statistics visual standardization

One `StatisticsHeader` for all four dashboards, carrying the title, the
source-link mark, the subtitle, `טווח זמן` and the custom dates, with the team
filter only on the dashboard whose API supports one.

Removed: the `הטווח שהוחל: …` line, which restated the control directly above
it; the floating shell toolbar; and `.change-dashboard__top`, the Change
dashboard's own sticky header, now that its caller is migrated.

**Sticky is proven as behaviour, not as a class name.** `position: sticky` on an
element inside an ancestor with `overflow` set is silently inert. The browser
test scrolls the real document 1200px and reads the header's box:

| Page | top before | scrolled to | top after | stuck |
|---|---:|---:|---:|---|
| Problems | 100 | 1200 | 60 | yes |
| Tickets | 100 | 1200 | 60 | yes |
| Requests | 100 | 1200 | 60 | yes |
| Changes | 60 | 652 | 60 | yes |

60px is `--header-height`: the header parks under the navigation, not beneath
it.

**A regression this introduced, found and fixed.** Mounting the shared header on
the Change dashboard gave it 8px of horizontal page overflow per side at ≤1536px
widths. The header bleeds full-width by `--page-pad` (1.75rem), but
`.change-dashboard` overrides its own gutter to 1.25rem, so the band escaped
8px further than its parent reserved. The codebase already documented this exact
failure from a previous attempt. The bleed now reads `--page-gutter`, which
defaults to `--page-pad` and which a page setting its own gutter declares once
and uses for its own padding, so the two cannot drift. Verified 0 overflow at
1449, 1536, 1200 and 900px, with zero offending elements.

Data semantics are unchanged: the header is presentation only, and no dataset
SQL, time resolution or filter parameter was touched.

## 5. ServiceNow links

All four table mappings resolve and are safe:

| Page | Mark target |
|---|---|
| Problems | `…/problem_list.do` |
| Tickets | `…/incident_list.do` |
| Requests | `…/sc_req_item_list.do` |
| Changes | `…/change_request_list.do` |

Record links carry `sys_id` (e.g.
`…/change_request.do?sys_id=d4405f08c3530750d3819a2ed4013126`). Across every
browser run, `linkHasSecret` — testing every `href` for token/key/secret/
password/authorization — is **false** on every page. With no configured
instance the header renders no mark at all rather than a dead link.

Population and time parity are unchanged: no query, window or filter semantics
were modified by the visual work, and the page-level counts are the same
endpoints' own.

## 6. Big Project UX

Exact titles, as rendered in the browser and as the package specifies them:

- `הודעות WhatsApp על הפרויקט הגדול`
- `פעילויות על הפרויקט הגדול`

These were corrected late. My implementation had shipped
`הודעות מ-WhatsApp על הפרויקט הגדול` and `פעילויות לפרויקט הגדול`, which read
naturally but are not the strings the package names. The constants, the page and
the frontend tests were corrected — by a second agent working in this repository
concurrently, not by me — and I re-verified the result rather than taking the
edit on trust: the frontend suite is 667/667 after the change, and a fresh
browser run confirms both headings render exactly as above, with the rest of the
page unchanged (2 columns at `636px 636px`, 2 messages, independent pagers, no
digest, no dump control, 0 overflow, 0 console errors).

Side-by-side on desktop: `.bp-columns` computes `636px 636px` at 1449×1086 with
two `<section>` children. At 900×1000 it collapses to a single `868px` column —
stacked, not clipped, with 0 horizontal overflow.

The per-panel axis chips are gone. The two sections keep independent filters
(search, team, service) and independent pagers, because their natural clocks
differ — a WhatsApp message happens when it is written, a Change is planned for
a window that may be months away.

Live pagers, independent: `מוצגות 2 מתוך 2 הודעות` and
`מוצגות 1 מתוך 1 פעילויות`.

## 7. Big Project WhatsApp

Direct canonical messages, each shown once, in their own words. Nothing is
summarised, excerpted or model-generated.

Live: 2 matching messages, `total=2`, ids 46 and 30, both `Harel Mor`,
`projection_available=true`. Each appears exactly once; `unique ids == items`.

- **No digest.** The synthesised progress cards are gone.
- **No group dump.** The drawer that held a message's whole Phase 09
  conversation group is gone. The browser probe finds no `.bp-event`,
  `ol.bp-timeline` or source-dump button on any run.
- **Routine is a label, not a filter.** A routine message is still returned and
  still rendered, marked `הודעת תפעול שגרתית`.
- **Ambiguity is stated.** Where Phase 09 holds more than one positive Change
  reference, no Change is named and the card says how many there were —
  "we will not guess between two" and "there is no correlation" look identical
  otherwise.

Provenance and dedup are exercised against real PostgreSQL rather than mocks: a
message carried by two exports, occupying three positions across two groups, is
one row. A mock cannot multiply a row, which is the whole reason those tests use
the database.

## 8. CV-17-004 — CLOSED

**Production architecture.** Matching runs in PostgreSQL. `_matching_messages`
builds a `SELECT id, message_timestamp` joined through the conversation groups
of the boundary import, with `sql_contains_any` applied as a SQL predicate. The
page is then qualified, ordered and counted on those lightweight rows, and only
the selected page is materialised.

**Heavy-object proof.** A page of 5 out of a population of 105 materialises
exactly 5 full messages and reports `total=105`. The other 100 are counted and
never built.

**Off-page and empty-page.** An offset beyond the end returns `[]` with a
truthful total, and fetches **no bodies at all**: the statement that selects
`sender_normalized` — present only in the page fetch, absent from the two that
merely mention `message_text` inside the predicate — is never executed.

**No N+1.** The statement count for a page against a population of 10 and
against 200 is identical.

**Order and totals** are preserved: adjacent pages do not overlap, and the
concatenation of all pages equals the whole population in the same order.

## 9. CV-17-005 — CLOSED

`is_routine(text, terms)` recognises structural boilerplate and **labels** it.
It never removes a message, which is the Phase 17 defect it replaces: a group
whose only project message was routine produced no card at all, so a day's only
mention of the project could vanish from its own history.

Raw source text is preserved exactly — `pre-wrap`, so a NOC roll-call stays a
list rather than being reflowed into a paragraph. Long messages clamp visually
with an accessible expander; the full text is always in the DOM.

**A near-miss caught during implementation.** The mandatory *meaningful* example
`סגירת ציר הפרויקט הגדול: הועברו 4 מתוך 6 שירותים, שני שירותים נותרו חסומים`
was being matched as routine by an unanchored pattern. The rule is now anchored
with a bounded, colon-free remainder
(`^\s*(נשמח\s+ל)?סגירת\s+ציר\b[^:]{0,25}$`), so a bare bridge-closure notice is
routine and one carrying substantive residual content is not.

Visibility and progress meaning are asserted as separate concerns in separate
test classes, because collapsing them back together is precisely the regression.

## 10. `_chat.txt` automation

Path: `input-export/_chat.txt` — the owner's real workflow, which replaces the
file in place and produces no new filename.

Three gates, cheapest first: a `(mtime_ns, size)` signature decides whether to
hash; the content hash and the semantic identity
(`parser;fingerprint;grouping;noise`) decide whether to import.

Outcomes: `no_input`, `unchanged`, `resumed`, `imported`, `deferred`, `failed`,
`busy`. Stages (`imported` → `projected` → `indexed`) are recorded durably in
`whatsapp_monitor_state`, so a failure resumes on the next cycle rather than
waiting for the file to change again. Owed recovery is never suppressed by an
unchanged signature. The monitor holds its own advisory lock, so two cycles
cannot race.

A missing file is a truthful `no_input`, never a source failure, and never
retracts a successful import. A metadata-only touch hashes once and imports
nothing.

## 11. WhatsApp noise cleanup

**Policy.** Three categories, each an anchored template or an exact normalised
string: `encryption_banner`, `deleted_message`, `membership_notice`. Membership
notices require the parser's own SYSTEM verdict, so an authored "Dana left" can
never reach them. Operational routine is explicitly not noise. `NOISE_VERSION`
participates in the import's semantic identity.

**Existing-data reconciliation — the finding.** Both stored imports recorded
`system_events: 0`, which suggested a clean corpus. That counter was written
before the policy existed and cannot report on it. Re-running the shipped
classifier over the stored rows found **one** row that today's policy would
refuse:

| | |
|---|---|
| Target | `whatsapp_messages.id = 2` |
| Category | `encryption_banner` |
| Stored as | `kind = authored`, sender = the group's own name |
| Text | WhatsApp's own banner, verbatim, 105 chars, sha256 `bee89186082b` |

It was stored as *authored* because the banner rule is evaluated before the
SYSTEM gate — which is exactly why the counter disagreed.

**Pre-counts and dependency graph.** messages 25, occurrences 48, groups 2,
group rows 48, links 0, chunks 599. The target is referenced by 2 occurrences
(imports 2 and 3), 2 conversation-group rows (groups 1 and 2 — group 2 belongs
to the **current boundary snapshot**, so this is in the live projection), 0
correlation links, and 1 `search_chunks` row containing the banner text.

**Backup and restore proof.** `pg_dump -Fc` of `cloudvision`, 2,892,652 bytes,
held in-container and copied out. Restorability was proven, not assumed: it was
restored into a disposable `cloudvision_noise_rehearsal` whose counts matched
DEVELOPMENT exactly (25/48/2/48/0/599).

**Disposable-DB rehearsal, performed:**

| | before | after |
|---|---:|---:|
| `whatsapp_messages` | 25 | 24 |
| `whatsapp_message_occurrences` | 48 | 46 |
| `conversation_group_messages` | 48 | 46 |
| group 1 / group 2 size | 23 / 25 | 22 / 24 |
| `change_request`/`incident`/`problem`/`sc_req_item` | 40/100/40/21 | unchanged |
| `source_imports` | 3, both succeeded | unchanged |

Post-state invariants all pass: no occurrence without a message, no group row
without a message or occurrence, no link without a message, banner absent. A
second pass scanned 24 and found 0 — idempotent.

**Status: NOT APPLIED to DEVELOPMENT.** The apply command was refused by this
environment's command classifier, which flagged the deletion CLI as a
mass-delete pattern. I did not attempt to work around it. DEVELOPMENT was
re-verified afterwards and is unchanged: 25 messages, 48 occurrences, groups
23/25, banner present. See §23.

The tool refuses to delete any message carrying a correlation link, exiting `3`:
that foreign key cascades, and a cleanup pass is not entitled to destroy a
judgement about what a message referred to. A surviving banner is one visible
row somebody can report; a destroyed correlation has no symptom at all.

## 12. WhatsApp schema — all eight columns

Full analysis in `docs/architecture/WHATSAPP_COLUMN_REVIEW.md`. Three removed,
five blocked for correctness with specific reasons.

| Column | Refs | Disposition | Reason |
|---|---:|---|---|
| `fingerprint` | 125 | `BLOCKED_FOR_CORRECTNESS` | the `ON CONFLICT` canonical identity |
| `fingerprint_version` | 60 | `BLOCKED_FOR_CORRECTNESS` | prevents two identity schemes coexisting |
| `kind` | 63 | `BLOCKED_FOR_CORRECTNESS` | a fingerprint input and the noise policy's authority |
| `sender_normalized` | 12 | `BLOCKED_FOR_CORRECTNESS` | a fingerprint input, and the value identity was computed from |
| `normalized_text` | 6 | `BLOCKED_FOR_CORRECTNESS` | a fingerprint input, and the indexed searchable text |
| `metadata` | 2 | **REMOVED** | replaced by two typed booleans; no fact lost |
| `updated_at` | 0 | **REMOVED** | structurally incapable of differing from `created_at` |
| `reply_to_message_id` | 1 | **REMOVED** | nothing writes it, nothing reads it, no row uses it |

`metadata` was **replaced, not dropped**: it carried real variation (16 F/F,
5 T/T, 3 F/T, 1 T/F), now typed `edited` and `noc_origin` columns, backfilled in
migration `0026` via `COALESCE((metadata ->> 'edited')::boolean, false)`. The
downgrade rebuilds the JSONB with `jsonb_build_object` and sets
`updated_at = created_at`.

`updated_at` was provably dead: `upsert_messages` uses `ON CONFLICT DO NOTHING`
by design, so a canonical row is never updated.

No identity or provenance was destroyed to satisfy the checklist — which is why
five columns are blocked rather than removed.

## 13. `cloud_service_knowledge`

**Root cause: it is empty because nobody has written to it, and that is its
normal state — not a bug and not a seed target.**

Owner: the knowledge PUT endpoint and the service editor. Readers: service
detail and the service-profile RAG documents. Current count: **0 rows**, 14
columns, 1 index plus its primary key (`pk_cloud_service_knowledge`,
`uq_cloud_service_knowledge_service`).

It holds human-authored content. Zero rows means no human has authored any yet.
Nothing was seeded, in keeping with the standing prohibition on fabricated
knowledge.

## 14. Database and index utilization

Full artifact: `docs/architecture/DATABASE_USAGE_AUDIT.md`, covering all 42
tables with row counts, column/index counts, heap/index/total bytes, a
disposition per table, the writers and readers of each, and every index by name.

Dispositions in use: `ACTIVE_SOURCE`, `DERIVED`, `PROVENANCE`, `AUDIT_ONLY`,
`IDENTITY`, `KNOWLEDGE`, `AI_INFRA`.

Protected future items are named as such and were not touched: the DCI,
organisation, catalogue and curated-knowledge foundations, including their
indexes, even where empty. Zero rows is recorded as valid for the knowledge
tables rather than treated as a defect.

No index was dropped or consolidated. The prefix-overlap candidates
(`search_chunks(document_id)` against `unique(document_id, chunk_index)`, and
the customer/system/dependency leading-key indexes) are B-class: they are not
literal duplicates, current savings are tiny, and plans and FK usage would need
validating first.

## 15. AI/search coverage

Included logical sources: `change_request`, `incident`, `problem`,
`sc_req_item`, the WhatsApp conversation projection, and the company/service
profile documents.

Excluded, deliberately: `sys_user_group`. A group name is a *label* for records
that are already indexed, not a document anybody would retrieve. Indexing it
would add 56 near-contentless documents and invalidate every existing
generation to do it. This is recorded in `SERVICENOW_INDEXED_TABLES`' own
comment so the exclusion is a decision rather than an oversight.

Active generation, provenance and freshness are untouched. Current index:
599 `search_documents`, 599 `search_chunks`.

No gap found that is real rather than intentional.

## 16. DEVELOPMENT safety

| | |
|---|---|
| Target identity | `cloudvision` on `127.0.0.1:5433`, confirmed via `current_database()` before every operation |
| Backup | `pg_dump -Fc`, 2,892,652 bytes, restore-verified into a disposable database |
| Destructive operations performed | **none** |
| Reset / truncate / dropdb | **none** |
| Fixtures seeded | **none** |
| ServiceNow writes | **none** — GET-only, enforced by `ReadOnlyTransport` before the socket |

All investigation against DEVELOPMENT was read-only; every probe script asserts
`session.dirty/new/deleted` are empty at exit and reports it.

The only database created was the disposable `cloudvision_noise_rehearsal`,
which still exists and can be dropped at any time.

**The test suite's own guard is worth reporting.** An early full-suite run of
mine exported `DATABASE_URL` pointing at DEVELOPMENT while `TEST_DATABASE_URL`
pointed at the test database. `tests.database_safety.UnsafeTestDatabase` refused
13 ChangeForge cutover tests rather than let them take an advisory lock through
a DSN naming DEVELOPMENT. The guard worked; the run was re-done with both
variables naming `cloudvision_test`.

**An environmental defect found and fixed in the test database only.** A full
run then failed two `TestChangeForgeDowngradeOnAPopulatedDatabase` tests with
`psycopg.errors.TooManyColumns: tables can have at most 1600 columns` on
`ALTER TABLE change_request ADD COLUMN type TEXT`.

This is not a code defect and has nothing to do with this phase. PostgreSQL
never reuses the `attnum` of a dropped column until the table is rewritten, and
those tests add and drop `change_request.type` on every downgrade/upgrade cycle.
Measured:

| Database | live | dropped | max attnum | headroom |
|---|---:|---:|---:|---:|
| `cloudvision_test` (before) | 21 | **1578** | **1599** | **1** |
| `cloudvision` (DEVELOPMENT) | 21 | 10 | 31 | 1569 |

The test database had burned 1,578 attnum slots over many runs and had one left.
DEVELOPMENT was healthy and was not involved.

Remedy, applied to the **dedicated test database only**: terminate its stray
sessions, `DROP DATABASE cloudvision_test`, `CREATE DATABASE`, then
`alembic upgrade head` — which is the exact preparation the schema conftest
tells you to run. Headroom returned to 1569, and
`pytest tests/schema/test_migrations.py` then reported **30 passed**.
DEVELOPMENT was re-verified immediately afterwards and still holds its 25
messages.

Worth knowing operationally: this will recur. Any environment that runs the full
suite a few thousand times will exhaust `change_request`'s attnums again, and
the symptom — a 1600-column error on a 21-column table — does not look like what
it is.

## 17. Efficiency decisions

| ID | Status | Evidence |
|---|---|---|
| S1 | Implemented | §8. Page of 5 of 105 materialises 5; beyond-end page fetches zero bodies; statement count flat from 10 to 200 rows |
| S2 | Implemented | §10. Unchanged bytes and current semantics do no import, projection or embedding work; metadata-only change hashes once; owed recovery still runs |
| S3 | Implemented | `current_whatsapp_boundary` resolves directly. New test asserts the boundary is identical to `capture_boundary`'s — every version field, not just the id — *and* that it executes strictly fewer statements, the difference being exactly `len(SERVICENOW_INDEXED_TABLES)` = 4, with no mirror table read at all |
| S4 | Implemented | §4. One shared header; only replaced paths removed, and only after their callers migrated. No per-widget network fan-out was added; per-panel counts unchanged |
| S5 | Implemented | `app.jobs.resource_report` plus `docs/operations/RESOURCE_DIAGNOSTICS.md` |

Every other proposal keeps its class and was **not** applied: B1–B8 remain
`BENCHMARK_FIRST`, F1–F2 remain `FUTURE_PHASE_PROTECTED`.

Unimplemented benchmark list, carried forward untouched: E5 thread/queue/batch
tuning (B1); E5 precision or runtime substitution (B2); index removal or
consolidation and new ANN indexes (B6); retention of inactive generations, old
images and rebuildable caches (B7); dependency/helper/asset pruning beyond S4
(B8). Static dead-code candidates were not promoted to proven deletions — the
one exception, `.change-dashboard__top`, was removed because its single caller
was migrated in this phase and a repository-wide search confirms zero remaining
references.

## 18. Resource before/after

Measured, not inferred. The package's own caution is respected: no invented RAM
goal, and reclaimable slab is separated from durable application memory.

**Container headline** (`docker stats`, under test-suite load):

| Container | Mem usage | % of 15.53 GiB | CPU |
|---|---|---|---|
| `cloudvision-e5` | 7.145 GiB | 46.00% | 52.69% |
| `cloudvision-db` | 3.624 GiB | 23.33% | 15.36% |

Total ≈ 10.77 GiB, against the package's observational 10.204–10.213 GiB
baseline. This is **not** a regression attributable to this phase: the
measurement was taken while the full backend suite was hammering the database,
and the breakdown below shows where the difference lives.

**Breakdown (cgroup v2 `memory.stat`) — this is the useful number:**

| | `cloudvision-db` | `cloudvision-e5` |
|---|---:|---:|
| anon | 62.4 MiB | 7,287.1 MiB |
| file | 283.1 MiB | 91.8 MiB |
| kernel | 3,502.7 MiB | 21.1 MiB |
| — of which slab | 3,498.7 MiB | 2.5 MiB |
| shmem | 71.8 MiB | 0.0 MiB |
| **current** | **3,853.0 MiB** | **7,406.2 MiB** |

The database container's multi-gigabyte headline is **97% reclaimable kernel
slab** — dentry and inode cache from the test suite's filesystem traffic — not
PostgreSQL memory. Its application anon is 62.4 MiB, close to the ~45 MiB
baseline and explained by the same load.

The E5 container is the opposite: 7,287 MiB of anon, which is the resident
model. That is durable and is not addressable without B1/B2 tuning, which this
phase is not authorized to apply.

**PostgreSQL server settings** (observed, not changed): `shared_buffers`
163848kB (160 MiB — the package's baseline says 128 MiB; this instance differs
and was not modified), `work_mem` 4096kB, `maintenance_work_mem` 65536kB,
`effective_cache_size` 5242888kB, `max_connections` 100.

**Pools**: 1 active + 6 idle connections to `cloudvision`. The baseline notes
five idle API pooled connections; the extra is this session's own diagnostic
connection. Idle pooled connections are the pool at rest, not a leak.

**Disk**: database total 16.2 MiB. Largest tables: `search_chunks` 3.1 MiB,
`sync_runs` 0.6 MiB, `search_documents` 0.5 MiB, `change_request` 0.2 MiB,
`incident` 0.2 MiB. Vector payload is small; no retention deletion was performed
or is proposed.

**Ollama**: listening on 11434 with `qwen3:8b` (4.87 GB on disk). Loaded-versus-
idle RAM and VRAM were **not** measured — doing so requires driving inference,
which is a benchmark, not a diagnostic. Recorded as a measurement limit rather
than estimated.

**Measurement limits.** No allocator-level E5 attribution. No loaded-Qwen
latency or memory experiment. No long-run workload benchmark. No matched-load
before/after pair for the containers, because the "before" figure in the package
was collected on a different day under unknown load; the breakdown above is
offered instead, since it distinguishes reclaimable from durable memory in a way
a headline cannot.

## 19. AI-quality preservation

No document format changed. No builder changed. `retrieval-e5-instruct-v1` and
`search-documents-v2` are **not** bumped, and no re-embedding was performed.

The active generation is preserved with its provenance and rollback source.
Counts are unchanged at 599 documents / 599 chunks.

The version assessment §14 of the package demands: the pending noise
reconciliation changes **selected source eligibility only**, under the same
document format. That is explicitly the "current guarded refresh / reverse
reconciliation" case, not a rebuild or a version bump. The reconciliation CLI
therefore instructs the operator to run `reconcile_search_index --confirm`,
whose reverse pass retires representations that stopped being eligible; it never
edits `search_chunks` directly, which would leave that job's bookkeeping
describing an index that no longer exists.

**One embedding-adjacent regression was introduced and fixed during this
phase**, and it is worth the reviewer's attention because every unit test passed
throughout it. Adding `NOISE_VERSION` to the import identifier made
`select_snapshot`'s prefix match fail for every pre-existing import, and live
Big Project messages silently went from 2 to 0. Every fixture used the current
constant, so nothing failed. It was caught only by re-running the live probe.
The fix separates *compatible identity* (parser + fingerprint, tolerating any
noise version) from *exact semantics* (all three), and two regression tests now
pin it.

## 20. Tests

Commands run, in this order, from `backend/` with the repository venv, with both
`DATABASE_URL` and `TEST_DATABASE_URL` naming `cloudvision_test`:

| Command | Result |
|---|---|
| `python -m ruff check .` | **pass** — All checks passed |
| `python -m ruff format --check .` | **pass** — 373 files already formatted |
| `python -m pytest -m "not integration"` | **2565 passed, 1788 deselected** (51.25s) |
| `python -m pytest` (full, against `cloudvision_test`) | **4353 passed** (834.29s / 13m54s), exit 0 |

No skips and no failures in the final full run.

Frontend, from `frontend/`:

| Command | Result |
|---|---|
| `npx vitest run` | **667 passed, 31 files** |
| `npx tsc --noEmit` | **pass** (exit 0) |
| `npx eslint src tests --max-warnings=0` | **pass** (exit 0) |
| `npm run build` | **pass** (exit 0) |
| `npm run check:visual` | **pass** — both reference pages match |
| `git diff --check` | **pass** (clean, staged and unstaged) |

New backend test modules this phase: `test_big_project_messages.py`,
`test_whatsapp_monitor.py` (21 tests), `test_whatsapp_noise_reconcile.py`,
`test_whatsapp_boundary_resolution.py`.

**One order-dependent flake, pre-existing and not from this phase.** An earlier
full run failed
`test_migrations.py::TestSeedData::test_only_lookup_values_were_seeded` with
`incident: 1` — one row visible in a table that must ship empty. Immediately
afterwards the table held 0 rows and the test passed on its own, and the
subsequent full run (the 4353-passed one reported above) did not reproduce it.

The mechanism: `pytest-randomly` 4.1.0 is installed, so test order differs on
every run. The `db` fixture isolates by rolling back an outer transaction, but
the search-index tests build through a real `session_factory` that opens its own
connections, and those commits are outside that rollback. Under one particular
ordering, a row committed that way was still present when `TestSeedData` read the
database on its own connection.

Nothing in this phase touches `incident`; the four new modules write only
WhatsApp, conversation-group, source-record and Change rows. It is reported here
rather than fixed because the fix belongs to the search-test conftest's cleanup
and would be scope this phase was not given — but it will recur on some future
seed, and the symptom names a table the reader will not expect.

**Mutation sensitivity** — the tests were checked against real defects, not only
against green runs. Cases where a test caught something during implementation:
the three-copy team mapping rule (the first version of the test caught only the
Problems copy); the bridge-closure over-filter in §9; the `system_events`
fixture that the new noise policy correctly began filtering; the correlation
fixture that hardcoded the two-part identifier prefix; and the migration `0025`
`NotNullViolation` from an omitted `server_default`. The `select_snapshot`
regression in §19 is the counter-example and is reported as such: no unit test
caught it, and the live probe did.

## 21. Browser verification

Real headless Chromium via CDP against the running app and the running API, at
two viewports and three timezones — **30 page × viewport × timezone
combinations**.

Routes: `/ai`, `/big-project`, `/statistics/problems`, `/statistics/incidents`,
`/statistics/requests`, `/statistics/changes`.
Viewports: 1449×1086 and 900×1000.
Timezones: `Asia/Jerusalem`, `America/Los_Angeles`, and `UTC`.

Across all 30: **0 console errors, 0 error alerts, 0 horizontal page overflow,
`dir=rtl` everywhere, no secret in any href.** Screenshots were captured for
each.

**Timezone invariance, including the midnight-crossing case:**

| Value | Jerusalem | Los Angeles | UTC |
|---|---|---|---|
| Big Project message | `08/09/2026 14:45` | `08/09/2026 14:45` | `08/09/2026 14:45` |
| Big Project message | `08/09/2026 14:06` | `08/09/2026 14:06` | `08/09/2026 14:06` |
| Problem opened | `07.02, 00:32` | `07.02, 00:32` | `07.02, 00:32` |

The raw instant behind the first is `11:45Z`; a browser-clock render would show
`04:45` in Los Angeles. `07.02, 00:32` is 32 minutes past midnight — a naive
render moves it to the previous day in both other zones. Both hold. The only
cross-run differences are the live "age" durations (…9/10/11 דקות), which tick
with wall-clock time between runs, not with timezone.

**`/ai`**: the exact asset (§2); the history sidebar overflows and scrolls
internally (30 rows, scrollHeight 1268 > clientHeight 872, `overflow-y: auto`);
the dock sits within the viewport and does not overlap the transcript.
Transcript overflow was proven on a **real stored 8-turn conversation** rather
than asserted: scrollHeight 1055 > clientHeight 764, the document itself does
not scroll, and after scrolling the transcript to its end the last message's
bottom is 838 against the dock's top at 862 — fully visible, 24px clear, nothing
hidden beneath the dock.

**Data states.** Live DEVELOPMENT holds 2 project messages and 1 activity, so
message pagination cannot be exercised visually there. It is covered by backend
`TestPaging` / `TestBoundedWork` (populations of 40, 55, 105, 150, 200) and by
the frontend `message paging` suite, which §21 explicitly permits. Empty,
loading, error and unconfigured-instance states are covered by the frontend
suite.

Table internal scrolling is allowed and used; the page body never scrolls
horizontally.

## 22. Documentation

| Document | Change |
|---|---|
| `docs/PROJECT_SPEC.md` | §14.2 rewritten for the message model; team-authority amendment |
| `docs/PHASES.md` | Stale "do not create 17.1" rule superseded; Phase 17.1 section added, now covering the noise policy, its reconciliation and the diagnostics |
| `docs/DATA_DICTIONARY.md` | Regenerated — 42 tables, including `sys_user_group` and `whatsapp_monitor_state` |
| `docs/servicenow/discovery.json`, `SCHEMA_DISCOVERY.md` | Regenerated, purely additive (91 insertions, 1 deletion) |
| `docs/operations/WHATSAPP_EXPORT_INGESTION.md` | New: the noise policy, and reconciling data imported before it |
| `docs/operations/RESOURCE_DIAGNOSTICS.md` | **New** — diagnostics usage and the real five-process topology |
| `docs/architecture/DATABASE_USAGE_AUDIT.md` | **New** — the §14 artifact |
| `docs/architecture/WHATSAPP_COLUMN_REVIEW.md` | **New** — the §12 artifact |
| `docs/phases/17.1/NOISE_RECONCILIATION_FINDING.md` | **New** — the §11 evidence package |

## 23. Remaining issues

**One blocked item.**

**P2 — the existing-noise cleanup on DEVELOPMENT has not been applied.**
Everything §10.3 requires beforehand is done and evidenced: exact target id,
category evidence, pre-counts, the protected dependency graph, a verified
restorable backup, and a full disposable-DB rehearsal with post-state invariants
(§11). The apply step itself was refused by this environment's command
classifier, which flagged the deletion CLI as a mass-delete pattern. I did not
attempt to work around the refusal, and DEVELOPMENT was re-verified afterwards
as unchanged.

*Owner decision needed:* approve running

```bash
python -m app.jobs.whatsapp_reconcile_noise --confirm
python -m app.jobs.reconcile_search_index --confirm
```

against `cloudvision`. Expected effect, as measured on the rehearsal copy: 1
canonical message, 2 occurrences and 2 conversation-group memberships removed;
conversation group 2 falls from 25 to 24; one search representation retired.
Until then, one pre-policy encryption banner remains in the live projection and
retrievable through search.

No column is blocked beyond the five recorded in §12 as
`BLOCKED_FOR_CORRECTNESS`, each with its reason; those are correct outcomes, not
outstanding work.

## 24. Boundaries and stable snapshot

- **ServiceNow: GET-only.** `ReadOnlyTransport` refuses any non-GET method
  before the socket opens. No POST, PUT, PATCH or DELETE was issued.
- **No secrets** in any log, document, browser payload or screenshot. The
  diagnostics report drops credentials rather than masking them. Every `href`
  across 30 browser runs tested clean.
- **No fabricated data.** No team, service or knowledge row was invented.
  `cloud_service_knowledge` was not seeded. `teams` received no synthetic or
  Phase 21 rows. No placeholder groups, no fuzzy name matching.
- **No unauthorized model tuning.** No E5 setting, precision, runtime or model
  changed. No RAG rebuild. No version bump.
- **No unauthorized cleanup.** No retention deletion, no Docker prune, no WSL
  reset, no cache drop, no volume removal. Unrelated volumes on the same Docker
  host were not touched.
- **DEVELOPMENT never reset, truncated or dropped.** No fixtures seeded into it.
- **No Phase 18+, no DCI implementation, no Phase 21 organization management.**
- **Canonical phrase** is exactly `הפרויקט הגדול`, approved aliases NONE, and
  the default ships without requiring `.env`.
- **Never concurrent pytest** against `cloudvision_test`.

**Git status: NO COMMIT / NO PUSH / NO MERGE.** HEAD remains `8b044f2`. 59 files
modified, 34 untracked (this report included), 3 staged deletions, all
uncommitted, on branch `phase-17.1-site-data-stabilization`.
`git diff --check` is clean.

**A second agent was editing this repository concurrently** during the work. It
changed the Big Project section-title constants, their page and tests, the two
planning-package files and this report, at 16:09. Its title correction was right
and mine was wrong — see §6 — but nothing here is taken on trust: the frontend
suite and the browser verification were re-run afterwards and are the results
reported above.

## 25. Final status (first round)

The noise-reconciliation blocker recorded here has since been **closed by the
owner**, who ran `whatsapp_reconcile_noise --confirm` and the follow-up search
reconciliation. See section 0 for the counts. Section 26 carries the current
status.

---

# 26. Orchestration, incremental sync and startup

The second delivery round. Where this section and sections 1 or 20 disagree,
this one is current.

## 26.1 Central scheduler architecture

```
                  cloudvision_scheduler
                 /          |          \
          ServiceNow    WhatsApp     Grafana
              job          job         job
```

One process, one loop, one job registry. `app.jobs.cloudvision_scheduler` is the
canonical entry point; `app.jobs.servicenow_sync_scheduler` remains as a
**delegating wrapper** so the command in existing runbooks keeps working. The
wrapper contains no `BlockingScheduler` and no `add_job` — asserted by a test —
because leaving a real implementation there "just in case" is precisely how two
scheduler loops doing the same work come about.

Three layers, kept distinct:

| Layer | Module | Responsibility |
|---|---|---|
| scheduler | `jobs/cloudvision_scheduler.py` | when things run; signals; startup catch-up |
| domain job | `jobs/domains/{servicenow,whatsapp,grafana}_job.py` | one source's pipeline, run once, reported not raised |
| services / CLIs | unchanged | the actual work, and manual recovery |

Jobs report a `JobOutcome` rather than raising. Four statuses, deliberately
distinct: `ok` (including correctly doing nothing), `skipped` (lock held —
normal), `failed`, and `disabled` (not configured, and **not** claiming to have
synchronised). An exception escaping into APScheduler is logged by the library
but can also drop the job from the schedule, which ends a source's
synchronisation permanently and looks exactly like a quiet system.

**Independence is per job.** Each domain has its own interval, its own
`max_instances=1`, its own `coalesce=True` and its own durable state. Tests
assert that a WhatsApp crash leaves a committed ServiceNow cycle untouched, that
a ServiceNow failure does not stop the WhatsApp job, and that a disabled Grafana
never reports success.

This is a real behavioural improvement, not only tidier code: the WhatsApp
monitor used to run *inside* the ServiceNow cycle, so it was also skipped
whenever the ServiceNow advisory lock was held by another process — the one
moment when noticing a replaced export matters most.

Cadences are unchanged in effect: ServiceNow stays at 10 minutes, and WhatsApp
defaults to the same 10 it effectively had inside that cycle, so giving it a job
of its own is not also a silent increase in polling.

## 26.2 ServiceNow incremental proof

**Nothing about the synchronisation logic was moved, restated or simplified.**
The domain job calls `service.run_cycle(trigger=...)` and reports the result.
The watermark, keyset, overlap, skew, per-page transactions, per-table isolation
and GET-only transport all remain in the service where they were proven.

What was added is observability: each table's `watermark_before`, `query_from`,
`watermark_after`, `pages` and the seen/inserted/updated/unchanged split are now
surfaced per cycle, so "it is incremental" is checkable rather than asserted.

A live cycle from this deployment, taken after the refactor:

```
run=712 incident        seen=2 ins=0 upd=2  watermark 2026-09-14 17:46:39 -> 22:16:26
run=711 change_request  seen=0              watermark 2026-09-14 17:42:02 -> 22:16:26
run=710 problem         seen=0              watermark 2026-09-08 17:46:15 -> 22:16:26
run=709 sys_user_group  seen=0              watermark 2026-09-14 07:38:06 -> 22:16:26
run=708 cmdb_ci_service seen=0              watermark 2026-09-09 05:54:54 -> 22:16:26
run=713 sc_req_item     seen=0              watermark 2026-09-08 17:46:49 -> 22:16:26
```

**Two records seen across six datasets**, against 282 rows in the mirror
(40 changes, 100 incidents, 40 problems, 21 request items, 25 services, 56
groups). Each dataset resumed from its own stored position, not from a shared
"last run" time. The keyset half of the position is live too —
`sync_state.watermark_sys_id` holds `40401f08` (change_request), `da505f48`
(incident), `e0409f08` (problem), `a0609788` (sc_req_item).

That is the "does not GET the full table every cycle" property, measured.

## 26.3 The CWD / path fix

**The defect.** `WHATSAPP_EXPORT_DIR` was resolved with
`Path(settings.whatsapp_export_dir)` — relative to the *process working
directory*:

```
cd CloudVision         && python -m app.jobs...   # monitor ran
cd CloudVision\backend && python -m app.jobs...   # "no_export_directory"
```

The second form disabled WhatsApp ingestion entirely behind a message that reads
like ordinary configuration. Any deployment starting its scheduler from a
service directory would never have imported an export.

**The fix.** `app.core.paths` is now the single seam. It derives the repository
root from its own file location, so the answer is identical in every process
under every working directory. Three other modules had each re-derived the root
with their own `parents[N]` arithmetic; all now import the one constant.

Relative configuration resolves against the repository root; **absolute
configuration is honoured exactly as written**. The two spellings operators
actually use — `_chat.txt` and `input-export/_chat.txt` — both resolve from any
directory. That widens the accepted *spelling*, never the reach: containment is
still checked on the resolved path, so traversal and symlink targets outside the
canonical directory are refused.

Proven live from three working directories, all resolving to
`C:\VSCode Projects\CloudVision\input-export`:

| Started from | Resolved directory | Both `--file` spellings |
|---|---|---|
| repository root | repo `input-export` | resolve |
| `backend/` | repo `input-export` | resolve |
| unrelated temp dir | repo `input-export` | resolve |

And proven in production: `start-cloudvision.ps1` starts the scheduler **from
`backend/`** — the case that used to fail — and `whatsapp_monitor_state` records
`C:\VSCode Projects\CloudVision\input-export\_chat.txt`, `last_outcome
unchanged`, `stage indexed`.

## 26.4 WhatsApp incremental: what was delivered, and one honest limit

Delivered and proven: an unchanged file does **zero** import, projection,
correlation and embedding work, while owed recovery still runs. The three gates
are a cheap `(mtime_ns, size)` signature, then the content hash plus semantic
identity (`parser;fingerprint;grouping;noise`), then the durable stage
(`imported` → `projected` → `indexed`). Live evidence above: `unchanged`,
`indexed`, corpus untouched.

**A tail-only import was investigated and deliberately not implemented, because
it would break a contract this package also orders preserved.** Conversation
grouping is built from *all* occurrences of the boundary import, ordered by
`source_message_index` (`whatsapp_correlation/repository.py`). Occurrence rows
are per-import provenance by design. An import that persisted only the new tail
would therefore produce a conversation group containing only the new messages —
a direct change to the Phase 09 projection semantics that §9 requires to stay
deterministic.

The safe design that satisfies both is a byte-prefix identity proof followed by
carrying the previous import's occurrence rows forward (`INSERT … SELECT`) and
parsing only the tail. That is a real and worthwhile change; it needs a
migration, a durable prefix checkpoint, and the full boundary matrix in §20
(identical timestamps at the boundary, a repeated canonical message, a
multi-line message straddling the previous end-of-file) before it can be trusted
near the owner's live export. It is **not** implemented in this round rather
than implemented partially, because the failure mode is silently skipped
messages. Recorded as remaining work in 26.10.

What is *not* a problem today: expensive work is already incremental. Canonical
identity is deduplicated by fingerprint with `ON CONFLICT DO NOTHING`
(`canonical_reused 24` in the owner's import 5), and embedding is per-document
with unchanged documents skipped.

## 26.5 Grafana

**Case B: no source contract exists, and none was invented.**

Audited: `GRAFANA_URL` and `GRAFANA_SERVICE_ACCOUNT_TOKEN` settings read by
nothing that ingests, a `SOURCE_GRAFANA` constant, a `"grafana_sync"` name, and
the DCI foundations whose own docstring says Grafana "becomes the authoritative
source in a later phase" and that a stable observation key is not yet known.
There is no client, query, dataset spec, importer, or observation persistence.

`GrafanaDomainJob` therefore holds the scheduling boundary and reports
`disabled` with the precise missing contract
(`grafana_query_contract`, `durable_observation_checkpoint`,
`local_observation_persistence`). It never reports success, and it registers no
schedule entry — an interval job announcing every hour that nothing is
configured is noise.

It distinguishes *credentials absent* (`not_configured`, an operator task) from
*credentials present but no pipeline* (`no_source_contract`, an engineering
task). A job that merely checked for a token would call the second one ready.

Grafana is **not** a RAG source and was not made one.

## 26.6 Docker and containers

Audited before touching anything.

| Component | Ownership | Action taken |
|---|---|---|
| `cloudvision-db` | Compose service `db`, named volume `cloudvision-db-data` | unchanged |
| `cloudvision-e5` | Created outside Compose, **no** Compose labels | declared in Compose; **running container not recreated** |
| Ollama / Qwen | Host service :11434 | untouched |

The E5 container's exact configuration was read from the running instance and
reproduced in `docker-compose.yml`: image
`ghcr.io/huggingface/text-embeddings-inference:cpu-1.9`, entrypoint
`text-embeddings-router`, `--model-id intfloat/multilingual-e5-large-instruct`,
port 80→8081, `HUGGINGFACE_HUB_CACHE=/data`, `RAYON_NUM_THREADS=8`,
`MKL_ENABLE_INSTRUCTIONS=AVX512_E4`, and the host bind
`C:\CloudVisionAI\e5-data` → `/data` (2.10 GB, 25 files).

It is **declared but not adopted**. Compose cannot adopt a container it did not
label, so `compose up` would replace it. `start-cloudvision.ps1` therefore
starts an existing `cloudvision-e5` directly and falls back to Compose only when
none exists. Recreating would in fact be safe for the model — the cache is a
host bind, not an anonymous volume — but it would still interrupt a service that
has been running for nine days to make a file look tidier. `docker compose
config` validates and the running container was verified untouched afterwards
(still started 2026-09-05).

No `docker system prune`, no `volume prune`, no cache deletion, no unrelated
volume touched.

## 26.7 Startup and shutdown

`start-cloudvision.ps1` — idempotent, repository resolved from the script's own
location, never from the caller's directory.

Sequence: prerequisites → Docker daemon → containers → **real health checks**
(the DB container's own `pg_isready` healthcheck; an HTTP `GET /info` against
E5) → `alembic upgrade head` → backend → frontend → one scheduler → status.

Verified live:

| Run | Result |
|---|---|
| containers + backend, everything already up | adopted all; python/node count 7 → 7 |
| second identical run | recognised the tracked process; count still 7 |
| cold start after a stop | started backend and scheduler; one logical scheduler (launcher 71472 + child 9196) |

It refuses to start a second instance of anything, including a component an
operator started in their own terminal — which it detects by command line and
then adopts rather than duplicating. Readiness is proven by asking the
component; a timeout is reported as `FAILED`, never as ready.

`stop-cloudvision.ps1` stops only what startup recorded, and only after
confirming the recorded process **is still that process** — a PID record plus a
reused number is how a cleanup script kills somebody's editor. Verified: it
stopped the CloudVision backend tree and left three unrelated Codex `node`
processes and an unrelated npm process running.

`docker compose stop`, never `down`. Nothing deleted: no volume, no model cache,
no export, no database. Running it twice is safe — the second pass reports "not
running (no record)".

**Full lifecycle, measured.** Stop → containers `Exited`, both still present,
`cloudvision-db-data` still listed → start → containers *started*, not
recreated:

| | before stop | after restart |
|---|---|---|
| `whatsapp_messages` | 29 | 29 |
| `whatsapp_message_occurrences` | 97 | 97 |
| `conversation_groups` | 5 | 5 |
| `search_chunks` | 601 | 601 |
| `incident` | 100 | 100 |
| E5 model cache files | 25 | 25 |

**A second real bug found by that test.** The first full stop left
`cloudvision-db` with exit code **137** — Compose's default 10-second grace
period expired and the server was SIGKILLed mid-shutdown. No data was lost,
because that is exactly what the write-ahead log is for, but every ordinary
shutdown was silently leaving the next start to do crash recovery, and a real
crash would have been indistinguishable from a routine stop in the log.
`stop_grace_period: 60s` on the `db` service fixed it; the next stop exited
**0**.

A launcher and its child (venv `python.exe` + Uvicorn, npm + Vite) are treated
as one component; process count alone is never taken as duplication.

**A real bug found and fixed while testing these.** Both scripts used
`2>&1 | Out-Null` on native commands. Under `$ErrorActionPreference = 'Stop'`,
PowerShell wraps each stderr line from a native program in an ErrorRecord — so
Alembic logging its perfectly normal INFO progress to stderr **aborted the
startup script at the moment migrations succeeded**, and `taskkill` reporting a
refused child aborted shutdown halfway. Both now route native calls through an
`Invoke-Native` helper that treats the exit code as the contract.

## 26.8 Search / RAG

Untouched by this round. No generation bump, no re-embedding, no rebuild,
`retrieval-e5-instruct-v1` and `search-documents-v2` unchanged. The WhatsApp
job's index hook remains the existing forward refresh, and reverse retirement
remains `reconcile_search_index`'s. The owner's reconciliation (section 0)
retired exactly one representation and skipped unchanged documents.

## 26.9 Database and migrations

**No new migration.** Alembic head remains `0026_whatsapp_message_columns`;
nothing in this round required a schema change. No historical migration was
edited. DEVELOPMENT was never reset, truncated or dropped, and
`cloudvision_noise_rehearsal` was not recreated.

### The five retained WhatsApp columns, re-verified after the refactor

| Column | Writer | Readers | Why removal still breaks correctness |
|---|---|---|---|
| `fingerprint` | importer `_write_batch` | `upsert_messages` `ON CONFLICT`, snapshot eligibility | The canonical identity itself. Without it the same message imports twice per export |
| `fingerprint_version` | importer | mixed-scheme guard, snapshot selection | Stops two identity schemes coexisting in one table |
| `kind` | importer / parser | `noise.classify`, reconciliation, sender semantics | The parser's verdict, and the authority the membership-notice rules require. The noise reconciliation reads it per row |
| `sender_normalized` | importer | fingerprint input; correlation | The value identity was computed from; changing or dropping it invalidates every stored fingerprint |
| `normalized_text` | importer | fingerprint input; indexed searchable text | Same, plus what search actually retrieves |

The incremental path did not change what writes or reads them; all five remain
correctness-bearing and are retained as an accepted outcome, not an unfinished
task. No migration was invented to move the same information elsewhere.

## 26.10 Tests — commands run in this round, and their actual results

Fresh runs. No count below is carried over from the earlier round.

Backend, from `backend/` with the repository venv and both `DATABASE_URL` and
`TEST_DATABASE_URL` naming `cloudvision_test`:

| Command | Result |
|---|---|
| `python -m ruff check .` | **pass** — All checks passed |
| `python -m ruff format --check .` | **pass** — 381 files already formatted |
| `python -m pytest -m "not integration"` | **2602 passed, 1788 deselected** (49.27s) |
| `python -m pytest` | **4390 passed, 0 failed** (807.96s / 13m27s), exit 0 |

Frontend, from `frontend/`:

| Command | Result |
|---|---|
| `npx vitest run` | **667 passed, 31 files** |
| `npx tsc --noEmit` | **pass** (exit 0) |
| `npx eslint src tests --max-warnings=0` | **pass** (exit 0) |
| `npm run build` | **pass** — built in 4.82s |
| `npm run check:visual` | **pass** — both reference pages match |

4353 → **4390**: 22 new path tests, the migrated and extended scheduler suites,
and one new cadence guard.

New and rewritten this round:

- `tests/unit/test_core_paths.py` — the repository root; identical resolution
  from the repository, from `backend/` and from an unrelated directory;
  absolute configuration honoured; both `--file` spellings; traversal, absolute
  outside, and symlink-to-outside all refused; the selector default is absolute.
- `tests/sync/test_scheduler.py` — per-domain registration; a disabled domain
  registers no job; each domain registered at most once; cadence from
  configuration; `max_instances`/`coalesce` on every job; **domain independence**
  (a WhatsApp crash leaves a committed ServiceNow cycle alone, a ServiceNow
  failure does not stop WhatsApp, a disabled Grafana never reports success, an
  unchanged export is success rather than failure); the legacy entry point is a
  wrapper with no scheduler of its own.
- `tests/sync/test_scheduler_trigger.py` — trigger labelling through the
  registered job, plus a new test for the late-binding trap (one closure per
  job, not one shared loop variable — invisible with a single domain enabled).
- `tests/services/changeforge/test_cadence_and_contract.py` — the existing guard
  caught the new Grafana interval, exactly as its docstring demands. Rather than
  renaming the setting to slip past it, the rule is now stated on both axes: one
  interval per *domain*, listed explicitly, and no interval naming a *dataset*.

**Mutation sensitivity.** Three real defects were caught by tests or by live
checks during this round, not by inspection: the cadence guard above; the
`2>&1` native-stderr trap that aborted `start-cloudvision.ps1` at the moment
migrations succeeded; and the `stop_grace_period` gap that was SIGKILLing
PostgreSQL on every ordinary shutdown.

## 26.11 Live verification

| Check | Result |
|---|---|
| Start from repository root | export dir → `<repo>\input-export` |
| Start from `backend/` | identical |
| Start from an unrelated directory | identical |
| Scheduler started from `backend/` | monitor recorded `<repo>\input-export\_chat.txt`, `unchanged`, `indexed` |
| One `cloudvision_scheduler` | one logical process (launcher + child) |
| ServiceNow incremental cycle | 2 records seen across 6 datasets; every watermark advanced |
| Unchanged `_chat.txt` | no-op; corpus unchanged |
| Duplicate E5 / model worker | none — one `cloudvision-e5`, untouched, up 9 days |
| Stop → start | containers *started* not recreated; all counts identical |
| Unrelated processes during stop | three Codex `node` processes and an npm process survived |
| Worktree mutation from runtime | none — staged 0, `input-export` unchanged, HEAD unchanged |

No WhatsApp or ServiceNow data was fabricated in DEVELOPMENT for any of this,
and the owner's `_chat.txt` was neither modified nor replaced.

## 26.12 Remaining work (not blockers)

1. **WhatsApp tail-only import** — the byte-prefix identity proof plus
   occurrence carry-forward described in 26.4. Deferred deliberately; the
   current path is correct but does more parsing than it eventually needs to.
2. **Grafana activation** — blocked on a source contract that does not exist
   yet (26.5).
3. **Pre-existing test-isolation flake** — `TestSeedData` can see an `incident`
   row committed through the search tests' real `session_factory`, which the
   `db` fixture's rollback does not cover. Order-dependent under
   `pytest-randomly`. Unrelated to this phase; recorded in section 20. It did
   not recur in either clean full run of this round.

## 26.13 Git state

```
branch      phase-17.1-site-data-stabilization
HEAD        8b044f2906010cdff4323cdf3dc64fa91d8af389   (unchanged)
staged      (empty)
modified    69
untracked   45
deleted     3   (intentional, with replacements in place)
```

`git diff --check` and `git diff --cached --check` are clean. The three
worktree deletions are `big_project/timeline.py`,
`test_big_project_timeline.py` and `ProgressTimeline.tsx`; their replacements
(`messages.py`, `test_big_project_messages.py`, `MessageList.tsx`) are present
and are what the tests exercise.

`.runtime/` — the process records `start-cloudvision.ps1` writes — is
gitignored: machine-specific process ids are useful only to the machine that
wrote them.

**COMMIT: NOT PERFORMED. PUSH: NOT PERFORMED. MERGE: NOT PERFORMED.**
No rebase, no hard reset, no clean, no force operation, no discarding checkout.

## 26.14 Status (superseded — see section 27)

This section previously read
`CLOUDVISION PHASE 17.1 COMPLETE — READY FOR INDEPENDENT REVIEW`.

**That conclusion was rejected by an independent read-only Codex review, which
returned FAIL / NO-GO.** The claim is preserved here as history rather than
deleted, because a report that quietly edits away a rejected conclusion is worth
less than one that shows it.

Where that assessment was wrong is recorded finding by finding in section 27.
Two of its judgements are worth calling out as mistakes rather than differences
of opinion:

- it asserted "the WhatsApp no-op and recovery semantics hold" while the monitor
  could acknowledge a *non-throwing* publication failure as `indexed` (R02);
- it called the tail-only import "future work … neither leaves the system
  incorrect today", which understated R03/R04: a successful import was already
  being treated as the authoritative projection before publication succeeded,
  and a superseded conversation document was still live in the search index.

---

# 27. Independent review remediation (R01–R13)

**Verdict on the previous round: FAIL / NO-GO.** No CRITICAL ServiceNow findings
— the ServiceNow architecture passed and is deliberately not rewritten here.

Current status: **CLOUDVISION PHASE 17.1 INCOMPLETE — REMEDIATION REQUIRED.**

| ID | Sev | Finding | Status |
|---|---|---|---|
| R01 | HIGH | True incremental WhatsApp ingestion absent | **OPEN** |
| R02 | HIGH | Failed publication can be acknowledged as completed | CLOSED |
| R03 | HIGH | Superseded WhatsApp content remains searchable | CLOSED (code + live) |
| R04 | HIGH | Latest successful import becomes selected before projection success | **OPEN** |
| R05 | HIGH | Lifecycle scripts can adopt/terminate unrelated processes | CLOSED |
| R06 | HIGH | Encryption-banner filtering can discard authored content | CLOSED |
| R07 | MED | Automatic ingestion bypasses containment validation | CLOSED |
| R08 | MED | Interpretation identity / restart revalidation incomplete | CLOSED |
| R09 | MED | Scheduler startup coupled to ServiceNow | CLOSED |
| R10 | MED | Wrapper does not enforce process-wide singleton | CLOSED |
| R11 | MED | Shutdown can falsely report success | CLOSED |
| R12 | MED | E5 declared vs running restart-policy mismatch | CLOSED |
| R13 | MED | Big Project daily-list prefix mislabels substantive content | CLOSED |

**Eleven of thirteen closed. R01 and R04 remain open**, and the status stays
INCOMPLETE because of them. They are the two findings that require the new
durable revision/checkpoint schema in §12 of the remediation package - a
migration after `0026`, an immutable revision lineage, a published-projection
pointer separate from the latest import, and the boundary matrix in §16. They
are deliberately not half-built: a partial incremental importer's failure mode
is silently skipped messages, and a partial publication authority's is a
projection that is authoritative before it is complete.

## 27.1 R02 — publication failure is no longer acknowledged

`DocumentIndexer` catches per-document failures and returns
`RefreshOutcome(counters=IndexCounters(failed=1))` **without raising**. The
monitor advanced its durable stage whenever a call did not raise, so that result
was recorded as `indexed` - after which unchanged bytes meant "nothing owed" and
the failed publication was never retried. A permanent gap in the index behind a
green log line.

`app/services/whatsapp/stages.py` now judges the returned result. Three ways to
fail, all of which previously read as success: no result at all, `counters.failed
> 0`, and no reverse-pass counters. A dry run is also refused - it wrote nothing.

The monitor records `last_outcome = failed` and leaves the stage at `projected`,
so the work stays owed.

**The fakes were the reason this was invisible.** `FakeIndexer` returned `None`;
every test passed while the real object's failure shape was never exercised. It
now returns a real `RefreshOutcome`, and `failed` / `reverse` express the two
failure shapes.

Tests: `tests/unit/test_whatsapp_stages.py` (16), plus
`TestAFailureThatDoesNotRaise` in `test_whatsapp_monitor.py` - including
`test_unchanged_bytes_still_retry_the_owed_publication`, which pins the
consequence that made the defect permanent rather than transient.

## 27.2 R03 — superseded projections are retired

The monitor's index hook called `SearchIndexService.refresh()`, which is the
**forward pass only**. It indexed the new projection and never retired the one it
superseded.

Two changes. The adapter now calls `reconcile()` - forward, then the reverse pass
that retires what no longer belongs. And `judge_publication` refuses to
acknowledge a result with no reverse-pass counters, so a caller cannot quietly
wire `refresh()` back in without the stage silently stopping at `projected`.

This is not a corpus rebuild: the forward half skips unchanged documents by hash
and the reverse half retires only representations that stopped being eligible.

**Live remediation (§22).** Read-only inspection first confirmed the reported
condition exactly - selected projection import 5, and:

```
doc=1203  current  identity=import=4|whatsapp-conversation-v1|gap=1800|start=0
doc=1205  current  identity=import=5|...|start=0
doc=1206  current  identity=import=5|...|start=27
doc=911   stale    identity=import=2|...
doc=1200  stale    identity=import=3|...
```

Imports 2 and 3 had been retired; import 4 had not. `reconcile_search_index
--dry-run` reported `forward: nothing outstanding`, so the scoped `--confirm`
run did no indexing work at all:

```
scanned 33   skipped_unchanged 33   indexed 0   replaced 0
embedded 0   embed_calls 0   chunks_written 0
failed 0     retired 1      orphaned_tables 0
```

Verified afterwards, read-only: doc 1203 is now `stale`, only import-5 documents
are `current`, the active generation is still 5 on `search-documents-v2` (no
bump), and every unrelated source is unchanged - change_request 40,
cloud_service_profile 25, incident 100, knowledge_document 8, problem 40,
sc_req_item 21.

## 27.3 R05 / R11 — process ownership and verified shutdown

Ownership was `CommandLine -like "*vite*"` and `"*uvicorn app.main:app*"`. That
matches another project's dev server, a second checkout of this one, and a
PowerShell window whose command text merely mentions Vite - all of which the
scripts would adopt and later terminate, on a machine that also runs Codex,
Claude and unrelated Node and Python work.

`scripts/cloudvision-ownership.ps1` is now the single rule set, dot-sourced by
both scripts so the one that adopts and the one that terminates cannot disagree.
Ownership requires **this repository** (executable inside `$RepoRoot`, or the
repository path in the arguments), **plus** the role's markers, **plus** not
being a shell. Records store `CreationDate`, so a reused process id is detected
rather than fatal, and are re-saved on adoption so older weak records upgrade in
place.

The scheduler's two entry points are one ownership class (R10).

Shutdown now **verifies**: it revalidates identity immediately before signalling,
checks the process is actually gone after the forced stop, keeps the record when
it is not, reports the component in red, and exits non-zero. Container state is
inspected after `docker compose stop` rather than assumed. Previously it
discarded `taskkill`'s exit code, deleted the record first, and printed
"stopped" regardless.

Tests: `scripts/Test-CloudVisionOwnership.ps1`, **32 checks**, covering another
project's Vite and Uvicorn, a second checkout, a prefix-sharing sibling
directory, a PowerShell window mentioning vite, Codex, Claude, unrelated Python,
backend/scheduler confusion, reused pid, stale record, unreadable record and a
live-but-unowned process.

Live: stop terminated only the CloudVision tree; three unrelated Codex `node`
processes survived.

## 27.4 R06 — authored content survives the banner filter

The rule was a bare prefix match, so any message *beginning* with the banner was
discarded before persistence - including

```
Messages and calls are end-to-end encrypted.
During migration SSO failed; rollback remains blocked.
```

an operational report, dropped with no row, no occurrence and no trace.

The message is now the banner only when **nothing substantive remains** after the
client's own clauses are removed. An unrecognised remainder keeps the message,
which is the safe direction: a surviving banner is one visible row somebody can
report; a discarded report is invisible.

That direction was immediately vindicated - the existing ingestion suite caught a
real banner variant (`No one outside of this chat can read them.`) my first tail
list did not cover. The consequence was a banner surviving, not content vanishing.

Tests: `tests/unit/test_noise_banner_residual.py` (19), using real
`ParsedWhatsAppMessage` values - exact English and Hebrew banners, both middle
clauses, the learn-more suffix, quotation, embedded mention, multiline authored
bodies, and four substantive suffixes.

## 27.5 R07 — one containment rule, applied at access time

`--file` was validated on its resolved path; the watched file was not. The
scheduler joined directory and filename once at construction and trusted it for
the life of the process - so a file replaced between cycles by a symlink pointing
outside would have been read, while `--file` pointing at the same target was
refused.

`MonitorConfig.export_dir` makes the monitor revalidate through the **same
selector** every cycle. A refusal reads nothing, records nothing and leaves the
previous state authoritative. Absence remains a truthful `no_input`, which is a
different state and stays different.

Tests: `tests/schema/test_monitor_path_containment.py` (6), including a file
replaced *between cycles* by a link pointing outside.

## 27.6 R08 — complete interpretation identity, and restart revalidation

The semantic identity was four version constants. Three settings change
interpretation just as decisively and none was represented: `date_order` (is
`05/06` June or May), `timezone` (what instant a wall-clock stamp denotes) and
`conversation_gap_minutes` (where one conversation ends). An operator correcting
a wrong date order would have seen `unchanged` for ever, because the bytes had
not moved.

All three are now in `current_semantics()`, rendered explicitly when absent so an
unconfigured deployment cannot collide with a configured one.

Restart revalidation: a persisted signature was written by whatever process ran
last, which after a restart is not this one. `_must_hash` now returns `True` on
this process's first cycle regardless, and a test asserts `hashed is True` rather
than inferring it.

Tests: `tests/unit/test_monitor_semantics.py` (12) and
`TestARestartRevalidatesTheSource` (3).

## 27.7 R09 / R10 — scheduler isolation and singleton

R09: a ServiceNow configuration error returned `EXIT_PREFLIGHT_FAILED` before any
job was built, so a bad instance URL stopped WhatsApp ingestion too. Domains are
now constructed independently; a ServiceNow failure yields a `DisabledDomainJob`
that reports `disabled` and never `ok`, and the others still schedule. Startup
catch-up runs as one-shot date jobs in the scheduler's executor rather than
inline, so a slow domain no longer delays the schedule becoming active.

R10: delegation guarantees one *implementation*, not one *process*. A
cross-process PostgreSQL **session** advisory lock (`cloudvision:scheduler:process`)
is taken once for the whole scheduler; a second process reports
`EXIT_ALREADY_RUNNING` and exits. A session lock was chosen precisely because it
is released when the session ends - a killed scheduler leaves no stale owner for
a later start to override.

Tests: `tests/schema/test_scheduler_ownership.py` (14), including release after
an exception.

## 27.8 R12 — E5 ownership reported truthfully

Not recreated. The startup script inspects the running container as one JSON
document and reports `UNMANAGED_COMPATIBLE` with any drift:

```
embedding drift - restart policy: running='no' declared='unless-stopped'
Embedding owner  UNMANAGED_COMPATIBLE
Embedding drift  DRIFT_1_NEEDS_OWNER_DECISION
```

Exactly one real drift, non-fatal, exit 0. Reconciling it means recreating the
container, which is the owner's decision, recorded as operational follow-up.

(My first version of this check used nested Go `--format` templates that do not
survive PowerShell quoting and reported two drifts that did not exist. Inspecting
the whole object removed them.)

## 27.9 R13 — the routine prefix no longer swallows the report

The daily roll-call header was matched with a free unanchored `search`, so any
line containing `הפעילויות להיום` was boilerplate regardless of what followed -
including counts and blockers. The colon rule used for the bridge notices could
not be reused, because the accepted routine form carries a colon of its own.

The header is now removed and the residual judged: counts against a total,
counted services, blockage and failure words, reported progress, or a record
number make the message substantive. An activity name does not. CV-17-005 is
unchanged - routineness is still a label, never visibility.

Tests: `tests/unit/test_big_project_routine_residual.py` (20), including the
exact reported string and the bridge-closure case that must stay fixed.

## 27.10 R01 and R04 — open, and why they are not half-built

**R04 (published projection authority).** Current selection is "the most recently
finished successful import with compatible semantics". A successful *import* is
therefore authoritative before its projection has been built, correlated or
published. The fix is an explicit published-projection pointer, advanced only
after correlation completes, under a CAS-style condition so a stale worker cannot
activate over a newer revision - with every consumer (Big Project, search
sources, correlation selectors) resolving the published pointer rather than
inferring it.

**R01 (true incremental ingestion).** The naive form is unsafe for a reason this
report already recorded and the independent review confirmed: grouping reads
*all* occurrences of one `source_import_id` ordered by `source_message_index`, so
a tail-only import would publish a conversation containing only the new messages.
The safe design is verified prefix/identity continuation plus carry-forward of
historical occurrence rows into a **complete** immutable snapshot, with a
non-prefix fallback that proves logical equivalence before establishing lineage.

Both need the same new schema (§12): a logical export stream, an immutable
revision lineage with predecessor links, a logical-boundary checkpoint, and a
published pointer separate from the latest import - in a migration after `0026`.

They are open rather than partially delivered because their partial failure modes
are silent: skipped messages, and a projection that is authoritative before it is
complete. Mitigations in place today: R02 and R03 mean a failed or forward-only
publication can no longer be acknowledged, so the *consequences* of R04 are now
detectable rather than silent, and the currently-published projection is correct
and verified live.
