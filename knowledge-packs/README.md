# Offline knowledge packs

`catalog.json` is the entry map for an offline operator or development agent:
each item declares its purpose, source, version, approval state, demo flag and
whether it is importable. Validate it from `backend/` with
`python -m app.jobs.validate_handoff_catalog`. The validator also reads the
pack manifest and refuses to classify demo/test material as importable. The
catalog is **not** a second knowledge importer: only
`cloud-technologies/manifest.json` is imported. Company facts require their own
verified company source, never the DEVELOPMENT demo.

## נקודת כניסה אחת להעברה לרשת הסגורה

כל חומר ההדרכה הנייד מרוכז תחת `knowledge-packs/`:

| תיקייה | מה יש בה | מה המערכת עושה בה |
|---|---|---|
| [`ai_knowledge/`](ai_knowledge/START_HERE.md) | ארבע שכבות ידע נפרדות לעוזר: סכמה ומשמעות ארגונית, התנהגות ופורמט תשובה, סיווג מהות, דוגמאות והערכה | חומר הדרכה והערכה. **לא** מוזרק כולו לכל שאלה ו**לא** נוצרת ממנו עובדה על החברה. `manifest.yaml` מצהיר גרסאות וגיבובים |
| [`cloud-technologies/`](cloud-technologies/manifest.json) | מילון המונחים של המוצר (`cloudvision/terminology`) | מיובא ל־`knowledge_documents` ומאונדקס |
| [`assistant-handoff/`](assistant-handoff/README.md) | כללי מקור, מפת ארכיטקטורה, מפת שדות, דוגמאות Q&A, רשימת העברה | מדריך למתחזק; אינו מיובא |
| [`RETIRED.md`](RETIRED.md) | מה הוצא מהחבילה הפעילה ולמה | יומן החלטה; בדיקה מוודאת שהוא תואם ל־`retired` ב־manifest |

נתוני ServiceNow, Grafana ו־WhatsApp בפיתוח הם דמו בלבד ואין להעתיקם
לשום מסמך ידע. ל־Claude Code יש Skill מקומי אופציונלי `/cloudvision-knowledge`
לתחזוקה מבוקרת של החבילה; הוא מפנה לכאן ואינו מלמד את מודל התשובות.

## אין כאן ידע כללי על טכנולוגיות

ברשת הסגורה פועל מודל שכבר יודע מהו Redis ומהו Kubernetes. 55 מאמרי העיון
הכלליים שהיו כאן הוצאו ב־2026-10-16 מה־retrieval, מהאינדקס, מה־prompts ומהחבילה
(ראו [`RETIRED.md`](RETIRED.md)). ההוצאה לא נוגעת בידע שבמשקולות המודל: היא רק
מונעת מ־CloudVision להציג מאמר כללי כאילו היה מידע על החברה.

מה ש־CloudVision מלמד את המודל הוא מה שחסר לו: **הסכמה וה־choices של ServiceNow
של החברה** (מה פירוש Urgent, בתחקור, סביבה, איזו בקשה אינה מוצגת), **העובדות
העדכניות מה־DB**, **דרך המענה והטבלאות**, ו**סיווג מהות** מתוך תוכן.
שאלה על טכנולוגיה כללית שאין לה מקום בנתוני החברה אינה נענית מספרייה; שאלה
על שירות שמופיע בקטלוג נענית מהקטלוג ומהרשומות.

## ייבוא

The import is local files and PostgreSQL only; it makes no network request. A
`source_reference` is a citation, never something CloudVision resolves.

```bash
python -m app.jobs.knowledge_import knowledge-packs/cloud-technologies --dry-run
python -m app.jobs.knowledge_import knowledge-packs/cloud-technologies --confirm
python -m app.jobs.refresh_search_index --confirm      # מוסיף מה שהשתנה
python -m app.jobs.reconcile_search_index --confirm    # מסיר מה שהוצא
```

הרצה זו גם **מסמנת כלא־current** כל מסמך שב־`retired` של ה־manifest, ו־
`reconcile_search_index --confirm` (המעבר ההפוך; רענון רגיל רק מוסיף) מסיר את
ה־chunks וה־vectors שלהם. עד ההסרה הם נשארים פיזית באינדקס אך אינם נשלפים: `retrieval_adapter` מקבל תוצאת ידע רק אם שורת המסמך current והגיבוב
באינדקס זהה לזה שה־builder מפיק ממנה היום.

**Company facts never live here.** Which team runs a service, which customers
depend on it and how it is configured here are company knowledge; they come from
the catalogue and the ServiceNow mirror, and they win wherever a document and the
data disagree. Only carry material you have the right to: internal notes,
openly licensed or public-domain references, or concise summaries written for
this purpose. Record the licence in the manifest. CloudVision does not mirror
websites.

הנוהל להוספה, עריכה, ייבוא, רענון אינדקס ובדיקה של מסמך נמצא ב־
[`docs/operations/OFFLINE_KNOWLEDGE.md`](../docs/operations/OFFLINE_KNOWLEDGE.md) §9.
