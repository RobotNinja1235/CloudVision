# Acceptance map: the owner's test plan against the tests that exist

The 2026-10-17 specification (chapter 23) lists T01-T84, and the 2026-10-19 brief adds X01-X28. This
document says, for each one, **which test proves it, or why nothing does yet**. It is a map, not a
claim that everything is proven: a row says what the evidence is and where it stops.

Statuses: **OK** - a test exercises the behaviour on the real database or the real transport (a mock
instance, counted at the HTTP layer). **PART** - part of it is tested; the note says what is not.
**GAP** - nothing proves it, and the note says what would. **ENV** - it needs the company's instance,
accounts or a person at the demonstration; it cannot be shown from the repository. **DOC** - a limit
the source imposes, written down, not a defect. **STATIC** - checked by reading the code (an audit
kept as a test), not by running the behaviour.

Tests are named by file under `backend/tests/` (and `frontend/tests/`); a class or a test name narrows
it. Run on the final code at the time of writing: see the release notes of the task that changed this
file.

## T01-T15: transport, schedule, competition

| ID | Scenario | Status | Evidence / note |
|---|---|---|---|
| T01 | several consumers of one table | OK | `schema/test_slot_budget.py::test_the_budget_is_the_instances_table_not_the_consumers`; `schema/test_dispatch_whole_cycle.py` (one request per table and per file) |
| T02 | scheduler and start-up in one slot | OK | `schema/test_slot_budget.py::test_a_start_up_after_a_scheduled_round_is_the_same_budget`; `schema/test_dispatch_every_path.py::test_a_restart_in_the_slot_sends_and_is_refused_nothing` |
| T03 | manual run after a round | OK | `schema/test_dispatch_whole_cycle.py::test_a_restarted_worker_a_second_worker_and_a_manual_command_send_nothing` |
| T04 | two processes, shared DB | OK | `schema/test_dispatch_processes.py` (six processes, one request) |
| T05 | crash after the reservation | OK | `schema/test_slot_budget.py::test_a_process_that_died_leaves_attempting_and_the_slot_stays_spent`; the checkpoint does not move: `schema/test_strict_single_request.py` |
| T06 | stale worker after a lease loss | OK | `schema/test_fencing.py` (including a killed backend) |
| T07 | a default HTTP retry | OK | `schema/test_acceptance_gaps.py::TestATimeoutAfterTheRequestWasSent` (the client retries, the gate refuses, one request reaches the far side) |
| T08 | a redirect | OK | `servicenow/test_no_redirects.py` |
| T09 | 401/403/429/5xx | OK | `servicenow/test_client.py`; a failed table keeps its position: `schema/test_strict_single_request.py::test_a_failure_is_not_repeated_in_the_same_cycle`; `schema/test_slot_budget.py::test_a_failed_request_spends_the_slot_and_is_not_repeated_in_it` |
| T10 | timeout after the request was sent | OK | `schema/test_acceptance_gaps.py::TestATimeoutAfterTheRequestWasSent`; an unfinished dispatch is reported as such (X12) |
| T11 | no active source / a plan with no consumer | OK | `schema/test_user_contacts_plan.py::test_nobody_named_means_no_request_and_no_slot_spent`; `schema/test_first_response_plan.py::test_no_waiting_ticket_means_no_request_at_all`; a plan with no baseline asks nothing: `schema/test_request_variables_plan.py` |
| T12 | an old scheduler / a test that reaches the network | STATIC | `servicenow/test_request_boundary.py::TestWhoMayBuildAClient` (every client construction and context entry is on a list); `schema/test_scheduler_ownership.py` |
| T13 | ten minutes to an hour | OK | `sync/test_slot_grid.py`; `sync/test_hourly_wiring.py` (the interval, one job) |
| T14 | a long round does not move the anchor | OK | `schema/test_slot_budget.py::test_it_is_written_once_to_the_second_and_never_moves`; `sync/test_slot_grid.py` |
| T15 | opening a modal, dashboard or AI chat | STATIC + OK | `servicenow/test_request_boundary.py::test_the_http_layer_builds_no_client_and_reads_no_source`; `schema/test_client_presence.py::test_it_never_reaches_servicenow`; the dialog is read from the database (`schema/test_record_dialog.py`, `schema/test_record_contacts.py`) |

## T16-T31: windows, completeness, recovery

| ID | Scenario | Status | Evidence / note |
|---|---|---|---|
| T16 | an update exactly at L | OK | `schema/test_sync_cursor_boundaries.py` (every position inside a crowded second) |
| T17 | an update exactly at T | OK | `schema/test_strict_single_request.py` (the bound is `<=` on both branches); `schema/test_incremental_sync.py` |
| T18 | two rows, one stamp | OK | `schema/test_sync_cursor_boundaries.py` |
| T19 | the same record next round | OK | `schema/test_incremental_sync.py::test_the_retry_after_a_failure_is_idempotent`; replays are counted as unchanged |
| T20 | an old record enters the range | OK | `schema/test_incremental_sync.py::test_a_row_that_becomes_visible_late_behind_the_cursor_is_recovered`; `schema/test_sync_cursor_boundaries.py::test_a_late_lower_sys_id_row_is_not_skipped`; `schema/test_bootstrap.py` (an unchanged old record is loaded by the first load) |
| T21 | a complete empty answer | PART | The mirror keeps its position on a quiet table (`schema/test_strict_single_request.py::test_a_quiet_table_costs_one_request_and_leaves_its_position`); the variables plan moves its positions to T. The spec says "may advance": not advancing is safe, the next window is larger |
| T22 | a truncated body / HTML with 200 | OK | `servicenow/test_client.py` (malformed answers are typed errors); a failed table does not advance |
| T23 | `Link next` / a count that points at more rows | OK | `servicenow/test_completeness.py`; `schema/test_strict_single_request.py` (no second request) |
| T24 | rows equal to the ceiling without evidence | OK | `servicenow/test_completeness.py`; `schema/test_strict_single_request.py` |
| T25 | the server shrinks the limit / ACL filters rows | PART | A short page is never proof (the count is required: `servicenow/test_completeness.py`); an instance that cannot send a count is a deployment decision (`SERVICENOW_SYNC_REQUIRE_TOTAL_COUNT`). ENV: the company's real behaviour |
| T26 | a missing identity or clock field | OK | `schema/test_request_variables_plan.py` (shape refused); the mirror's `_validate_page`; `schema/test_user_contacts_plan.py::test_an_answer_without_a_key_that_was_asked_for_writes_nothing`; `schema/test_bootstrap.py` (an answer without a required field blocks the load) |
| T27 | a DB failure after part of the processing | OK | `schema/test_sync_cursor_boundaries.py` (a page fails after others committed); `schema/test_fencing.py` (the read is rolled back with the position) |
| T28 | a restart after a failure | OK | `schema/test_incremental_sync.py`; `schema/test_activity_children_sync.py` (pending work survives a crashed cycle); `schema/test_bootstrap.py` (resume without repeats) |
| T29 | hours of downtime | OK | `schema/test_activity_children_slot_budget.py::test_the_next_slot_asks_again_and_takes_the_whole_gap_from_the_cursor`; a gap larger than one request is `blocked_capacity`, never skipped (`schema/test_strict_single_request.py`); the bootstrap's catch-up pass: `schema/test_bootstrap.py::test_a_catch_up_too_big_for_the_delta_is_carried_by_a_further_pass` |
| T30 | a value changed with no `sys_updated_on` | DOC | A source limit: nothing detects it; `docs/operations/HOURLY_SYNC.md` section 11. No false promise of detection is made |
| T31 | DST and midnight boundaries | PART | UTC on the wire and local display: `services/assistant/test_time_ranges.py`, `services/assistant/test_time_semantics_matrix.py`, the dashboards' range tests. No test fixes a DST night for the ServiceNow query bounds specifically |

## T32-T47: the catalogue graph and independent changes

| ID | Scenario | Status | Evidence / note |
|---|---|---|---|
| T32 | only the answer moved | OK | `schema/test_request_variables_plan.py::TestTheQuery::test_either_clock_moving_selects_a_row...`; `schema/test_request_variables_edges.py` |
| T33 | a new ownership of an old answer | OK | `schema/test_request_variables_plan.py` (the ownership clock; no request for the answer) |
| T34 | a definition changed, no answer | OK | `schema/test_acceptance_gaps.py::TestAQuestionRenamedWithNoAnswerTouched`; `schema/test_request_variables_plan.py::TestTheQuestionsOwnClock` (the plan reads the question's own third clock, `item_option_new.sys_updated_on`, in the same request) |
| T35 | the parent's state moved | OK | `schema/test_request_visibility.py` (visibility follows the local parent) |
| T36 | a value became empty | OK | `schema/test_request_variables_plan.py` (a cleared answer clears); `schema/test_request_variables_edges.py` |
| T37 | a value became 0.0 | OK | `schema/test_budget_variables_contract.py::TestZeroIsAnAnswer`; the plan stores `0`/`false` |
| T38 | a question leaves the prefix | PART | The rename is now read (T34) and the registry's `question_prefix` keeps new rows from coming in; rows already stored are never deleted (no deletion sync), so they stay until an answer or ownership moves |
| T39 | the ownership re-linked | OK | `schema/test_request_variables_edges.py` (the newer ownership wins) |
| T40 | one answer, several ownerships | OK | `schema/test_request_variables_edges.py::test_changing_the_shared_answer_updates_every_ownership_that_points_at_it` |
| T41 | two variables with one name | OK | `schema/test_record_dialog.py` (two lines); keyed by ownership, never request + name |
| T42 | a second `NQ` branch without the scope | OK | `schema/test_request_variables_plan.py::TestTheQuery::test_the_scope_is_written_on_both_branches`; `schema/test_budget_variables_contract.py` (the question prefix on both) |
| T43 | asymmetric bounds | OK | `schema/test_request_variables_plan.py::TestTheQuery::test_either_clock_moving_selects_a_row_and_each_branch_is_bounded_above` |
| T44 | the older of two stamps is not a cursor | OK | `schema/test_request_variables_plan.py` (separate positions) |
| T45 | a reference changes beyond T during serialization | OK | the bound `<= T` on every branch, positions move to T only |
| T46 | a new scope with an old checkpoint | **GAP** | The hourly plans' baselines are not tied to a scope fingerprint (the first load is: `schema/test_bootstrap.py::test_a_scope_that_has_begun_is_not_silently_changed`). Narrowing a plan's scope (this task did for the variables) is safe; *widening* it would need a new baseline, and nothing forces one |
| T47 | an `IN` list or URL too large | OK | `schema/test_user_contacts_plan.py::TestTheRequestNamesNoKnownUser`; `schema/test_first_response_plan.py` (`cohort_max_ids`); `schema/test_activity_files_window.py::TestWhatTheRequestNames` (no list of every activity); nothing is split |

## T48-T72: fields, people, metrics, display

| ID | Scenario | Status | Evidence / note |
|---|---|---|---|
| T48 | impact 4 as int, string or wrapper | OK | `schema/test_dashboards.py` (impact normalisation); `servicenow/test_registry.py` |
| T49 | Urgent, High, Normal, Low order | OK | the registry's `rank`, not the number (`servicenow/test_registry.py`; `schema/test_dashboards.py`) |
| T50 | a problem's `u_impact` is a list | OK | `servicenow/test_registry.py`; `schema/test_record_dialog.py` |
| T51 | `u_reasonability_correction` stays a string | OK | `schema/test_activity_children_*` (section contracts) |
| T52 | `u_cases_responses` with commas | OK | the same |
| T53 | `u_order` 1, 2, 10 | OK | the same (integer ordering) |
| T54 | a duration over a day | OK | `servicenow/test_change_field_identity.py::test_the_duration_keeps_its_raw_anchor_form`; the children tests |
| T55 | a phone changes, the ticket does not | OK | `schema/test_user_contacts_plan.py::TestResolveAndRefresh::test_a_known_user_who_changed_is_refreshed...`; the dialog: `schema/test_record_contacts.py` |
| T56 | a phone deleted at the source | OK | `schema/test_user_contacts_plan.py::TestThePhone::test_a_phone_cleared_at_the_source_clears_it`; `schema/test_record_contacts.py::test_a_phone_cleared_at_the_source_is_not_replaced_by_the_snapshot` |
| T57 | an old user discovered through a new record | OK | `schema/test_user_contacts_plan.py::TestResolveAndRefresh::test_a_new_user_is_resolved_even_when_their_own_edit_is_years_old` (one request, by identity); `pending` in the dialog |
| T58 | two people with one name | OK | `schema/test_user_contacts_plan.py::TestAnAnswerThatIsNotTrusted::test_two_users_with_one_name_are_two_people`; `schema/test_record_contacts.py` |
| T59 | an activity with several participants | PART | The participants' own name, phone and role are shown from the child rows (`u_user`, `u_number_mobile`, `u_role`). The people plan reads those `u_user` identities (`schema/test_user_contacts_plan.py::test_every_place_a_person_is_named_counts`), but the activity dialog does not yet show the person's own row beside the snapshot |
| T60 | a missing phone / an unlinked person | OK | `schema/test_record_contacts.py` (`phone_unavailable`, `no_contact`; nobody is picked to fill a place); `frontend/tests/RecordContacts.test.tsx` |
| T61 | a request moves 2 to 4 or 5 | OK | `schema/test_request_visibility.py`; `schema/search/test_hidden_requests_in_a_stale_index.py` |
| T62 | a request returns 5 to 2 | OK | `schema/test_request_visibility.py` |
| T63 | 0, false, null and a missing key apart | OK | `schema/test_request_variables_edges.py`; `schema/test_registry_mirror.py` (a key the response did not carry leaves the value) |
| T64 | problem states 101, 102, 107 | OK | the dashboards' problem vocabulary tests (`schema/test_dashboards.py`) |
| T65 | an unresolved question-body binding | OK | `schema/test_record_dialog.py` (`unbound` fields are named once, nothing is invented) |
| T66 | the first journal entry is the caller, a bot or a work note | OK | `schema/test_first_response_plan.py` (the caller, automation authors, entries with no author) |
| T67 | an incomplete journal history | OK | `schema/test_dashboards.py::TestWhatTheStoredFactsCanSayAboutAFirstAnswer`; `schema/test_record_contacts.py::TestTheFirstAnswerHistory`; `frontend/tests/RecordContacts.test.tsx` |
| T68 | a missing first response | OK | `schema/test_dashboards.py` (no zero, not in any average) |
| T69 | False Urgent with the SLA evidence missing | OK | `sla_source_off`: `schema/test_dashboards.py` (the False Urgent card) |
| T70 | an answer after five minutes alone | OK (by absence) | the card has no such rule; it needs the SLA evidence and the impact (`schema/test_dashboards.py` False Urgent tests) |
| T71 | environment 2 with the other conditions | OK | `schema/test_dashboards.py::test_an_urgent_ticket_is_not_a_false_urgent_whatever_its_environment`; `frontend/tests/FalseUrgentEnvironment.test.tsx` |
| T72 | name and phone only in the user projection | OK | `schema/test_user_contacts_plan.py::test_it_is_one_get_to_one_table_with_exactly_the_four_fields` |

## T73-T84: registry, AI, closed network

| ID | Scenario | Status | Evidence / note |
|---|---|---|---|
| T73 | a field is added to the registry | PART | The next round asks for it, stores it and the dialog shows it (`schema/test_record_dialog.py::TestAddingAndRemovingAFieldIsTheRegistrys`). History is not filled in (stated in the registry header); no per-field coverage marker exists yet |
| T74 | a field is removed | OK | The old value is neither asked for nor shown, nothing dropped: the same class; the dialog's fixed part now obeys too: `schema/test_registry_governs_core.py` (X14) |
| T75 | a required field missing / an ACL change | PART | A missing dot-walked key is `capability_missing` and writes nothing (`schema/test_request_variables_plan.py`, `schema/test_user_contacts_plan.py`). **ENV**: the integration account's real permissions on the company instance were never read |
| T76 | demo aliases or sys_ids in a company profile | OK | `schema/search/test_demo_trust.py`; the profile bindings are per profile and an empty one is unresolved (`servicenow/test_registry.py`); `budget_catalog_item` is empty in both profiles |
| T77 | starts with / ends with / contains | OK | `schema/search/test_query_semantics_matrix.py` |
| T78 | tomorrow, next week, next month | OK | `services/assistant/test_time_ranges.py`; `services/assistant/test_time_semantics_matrix.py` |
| T79 | an activity overlapping the range | OK | `schema/test_activity_coordination_schedule.py`; `schema/test_activity_files_window.py` (the files list names the activities the round pulled; the board's window decides whose bytes come first) |
| T80 | AI asked about a hidden record / a blocked source | PART | Hidden: `schema/search/test_hidden_requests_in_a_stale_index.py`. A blocked source is shown in the dialog (`variables_coverage`); the AI's answer does not yet carry the coverage state |
| T81 | source text that addresses the model | PART | Source text is data, never a prompt (the retrieval prompt tests, `ai_eval`); no dedicated adversarial suite on a record's text |
| T82 | a demo source resembling company data | OK | `schema/search/test_demo_trust.py` |
| T83 | a content change updates the derived cache | OK | `schema/test_record_facts.py` (a classification is asked again only when its input changes) |
| T84 | no outbound internet | OK + STATIC | `schema/search/test_offline_runtime.py`; `test_frontend_has_no_external_assets.py` (nothing the page loads comes from another host) |

## X01-X28: the 2026-10-19 brief

| ID | Scenario | Status | Evidence / note |
|---|---|---|---|
| X01 | the answer changed, the RITM and the link did not | OK | = T32 |
| X02 | the definition changed only | OK | = T34 |
| X03 | a relink to an old answer keeps no old value | OK | `schema/test_request_variables_edges.py` |
| X04 | zero, empty and cleared are different | OK | = T36/T37/T63 |
| X05 | a phone changed with no ticket change | OK | = T55 |
| X06 | an old user new locally, no GET per person | OK | = T57 |
| X07 | a cleared phone does not fall back | OK | = T56 |
| X08 | opening every kind of modal makes no ServiceNow I/O | STATIC | = T15 |
| X09 | a busy children cycle stays one GET per table | OK | `schema/test_activity_children_strict_cycle.py`; `schema/test_activity_children_delta.py`. **Not shown live**: no busy slot has run on the demonstration since the change |
| X10 | manual, restart and two workers share one budget | OK | = T03 |
| X11 | a stale worker neither sends nor advances | OK | = T06 |
| X12 | a crash before the answer is not an answer | OK | `schema/test_acceptance_gaps.py::TestAProcessThatDiedBetweenTheClaimAndTheAnswer` |
| X13 | missing or contradicting evidence does not advance | OK | = T23/T24 |
| X14 | a removed core field does not come back | PART | The dialog now obeys the registry for the description and the project (`schema/test_registry_governs_core.py`). The assistant's rendering of number, title, status, times and team is code-managed and does not consult the registry |
| X15 | a non-attribute source is governed or refused | PART | The same: core columns are the code's; the registry declares them but governs only the open-ended `attributes` and, now, the dialog's fixed text and project |
| X16 | a clone with a ledger of its own cannot reach the source | **GAP (procedure)** | Nothing in the code can tell a clone from the original: the instance guard compares hosts, and a clone carries the same row. Run a clone with the network to the instance blocked, or under one authority (`docs/operations/BOOTSTRAP.md`, section 6) |
| X17 | a restore from the local backup, all HTTP blocked | OK (rehearsed) | Rehearsed on 2026-10-19: a custom-format dump of the demonstration database was restored into an isolated database and compared table by table (65 tables, identical counts); migrations 0048 and 0049 then applied to the clone. Not an automated test |
| X18 | the first load brings an old unchanged record | OK | `schema/test_bootstrap.py::TestStagedBatches` (rows from the first week of the month, never touched since) |
| X19 | an interrupted first load resumes | OK | `schema/test_bootstrap.py::test_a_failed_request_blocks_the_load_and_resume_continues_without_repeats`; `TestTheOfflineWayIn::test_a_load_that_stopped_halfway_resumes_after_the_last_committed_batch` |
| X20 | a change during the first load is caught up | OK | `schema/test_bootstrap.py::TestTheHandOverAndTheVerification::test_the_delta_reads_what_changed_after_the_anchor_and_the_load_is_then_verified` |
| X21 | two tables in the reverse order | PART | References are raw identities, so order does not matter to the mirror; a person not yet read is `pending` (`schema/test_record_contacts.py`). No test loads two tables in both orders |
| X22 | a scope change during the load is not a false "complete" | OK | `schema/test_bootstrap.py::test_a_scope_that_has_begun_is_not_silently_changed` |
| X23 | demonstration identities do not enter the company | OK + procedure | `schema/test_instance_identity.py` (a database belongs to one instance); the company starts from an empty database (`BOOTSTRAP.md`, section 7) |
| X24 | a candidate response is not in the proven average | OK | `schema/test_dashboards.py::TestTheFirstResponseSaysWhereItCameFrom`; `TestWhatTheStoredFactsCanSayAboutAFirstAnswer` |
| X25 | a cohort of 121 gets its turns | OK | `schema/test_first_response_plan.py::test_every_waiting_ticket_gets_a_turn_when_more_wait_than_one_request_names` |
| X26 | a hidden ticket stays hidden in a stale index and in the AI | OK | `schema/search/test_hidden_requests_in_a_stale_index.py` |
| X27 | one SLA policy: the tooltip and the colour agree | PART | The backend table (`dashboards/first_response_sla.py`) and the frontend constant agree (15/30) and are tested apart; no single test compares the two. The owner has not decided 10/20 against 15/30 |
| X28 | start-up without internet depends on no CDN | OK + STATIC | = T84 |

## Reading the gaps

* **T34/T38/X02** were one defect - a question's own text and order were on neither clock the variables
  plan read - and are closed by a third `NQ` branch on `sc_item_option.item_option_new.sys_updated_on`
  with its own position (no extra request). What remains of T38 is only that nothing is deleted.
* **T46** is the missing link between a plan's scope and its checkpoint; the first load has it, the
  hourly plans do not.
* **X16** is a procedure, not code.
* **ENV** items cannot be settled here: the integration account's permissions (T75), the count header
  and ACL behaviour of the company's instance (T25), a busy slot (X09).
