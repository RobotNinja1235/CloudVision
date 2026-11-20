# מיפוי הקודים — נוצר אוטומטית מה־registry

> **קובץ זה נוצר** מ־`config/servicenow_schema.toml` (`python -m app.jobs.build_ai_knowledge --write`). אין לערוך אותו ידנית: בדיקה מוודאת שהוא זהה למה שה־registry מפיק. המשמעות העסקית של הקודים ב־[`company_semantics.md`](company_semantics.md); רשימת כל השדות ב־`docs/servicenow/FIELD_CATALOG.md`.

פרופיל **company** הוא ServiceNow של החברה. פרופיל **pdi_demo** הוא סביבת הפיתוח (נתוני דמו) ומוצג רק כדי להראות היכן הוא שונה.

## רשימות בחירה

### `change_operational_impact`

**company**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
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

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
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

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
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

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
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

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `1` | Non production | — | `non_production` | — |
| `4` | Pre production | — | `pre_production` | — |
| `2` | Production | — | `production` | — |
| `3` | I don't know / Not relevant | — | `unknown` | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `1` | Non production | — | `non_production` | — |
| `4` | Pre production | — | `pre_production` | — |
| `2` | Production | — | `production` | — |
| `3` | I don't know / Not relevant | — | `unknown` | — |

### `incident_impact`

**company**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `3` | Low | — | `low` | 4 |
| `2` | Normal | — | `normal` | 3 |
| `1` | High | — | `high` | 2 |
| `4` | Urgent | — | `urgent` | 1 |

**pdi_demo**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `3` | Low | — | `low` | 4 |
| `2` | Normal | — | `normal` | 3 |
| `1` | High | — | `high` | 2 |
| `4` | Urgent | — | `urgent` | 1 |

### `incident_state`

**company**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `1` | New | חדש | `new` | — |
| `2` | In Progress | בטיפול | `in_progress` | — |
| `3` | On Hold | בהמתנה | — | — |
| `4` | Awaiting Caller | ממתין לפונה | `awaiting_caller` | — |
| `6` | Resolved | נפתר | `closed` | — |
| `7` | Closed | סגור | `closed` | — |
| `8` | Canceled | בוטל | — | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `1` | New | חדש | `new` | — |
| `2` | In Progress | בטיפול | `in_progress` | — |
| `3` | On Hold | בהמתנה | — | — |
| `4` | Awaiting Caller | ממתין לפונה | `awaiting_caller` | — |
| `6` | Resolved | נפתר | `closed` | — |
| `7` | Closed | סגור | `closed` | — |
| `8` | Canceled | בוטל | — | — |

### `problem_impact`

**company**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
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

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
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

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `1` | טעות אנוש | — | — | — |
| `2` | תקלה אפליקטיבית | — | — | — |
| `3` | תקלה תשתיתית | — | — | — |
| `4` | תקלה שנגרמה מפעילות | — | — | — |
| `5` | אי תיקוף תעודה בזמן | — | — | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `1` | טעות אנוש | — | — | — |
| `2` | תקלה אפליקטיבית | — | — | — |
| `3` | תקלה תשתיתית | — | — | — |
| `4` | תקלה שנגרמה מפעילות | — | — | — |
| `5` | אי תיקוף תעודה בזמן | — | — | — |

### `problem_state`

**company**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `101` | Open | בתחקור | `investigating` | — |
| `102` | Investigating | בתחקור | `investigating` | — |
| `106` | Resolved | נפתר | `resolved` | — |
| `107` | Closed | סגור | `resolved` | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `101` | New | חדש | `investigating` | — |
| `102` | Assess | בהערכה | `investigating` | — |
| `103` | Root Cause Analysis | ניתוח שורש | `investigating` | — |
| `104` | Fix in Progress | בתיקון | `investigating` | — |
| `106` | Resolved | נפתר | `resolved` | — |
| `107` | Closed | סגור | `resolved` | — |

### `request_state`

**company**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `1` | Open | פתוחה | `open` | — |
| `2` | Work in Progress | בטיפול | `in_progress` | — |
| `3` | Closed Complete | נסגרה | `closed` | — |
| `4` | Closed Incomplete | נסגרה (לא הושלמה) | — | — |
| `5` | On Hold | בהמתנה | — | — |
| `6` | Awaiting Caller | ממתינה לפונה | `awaiting_caller` | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `1` | Open | פתוחה | `open` | — |
| `2` | Work in Progress | בטיפול | `in_progress` | — |
| `3` | Closed Complete | נסגרה | `closed` | — |
| `4` | Closed Incomplete | נסגרה (לא הושלמה) | — | — |
| `5` | On Hold | בהמתנה | — | — |
| `6` | Awaiting Caller | ממתינה לפונה | `awaiting_caller` | — |

### `service_provider`

**company**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `compute_platform` | Compute Platform | — | — | — |
| `not_relevant` | Not Relevant | — | — | — |
| `openshift` | Openshift | — | — | — |
| `openstack` | Openstack | — | — | — |

**pdi_demo**

| ערך | תווית | עברית | מפתח | חומרה (1 = החמורה) |
|---|---|---|---|---|
| `compute_platform` | Compute Platform | — | — | — |
| `not_relevant` | Not Relevant | — | — | — |
| `openshift` | Openshift | — | — | — |
| `openstack` | Openstack | — | — | — |

## קישורים (bindings)

| binding | company | pdi_demo |
|---|---|---|
| `budget_catalog_item` | — | — |
| `problem_description` | `u_internal_info` | `description` |
| `request_requester` | `u_requested_for` | `u_requested_for` |

binding ריק הוא **לא קושר**: השדה נשאר בקטלוג, אינו נדרש מהמקור ואינו מוצג, ואיש אינו ממלא אותו בניחוש.

## מצבים שאינם מוצגים

- `incident` (`incident`): `3`, `8` — נקלטים ואינם מוצגים בשום מקום.
- `request_item` (`sc_req_item`): `4`, `5` — נקלטים ואינם מוצגים בשום מקום.
