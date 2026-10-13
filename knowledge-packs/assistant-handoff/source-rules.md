# Source and answer rules

These are enduring rules for authors and evaluators. Runtime enforcement lives
in the assistant's domain/planner/query/evidence code; this file is not an
independent source of operational truth.

| User asks | Authority | May explain | Must not claim |
|---|---|---|---|
| What a technology is | Current, curated technical article | General design, uses, limits, configuration-dependent trade-offs | That this company runs or configures it that way |
| Which company service, team, customer or dependency | Verified local catalogue/profile/dependency with provenance | Precisely what that company record says | That a missing mirror row proves global nonexistence |
| How many / which current records | PostgreSQL mirror and typed filters | Counts, row identities, states and the correct time axis | A count inferred from top-k text or an omitted unresolved filter |
| What people discussed | Canonical WhatsApp conversation and defensible correlation | Who said what, when, and which record is explicitly linked | A Change occurred or a record state changed because someone said so |
| DCI current state and history | Published Grafana/DCI snapshot and observation time, **only if an assistant capability is implemented** | Observed state, freshness and evidence gaps | Live status from a static networking article or a page refresh |

Today the local ServiceNow, Grafana and WhatsApp populations are **demo data**.
They may prove *how* CloudVision queries and displays information; they are
not facts about the future closed-network organization. Do not extract team
ownership, procedures, customer names, topology or operational patterns from
them into a permanent article or Q&A answer. A Q&A case based on demo data must
say `demo_only` and may serve tests, never company knowledge.

For a user-visible answer: give the direct result first; for record lists,
show one row per record with a truthful shown/total count and the appropriate
time label; keep internal evidence IDs such as `S1`/`Q1` out of prose. Evidence
IDs stay in the API/history for validation. The UI shows a concise source
count and keeps detailed provenance expandable. Do not hide a missing source,
outdated index or unsupported capability behind pleasant wording.

The fastest safe answer is often **not an LLM call**: SQL counts and lists are
computed and rendered deterministically. Retrieve only the relevant corpus
and a bounded number of passages for explanations. Do not paste the entire
knowledge pack or every Q&A example into the prompt. Measure quality and
token/latency effects before changing retrieval or model settings.
