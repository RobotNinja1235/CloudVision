# Runbook: connecting the classifier model — the nature of faults and activities

המסמך בעברית. הוא אומר מה לעשות ביום שמחברים מודל סיווג בפעם הראשונה, כדי שלכל תקלה ולכל פעילות
תהיה מהות, ומה קורה אחר כך לכל תקלה ופעילות חדשות. ההחלטה עצמה (איך המודל בוחר) כתובה בחבילת הידע:
`knowledge-packs/ai_knowledge/classification/how_to_decide.md`. כאן רק התפעול.

כל הפקודות רצות מתיקיית `backend/` עם הסביבה הווירטואלית פעילה, והן מדברות עם ה־DB המקומי ועם שער
ה־LLM בלבד. אף אחת מהן אינה פונה ל־ServiceNow ואינה כותבת אליו.

## 1. מה מסווגים, ואיפה זה נשמר

| | מהות פעילות | מהות תקלה |
|---|---|---|
| הערכים | 7 סוגים בעברית (תחזוקה, שדרוג, גיבוי ושחזור, מיגרציה, גריטה, חידוש תעודות, טיפול בתקלה) | 7 מפתחות, כולם **סיבה** (שגיאת תצורה, תקלת תוכנה, עומס משאבים, כשל תשתית, אבטחה והרשאות, גורם חיצוני, אחר) |
| קלט | כותרת ותיאור | כותרת, תיאור, ושדות ההקשר שה־registry מונה ב־`classification_inputs` |
| נשמר | `change_request.db_change_type` + `change_classifications` | `record_classifications` (משימה `problem_nature`) |
| הקוד | `change_classification/`, ChangeForge | `record_facts/problem_nature.py` |
| פקודה ידנית | `classify_changes` | `refresh_record_facts --only problem_nature` |
| אוטומטי | ברגע שדף סנכרון נכנס, לפעילות חדשה או כזו שהטקסט שלה השתנה | כל סבב record-facts, מעט אחרי סבב ServiceNow |

הסיווג הוא נגזרת של CloudVision. הוא לא נכתב ל־ServiceNow. מה שנקבע ומה שנמנעו ממנו מתועד ב־
`CHANGE_TYPE_CLASSIFICATION.md` (פעילויות) וב־`CLASSIFICATION_MEMORY.md` (ההחלטות עצמאיות מהמודל).

## 2. מה כבר מוכן לפני שמחברים

- שני אוצרות המילים סגורים בקוד. תשובה מחוץ להם נדחית ולא מתוקנת.
- ההגדרות שמלמדות את המודל (משפטים לכל ערך, דוגמאות, כללי הכרעה) שמורות **בקוד** ולא ב־DB:
  `change_classification/taxonomy.py` לפעילויות ו־`models/record_taxonomy.py` לתקלות. מחיקת ה־DB אינה מאבדת אותן.
- פעילות שסוג הפעילות שלה במקור (`u_type`) הוא נוהל תקלה או פעילות מתפרצת נקבעת `טיפול בתקלה` ישירות, בלי המודל.
- הנמנעות מוגדרת: טקסט קצר או מעורפל נרשם כ"אין די ראיה", ביטחון מתחת לסף (`0.70` לשניהם) אינו נכתב.
- חבילת הידע כוללת מדריך החלטה ודוגמאות סינתטיות (`approved: false`) שמכסות כל ערך בשני האוצרות.
- החלטות קודמות נשמרות בנפרד מהמודל: אותו תוכן מקבל אותה תווית גם אחרי החלפת מודל.
- בלי שער מוגדר שום דבר לא מסווג, וכל שאר המערכת עובדת כרגיל.

## 3. הגדרות

ב־`.env` (הדוגמה המלאה ב־`.env.example`):

```text
AI_LLM_GATEWAY_TYPE=litellm
AI_LLM_BASE_URL=<השער הפנימי המאושר>
AI_LLM_API_KEY=<סוד, לא נכנס ל־git>
AI_CLASSIFIER_MODEL=<כינוי המודל>
```

אם המסווג והעוזר יושבים בשני שירותים נפרדים, מגדירים `AI_CLASSIFIER_BASE_URL` ו־`AI_CLASSIFIER_API_KEY`;
הם גוברים על הכלליים. בפרופיל החברה השער חייב להופיע ב־`AI_INTERNAL_HOST_ALLOWLIST`, ומדיניות הנתונים
היא `AI_DATA_POLICY=company_internal_allowed`. שער חיצוני נדחה כבר בעלייה.

מפעילים מחדש את ה־scheduler ואת ה־API כדי שההגדרות ייקראו.

## 4. חיבור ראשון, לפי הסדר

### 4.1 החלטות קודמות (אם יש)

אם יש התקנה קודמת שסיווגה, מייבאים את ההחלטות שלה קודם. המודל ישאל רק על מה שהן אינן מכסות.
הפקודות ב־`CLASSIFICATION_MEMORY.md`.

### 4.2 פעילויות

```bash
python -m app.jobs.classify_changes --dry-run          # מה היה מסווג. קורא למודל, לא כותב
python -m app.jobs.classify_changes --confirm          # מסווג
```

פעילות שנטענה לפני ChangeForge (ה־baseline של השנה האחרונה) **אינה מסווגת כברירת מחדל**: לפי המפרט
אין לה שורת סיווג, המודל לא נשאל עליה והמוצר מציג אותה כ"תחזוקה" עד שמישהו עורך את הטקסט שלה. כדי
לסווג גם את ההיסטוריה, זו החלטה מפורשת של המפעיל:

```bash
python -m app.jobs.classify_changes --dry-run --include-baseline   # סופר כמה היו נעשות זכאיות
python -m app.jobs.classify_changes --confirm --include-baseline   # עושה אותן זכאיות ומסווג
```

פעילות שנעשתה זכאית מקבלת "תחזוקה" (ברירת המחדל, כפי שהמוצר כבר מציג אותה) עד שהמודל עונה. אם המודל
לא ענה לחלק מהן, הן נשארות כך ונשאלות בהרצה הבאה. קודי היציאה: `0` הושלם, `3` אין שער מוגדר, `4` הרצה
אחרת פועלת, `5` הושלם אבל השער נכשל עבור חלק (מריצים שוב).

### 4.3 תקלות

הסבב האוטומטי מסווג עד 200 תקלות בכל פעם. את המילוי הראשון עושים ידנית:

```bash
python -m app.jobs.refresh_record_facts --only problem_nature            # מעבר אחד, כדי לראות מה חוזר
python -m app.jobs.refresh_record_facts --only problem_nature --drain    # חוזר עד שלא נותר דבר
```

ה־JSON שמודפס כולל `outcomes` (`accepted`, `low_confidence`, `insufficient_evidence`, `invalid_response`,
`empty_input`, `model_unavailable`) ואחרי `--drain` גם `drain.stopped`. אם רוב התשובות הן
`invalid_response`, המודל אינו עונה ב־JSON שהמסווג דורש: בודקים את הכינוי ואת השער לפני שממשיכים.
`--drain` עוצר לבד כשמעבר שלם לא החזיר תשובה שמישה, כדי שהמאתיים הבאות לא יבזבזו על אותו שקט.

תקלות נכללות רק בטווח `RECORD_FACTS_LOOKBACK_DAYS` (400 יום). כדי לסווג גם ישנות יותר, מריצים את
הפקודה הזו בלבד עם ערך גדול יותר, בלי לשנות את ה־`.env` של ה־scheduler:

```powershell
$env:RECORD_FACTS_LOOKBACK_DAYS = "3650"     # רק בחלון הזה
python -m app.jobs.refresh_record_facts --only problem_nature --drain
```

### 4.4 לבדוק שהכל נקבע

קריאה בלבד:

```sql
-- תקלות: מה נקבע ומה לא
select status, count(*) from record_classifications
 where task = 'problem_nature' group by status order by count(*) desc;

-- פעילויות: תשובת מודל מול ברירת מחדל שממתינה
select status, count(*) from change_classifications
 where classification_type = 'change_type' and is_current group by status;
```

`accepted` הוא מהות שהמודל קבע. `insufficient_evidence` ו־`low_confidence` נרשמו ביושר ואינם מוצגים
כמהות. `pending_default` הוא פעילות שממתינה למודל. הפקודה
`python -m app.jobs.classification_memory --status` מראה כמה החלטות נשמרו ואם רשומות חולקות עליהן.

## 5. אחרי זה: כל רשומה חדשה

- **פעילות חדשה** (או כזו שהכותרת או התיאור שלה השתנו): מיד אחרי שדף הסנכרון נכנס, בטרנזקציה נפרדת.
  עד שהמודל עונה היא מוצגת כ"תחזוקה" עם סימון שהמודל טרם סיווג אותה. כשל במודל לא מעכב סנכרון.
- **תקלה חדשה** (או כזו שהטקסט שלה השתנה): בסבב record-facts הבא. מודל שלא ענה נשאל שוב אחרי 30 דקות.
- שינוי בצוות, בסטטוס או בתאריך אינו סיבה לשאול שוב. טעינת דשבורד אינה קוראת למודל לעולם.

## 6. כשמשהו לא עובד

| מצב | מה רואים | מה עושים |
|---|---|---|
| אין שער | `classify_changes` יוצא `3`; `refresh_record_facts` יוצא `2` | מגדירים את `AI_LLM_*` ו־`AI_CLASSIFIER_MODEL` |
| השער לא עונה | `failed_transport` / `model_unavailable` | מריצים שוב כשהשער חוזר. שום תווית קודמת לא נדרסה |
| הרבה `low_confidence` | הביטחון נמוך מהסף | בודקים דוגמאות; הסף משתנה רק בהחלטה מפורשת |
| פעילות נשארת "תחזוקה" | `pending_default` | המודל טרם ענה: מריצים `classify_changes --confirm` |
| תקלה בלי מהות | אין שורה, או `insufficient_evidence` | מחוץ לטווח ההיסטוריה, או שהטקסט קצר מדי |

## 7. מחליפים מודל, או משנים את כללי ההחלטה

- **מודל חדש:** ההחלטות שכבר התקבלו אינן נשאלות שוב. לבדוק איך המועמד מסווג מה שהוחלט:
  `python -m app.jobs.classification_memory --conformance --limit 50 --require 0.9`.
- **שינוי כללי ההחלטה:** כותבים אותם ב־`how_to_decide.md`. המסווג החי קורא את ההנחיות שבקוד
  (`SYSTEM_INSTRUCTIONS` ו־`PROBLEM_NATURES` בתקלות, `SYSTEM_INSTRUCTIONS` ו־`TAXONOMY_DEFINITIONS` בפעילויות), לא את החבילה. כדי שכלל חדש ישפיע
  על הסיווג החי מעדכנים גם אותן ומעלים את הגרסה: `PROMPT_REVISION` (תקלות) או `PROMPT_VERSION` (פעילויות).
  ההעלאה היא מה שמסמן את הקיים כצריך בדיקה מחדש; ואז מריצים שוב את 4.2 ו־4.3.
- **ערך חדש באוצר המילים:** מוסיפים אותו בקוד. הבדיקות של החבילה נכשלות עד שהמדריך והדוגמאות כוללים אותו.

## 8. מה לא קורה בכוונה

- ההיסטוריה של פעילויות אינה מסווגת בלי `--include-baseline` (סעיף 4.2).
- אין "אחר" לפעילות, ו"אחר" בתקלה אינו מקלט לטקסט מעורפל.
- אין כתיבה ל־ServiceNow, אין קריאה אליו, ואין שינוי של הסנכרון או של ה־watermark.
- הסיווג אינו מתחלף בגלל שהמודל השתנה: ראו `CLASSIFICATION_MEMORY.md`.
