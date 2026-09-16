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
`.change-dashboard` (renamed in §30) overrides its own gutter to 1.25rem, so the band escaped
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

---

# 28. Final remediation: R01 and R04 delivered

Section 27.10 recorded R01 and R04 as open, on the grounds that their partial
failure modes are silent. This round implements both, and this section is the
account of what was built, what it forced, and what changed in behaviour as a
result.

**Nothing here is committed.** See §28.12.

## 28.1 What R01 and R04 turned out to require

The blocker in 27.10 was stated as a schema problem - a logical export stream, a
revision lineage, a published pointer. Building it revealed that the real
blocker was *identity*.

Message identity was a SHA-256 fingerprint over (timestamp, kind, normalised
sender, normalised body). Two consequences made incremental ingestion
impossible rather than merely awkward:

- deciding "have we already got this message" required **normalising its body**,
  so the cheap skip that makes incrementality worthwhile could not exist - every
  message had to be read and canonicalised before it could be dismissed;
- a fingerprint has no order, so there was no boundary to resume from. "The
  last timestamp accepted" cannot separate two messages inside one second.

So identity was replaced first, and everything else followed from it.

## 28.2 `source_key`: one ordered integer

```text
source_key = (epoch_seconds << 20) | ordinal_within_second
```

`epoch_seconds` is the message's own instant in UTC; `ordinal` is its position
among the messages sharing that second, counted from the start of the export
every time. Migration `0027_whatsapp_source_key`.

Three properties, and the pipeline rests on all three:

| Property | What it buys |
|---|---|
| **Deterministic** | The same export read twice yields the same keys, so reprocessing reuses rows instead of duplicating them. |
| **Ordered** | It doubles as the ingestion watermark - `source_key > :boundary` is an index scan, not a comparison of hashes. |
| **Exact within a second** | The boundary falls *between* two messages of one second rather than through them, which a timestamp watermark cannot express. |

Size, measured rather than asserted: the fingerprint was 64 hex characters per
row (`avg(length(fingerprint)) = 64` on the live corpus). At the million-message
scale this system is now designed for that is ~64 MB of text before its index,
against 8 MB of ordered integers.

## 28.3 The seven columns

`0027` removed all five columns the earlier review had recorded as
`BLOCKED_FOR_CORRECTNESS`, plus two more:

| Column | Why it could go |
|---|---|
| `fingerprint` | `source_key` is the `ON CONFLICT` target now. |
| `fingerprint_version` | It existed to stop two identity schemes coexisting; a structural key cannot be computed two ways. |
| `kind` | A pure function of `sender_raw` - the parser *defines* it as `SYSTEM if sender_raw is None`. Reconstructed wherever needed, including in `0027`'s downgrade. |
| `sender_normalized` | A lower-cased copy of `sender_raw` in every row. |
| `normalized_text` | The same, for `message_text`; `normalize_body` is applied at read time. |
| `message_timestamp` | The key's high bits. Verified against the live corpus: zero rows carried a fractional second. |
| `edited` | `false` in every row, read by nothing. |

`docs/architecture/WHATSAPP_COLUMN_REVIEW.md` has been updated rather than left
contradicting the schema: the original analysis is kept as the record of what
was decided and on what evidence, under a banner explaining which premise
stopped holding. The migration guard in `tests/schema/test_migrations.py` was
inverted to match (`test_the_seven_columns_0027_removed_are_gone`).

## 28.4 R01 — ingestion is incremental

`whatsapp_sync_state.last_source_key` is the boundary. Ingestion reads it by
default, and skips everything at or below it **before** noise classification,
normalisation or any database contact:

```text
key <= watermark  ->  skipped_historical += 1, nothing else happens
key >  watermark  ->  classify, normalise, store
```

`ImportStats.skipped_historical` is what makes "this was incremental" checkable
rather than claimed, and it is printed by the CLI and returned by the upload
endpoint. `ImportStats.reconciles()` was extended so nothing can vanish:
`occurrences + filtered + skipped == logical_messages`.

## 28.5 R04 — the boundary commits with the rows

Each page of new messages commits its canonical rows, its occurrence rows **and**
the watermark advance in one transaction. The advance is conditional
(`WHERE last_source_key IS NULL OR < :to`), so a stale worker cannot drag the
boundary back.

That is the whole of R04's atomicity guarantee, and it is what
`TestACrashMidExport` distinguishes: a run killed between pages leaves a
boundary naming exactly the rows that survived, so the next run resumes there.
Publishing all pages and advancing once at the end would have had two failure
modes this does not - reprocessing after a crash, and (far worse) a boundary
that moved without its rows, which would declare messages ingested that are not
there and skip them for ever.

Search acknowledgement is tracked separately (`search_acked_source_key`), so a
batch whose database work committed and whose indexing failed leaves owed work
rather than rolling the database back.

One `whatsapp_ingest_batches` row per ingestion records status, the boundary
before and after, what it stored, what it skipped, and the file it read. That is
the provenance that used to be an occurrence row per message per export.

## 28.6 A defect found while testing R01, and the fix

The first implementation resumed the within-second ordinal *after* the
watermark's own ordinal, reasoning that the tail of one export and the head of
the next can share a second.

That is right for a stream of new messages and wrong for the only stream that
exists. A WhatsApp export is cumulative: it always replays the conversation from
the beginning. So the first message the reader saw in the watermark's second was
the message already stored under ordinal 0 - and resuming at ordinal 1 gave that
same message a brand new key. It was therefore *above* the watermark, the skip
never fired, and it was stored a second time.

Found by `TestACrashMidExport::test_the_next_run_resumes_rather_than_restarting`
reporting `skipped_historical == 0` where 1 was expected. The ordinal is
positional now - the Nth message of that second as the file lists them, counted
from the start of the file every time - which makes a key a pure function of the
export's own content and order. `OrdinalAssigner.resuming_after` is gone.

## 28.7 §25 — the regression incremental ingestion would have caused

**This is the most important thing in this section.** An import now records only
the messages it *introduced*. Conversation grouping read *one import's*
occurrences - which was the whole conversation while every import carried the
whole export.

Left alone, after the second upload the projection would have been the last
upload's tail. The Big Project page and the search index both read that
projection, so a year of history would have disappeared from both, silently,
with every count looking plausible.

Grouping now reads the canonical message stream ordered by `source_key`,
deduplicated on the message (`DISTINCT ON`). Three consequences:

- the projection spans every import, which is what "the conversation" now means;
- one canonical message belongs to exactly one conversation - a *stronger*
  guarantee than the repeat-conflict reconciliation it replaces;
- a rebuild deletes every group of its algorithm version rather than only the
  current import's, or each upload would leave a complete copy of the corpus's
  groups behind for ever.

Proved end-to-end by `TestTheProjectionKeepsItsHistory`, which runs the real
importer and the real correlation service twice and asserts the whole
conversation is still projected.

## 28.8 Behaviour changes the owner should know about

Each of these is deliberate, and each is a consequence of the identity change
rather than a preference.

1. **Two identical lines in one export are now two messages**, where the
   fingerprint made them one row with two occurrences. Declaring two lines "the
   same message" requires comparing their bodies, and R01's skip path must reach
   its verdict from the key alone. Cross-export deduplication is unaffected.
2. **The fingerprint-migration gate is gone** - `--allow-fingerprint-migration`,
   `FingerprintVersionMismatchError` and `distinct_fingerprint_versions()`. They
   prevented two identity schemes coexisting; a structural key cannot be
   computed two ways, so the mixture they guarded against is unconstructible.
3. **The projection is no longer scoped to one import** (§28.7).
4. **`occurrences_scanned` and `canonical_messages_seen` now agree**, because
   the grouping stream is one row per message. Both are kept: they would diverge
   again the moment that stopped being true.
5. **The export monitor no longer polls the file at all** - see §29, which
   supersedes what §37 first delivered. The `(mtime_ns, size)` fast path is gone
   (`0028_monitor_signature` dropped the two columns that recorded it), and so
   is the hash-every-cycle rule that briefly replaced it.

## 28.9 Upload, UI and orchestration

**Upload** (`POST /api/knowledge/whatsapp/import`, and the WhatsApp card in the
Knowledge Sources popup). The body is the file itself - a `File` is a `Blob`, so
no multipart dependency was added. It streams to a temporary file beside the
export, refuses anything over 256 MB while streaming, requires the bytes to
decode as UTF-8 and the parser to find at least one message, and only then
replaces `_chat.txt` atomically. **A refused upload changes nothing**, which the
response says explicitly. There is no filename parameter, so traversal is
impossible rather than filtered. The response is counters only - no message
text, no sender, no path.

It also **re-groups the conversation before returning**, and that is not an
optimisation. An import creates a new `source_imports` row, and every reader
resolves the projection as "the newest eligible import's groups" - so the moment
the import commits, the boundary points at an import with no groups yet, and the
Big Project page is empty until the scheduler catches up. That window is
precisely when somebody who has just uploaded a year of conversation is looking
at the page. Grouping is database-only, so this is bounded work and it is the
same work the scheduler would have done. Search indexing is left to the
scheduler, because it needs the embedding service; `projected: false` in the
response says so honestly rather than failing the upload.

**Big Project page**: the activities column is wider (4fr/6fr, was equal), the
table no longer scrolls inside its own box, the activity name is shown in full
rather than clamped to two lines behind a `title` tooltip, the `מקור ההתאמה`
column is gone (it printed the same value on every row; the page states the
project's terms once, above both sections), and a **sender filter** was added -
server-side, over the whole qualifying population, with its own empty state so a
filtered-out result does not read as "the project has no data".

**Startup**: `.\start-cloudvision.ps1 -Restart` stops this repository's
processes and starts them again. It delegates to `stop-cloudvision.ps1
-KeepContainers` rather than killing anything itself, so the same ownership
rules apply - nothing on this machine that is not CloudVision is touched, and
PostgreSQL and E5 keep running. If something refuses to stop, nothing is
started. The default remains *ensure running*.

## 28.10 Tests

Final state, both suites run to completion after the last change:

```text
backend   4575 passed, 0 failed, 0 errors, 0 skipped   (pytest, cloudvision_test)
frontend   679 passed, 0 failed                        (vitest)
ruff check / ruff format / eslint / prettier / tsc --noEmit   all clean
```

Suites added:

| Suite | What it pins |
|---|---|
| `tests/schema/test_whatsapp_incremental_ingestion.py` | The successor-export skip, the boundary, batch records, crash-mid-export recovery, and projection continuity across uploads. |
| `tests/schema/test_whatsapp_upload_api.py` | Acceptance, incremental re-upload, and five refusals - each asserting the existing export is untouched byte for byte. |
| `tests/schema/test_whatsapp_sync_state.py` | The watermark's forward-only rule and the separate search acknowledgement. |
| `tests/unit/test_source_key.py` | Encoding, ordering, and that the same export read twice yields the same keys. |

Existing tests: a measured **145 failures across 12 files** at the start of this
round, every one of them a fixture or assertion written against the old schema.
All were brought back.

Where a test asserted a state the new architecture cannot represent - an undated
message, a duplicate fingerprint, an occurrence reaching the grouper with no
timestamp, one canonical row in two conversations - it was replaced by a test of
the constraint that makes the state impossible, with the reasoning recorded in
the test itself rather than deleted quietly. Those rewrites are listed in §28.8,
because each one is a behaviour change and not merely a fixture repair.

Three deserve naming, because they are contracts rather than fixtures:

- **`test_every_write_path_names_a_cloudvision_owned_thing`** is the source
  boundary, asserted against the route table so that a comment saying "read
  only" cannot outlive the commit that adds a write endpoint. The upload
  endpoint trips it, so it is listed there *with its justification* rather than
  excused - and a companion test now asserts the endpoint declares no request
  body and no parameters, so nothing can be authored through it. Bytes in, and
  every stored message comes out of the parser.
- **`TestOverlappingExports`** asserted "five real messages, eight appearances".
  It is five and five now: the repeated portion is skipped rather than
  re-recorded. That assertion *is* the compaction R01 delivers.
- **`test_the_retry_replays_positions_without_duplicating_them`** used to see
  `occurrences_existing == 2` - the retry re-offered the first two messages and
  the upsert absorbed them. It now sees `skipped_historical == 2` and
  `occurrences_existing == 0`, because the first page committed its rows and the
  watermark together, so the retry *resumes* instead of replaying. The end state
  is identical and still asserted; the work done is not.

## 28.11 What is not done

- **The delta preprocessor as a separate streaming stage (§13)** was not built
  as a distinct stage. Its substance - never reading what is already held - is
  delivered by the watermark skip inside ingestion.
- **DEVELOPMENT is still at `0026`**, deliberately. See §28.13 for why, and for
  the sequence that applies it.

## 28.12 Git state

Nothing was committed, pushed, merged or rebased. No `reset --hard`, no `clean`,
no destructive checkout. The working tree holds the implementation and the
staged diff is empty. `HEAD` is unchanged at `1bd1abd`.

ServiceNow remained strictly GET-only: no code path added here reaches it at
all. No unrelated process was stopped.

## 28.13 DEVELOPMENT is deliberately still at `0026`

`0027` and `0028` have **not** been applied to DEVELOPMENT. That is a decision,
not an omission, and there are two independent reasons.

**A migration is not undone by discarding the working tree.** The instruction
for this round was to leave the implementation uncommitted and reviewable. Code
in that state can be inspected, changed or thrown away; a migrated database
cannot. Applying `0027` now would produce a system whose database only the
*uncommitted* code can read - so reverting the code, which is supposed to be the
safe move, would be the thing that breaks it.

**The application is running on the previous code.** At the time of writing,
this repository's backend (port 8000), frontend (5173) and scheduler are up, and
they were started before these changes. Their models still select `fingerprint`,
`kind`, `message_timestamp` and the rest. Dropping those columns underneath them
would break every WhatsApp query in a running system, immediately.

The migration itself is proven. `tests/schema/test_migrations.py` takes a
populated database down to `0025` and back up through both `0026` and `0027`
with rows present, and asserts that every canonical identity, sender and
provenance boolean survives the round trip - including that `0027`'s downgrade
reconstructs `kind` exactly, from the only thing that ever decided it.

### The sequence, when the owner is ready

Code and schema must move together, so this is one operation rather than two:

```powershell
# 1. Back up the tables the migration rewrites. Outside the repository.
docker exec cloudvision-db pg_dump -U <user> -d cloudvision `
  -t whatsapp_messages -t whatsapp_message_occurrences `
  -t whatsapp_monitor_state -t source_imports `
  > "$env:USERPROFILE\cloudvision-whatsapp-pre-0027.sql"

# 2. Stop the application. Containers keep running.
.\stop-cloudvision.ps1 -KeepContainers

# 3. Commit (or otherwise make current) this working tree, then:
cd backend; .\.venv\Scripts\python.exe -m alembic upgrade head   # -> 0028

# 4. Start again on the new code.
cd ..; .\start-cloudvision.ps1
```

DEVELOPMENT holds 29 canonical messages, so the migration is a matter of
seconds. After step 3, `source_key` is expected to be present, unique and
`NOT NULL` on all 29 rows, and `0027` raises rather than proceeds if the backfill
leaves a NULL or produces a collision - the check is in the migration, not in a
runbook step somebody has to remember.

Nothing in this round wrote to DEVELOPMENT. Every test in this report ran
against `cloudvision_test`.

---

# 29. Idle scheduler cycles no longer read the export

§37 of the earlier round removed the `(mtime_ns, size)` fast path and made every
scheduler cycle hash the watched export. That closed a real hole and opened a
worse one at scale, and this section replaces it.

## 29.1 Why hash-every-cycle was wrong

It was correct and unaffordable. The export this system is designed for holds a
million-plus messages; re-reading it every ten minutes to rediscover that
nothing had happened is the entire cost of the job, paid indefinitely, for
nothing.

It also solved a problem that had stopped existing. The fast path had to detect
*file replacement* because a file appearing on disk was how a new export
arrived. That is no longer how they arrive: the owner supplies exports through
the Knowledge Sources upload, which validates, imports and records what it did.
Polling for an event that now announces itself is work with no reader.

## 29.2 The three positions, and why the third is right

| | Idle-cycle cost | Why it changed |
|---|---|---|
| `(mtime_ns, size)` signature | one `stat` | a timestamp-preserving replacement of equal length was invisible; the hole could only be *bounded*, by re-hashing every six hours |
| hash every cycle (§37) | a full read of the export | correct, and unaffordable at the designed scale |
| **upload-triggered (now)** | two indexed row reads | the upload is the event, and it records what it did |

## 29.3 What a cycle actually does

The durable question is asked first, and answered without the file:

```text
stage != indexed                      -> resume the owed stage
watermark > search_acked_source_key   -> the index is behind; refresh it
otherwise                             -> unchanged, nothing read
```

Neither signal involves the filesystem. The second is the one that matters for
recovery: an upload commits its rows and advances `last_source_key`, and
`search_acked_source_key` only moves when an index refresh is *judged*
successful - so a crash, a restart, or an embedding service that was down leaves
the two apart, and the next cycle picks the work up from that fact alone.

`acknowledge_search` existed from the R04 work and had no caller. It has one
now, written only after `judge_publication` accepts the refresh, so a refresh
that failed for every document leaves the debt standing.

## 29.4 When the file *is* read

Two cases, both rare and both genuinely requiring the bytes (`_needs_the_file`):

- **nothing has ever been imported** for this path - the one-time bootstrap,
  which ends as soon as a hash is recorded;
- **the interpretation moved** - `date_order`, timezone, conversation gap,
  parser, fingerprint or noise version. An operator correcting a wrong
  `WHATSAPP_EXPORT_DATE_ORDER` must not be told `unchanged` for ever because the
  file did not move.

Neither is a poll, and neither happens on an ordinary cycle.

## 29.5 The upload closes the loop

The monitor stopped discovering arrivals, so the upload had to start recording
them. After a successful upload the endpoint writes `whatsapp_monitor_state`:
the content hash, the current semantics, the import id, and the stage it
actually reached - `projected` when re-grouping succeeded, `imported` when it
did not. The next scheduler cycle therefore owes exactly the index refresh and
nothing more.

That write is deliberately not fatal to the upload. If it is lost, the watermark
still says the index is behind, so the owed publication is rediscovered anyway -
which is the point of having two independent signals rather than one.

## 29.6 What this gives up

**A file dropped into `input-export/` by hand is no longer discovered
automatically.** That is the trade, stated plainly. Two supported ways to supply
an export remain, and both are cheap:

```powershell
# the Knowledge Sources page, or:
python -m app.jobs.ingest_whatsapp_export --confirm
```

`test_a_file_replaced_by_hand_is_not_discovered_by_the_scheduler` pins it, so
the behaviour is documented in the suite rather than discovered in production.

## 29.7 The test that proves it

`TestAnIdleCycleDoesNotReadTheExport` instruments the filesystem rather than
trusting a flag the code sets about itself: `Path.open` and `Path.stat` are
patched to record and refuse any access to the monitored path, and an idle cycle
must complete with **no attempts at all**. Three cases are covered - a
long-running instance, a restarted one, and one with owed indexing discovered
purely from the watermark.

This module has changed direction twice, so the guarantee is pinned by
observation rather than by assertion about intent.

# 30. The shared page layer, and the Big Project table that stopped truncating

The owner made three frontend edits by hand while this phase was paused, and
they are the starting point of this section rather than something it reviews.
All three are preserved exactly. The work here is the cleanup they imply and
one defect they exposed.

## 30.1 What the owner changed

A project-wide replacement of `change-dashboard` with
`all-dashboards-and-big-project`, and four page roots moved onto it:

| File | Was | Is |
| --- | --- | --- |
| `IncidentsPage.tsx` | `page-frame dashboard` | `page all-dashboards-and-big-project` |
| `ProblemsPage.tsx` | `page-frame dashboard` | `page all-dashboards-and-big-project` |
| `RequestsPage.tsx` | `page-frame dashboard` | `page all-dashboards-and-big-project` |
| `BigProjectPage.tsx` | `page bp-page` | `page bp-page all-dashboards-and-big-project` |

plus `max-width: 96rem → 105rem`, `.bp-page { padding-top: 0.5cm }` and
`.bp-terms { max-width: 105rem }`.

The intent is stated plainly: the statistics dashboards and Big Project are one
family and should share a page width and a background. They now do - all five
render at `max-width: 1680px` on the same seven-layer halo, measured in Chrome.

**Nothing in that visual result was changed here.** The rendered-background gate
(`npm run check:visual`, real Chrome against the golden references) passes for
`/statistics/changes` and `/ai`, and the five page frames were measured
individually.

## 30.2 Why the class could not stay where it was

The replacement produced the right appearance and the wrong filing. Every rule
keyed on the class lived inside a stylesheet section headed *Change dashboard*,
described as "this page's" measure and "this page's" gutter - a shared
foundation documented as one route's private property. The next person to widen
the Changes dashboard would have widened four other pages without knowing.

So the rules moved, without one of them changing:

- a new top-level section, **The shared dashboards-and-Big-Project foundation**,
  placed above every page section, naming the five consumers and stating that
  the layer is frozen;
- the frame, the `panel__header` alignment, the chart caption and the three
  recharts treatments, and the whole `:has()` atmosphere, moved into it;
- `padding: 1.1rem …` and a `padding-top: 0` some 2,500 lines apart merged into
  one `padding: 0 var(--page-gutter) 2.5rem`, which is the value that was
  already computed;
- what remained of the old Phase 16.1 section - the shared `TimeRangeSelector`
  custom-range layout - got its own banner instead of being orphaned.

**The relocation is provably cascade-neutral.** Every moved selector carries
strictly higher specificity than its only competitor (`.panel__header` 0-2-0 vs
0-1-0, `.chart__caption` 0-2-0 vs 0-1-0, `.app-shell:has(…) .app-shell__content`
0-3-0 vs 0-1-0, `.panel`/`.lifecycle` 0-2-0 vs 0-1-0), and no equal-specificity
rule for any of them exists anywhere in the file. Specificity decides these,
not source order, so moving them earlier cannot change an outcome.

Two names went the other way. `.all-dashboards-and-big-project__analytics` was a
BEM element hung off a block five routes mount, for a row only one of them has;
it is now `.changes-analytics`, which is also the page-specific escape hatch the
frozen layer is meant to be extended through. And `CHANGE_DASHBOARD_QUERY_ROOT`,
a React Query cache-key namespace with nothing visual about it, had been swept
up by the rename; it is now `"change-dashboard-queries"`.

## 30.3 The Big Project activity table

The defect: `.bp-table` was `table-layout: fixed` - one 30% share for the name
and seven equal tenths for everything else - and every cell was
`white-space: nowrap`. A `td` overflows visibly by default, so a value wider
than its tenth neither wrapped nor clipped. It ran out of its cell and, in an
RTL page, straight across the column beside it.

Measured on the live page with the old rules put back at runtime: **four cells
per two rows overflowed, the worst by 42px** - `Container Registry` printed
across its neighbour in a column 79px wide that needed 121px.

The fix is entirely inside Big-Project-only selectors. `.bp-table` became
`table-layout: auto`; the cell rule became `white-space: normal`,
`overflow: visible`, `text-overflow: clip`, `overflow-wrap: break-word`,
`min-width: 0`, `vertical-align: top`. `.bp-table__name` keeps
`overflow-wrap: anywhere` - it is the column that should give way - and the two
planned-window cells carry a new `.bp-table__when` so a date never breaks in
half. `.all-dashboards-and-big-project` was not touched.

**One property in the conceptual list was deliberately left out.**
`word-break: break-word` looks like `overflow-wrap`'s twin and is not: it also
drops a column's intrinsic minimum to a single character, and automatic layout
then hands the column less than its content needs. With it in place the number
column measured 83px against the 89px `CHG0030072` requires, and the record
number split across two lines - a value made *less* readable by the rule meant
to keep it readable. Removed; the number fits on one line again.

After, on the same page and the same data: **0 cells overflow, 0 cells spill
past their box, 0 computed `nowrap`, 0 computed `ellipsis`, no inner horizontal
scrollbar, no sideways page scroll.** The owner's own example value renders
complete on three lines in a 230px cell at an unchanged 13.76px, the row growing
to 81px, without touching the column beside it.

## 30.4 What now fails if this is undone

`tests/SharedLayoutContract.test.tsx` - 13 assertions in two groups. jsdom does
not lay out or paint, so the layout half is read out of the stylesheet, which is
how this repository already tests the palette and the chart motion.

The shared layer: all five pages mount it; the frame is declared once, not in
two places; it sits above the Changes section rather than inside it; it carries
the background; it grows no `__` element for one page's furniture; and its name
is not reused for anything that is not a layout class.

The table: the cell rule wraps and does not ellipsise; `word-break` is absent
and the test says why; the layout is automatic; the name may break a long token;
a date may not; both planned-window cells carry the class; a long name arrives
complete with no `title`; and the table is in no scrolling box of its own.

# 31. Closing the independent Codex acceptance review (F01-F10)

An independent review failed Phase 17.1 with ten findings, several reproduced
directly against PostgreSQL. This section records what each one actually was,
what changed, and what now fails if it comes back. Nothing here was closed by
adjusting a test to match the behaviour the review objected to; where a test did
change, it is because the contract it described was the defect.

## 31.1 F02 - a successful ingestion became the current projection

**The defect.** Every current reader resolved the projection as *the most
recently finished successful WhatsApp import*. Under incremental ingestion an
import is the **new messages only**, so the newest import's groups are the last
upload's tail - and an import that had been ingested but not yet grouped had no
groups at all. The review reproduced it exactly: one accepted projection with a
message visible, a successful ingestion whose grouping was withheld, and the Big
Project page went from one message to zero. Nothing had been deleted; the
selector had moved.

**The fix.** A third boundary, `whatsapp_sync_state.published_source_key`, which
advances **only when a grouping run commits**, in the same transaction as the
groups it names. Ingesting says bytes are stored; publishing says they are
grouped and readers may resolve them. Every consumer was rewired -
`big_project/messages.py`, `search/sources.py`, `search/freshness.py`,
`search/generations.py`, `search/reconciliation.py` - and none of them selects
by `source_import_id` any more. The import id stays on the row as provenance.

`sync_state.publish` refuses to publish past what has been ingested.

## 31.2 F03 - search acknowledged a boundary it had not indexed

**The defect.** The monitor indexed a projection, then read the *current*
ingestion watermark to decide what it had just indexed. With an upload landing
concurrently that acknowledged 120 for work covering 100, and the twenty
messages in between were never indexed and, the acknowledgement having passed
them, never owed again.

**The fix.** The target boundary is captured **before** the refresh starts and
that exact value is acknowledged. `sync_state.acknowledge_search` additionally
refuses anything above `published_source_key`, so a caller that forgets cannot
do damage. The three boundaries are ordered `acked <= published <= last` and the
ordering is enforced rather than assumed, which makes each stage derivable from
durable numbers: `published < last` is an owed projection, `acked < published`
is an owed index refresh, and the second can never run ahead of the first. The
monitor's recovery now rolls back to `imported` when a projection is owed, so
`INGESTED -> SEARCH ACK` is unreachable.

## 31.3 F01 - grouping was not incremental end to end

**The defect.** The importer skipped history efficiently and everything
downstream did not. A run scanned the whole canonical stream, normalised all of
it, deleted **every** group of the algorithm version and recreated them. The
review measured `old_scanned=4, successor_scanned=5, groups_deleted=1,
groups_created=2, unchanged_old_keys_retained=False`.

**The fix, in four parts.**

*Identity.* `Conversation.key` was
`import=<id>|<version>|gap=<n>|start=<position in that import>`. Both the first
and last components move on every upload, so a conversation nobody had touched
was deleted and recreated under a new key each time. It is now
`<version>|gap=<n>|start_key=<source_key of its first message>` - global,
ordered, content-derived. A conversation nothing changed keeps its identity for
ever; one that gains messages at its end keeps it too.

*Append.* An ordinary run reads only what is above the published boundary, plus
**the tail group** - two indexed lookups. Burst grouping seals every
conversation except the last behind a silence that later messages cannot reopen,
so the tail is the entire historical context an append needs. The tail is
extended in place; new conversations are inserted; nothing is deleted.

*No-op.* A run whose published boundary already covers everything ingested
returns having scanned, grouped, correlated and published nothing. An exactly
repeated upload used to rebuild the corpus.

*Correlation.* An append compares links only for the messages in the
conversations it actually recomputed. A global desired/owned comparison is
correct only for a global recomputation, which is what a rebuild passes.

`run(rebuild=True)` is the deliberate whole-corpus path, and the only one that
deletes groups.

## 31.4 F04 and F08 - the upload destroyed the export before importing it

**The defect.** `upload.accept` replaced the canonical `_chat.txt` *before*
ingestion was attempted. A file that parsed and then failed to import left the
system with no good export and an unusable new one - while the error message
said nothing had changed. Separately, the destination was computed rather than
supplied, which was believed to settle traversal; it does not, because a symlink
or junction at the computed path leads somewhere else and `os.replace` follows
it.

**The fix.** `stage -> validate -> (ingest, project, publish) -> promote`. The
candidate lives under `input-export/.staging/` with a manifest beside it until
it has actually been published; `promote` is a separate call. Every failure
before it leaves the canonical file byte-for-byte as it was, and the API says so
truthfully in `stage` and `canonical_replaced` rather than asserting it. Every
path this module writes to is resolved through its reparse points and proved to
lie inside the configured export root.

One writer lock, `cloudvision:whatsapp:writer`, spans the whole transition
including the filesystem promotion, because the canonical file and the published
boundary are two halves of one fact.

## 31.5 F05 - ownership claimed Notepad as the frontend

**The defect.** Ownership required "the repository path appears somewhere in the
command line **and** the role's marker appears somewhere in the command line".
The review pointed `notepad.exe "C:\...\CloudVision\notes-vite.txt"` at it and
both halves matched - on text inside a filename. Shutdown would have killed the
owner's editor. Separately, the forced `taskkill /F` was sent on the strength of
a check made *before* a fifteen-second wait, which is exactly the window in
which Windows reassigns a process id.

**The fix.** The command line is parsed into an argument vector using Windows'
own quoting rules, and each role declares a real identity: the process image,
this checkout's program (the venv interpreter, or this repository's own Vite
launcher, compared as resolved paths), and the argument shape (`-m` *immediately
followed by* `uvicorn`, plus the literal `app.main:app`). Editors and shells are
never a component. `Assert-StillOwned` runs before **every** signal, the forced
one included, and the record binds role, id, creation time, image and executable.

The suite went from 32 to 55 checks and includes the Notepad reproduction, the
unrelated Claude and Codex Node processes, another checkout's Vite, the system
Python running this backend's command line, and reused process ids.

## 31.6 F06 - two semantics identities, and the upload erased the evidence

**The defect.** The monitor built a seven-field identity; the importer built a
three-field one, and the importer's was the one stamped on the ingestion
boundary - so a timezone or date-order change was invisible to the comparison
that matters most. The upload then *overwrote* the recorded identity with the
current settings on every upload, turning the drift detector into a drift
eraser.

**The fix.** One definition in `app/services/whatsapp/semantics.py`, built from
settings by every entrypoint through `semantics_from_settings`. Version
constants are read at call time rather than bound as default arguments, so a
bump is observable. A drift is refused before anything is mutated and the
recorded identity is left alone. `--reinterpret` (§31.9) is the way out.

## 31.7 F07 - a timestamp regression minted a duplicate identity

**The defect.** `T`, `T+1`, `T` gave the first and third messages ordinal 0 of
the same second: one identity for two different messages. The upsert would treat
the later as a repeat, the watermark would skip it, and a line would be lost
silently.

**The fix.** Source order must be non-decreasing, and it is validated over the
whole file *before* anything is written - not in the ingest loop, which
publishes a page at a time and would discover the problem with rows already
committed. The refusal names the position and both instants.

## 31.8 F09 - the upload imported on selection

**The fix.** Two calls. `POST /knowledge/whatsapp/validate` stages and reports
what importing would do, changing nothing; `POST /knowledge/whatsapp/import`
takes the candidate's digest as a confirmation token and is the only call that
mutates. A token that does not match what is staged is refused. The browser
shows what the file holds and what would change, and offers confirm or cancel,
inside the existing visual design.

## 31.9 F10 and §12 - documentation, and a way out of a drift

`WHATSAPP_EXPORT_INGESTION.md`'s guarantees table asserted `UNIQUE(fingerprint)`
and per-import occurrence growth, neither of which had been true since this
phase; it now describes `source_key`, the three boundaries, staging and
confirmation, and marks the superseded design as history rather than guidance.
`WHATSAPP_CORRELATION.md` describes publication authority, stable identity,
append-not-rebuild and affected-context correlation.
`RUNTIME_ORCHESTRATION.md` documents what ownership actually requires.

`ingest_whatsapp_export --reinterpret` is the documented operator path out of a
semantics drift. It prints what it costs - a new identity for every message, a
whole-corpus regroup, a republish, and *both readings left in the table* - and
refuses to act without `--confirm`. It is never scheduled.

## 31.10 Two defects this remediation found in itself

**A read that took a row lock.** `sync_state.current` went through the
create-on-first-use helper, which writes. It is called from every Big Project
render and every search build, so a reader queued behind any ingestion
transaction holding that row. It surfaced as a hang between a test's open
arranging session and the indexer's own session; the production shape is a page
blocking behind a long import. Reads now take the row as it is, and an absent
row is an answer.

**Four copies of one conversation.** Migration 0029 failed on the live database:
the unique identity index could not be created because one conversation had four
group rows - the same first message, 22 then 24 then 24 then 26 members, one per
upload. That is the accumulation the old import-scoped identity produced, made
visible for the first time by an index that refuses it. The migration now
collapses the copies, keeping the most complete one, and rewrites the stored
`conversation_key` to the new format so it matches the columns beside it. The
failure was clean: transactional DDL rolled back and DEVELOPMENT stayed at 0028
with every row intact.

> **Superseded.** "Keeping the most complete one" was wrong, and §32.5 below is
> the repair. The four copies were overlapping but **not nested**: the two
> smaller ones held two messages the largest did not. Keeping the largest
> therefore deleted two canonical messages from the published projection.

---

# 32. The second Codex acceptance review: F01, F04-F06, F09, F10, M01, M02, RR01

The first acceptance review (§31) was returned FAILED. So was the remediation of
it. This section closes the second one, and its findings divide into three
kinds: two cases where the previous fix addressed the symptom and not the
mechanism (F01, F05), three where a guarantee held on one path and not on the
others (F04, F06, RR01), one wording defect that makes a false statement to the
owner (F09), one documentation audit (F10), and two live-data defects that this
phase's own migration caused (M01, M02).

## 32.1 F01 - Search reconciliation rebuilt the whole corpus to find one change

Grouping was made incremental in §28.4: an upload extends the tail group and
touches nothing else. Search reconciliation had not caught up. It asked
`whatsapp_candidates` whether *anything* was owed and then, if so, walked the
entire published projection through `load_whatsapp_page`, building a document for
every conversation in it.

The freshness rule discarded the unchanged ones without embedding them, which is
why this survived a correctness review: the index ended up right and the
embedding counters looked perfect. But a document is not free to build. Each one
joins a group's membership rows to the canonical messages and reads every message
body behind it, so one edited conversation in a corpus of eighty-one cost
eighty-one payload materialisations - the cost of a full rebuild, paid on every
cycle that had any work at all.

`whatsapp_candidates` already named exactly the owed groups. What was missing was
paging it and loading by id, which is the shape the ServiceNow half of the same
loop has always had:

* `whatsapp_candidates(generation_id, boundary, *, after, limit)` is now
  keyset-pageable on the group row id;
* `sources.load_whatsapp_documents(session, boundary, group_ids)` builds
  documents for named groups - the WhatsApp counterpart of
  `load_servicenow_documents`, and the reason it had to exist. It re-applies the
  published-projection predicate, because a candidate id is read in one session
  and the document built in another, and an id alone is not authority to index;
* `_forward` pages the candidates and materialises only those. The cursor comes
  from the identities **read**, not from the documents produced, so a group that
  loses its conversation key between the two cannot stall the page for ever.

`load_whatsapp_page` stays. A rebuild and the completeness proof genuinely do
enumerate the whole projection, and they are the callers it now has.

**The regression is a scale-shape test, not a timing test.**
`tests/schema/search/test_incremental_reconciliation.py` counts payload
materialisations at `sources._conversation_messages` - one call is one payload -
and asserts the exact set:

| Scenario | Payloads materialised |
|---|---|
| 80 historical groups + 1 changed | `[changed.id]` - one, not 81 |
| 12 groups, nothing changed | `[]` |
| 20 historical + 1 appended | `[appended.id]` |
| reverse pass retiring 15 conversations | `[]` |

Counting embeddings would have proved nothing: the freshness rule always kept
the unchanged ones out of the backend, which is exactly how the defect stayed
invisible.

## 32.2 RR01 - a stale worker retired a publication newer than itself

Reverse reconciliation decided what to retire from a boundary captured at the top
of the pass. Between those two moments a pass does its whole forward half, which
on a real corpus is minutes of embedding - and publication is not held out by the
search writer barrier, because it is a grouping commit, not a search write.

Worker A captures the published projection at 100. An upload lands, grouping
commits, publication reaches 120, and a worker indexes the new conversations. A
resumes its reverse pass still holding 100, and every document above 100 -
freshly published, correctly indexed, genuinely current - falls outside the
eligible set and is retired. Retrieval then answers nothing for those
conversations while the acknowledgement reports a healthy index, because
acknowledgement is computed from what a worker proved it indexed rather than from
what survived afterwards.

Two changes, and the second is what actually closes it:

* `_retirement_authority` re-resolves the publication authority inside the
  retirement barrier, immediately before the retiring statement, and logs
  `search_retirement_authority_revalidated` when it has moved;
* `eligible_conversation_keys(..., live_publication=True)` reads
  `whatsapp_sync_state.published_source_key` as a **scalar subquery** rather than
  as a Python constant, so the predicate is evaluated against the live row at
  UPDATE time. The re-read narrows the window; the predicate closes it. That is
  the same doctrine the rest of `_reverse` already follows.

The completeness report keeps the constant, deliberately: it asks what a *named*
boundary contains, which is a different question from what is current now.

Four regressions, including both directions and the case that must not change:
a stale worker retires nothing and the newer document stays `current`; the
acknowledgement stays truthful, asserted as *every published conversation still
has a current document*; a projection that has since been **withdrawn** still
retires everything; and a superseding rebuild still retires the previous
projection.

## 32.3 F04 - two validations shared one staging path

`upload.py` used fixed `CANDIDATE_NAME` / `MANIFEST_NAME` constants, so every
validation wrote to the same `.staging/candidate.txt`. Stage A, stage B, confirm
A: the second validation had overwritten the first candidate in place, so A's
token promoted **B's** bytes. The token was checked against a manifest the
second validation had also overwritten, so nothing detected it.

Candidates are content-addressed now: `candidate_name(token)` /
`manifest_name(token)` give `.staging/<sha256>.txt` and `.staging/<sha256>.json`,
where the token *is* the digest. Two different files cannot collide on one path.
`load_candidate` re-verifies the digest when it reads a candidate back, `promote`
re-verifies it again before `os.replace`, and `_sweep` removes candidates older
than twelve hours while leaving anything currently staged alone.

The writer lock covers the whole mutating transition. `whatsapp_writer_lock` is a
re-entrant `pg_advisory_lock` - a `ContextVar` makes a nested acquisition a
no-op, so the upload route, the importer and the recovery path can each take it
without deadlocking each other - and it is held across ingest, publish *and* the
filesystem promotion, because the canonical file and the published boundary are
two halves of one fact.

`TestConcurrentStagingKeepsCandidatesApart` is the review's reproduction: stage
A, stage B, promote A, assert A. 34 tests in
`tests/schema/test_whatsapp_upload_api.py`.

## 32.4 F05 - argv was searched for tokens that looked like a role

The ownership check scanned the whole command line for strings resembling
`-m uvicorn app.main:app` or a Vite path. Anything carrying those characters
anywhere was claimed, including processes belonging to another repository.

It parses the **actual invocation** now. `Get-PythonInvocation` and
`Get-NodeInvocation` walk the argv the way the interpreter does - interpreter
options first, then the first non-option token, which *ends* the options and
determines the mode - and return `@{ Mode; Target }` with `Mode` one of
`module`, `command`, `script` or `none`. A frontend claim requires
`Mode -eq 'script'` **and** a resolved target inside this repository's script
set.

Both of the review's negatives now return false:

```text
python C:\Other\worker.py -- -m uvicorn app.main:app     -> script, C:\Other\worker.py
node   C:\Other\worker.js --input <CloudVision vite path> -> script, C:\Other\worker.js
```

The Notepad, Claude, Codex and other-repository negatives are kept.
`Assert-StillOwned` revalidates image, program path and argument shape
immediately before every signal, normal or forced. `Test-CloudVisionOwnership.ps1`
is at **69 checks**, up from 55.

## 32.4a F06 - the drift guard stood at one door of four

A changed interpretation - a corrected `date_order`, a different timezone - gives
every message a different `source_key`, so importing under it stores the new
reading *beside* the old one rather than replacing it, and the corpus silently
doubles. §31.6 added a guard for that, in the upload route. The CLI, the
monitor's recovery and the bootstrap reach the same rows and walked straight past
it.

The rule lives in `WhatsAppExportImporter` now - the choke point every path
shares. `import_export` splits: a dry run returns `self._run(...)` directly,
because it writes nothing and an operator diagnosing a drift needs it to work;
anything else wraps `_run` in `whatsapp_writer_lock`, and `_run` calls
`_refuse_drifted_semantics()` **first**, before `_validate_source_order` and
before any import row is started. `SemanticsDriftError` carries the recorded
identity, the current one, and the fields that differ.

The review's reproduction is the first test: a stored `Asia/Jerusalem` import,
then a UTC successor. What must happen is nothing - refused, row count unchanged,
recorded interpretation unchanged, watermark unchanged - and the assertions say
exactly that, including that no `source_imports` row was even started.

**`--reinterpret` was repaired too**, and it needed it twice over. Its first
version cleared the recorded identity and nothing else, then let the import run
from the beginning: every message takes a different key under the new rules, so
the old rows stayed exactly where they were and the table ended up holding both
readings. Worse, the reprocess was a **no-op anyway** - an import is identified
by `parser+fingerprint:sha256` and a timezone change touches none of those, so
the old `source_imports` row said "already imported" and nothing was written at
all. It now deletes the conversation groups, the canonical messages, the WhatsApp
import rows and the ingest batches, and resets all three boundaries, the
semantics and the monitor state, under the writer lock. `REINTERPRET_WARNING`
says **DELETES**, names the backup, and the command refuses to act without
`--confirm --reinterpret`. 11 tests in
`tests/schema/test_semantics_enforcement.py`.

## 32.5 M01 - migration 0029 deleted two canonical messages from the projection

0029 had to collapse the copies the import-scoped identity had accumulated before
a unique identity could exist. It kept the largest, on the stated assumption that
*a shorter copy's messages are a prefix of the longer one's*. On the live
database that assumption was false.

The four copies were 22, 24, 24 and 26 members, and they were **overlapping but
not nested**. The two smaller ones held `מתחילים בפעילות` and `נשמח לפתיחת ציר`;
the two larger ones held the *edited* successors of those lines instead, because
a later export replaced them and that export's grouping recorded the editions it
saw. Keeping the largest copy therefore dropped two canonical messages out of
every published group. They were never deleted - `whatsapp_messages` still held
them, with their occurrences - but no reader could reach them, because every
reader resolves the published projection.

This cannot be repaired by choosing a different copy: the copies are gone, and no
choice among them was right. **Migration `0030_repair_published_projection`
reconstructs membership from the authority that outlived them.** Under the
boundary model the projection is not a snapshot of one import - it is the
canonical stream up to `published_source_key` - so the rule is exact and
checkable:

> every canonical message at or below the published boundary belongs to exactly
> one published group

Each group owns the span from its own `start_source_key` up to the next group's,
the first group's span opening downwards, and an unattached canonical message
inside a span joins that span's group. Positions are then renumbered in source
order, so a restored message reads where it happened rather than at the end, and
the group's instants are recomputed from the keys it now holds.

**The grouping rule is verified, not assumed.** After the repair, every adjacency
the migration *created* is checked against the group's own
`effective_gap_seconds`. A placement exceeding it is not a repair - it is a
different conversation - and the migration raises rather than writing a
projection the grouping algorithm would never have produced. It is checked before
anything is renumbered and inside the migration's own transaction, so a refusal
leaves the database exactly as it was found.

0030 adds no schema, and its `downgrade` is deliberately empty. What it changed
was data that was wrong; removing the memberships again would restore the defect.

**The migration tests build the shape that produced the bug.** Four legacy
groups at `0028`, seeded overlapping-but-not-nested (4, 5, 5 and 6 members), then
upgraded through 0029 and 0030 with Alembic - never by calling the migration's
functions, because a repair that only works when a test invokes it is not a
repair. They assert: every canonical message inside the boundary belongs to
exactly one group; the two dropped messages are back, in the surviving group;
positions are dense and in source order; the group's instants follow what it now
holds. Three more cover the cases that must *not* change anything: nested copies
need no repair, a placement the gap rule forbids is refused with nothing written,
and the identity transition alone is enough to owe the index.

## 32.6 M02 - the acknowledgement claimed coverage under names the projection had dropped

0029 also rewrote every group's `conversation_key` to the new identity, which is
what stops an unchanged conversation being re-embedded on every upload. But the
documents already in the index carried the **old import-scoped** identities, and
nothing lowered the acknowledgement to say so. The live state was
`search_acked_source_key == published_source_key` - the index reported level with
the projection - while not one current conversation was retrievable under an
identity the projection still used.

0030 corrects it. Where the transition is unfinished, or where the migration
changed what a group contains, the acknowledgement is **cleared**. Cleared rather
than lowered to a particular key: this debt is not "everything above some
boundary", it is every conversation, and any other value would leave part of it
invisible.

It is not a rebuild. With F01 in place the next forward pass materialises only
the conversations that owe work, and the reverse pass retires the stale
identities. ServiceNow and the knowledge corpora are not touched - measured
below.

## 32.7 F09 - a lost response was reported as "nothing changed"

`KnowledgeSources.tsx` printed one fallback for every failure:
`הייבוא נכשל. הקובץ הקודם לא שונה.` — *the import failed, the previous file was
not changed.*

For a validation failure that is true: staging writes the uploaded bytes to a
file named after their own digest and never touches the canonical export. For a
**confirmation** failure whose response was lost it is a false statement about a
replacement that may already have happened. Confirmation imports, publishes and
promotes; if the connection drops the browser knows the request was sent and
nothing more. The owner, told their upload did nothing, uploads again or goes
looking for data they believe was lost.

The two halves are now answered separately, and only the server may settle what
state the export is in:

* `serverDetail(error)` returns the route's own sentence when there is one. Every
  refusal the import route raises says what happened, and `canonical_replaced` is
  the file's own truth. A reply with no JSON body - a gateway timeout, an HTML
  error page, a dropped connection - is not evidence of anything and returns
  `null`;
* `stagingFailure` still says nothing changed, because for validation that is
  provable;
* `promotionFailure` reports the outcome as unconfirmed and gives the two things
  the reader can do: refresh the page, and check the source status.

Five tests: a dropped connection and a bodiless 502 both report unconfirmed and
must **not** contain "הקובץ הקודם לא שונה"; the unconfirmed message names the
refresh and the source panel; a real 500 carrying the route's own explanation is
repeated verbatim and must not be replaced by the vaguer message; and a
validation failure with no answer still says nothing changed.

## 32.8 F10 - the documentation audit, beyond the lines Codex listed

Every active document was read for six concepts, not only the occurrences the
review named. Phase prompt and implementation files under `docs/phases/<n>/` are
a record of what each phase specified at the time and are left as written.

| Concept | What was found, and what was done |
|---|---|
| `fingerprint` | `README.md` listed *unique WhatsApp `fingerprint`* as current duplicate protection - now `source_key` plus the conversation identity. Its §"One import is the snapshot" was replaced by the canonical-stream and publication-authority rule. The per-phase lists are history and now say so for WhatsApp identity as well as for the Change contract. |
| `fingerprint_version` | Genuinely still live - as a label inside `source_imports.source_identifier`, which is what makes a bumped version reprocessable. The docs said it "decides what makes two messages the same", which it has not since `0027`. `WHATSAPP_EXPORT_INGESTION.md` and `WHATSAPP_CORRELATION.md` now state which of the two it is; `semantics.py`'s own docstring said the same thing and was corrected. |
| latest-successful-import authority | `DATABASE_MODEL.md` §3.2a still described conversation identity as `(source_import_id, algorithm_version, gap, start_index)`. Rewritten to the `start_source_key` identity, with the import named as provenance. `PROJECT_SPEC.md` carries a note on how its step 4 is implemented now. |
| per-export occurrence snapshots | `README.md`'s "One import is the snapshot" and `WHATSAPP_EXPORT_INGESTION.md` §10 both still described the Phase 08 model. §10 is now "Two identical lines in one export" and states the reversal explicitly. |
| mtime / file-change discovery | `PHASES.md` described the `(mtime_ns, size)` signature as the current mechanism **inside the Phase 17.1 entry itself**; `WHATSAPP_EXPORT_INGESTION.md` said the scheduler "watches `input-export/_chat.txt`". Both corrected. `mtime_ns` remains live for two unrelated jobs - picking the newest file in the CLI, and the stat/hash/stat stability check - and the docs now distinguish them from discovery. |
| hash-every-cycle | `DATABASE_MODEL.md`'s migration table still said "every cycle hashes the file now" against `0028`. `RUNTIME_ORCHESTRATION.md` and `monitor.py` were already correct, and are the model the others were brought to. |

Two further things the audit turned up and fixed:

* **`docs/architecture/DATABASE_USAGE_AUDIT.md`** is a census taken at
  `0024_sys_user_group_mirror` - it lists `uq_whatsapp_messages_fingerprint` as
  an existing index - and nothing said so. It now opens with what has moved since
  and points at the two documents maintained against the current schema;
* **`normalization.message_fingerprint` was dead code.** Nothing in `app/` called
  it; only its own tests did. A function whose docstring asserts that it "decides
  whether two exports contain the same message" is an active claim, so it is
  removed along with its test class. The property that outlived it - that
  normalisation must never collapse an emoji, a change number, a full stop or a
  Hebrew word - is retargeted onto `normalize_body`, where it now belongs, and
  identity's own properties are already covered against `source_key` in
  `tests/unit/test_source_key.py`.

`DATABASE_MODEL.md`'s migration table gains `0029` and `0030`, and
`WHATSAPP_EXPORT_INGESTION.md` §14 drops the `same_import_fingerprint_repeats`
counter that no longer exists and documents `skipped_historical` and `filtered`
in its place.

## 32.9 The live repair, performed

Tests passing while DEVELOPMENT stays in the damaged state would not be a
remediation. The sequence below was carried out in order, and every number in it
was read from the database rather than inferred.

**1. A fresh durable backup, outside the repository.**
`~/cloudvision-backups/cloudvision_pre_0030_20260916T090708Z.dump` (2,958,324
bytes). No existing backup was overwritten or deleted.

**2. Rehearsed against a restored copy first.** The dump was restored into a
throwaway `cloudvision_rehearsal` database, confirmed to match DEVELOPMENT
exactly (29 messages, 97 occurrences, 2 groups, **27** memberships, **2**
orphaned canonical messages), and the whole repair was run there before anything
touched the live database. The rehearsal database was dropped afterwards.

**3. Verified on the rehearsal, then repeated live.** Both produced the same
result:

| | before | after |
|---|---|---|
| canonical messages | 29 | 29 |
| occurrences | 97 | 97 |
| conversation groups | 2 | 2 |
| group memberships | 27 | **29** |
| canonical messages in no group | **2** | **0** |
| `published_source_key` | 1875777493663744 | unchanged |
| `search_acked_source_key` | 1875777493663744 | cleared by 0030, then re-earned |

Messages 5 (`מתחילים בפעילות`) and 6 (`נשמח לפתיחת ציר`) are back in group 4, at
positions 3 and 5 - between `מתחילים` and their own edited successors, which is
where they happened. Positions are dense and in source order across the whole
projection, and no canonical message belongs to two groups. The group's instants
were recomputed and are unchanged, because both restored messages fall inside its
existing span. Nothing else in the corpus moved.

**4. The Search reconciliation was targeted, and measured.** The dry run reported
`whatsapp 2 record(s) to examine` and nothing else owed. The confirmed run:

```text
scanned 37   indexed 2   embedded 2   embed_calls 1   chunks_written 2
skipped_unchanged 35      retired 2      failed 0     orphaned_tables 0
```

Two documents built and embedded - one per published conversation - and two
retired. The 35 skipped are the ServiceNow mirror and the knowledge corpora,
hashed and found identical: **no unrelated content was rebuilt**. That shape is
F01 working: before it, this pass would have materialised every conversation in
the projection to discover the same two.

**5. The identity transition completed.** Both new stable identities are
`current`; all five old import-scoped identities are `stale`:

```text
current  whatsapp-conversation-v1|gap=1800|start_key=1875761020534784
current  whatsapp-conversation-v1|gap=1800|start_key=1875777493663744
stale    import=2|whatsapp-conversation-v1|gap=1800|start=0
stale    import=3|whatsapp-conversation-v1|gap=1800|start=0
stale    import=4|whatsapp-conversation-v1|gap=1800|start=0
stale    import=5|whatsapp-conversation-v1|gap=1800|start=0
stale    import=5|whatsapp-conversation-v1|gap=1800|start=27
```

The restored messages are reachable: the chunk content of the current document
for `start_key=1875761020534784` contains both `מתחילים בפעילות` and
`נשמח לפתיחת ציר`.

**6. The debt closed honestly.** One monitor cycle then ran, exactly as the
scheduler runs it - captured boundary, refresh, judged publication, acknowledge -
and reported `outcome=resumed`, `reason="owed work resumed from stage
'projected'"`, and `hashed=False`: it read no file, which is §29 working. All
three boundaries are now level at `1875777493663744` and `search_owes_work` is
false. The acknowledgement is true this time.

Nothing was reset, truncated or deleted. Migration `0029` was not edited. The
backend, the frontend dev server and the scheduler stayed running throughout;
none of them, nor Claude, Codex or VS Code, was signalled.

## 32.10 Gates

Focused regressions were run as each finding closed, before the full suites.

| Gate | Result |
|---|---|
| `tests/schema/search/test_incremental_reconciliation.py` (F01, RR01) | 8 passed |
| `tests/schema/test_migrations.py` (M01, M02) | 38 passed |
| `tests/schema/test_whatsapp_upload_api.py` (F04) | 34 passed |
| `tests/schema/test_semantics_enforcement.py` (F06) | 11 passed |
| `scripts/Test-CloudVisionOwnership.ps1` (F05) | **69 of 69** |
| `tests/KnowledgeSources.test.tsx` (F09) | 47 passed |
| Frontend suite | **703 passed, 32 files** |
| Frontend lint / `tsc --noEmit` / `vite build` | clean, clean, 763 modules |
| `ruff check app/ tests/` | clean |
| Alembic | `0028 -> 0029 -> 0030` and back, on populated data, in the migration suite |
| Git | `HEAD` is still `1bd1abd`; nothing committed, pushed or merged |

The owner's frontend work is untouched: `.all-dashboards-and-big-project` is
present in all five pages and in `global.css` (22 references), no `change-dashboard`
class survives anywhere, and both Hebrew section titles are unchanged in
`types/bigProject.ts`.

## 32.11 Findings, and how each was closed

| Finding | Verdict | Closed by |
|---|---|---|
| **F01** Search reconciliation rebuilt the whole projection | **PASS** | pageable `whatsapp_candidates`, `load_whatsapp_documents`, candidate-scoped `_forward`; scale-shape regression proves 80 + 1 → **1** payload |
| **F02** a successful ingestion became the current projection | **PASS** (§31.1, preserved) | `published_source_key` is the authority |
| **F03** search acknowledged a boundary it had not indexed | **PASS** (§31.2, preserved) | boundary captured before the work; `acknowledge_search` refuses beyond published |
| **F04** two validations shared one staging path | **PASS** | content-addressed `.staging/<sha256>.txt` + manifest, digest re-verified on load and on promote, re-entrant writer lock across the full transition |
| **F05** argv was searched for role-looking tokens | **PASS** | `Get-PythonInvocation` / `Get-NodeInvocation` parse the real invocation; both review negatives false; `Assert-StillOwned` before every signal; 69 checks |
| **F06** semantics drift was guarded at one door of four | **PASS** | enforced inside `WhatsAppExportImporter` before any write; `--reinterpret` repaired and destructive-by-declaration |
| **F07** a timestamp regression minted a duplicate identity | **PASS** (§31.7, preserved) | non-decreasing source order enforced |
| **F08** the upload destroyed the export before importing it | **PASS** (§31.4, preserved) | promotion is the last step |
| **F09** a lost response claimed the previous file was unchanged | **PASS** | `promotionFailure` reports the state as unconfirmed with the two remedies; only server evidence may claim otherwise |
| **F10** stale concepts in active documentation | **PASS** | all six audited across every active document; dead `message_fingerprint` removed |
| **M01** 0029 dropped two canonical messages from the projection | **PASS** | migration `0030` reconstructs membership from the canonical stream, gap-verified; applied live, 0 orphans |
| **M02** the acknowledgement claimed an identity transition it had not made | **PASS** | `0030` clears the acknowledgement; targeted reconciliation indexed 2 and retired 2, rebuilding nothing else |
| **RR01** a stale worker retired a newer publication | **PASS** | authority revalidated inside the barrier and the published key read in SQL at UPDATE time |

---

# 33. The third review: a residual ownership shape, an unsafe recovery, and the last of the fingerprint

Three findings, and none of them is a re-opening of §32: each is the *next*
layer of something §32 fixed but did not finish.

## 33.1 Ownership matched a token that spelled an application

§32.4 stopped the ownership check searching argv for `-m uvicorn`, by parsing
what the interpreter actually executes. The second half of the backend's
identity was left as it was: a check that `app.main:app` appeared *somewhere* in
the vector. So this passed every test and claimed a process serving something
else:

```text
<this venv's python> -m uvicorn other.main:app --root-path app.main:app
```

Real interpreter, real `-m uvicorn`, this checkout's virtualenv, and
`app.main:app` present - as the value of an option. Stopping it would have
killed somebody else's server.

Uvicorn's own arguments are parsed now. `Get-ModuleArguments` takes everything
after `-m <module>`, and `Get-UvicornApp` walks it the way click does, using the
option table the installed uvicorn actually declares - forty value-taking
options and fifteen flags, read off `uvicorn.main.main.params` rather than
guessed at - so a token is the `APP` positional only when nothing consumed it.

**An option it does not recognise makes the answer "not ours".** That is the
only safe default and it is worth being explicit about: assuming an unknown
`--something` is a flag hands its value to the next check as the application
name, which is precisely this defect; assuming it takes a value swallows a real
`APP`. Refusing costs a manual stop. The alternative signals a stranger's
process.

Nineteen checks added, **69 to 88**, all still passing: the review's exact case,
the inline `--root-path=app.main:app` form, the app named only as a
`--reload-dir` value, uvicorn with no application at all, an unrecognised
option, and the real invocations in every order the CLI accepts - before its
options, after them, and with boolean flags interleaved. `Assert-StillOwned`
still revalidates before every signal, normal and forced.

## 33.2 `--reinterpret` did not match its own warning

The command printed a four-step transition under the writer lock. What it did
was step one and a half.

It took the lock, deleted the corpus, **committed**, released the lock, and
returned to `main`, which then ran the ordinary import path - taking the lock
again. Three things were wrong with that, and the third is the one that would
have hurt:

* the destructive transition was not serialized. Between the release and the
  re-acquisition an upload could import into a half-cleared database;
* it resolved which export to rebuild from *after* deleting everything, so
  running it against an empty directory deleted the corpus and then reported
  "no eligible export";
* a crash after the commit left a committed-empty database with nothing saying
  a transition was in flight - indistinguishable from a fresh deployment.

And the warning's step 4, "rebuilds and republishes the projection", was never
performed by this command at all.

`run_reinterpretation` is the whole transition now, inside **one** acquisition
of the writer lock: mark, clear, reimport, republish, unmark. The importer and
the correlation service each take their own locks inside it; the writer lock is
re-entrant, so those are no-ops rather than new windows. The export is resolved
first, before anything is destroyed. And the command republishes the projection
itself, so the pages are correct when it returns - the search index is
deliberately left owed, because indexing needs the embedding service, and the
warning now says so.

**The owed marker is committed before the deletion, not after it.**
`whatsapp_monitor_state.last_outcome` becomes `reinterpreting` and
`content_hash` is cleared, in a transaction of its own, *first*. The two do
different jobs: the outcome is the explanation a person reads, and the absent
content hash is the mechanism - it is the one condition under which an ordinary
scheduler cycle reads the export, so an interrupted reinterpretation recovers on
its own even if nobody runs the command again. `stage` is constrained to three
values and none of them means "in transition"; inventing a fourth would be a
migration for a state that lasts seconds, so the two fields above carry it.

Eight regressions drive the real command against a real database: no export
means nothing is deleted; an interrupted transition leaves the corpus empty
*and says so*, with the marker set and the hash absent; the operator message
names the recovery and the fact that it is idempotent; re-running after an
interruption leaves exactly one reading; the republication happens with the
writer lock still held (asserted through `locking.writer_lock_is_held`, which
exists because re-entrancy makes an inner acquisition invisible from outside);
the command publishes a projection itself; and the search index is left owed
rather than claimed.

## 33.3 The last of the fingerprint

`FINGERPRINT_VERSION` was still in the importer, the correlation snapshot
selector, the search boundary and the upload route, and the CLI still printed
`fingerprint:` beside every import.

**The audit's answer is that the value is required and the name was wrong.** It
is written into every `source_imports.source_identifier` this deployment holds,
it is what makes a bumped version eligible for reprocessing, and it is a field
of the interpretation identity. What it never meant - since `0027` - is a
hashing scheme. It is `MESSAGE_VERSION` now: which rules turn one parsed line
into one stored message. `source_key` is untouched and no dropped column comes
back.

Three places had to keep reading what is already on disk, and each does:

| Stored as | Read by | How |
|---|---|---|
| `fingerprint=…` in `whatsapp_sync_state.semantics` and `whatsapp_monitor_state.semantics` | the drift guard | `semantics_fields` translates the legacy field name, so a stored identity compares field-for-field rather than name-for-name |
| `extra["fingerprint_version"]` on `source_imports` | the snapshot selector's provenance cross-check | `_metadata_version` reads the new key and falls back to the old one |
| `"fingerprint_version"` in `search_index_generations.source_boundary` | `WhatsAppBoundary.from_dict` | reads either key |

The first of those is the one that mattered. The drift comparison is
deliberately asymmetric - a field the recorded identity carries and the current
one does not is treated as *less specific*, not as different - so without the
translation a legacy `fingerprint=` would simply have been ignored. That is
harmless while the value agrees and silently wrong when it does not: a genuine
message-version drift recorded under the old name would have stopped being
detected. Four regressions pin both directions.

**Five tests changed with the contract, and they were already failing.** They
encoded the pre-F06 rule that a version bump is applied unacknowledged - which
§32.4a's guard now refuses, before any write. They assert the refusal now, and
the property they were really protecting (identity does not move with the
scheme, so nothing doubles) is demonstrated where it can be: on a fresh corpus
under the new version, which is the state `--reinterpret` produces.

**Two stale claims in current comments, removed.** The scheduler is documented
in five places as watching `input-export/_chat.txt` for changes - the monitor
model, the domain job, the selector, the scheduler and the upload route - and it
has not since the upload became the arrival. And the importer and the occurrence
repository both said a retry replays committed rows and relies on
`ON CONFLICT DO NOTHING` to absorb them; it does not, since incremental
ingestion. A crash advances `last_source_key` with the batches it committed, so
the retry skips them before reaching the database at all, and the uniqueness on
`(source_import_id, source_message_index)` is a guard against a bug rather than
the mechanism resumption rests on. Both now say which.

## 33.4 What the full suite found: every confirmed upload was deadlocking

The three findings above were closed against focused regressions. The full suite
then failed eighteen tests in one file, and they were not failing - they were
**timing out**, at 120 seconds each:

```text
[SQL: SELECT pg_advisory_lock(%(key)s)]  key = 5576003905545986004
canceling statement due to lock timeout        duration_ms = 120045
```

Photographed while blocked, `pg_locks` said it plainly:

| pid | key | taken by | state |
|---|---|---|---|
| 193909 | `5576003905545986004` | `pg_try_advisory_lock` | **holding**, idle in transaction |
| 193910 | `5576003905545986004` | `pg_advisory_lock` | **waiting** |

Both are the WhatsApp writer lock, and both are inside one request. The route
took it through the **generic** `advisory_lock` helper, which does not set the
context variable that makes the lock re-entrant. §32.4a then put
`whatsapp_writer_lock` *inside* `import_export`. So the importer asked
PostgreSQL for a key its own request already held on a different pooled
connection, and waited for itself until the timeout.

**This was live.** Not a test artefact and not caused by the rename: the file
passed 34 of 34 before §32.4a, and it was never re-run afterwards. Every
confirmed upload through the Knowledge Sources page has been stalling for two
minutes and then failing with a 500 since the drift guard landed.

`_hold_writer_lock` is the single implementation now, with two doors:
`whatsapp_writer_lock` blocks with a timeout, for callers that must do the work
(the CLI, the reinterpretation, the monitor's recovery); `try_whatsapp_writer_lock`
returns whether it was acquired, for a caller holding an HTTP request open where
"another import is in progress, try again" beats two minutes of silence. **Both
set the same context variable**, so an inner acquire is the no-op re-entrancy was
always meant to provide, and the docstring now says that nothing may take that
key except through this function.

Three regressions, because the previous ones could not have caught it - they
asserted outcomes, and a deadlock has no outcome until the timeout:

* a confirmed upload completes in seconds, and fails the assertion if it takes
  more than thirty - so a re-introduced deadlock fails fast and legibly;
* the importer observes `writer_lock_is_held()` as true at the moment it runs,
  which is the mechanism rather than the symptom (re-entrancy is invisible from
  outside: an inner acquire that does nothing looks like one never made);
* a genuinely concurrent import - the lock taken on a raw connection, the way a
  second *process* would hold it - gets a 409 and changes nothing.

**37 of 37** in that file now.

## 33.5 A gate that does not pass, named rather than asserted

`alembic check` fails, and it failed before this phase. The drift is a missing
`ix_change_request_u_type`, two check constraints whose generated names differ
from the migrations', a dropped `ck_change_request_db_change_type_allowed`, and
a server default on `company_search_revisions.revision` - ChangeForge and
company-knowledge objects. Nothing WhatsApp, search or projection; the only
model file this phase modified is `whatsapp.py`.

It is not repaired here, because repairing it means a migration against tables
this phase has no business touching. What *is* repaired is the claim:
`DATABASE_MODEL.md` asserted that autogenerate produces an empty diff, which is
false, and a document asserting a gate that fails is worse than one naming the
gap.

## 33.6 Findings

| Finding | Verdict | Closed by |
|---|---|---|
| **Ownership** matched an app name anywhere in argv | **PASS** | `Get-UvicornApp` parses uvicorn's real option table; unknown options refuse; 88 checks |
| **`--reinterpret`** committed an empty state with no continuation | **PASS** | one lock across mark → clear → reimport → republish; export resolved first; durable owed marker; 8 crash/failure regressions |
| **Fingerprint** still in the runtime and the CLI | **PASS** | `MESSAGE_VERSION`, value unchanged; three legacy reads keep stored data readable; stale watch/replay comments corrected |
| **Upload deadlocked on its own writer lock** (found by the full suite) | **PASS** | one lock implementation, two doors, both re-entrant; 3 regressions that fail fast |

## 33.7 Gates, on the final tree

| Gate | Result |
|---|---|
| Backend suite | **4670 passed, 0 failed, 0 errors** |
| `scripts/Test-CloudVisionOwnership.ps1` | **88 of 88** |
| Frontend suite | **703 passed**, 32 files |
| Frontend lint / `tsc --noEmit` / `vite build` | clean, clean, 763 modules |
| `ruff check` / `ruff format --check` | clean / 400 files formatted |
| Alembic head | single: `0030_repair_published_projection` |
| `alembic check` | **fails on pre-existing ChangeForge drift** - §33.5 |
| Git | `HEAD` is `1bd1abd`; nothing committed, pushed or merged |

**One thing the owner must do.** The running backend was started before the
deadlock fix and carries no `--reload`, so the upload button stays broken in that
process until it is restarted. No running process was signalled.

**CLOUDVISION PHASE 17.1 COMPLETE — READY FOR INDEPENDENT REVIEW**

COMMIT: NOT PERFORMED / PUSH: NOT PERFORMED / MERGE: NOT PERFORMED
