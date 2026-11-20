# רענון ואינדקס מחדש

תוכן שמשתנה מתעדכן באינדקס אחרי ingest — **בלי אימון מחדש** ובלי משיכה מחדש מ־ServiceNow.

## מה מרענן מה

| מה השתנה | מה מריצים | מה קורה |
|---|---|---|
| רשומות ServiceNow (סנכרון שעתי) | כלום — זה אוטומטי | המראה מתעדכנת; מסמכי החיפוש מתעדכנים בהדרגה (`refresh_search_index`) |
| ה־registry (`config/servicenow_schema.toml`) | `export_servicenow_schema --write`, `build_ai_knowledge --write` | הקטלוג וחבילה זו נוצרים מחדש; בדיקה נכשלת אם שכחו |
| מסמך באוצר המילים (`cloud-technologies`) | `knowledge_import --confirm`, `refresh_search_index --confirm` | גרסה חדשה נשמרת; רק הייצוג המשתנה מוטמע |
| מסמך שהוצא (`retired`) | אותו ייבוא, ואחריו `reconcile_search_index --confirm` | הגרסאות מסומנות לא־current; chunks ישנים אינם נשלפים מיד, והמעבר ההפוך מבטל את הייצוג שלהם (או שבדור חדש הם אינם קיימים כלל) |
| מודל embedding או מימדיו | `build_search_index --confirm` (דור חדש) | וקטורים ישנים אינם ניתנים להשוואה לחדשים; בונים דור מבודד ובודקים שלמות לפני הפעלה |
| רק מודל השיחה | כלום | אין צורך ב־embedding מחדש |
| טקסונומיה / פרומפט סיווג | הרצת המסווג (`record_facts`) | סיווג מקומי חוזר על קיים; לא נוגע ב־ServiceNow |

## בדיקות אחרי רענון

1. `python -m app.jobs.build_ai_knowledge --check` ו־`python -m app.jobs.export_servicenow_schema --check`.
2. `python -m pytest tests/services/knowledge tests/services/assistant tests/schema/search/test_retired_library.py`.
3. לפחות שאלה אחת מכל סוג מהמטריצה ב־[`evaluation/cases.jsonl`](../evaluation/cases.jsonl) על הנתונים המקומיים.

## מה לא לעשות

- לא לבנות מחדש את כל הדורות כדי להוסיף מסמך אחד.
- לא להחזיר מאמר שהוצא (`RETIRED.md`) בגלל build ישן. הייבוא דוחה חבילה שמחזיקה מפתח וגם מבטלת אותו.
- לא ללמד את המודל "לעומק" עובדות מתחלפות: נגישות אמינה לתוכן היא retrieval וסימון DB, לא זיכרון משקולות.
