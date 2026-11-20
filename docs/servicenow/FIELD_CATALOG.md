# קטלוג שדות ServiceNow

> **קובץ זה נוצר אוטומטית** מ־`config/servicenow_schema.toml` (`python -m app.jobs.export_servicenow_schema --write`). אין לערוך אותו ידנית: בדיקה מוודאת שהוא זהה למה שה־registry מפיק.

הסימונים בעמודת ״ראיה״: `USER_CONFIRMED` נאמר במפורש על ידי המשתמש · `PHOTO_OBSERVED` נקרא מצילום (אינו מעיד על טיפוס האחסון) · `REPO_VERIFIED` אומת בקוד · `DEV_VERIFIED` נבדק מול ה־PDI בלבד · `COMPANY_UNVERIFIED` מתוכנן לחברה ללא בדיקה חיה · `UNKNOWN` חסר מידע.

פרופיל **company** הוא ServiceNow של החברה (כפי שנקרא מהצילומים); **pdi_demo** הוא סביבת הפיתוח, שאינה החברה: שדות מותאמים עשויים להיות חסרים בה וה־choices שונים. כל מה שנקרא מה־PDI הוא נתוני דמו.

## פרופילים ו־bindings

| binding | company | pdi_demo |
|---|---|---|
| `budget_catalog_item` | — | — |
| `problem_description` | `u_internal_info` | `description` |
| `request_requester` | `u_requested_for` | `u_requested_for` |

binding ריק = **לא קושר**: השדה מופיע בקטלוג, אינו נדרש מהמקור ואינו מוצג, ואיש אינו ממלא אותו בניחוש.

## מקורות

| מקור | טבלה | מופעל | תקציב GET לסבב | ניהול | שדה cursor |
|---|---|---|---|---|---|
| `incident` | `incident` | כן | 1 | registry | `sys_updated_on` |
| `problem` | `problem` | כן | 1 | registry | `sys_updated_on` |
| `request_item` | `sc_req_item` | כן | 1 | registry | `sys_updated_on` |
| `request_variables` | `sc_item_option_mtom` | לא | 1 | plan | `sys_updated_on` |
| `sys_user` | `sys_user` | לא | 1 | plan | `sys_updated_on` |
| `first_response` | `sys_journal_field` | לא | 1 | plan | `sys_created_on` |
| `task_sla` | `task_sla` | לא | 1 | plan | `sys_updated_on` |
| `contract_sla` | `contract_sla` | לא | 1 | plan | `sys_updated_on` |
| `sla_response` | `task_sla` | כן | 1 | plan | `sys_updated_on` |
| `change_request` | `change_request` | כן | 1 | code | `sys_updated_on` |
| `cmdb_ci_service` | `cmdb_ci_service` | לא | 1 | code | `sys_updated_on` |
| `kb_category` | `kb_category` | כן | 1 | plan | `sys_updated_on` |
| `sys_user_group` | `sys_user_group` | לא | 1 | code | `sys_updated_on` |
| `activity_children` | `u_*` | כן | 1 | code | `sys_updated_on` |
| `sys_attachment` | `sys_attachment` | כן | 1 | code | `sys_updated_on` |

### `incident` — `incident`

מצב: פעיל · dataset: `incidents` · ניהול: registry · תקציב: 1 GET לסבב

שדות זהות וזמן חובה: `sys_id`, `sys_created_on`, `sys_updated_on`

מצבים שאינם מוצגים (נקלטים אך מוסתרים בכל תצוגה): `3`, `8`

| מפתח | תווית | נתיב — חברה | נתיב — PDI | טיפוס | יעד אחסון | מצב | מוצג | AI | ראיה | הערה |
|---|---|---|---|---|---|---|---|---|---|---|
| `number` | מספר | `number` | `number` | `string` | עמודה `number` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `short_description` | כותרת | `short_description` | `short_description` | `string` | עמודה `short_description` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `description` | תיאור | `description` | `description` | `text` | עמודה `description` | פעיל | כן | לא | `REPO_VERIFIED` | Shown as the generic description until the category-dependent body below is resolved. |
| `state` | מצב | `state` | `state` | `integer` ← `incident_state` | עמודה `state` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `category` | מטרת הפנייה | `category` | `category` | `string` ← `incident_category` | עמודה `category` | פעיל | כן | כן | `PHOTO_OBSERVED` | עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `impact` | Impact | `impact` | `impact` | `integer` ← `incident_impact` | עמודה `impact` | פעיל | כן | כן | `USER_CONFIRMED` | — |
| `environment` | סביבה | `u_environment` | `u_environment` | `string` ← `incident_environment` | עמודה `u_environment` | פעיל | כן | כן | `PHOTO_OBSERVED` | Typed by the owner as u_enviroment; the screenshot says u_environment, which is bound. Absent from the PDI. · עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `caller_name` | פונה | `caller_id.name` | `caller_id.name` | `string` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | Dot-walked in the incident read; no sys_user mirror. |
| `caller_phone` | טלפון | `caller_id.mobile_phone` | `caller_id.mobile_phone` | `string` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | A string, never a number (a leading zero or + is kept). |
| `u_project` | פרויקט | `u_project` | `u_project` | `reference` | עמודה `u_project` | פעיל | כן | לא | `REPO_VERIFIED` | Shown by its display text (u_project_name), which arrives in the same response. |
| `assignment_group` | צוות | `assignment_group` | `assignment_group` | `reference` | עמודה `assignment_group` | פעיל | כן | לא | `REPO_VERIFIED` | Resolved to a name through sys_user_group, never a separate lookup. That table is filled from the records' own group names (`assignment_group_ref`) and is no longer read from ServiceNow. |
| `opened_at` | נפתח | `opened_at` | `opened_at` | `glide_date_time` | עמודה `opened_at` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `resolved_at` | נפתר | `resolved_at` | `resolved_at` | `glide_date_time` | עמודה `resolved_at` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `closed_at` | נסגר | `closed_at` | `closed_at` | `glide_date_time` | עמודה `closed_at` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `business_impact` | השפעה עסקית/שינוי לאחרונה | `u_how_does_it_affect_your_business` | `u_how_does_it_affect_your_business` | `text` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | The screenshot wraps the name as u_how_does_it_affect_your_busines + s; read as ..._business. Verify. · מוצג כאשר: לא (`category` = `question`) |
| `affected_resource` | משאב מושפע | `u_affected_resource` | `u_affected_resource` | `text` | JSONB attributes | פעיל | לא | לא | `USER_CONFIRMED` | Joined to the incident's body, after the business-impact text. |
| `custom_variable_2` | משתנה מותאם 2 | `u_custom_variable_2` | `u_custom_variable_2` | `text` | JSONB attributes | פעיל | לא | לא | `USER_CONFIRMED` | Joined to the incident's body, after the affected resource. |
| `custom_variable_3` | משתנה מותאם 3 | `u_custom_variable_3` | `u_custom_variable_3` | `text` | JSONB attributes | פעיל | לא | לא | `USER_CONFIRMED` | Joined to the incident's body, after custom variable 2. |
| `service_provider` | היכן הקוד רץ | `u_service_provider` | `u_service_provider` | `list` ← `service_provider` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | מוצג כאשר: לא (`category` = `question`) |
| `shared_group` | קבוצה משותפת | `u_shared_group` | `u_shared_group` | `reference` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | Its display text is kept; the identity is not shown. |
| `assigned_to` | מטפל | `assigned_to` | `assigned_to` | `reference` | עמודה `assigned_to` | פעיל | לא | לא | `REPO_VERIFIED` | Read by the existing mirror; no consumer in the dialog. |
| `assignment_group_ref` | צוות (שם) | `assignment_group` | `assignment_group` | `reference` | JSONB attributes | פעיל | לא | לא | `REPO_VERIFIED` | The group's identity and display name from the same two-sided answer as `assignment_group`: where the team names come from since the group table is no longer read from ServiceNow (the owner, 2026-11-07). The record-facts step `team_names` fills `sys_user_group` from it. |
| `business_service_ref` | שירות (שם) | `business_service` | `business_service` | `reference` | JSONB attributes | פעיל | לא | לא | `REPO_VERIFIED` | The service's identity and display name from the same two-sided answer as `business_service`: where the service names come from since the service catalogue (`cmdb_ci_service`) is no longer read from ServiceNow (the owner, 2026-11-09). The record-facts step `service_names` fills `cmdb_ci_service` from it, and the service's team from `kb_category`. |
| `caller_id` | פונה (מזהה) | `caller_id` | `caller_id` | `reference` | עמודה `caller_id` | פעיל | לא | לא | `REPO_VERIFIED` | — |
| `caller_user_name` | שם משתמש של הפונה | `caller_id.user_name` | `caller_id.user_name` | `string` | JSONB attributes | פעיל | לא | לא | `COMPANY_UNVERIFIED` | Only for the first-response rule: the caller's own journal entries are not an answer. |

שדות שאינם נמשכים:

- `u_chatbot_conversation_log` — a reference to whole conversations; never synchronised
- `u_subscribed_groups` — no consumer in the dialog; recommended off by the owner's own list
- `u_subscribed_users` — no consumer in the dialog; recommended off by the owner's own list
- `watch_list` — no consumer; a list of people, not part of the record's meaning

### `problem` — `problem`

מצב: פעיל · dataset: `problems` · ניהול: registry · תקציב: 1 GET לסבב

שדות זהות וזמן חובה: `sys_id`, `sys_created_on`, `sys_updated_on`

תוכנית/הגדרות:

- **classification_inputs**: `reason`, `reason_details`, `impact_list`, `affected_services`, `operational_significance`

| מפתח | תווית | נתיב — חברה | נתיב — PDI | טיפוס | יעד אחסון | מצב | מוצג | AI | ראיה | הערה |
|---|---|---|---|---|---|---|---|---|---|---|
| `number` | מספר | `number` | `number` | `string` | עמודה `number` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `short_description` | שם התקלה | `short_description` | `short_description` | `string` | עמודה `short_description` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `problem_description` | תיאור התקלה | `u_internal_info` | `description` | `text` | עמודה `u_internal_info` | פעיל | כן | כן | `USER_CONFIRMED` | The one description every consumer (dialog, search, assistant, classification) reads; the binding chooses the column. · עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `state` | מצב | `state` | `state` | `integer` ← `problem_state` | עמודה `state` | פעיל | כן | כן | `USER_CONFIRMED` | — |
| `service` | שירות | `cmdb_ci` | `cmdb_ci` | `reference` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | The form's Service is cmdb_ci; its display text arrives with the record. |
| `assignment_group` | צוות | `assignment_group` | `assignment_group` | `reference` | עמודה `assignment_group` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `affected_services` | שירותים מושפעים | `u_affected_services` | `u_affected_services` | `list` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | A list of references; the display texts are kept. Type to be verified against the company. |
| `operational_significance` | משמעות תפעולית | `u_details_of_operational_significance` | `u_details_of_operational_significance` | `text` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | The label is partly covered in the screenshot. |
| `impact_list` | השפעה | `u_impact` | `u_impact` | `list` ← `problem_impact` | JSONB attributes | פעיל | כן | כן | `PHOTO_OBSERVED` | NOT the incident impact: a different field with a different vocabulary, and multi-valued. |
| `reason` | סיבה לתקלה | `u_reason_incident` | `u_reason_incident` | `choice` ← `problem_reason` | עמודה `u_reason_incident` | פעיל | כן | כן | `PHOTO_OBSERVED` | עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `reason_details` | פירוט סיבת התקלה | `u_reason_incidents` | `u_reason_incidents` | `text` | JSONB attributes | פעיל | כן | כן | `PHOTO_OBSERVED` | u_reason_incidents (plural) is a different field from u_reason_incident. |
| `monitored` | האם עלה בניטור? | `u_monitor` | `u_monitor` | `boolean` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | false is an answer (no), not an empty field. |
| `merchav` | מרחב ענף | `u_merchav` | `u_merchav` | `choice` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | No value list in the screenshots: the instance's display text is shown as it arrives. |
| `work_start` | תחילת התקלה בפועל | `work_start` | `work_start` | `glide_date_time` | עמודה `work_start` | פעיל | כן | כן | `PHOTO_OBSERVED` | עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `work_end` | סיום התקלה בפועל | `work_end` | `work_end` | `glide_date_time` | עמודה `work_end` | פעיל | כן | כן | `PHOTO_OBSERVED` | עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `opened_at` | נפתחה | `opened_at` | `opened_at` | `glide_date_time` | עמודה `opened_at` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `resolved_at` | נפתרה | `resolved_at` | `resolved_at` | `glide_date_time` | עמודה `resolved_at` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `closed_at` | נסגרה | `closed_at` | `closed_at` | `glide_date_time` | עמודה `closed_at` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `allow_show_report` | הצגת דיווח ב-outages | `u_allow_show_report` | `u_allow_show_report` | `boolean` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | — |
| `incident_report` | דוח תקלה | `u_incident_report` | `u_incident_report` | `reference` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | Metadata only: whether a report is attached. The file itself is never downloaded by a sync. |
| `happened_in_the_past` | תקלה שהייתה בעבר | `u_problem_happened_in_the_past` | `u_problem_happened_in_the_past` | `boolean` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | — |
| `past_problem_date` | תאריך תקלת העבר | `u_past_problem_date` | `u_past_problem_date` | `glide_date` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | מוצג כאשר: `happened_in_the_past` = `True` |
| `assignment_group_ref` | צוות (שם) | `assignment_group` | `assignment_group` | `reference` | JSONB attributes | פעיל | לא | לא | `REPO_VERIFIED` | The group's identity and display name from the same two-sided answer as `assignment_group`: where the team names come from since the group table is no longer read from ServiceNow (the owner, 2026-11-07). The record-facts step `team_names` fills `sys_user_group` from it. |
| `business_service_ref` | שירות (שם) | `business_service` | `business_service` | `reference` | JSONB attributes | פעיל | לא | לא | `REPO_VERIFIED` | The service's identity and display name from the same two-sided answer as `business_service`: where the service names come from since the service catalogue (`cmdb_ci_service`) is no longer read from ServiceNow (the owner, 2026-11-09). The record-facts step `service_names` fills `cmdb_ci_service` from it, and the service's team from `kb_category`. |
| `internal_info` | Internal info | `u_internal_info` | `u_internal_info` | `text` | עמודה `u_internal_info` | פעיל | לא | לא | `USER_CONFIRMED` | The company's column. Declared in every profile so the mirror can type it; which column the text is read from is the binding below. · עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |

### `request_item` — `sc_req_item`

מצב: פעיל · dataset: `request_items` · ניהול: registry · תקציב: 1 GET לסבב

שדות זהות וזמן חובה: `sys_id`, `sys_created_on`, `sys_updated_on`

מצבים שאינם מוצגים (נקלטים אך מוסתרים בכל תצוגה): `4`, `5`

| מפתח | תווית | נתיב — חברה | נתיב — PDI | טיפוס | יעד אחסון | מצב | מוצג | AI | ראיה | הערה |
|---|---|---|---|---|---|---|---|---|---|---|
| `number` | מספר | `number` | `number` | `string` | עמודה `number` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `catalog_item_name` | שם הבקשה | `cat_item.name` | `cat_item.name` | `string` | JSONB attributes | פעיל | כן | כן | `PHOTO_OBSERVED` | cat_item is the catalogue item and the request's name; its name is dot-walked, no catalogue lookup. |
| `short_description` | שם הבקשה | `cat_item.name` | `cat_item.name` | `string` | עמודה `short_description` | פעיל | לא | לא | `USER_CONFIRMED` | Compatibility title column only: filled from cat_item.name, never fetched as short_description. The catalogue name is shown once. · עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `description` | תיאור | `description` | `description` | `text` | עמודה `description` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `requester_name` | מבקש | `u_requested_for.name` | `u_requested_for.name` | `string` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | Dot-walked from the request's own `u_requested_for` column (`u_requested_for.name`) in the same read; no sys_user mirror. |
| `requester_phone` | טלפון | `u_requested_for.mobile_phone` | `u_requested_for.mobile_phone` | `string` | JSONB attributes | פעיל | כן | לא | `PHOTO_OBSERVED` | A string, never a number. A snapshot: a phone changed on the user alone does not move the request. |
| `state` | מצב | `state` | `state` | `integer` ← `request_state` | עמודה `state` | פעיל | כן | כן | `USER_CONFIRMED` | — |
| `assignment_group` | צוות | `assignment_group` | `assignment_group` | `reference` | עמודה `assignment_group` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `opened_at` | נפתחה | `opened_at` | `opened_at` | `glide_date_time` | עמודה `opened_at` | פעיל | כן | לא | `REPO_VERIFIED` | — |
| `closed_at` | נסגרה | `closed_at` | `closed_at` | `glide_date_time` | עמודה `closed_at` | פעיל | כן | לא | `USER_CONFIRMED` | The end of the request's timeline (2026-10-22). The task's own closing time; null until the request is closed. · עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `business_service` | שירות | `business_service` | `business_service` | `reference` | עמודה `business_service` | פעיל | כן | לא | `USER_CONFIRMED` | The service the request is for (2026-10-22): a column of every Requests table. A reference to cmdb_ci_service, shown by that service's name. · עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `u_project` | פרויקט | `variables.u_project` | `variables.u_project` | `reference` | עמודה `u_project` | פעיל | כן | לא | `USER_CONFIRMED` | A catalogue variable of the request (the owner, 2026-11-07), a Reference one, dot-walked in the one read of sc_req_item: `variables.u_project` - identity and display text from the same answer. No longer a column of `sc_req_item`. The typed mirror column keeps its old name; a request whose catalogue item has no such variable returns nothing and the stored value is left alone. · עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `cluster` | קלאסטר | `variables.cluster` | `variables.cluster` | `string` | עמודה `cluster` | פעיל | כן | כן | `USER_CONFIRMED` | A catalogue variable of the request (2026-11-03), dot-walked in the one read of sc_req_item: `variables.cluster`. Kept by its display text, so a choice reads as its label. Not a column of the table: a catalogue item with no such variable returns nothing and the stored value is left alone. The Requests page filters by it, lists it as a column, and the record's dialog draws it beside the project. · עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `requested_cpu` | CPU מבוקש (משתנה) | `variables.requested_cpu` | `variables.requested_cpu` | `string` | JSONB attributes | פעיל | לא | לא | `USER_CONFIRMED` | The catalogue variable `requested_cpu` ("Additional Amount of CPU (Limits)"), by name. |
| `requested_ram` | זיכרון מבוקש (משתנה) | `variables.requested_ram` | `variables.requested_ram` | `string` | JSONB attributes | פעיל | לא | לא | `USER_CONFIRMED` | The catalogue variable `requested_ram` ("Additional Amount of RAM (GiB)"), by name. The unit is the question's (GiB), see `[units]` of `config/request_form_variables.toml`. |
| `requested_block_storage` | אחסון בלוקים מבוקש (משתנה) | `variables.requested_block_storage` | `variables.requested_block_storage` | `string` | JSONB attributes | פעיל | לא | לא | `USER_CONFIRMED` | The catalogue variable `requested_block_storage` ("Additional Amount of Block Storage (GiB)"), by name. |
| `requested_object_storage` | אחסון אובייקטים מבוקש (משתנה) | `variables.requested_object_storage` | `variables.requested_object_storage` | `string` | JSONB attributes | פעיל | לא | לא | `USER_CONFIRMED` | The catalogue variable `requested_object_storage` ("Additional Amount of Object Storage (GiB)"), by name. |
| `group_parent` | קבוצת האב של הצוות | `assignment_group.parent` | `assignment_group.parent` | `reference` | JSONB attributes | פעיל | לא | לא | `COMPANY_UNVERIFIED` | Measured on the demonstration instance (2026-11-07): `{value: parent sys_id, display_value: parent name}`; the integration user must be allowed to read the parent through the reference, as it was to read `sys_user_group.parent` when the table was mirrored. · עמודה אופציונלית: אינה בהכרח קיימת במקור (נשמר ערך קיים אם לא הוחזרה) |
| `assigned_to` | מטפל | `assigned_to` | `assigned_to` | `reference` | עמודה `assigned_to` | כבוי (לא נמשך) | לא | לא | `USER_CONFIRMED` | Not needed on requests: no longer asked for. The column stays (nothing is dropped); the old value is not shown or exposed. |
| `assignment_group_ref` | צוות (שם) | `assignment_group` | `assignment_group` | `reference` | JSONB attributes | פעיל | לא | לא | `REPO_VERIFIED` | The group's identity and display name from the same two-sided answer as `assignment_group`: where the team names come from since the group table is no longer read from ServiceNow (the owner, 2026-11-07). The record-facts step `team_names` fills `sys_user_group` from it. |
| `business_service_ref` | שירות (שם) | `business_service` | `business_service` | `reference` | JSONB attributes | פעיל | לא | לא | `REPO_VERIFIED` | The service's identity and display name from the same two-sided answer as `business_service`: where the service names come from since the service catalogue (`cmdb_ci_service`) is no longer read from ServiceNow (the owner, 2026-11-09). The record-facts step `service_names` fills `cmdb_ci_service` from it, and the service's team from `kb_category`. |
| `cat_item` | פריט קטלוג (מזהה) | `cat_item` | `cat_item` | `reference` | עמודה `cat_item` | פעיל | לא | לא | `REPO_VERIFIED` | — |
| `opened_by` | נפתח על ידי | `opened_by` | `opened_by` | `reference` | עמודה `opened_by` | כבוי (לא נמשך) | לא | לא | `REPO_VERIFIED` | Found by the request audit: no screen, query or assistant answer reads it (the person of a request is the requested-for binding). Not asked for any more; the column stays. |
| `requester_id` | מבקש (מזהה) | `u_requested_for` | `u_requested_for` | `reference` | JSONB attributes | פעיל | לא | לא | `REPO_VERIFIED` | The requested-for user's identity, so the narrow sys_user plan can keep the person's own name and phone current. Same read, no extra request. |
| `u_block` | אחסון בלוקים (עמודה ישנה) | `u_block` | `u_block` | `decimal` | עמודה `u_block` | כבוי (לא נמשך) | לא | לא | `USER_CONFIRMED` | Retired: the budget answers come from the request's variables (requested_block_storage), not from this column. Not asked for any more; the column stays and its old value is not shown. |
| `u_cpu` | CPU (עמודה ישנה) | `u_cpu` | `u_cpu` | `decimal` | עמודה `u_cpu` | כבוי (לא נמשך) | לא | לא | `USER_CONFIRMED` | Retired: the budget answers come from the request's variables (requested_cpu), not from this column. Not asked for any more; the column stays and its old value is not shown. |
| `u_memory` | זיכרון (עמודה ישנה) | `u_memory` | `u_memory` | `decimal` | עמודה `u_memory` | כבוי (לא נמשך) | לא | לא | `USER_CONFIRMED` | Retired: the budget answers come from the request's variables (requested_ram), not from this column. Not asked for any more; the column stays and its old value is not shown. |
| `u_object` | אחסון אובייקטים (עמודה ישנה) | `u_object` | `u_object` | `decimal` | עמודה `u_object` | כבוי (לא נמשך) | לא | לא | `USER_CONFIRMED` | Retired: the budget answers come from the request's variables (requested_object_storage), not from this column. Not asked for any more; the column stays and its old value is not shown. |

שדות שאינם נמשכים:

- `assigned_to` — USER_CONFIRMED: not needed on requests; no longer asked for
- `short_description` — USER_CONFIRMED: absent in the company; the request name is cat_item.name
- `stage` — USER_CONFIRMED: not needed; not read and not shown
- `watch_list` — no consumer; not part of the record's meaning

### `request_variables` — `sc_item_option_mtom`

מצב: **כבוי** — the owner (2026-11-07): the variables are asked for by name in the request's own read (variables.<name> in sc_req_item); a variable change moves the request's sys_updated_on · dataset: `request_variables` · ניהול: plan · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **capability**: `company_unverified`
- **catalog_item_binding**: `budget_catalog_item`
- **exclude_names**: `d_metadata`
- **logical_cursors**: `ownership` = `sys_updated_on`, `option` = `sc_item_option.sys_updated_on`, `definition` = `sc_item_option.item_option_new.sys_updated_on`
- **masked_name_patterns**: `password`, `passwd`, `secret`, `token`, `api_key`, `apikey`, `credential`
- **optional_request_fields**: `sc_item_option.item_option_new.order`, `sc_item_option.item_option_new.type`
- **plan**: `ownership_dotwalk`
- **question_prefix**: `Additional Amount of`
- **reason_disabled**: `the owner (2026-11-07): the variables are asked for by name in the request's own read (variables.<name> in sc_req_item); a variable change moves the request's sys_updated_on`
- **request_fields**: `sys_id`, `sys_created_on`, `sys_updated_on`, `request_item`, `sc_item_option`, `sc_item_option.sys_created_on`, `sc_item_option.sys_updated_on`, `sc_item_option.value`, `sc_item_option.item_option_new`, `sc_item_option.item_option_new.name`
- **scope**: `request_item.cat_itemISNOTEMPTY`, `sc_item_option.item_option_new.nameISNOTEMPTY`

### `sys_user` — `sys_user`

מצב: **כבוי** — the owner (2026-11-06): the person's name and phone are dot-walked in the record's own read · dataset: `user_contacts` · ניהול: plan · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **capability**: `company_unverified`
- **max_pending**: `50`
- **plan**: `user_contacts`
- **reason_disabled**: `the owner (2026-11-06): the person's name and phone are dot-walked in the record's own read`
- **request_fields**: `sys_id`, `name`, `mobile_phone`, `sys_updated_on`
- **retry_not_found_days**: `7`
- **window_max_hours**: `72`

### `first_response` — `sys_journal_field`

מצב: **כבוי** — None · dataset: `first_response` · ניהול: plan · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **cohort**: `urgent_incidents`
- **cohort_max_ids**: `120`
- **evidence_level**: `journal_comments_by_other_than_caller`
- **exclude_authors**: `system`, `guest`
- **lookback_days**: `90`
- **plan**: `urgent_cohort_journal`
- **rule_version**: `first-response-urgent-v1`
- **scope**: `name=incident`, `element=comments`
- **window_max_hours**: `48`

### `task_sla` — `task_sla`

מצב: **כבוי** — company: pulling task_sla was cancelled by the owner; the False Urgent base needs it (reported) · dataset: `sla_matches` · ניהול: plan · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **plan**: `window_delta`
- **reason_disabled**: `company: pulling task_sla was cancelled by the owner; the False Urgent base needs it (reported)`

### `contract_sla` — `contract_sla`

מצב: **כבוי** — needed only with task_sla · dataset: `sla_matches` · ניהול: plan · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **plan**: `window_delta`
- **reason_disabled**: `needed only with task_sla`

### `sla_response` — `task_sla`

מצב: פעיל · dataset: `first_response_sla` · ניהול: plan · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **plan**: `window_delta`
- **reason_disabled**: `needs FIRST_RESPONSE_SLA_SYS_IDS: the sys_ids of the four Priority SLA definitions`

### `change_request` — `change_request`

מצב: פעיל · dataset: `changes` · ניהול: code · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **note**: `The ChangeForge source contract is exhaustive: thirteen typed columns and no more. The owner's added form fields (2026-11-04) are the only addition, and they are `attributes` fields below - riding the same one read and kept in `change_request.attributes`, never typed columns.`
- **physical_fields**: `sys_id`, `number`, `sys_created_on`, `sys_updated_on`, `u_state`, `short_description`, `description`, `u_type`, `start_date`, `end_date`, `assignment_group`, `business_service`, `u_duration`

| מפתח | תווית | נתיב — חברה | נתיב — PDI | טיפוס | יעד אחסון | מצב | מוצג | AI | ראיה | הערה |
|---|---|---|---|---|---|---|---|---|---|---|
| `operational_impact` | השפעה ייחודית | `u_operational_impact_selectbox` | `u_operational_impact_selectbox` | `list` ← `change_operational_impact` | JSONB attributes | פעיל | כן | לא | `USER_CONFIRMED` | A glide list whose values are choices of the field itself (not a table): 999 No impact, 2-12 the impacts. Shown by the instance's own display text, joined with a comma and a space; the choice set below is only the fallback when no display text arrives. |
| `affected_sites` | אתרים מושפעים | `u_affected_sites` | `u_affected_sites` | `list` | JSONB attributes | פעיל | כן | לא | `USER_CONFIRMED` | A glide list of references to cmdb_ci_datacenter. The datacenter table is never imported: the display names arrive with the activity in the same read. A name is shown without the word Region ("Region Eyal" is "Eyal"), joined with a comma and a space. |
| `merhav` | מרחב | `u_merhav` | `u_merhav` | `choice` | JSONB attributes | פעיל | כן | לא | `USER_CONFIRMED` | The area of the activity, shown beside the position in the record dialog's header: grey for "נוק האוט הממשלתי", red for any other value. Its type is not known (a choice or a text); the display text is shown as it arrives. Not the problem's `u_merchav`. |

### `cmdb_ci_service` — `cmdb_ci_service`

מצב: **כבוי** — the owner (2026-11-09): service names come from the records, the team from kb_category; see service_names · dataset: `services` · ניהול: code · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **derived_from**: `kb_category`, `incident`, `problem`, `sc_req_item`
- **physical_fields**: `sys_id`, `sys_updated_on`, `sys_created_on`, `name`, `number`, `short_description`, `operational_status`, `assignment_group`
- **reason_disabled**: `the owner (2026-11-09): service names come from the records, the team from kb_category; see service_names`

### `kb_category` — `kb_category`

מצב: פעיל · dataset: `service_categories` · ניהול: plan · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **note**: `Weekly. The team of a service is the parent knowledge category of the service's category.`
- **plan**: `window_delta`
- **refresh_every_hours**: `168`

### `sys_user_group` — `sys_user_group`

מצב: **כבוי** — the owner (2026-11-07): team names come from the records' own group names; see team_names · dataset: `user_groups` · ניהול: code · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **derived_from**: `incident`, `problem`, `sc_req_item`
- **physical_fields**: `sys_id`, `sys_updated_on`, `name`, `parent`
- **reason_disabled**: `the owner (2026-11-07): team names come from the records' own group names; see team_names`

### `activity_children` — `u_*`

מצב: פעיל · dataset: `activity_children` · ניהול: code · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **note**: `Six related tables, read by the activity-children job; their columns are discovered and kept explicit per section.`
- **tables**: `u_perform_change`, `u_risk_management`, `u_roll_back`, `u_total_roll_back`, `u_list_activity_promotions`, `u_preliminary_actions_preparations`

### `sys_attachment` — `sys_attachment`

מצב: פעיל · dataset: `attachments` · ניהול: code · תקציב: 1 GET לסבב

תוכנית/הגדרות:

- **note**: `Metadata for the files window; file bytes are a separate, bounded download.`

## רשימות בחירה (choices)

### `change_operational_impact`

**company**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `999` | אין השפעה | — | — | — |
| `2` | איטיות | — | — | — |
| `3` | השבתה | — | — | — |
| `4` | ריצוד | — | — | — |
| `5` | ירידה משרידות | — | — | — |
| `6` | ניתוק רגעי | — | — | — |
| `7` | סיכון לריצודים | — | — | — |
| `8` | השבתה חלקית | — | — | — |
| `9` | השבתה מלאה | — | — | — |
| `10` | השבתת יכולת | — | — | — |
| `11` | פער בתעבורת מידע | — | — | — |
| `12` | סיכון להשפעה | — | — | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `999` | אין השפעה | — | — | — |
| `2` | איטיות | — | — | — |
| `3` | השבתה | — | — | — |
| `4` | ריצוד | — | — | — |
| `5` | ירידה משרידות | — | — | — |
| `6` | ניתוק רגעי | — | — | — |
| `7` | סיכון לריצודים | — | — | — |
| `8` | השבתה חלקית | — | — | — |
| `9` | השבתה מלאה | — | — | — |
| `10` | השבתת יכולת | — | — | — |
| `11` | פער בתעבורת מידע | — | — | — |
| `12` | סיכון להשפעה | — | — | — |

### `incident_category`

**company**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `customer issue` | Customer (account/user) Issue | — | — | — |
| `usage/configuration issue` | Usage/Configuration Issue | — | — | — |
| `data importing` | Data Importing | — | — | — |
| `performance issue` | Performance Issue | — | — | — |
| `bug` | Bug | — | — | — |
| `feature request` | Feature Request | — | — | — |
| `question` | Question | — | — | — |
| `other` | Other | — | — | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `customer issue` | Customer (account/user) Issue | — | — | — |
| `usage/configuration issue` | Usage/Configuration Issue | — | — | — |
| `data importing` | Data Importing | — | — | — |
| `performance issue` | Performance Issue | — | — | — |
| `bug` | Bug | — | — | — |
| `feature request` | Feature Request | — | — | — |
| `question` | Question | — | — | — |
| `other` | Other | — | — | — |

### `incident_environment`

**company**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `1` | Non production | — | non_production | — |
| `4` | Pre production | — | pre_production | — |
| `2` | Production | — | production | — |
| `3` | I don't know / Not relevant | — | unknown | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `1` | Non production | — | non_production | — |
| `4` | Pre production | — | pre_production | — |
| `2` | Production | — | production | — |
| `3` | I don't know / Not relevant | — | unknown | — |

### `incident_impact`

**company**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `3` | Low | — | low | 4 |
| `2` | Normal | — | normal | 3 |
| `1` | High | — | high | 2 |
| `4` | Urgent | — | urgent | 1 |

**pdi_demo**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `3` | Low | — | low | 4 |
| `2` | Normal | — | normal | 3 |
| `1` | High | — | high | 2 |
| `4` | Urgent | — | urgent | 1 |

### `incident_state`

**company**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `1` | New | חדש | new | — |
| `2` | In Progress | בטיפול | in_progress | — |
| `3` | On Hold | בהמתנה | — | — |
| `4` | Awaiting Caller | ממתין לפונה | awaiting_caller | — |
| `6` | Resolved | נפתר | closed | — |
| `7` | Closed | סגור | closed | — |
| `8` | Canceled | בוטל | — | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `1` | New | חדש | new | — |
| `2` | In Progress | בטיפול | in_progress | — |
| `3` | On Hold | בהמתנה | — | — |
| `4` | Awaiting Caller | ממתין לפונה | awaiting_caller | — |
| `6` | Resolved | נפתר | closed | — |
| `7` | Closed | סגור | closed | — |
| `8` | Canceled | בוטל | — | — |

### `problem_impact`

**company**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `1` | איטיות | — | — | — |
| `2` | השבתה חלקית | — | — | — |
| `3` | השבתה מלאה | — | — | — |
| `4` | השבתת יכולת | — | — | — |
| `5` | ירידה בשרידות | — | — | — |
| `6` | ללא השפעה | — | — | — |
| `7` | פער בתעבורת מידע | — | — | — |
| `8` | ריצודים | — | — | — |
| `9` | סיכון להשפעה | — | — | — |
| `10` | סיכון לריצודים | — | — | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `1` | איטיות | — | — | — |
| `2` | השבתה חלקית | — | — | — |
| `3` | השבתה מלאה | — | — | — |
| `4` | השבתת יכולת | — | — | — |
| `5` | ירידה בשרידות | — | — | — |
| `6` | ללא השפעה | — | — | — |
| `7` | פער בתעבורת מידע | — | — | — |
| `8` | ריצודים | — | — | — |
| `9` | סיכון להשפעה | — | — | — |
| `10` | סיכון לריצודים | — | — | — |

### `problem_reason`

**company**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `1` | טעות אנוש | — | — | — |
| `2` | תקלה אפליקטיבית | — | — | — |
| `3` | תקלה תשתיתית | — | — | — |
| `4` | תקלה שנגרמה מפעילות | — | — | — |
| `5` | אי תיקוף תעודה בזמן | — | — | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `1` | טעות אנוש | — | — | — |
| `2` | תקלה אפליקטיבית | — | — | — |
| `3` | תקלה תשתיתית | — | — | — |
| `4` | תקלה שנגרמה מפעילות | — | — | — |
| `5` | אי תיקוף תעודה בזמן | — | — | — |

### `problem_state`

**company**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `101` | Open | בתחקור | investigating | — |
| `102` | Investigating | בתחקור | investigating | — |
| `106` | Resolved | נפתר | resolved | — |
| `107` | Closed | סגור | resolved | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `101` | New | חדש | investigating | — |
| `102` | Assess | בהערכה | investigating | — |
| `103` | Root Cause Analysis | ניתוח שורש | investigating | — |
| `104` | Fix in Progress | בתיקון | investigating | — |
| `106` | Resolved | נפתר | resolved | — |
| `107` | Closed | סגור | resolved | — |

### `request_state`

**company**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `1` | Open | פתוחה | open | — |
| `2` | Work in Progress | בטיפול | in_progress | — |
| `3` | Closed Complete | נסגרה | closed | — |
| `4` | Closed Incomplete | נסגרה (לא הושלמה) | — | — |
| `5` | On Hold | בהמתנה | — | — |
| `6` | Awaiting Caller | ממתינה לפונה | awaiting_caller | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `1` | Open | פתוחה | open | — |
| `2` | Work in Progress | בטיפול | in_progress | — |
| `3` | Closed Complete | נסגרה | closed | — |
| `4` | Closed Incomplete | נסגרה (לא הושלמה) | — | — |
| `5` | On Hold | בהמתנה | — | — |
| `6` | Awaiting Caller | ממתינה לפונה | awaiting_caller | — |

### `service_provider`

**company**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `compute_platform` | Compute Platform | — | — | — |
| `not_relevant` | Not Relevant | — | — | — |
| `openshift` | Openshift | — | — | — |
| `openstack` | Openstack | — | — | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | דירוג חומרה |
|---|---|---|---|---|
| `compute_platform` | Compute Platform | — | — | — |
| `not_relevant` | Not Relevant | — | — | — |
| `openshift` | Openshift | — | — | — |
| `openstack` | Openstack | — | — | — |
